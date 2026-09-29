"""
Precinct name matcher — dual-approach crosswalk.

Matches report precinct names (from parsed election results) against PCT
values in the shapefile. Two independent approaches are attempted:

  Approach 1 — unique_id (UID):
      uid = "{fips}-:-{name}". Exact → normalized → fuzzy on full UID.

  Approach 2 — PCT-only:
      Match the raw (or prefix-stripped) precinct name directly against
      PCT values. Exact → normalized → fuzzy.

Match priority (first wins):
    1. exact_uid           2. exact_pct
    3. normalized_uid      4. normalized_pct
    5. prefix_match        (one name is a word-prefix of the other, score 95)
    6. numeric_id          (single unambiguous numeric ID match, score 95)
    7. fuzzy (best of UID / PCT approaches, score >= FUZZY_THRESHOLD)
    8. none — flagged for manual entry

Normalization strips common geographic words, punctuation, leading zeros,
and (importantly) a leading sequence-number prefix that some states prepend
to precinct names (e.g. Nebraska's "11 1-A" → "1-A" → "1a").
"""

from __future__ import annotations

import re

import pandas as pd
from rapidfuzz import fuzz, process

FUZZY_THRESHOLD = 80

# ---------------------------------------------------------------------------
# Structural suffix matching — matches groups of precincts by decomposing
# names into (municipality, ward, letter) and comparing suffix sets.
# ---------------------------------------------------------------------------

# Report side:  "AKRON 1-A"       → ("AKRON", "1", "A")
#               "BATH TWP A"      → ("BATH TWP", "", "A")
_STRUCT_RPT_RE = re.compile(r"^(.+?)\s+(\d+)[\s-]([A-Z])$")
_STRUCT_RPT_NOWARD_RE = re.compile(r"^(.+?)\s+([A-Z])$")

# Shapefile side:  "AK01-A"  → ("AK", "1", "A")
#                  "BATH-A"  → ("BATH", "", "A")
_STRUCT_SHP_RE = re.compile(r"^([A-Z]+?)(\d+)-([A-Z])$")
_STRUCT_SHP_NOWARD_RE = re.compile(r"^([A-Z]+)-([A-Z])$")


def _parse_structural(name: str) -> tuple[str, str | None, str | None]:
    """Decompose a precinct name into (municipality, ward, letter).

    Returns (name, None, None) if the name doesn't match any pattern.
    Ward is "" for letter-only suffixes (e.g. "BATH TWP A").
    """
    name = name.strip()
    for pat in (_STRUCT_RPT_RE, _STRUCT_SHP_RE):
        m = pat.match(name)
        if m:
            return m.group(1), str(int(m.group(2))), m.group(3)
    for pat in (_STRUCT_RPT_NOWARD_RE, _STRUCT_SHP_NOWARD_RE):
        m = pat.match(name)
        if m:
            return m.group(1), "", m.group(2)
    return name, None, None


def _make_suffix(ward: str | None, letter: str | None) -> str | None:
    if ward is None:
        return None
    return f"{ward}-{letter}" if ward else letter


_EXACT_LIKE_METHODS = {
    "exact_uid", "exact_pct", "normalized_uid", "normalized_pct",
    "auto_single", "prefix_match", "suffix_match", "numeric_id",
    "structural_id",
}


