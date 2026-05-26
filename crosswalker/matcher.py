"""
Precinct name matcher — dual-approach crosswalk.

Matches report precinct names against a list of shapefile precinct names.
Two independent approaches are attempted:

  Approach 1 — PCT-only:
      Match the raw (or prefix-stripped) precinct name directly against
      candidate values. Exact → normalized → fuzzy.

  Approach 2 — unique_id name portions (optional):
      If unique_ids is provided, extract the name portion after "-:-" and
      match against those. Whichever run produces more (and higher-confidence)
      matches wins.

Match priority (first wins):
    1. exact_uid           2. exact_pct
    3. normalized_uid      4. normalized_pct
    5. numeric_id          (single unambiguous numeric ID match, score 95)
    6. fuzzy (best of UID / PCT approaches, score >= FUZZY_THRESHOLD)
    7. none — flagged for manual entry

Normalization strips common geographic words, punctuation, leading zeros,
and (importantly) a leading sequence-number prefix that some states prepend
to precinct names (e.g. Nebraska's "11 1-A" → "1-A" → "1a").
"""

from __future__ import annotations

import re

import pandas as pd
from rapidfuzz import fuzz, process

FUZZY_THRESHOLD = 80

_ADMIN_BUCKET_RE = re.compile(
    r"\b(provisional|prov|mail[\s-]?ballot|mail[\s-]?in|vbm|absentee|abs|overseas|uocava|"
    r"military|federal|challenged?|challenge|nonpartisan|"
    r"curbside|emergency|late[\s-]?abs|rejected|ballot[\s-]?on[\s-]?demand|bod)\b",
    re.IGNORECASE,
)

CROSSWALK_COLUMNS = [
    "precinct_report",
    "unique_id_report",
    "pct_matched",
    "unique_id_matched",
    "match_method",
    "confidence",
    "fuzzy_candidate_2",
    "fuzzy_candidate_3",
    "verified",
    "manual_match",
    "notes",
]

_STRIP_WORDS_RE = re.compile(
    r"\b(precinct|pct|ward|district|township|twp|no\.?|number|nb)\b",
    re.IGNORECASE,
)
_LEADING_ZEROS_RE = re.compile(r"\b0+(\d)")

_SEQ_PREFIX_RE = re.compile(r"^\d{1,2}\s+(?=\S)")

_COMPASS_ABBR_RE = re.compile(
    r"(?<=\d)(northeast|northwest|southeast|southwest|ne|nw|se|sw|"
    r"north|south|east|west|center|ctr)\b",
    re.IGNORECASE,
)
_COMPASS_MAP = {
    "ne": "northeast", "nw": "northwest", "se": "southeast", "sw": "southwest",
    "n": "north", "s": "south", "e": "east", "w": "west",
    "c": "center", "ctr": "center",
    "northeast": "northeast", "northwest": "northwest",
    "southeast": "southeast", "southwest": "southwest",
    "north": "north", "south": "south", "east": "east", "west": "west",
    "center": "center",
}


def _expand_compass(s: str) -> str:
    def _repl(m: re.Match) -> str:
        tok = m.group(0).lower()
        return " " + _COMPASS_MAP.get(tok, tok)
    return _COMPASS_ABBR_RE.sub(_repl, s)