def _structural_match(
    rows: list[dict],
    candidate_values: list[str],
    fips: str,
) -> list[dict]:
    """Apply structural suffix matching to unmatched and fuzzy-matched rows.

    Groups report and shapefile precincts by municipality, matches groups
    whose suffix sets are identical, then uses fuzzy name similarity to
    break ties among ambiguous groups. Structural matches (confidence 98)
    override fuzzy matches but not exact/normalized matches.
    """
    from collections import defaultdict

    # Eligible rows: unmatched or fuzzy-matched (structural can override fuzzy)
    eligible_indices: dict[str, int] = {}
    for i, r in enumerate(rows):
        if r["match_method"] == "admin_bucket":
            continue
        if not r["pct_matched"] or r["match_method"] not in _EXACT_LIKE_METHODS:
            eligible_indices[r["precinct_report"]] = i

    if not eligible_indices:
        return rows

    rpt_groups: dict[str, dict[str, str]] = defaultdict(dict)
    rpt_ungrouped: list[str] = []
    for name in eligible_indices:
        g, w, l = _parse_structural(name)
        s = _make_suffix(w, l)
        if s is not None:
            rpt_groups[g][s] = name
        else:
            rpt_ungrouped.append(name)

    if not rpt_groups:
        return rows

    # Build shapefile groups — only exact-like claims are reserved
    exact_claimed: set[str] = set()
    for r in rows:
        if r["pct_matched"] and r["match_method"] in _EXACT_LIKE_METHODS:
            exact_claimed.add(r["pct_matched"])

    available = [c for c in candidate_values if c not in exact_claimed]
    shp_groups: dict[str, dict[str, str]] = defaultdict(dict)
    for name in available:
        g, w, l = _parse_structural(name)
        s = _make_suffix(w, l)
        if s is not None:
            shp_groups[g][s] = name

    if not shp_groups:
        return rows

    # Index shapefile groups by their suffix set
    suffix_to_shp: dict[frozenset[str], list[str]] = defaultdict(list)
    for sg, suffixes in shp_groups.items():
        suffix_to_shp[frozenset(suffixes.keys())].append(sg)

    matched_shp: set[str] = set()
    mapping: dict[str, str] = {}  # report_name → shapefile_name

    # Pass 1: unique suffix-set matches
    for rg, rsuffixes in rpt_groups.items():
        rset = frozenset(rsuffixes.keys())
        candidates = [sg for sg in suffix_to_shp.get(rset, []) if sg not in matched_shp]
        if len(candidates) == 1:
            sg = candidates[0]
            matched_shp.add(sg)
            for suffix, rpt_name in rsuffixes.items():
                shp_name = shp_groups[sg].get(suffix)
                if shp_name:
                    mapping[rpt_name] = shp_name

    # Pass 2: disambiguate ambiguous groups using fuzzy name similarity
    ambiguous_rpt: dict[frozenset[str], list[str]] = defaultdict(list)
    for rg, rsuffixes in rpt_groups.items():
        rset = frozenset(rsuffixes.keys())
        candidates = [sg for sg in suffix_to_shp.get(rset, []) if sg not in matched_shp]
        if len(candidates) >= 2:
            ambiguous_rpt[rset].append(rg)

    for rset, rgroups in ambiguous_rpt.items():
        sgroups = [sg for sg in suffix_to_shp.get(rset, []) if sg not in matched_shp]
        if len(rgroups) != len(sgroups):
            continue

        # Build cost matrix using fuzzy scores and find best 1:1 assignment
        scores: list[list[float]] = []
        for rg in rgroups:
            row_scores = []
            for sg in sgroups:
                row_scores.append(fuzz.ratio(rg.lower(), sg.lower()))
            scores.append(row_scores)

        # Greedy assignment: pick best score, assign, remove both
        used_r: set[int] = set()
        used_s: set[int] = set()
        pairs: list[tuple[int, int, float]] = []
        for ri, rg in enumerate(rgroups):
            for si, sg in enumerate(sgroups):
                pairs.append((ri, si, scores[ri][si]))
        pairs.sort(key=lambda x: x[2], reverse=True)

        assignments: list[tuple[str, str]] = []
        for ri, si, score in pairs:
            if ri in used_r or si in used_s:
                continue
            used_r.add(ri)
            used_s.add(si)
            assignments.append((rgroups[ri], sgroups[si]))

        for rg, sg in assignments:
            matched_shp.add(sg)
            for suffix, rpt_name in rpt_groups[rg].items():
                shp_name = shp_groups[sg].get(suffix)
                if shp_name:
                    mapping[rpt_name] = shp_name

    # Apply mappings to rows
    for rpt_name, shp_name in mapping.items():
        idx = eligible_indices.get(rpt_name)
        if idx is not None:
            _fill(rows[idx], shp_name, fips, "structural", 98)

    return rows


_ADMIN_BUCKET_RE = re.compile(
    r"\b(provisional|prov|mail[\s-]?ballot|mail[\s-]?in|vbm|absentee|abs|overseas|uocava|"
    r"military|federal|challenged?|challenge|nonpartisan|"
    r"curbside|emergency|late[\s-]?abs|rejected|ballot[\s-]?on[\s-]?demand|bod|"
    r"early[\s-]?vot(?:ing|e|er)?|one[\s-]?stop|advance[\s-]?vot(?:ing|e)?|"
    r"in[\s-]?person[\s-]?early|ev)\b",
    re.IGNORECASE,
)

# "12th Congressional", "Federal CD 10", "10th CD" — district-only ballot
# buckets that have no precinct geometry. Matched in addition to the
# vocabulary above.
_ADMIN_DISTRICT_RE = re.compile(
    r"\b(?:\d+(?:st|nd|rd|th)?\s*congress(?:ional)?|cd\s*\d+|"
    r"\d+(?:st|nd|rd|th)?\s*cd)\b",
    re.IGNORECASE,
)


def is_admin_bucket(name: str) -> bool:
    """Return True if ``name`` is an administrative ballot bucket rather than
    a real precinct (Early Voting, Provisional, Federal CD 10, …).

    This is the single source of truth for the bucket vocabulary — callers
    in the matcher, the crosswalk proposer, and the statewide run all use
    it instead of maintaining parallel regexes.
    """
    if not name:
        return False
    return bool(_ADMIN_BUCKET_RE.search(name) or _ADMIN_DISTRICT_RE.search(name))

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
    r"\b(precinct|pct|prec|ward|district|dist|township|twp|twps|county|city"
    r"|borough|boro|plantation|plt|heights|hts|village|vlg"
    r"|election|suppressed"
    r"|no\.?|number|nb)\b",
    re.IGNORECASE,
)
_LEADING_ZEROS_RE = re.compile(r"\b0+(\d)")

# Sequence-number prefix: 1-3 digits followed by whitespace or a hyphen
# (when 3+ word chars follow) at the start of the name.
_SEQ_PREFIX_RE = re.compile(r"^\d{1,3}(?:\s+(?=\S)|-(?=\w{3}))")

_ORDINAL_RE = re.compile(r"(\d+)(?:st|nd|rd|th)\b", re.IGNORECASE)