def _normalize_name(s: str) -> str:
    """Normalize a bare precinct name."""
    s = s.lower().strip()
    s = _SEQ_PREFIX_RE.sub("", s)
    s = _STRIP_WORDS_RE.sub(" ", s)
    s = re.sub(r"(?<=\w)-(?=\w)", "", s)
    s = re.sub(r"[^\w\s]", " ", s)
    s = _expand_compass(s)
    s = _LEADING_ZEROS_RE.sub(r"\1", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _extract_numeric_id(s: str) -> str | None:
    """Extract a single numeric ID from a precinct name."""
    text = s.strip()
    m = re.match(r"^0*(\d+)\s{2,}\S", text)
    if m:
        return m.group(1)
    cleaned = re.sub(
        r"\b(precinct|pct|prec|ward|district|twp|township|no\.?|number|nb|#)\b",
        " ", text, flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\(.*?\)", " ", cleaned)
    cleaned = re.sub(r"[^\w\s]", " ", cleaned)
    cleaned = cleaned.strip()
    numbers = re.findall(r"\b(\d+)\b", cleaned)
    if not numbers:
        return None
    unique = set(str(int(n)) for n in numbers)
    if len(unique) == 1:
        return unique.pop()
    first = str(int(numbers[0]))
    return first if len(numbers) >= 2 and int(numbers[0]) != int(numbers[1]) else None


def _normalize_uid(s: str) -> str:
    if "-:-" in s:
        prefix, rest = s.split("-:-", 1)
        return prefix + "-:-" + _normalize_name(rest)
    return _normalize_name(s)


def _match_against_candidates(
    report_precincts: list[str],
    candidate_values: list[str],
    fips: str,
) -> list[dict]:
    uid_shp: list[str]       = [f"{fips}-:-{p}" for p in candidate_values]
    lower_pct: list[str]     = [p.lower().strip() for p in candidate_values]
    norm_pct_list: list[str] = [_normalize_name(p) for p in candidate_values]
    norm_uid_list: list[str] = [_normalize_uid(u) for u in uid_shp]

    lower_to_orig: dict[str, str]        = dict(zip(lower_pct, candidate_values))
    norm_to_orig: dict[str, str]         = dict(zip(norm_pct_list, candidate_values))
    norm_uid_to_orig_pct: dict[str, str] = dict(zip(norm_uid_list, candidate_values))

    _numid_to_orig: dict[str, str | None] = {}
    for cv in candidate_values:
        nid = _extract_numeric_id(cv)
        if nid is not None:
            if nid in _numid_to_orig:
                _numid_to_orig[nid] = None
            else:
                _numid_to_orig[nid] = cv
    numid_to_orig: dict[str, str] = {k: v for k, v in _numid_to_orig.items() if v is not None}

    rows = []
    for pct_report in report_precincts:
        uid_report    = f"{fips}-:-{pct_report}" if fips else pct_report
        norm_uid_rep  = _normalize_uid(uid_report)
        norm_pct_rep  = _normalize_name(pct_report)
        lower_pct_rep = pct_report.lower().strip()

        row = _empty_row(pct_report, fips)

        if _is_admin_bucket(pct_report):
            row["match_method"] = "admin_bucket"
            row["notes"] = (
                "Administrative/non-geographic bucket — likely no polygon match."
            )
            rows.append(row)
            continue

        # 1. Exact UID
        if fips and uid_report in uid_shp:
            idx = uid_shp.index(uid_report)
            _fill(row, candidate_values[idx], fips, "exact_uid", 100)

        # 2. Exact PCT (case-insensitive)
        if not row["pct_matched"] and lower_pct_rep in lower_to_orig:
            _fill(row, lower_to_orig[lower_pct_rep], fips, "exact_pct", 100)

        # 3. Normalized UID
        if not row["pct_matched"] and fips and norm_uid_rep in norm_uid_to_orig_pct:
            _fill(row, norm_uid_to_orig_pct[norm_uid_rep], fips, "normalized_uid", 100)

        # 4. Normalized PCT
        if not row["pct_matched"] and norm_pct_rep in norm_to_orig:
            _fill(row, norm_to_orig[norm_pct_rep], fips, "normalized_pct", 100)

        # 5. Numeric ID
        if not row["pct_matched"] and numid_to_orig:
            report_nid = _extract_numeric_id(pct_report)
            if report_nid and report_nid in numid_to_orig:
                _fill(row, numid_to_orig[report_nid], fips, "numeric_id", 95)

        # 6 & 7. Fuzzy
        if not row["pct_matched"]:
            _fuzzy_match(
                row, pct_report, uid_report, norm_pct_rep,
                uid_shp, norm_pct_list, candidate_values, norm_to_orig, fips,
            )

        rows.append(row)

    return rows


def _score_run(rows: list[dict]) -> tuple[int, float]:
    matched = 0
    total_conf = 0.0
    for r in rows:
        if r["pct_matched"] and r["match_method"] != "admin_bucket":
            matched += 1
            conf = r["confidence"]
            total_conf += float(conf) if conf != "" else 0
    return matched, total_conf


def _fuzzy_match(
    row: dict,
    pct_report: str,
    uid_report: str,
    norm_pct_rep: str,
    uid_shp: list[str],
    norm_pct_list: list[str],
    pct_values: list[str],
    norm_to_orig: dict[str, str],
    fips: str,
) -> None:
    best_uid_res: list[tuple] = []
    if fips:
        best_uid_res = process.extract(
            uid_report, uid_shp, scorer=fuzz.token_sort_ratio, limit=3,
        )

    best_pct_res = process.extract(
        norm_pct_rep, norm_pct_list, scorer=fuzz.token_sort_ratio, limit=3,
    )

    best_ratio_res = process.extract(
        norm_pct_rep, norm_pct_list, scorer=fuzz.ratio, limit=3,
    )

    best_partial_res = process.extract(
        norm_pct_rep, norm_pct_list, scorer=fuzz.partial_ratio, limit=3,
    )

    best_uid_score     = best_uid_res[0][1]     if best_uid_res     else 0
    best_pct_score     = best_pct_res[0][1]     if best_pct_res     else 0
    best_ratio_score   = best_ratio_res[0][1]   if best_ratio_res   else 0
    best_partial_score = best_partial_res[0][1] if best_partial_res else 0

    if best_ratio_score > best_pct_score:
        best_pct_res = best_ratio_res
        best_pct_score = best_ratio_score

    if best_partial_res:
        match_len = len(best_partial_res[0][0]) if best_partial_res[0][0] else 1
        query_len = max(len(norm_pct_rep), 1)
        length_factor = min(query_len, match_len) / max(query_len, match_len)
        adjusted_partial_score = best_partial_score * length_factor
    else:
        adjusted_partial_score = 0
    if adjusted_partial_score > best_pct_score:
        best_pct_res = best_partial_res
        best_pct_score = adjusted_partial_score

    if best_uid_score >= FUZZY_THRESHOLD and best_uid_score >= best_pct_score:
        matched_uid = best_uid_res[0][0]
        matched_pct = matched_uid.split("-:-", 1)[1] if "-:-" in matched_uid else matched_uid
        _fill(row, matched_pct, fips, "fuzzy_uid", best_uid_score)
        _add_fuzzy_candidates(row, best_uid_res, uid=True)

    elif best_pct_score >= FUZZY_THRESHOLD:
        matched_norm = best_pct_res[0][0]
        matched_pct = norm_to_orig.get(matched_norm, matched_norm)
        _fill(row, matched_pct, fips, "fuzzy_pct", best_pct_score)
        _add_fuzzy_candidates(row, best_pct_res, uid=False, norm_map=norm_to_orig)

    else:
        all_cands = []
        if best_pct_res:
            all_cands.append(
                (best_pct_res[0][1], norm_to_orig.get(best_pct_res[0][0], best_pct_res[0][0]))
            )
        if len(best_pct_res) > 1:
            all_cands.append(
                (best_pct_res[1][1], norm_to_orig.get(best_pct_res[1][0], best_pct_res[1][0]))
            )
        all_cands.sort(reverse=True)
        if all_cands:
            row["fuzzy_candidate_2"] = f"{all_cands[0][1]} ({all_cands[0][0]:.0f})"
        if len(all_cands) > 1:
            row["fuzzy_candidate_3"] = f"{all_cands[1][1]} ({all_cands[1][0]:.0f})"


def _add_fuzzy_candidates(
    row: dict,
    results: list[tuple],
    uid: bool = False,
    norm_map: dict | None = None,
) -> None:
    def _extract(entry: tuple) -> str:
        val = entry[0]
        if uid and "-:-" in val:
            return val.split("-:-", 1)[1]
        if norm_map:
            return norm_map.get(val, val)
        return val

    if len(results) > 1:
        row["fuzzy_candidate_2"] = _extract(results[1])
    if len(results) > 2:
        row["fuzzy_candidate_3"] = _extract(results[2])


def _is_admin_bucket(name: str) -> bool:
    return bool(_ADMIN_BUCKET_RE.search(name))


def _empty_row(pct_report: str, fips: str, notes: str = "") -> dict:
    return {
        "precinct_report":   pct_report,
        "unique_id_report":  f"{fips}-:-{pct_report}" if fips else pct_report,
        "pct_matched":       "",
        "unique_id_matched": "",
        "match_method":      "none",
        "confidence":        "",
        "fuzzy_candidate_2": "",
        "fuzzy_candidate_3": "",
        "verified":          "",
        "manual_match":      "",
        "notes":             notes,
    }


def _fill(row: dict, pct: str, fips: str, method: str, score: int | float) -> None:
    row["pct_matched"]       = pct
    row["unique_id_matched"] = f"{fips}-:-{pct}" if fips else pct
    row["match_method"]      = method
    row["confidence"]        = int(score)


def _to_df(rows: list[dict]) -> pd.DataFrame:
    result = pd.DataFrame(rows, columns=CROSSWALK_COLUMNS)
    result["confidence"] = pd.to_numeric(
        result["confidence"], errors="coerce",
    ).astype(pd.Int64Dtype())
    return result


def match_precincts(
    report_names: list[str],
    shapefile_names: list[str],
    fips: str = "",
    unique_ids: list[str] | None = None,
) -> pd.DataFrame:
    """Match report precinct names to shapefile precinct names.

    Tries matching against shapefile_names directly. If unique_ids is
    provided and its name portions differ from shapefile_names, also
    tries matching against those — whichever run produces more (and
    higher-confidence) matches wins.

    Parameters
    ----------
    report_names:
        Precinct names from the election results report.
    shapefile_names:
        Precinct names (PCT values) from the shapefile.
    fips:
        Optional FIPS code used to build unique IDs of the form
        "{fips}-:-{name}". Pass an empty string (default) to skip
        UID-based matching.
    unique_ids:
        Optional list of unique IDs (formatted as "{fips}-:-{name}") from
        the shapefile. When provided and the name portions differ from
        shapefile_names, a second matching run is attempted against these
        name portions. The run with more (and higher-confidence) matches
        is returned.
    """
    if not shapefile_names:
        rows = [
            _empty_row(p, fips, notes="shapefile returned 0 precincts")
            for p in report_names
        ]
        return _to_df(rows)

    # Run 1: match against shapefile PCT names
    rows_pct = _match_against_candidates(report_names, shapefile_names, fips)

    # Run 2: match against UNIQUE_ID name portions (if provided and different)
    rows_uid_name: list[dict] | None = None
    if unique_ids is not None:
        uid_names: list[str] = []
        for uid in unique_ids:
            name = uid.split("-:-", 1)[1] if "-:-" in uid else uid
            name = name.strip()
            if name:
                uid_names.append(name)
        uid_names = list(dict.fromkeys(uid_names))  # dedupe, preserve order

        if set(uid_names) != set(shapefile_names) and uid_names:
            rows_uid_name = _match_against_candidates(report_names, uid_names, fips)

    # Pick the better run
    if rows_uid_name is not None:
        score_pct = _score_run(rows_pct)
        score_uid = _score_run(rows_uid_name)
        if score_uid > score_pct:
            return _to_df(rows_uid_name)

    return _to_df(rows_pct)