# Written ordinals/cardinals → digits (applied after lowercasing)
_WRITTEN_ORDINALS: dict[str, str] = {
    "first": "1", "second": "2", "third": "3", "fourth": "4", "fifth": "5",
    "sixth": "6", "seventh": "7", "eighth": "8", "ninth": "9", "tenth": "10",
    "eleventh": "11", "twelfth": "12", "thirteenth": "13", "fourteenth": "14",
    "fifteenth": "15", "sixteenth": "16", "seventeenth": "17",
    "eighteenth": "18", "nineteenth": "19", "twentieth": "20",
}
_WRITTEN_ORD_RE = re.compile(
    r"\b(" + "|".join(_WRITTEN_ORDINALS.keys()) + r")\b",
)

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

# Dotted single-letter compass abbreviations: "E. Kamiah" → "east Kamiah"
# Must run before non-word-char stripping removes the period.
_DOTTED_COMPASS_RE = re.compile(r"\b([nsew])\.\s", re.IGNORECASE)
_DOTTED_COMPASS_MAP = {"n": "north ", "s": "south ", "e": "east ", "w": "west "}

# Common name abbreviations (not geographic descriptors — these are part of
# the actual place name).  Expanded so both sides normalize identically.
_ABBREV_RE = re.compile(r"\b(ft|st|mt|so)\b", re.IGNORECASE)
_ABBREV_MAP = {"ft": "fort", "st": "saint", "mt": "mount", "so": "south"}

# Cardinal number words → digits (supplements the ordinal map above).
_CARDINAL_MAP: dict[str, str] = {
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
    "eleven": "11", "twelve": "12", "thirteen": "13", "fourteen": "14",
    "fifteen": "15", "sixteen": "16", "seventeen": "17",
    "eighteen": "18", "nineteen": "19", "twenty": "20",
}
_CARDINAL_RE = re.compile(
    r"\b(" + "|".join(_CARDINAL_MAP.keys()) + r")\b",
)


def _expand_compass(s: str) -> str:
    def _repl(m: re.Match) -> str:
        tok = m.group(0).lower()
        return " " + _COMPASS_MAP.get(tok, tok)
    return _COMPASS_ABBR_RE.sub(_repl, s)


def _normalize_name(s: str) -> str:
    """Normalize a bare precinct name."""
    s = s.lower().strip()
    s = re.sub(r"\(.*?\)", " ", s)              # strip parenthetical content
    s = _SEQ_PREFIX_RE.sub("", s)               # strip sequence prefix
    s = _ORDINAL_RE.sub(r"\1", s)               # 1st→1, 2nd→2, 3rd→3
    s = _WRITTEN_ORD_RE.sub(                    # First→1, Second→2, …
        lambda m: _WRITTEN_ORDINALS[m.group(0)], s,
    )
    s = _CARDINAL_RE.sub(                       # One→1, Eight→8, …
        lambda m: _CARDINAL_MAP[m.group(0)], s,
    )
    s = _DOTTED_COMPASS_RE.sub(                 # E.→east, N.→north (before punct strip)
        lambda m: _DOTTED_COMPASS_MAP[m.group(1).lower()], s,
    )
    s = _ABBREV_RE.sub(                         # ft→fort, st→saint, mt→mount, so→south
        lambda m: _ABBREV_MAP[m.group(0)], s,
    )
    s = _STRIP_WORDS_RE.sub(" ", s)             # strip precinct/pct/ward/etc.
    s = re.sub(r"[_-]", " ", s)                 # underscores & hyphens → spaces
    s = re.sub(r"[^\w\s]", " ", s)              # remaining non-word chars
    s = _expand_compass(s)                      # compass expansion
    s = re.sub(r"\bw(?=\d)", "", s)             # W+digit ward abbreviation (no space — W3 not W 5)
    s = re.sub(r"([a-z])(\d)", r"\1 \2", s)     # split letter-digit: cv01→cv 01
    s = re.sub(r"(\d)([a-z])", r"\1 \2", s)     # split digit-letter: 10a→10 a
    s = _LEADING_ZEROS_RE.sub(r"\1", s)         # strip leading zeros
    s = re.sub(r"(\d)\s+d\s+(\d)", r"\1 \2", s)  # "d" between digits (district abbrev)
    s = re.sub(r"([a-z])\s+d\s+(\d)", r"\1 \2", s)  # "d" after name before digit
    s = re.sub(r"([a-z])\s+0\s+(\d)", r"\1 \2", s)  # placeholder 0 between name+digit
    s = re.sub(r"\be\b", "east", s)             # bare single-letter compass
    s = re.sub(r"\bn\b", "north", s)
    s = re.sub(r"\bs\b", "south", s)
    s = re.sub(r"\bw\b", "west", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _extract_numeric_id(s: str) -> str | None:
    """Extract a single numeric ID from a precinct name.

    Returns a canonical numeric string only when the name is
    essentially *just* a number (possibly decorated with a short
    label like "P1" or "Precinct 1").  Names with long non-numeric
    tokens (e.g. "EVANSDALE WARD 1") return ``None`` to avoid
    false-positive matches.
    """
    text = s.strip()
    # Leading-number convention: extract the ID when the name starts with
    # a number followed by a letter (building/location name).
    # Matches "01  Grace Fellowship Church", "1 Tri-State Blind", "10 Westminster"
    # but NOT "11 1-A" (next char after space is a digit, not a letter).
    m = re.match(r"^0*(\d+)\s+([A-Za-z])", text)
    if m:
        return m.group(1)
    cleaned = re.sub(
        r"\b(precinct|pct|prec|ward|district|twp|township|county|city"
        r"|no\.?|number|nb|#)\b",
        " ", text, flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\(.*?\)", " ", cleaned)
    cleaned = re.sub(r"[^\w\s]", " ", cleaned)
    # Split letter-digit boundaries so "P1" → "P 1"
    cleaned = re.sub(r"([a-zA-Z])(\d)", r"\1 \2", cleaned)
    cleaned = re.sub(r"(\d)([a-zA-Z])", r"\1 \2", cleaned)
    cleaned = cleaned.strip()
    # After stripping labels, if the result leads with a number it's
    # almost certainly the precinct ID.  Covers "Pct 1- Bellevue Center"
    # → (strip "Pct") → "1  Bellevue Center" → first number is "1".
    m = re.match(r"^0*(\d+)\b", cleaned)
    if m:
        return str(int(m.group(1)))
    tokens = cleaned.split()
    numbers = [t for t in tokens if re.fullmatch(r"\d+", t)]
    non_numbers = [t for t in tokens if not re.fullmatch(r"\d+", t)]
    if not numbers:
        return None
    # Reject when there are long non-numeric tokens — prevents
    # "EVANSDALE 1" from yielding numeric_id "1" but allows "P 1" → "1"
    if len(non_numbers) > 1 or (non_numbers and len(non_numbers[0]) > 2):
        return None
    unique = set(str(int(n)) for n in numbers)
    if len(unique) == 1:
        return unique.pop()
    return None


# ---------------------------------------------------------------------------
# Structural-ID matching: for names that are *purely* digits/letters/separators
# (e.g. Louisiana "01 01" ↔ shapefile "1-1"), decompose into a token tuple
# and compare. Bails out for names containing any English word > 3 chars,
# so it never fires on real place-named precincts.
# ---------------------------------------------------------------------------

_STRUCT_ID_ALLOWED_RE = re.compile(r"^[0-9A-Za-z\s\-_/.]+$")
_STRUCT_ID_TOKEN_RE = re.compile(r"\d+|[A-Za-z]+")


def _structural_key(name: str) -> tuple | None:
    """Decompose a structural precinct ID into a canonical token tuple.

    Returns None when the name contains anything that looks like English
    (any alphabetic token longer than 3 characters), so word-named
    precincts ("Avon", "Bath Twp") are never matched via this path.

    Examples:
        "01 01"      → (('n', 1), ('n', 1))
        "1-1"        → (('n', 1), ('n', 1))      # matches
        "01 002 A"   → (('n', 1), ('n', 2), ('a', 'A'))
        "11 1-A"     → (('n', 11), ('n', 1), ('a', 'A'))
        "Bath A"     → None (word > 3 chars)
        "Ward 1"     → None (word > 3 chars)
    """
    s = name.strip()
    if not s or not _STRUCT_ID_ALLOWED_RE.fullmatch(s):
        return None
    tokens = _STRUCT_ID_TOKEN_RE.findall(s)
    if not tokens:
        return None
    parts: list[tuple[str, int | str]] = []
    for t in tokens:
        if t.isdigit():
            parts.append(("n", int(t)))
        else:
            if len(t) > 3:
                return None
            parts.append(("a", t.upper()))
    return tuple(parts)


def _structural_key_stripped(key: tuple) -> tuple | None:
    """Return ``key`` with any leading ``('n', 0)`` tokens removed.

    Returns None when stripping would leave an empty tuple or when the
    input has no leading zero tokens (caller should use the canonical key).
    A literal '00' ward placeholder in a report ("00 02" → shapefile "2")
    is normalized this way.
    """
    out = key
    while out and out[0] == ("n", 0):
        out = out[1:]
    if not out or out == key:
        return None
    return out


def _normalize_uid(s: str) -> str:
    if "-:-" in s:
        prefix, rest = s.split("-:-", 1)
        return prefix + "-:-" + _normalize_name(rest)
    return _normalize_name(s)


# Pairs of (report-style abbreviation, shapefile-style full word) used to
# disambiguate when normalization collapses "X Borough" and "X Township"
# (and similar) to the same normalized form.  If the report precinct name
# contains the abbreviation and one of the candidate originals contains
# the full word, prefer that candidate.
_PLACE_TYPE_ALIASES = [
    ('twp',     'township'),
    ('twps',    'township'),
    ('boro',    'borough'),
    ('borough', 'borough'),
    ('township', 'township'),
    ('city',    'city'),
    ('village', 'village'),
]


def _disambiguate_by_place_type(
    report_name: str, candidates: list[str],
) -> str | None:
    """
    Pick the single candidate whose place-type word (Township / Borough /
    City / …) matches the one referenced in the report name.  Returns
    None when no unique winner can be identified.
    """
    if len(candidates) < 2:
        return candidates[0] if candidates else None
    rep_lower = report_name.lower()
    rep_tokens = set(re.findall(r"\b[a-z]+\b", rep_lower))
    for abbr, full in _PLACE_TYPE_ALIASES:
        if abbr in rep_tokens:
            hits = [c for c in candidates if full in c.lower()]
            if len(hits) == 1:
                return hits[0]
    return None


def _match_against_candidates(
    report_precincts: list[str],
    candidate_values: list[str],
    fips: str,
) -> list[dict]:
    """Run the full match cascade against a set of candidate names.

    ``candidate_values`` can be PCT values or UNIQUE_ID-derived names —
    this function is candidate-source-agnostic.
    """
    uid_shp: list[str]       = [f"{fips}-:-{p}" for p in candidate_values]
    lower_pct: list[str]     = [p.lower().strip() for p in candidate_values]
    norm_pct_list: list[str] = [_normalize_name(p) for p in candidate_values]
    norm_uid_list: list[str] = [_normalize_uid(u) for u in uid_shp]

    lower_to_orig: dict[str, str | None] = {}
    for lp, cv in zip(lower_pct, candidate_values):
        if lp in lower_to_orig:
            lower_to_orig[lp] = None  # ambiguous
        else:
            lower_to_orig[lp] = cv

    norm_to_orig: dict[str, str | None] = {}
    for np_, cv in zip(norm_pct_list, candidate_values):
        if np_ in norm_to_orig:
            norm_to_orig[np_] = None
        else:
            norm_to_orig[np_] = cv

    norm_uid_to_orig_pct: dict[str, str | None] = {}
    for nu, cv in zip(norm_uid_list, candidate_values):
        if nu in norm_uid_to_orig_pct:
            norm_uid_to_orig_pct[nu] = None
        else:
            norm_uid_to_orig_pct[nu] = cv

    # Structural-ID lookup: pure digit/letter/separator names keyed by their
    # decomposed token tuple. Ambiguous keys are dropped. Each candidate is
    # also indexed under its leading-zero-stripped variant so reports that
    # use a literal "00" ward placeholder match shapefile names without it.
    _struct_to_orig: dict[tuple, str | None] = {}
    for cv in candidate_values:
        sk = _structural_key(cv)
        if sk is None:
            continue
        for variant in (sk, _structural_key_stripped(sk)):
            if variant is None:
                continue
            if variant in _struct_to_orig and _struct_to_orig[variant] != cv:
                _struct_to_orig[variant] = None
            else:
                _struct_to_orig.setdefault(variant, cv)
    struct_to_orig: dict[tuple, str] = {
        k: v for k, v in _struct_to_orig.items() if v is not None
    }

    # Numeric-ID lookup: map extracted number → original candidate value.
    # Only populated for candidates that yield a unique numeric ID.
    # If two candidates share the same numeric ID, drop both (ambiguous).
    _numid_to_orig: dict[str, str | None] = {}
    for cv in candidate_values:
        nid = _extract_numeric_id(cv)
        if nid is not None:
            if nid in _numid_to_orig:
                _numid_to_orig[nid] = None  # ambiguous — mark as unusable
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
        if not row["pct_matched"] and lower_pct_rep in lower_to_orig and lower_to_orig[lower_pct_rep] is not None:
            _fill(row, lower_to_orig[lower_pct_rep], fips, "exact_pct", 100)

        # 3. Normalized UID
        if not row["pct_matched"] and fips and norm_uid_rep in norm_uid_to_orig_pct and norm_uid_to_orig_pct[norm_uid_rep] is not None:
            _fill(row, norm_uid_to_orig_pct[norm_uid_rep], fips, "normalized_uid", 100)

        # 4. Normalized PCT
        if not row["pct_matched"] and norm_pct_rep in norm_to_orig and norm_to_orig[norm_pct_rep] is not None:
            _fill(row, norm_to_orig[norm_pct_rep], fips, "normalized_pct", 100)

        # 4.3. Normalized without leading "of" — handles "Borough of X"
        #       where stripping "borough" orphans "of".  Only try when the
        #       normalized form starts with "of " and the bare form has a
        #       unique candidate match.
        if not row["pct_matched"] and norm_pct_rep.startswith("of "):
            bare = norm_pct_rep[3:]
            if bare in norm_to_orig and norm_to_orig[bare] is not None:
                _fill(row, norm_to_orig[bare], fips, "normalized_pct", 98)
        if not row["pct_matched"] and not norm_pct_rep.startswith("of "):
            of_candidates = [
                i for i, nc in enumerate(norm_pct_list)
                if nc.startswith("of ") and nc[3:] == norm_pct_rep
            ]
            if len(of_candidates) == 1:
                _fill(
                    row,
                    candidate_values[of_candidates[0]],
                    fips, "normalized_pct", 98,
                )

        # 4.5. Prefix match — one normalized name starts the other
        if not row["pct_matched"] and norm_pct_rep and len(norm_pct_rep) >= 3:
            prefix_candidates: list[int] = []
            for i, norm_cand in enumerate(norm_pct_list):
                if not norm_cand or len(norm_cand) < 3:
                    continue
                shorter, longer = (
                    (norm_pct_rep, norm_cand)
                    if len(norm_pct_rep) <= len(norm_cand)
                    else (norm_cand, norm_pct_rep)
                )
                if len(shorter) >= 4 and longer.startswith(shorter + " "):
                    prefix_candidates.append(i)
            if len(prefix_candidates) == 1:
                _fill(
                    row,
                    candidate_values[prefix_candidates[0]],
                    fips, "prefix_match", 95,
                )

        # 4.7. Numeric suffix match — one numeric ID is a suffix of the other
        if not row["pct_matched"] and norm_pct_rep and len(norm_pct_rep) >= 3:
            rep_digits = norm_pct_rep.replace(" ", "")
            if rep_digits.isdigit():
                suffix_candidates: list[int] = []
                for i, norm_cand in enumerate(norm_pct_list):
                    if not norm_cand or len(norm_cand) < 3:
                        continue
                    cand_digits = norm_cand.replace(" ", "")
                    if not cand_digits.isdigit():
                        continue
                    if cand_digits == rep_digits:
                        continue
                    shorter, longer = (
                        (rep_digits, cand_digits)
                        if len(rep_digits) <= len(cand_digits)
                        else (cand_digits, rep_digits)
                    )
                    if len(shorter) >= 3 and longer.endswith(shorter):
                        suffix_candidates.append(i)
                if len(suffix_candidates) == 1:
                    _fill(
                        row,
                        candidate_values[suffix_candidates[0]],
                        fips, "suffix_match", 95,
                    )

        # 5. Numeric ID — extract the precinct number from both sides
        if not row["pct_matched"] and numid_to_orig:
            report_nid = _extract_numeric_id(pct_report)
            if report_nid and report_nid in numid_to_orig:
                _fill(row, numid_to_orig[report_nid], fips, "numeric_id", 95)

        # 5.5. Structural ID — pure digit/letter/separator decomposition.
        # Catches Louisiana "01 01" ↔ "1-1" (same token tuple) without
        # touching word-named precincts. Also tries a leading-zero-stripped
        # variant so "00 02" matches a shapefile "2".
        if not row["pct_matched"] and struct_to_orig:
            rep_sk = _structural_key(pct_report)
            if rep_sk is not None:
                for k in (rep_sk, _structural_key_stripped(rep_sk)):
                    if k is None:
                        continue
                    if k in struct_to_orig:
                        _fill(row, struct_to_orig[k], fips, "structural_id", 98)
                        break

        # 6 & 7. Fuzzy (skip when normalized name is too short — high false-positive risk)
        if not row["pct_matched"] and len(norm_pct_rep) >= 4:
            _fuzzy_match(
                row, pct_report, uid_report, norm_pct_rep,
                uid_shp, norm_pct_list, candidate_values, norm_to_orig, fips,
            )

        rows.append(row)

    _enforce_one_to_one(rows)
    return rows


def _enforce_one_to_one(rows: list[dict]) -> None:
    """Deduplicate: when multiple report precincts claim the same shapefile
    precinct, keep only the highest-confidence match and clear the rest."""
    from collections import defaultdict
    claims: dict[str, list[int]] = defaultdict(list)
    for i, r in enumerate(rows):
        pct = r.get("pct_matched", "")
        if pct and r["match_method"] != "admin_bucket":
            claims[pct].append(i)
    for pct, indices in claims.items():
        if len(indices) <= 1:
            continue
        best_idx = max(indices, key=lambda i: (
            1 if rows[i]["match_method"] in _EXACT_LIKE_METHODS else 0,
            float(rows[i]["confidence"]) if rows[i]["confidence"] != "" else 0,
        ))
        for i in indices:
            if i != best_idx:
                rows[i]["pct_matched"] = ""
                rows[i]["unique_id_matched"] = ""
                rows[i]["match_method"] = "none"
                rows[i]["confidence"] = ""
                rows[i]["notes"] = f"Cleared: shapefile '{pct}' already claimed by higher-confidence match"


def _score_run(rows: list[dict]) -> tuple[float, float]:
    """Score a match run: (weighted matched count, weighted confidence sum).

    Fuzzy matches count at half weight so a run dominated by low-quality
    fuzzy hits cannot beat one with fewer but higher-quality matches.
    """
    weighted = 0.0
    total_conf = 0.0
    for r in rows:
        if r["pct_matched"] and r["match_method"] != "admin_bucket":
            w = 0.5 if r["match_method"] in _FUZZY_METHODS else 1.0
            weighted += w
            conf = r["confidence"]
            total_conf += (float(conf) if conf != "" else 0) * w
    return weighted, total_conf


_FUZZY_METHODS = {"fuzzy_uid", "fuzzy_pct"}


def score_match_df(match_df: pd.DataFrame) -> tuple[float, float]:
    """Score a match DataFrame for comparison between matching runs.

    Returns (weighted_matched, total_conf).  Fuzzy matches count as 0.5
    so a run full of garbage fuzzy hits cannot beat one with fewer but
    higher-quality exact/normalized matches.
    """
    weighted = 0.0
    total_conf = 0.0
    for _, r in match_df.iterrows():
        if r["pct_matched"] and r["match_method"] != "admin_bucket":
            method = r["match_method"]
            weight = 0.5 if method in _FUZZY_METHODS else 1.0
            weighted += weight
            conf = r["confidence"]
            if pd.notna(conf):
                total_conf += float(conf) * weight
    return weighted, total_conf


def match_precincts(
    report_names: list[str],
    shapefile_names: list[str],
    fips: str = "",
    unique_ids: list[str] | None = None,
    uid_name_to_pct: dict[str, str] | None = None,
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
    uid_name_to_pct:
        Optional mapping from UID name portions to PCT values. When the
        UID-name run wins, pct_matched values are remapped through this
        dict so results always contain PCT values (needed for geometry
        lookups). Built by the caller from per-feature PCT/UNIQUE_ID pairs.
    """
    if not shapefile_names:
        rows = [
            _empty_row(p, fips, notes="shapefile returned 0 precincts")
            for p in report_names
        ]
        return _to_df(rows)

    # --- Run 1: match against shapefile PCT names ---
    rows_pct = _match_against_candidates(report_names, shapefile_names, fips)

    # --- Run 2: match against UNIQUE_ID name portions (if provided and different) ---
    rows_uid_name: list[dict] | None = None
    uid_names: list[str] = []
    if unique_ids is not None:
        for uid in unique_ids:
            name = uid.split("-:-", 1)[1] if "-:-" in uid else uid
            name = name.strip()
            if name:
                uid_names.append(name)
        uid_names = list(dict.fromkeys(uid_names))  # dedupe, preserve order

        if set(uid_names) != set(shapefile_names) and uid_names:
            rows_uid_name = _match_against_candidates(report_names, uid_names, fips)

    # --- Pick the better run ---
    best_rows = rows_pct
    best_candidates = shapefile_names
    uid_run_won = False
    if rows_uid_name is not None:
        score_pct = _score_run(rows_pct)
        score_uid = _score_run(rows_uid_name)
        if score_uid > score_pct:
            best_rows = rows_uid_name
            best_candidates = uid_names
            uid_run_won = True

    # --- Structural suffix matching: fill remaining gaps ---
    best_rows = _structural_match(best_rows, best_candidates, fips)

    # --- Remap UID names back to PCT values when UID run won ---
    if uid_run_won and uid_name_to_pct:
        for row in best_rows:
            matched = row.get("pct_matched", "")
            if not matched or row["match_method"] == "admin_bucket":
                continue
            if matched in uid_name_to_pct:
                pct_val = uid_name_to_pct[matched]
                row["pct_matched"] = pct_val
                row["unique_id_matched"] = f"{fips}-:-{pct_val}" if fips else pct_val
            else:
                row["pct_matched"] = ""
                row["unique_id_matched"] = ""
                row["match_method"] = "none"
                row["confidence"] = ""
                row["notes"] = f"UID match '{matched}' has no PCT mapping"

    # --- Auto-single: 1 non-admin report + 1 shapefile → force match ---
    # Use best_candidates (the winning run's candidate list) so the filled
    # value lives in the same identifier space as the rest of best_rows.
    # If the UID run won we've already remapped best_rows to PCT — go one
    # step further and fill with the PCT value via uid_name_to_pct.
    non_admin = [r for r in best_rows if r["match_method"] != "admin_bucket"]
    if len(non_admin) == 1 and len(best_candidates) == 1:
        r = non_admin[0]
        if not r["pct_matched"] or r["match_method"] not in _EXACT_LIKE_METHODS:
            fill_val = best_candidates[0]
            if uid_run_won and uid_name_to_pct:
                fill_val = uid_name_to_pct.get(fill_val, fill_val)
            _fill(r, fill_val, fips, "auto_single", 100)

    df = _to_df(best_rows)
    # Callers use this to decide whether to expose UID labels to the UI:
    # if the PCT run won, showing UID codes is apples-to-oranges.
    df.attrs["uid_run_won"] = uid_run_won
    return df


def merge_match_runs(
    df_a: pd.DataFrame,
    df_b: pd.DataFrame,
    key_a_to_b: dict[str, str],
    fips: str = "",
) -> pd.DataFrame:
    """Merge two match-run DataFrames row-by-row, keeping the better result.

    ``df_a`` rows are keyed by ``precinct_report`` using the primary identifier
    (e.g. SOS name).  ``df_b`` rows use an alternate identifier (e.g. precinct
    code).  ``key_a_to_b`` maps primary → alternate key.

    For each row the higher-quality match wins: any match > no match;
    exact/normalized > fuzzy; higher confidence > lower (ties go to ``df_a``).
    The winner's ``precinct_report`` / ``unique_id_report`` are always set to
    ``df_a``'s key so callers always see the primary identifier.

    ``_enforce_one_to_one`` is applied once after merging so cross-run conflicts
    (two precincts claiming the same shapefile PCT via different runs) are resolved.
    """
    b_by_key: dict[str, dict] = {
        row["precinct_report"]: row for _, row in df_b.iterrows()
    }

    merged: list[dict] = []
    for _, a_row in df_a.iterrows():
        a_key = a_row["precinct_report"]
        b_key = key_a_to_b.get(a_key, "")
        b_row = b_by_key.get(b_key)

        if b_row is None or not _b_is_better(dict(a_row), dict(b_row)):
            merged.append(dict(a_row))
        else:
            chosen = dict(b_row)
            chosen["precinct_report"] = a_key
            chosen["unique_id_report"] = f"{fips}-:-{a_key}" if fips else a_key
            merged.append(chosen)

    _enforce_one_to_one(merged)
    return _to_df(merged)


def _b_is_better(a: dict, b: dict) -> bool:
    """Return True if b is a strictly better match result than a."""
    a_matched = bool(a.get("pct_matched"))
    b_matched = bool(b.get("pct_matched"))
    if b_matched and not a_matched:
        return True
    if not b_matched:
        return False
    # Both matched — compare quality
    a_fuzzy = a.get("match_method") in _FUZZY_METHODS
    b_fuzzy = b.get("match_method") in _FUZZY_METHODS
    a_conf = int(a["confidence"]) if a["confidence"] not in ("", None) else 0
    b_conf = int(b["confidence"]) if b["confidence"] not in ("", None) else 0
    if not b_fuzzy and a_fuzzy:
        return True   # b is exact/normalized, a is fuzzy
    if b_fuzzy and not a_fuzzy:
        return False  # a is exact/normalized, b is fuzzy
    return b_conf > a_conf  # ties go to a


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
        resolved = norm_to_orig.get(matched_norm)
        if resolved is None:
            # Ambiguous normalization: two or more shapefile PCTs collapse
            # to the same normalized form (e.g. "Berlin Borough …" and
            # "Berlin Township …" both → "berlin …").  Find every original
            # PCT that maps to the matched_norm.  If the REPORT name
            # contains a distinguishing token like Twp/Township or
            # Boro/Borough, use it to disambiguate; otherwise surface the
            # candidates in fuzzy_candidate_2/3 for editor review (never
            # emit the normalized form itself as a phantom PCT).
            originals = [
                cv for np_, cv in zip(norm_pct_list, pct_values)
                if np_ == matched_norm
            ]
            picked = _disambiguate_by_place_type(pct_report, originals)
            if picked:
                _fill(row, picked, fips, "fuzzy_pct", best_pct_score)
                _add_fuzzy_candidates(row, best_pct_res, uid=False, norm_map=norm_to_orig)
            else:
                all_cands: list[tuple[float, str]] = []
                seen: set[str] = set()
                for cand_norm, cand_score, *_ in best_pct_res:
                    for np_, cv in zip(norm_pct_list, pct_values):
                        if np_ == cand_norm and cv not in seen:
                            all_cands.append((cand_score, cv))
                            seen.add(cv)
                if all_cands:
                    row["fuzzy_candidate_2"] = f"{all_cands[0][1]} ({all_cands[0][0]:.0f})"
                if len(all_cands) > 1:
                    row["fuzzy_candidate_3"] = f"{all_cands[1][1]} ({all_cands[1][0]:.0f})"
        else:
            _fill(row, resolved, fips, "fuzzy_pct", best_pct_score)
            _add_fuzzy_candidates(row, best_pct_res, uid=False, norm_map=norm_to_orig)
            _refuse_if_ambiguous_numeric_tail(
                row, pct_report, best_pct_res, norm_pct_list, pct_values,
            )

    else:
        all_cands = []
        if best_pct_res:
            r0 = norm_to_orig.get(best_pct_res[0][0])
            all_cands.append(
                (best_pct_res[0][1], r0 if r0 is not None else best_pct_res[0][0])
            )
        if len(best_pct_res) > 1:
            r1 = norm_to_orig.get(best_pct_res[1][0])
            all_cands.append(
                (best_pct_res[1][1], r1 if r1 is not None else best_pct_res[1][0])
            )
        all_cands.sort(reverse=True)
        if all_cands:
            row["fuzzy_candidate_2"] = f"{all_cands[0][1]} ({all_cands[0][0]:.0f})"
        if len(all_cands) > 1:
            row["fuzzy_candidate_3"] = f"{all_cands[1][1]} ({all_cands[1][0]:.0f})"


_NUM_TOKEN_RE = re.compile(r"\d+")


def _numeric_multiset(name: str) -> tuple[int, ...]:
    """Sorted tuple of integers extracted from the *normalized* name.

    Goes through ``_normalize_name`` first so cardinal/ordinal words
    ("Three" → 3) count alongside digit tokens.
    """
    return tuple(sorted(int(n) for n in _NUM_TOKEN_RE.findall(_normalize_name(name))))


def _refuse_if_ambiguous_numeric_tail(
    row: dict,
    pct_report: str,
    best_pct_res: list[tuple],
    norm_pct_list: list[str],
    pct_values: list[str],
) -> bool:
    """Clear a just-committed fuzzy match when the choice is structurally
    undecidable on numeric tokens.

    Triggers when:
      * the report has at least one numeric token (e.g. "District 11"); AND
      * ≥2 of the top fuzzy candidates each contain a multiset of numbers
        that is a SUPERSET of the report's numeric multiset; AND
      * those candidates disagree among themselves on the extra numbers
        (i.e. the report doesn't supply enough info to disambiguate).

    In that case, blank the match and surface the candidates in
    fuzzy_candidate_2/3 instead.  Returns True if the match was cleared.
    """
    rep_nums = _numeric_multiset(pct_report)
    if not rep_nums or not best_pct_res:
        return False

    rep_ms = sorted(rep_nums)
    contenders: list[str] = []
    contender_extras: list[tuple[int, ...]] = []
    for cand_norm, _score, *_ in best_pct_res[:3]:
        # Resolve normalized form back to one or more original PCT values.
        for np_, cv in zip(norm_pct_list, pct_values):
            if np_ != cand_norm:
                continue
            cand_nums = sorted(_numeric_multiset(cv))
            # cand must be a strict superset of rep_ms
            tmp = list(cand_nums)
            ok = True
            for n in rep_ms:
                if n in tmp:
                    tmp.remove(n)
                else:
                    ok = False
                    break
            if ok and tmp:  # leftover = extra numbers not in report
                if cv not in contenders:
                    contenders.append(cv)
                    contender_extras.append(tuple(tmp))

    if len(contenders) < 2:
        return False
    # Differ on the extras?
    if len(set(contender_extras)) < 2:
        return False

    # Clear the match; surface contenders.
    row["pct_matched"] = ""
    row["unique_id_matched"] = ""
    row["match_method"] = "none"
    row["confidence"] = ""
    row["notes"] = (
        "Ambiguous: report lacks the structural token(s) needed to pick "
        "between candidates with identical numeric tail."
    )
    if len(contenders) >= 1:
        row["fuzzy_candidate_2"] = contenders[0]
    if len(contenders) >= 2:
        row["fuzzy_candidate_3"] = contenders[1]
    return True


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


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _is_admin_bucket(name: str) -> bool:
    return is_admin_bucket(name)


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
