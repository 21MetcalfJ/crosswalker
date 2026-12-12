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

import contextlib
import logging
import os
import re

import pandas as pd
from rapidfuzz import fuzz, process

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Administrative ballot-bucket vocabulary (inlined from 2026-pipeline
# shared/admin_buckets.py so this package stays standalone).
# ---------------------------------------------------------------------------
_ADMIN_BUCKET_RE = re.compile(
    # "failsafe" is SC's own term for a ballot cast by a voter whose
    # registration record is out of date; SC reports it as a countywide
    # pseudo-precinct ("Failsafe", "Failsafe Provisional") exactly like an
    # absentee bucket. Without it, "Failsafe" fuzzy-matches a real polygon.
    r"\b(provisional|prov|failsafe|mail[\s-]?ballot|mail[\s-]?in|vbm|absentee|abs|overseas|uocava|"
    r"military|federal|challenged?|challenge|nonpartisan|"
    r"curbside|emergency|late[\s-]?abs|rejected|ballot[\s-]?on[\s-]?demand|bod|"
    r"early[\s-]?vot(?:ing|e|er)?|one[\s-]?stop|advance[\s-]?vot(?:ing|e)?|"
    r"in[\s-]?person[\s-]?early|ev|trans(?:fer)?)\b",
    re.IGNORECASE,
)

_ADMIN_DISTRICT_RE = re.compile(
    r"\b(?:\d+(?:st|nd|rd|th)?\s*congress(?:ional)?|cd\s*\d+|"
    r"\d+(?:st|nd|rd|th)?\s*cd)\b",
    re.IGNORECASE,
)


def is_admin_bucket(name: str) -> bool:
    """True if ``name`` is an administrative ballot bucket (Early Voting,
    Provisional, Absentee, Federal CD 10, …) rather than a real precinct."""
    if not name:
        return False
    return bool(_ADMIN_BUCKET_RE.search(name) or _ADMIN_DISTRICT_RE.search(name))


# No-op tracing stand-in for shared.perf.timed. Keeps the @_timed(...) decorator
# at matcher.match_precincts callable without the pipeline's perf logger.
@contextlib.contextmanager
def _timed_cm(_label: str, _meta: dict | None = None):
    yield


def _timed(label: str, meta: dict | None = None):
    def _wrap(fn):
        return fn
    return _wrap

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

# Both sides, OH Cuyahoga:  "BEDFORD -01-A" (ENR), "BEDFORD-01-A" (shapefile) → ("BEDFORD", "1", "A")
_STRUCT_HYPHEN_WARD_RE = re.compile(r"^([A-Z][A-Z .']*?)\s*-\s*(\d+)-([A-Z])$")

# Shapefile side, OH Cuyahoga (2026-10-31, the town names became codes):  "BEHT01A" → ("BEHT", "1", "A"),
# "BCHWD00A" → ("BCHWD", "0", "A"). Exactly two ward digits, so a plain "PCT12" doesn't parse.
_STRUCT_SHP_FUSED_RE = re.compile(r"^([A-Z]+?)(\d{2})([A-Z])$")

# A leading sequence number, OH Summit's ENR "001 AKRON 1-A" / "316 BATH TWP A": left on, every precinct was its
# own group ("001 AKRON", "002 AKRON", ...) and no group could pair with the shapefile's "AK".
_STRUCT_SEQ_RE = re.compile(r"^\d{1,3}\s+(?=[A-Z])")


def _parse_structural(name: str) -> tuple[str, str | None, str | None]:
    """Decompose a precinct name into (municipality, ward, letter).

    Returns (name, None, None) if the name doesn't match any pattern.
    Ward is "" for letter-only suffixes (e.g. "BATH TWP A").
    """
    name = name.strip()
    for text in dict.fromkeys((_STRUCT_SEQ_RE.sub("", name), name)):     # without the sequence number first
        for pat in (_STRUCT_HYPHEN_WARD_RE, _STRUCT_RPT_RE, _STRUCT_SHP_RE, _STRUCT_SHP_FUSED_RE):
            m = pat.match(text)
            if m:
                return m.group(1).strip(), str(int(m.group(2))), m.group(3)
        for pat in (_STRUCT_RPT_NOWARD_RE, _STRUCT_SHP_NOWARD_RE):
            m = pat.match(text)
            if m:
                return m.group(1), "", m.group(2)
    return name, None, None


def _exact_key(s: str) -> str:
    """The exact-PCT match key: case, runs of spaces and spaces around hyphens don't count. OH Cuyahoga's ENR writes
    "BEDFORD -01-A" for the shapefile's "BEDFORD-01-A"; the normalized match can't stand in, because stripping
    "heights" there makes BEDFORD and BEDFORD HEIGHTS look alike."""
    return re.sub(r"\s*-\s*", "-", re.sub(r"\s+", " ", s.lower().strip()))


def _make_suffix(ward: str | None, letter: str | None) -> str | None:
    if ward is None:
        return None
    return f"{ward}-{letter}" if ward else letter


_EXACT_LIKE_METHODS = {
    "exact_uid", "exact_pct", "normalized_uid", "normalized_pct",
    "auto_single", "prefix_match", "suffix_match", "concatenated_id", "numeric_id",
    "structural_id",
}


_GROUP_GENERIC = frozenset({"exclave", "enclave", "part", "rural", "split", "of", "the"})


def _groups_compatible(rpt_group: str, shp_group: str) -> bool:
    """Whether two structural group names can name the same place.

    Applied only when the shared suffix set has ONE element.  A single
    shared letter is weak evidence: KS Cowley's "Bolton West Enclave" {A}
    paired with "Arkansas City Ward 1 D Exclave" {A}, and Montgomery's "Caney
    Ward 4 Exclave" {B} with "Sycamore Township H12", all at confidence 98.
    A whole set lining up ({A,B,C,D}, {1-A..4-A}) is strong evidence by itself,
    and OH Summit "NFLD CTR TWP" / "NOFI", Lorain "SHEF. LAKE CITY" / "SLC" and
    MT Missoula's renamed "FRONT 100" / "LOWELL 100" all depend on it.  The names must share a distinctive word, or one must
    abbreviate the other -- OH's "AKRON 1-A" against "AK01-A" is exactly that
    and is the case this rule exists for.
    """
    ta = {t for t in _normalize_name(rpt_group).split()
          if t.isalpha() and len(t) > 1 and t not in _GROUP_GENERIC}
    tb = {t for t in _normalize_name(shp_group).split()
          if t.isalpha() and len(t) > 1 and t not in _GROUP_GENERIC}
    if not ta or not tb or ta & tb:
        return True
    # An abbreviation: same first letter, and the shorter name's letters in
    # order inside the longer one -- OH Summit's "CF" for "CUYAHOGA FALLS".
    a = re.sub(r"[^a-z]", "", rpt_group.lower())
    b = re.sub(r"[^a-z]", "", shp_group.lower())
    if not a or not b:
        return False
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    return (short[0] == long_[0] and _is_subsequence(short, long_)) or _abbrev_score(rpt_group, shp_group) is not None


def _abbrev_score(rpt_group: str, shp_group: str) -> int | None:
    """How well the shorter group name abbreviates the longer: the most of its letters that can land on the start of
    a word of the longer, or None if it isn't an abbreviation of it (same first letter, letters in order). A trailing
    V may stand for an unwritten "Village" (OH Cuyahoga's "HVV" / "HUNTING VALLEY", "SHV" / "SEVEN HILLS").
    Picks the town among several with the same ward set: "MPHT" is MAPLE HEIGHTS, not MAYFIELD HEIGHTS (no P);
    "HHV" scores 2 on HIGHLAND HILLS (H-ighland H-ills) and "BHV" 2 on BROOKLYN HEIGHTS, 1 on BRATENAHL.
    """
    a = re.sub(r"[^a-z ]", "", rpt_group.lower()).split()
    b = re.sub(r"[^a-z ]", "", shp_group.lower()).split()
    if not a or not b:
        return None
    code, words = ("".join(a), b) if len("".join(a)) <= len("".join(b)) else ("".join(b), a)
    text = "".join(words)
    starts, pos = set(), 0
    for w in words:
        starts.add(pos)
        pos += len(w)
    # The V is unwritten only when the name gives no place type: OH Summit's "NFLV" is NORTHFIELD VILL, not
    # NFLD CTR TWP
    unwritten_v = code.endswith("v") and len(code) > 2 and not set(words) & {"twp", "township", "city", "vill", "village"}
    for c in dict.fromkeys((code, code[:-1] if unwritten_v else code)):
        if c[0] != text[0]:
            continue
        # best[j]: most word starts for the letters placed so far, the last one at text[j]
        best = [1 if j == 0 else None for j in range(len(text))]
        for ch in c[1:]:
            nxt, run = [None] * len(text), None
            for j in range(len(text)):
                if run is not None and text[j] == ch:
                    nxt[j] = run + (j in starts)
                if best[j] is not None and (run is None or best[j] > run):
                    run = best[j]
            best = nxt
        hits = [v for v in best if v is not None]
        if hits:
            return max(hits)
    return None


_EXACT_ASSIGNMENT_MAX = 12


def _best_assignment(scores: list[list[tuple]], allowed: list[list[bool]]) -> list[tuple[int, int]]:
    """One-to-one (row, column) pairs: the most pairs, then the highest summed score (tuples add element-wise).

    Exact for up to _EXACT_ASSIGNMENT_MAX columns; greedy best-first above that. Greedy took the first of two equal
    scores: OH Cuyahoga's "MAPLE HEIGHTS" took "MAHT" (an abbreviation of both), leaving MAYFIELD HEIGHTS "MPHT".
    """
    n_r, n_s = len(scores), len(scores[0]) if scores else 0
    if n_s > _EXACT_ASSIGNMENT_MAX:
        pairs = sorted(((scores[ri][si], ri, si) for ri in range(n_r) for si in range(n_s) if allowed[ri][si]),
                       reverse=True)
        used_r, used_s, out = set(), set(), []
        for _, ri, si in pairs:
            if ri not in used_r and si not in used_s:
                used_r.add(ri)
                used_s.add(si)
                out.append((ri, si))
        return out
    width = len(scores[0][0]) if n_s else 0
    best = {0: ((0,) + (0,) * width, [])}          # mask of used columns -> (count, *score sums), pairs
    for ri in range(n_r):
        nxt = dict(best)                                # this row left unpaired
        for mask, (val, pairs) in best.items():
            for si in range(n_s):
                if mask & (1 << si) or not allowed[ri][si]:
                    continue
                v = (val[0] + 1,) + tuple(a + b for a, b in zip(val[1:], scores[ri][si]))
                m = mask | (1 << si)
                if m not in nxt or v > nxt[m][0]:
                    nxt[m] = (v, pairs + [(ri, si)])
        best = nxt
    return max(best.values(), key=lambda x: x[0])[1]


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
        candidates = [sg for sg in suffix_to_shp.get(rset, [])
                      if sg not in matched_shp
                      and (len(rset) > 1 or _groups_compatible(rg, sg))]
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
        candidates = [sg for sg in suffix_to_shp.get(rset, [])
                      if sg not in matched_shp
                      and (len(rset) > 1 or _groups_compatible(rg, sg))]
        if len(candidates) >= 2:
            ambiguous_rpt[rset].append(rg)

    for rset, rgroups in ambiguous_rpt.items():
        sgroups = [sg for sg in suffix_to_shp.get(rset, []) if sg not in matched_shp]
        if len(rgroups) != len(sgroups):
            continue

        # Score each pairing: how well one name abbreviates the other first, then fuzzy similarity. Fuzzy alone paired
        # OH Cuyahoga's codes by chance: "BAY VILLAGE", "BROOK PARK", "PARMA HEIGHTS" all have the ward set of
        # "BAYV", "BRPK", "PAHT"
        scores: list[list[tuple]] = []
        for rg in rgroups:
            row_scores = []
            for sg in sgroups:
                ab = _abbrev_score(rg, sg)
                row_scores.append((-1 if ab is None else ab, fuzz.ratio(rg.lower(), sg.lower())))
            scores.append(row_scores)

        allowed = [[len(rset) > 1 or _groups_compatible(rg, sg) for sg in sgroups] for rg in rgroups]
        assignments = [(rgroups[ri], sgroups[si]) for ri, si in _best_assignment(scores, allowed)]

        for rg, sg in assignments:
            matched_shp.add(sg)
            for suffix, rpt_name in rpt_groups[rg].items():
                shp_name = shp_groups[sg].get(suffix)
                if shp_name:
                    mapping[rpt_name] = shp_name

    # Pass 3: ward sets that nearly agree, when one name abbreviates the other -- OH Cuyahoga's "CLEVELAND" has 254
    # precincts, the shapefile's "CLEVE" 253. Only the suffixes both have are matched.
    done_rpt = {g for g in rpt_groups if any(n in mapping for n in rpt_groups[g].values())}
    pairs3 = []
    for rg, rsuffixes in rpt_groups.items():
        if rg in done_rpt or len(rsuffixes) < 2:
            continue
        rset = set(rsuffixes)
        for sg, ssuffixes in shp_groups.items():
            if sg in matched_shp or len(ssuffixes) < 2:
                continue
            jac = len(rset & set(ssuffixes)) / len(rset | set(ssuffixes))
            ab = _abbrev_score(rg, sg)
            if jac >= 0.8 and ab is not None:
                pairs3.append((jac, ab, rg, sg))
    pairs3.sort(key=lambda x: (x[0], x[1]), reverse=True)
    for _, _, rg, sg in pairs3:
        if rg in done_rpt or sg in matched_shp:
            continue
        done_rpt.add(rg)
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


# The admin-bucket vocabulary moved to ``shared.admin_buckets`` so that
# statewide parsers can label buckets whose source names carry no vocabulary
# word (NC early-voting sites are named "DALLAS", "LIBRARY", "BOE OFFICE").
# Re-exported here so every existing caller keeps working — and so the two
# sides never drift apart into parallel regexes.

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
    # "Voting District" is one label phrase, not "voting" + a strippable
    # "district": KS26P.zip suffixes it onto ~1,900 PCTs ("Collyer Township
    # Voting District") whose results say "Collyer Township", and stripping
    # only "district" left a "voting" that blocked every normalized match.
    r"\b(voting\s+districts?|vtd"
    r"|precinct|pct|prec|ward|district|dist|township|twp|twps|twsp|county|city"
    r"|borough|boro|plantation|plt|heights|hts|village|vlg"
    r"|election|suppressed"
    r"|no\.?|number|nb)\b",
    re.IGNORECASE,
)
_LEADING_ZEROS_RE = re.compile(r"\b0+(\d)")

# Sequence-number prefix: 1-3 digits followed by whitespace or a hyphen
# (when 3+ word chars follow) at the start of the name.
_SEQ_PREFIX_RE = re.compile(r"^\d{1,3}(?:\s+(?=\S)|-(?=\w{3}))")

#: "<sequence>-<precinct number>-<PLACE>", CA San Diego: "0001-100000-SAN PASQUAL" -> ("100000", "SAN PASQUAL").
_SEQ_ID_PLACE_RE = re.compile(r"^\d{1,4}-(\d{3,})-([A-Za-z][A-Za-z .'/&-]*)$")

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


#: A precinct number that has been through a float: ``110.0``, ``Precinct 20.0``.
#: Only a **zero** fractional part -- ``100.2`` and ``1.03`` are real
#: sub-precincts and must survive.  See :func:`_normalize_name`.
_FLOAT_ZERO_TAIL_RE = re.compile(r"(?<=\d)\.0+(?!\d)")


def _normalize_name(s: str) -> str:
    """Normalize a bare precinct name."""
    s = s.lower().strip()
    # 🔑 Drop a zero fractional part BEFORE punctuation becomes whitespace.
    #
    # Otherwise "PRECINCT 110.0" normalises to "110 0", which scores **75
    # against both "100" and "110"** -- an exact match turned into a coin
    # flip, and then one-to-one enforcement clears whichever row lost.  That
    # is how Miami-Dade came back 281 of 772 matched with 476 shapefile
    # precincts unclaimed: its own VR export writes every precinct number as
    # a float.  Florida's shapefile does the same in 14 counties
    # ("Precinct 20.0"), so both sides can carry it.
    #
    # Deliberately only a zero fraction: Miami-Dade's "100.2".."100.6" and
    # Monroe's "1.03" are genuine sub-precincts, and collapsing those would
    # merge distinct units.
    s = _FLOAT_ZERO_TAIL_RE.sub("", s)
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
    # 🔑 Strip label words AGAIN, now that the splits above have created the
    # word boundaries they need.  "PCT101" has none -- `\bpct\b` cannot see a
    # boundary between "PCT" and "101" -- so the first pass leaves it, and
    # Collier's 67 precincts matched "Precinct 101" only by *fuzzy* at
    # confidence 88 instead of exactly.  Fuzzy at 88 across a county of
    # three-digit precinct numbers is a coin toss waiting to happen.
    #
    # Additive and idempotent: this pass can only remove more label words, and
    # it is skipped when doing so would leave nothing behind.
    _restripped = re.sub(r"\s+", " ", _STRIP_WORDS_RE.sub(" ", s)).strip()
    if _restripped:
        s = _restripped
    s = _LEADING_ZEROS_RE.sub(r"\1", s)         # strip leading zeros
    s = re.sub(r"(\d)\s+d\s+(\d)", r"\1 \2", s)  # "d" between digits (district abbrev)
    s = re.sub(r"([a-z])\s+d\s+(\d)", r"\1 \2", s)  # "d" after name before digit
    # Placeholder 0 between a name and a number ("smith 0 5").  A WORD, not a
    # letter: TX Dallas "32A0-01" is precinct 32A0 split 01, and reading its 0
    # as a placeholder made it "32A1", a confident wrong answer.
    s = re.sub(r"\b([a-z]{2,})\s+0\s+(\d)", r"\1 \2", s)
    s = re.sub(r"\be\b", "east", s)             # bare single-letter compass
    s = re.sub(r"\bn\b", "north", s)
    s = re.sub(r"\bs\b", "south", s)
    s = re.sub(r"\bw\b", "west", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


_DIGIT_RUN_RE = re.compile(r"\d+")

#: Words that say what kind of piece a precinct is, not which one.
_NON_DISTINCTIVE = frozenset({
    "exclave", "enclave", "part", "rural", "split", "of", "the", "and", "x",
})


def _name_words(name: str) -> set[str]:
    """A name's distinctive words: alphabetic, two letters or more, after normalizing.

    A token glued to digits is a code, not a word: Maricopa's UNIQUE_IDs are
    ``MC0001``, and reading ``MC`` as a place blanked 935 correct rows.
    """
    words_only = " ".join(
        t for t in re.split(r"[^0-9A-Za-z']+", str(name)) if t and not re.search(r"\d", t)
    )
    return {
        t for t in _normalize_name(words_only).split()
        if t.isalpha() and len(t) > 1 and t not in _NON_DISTINCTIVE
    }


def _words_agree(a: str, b: str) -> bool:
    """Same word, one a prefix of the other, or one an abbreviation of the other
    (``cin``/``cincinnati``, ``mtn``/``mountain``)."""
    if a == b or a.startswith(b) or b.startswith(a):
        return True
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    return short[0] == long_[0] and _is_subsequence(short, long_)


def _names_contradict(report: str, candidate: str) -> bool:
    """Both names carry place words and no word of one agrees with any of the other.

    A shared number is no evidence when the words disagree: ID Custer reports
    ``001 Challis`` and ``004 Round Valley II`` -- the leading number is a
    sequence number, and numeric_id read it as the precinct, sending Challis to
    ``Round Valley 1`` and Round Valley to ``Challis 1`` (16 rows across two
    elections, all at 95).  AR St. Francis ``FC Ward 1`` (Forrest City) took
    ``01 - Hughes Ward 1`` the same way.
    """
    wa, wb = _name_words(report), _name_words(candidate)
    if not wa or not wb:
        return False
    return not any(_words_agree(x, y) for x in wa for y in wb)


_LEADING_NUMBER_RE = re.compile(
    r"^\W*(?:(?:precinct|pct|prec|ward|no|number)\.?\s*)*#?\s*\d", re.I)


def _leads_with_number(name: str) -> bool:
    """``001 Challis``, ``Pct 2 - FC/JF`` lead with their number; ``Challis 1`` doesn't."""
    return bool(_LEADING_NUMBER_RE.match(str(name)))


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


_EMBED_SPLIT_RE = re.compile(r"[\s\-_/.]+")


def _structural_token_run(tokens: list[str]) -> tuple:
    """Longest leading run of ``tokens`` that are each a single structural token.

    A token qualifies when ``_structural_key`` reads it as exactly one part --
    a number, or an alphabetic run of at most three characters.  The run stops
    at the first real word, which is what keeps ``7-1 City of Torrington``
    from swallowing ``of`` (two characters, and so a legal token) along with
    the rest of the label.
    """
    out: list[tuple] = []
    for t in tokens:
        k = _structural_key(t)
        if k is None or len(k) != 1:
            break
        out.append(k[0])
    return tuple(out)


def _embedded_structural_keys(name: str) -> list[tuple]:
    """Structural keys of the leading and trailing ID runs inside ``name``.

    A shapefile label often decorates the precinct's ID with a place name, and
    which end the ID sits on is a per-county habit: Wyoming's Johnson County
    writes ``3-1 Northwest Buffalo`` and its Fremont County writes
    ``Lander 1-1``.  Both are returned so a report that is *only* the ID can
    reach either.

    Returns ``[]`` when the whole name is the ID -- ``_structural_key`` already
    covers that -- so this never competes with the exact structural path.
    """
    tokens = [t for t in _EMBED_SPLIT_RE.split(name.strip()) if t]
    if len(tokens) < 2:
        return []
    keys: list[tuple] = []
    lead = _structural_token_run(tokens)
    trail = tuple(reversed(_structural_token_run(list(reversed(tokens)))))
    for k in (lead, trail):
        if k and len(k) < len(tokens) and k not in keys:
            keys.append(k)
    return keys


def _split_leading_structural_id(name: str) -> tuple[str, str] | None:
    """``"2-1 Auburntown"`` -> ``("2-1", "Auburntown")``, or None.

    The mirror image of :func:`_embedded_structural_keys`: here it is the
    *report* that carries the ID and the shapefile that does not.
    """
    tokens = [t for t in _EMBED_SPLIT_RE.split(name.strip()) if t]
    if len(tokens) < 2:
        return None
    n = len(_structural_token_run(tokens))
    if n == 0 or n == len(tokens):
        return None
    return " ".join(tokens[:n]), " ".join(tokens[n:])


#: An abbreviation must keep at least this many characters to stand in for a
#: word.  "BA" for "BAPTIST" is a coincidence; "BAPT" is an abbreviation.
_MIN_ABBREV_CHARS = 3
#: At least one aligned token must be this long, so a run of bare numbers and
#: initials cannot carry a match on its own.
_MIN_REAL_WORD_CHARS = 4


def _tokens_align(short: list[str], long: list[str]) -> bool:
    """True when each token of ``short`` equals or abbreviates its partner.

    ``short`` and ``long`` must already be the same length -- the caller slides
    a window.  At least one aligned pair has to be a real word, which is what
    stops ``["n", "1"]`` from aligning with ``["n", "1"]`` inside a longer
    label and claiming it.
    """
    saw_real_word = False
    for a, b in zip(short, long):
        if a == b:
            saw_real_word = saw_real_word or len(a) >= _MIN_REAL_WORD_CHARS
            continue
        if len(a) >= _MIN_ABBREV_CHARS and b.startswith(a):
            saw_real_word = saw_real_word or len(a) >= _MIN_REAL_WORD_CHARS
            continue
        return False
    return saw_real_word


def _abbreviated_run_match(short: list[str], long: list[str]) -> bool:
    """True when ``short`` aligns against some contiguous run of ``long``.

    Contiguous and ordered on purpose: an abbreviation drops letters and
    surrounding words, it does not reorder them.  "CHURCH BAPTIST FIRST" is a
    different string from "First Baptist Church", not a short form of it.
    """
    n = len(short)
    if n < 2 or n > len(long):
        return False
    return any(
        _tokens_align(short, long[i:i + n])
        for i in range(len(long) - n + 1)
    )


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
    ('ward',    'ward'),
]


_PLACE_TYPE_CANON = {
    "township": "township", "twp": "township", "twps": "township",
    "city": "city", "borough": "borough", "boro": "borough",
    "village": "village", "ward": "ward",
}


def _place_types(name: str) -> set[str]:
    return {_PLACE_TYPE_CANON[t] for t in re.findall(r"[a-z]+", name.lower())
            if t in _PLACE_TYPE_CANON}


def _place_type_agreement(report_name: str, candidate: str) -> int:
    """1 if both name the same place type, -1 if they name only different
    ones, 0 if either names none.  A tie-breaker, never a match on its own."""
    a, b = _place_types(report_name), _place_types(candidate)
    if not a or not b:
        return 0
    return 1 if a & b else -1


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


#: A report label that is nothing but a short place code and its numbers:
#: KS Wyandotte ``KC14-17`` (Kansas City Ward 14 Precinct 17), ``BS01-01``.
_PLACE_CODE_RE = re.compile(r"^([A-Za-z]{1,4})\s*-?\s*(\d+(?:\s*[-./ ]\s*\d+)*)$")

#: Words a shapefile label may carry around its numbers without them being
#: part of the place: ``Kansas City Ward 12 Precinct 11``,
#: ``Lake Quivira City 1 Voting District``.
_PLACE_LABEL_WORDS = frozenset({
    "ward", "wd", "precinct", "pct", "prec", "voting", "district", "vtd", "no",
})


def _place_code(name: str) -> tuple[str, tuple[int, ...]] | None:
    """``"KC14-17"`` -> ``("kc", (14, 17))``; ``None`` for anything else."""
    m = _PLACE_CODE_RE.match(name.strip())
    if not m:
        return None
    return m.group(1).lower(), tuple(int(d) for d in re.findall(r"\d+", m.group(2)))


def _place_and_numbers(name: str) -> tuple[tuple[str, ...], tuple[int, ...]] | None:
    """``"Kansas City Ward 12 Precinct 11"`` -> ``(("kansas", "city"), (12, 11))``.

    The place is every word before the first number, minus label words; after
    the first number only label words may appear.  A label with anything else
    in it (``"... Exclave 5"``, ``"... Tyro"``) is not this shape and returns
    ``None`` -- it is not a polygon a bare code could be naming.
    """
    toks = re.findall(r"[A-Za-z]+|\d+", name)
    first = next((i for i, t in enumerate(toks) if t.isdigit()), None)
    if first is None or first == 0:
        return None
    place = tuple(t.lower() for t in toks[:first] if t.lower() not in _PLACE_LABEL_WORDS)
    rest = toks[first:]
    if not place or any(not t.isdigit() and t.lower() not in _PLACE_LABEL_WORDS for t in rest):
        return None
    return place, tuple(int(t) for t in rest if t.isdigit())


#: A shapefile label that is only ``ward/precinct``: KS Shawnee ``"12/93"``.
_WARD_SLASH_RE = re.compile(r"^\s*(\d{1,2})\s*/\s*(\d{1,2})\s*$")
_WARD_HYPHEN_RE = re.compile(r"^\s*(?:precinct|pct)?\s*(\d{1,2})\s*-\s*(\d{1,2})\s*$", re.I)


def _fused_digits(name: str) -> str:
    nums = re.findall(r"\d+", name)
    return nums[0].lstrip("0") if len(nums) == 1 else ""


def _place_words_numbers(norm: str) -> tuple[tuple[str, ...], tuple[int, ...]]:
    """A normalized name's words and its numbers, each in order."""
    toks = norm.split()
    return (tuple(t for t in toks if t.isalpha()),
            tuple(int(t) for t in toks if t.isdigit()))


def _place_numbers_fit(rep: tuple, cand: tuple) -> bool:
    """Same numbers in the same order, and every report word in the candidate.

    A single report letter may stand for a candidate word it begins: NJ Essex
    writes Newark's Central ward as "C".  The candidate may carry words the
    report leaves out ("Town", "ED"), which is why this is not an exact method.
    """
    (rw, rn), (cw, cn) = rep, cand
    if not rn or rn != cn or not any(len(w) >= 3 for w in rw):
        return False
    free = list(cw)
    for w in rw:
        if w in free:
            free.remove(w)
            continue
        if len(w) == 1:
            hit = next((c for c in free if len(c) > 1 and c.startswith(w)), None)
            if hit is not None:
                free.remove(hit)
                continue
        return False
    # A letter left over on the candidate is a unit marker the report didn't
    # use: KS Crawford's "Pittsburg 1p-2w" is precinct 1 of ward 2, the reverse
    # of the report's "Ward 1 Precinct 2".
    return all(len(c) > 1 for c in free)


def _fused_ward_precinct(name: str) -> tuple[int, int] | None:
    """``"Ward Pct 0107"`` -> ``(1, 7)``: one 4-digit number, split 2+2, and
    no word that is not a ward/precinct label."""
    words = re.findall(r"[A-Za-z]+", name)
    nums = re.findall(r"\d+", name)
    if len(nums) != 1 or len(nums[0]) != 4:
        return None
    if any(w.lower() not in _PLACE_LABEL_WORDS for w in words):
        return None
    return int(nums[0][:2]), int(nums[0][2:])


def _is_subsequence(short: str, long: str) -> bool:
    it = iter(long)
    return all(ch in it for ch in short)


def _code_tier(code: str, place: tuple[str, ...]) -> int | None:
    """How well a letter code abbreviates a place; lower is better.

    0  the initials exactly        ``KC`` / Kansas City
    1  in order within the initials ``QC`` / Lake Quivira City
    2  in order within the letters, starting the first word
                                    ``ED`` / Edwardsville, ``DW`` / Delaware Township
    """
    initials = "".join(w[0] for w in place)
    if code == initials:
        return 0
    if _is_subsequence(code, initials):
        return 1
    if code[0] == place[0][0] and _is_subsequence(code, "".join(place)):
        return 2
    return None


def _place_code_index(
    report_precincts: list[str], candidate_values: list[str],
) -> tuple[dict[str, tuple[str, ...]], dict[tuple, str]]:
    """Resolve each report place code to ONE shapefile place, and index the
    candidates by ``(place, numbers)``.

    A code is resolved county-wide, at the best tier any place reaches, and
    only when exactly one place reaches it -- so ``KC`` is decided once, not
    re-guessed per precinct.  Ambiguous ``(place, numbers)`` keys are dropped.
    """
    by_place: dict[tuple[str, ...], list[tuple[tuple[int, ...], str]]] = {}
    for cv in candidate_values:
        pn = _place_and_numbers(cv)
        if pn is not None:
            by_place.setdefault(pn[0], []).append((pn[1], cv))
    if not by_place:
        return {}, {}

    codes = {pc[0] for r in report_precincts if (pc := _place_code(r)) is not None}
    code_to_place: dict[str, tuple[str, ...]] = {}
    for code in codes:
        tiers: dict[int, list[tuple[str, ...]]] = {}
        for place in by_place:
            t = _code_tier(code, place)
            if t is not None:
                tiers.setdefault(t, []).append(place)
        if tiers:
            best = tiers[min(tiers)]
            if len(best) == 1:
                code_to_place[code] = best[0]

    index: dict[tuple, str | None] = {}
    for place, entries in by_place.items():
        for nums, cv in entries:
            key = (place, nums)
            index[key] = None if key in index and index[key] != cv else cv
    return code_to_place, {k: v for k, v in index.items() if v is not None}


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
    lower_pct: list[str]     = [_exact_key(p) for p in candidate_values]
    norm_pct_list: list[str] = [_normalize_name(p) for p in candidate_values]
    norm_uid_list: list[str] = [_normalize_uid(u) for u in uid_shp]
    # Tokenized once: the abbreviated-token pass below is O(reports x
    # candidates) and re-splitting each candidate per report made it the
    # slowest step in the cascade.
    norm_pct_tokens: list[list[str]] = [n.split() for n in norm_pct_list]

    lower_to_orig: dict[str, str | None] = {}
    for lp, cv in zip(lower_pct, candidate_values):
        if lp in lower_to_orig:
            lower_to_orig[lp] = None  # ambiguous
        else:
            lower_to_orig[lp] = cv

    norm_to_orig: dict[str, str | None] = {}
    norm_to_all: dict[str, list[str]] = {}
    for np_, cv in zip(norm_pct_list, candidate_values):
        norm_to_all.setdefault(np_, []).append(cv)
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

    # Embedded structural-ID lookup: the ID run at the head or the tail of a
    # decorated label ("3-1 Northwest Buffalo", "Lander 1-1"), so a report that
    # is only the ID can reach it.  Ambiguous keys are dropped, exactly as the
    # exact structural index above does.
    _embed_to_orig: dict[tuple, str | None] = {}
    for cv in candidate_values:
        for ek in _embedded_structural_keys(cv):
            for variant in (ek, _structural_key_stripped(ek)):
                if variant is None:
                    continue
                if variant in _embed_to_orig and _embed_to_orig[variant] != cv:
                    _embed_to_orig[variant] = None
                else:
                    _embed_to_orig.setdefault(variant, cv)
    embed_to_orig: dict[tuple, str] = {
        k: v for k, v in _embed_to_orig.items() if v is not None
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

    code_to_place, place_num_to_orig = _place_code_index(report_precincts, candidate_values)

    # "W/P" candidates by (ward, precinct); a duplicate key is dropped.
    _ws: dict[tuple[int, int], str | None] = {}
    for cv in candidate_values:
        # SD Minnehaha draws "Precinct 1-4" and reports "Precinct-0104".
        m = _WARD_SLASH_RE.match(cv) or _WARD_HYPHEN_RE.match(cv)
        if m:
            k = (int(m.group(1)), int(m.group(2)))
            _ws[k] = None if k in _ws and _ws[k] != cv else cv
    ward_slash_to_orig = {k: v for k, v in _ws.items() if v is not None}
    # A candidate that IS the fused number ("0104", "Precinct 104") means the
    # report is that precinct, not ward 1 precinct 4.
    plain_numbers = {
        n.lstrip("0") for n in norm_pct_list if n.replace(" ", "").isdigit() and " " not in n
    }

    # Place words and numbers, for stage 5.95.
    _place_index = [_place_words_numbers(n) for n in norm_pct_list]

    rows = []
    for pct_report in report_precincts:
        uid_report    = f"{fips}-:-{pct_report}" if fips else pct_report
        norm_uid_rep  = _normalize_uid(uid_report)
        norm_pct_rep  = _normalize_name(pct_report)
        lower_pct_rep = _exact_key(pct_report)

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

        # 4.05. "<sequence>-<precinct>-<PLACE>" read as "<Place> <precinct>": CA San Diego's results write
        # "0100-111290-RHO PENASQUITOS" for the shapefile's "Rho Penasquitos 111290".  Left to fuzzy, the
        # 4-digit sequence number pulled 150 of 2,241 onto a neighbouring precinct of the same place
        # ("Rho Penasquitos 111120") or left them open.  Only a unique normalized hit counts.
        if not row["pct_matched"]:
            _m = _SEQ_ID_PLACE_RE.match(pct_report.strip())
            if _m:
                _swapped = _normalize_name(f"{_m.group(2)} {_m.group(1)}")
                if _swapped in norm_to_orig and norm_to_orig[_swapped] is not None:
                    _fill(row, norm_to_orig[_swapped], fips, "seq_id_place", 99)

        # 4.1. Normalized PCT, ambiguous only because normalization strips the
        # place type: KS Mitchell "Beloit Township" against both "Beloit City"
        # and "Beloit Township Voting District" (both -> "beloit").  The
        # report's own place-type word decides, or nothing does.
        if (not row["pct_matched"] and norm_pct_rep
                and norm_pct_rep in norm_to_orig and norm_to_orig[norm_pct_rep] is None):
            _tied = norm_to_all.get(norm_pct_rep, [])
            _pick = _disambiguate_by_place_type(pct_report, _tied) if len(_tied) > 1 else None
            if _pick is not None:
                _fill(row, _pick, fips, "normalized_place_type", 97)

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

        # 4.6. Fused ward+precinct — KS Shawnee reports "Ward Pct 0107" for the
        # shapefile's "1/7": one 4-digit number, two digits of ward and two of
        # precinct, and nothing else but label words.  Must run BEFORE 4.7:
        # there "1109" ends with "109" and confidently took "10/9" instead of
        # "11/9".
        if not row["pct_matched"] and ward_slash_to_orig:
            _wp = _fused_ward_precinct(pct_report)
            if (_wp is not None and _wp in ward_slash_to_orig
                    and _fused_digits(pct_report) not in plain_numbers):
                _fill(row, ward_slash_to_orig[_wp], fips, "fused_ward_precinct", 96)

        # 4.7. Numeric suffix match — one numeric ID is a suffix of the other
        if not row["pct_matched"] and norm_pct_rep and len(norm_pct_rep) >= 3:
            rep_digits = norm_pct_rep.replace(" ", "")
            # 🔑 The same digits, zeros kept, are the same ID written with or
            # without its separator: TN Shelby reports "10-01" for "1001" and
            # "02-10" for "0210".  Normalizing drops the zeros ("10 1",
            # "2 10"), and the suffix pass below then skipped the candidate
            # whose digits equal the report's and took "1101" and "1210"
            # instead -- 15 confident wrong answers in one county.  When such
            # a candidate exists it is the answer, or (if two) nothing is.
            rep_raw = "".join(_DIGIT_RUN_RE.findall(pct_report))
            same_digits = (
                [i for i, cv in enumerate(candidate_values)
                 if norm_pct_list[i].replace(" ", "").isdigit()
                 and "".join(_DIGIT_RUN_RE.findall(cv)) == rep_raw]
                if rep_digits.isdigit() else []
            )
            if len(same_digits) == 1:
                _fill(row, candidate_values[same_digits[0]], fips, "concatenated_id", 95)
            elif same_digits:
                rep_digits = ""  # two candidates spell these digits: no guess
            if not row["pct_matched"] and rep_digits.isdigit():
                suffix_candidates: list[int] = []
                for i, norm_cand in enumerate(norm_pct_list):
                    if not norm_cand or len(norm_cand) < 3:
                        continue
                    cand_digits = norm_cand.replace(" ", "")
                    if not cand_digits.isdigit():
                        continue
                    if cand_digits == rep_digits:
                        continue
                    shorter, longer, longer_runs = (
                        (rep_digits, cand_digits, norm_cand.split())
                        if len(rep_digits) <= len(cand_digits)
                        else (cand_digits, rep_digits, norm_pct_rep.split())
                    )
                    # 🔑 The suffix must be whole numbers of the longer label, not
                    # the tail of one.  CO Adams writes a split precinct as
                    # "142-25" (precinct 142, split 25): run together that is
                    # "14225", which ends in "225" -- and five Adams rows went to
                    # the wrong polygon that way (021-69 -> 169, 142-25 -> 225,
                    # 161-41 -> 141; 2026-11-18 crosswalk review).  "1109" is one
                    # number, so "109" still lines up with it.
                    aligned = len(longer_runs) <= 1 or any(
                        "".join(longer_runs[k:]) == shorter
                        for k in range(1, len(longer_runs)))
                    if len(shorter) >= 3 and longer.endswith(shorter) and aligned:
                        suffix_candidates.append(i)
                if len(suffix_candidates) == 1:
                    _fill(
                        row,
                        candidate_values[suffix_candidates[0]],
                        fips, "suffix_match", 95,
                    )

        # 4.8. Leading structural ID + place name → the place name alone.
        # TN Cannon reports "2-1 Auburntown" for a shapefile "Auburntown".
        # This has to run BEFORE numeric_id: that rule reads the leading "2"
        # and confidently returns "2 Short Mountain", a different precinct.
        # An exact name beats a numeric coincidence.
        if not row["pct_matched"]:
            _split = _split_leading_structural_id(pct_report)
            if _split is not None:
                _tail = _split[1]
                _tail_lower = _tail.lower().strip()
                _tail_norm = _normalize_name(_tail)
                _hit = None
                if lower_to_orig.get(_tail_lower) is not None:
                    _hit = lower_to_orig[_tail_lower]
                elif norm_to_orig.get(_tail_norm) is not None:
                    _hit = norm_to_orig[_tail_norm]
                if _hit is not None:
                    _fill(row, _hit, fips, "id_stripped_name", 96)

        # 4.85. The mirror of 4.8: the leading code IS the polygon, and the
        # shapefile leaves the place name off.  UT Wasatch "26-100 Heber City
        # NW" is "26-100"; IA Wayne "A01 Allerton" is "A01".  Only a code of
        # two parts or more: a bare leading number is a sequence number as
        # often as a precinct (TN Henderson "6 Natchez Trace" is "4-6 ...").
        if not row["pct_matched"]:
            _head_hits: set[str] = set()
            _first = pct_report.strip().split()[0] if pct_report.strip() else ""
            _hk = _structural_key(_first) if _first else None
            if _hk is not None and len(_hk) >= 2 and len(pct_report.split()) > 1:
                _cand = lower_to_orig.get(_first.lower())
                if _cand is not None and _structural_key(_cand) == _hk:
                    _head_hits.add(_cand)
            _split = _split_leading_structural_id(pct_report)
            if _split is not None:
                _hk = _structural_key(_split[0])
                if _hk is not None and len(_hk) >= 2 and _hk in struct_to_orig:
                    _head_hits.add(struct_to_orig[_hk])
            if len(_head_hits) == 1:
                _fill(row, _head_hits.pop(), fips, "leading_code", 94)

        # 4.9. One field of a multi-field reported label IS the shapefile name.
        # Like 4.8, this must run BEFORE numeric_id: IA Allamakee's
        # "Pct 1 - St Mary's Church - WL/HV" otherwise has its leading "1" read
        # as the precinct number and comes back as "WK 1 CITY".
        if not row["pct_matched"]:
            _seg_hits: list[str] = []
            for _seg in _report_segments(pct_report):
                if len(_seg) < 3:
                    continue
                _seg_lower = _seg.lower()
                _seg_norm = _normalize_name(_seg)
                _seg_hit = None
                if lower_to_orig.get(_seg_lower) is not None:
                    _seg_hit = lower_to_orig[_seg_lower]
                elif norm_to_orig.get(_seg_norm) is not None:
                    _seg_hit = norm_to_orig[_seg_norm]
                if _seg_hit is not None and _seg_hit not in _seg_hits:
                    _seg_hits.append(_seg_hit)
            if len(_seg_hits) == 1:
                _fill(row, _seg_hits[0], fips, "report_segment", 94)

        # 5. Numeric ID — extract the precinct number from both sides
        if not row["pct_matched"] and numid_to_orig:
            report_nid = _extract_numeric_id(pct_report)
            if (report_nid and report_nid in numid_to_orig
                    and not (_names_contradict(pct_report, numid_to_orig[report_nid])
                             and _leads_with_number(pct_report)
                             != _leads_with_number(numid_to_orig[report_nid]))):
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

        # 5.7. Embedded structural ID — the report is purely an ID and the
        # shapefile decorates it with a place name at one end or the other.
        # WY Johnson "03-01" → "3-1 Northwest Buffalo"; WY Fremont "01-1" →
        # "Lander 1-1".  Gated on exactly one candidate carrying the key.
        if not row["pct_matched"] and embed_to_orig:
            rep_ek = _structural_key(pct_report)
            if rep_ek is not None:
                for k in (rep_ek, _structural_key_stripped(rep_ek)):
                    if k is None:
                        continue
                    if k in embed_to_orig:
                        _fill(row, embed_to_orig[k], fips,
                              "embedded_structural_id", 92)
                        break

        # 5.8. Place code — a report that is only a short place code and its
        # numbers, against a shapefile that spells the place out:
        #   KS Wyandotte "KC14-17" → "Kansas City Ward 14 Precinct 17"
        #                "ED02-01" → "Edwardsville Precinct 2"
        # The code→place mapping is decided once per county (see
        # _place_code_index).  The numbers must agree exactly; the one
        # tolerance is a trailing "-01" sub-precinct the shapefile omits, and
        # only when no candidate carries the full tuple.  Without this stage
        # Wyandotte matched 0 of 148, 22 of them confidently wrong by fuzzy.
        if not row["pct_matched"] and place_num_to_orig:
            _pc = _place_code(pct_report)
            if _pc is not None and _pc[0] in code_to_place:
                _place, _nums = code_to_place[_pc[0]], _pc[1]
                _hit = place_num_to_orig.get((_place, _nums))
                if _hit is None and len(_nums) > 1 and _nums[-1] == 1:
                    _hit = place_num_to_orig.get((_place, _nums[:-1]))
                if _hit is not None:
                    _fill(row, _hit, fips, "place_code", 93)

        # 5.9. Abbreviated tokens — the same polling place written short on
        # one side and long on the other, in either direction:
        #   "BURROUGHS ELEM_"      → "Burroughs Elementary<LF>School"
        #   "ROBERTSDALE PZK HALL" → "PZK Hall"
        # Before fuzzy, because a structured alignment is better evidence than
        # a similarity score; after every exact and numeric path, so it can
        # never displace a certain match.  Exactly one candidate may qualify.
        if not row["pct_matched"] and norm_pct_rep:
            _rep_toks = norm_pct_rep.split()
            _abbrev_hits: list[int] = []
            for _i, _cand_toks in enumerate(norm_pct_tokens):
                if (_abbreviated_run_match(_rep_toks, _cand_toks)
                        or _abbreviated_run_match(_cand_toks, _rep_toks)):
                    _abbrev_hits.append(_i)
                    if len(_abbrev_hits) > 1:
                        break
            if len(_abbrev_hits) == 1:
                _fill(row, candidate_values[_abbrev_hits[0]], fips,
                      "abbreviated_tokens", 90)

        # 5.95. Place words and numbers in order.  NY Westchester reports
        # "Yonkers Ward 02 01" for "Yonkers Ward 02 ED 01"; NJ Hudson
        # "Guttenberg Ward 1 District 4" for "Guttenberg Town Ward 01 District
        # 04".  Fuzzy's token_sort ignores order, read "02 01" as "01 02" and
        # one-to-one then blanked both rows.  The numbers decide here, in
        # order; exactly one candidate may fit.
        # Not across a parenthesis: normalizing drops its contents, and CT
        # Orange's "(District 2)" left only a room number to compare.
        if not row["pct_matched"] and norm_pct_rep and "(" not in pct_report:
            _rep_pn = _place_words_numbers(norm_pct_rep)
            _pn_hits = [i for i, _c in enumerate(_place_index)
                        if "(" not in candidate_values[i] and _place_numbers_fit(_rep_pn, _c)]
            if len(_pn_hits) == 1:
                _fill(row, candidate_values[_pn_hits[0]], fips, "place_numbers", 92)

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
            # A true exact name beats a normalized one: OH Cuyahoga's "CLEVELAND -04-F" (no such polygon) normalizes
            # like "CLEVELAND HEIGHTS-04-F" ("heights" stripped) and took it from "CLEVELAND HEIGHTS -04-F" itself.
            2 if rows[i]["match_method"] in ("exact_uid", "exact_pct")
            else 1 if rows[i]["match_method"] in _EXACT_LIKE_METHODS else 0,
            # Two reports that normalize alike ("Lone Elm City", "Lone Elm
            # Township") claiming one polygon ("Lone Elm Township Voting
            # District"): the one whose place type agrees with the polygon's
            # wins, instead of whichever happened to come first.
            _place_type_agreement(rows[i]["precinct_report"], pct),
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


def _contested_uid_names(uid_name_to_pct: dict[str, str]) -> set[str]:
    """UID-names whose PCT is claimed by more than one UID-name.

    These are the only rows a UID→PCT remap may not touch; remapping them
    would collapse two distinct shapefile features onto one identifier.
    Every other name in the county is safe, which is the whole point of
    computing this per name instead of per county.
    """
    from collections import Counter
    counts = Counter(uid_name_to_pct.values())
    return {name for name, pct in uid_name_to_pct.items() if counts[pct] > 1}


def remap_pct_matched_to_shapefile_pct(
    match_df: pd.DataFrame,
    uid_name_to_pct: dict[str, str],
    fips: str = "",
) -> pd.DataFrame:
    """Rewrite ``match_df.pct_matched`` from UID-name (SOS code) back to the
    shapefile ``PCT`` value.

    Necessary when the caller invoked :func:`match_precincts` with
    ``shapefile_names = list(uid_name_to_pct.keys())`` — the
    "``pct_has_dupes=True`` / ``uses_uid_keys=True``" path used by
    :mod:`dashboard.routes.crosswalk` and :mod:`dashboard.routes.statewide_run`
    for shapefiles whose ``PCT`` values are non-unique. Without this remap,
    the crosswalk persists ``base_pcts = <SOS code>`` and downstream code
    (the data_builder's ``remap_assignment_to_crosswalk``) cannot reconcile
    the row back to the shapefile ``PCT``, orphaning demographics.

    ``unique_id_matched`` is rebuilt from the remapped PCT so the two stay
    consistent. Rows whose ``pct_matched`` has no mapping (shouldn't happen
    if ``uid_name_to_pct`` was built from the same shapefile) are cleared to
    ``match_method='none'`` with an explanatory note, mirroring the fallback
    already used inside :func:`match_precincts`.

    Behavior invariant: for any dual-key state (name + code), after this
    call ``base_pcts`` in the persisted precinct row equals the shapefile's
    ``PCT`` field value — the reconciliation contract per
    ``feedback_dual_key_precinct_design``.

    Exception — CA / Merced-shape shapefiles: when two UID-names collapse to
    the same PCT (e.g. two features named "Robin #1" with distinct codes
    13001/13500), remapping those rows would silently merge distinct
    precincts, so they keep ``pct_matched`` as the UID-name (the code, which
    IS unique per feature) and downstream code (`writer.py` pct_to_geom,
    `data_builder` remap_assignment_to_crosswalk) joins on the UID-name
    portion of UNIQUE_ID.

    🔑 That exception is **per row**, not per county.  It used to skip the
    whole county on the first collision, and the degeneracy is per-feature:
    FL Martin writes precinct 16 twice (``016`` and ``16``), and those two
    rows left all 29 of its reported precincts holding ``01``/``02``/``03``
    where the shapefile says ``Precinct 01`` -- a human fixed every one by
    hand.  Across the archive, 7 counties reach this path with 1,444 UID
    names between them and only 69 (4.8%) genuinely contested.
    ``feedback_shapefile_pct_label_defect`` and
    ``feedback_per_feature_degeneracy_poisons_aggregates`` in one place.
    """
    if match_df.empty or not uid_name_to_pct:
        return match_df
    contested = _contested_uid_names(uid_name_to_pct)
    out = match_df.copy()
    def _remap(row):
        matched = row.get("pct_matched", "")
        if not matched or row.get("match_method") == "admin_bucket":
            return row
        if "|" in matched:
            # An enumerated or consolidated match: each part is remapped on its own, and
            # one part with no mapping clears the row rather than drop a polygon silently.
            parts = [p for p in matched.split("|") if p]
            if all(p in contested or p in uid_name_to_pct for p in parts):
                pcts = [p if p in contested else uid_name_to_pct[p] for p in parts]
                row["pct_matched"] = "|".join(pcts)
                row["unique_id_matched"] = "|".join(f"{fips}-:-{p}" if fips else p for p in pcts)
            else:
                row["pct_matched"] = ""
                row["unique_id_matched"] = ""
                row["match_method"] = "none"
                row["confidence"] = ""
                row["notes"] = f"UID match {matched!r} has a part with no PCT mapping"
            return row
        if matched in contested:
            # CA/Merced shape: another UID-name claims this same PCT, so
            # remapping would merge two distinct features. Keep the code,
            # which is unique per feature; downstream joins on the UID-name
            # portion of UNIQUE_ID.
            return row
        if matched in uid_name_to_pct:
            pct = uid_name_to_pct[matched]
            row["pct_matched"] = pct
            row["unique_id_matched"] = f"{fips}-:-{pct}" if fips else pct
        else:
            row["pct_matched"] = ""
            row["unique_id_matched"] = ""
            row["match_method"] = "none"
            row["confidence"] = ""
            row["notes"] = f"UID match {matched!r} has no PCT mapping"
        return row
    return out.apply(_remap, axis=1)


#: ``745.1`` -- a sub-precinct: a split of precinct 745, not a precinct 7451.
_SUB_PRECINCT_RE = re.compile(r"(?<!\d)(\d+)\.(\d+)(?!\d)")


def _refuse_sub_precinct_mismatch(rows: list[dict]) -> int:
    """Clear any match where a sub-precinct landed on something else's number.

    🔴 The defect this exists for: Miami-Dade reports splits as ``745.1``,
    ``116.1``, ``710.1``.  Fuzzy scoring sees ``"745 1"`` and happily offers
    ``Precinct 451`` -- the same digits, rearranged.  Measured on the 2026
    primary: ``745.1 -> 451``, ``116.1 -> 161``, ``710.1 -> 101``,
    ``765.1 -> 651``, ``281.1 -> 811``, ``283.1 -> 831``, ``285.1 -> 851``,
    ``489.1 -> 891``, ``730.1 -> 301``. **Nine transpositions.**

    Every one happened to be cleared by one-to-one enforcement, because the
    transposed precinct was already claimed by the row that really owns it.
    That is luck, not a guard: on any county where the collided number is not
    otherwise reported, the wrong match sticks, the votes land in the wrong
    polygon, and the county still reconciles to the vote.

    A sub-precinct may only match its **base**.  Anything else is cleared and
    left for a human, because ``745.1`` and ``745.0`` both belonging to
    ``Precinct 745`` is a *consolidation* decision, not a name match.

    Returns the number of rows cleared.
    """
    cleared = 0
    for row in rows:
        # ``_matched_on`` is set when a county-wide constant affix was stripped
        # before matching: the decoration this guard keys on was then proven to
        # be noise on every row, so the stripped label is what to judge.
        _label = row.get("_matched_on") or row.get("precinct_report", "") or ""
        m = _SUB_PRECINCT_RE.search(_label)
        if not m or m.group(2).strip("0") == "":
            continue                       # no fraction, or a ".0" float tail
        matched = row.get("pct_matched", "")
        if not matched or row.get("match_method") == "admin_bucket":
            continue
        # On a UID-won run, judge the UID name the match was made on (set by
        # the UID -> PCT remap); pct_matched may be a name with no digits.
        matched = row.get("_matched_uid") or matched
        base = m.group(1).lstrip("0") or "0"
        cand = [t.lstrip("0") or "0" for t in re.findall(r"\d+", matched)]
        if cand and base in cand:
            continue                       # matched its own base -- fine
        # AR Sebastian "10F124.1" is a split of "10-F1-24": the base is the
        # whole code before the dot, written without the separators.
        if _compact(_label[:m.start(0)] + m.group(1)) == _compact(matched):
            continue
        row["pct_matched"] = ""
        row["unique_id_matched"] = ""
        row["match_method"] = "none"
        row["confidence"] = ""
        row["notes"] = (
            f"Sub-precinct {row['precinct_report']!r} was matched to "
            f"{matched!r}, which is not precinct {base}. A split precinct may "
            f"only map to its base; assign it by hand."
        )
        cleared += 1
    return cleared


#: A county is only offered the constant-affix retry when fewer than this
#: fraction of its non-admin reports reached an *exact-like* match.  A
#: transform inferred from a constant is a last resort for a county that is
#: not really matching, never a competitor for one that is.
#:
#: Exact-like, not "matched": fuzzy hits are not evidence that a county is
#: matching.  Washoe's unstripped labels do draw fuzzy candidates -- 100000.1
#: scores against 1000 -- and counting those would declare the county solved
#: and skip the retry that actually solves it.  It is the same judgement
#: ``_score_run`` makes when it weights fuzzy at half.
_AFFIX_RETRY_MAX_EXACT_FRACTION = 0.5


def _constant_affix_variants(names: list[str]) -> list[tuple[str, list[str]]]:
    """Report-label variants with a county-wide constant affix removed.

    NV Washoe reports every precinct as ``{PCT}00.1`` -- ``100000.1`` for the
    shapefile's ``1000``.  A constant present on *every* row is invisible to
    every per-row rule in the cascade, because there is nothing to contrast it
    against; the county scored 0 of 315.  This is the report-side twin of
    :func:`_uninformative_tokens`, which strips a token every *shapefile* name
    carries.

    Returns ``(description, stripped_names)`` for each usable variant --
    suffix only, prefix only, or both -- skipping any that would empty a label
    or collapse two labels onto one string.  The caller decides whether a
    variant is worth keeping by re-scoring; nothing here is trusted on its own.
    """
    if len(names) < 2:
        return []
    prefix = os.path.commonprefix(names)
    suffix = os.path.commonprefix([n[::-1] for n in names])[::-1]

    out: list[tuple[str, list[str]]] = []
    seen: set[tuple[str, ...]] = set()
    for desc, pre, suf in (
        ("suffix", "", suffix),
        ("prefix", prefix, ""),
        ("prefix+suffix", prefix, suffix),
    ):
        if not pre and not suf:
            continue
        stripped: list[str] = []
        for n in names:
            body = n[len(pre):len(n) - len(suf)] if suf else n[len(pre):]
            body = body.strip()
            if not body:
                stripped = []
                break
            stripped.append(body)
        if not stripped or len(set(stripped)) != len(names):
            continue  # emptied a label, or the transform is not injective
        key = tuple(stripped)
        if key in seen:
            continue
        seen.add(key)
        out.append((f"{desc} {pre!r}/{suf!r}", stripped))
    return out


#: Only *spaced* separators split a reported label into fields.  A bare hyphen
#: is part of thousands of real precinct IDs ("1-1", "B-2") and a bare slash is
#: inside the very labels this rule exists to find ("WL/HV", "PC/LT/WV"), so
#: splitting on either would shred the answer rather than locate it.
_REPORT_SEGMENT_RE = re.compile(r"\s+[-–—]\s+|\s*[;,]\s+")


def _report_segments(name: str) -> list[str]:
    """Split a reported label into its separator-joined fields.

    IA Allamakee reports ``Pct 1 - St Mary's Church - WL/HV`` -- an ordinal, a
    polling place, and the townships it serves -- where the shapefile carries
    only ``WL/HV``.  Returns ``[]`` when there is nothing to split.
    """
    parts = [p.strip() for p in _REPORT_SEGMENT_RE.split(name.strip()) if p.strip()]
    return parts if len(parts) > 1 else []


def _uninformative_tokens(
    report_names: list[str], candidate_names: list[str],
) -> set[str]:
    """Alphabetic tokens present in EVERY candidate and in NO report name.

    A token that appears in every candidate cannot discriminate between them,
    and one that appears in no report name cannot help match either.  Removing
    it is therefore information-preserving by construction -- which is the only
    reason this is safe to do automatically.

    🔴 The case it was written for: ``FL26P.zip`` writes the **county's own
    name** into every ``PCT`` of Escambia, Pinellas and Walton --
    ``Precinct Pinellas 101`` against a source that says ``101``.
    ``_normalize_name`` strips the *word* "county" but not a county's *name*,
    so all 390 of those precincts matched nothing at all: 196,562 votes, three
    counties at 0%.

    Deliberately alphabetic-only.  A shared *number* usually is the precinct
    (``Ward 3`` in a county where every unit is in ward 3), and dropping it
    would merge distinct units rather than clean up a label.
    """
    if len(candidate_names) < 2:
        return set()

    cand_token_sets = [
        {t for t in _normalize_name(c).split() if t.isalpha()}
        for c in candidate_names
    ]
    if not cand_token_sets or any(not s for s in cand_token_sets):
        return set()

    common = set.intersection(*cand_token_sets)
    if not common:
        return set()

    report_tokens: set[str] = set()
    for name in report_names:
        report_tokens |= set(_normalize_name(name).split())
    return {t for t in common if t not in report_tokens}


def _strip_tokens(name: str, tokens: set[str]) -> str:
    """Remove whole-word ``tokens`` from ``name``, case-insensitively."""
    out = name
    for token in tokens:
        out = re.sub(rf"\b{re.escape(token)}\b", " ", out, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", out).strip()


@_timed("matcher.match_precincts")
def match_precincts(
    report_names: list[str],
    shapefile_names: list[str],
    fips: str = "",
    unique_ids: list[str] | None = None,
    uid_name_to_pct: dict[str, str] | None = None,
    report_scopes: list[str] | None = None,
    shapefile_scopes: dict[str, str] | None = None,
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
    report_scopes:
        Optional sub-county scope per entry of ``report_names``, same length
        and order. ``""`` means "no scope known".
    shapefile_scopes:
        Optional ``{shapefile name: scope}``. A name with no entry is visible
        to every scope.

    Sub-county scopes
    -----------------
    When both scope arguments are given, matching runs **once per scope**,
    against only that scope's candidates, and the runs are concatenated. A
    report name whose scope is ``""`` -- or a scope the shapefile does not
    carry -- falls back to the whole county, which is exactly what every
    unscoped caller gets today.

    This exists for Connecticut, the one state of 46 whose ``UNIQUE_ID`` is
    three-part -- ``{FIPS}-:-{TOWN}-:-{place}`` -- because Connecticut reports
    by **town** and its "county" is a nine-region planning geography holding
    ~19 towns. Unscoped, a fuzzy run inside one region compares ``Bolton Town
    Hall`` against ``Andover Town Hall`` and eighty other polygons in towns
    that are not Bolton. Scoped, it compares Bolton against Bolton.
    Everywhere else ``UNIQUE_ID`` has one separator, no scopes are passed, and
    this branch never runs.
    """
    if report_scopes is not None and shapefile_scopes is not None:
        return _match_by_scope(
            report_names, shapefile_names, fips, unique_ids, uid_name_to_pct,
            report_scopes, shapefile_scopes,
        )

    if not shapefile_names:
        rows = [
            _empty_row(p, fips, notes="shapefile returned 0 precincts")
            for p in report_names
        ]
        return _to_df(rows)

    # --- Enumerated names: one reported unit that lists several precincts ---
    missing: dict[str, str] = {}
    enumerated = _enumerated_matches(report_names, shapefile_names, missing)
    if enumerated or missing:
        df = _with_enumerated(
            enumerated, report_names, shapefile_names, fips, unique_ids, uid_name_to_pct,
            missing,
        )
    else:
        df = _match_cascade(report_names, shapefile_names, fips, unique_ids, uid_name_to_pct)
    return _leftover_patterns(df, shapefile_names, fips)


# --- Leftover rewordings (Ohio 2026 general, 2026-11-22) ------------------------------------------
# Names the cascade leaves open (or only fuzzy-matches) that the report and the shapefile word
# differently but agree on exactly.  Each rule must point to one free shapefile name, and no other
# reported name may point to it; otherwise the row is left as the cascade had it.
#   reordered     Greene  "002 BEAVERCREEK"         BEAVERCREEK 002   (same words, other order)
#   code_dropped  Scioto  "PORTSMOUTH 3-D 0010"     PORTSMOUTH 3-D    (a zero-padded code appended)
#   abbreviated   Wayne   "15-01-Woo 1A"            WOOSTER CITY 1-A  (code, the place cut short,
#                                                                     its number and letter)
#   first_place   Morgan  "Bristol 3"               BRISTOL/MANCHESTER (a combined precinct by its
#                                                                     first place; numberless shapefile)

_LP_TYPES = {"twp", "township", "city", "village", "vlg", "vil", "town", "boro", "borough"}


def _lp_tokens(name: str) -> list[str]:
    return sorted(str(int(t)) if t.isdigit() else t for t in re.findall(r"[a-z]+|\d+", str(name).lower()))


def _lp_number_letter(text: str) -> tuple[str, str] | None:
    """The first precinct number and the letter joined to it ("4A", "4-A"); a word after it
    ("4 D-Town", "2 CRESTON") is not a letter."""
    m = re.search(r"(?<![\w-])(\d+)(?:-?([A-Za-z]))?(?=\s|$)", text)
    return (str(int(m.group(1))), (m.group(2) or "").lower()) if m else None


def _lp_is_abbreviation(abbr: str, place: str) -> bool:
    if len(abbr) < 2 or not place or abbr[0] != place[0]:
        return False
    if place.startswith(abbr):
        return True
    it = iter(place)
    return all(ch in it for ch in abbr)    # its letters in order: "Wst" in "wooster", "EU" in "eastunion"


def _lp_rule_hits(rep: str, cands: list[str]) -> tuple[str, list[str]]:
    toks = _lp_tokens(rep)
    hits = [c for c in cands if _lp_tokens(c) == toks]
    if hits:
        return "reordered", hits
    m = re.match(r"^(.*\S)\s+0\d{2,}$", rep.strip())
    if m:
        base = _lp_tokens(m.group(1))
        hits = [c for c in cands if _lp_tokens(c) == base]
        if hits:
            return "code_dropped", hits
    m = re.match(r"^\d+(?:-\d+)+-\s*([A-Za-z]{2,})\.?\s+(\d.*)$", rep.strip())
    if m:
        abbr, key = m.group(1).lower(), _lp_number_letter(m.group(2))
        hits = []
        for c in cands:
            n = re.search(r"\d", c)
            if not n or key is None:
                continue
            place = "".join(w for w in re.findall(r"[a-z]+", c[:n.start()].lower()) if w not in _LP_TYPES)
            if _lp_number_letter(c[n.start():]) == key and _lp_is_abbreviation(abbr, place):
                hits.append((c, place.startswith(abbr)))
        # a place the abbreviation starts beats one it only threads through: "Ca" is CANAAN, not
        # CHIPPEWA; "Con" is CONGRESS, not CLINTON
        if any(p for _, p in hits):
            hits = [(c, p) for c, p in hits if p]
        if hits:
            return "abbreviated", [c for c, _ in hits]
    words = {w for w in _normalize_name(re.sub(r"\d+(\.\d+)?", " ", rep)).split()} - _LP_TYPES - {"and"}
    if words:
        hits = []
        for c in cands:
            if re.search(r"\d", c):
                continue
            parts = [set(_normalize_name(p).split()) - _LP_TYPES for p in c.split("/")]
            union = set().union(*parts)
            if parts[0] and parts[0] <= words <= union:
                hits.append(c)
        if hits:
            return "first_place", hits
    # Greene: the same precinct number, the place spelled out on one side and cut short on the
    # other ("405 CEDARVILLE VILLAGE" / CEDAR VLG 405, "430 SPRING VALLEY VILLAGE" / SPG VLY VLG 430)
    nums = re.findall(r"\d+", rep)
    if len(nums) == 1:
        place = "".join(w for w in re.findall(r"[a-z]+", rep.lower()) if w not in _LP_TYPES)
        hits = []
        for c in cands:
            cn = re.findall(r"\d+", c)
            if len(cn) != 1 or int(cn[0]) != int(nums[0]):
                continue
            cp = "".join(w for w in re.findall(r"[a-z]+", c.lower()) if w not in _LP_TYPES)
            if (cp and place and (_lp_is_abbreviation(cp, place) or _lp_is_abbreviation(place, cp)
                                  or (len(cp) >= 4 and len(place) >= 4 and cp[:4] == place[:4]))):
                hits.append(c)
        if hits:
            return "numbered_place", hits
    return "", []


def _leftover_patterns(df: pd.DataFrame, shapefile_names: list[str], fips: str) -> pd.DataFrame:
    if df.empty or "match_method" not in df.columns:
        return df
    rows = df.to_dict("records")
    soft = {"none", "", None, "fuzzy_uid", "fuzzy_pct"}
    held = {p for r in rows if r.get("match_method") not in soft
            for p in str(r.get("pct_matched") or "").split("|") if p}
    free = [s for s in shapefile_names if s not in held]
    proposals: dict[int, tuple[str, str]] = {}
    for i, r in enumerate(rows):
        if r.get("match_method") not in soft:
            continue
        method, hits = _lp_rule_hits(str(r.get("precinct_report") or ""), free)
        if len(hits) == 1:
            proposals[i] = (hits[0], method)
    targets = [t for t, _ in proposals.values()]
    sure = {i: p for i, p in proposals.items() if targets.count(p[0]) == 1}
    if not sure:
        return df
    taken = {t for t, _ in sure.values()}
    for i, r in enumerate(rows):
        if i in sure:
            pct, method = sure[i]
            _fill(r, pct, fips, method, 97)
        elif r.get("match_method") in ("fuzzy_uid", "fuzzy_pct") and r.get("pct_matched") in taken:
            r.update(pct_matched="", unique_id_matched="", match_method="none", confidence=None,
                     notes=f"{r.get('pct_matched')!r} is another reported name's, reworded")
    out = _to_df(rows)
    out.attrs.update(df.attrs)
    return out


def _with_enumerated(enumerated, report_names, shapefile_names, fips, unique_ids, uid_name_to_pct,
                     missing=None):
    """The enumerated rows, and the cascade over everything they did not claim.

    A listing with a precinct the shapefile lacks (``missing``) is left open with the
    reason: guessed at by similarity, "W6-P3,14" landed on precinct 3 alone and would have
    drawn precinct 14's votes there.
    """
    missing = missing or {}
    claimed = {p for pcts in enumerated.values() for p in pcts}
    rest_report = [r for r in report_names if r not in enumerated and r not in missing]
    # The cascade still sees every polygon, claimed ones too, and an answer that lands on a
    # claimed one is cleared.  Hidden from it, KS Labette's "Parsons Ward 1 Precinct 1
    # Exclave" -- whose polygon "Parsons Ward 1 Precinct 1" had taken -- fuzzy-matched
    # "Precinct 3 Exclave" instead of staying open as it did before.
    rest_df = (_match_cascade(rest_report, shapefile_names, fips, unique_ids, uid_name_to_pct)
               if rest_report else _to_df([]))
    by_name = {}
    for r in rest_df.to_dict("records"):
        taken = [p for p in str(r.get("pct_matched") or "").split("|") if p in claimed]
        if taken:
            r.update(pct_matched="", unique_id_matched="", match_method="none", confidence=None,
                     notes=f"{taken[0]!r} is listed by another reported unit")
        by_name[r["precinct_report"]] = r
    rows = []
    for name in report_names:
        if name in enumerated:
            row = _empty_row(name, fips, notes=f"lists {len(enumerated[name])} shapefile precinct(s)")
            _fill(row, "|".join(enumerated[name]), fips, "enumerated", 100)
            row["unique_id_matched"] = "|".join(
                f"{fips}-:-{p}" if fips else p for p in enumerated[name])
            rows.append(row)
        elif name in missing:
            rows.append(_empty_row(name, fips, notes=missing[name]))
        elif name in by_name:
            rows.append(by_name.pop(name))
    df = _to_df(rows)
    df.attrs["uid_run_won"] = rest_df.attrs.get("uid_run_won", False)
    return df


def _match_cascade(
    report_names: list[str],
    shapefile_names: list[str],
    fips: str = "",
    unique_ids: list[str] | None = None,
    uid_name_to_pct: dict[str, str] | None = None,
) -> pd.DataFrame:
    """The exact -> normalized -> numeric -> fuzzy cascade of :func:`match_precincts`."""
    if not shapefile_names:
        return _to_df([_empty_row(p, fips, notes="shapefile returned 0 precincts")
                       for p in report_names])

    # --- Run 1: match against shapefile PCT names ---
    rows_pct = _match_against_candidates(report_names, shapefile_names, fips)

    # --- Run 1b: retry with tokens that cannot discriminate removed ---
    # See _uninformative_tokens: Florida's shapefile writes the county's own
    # name into every PCT of three counties ("Precinct Pinellas 101") while the
    # source writes "101", and 390 precincts matched nothing at all.
    rows_stripped: list[dict] | None = None
    stripped_to_original: dict[str, str] = {}
    dead = _uninformative_tokens(report_names, shapefile_names)
    if dead:
        stripped = [_strip_tokens(c, dead) for c in shapefile_names]
        if len(set(stripped)) == len(shapefile_names) and all(stripped):
            stripped_to_original = dict(zip(stripped, shapefile_names))
            rows_stripped = _match_against_candidates(
                report_names, stripped, fips,
            )
            logger.info(
                "matcher: retried with uninformative token(s) %s removed from "
                "every shapefile name", sorted(dead),
            )
        else:
            logger.warning(
                "matcher: removing %s from the shapefile names would collide "
                "or empty a name -- not retrying", sorted(dead),
            )

    # --- Run 1c: retry with a county-wide constant affix stripped from the
    # REPORT labels (the report-side twin of Run 1b).  Only offered to a county
    # that is mostly unmatched, and only kept if it scores strictly better --
    # six of Nevada's seventeen counties share a leading "0" or trailing ".00"
    # that the shapefile carries too, and stripping those would destroy
    # matches.  See _constant_affix_variants.
    rows_affix: list[dict] | None = None
    _non_admin_total = sum(
        1 for r in rows_pct if r["match_method"] != "admin_bucket"
    )
    _non_admin_exact = sum(
        1 for r in rows_pct
        if r["pct_matched"] and r["match_method"] in _EXACT_LIKE_METHODS
    )
    if _non_admin_total and (
        _non_admin_exact / _non_admin_total < _AFFIX_RETRY_MAX_EXACT_FRACTION
    ):
        _best_affix_score = _score_run(rows_pct)
        for _desc, _stripped in _constant_affix_variants(report_names):
            _candidate_rows = _match_against_candidates(
                _stripped, shapefile_names, fips,
            )
            # The crosswalk is keyed on what the source actually said, so the
            # report identity is restored from the originals (order-preserving).
            for _orig, _stripped_name, _r in zip(
                report_names, _stripped, _candidate_rows,
            ):
                _r["precinct_report"] = _orig
                _r["unique_id_report"] = f"{fips}-:-{_orig}" if fips else _orig
                # Remember the label the match was actually made on.  Washoe's
                # trailing ".1" is county-wide noise, not a split marker, and
                # _refuse_sub_precinct_mismatch would otherwise read
                # "100000.1" as sub-precinct 1 of precinct 100000 and clear
                # every correct match. Dropped by _to_df, which selects
                # CROSSWALK_COLUMNS.
                _r["_matched_on"] = _stripped_name
            # Measured and rejected: dropping the retry's *fuzzy* rows on the
            # theory that a transform plus a similarity score is two guesses
            # stacked. It costs far more than it saves -- IA Scott falls from
            # 54 correct to 15, because that county's gain is mostly fuzzy
            # matches that are right. The three wrong matches this retry adds
            # archive-wide are the price of 69 correct ones.
            _score = _score_run(_candidate_rows)
            if _score > _best_affix_score:
                _best_affix_score = _score
                rows_affix = _candidate_rows
                logger.info(
                    "matcher: retried with constant report affix removed (%s) "
                    "-- %d/%d placed", _desc,
                    sum(1 for r in _candidate_rows if r["pct_matched"]),
                    len(_candidate_rows),
                )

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
    if rows_stripped is not None and _score_run(rows_stripped) > _score_run(rows_pct):
        # Map the stripped names back to the real PCT values immediately, so
        # everything downstream (including the UID comparison below) is in the
        # shapefile's own identifier space.  A match that reports a name the
        # shapefile does not contain is the "runs UID, shows PCT" bug.
        for row in rows_stripped:
            matched = row.get("pct_matched", "")
            if matched and matched in stripped_to_original:
                original = stripped_to_original[matched]
                row["pct_matched"] = original
                row["unique_id_matched"] = (
                    f"{fips}-:-{original}" if fips else original
                )
        best_rows = rows_stripped
    if rows_affix is not None and _score_run(rows_affix) > _score_run(best_rows):
        best_rows = rows_affix
    if rows_uid_name is not None:
        score_pct = _score_run(best_rows)
        score_uid = _score_run(rows_uid_name)
        if score_uid > score_pct:
            best_rows = rows_uid_name
            best_candidates = uid_names
            uid_run_won = True

    # --- Structural suffix matching: fill remaining gaps ---
    best_rows = _structural_match(best_rows, best_candidates, fips)

    # --- Remap UID names back to PCT values when UID run won ---
    # Skipped for the individual names whose PCT another name also claims
    # (CA/Merced shape): remapping those would silently merge distinct
    # precincts. Per row, not per county -- see _contested_uid_names.
    _contested = _contested_uid_names(uid_name_to_pct) if uid_name_to_pct else set()
    if uid_run_won and uid_name_to_pct:
        for row in best_rows:
            matched = row.get("pct_matched", "")
            if not matched or row["match_method"] == "admin_bucket":
                continue
            if matched in _contested:
                continue  # see _contested_uid_names -- per row, not per county
            if matched in uid_name_to_pct:
                pct_val = uid_name_to_pct[matched]
                row["pct_matched"] = pct_val
                row["unique_id_matched"] = f"{fips}-:-{pct_val}" if fips else pct_val
                # Keep the UID name the match was made on: when PCT holds
                # polling-place names (NC Buncombe), the sub-precinct guard
                # must judge "01.1" -> "01.1", not "01.1" -> a name with no
                # digits. Dropped by _to_df, which selects CROSSWALK_COLUMNS.
                row["_matched_uid"] = matched
                # ID Custer: "001 Challis" matched the code "0001" by number,
                # and "0001" is the polygon "Round Valley 1".  The code has no
                # words to object; the polygon's name does.
                if (row["match_method"] == "numeric_id"
                        and _names_contradict(row["precinct_report"], pct_val)
                        and _leads_with_number(row["precinct_report"]) != _leads_with_number(pct_val)):
                    row["pct_matched"] = ""
                    row["unique_id_matched"] = ""
                    row["match_method"] = "none"
                    row["confidence"] = ""
                    row["notes"] = (f"Refused: number matched code '{matched}', but its polygon "
                                    f"'{pct_val}' is named differently.")
            else:
                row["pct_matched"] = ""
                row["unique_id_matched"] = ""
                row["match_method"] = "none"
                row["confidence"] = ""
                row["notes"] = f"UID match '{matched}' has no PCT mapping"

    # --- Auto-single: 1 non-admin report + 1 shapefile → force match ---
    # Use best_candidates (the winning run's list) so the filled value lives
    # in the same identifier space as best_rows. If UID won, translate one
    # more time via uid_name_to_pct so pct_matched is canonically a PCT.
    non_admin = [r for r in best_rows if r["match_method"] != "admin_bucket"]
    if len(non_admin) == 1 and len(best_candidates) == 1:
        r = non_admin[0]
        if not r["pct_matched"] or r["match_method"] not in _EXACT_LIKE_METHODS:
            fill_val = best_candidates[0]
            if uid_run_won and uid_name_to_pct and fill_val not in _contested:
                r["_matched_uid"] = fill_val
                fill_val = uid_name_to_pct.get(fill_val, fill_val)
            _fill(r, fill_val, fips, "auto_single", 100)

    _assign_splits_to_base(best_rows, shapefile_names, uid_name_to_pct, fips)
    _assign_coded_splits_to_base(best_rows, shapefile_names, uid_name_to_pct, fips)
    _assign_ward_precincts(best_rows, shapefile_names, fips)
    _correct_place_type(best_rows, shapefile_names, fips)

    # Last, after every run and every fill: a split precinct that landed on
    # some other precinct's number is a wrong answer, not a weak one.
    n_cleared = _refuse_sub_precinct_mismatch(best_rows)
    if n_cleared:
        logger.warning(
            "matcher: cleared %d sub-precinct match(es) that landed on a "
            "different precinct's number", n_cleared,
        )

    df = _to_df(best_rows)
    # Callers gate UID-label emission on this — showing UID codes when the
    # PCT run won produces the "runs UID, shows PCT" apples-to-oranges bug.
    df.attrs["uid_run_won"] = uid_run_won
    return df


_SPLIT_LABEL_RE = re.compile(r"^\s*0*(\d+)\s*-\s*(\S.*?)\s*$")
_PLAIN_CODE_RE = re.compile(r"^\s*0*(\d+)\s*$")


def _assign_splits_to_base(
    rows: list[dict], shapefile_names: list[str],
    uid_name_to_pct: dict[str, str] | None, fips: str,
) -> int:
    """Send every split of a precinct to that precinct: a many-to-one match.

    Texas counties report a precinct once per overlapping district:
    ``1005 - F99``, ``1005 - L01``, ``1005 - L02`` (Tarrant, 2,985 labels for 707
    precincts), ``101 - FED (FED)`` (Comal), ``1 - 02`` (Nueces), ``1063-03``
    (Dallas).  One-to-one matching left all but one of each unmatched, and the
    part after the hyphen could win outright: Nueces' ``1 - 02`` took precinct
    ``0002`` at 100%.

    🔑 ``1-2`` also means ward 1, precinct 2 in plenty of places, so this judges
    the county rather than the label.  The numbers before the hyphen must repeat,
    and nearly all of them must be plain precinct codes in the shapefile.  A
    county whose shapefile holds ``1-2`` itself has no plain ``1`` to land on, and
    a label the shapefile has verbatim is left alone.
    """
    names = list(shapefile_names) + list((uid_name_to_pct or {}).values())
    code_to_pct: dict[str, set[str]] = {}
    for pct in shapefile_names:
        m = _PLAIN_CODE_RE.match(str(pct))
        if m:
            code_to_pct.setdefault(m.group(1), set()).add(pct)
    for uid_name, pct in (uid_name_to_pct or {}).items():
        m = _PLAIN_CODE_RE.match(str(uid_name))
        if m:
            code_to_pct.setdefault(m.group(1), set()).add(pct)
    if not code_to_pct:
        return 0

    # Wood TX draws the splits themselves (``0011-COQ``, ``0033-HAWK-ESD2``) beside
    # its plain ``0011``.  A base with split-level polygons keeps them.
    drawn: set[str] = set()
    for name in [*shapefile_names, *(uid_name_to_pct or {})]:
        m = re.match(r"^\s*0*(\d+)\s*-\s*\S", str(name))
        if m:
            drawn.add(m.group(1))

    exact = {_exact_key(str(n)) for n in names}
    labelled: list[tuple[dict, str]] = []
    seen: dict[str, int] = {}
    for row in rows:
        label = str(row.get("precinct_report", ""))
        plain = _PLAIN_CODE_RE.match(label)
        if plain:
            seen[plain.group(1)] = seen.get(plain.group(1), 0) + 1
            continue
        m = _SPLIT_LABEL_RE.match(label)
        if m and row.get("match_method") != "admin_bucket":
            seen[m.group(1)] = seen.get(m.group(1), 0) + 1
            if _exact_key(label) not in exact:
                labelled.append((row, m.group(1)))

    if len(labelled) < 3 or len(labelled) * 4 < len(rows):
        return 0
    bases = {base for _, base in labelled}
    repeats = sum(1 for base in bases if seen.get(base, 0) > 1)
    if repeats < 3:
        return 0
    known = [b for b in bases if len(code_to_pct.get(b, ())) == 1]
    if len(known) < 0.9 * len(bases):
        return 0

    moved = 0
    for row, base in labelled:
        pcts = code_to_pct.get(base, set())
        if len(pcts) == 1 and base not in drawn:
            _fill(row, next(iter(pcts)), fips, "split_of_base", 98)
            row["notes"] = f"Split of precinct {base}"
            moved += 1
    if moved:
        logger.info("matcher: %d split label(s) sent to their base precinct", moved)
    return moved


_DECIMAL_SPLIT_RE = re.compile(r"^(.*\S)\.0*([1-9]\d*)$")
#: ``142-25``: a precinct number, a dash, a split number (Colorado).
_DASHED_SPLIT_RE = re.compile(r"^(\d{1,4})\s*-\s*(\d{1,3})$")


def _assign_coded_splits_to_base(
    rows: list[dict], shapefile_names: list[str],
    uid_name_to_pct: dict[str, str] | None, fips: str,
) -> int:
    """Splits written onto a code the shapefile draws once: a many-to-one match.

    * ``CODE.n`` where ``CODE`` is a polygon spelled without its separators:
      AR Sebastian reports ``10F124.1`` and ``10F124.2`` for ``10-F1-24``.
    * A structural ID with one trailing letter, reported with a sibling letter,
      whose ID without the letter is one polygon and with it is none:
      LA East Baton Rouge ``01 002 A`` and ``01 002 B`` are both ``1-2``.

    Before this one-to-one handed the polygon to one split and blanked the rest,
    and the sub-precinct guard then cleared the first as well (it read ``124`` as
    the base): 227 blank rows in Sebastian and 440 in East Baton Rouge.  Rows go
    to ``split_of_base``, which is not an exact method, so a person looks.
    """
    targets: dict[str, str] = {}
    for name in shapefile_names:
        targets.setdefault(str(name), str(name))
    for uid_name, pct in (uid_name_to_pct or {}).items():
        targets.setdefault(str(uid_name), str(pct))

    by_compact: dict[str, set[str]] = {}
    by_key: dict[tuple, set[str]] = {}
    for name, pct in targets.items():
        by_compact.setdefault(_compact(name), set()).add(pct)
        k = _structural_key(name)
        if k is not None:
            for v in (k, _structural_key_stripped(k)):
                if v is not None:
                    by_key.setdefault(v, set()).add(pct)

    def _one(found: set[str] | None) -> str | None:
        return next(iter(found)) if found and len(found) == 1 else None

    moved = 0
    lettered: dict[tuple, list[dict]] = {}
    for row in rows:
        if row.get("match_method") == "admin_bucket":
            continue
        label = str(row.get("precinct_report") or "").strip()
        current = row.get("pct_matched") or ""
        m = _DECIMAL_SPLIT_RE.match(label)
        if m and not by_compact.get(_compact(label)):
            base = _one(by_compact.get(_compact(m.group(1))))
            if base and (not current or current == base):
                _fill(row, base, fips, "split_of_base", 97)
                row["notes"] = f"Split {m.group(2)} of {base}"
                moved += 1
            continue
        k = _structural_key(label)
        if (k and len(k) >= 2 and k[-1][0] == "a" and len(k[-1][1]) == 1
                and not by_key.get(k) and not by_key.get(_structural_key_stripped(k) or ())):
            base_key = k[:-1]
            stripped = _structural_key_stripped(base_key)
            base = _one(by_key.get(base_key)) or (_one(by_key.get(stripped)) if stripped else None)
            if base and (not current or current == base):
                lettered.setdefault((base, base_key), []).append(row)
    for (base, _bk), group in lettered.items():
        letters = {_structural_key(str(r["precinct_report"]))[-1][1] for r in group}
        if len(letters) < 2:
            continue  # one lettered label is not evidence of a split
        for row in group:
            _fill(row, base, fips, "split_of_base", 97)
            row["notes"] = f"Lettered split of {base}"
            moved += 1

    # * ``PRECINCT-SPLIT`` where the polygon carries the precinct's number alone:
    #   CO Adams reports ``142-25``, ``142-26``, ``142-27`` and ``142-28`` for
    #   ``Adams 142``, and Boulder ``406-14`` and ``406-15`` for ``Boulder 406``.
    #   Two or more labels must share the precinct number (a lone ``071-38`` is
    #   left to the number rules), and a label whose digits run together name a
    #   polygon is a code, not a split (TN Shelby's ``10-01`` is ``1001``).
    by_number: dict[int, set[str]] = {}
    spelled: set[str] = set()      # every polygon's digits as written, zeros kept
    for name, pct in targets.items():
        runs = _DIGIT_RUN_RE.findall(name)
        if len(runs) == 1:
            by_number.setdefault(int(runs[0]), set()).add(pct)
        spelled.add("".join(runs))
    dashed: dict[int, list[dict]] = {}
    for row in rows:
        if row.get("match_method") == "admin_bucket":
            continue
        m = _DASHED_SPLIT_RE.match(str(row.get("precinct_report") or "").strip())
        # Zeros kept: "001-69" is not the polygon "169", but "10-01" is "1001".
        if m and m.group(1) + m.group(2) not in spelled:
            dashed.setdefault(int(m.group(1)), []).append(row)
    for number, group in dashed.items():
        base = _one(by_number.get(number))
        if not base or len({str(r["precinct_report"]).strip() for r in group}) < 2:
            continue
        for row in group:
            current = row.get("pct_matched") or ""
            if current and current != base:
                continue
            _fill(row, base, fips, "split_of_base", 97)
            row["notes"] = f"Split {_DASHED_SPLIT_RE.match(str(row['precinct_report']).strip()).group(2)} of {base}"
            moved += 1
    if moved:
        logger.info("matcher: %d coded split(s) sent to their base precinct", moved)
    return moved


_PLACE_PRECINCT_RE = re.compile(r"^(?:city of\s+)?(.+?),\s*(?:pct|precinct)\.?\s*0*(\d+)\s*$", re.I)
_PLACE_WARD_PRECINCT_RE = re.compile(
    r"^(?:city of\s+)?(.+?),\s*(?:ward|district)\s*\d+,\s*(?:pct|precinct)\.?\s*0*(\d+)\s*$", re.I)


def _assign_ward_precincts(rows: list[dict], shapefile_names: list[str], fips: str) -> int:
    """``City of Flint, Precinct 11`` is the shapefile's ``Ward 4, Precinct 11``.

    Flint and Pontiac number precincts across the whole city and the county's
    label leaves the ward out.  Fuzzy scoring read ``Precinct 11`` as ``Ward 1,
    Precinct 1`` at 95%.  The number is unique in the city, so there's nothing to
    guess; a number that appears under two wards stays as it was.
    """
    by_place: dict[tuple[str, str], list[str]] = {}
    for pct in shapefile_names:
        m = _PLACE_WARD_PRECINCT_RE.match(str(pct))
        if m:
            by_place.setdefault((m.group(1).strip().lower(), m.group(2)), []).append(pct)
    if not by_place:
        return 0
    moved = 0
    for row in rows:
        if row.get("match_method") in ("exact_uid", "exact_pct"):
            continue
        m = _PLACE_PRECINCT_RE.match(str(row.get("precinct_report", "")))
        if not m or _PLACE_WARD_PRECINCT_RE.match(str(row.get("precinct_report", ""))):
            continue
        hits = by_place.get((m.group(1).strip().lower(), m.group(2)), [])
        if len(hits) == 1:
            _fill(row, hits[0], fips, "ward_omitted", 98)
            moved += 1
    return moved


_PLACE_TYPE_RE = re.compile(
    r"^(?:(city|village|charter\s+township|township)\s+of\s+)?(.+?)"
    r"(?:\s+(city|village|charter\s+township|township|town|twp))?\s*,\s*(.+)$",
    re.I,
)

#: A Wisconsin-style label that puts the municipality's type IN FRONT:
#: ``T. PLAINFIELD``, ``V Oregon Wds 1-4``, ``C. BERLIN``,
#: ``Village of GENOA CITY Wards 1-5``, ``Town of CITY POINT Ward 1``.  The place
#: must start with a letter, so ``T11 R4 WELS`` and ``C 101`` are not read as one.
_REPORT_KIND_RE = re.compile(
    r"^\s*(?:(t|v|c)\.?|(town|village|city)\s+of)\s+([a-z][a-z .'&-]*?)"
    r"(?:\s+(?:wds?\.?|wards?|w)\s*\d.*)?\s*$",
    re.I,
)
_REPORT_KIND_LETTER = {"t": "town", "v": "village", "c": "city"}


def _report_place_kind(name: str) -> tuple[str, str] | None:
    """``T. PLAINFIELD`` -> ``("town", "plainfield")``; None if no type prefix."""
    m = _REPORT_KIND_RE.match(str(name))
    if not m:
        return None
    kind = _REPORT_KIND_LETTER.get((m.group(1) or "").lower()) or m.group(2).lower()
    place = re.sub(r"\s+", " ", m.group(3)).strip().lower()
    return (kind, place) if place else None


def _kind_canon(kind: str) -> str:
    """A Wisconsin town and a Michigan township are the same kind of place here."""
    return "township" if kind in ("town", "township", "twp", "charter township") else kind


def _place_parts(name: str) -> tuple[str, str, str] | None:
    """``Kalamazoo City, Precinct 2`` -> ``("city", "kalamazoo", "precinct 2")``."""
    m = _PLACE_TYPE_RE.match(str(name).strip())
    if not m:
        return None
    kind = (m.group(1) or m.group(3) or "").lower()
    kind = "township" if "t" in kind and kind != "city" else kind
    return kind, m.group(2).strip().lower(), re.sub(r"\s+", " ", m.group(4)).strip().lower()


def _correct_place_type(rows: list[dict], shapefile_names: list[str], fips: str) -> int:
    """A city's precinct is not the township of the same name's precinct.

    Normalizing strips the place type, so ``Kalamazoo City, Precinct 2`` matched
    ``Kalamazoo Township, Precinct 2`` at 100%.  When the report names a type, the
    match has a different one, and the shapefile holds that place and number with
    the type the report named, the match moves there.
    """
    by_key: dict[tuple[str, str, str], list[str]] = {}
    for pct in shapefile_names:
        parts = _place_parts(pct)
        if parts:
            by_key.setdefault(parts, []).append(pct)
    moved = 0
    for row in rows:
        matched = row.get("pct_matched")
        rep = _place_parts(row.get("precinct_report", ""))
        if not rep or not rep[0]:
            continue
        # A row left blank usually lost its polygon to a wrong-type claim, the
        # same defect from the other side.
        shp = _place_parts(matched) if matched else None
        if matched and (not shp or rep[0] == shp[0]):
            continue
        hits = by_key.get(rep, [])
        if len(hits) == 1:
            _fill(row, hits[0], fips, "place_type", 98)
            moved += 1
    return moved + _correct_prefixed_place_type(rows, shapefile_names, fips)


def _correct_prefixed_place_type(rows: list[dict], shapefile_names: list[str], fips: str) -> int:
    """A town's results never land on the village of the same name.

    Wisconsin reports put the type in front (``T. PLAINFIELD``), the shapefile
    after it (``Plainfield Town, Ward 1``).  Normalizing drops "Village" but not
    "Town", so ``T. PLAINFIELD`` scored closer to ``Plainfield Village, Ward 1``
    and Waushara's and Dane's towns and villages were written swapped
    (found 2026-11-29).

    A row whose report names a type and whose polygon is the same place with a
    different type moves to that place's polygon of the report's type with the
    same ward part.  Failing that it is cleared, since a wrong polygon is worse
    than none, and like any blank row of a typed report it then takes the
    unclaimed polygon of its own place and type whose ward numbers are the
    report's ("V Oregon Wds 1-4" -> "Oregon Village, Wards 1-4"), or the only
    one when the report gives no numbers ("T. Balsam Lake").
    """
    def parts_of(pct: str):
        # "Clayton Town (Polk County), Ward 1": the county note is not the place.
        return _place_parts(re.sub(r"\s*\([^)]*\)", "", str(pct)))

    by_place: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for pct in shapefile_names:
        parts = parts_of(pct)
        if parts and parts[0]:
            by_place.setdefault((_kind_canon(parts[0]), parts[1]), []).append((parts[2], pct))
    if not by_place:
        return 0
    changed = 0
    for row in rows:
        rep = _report_place_kind(row.get("precinct_report", ""))
        if not rep:
            continue
        kind, place = _kind_canon(rep[0]), rep[1]
        matched = row.get("pct_matched")
        if matched:
            shp = parts_of(matched)
            if not shp or not shp[0] or shp[1] != place or _kind_canon(shp[0]) == kind:
                continue
            hits = [p for rest, p in by_place.get((kind, place), []) if rest == shp[2]]
            if len(hits) == 1:
                _fill(row, hits[0], fips, "place_type", 98)
                changed += 1
                continue
            row.update(_empty_row(row["precinct_report"], fips,
                                  notes=f"refused {matched!r}: a {shp[0]}, the report names a {rep[0]}"))
            changed += 1
        claimed = {r.get("pct_matched") for r in rows if r.get("pct_matched")}
        nums = re.findall(r"\d+", str(row["precinct_report"]))
        own = [p for rest, p in by_place.get((kind, place), [])
               if p not in claimed and (re.findall(r"\d+", rest) == nums or not nums)]
        if len(own) == 1:
            _fill(row, own[0], fips, "place_type", 95)
            changed += 1
    return changed


def _match_by_scope(
    report_names: list[str],
    shapefile_names: list[str],
    fips: str,
    unique_ids: list[str] | None,
    uid_name_to_pct: dict[str, str] | None,
    report_scopes: list[str],
    shapefile_scopes: dict[str, str],
) -> pd.DataFrame:
    """Run :func:`match_precincts` once per sub-county scope, then concatenate.

    Every input is narrowed to the scope before the run -- the candidate
    names, the UNIQUE_IDs and the UID->PCT map alike. Narrowing only the
    candidates would leave the UID run matching against the whole county
    through the back door, which is the same cross-town match the scope
    exists to prevent.

    Rows come back in the caller's ``report_names`` order, because callers
    zip this frame against their own precinct list.
    """
    if len(report_scopes) != len(report_names):
        raise ValueError(
            f"report_scopes has {len(report_scopes)} entries for "
            f"{len(report_names)} report names -- they are positional"
        )

    uid_of: dict[str, str] = {}
    for uid in unique_ids or []:
        name = uid.split("-:-", 1)[1].strip() if "-:-" in uid else uid.strip()
        if name:
            uid_of.setdefault(name, uid)

    # A candidate with no scope is visible everywhere; a scoped one only in
    # its own scope.  Both are kept in the caller's original order.
    scopes_present = {s for s in shapefile_scopes.values() if s}
    grouped: dict[str, list[str]] = {}
    for name, scope in zip(report_names, report_scopes):
        key = scope if scope in scopes_present else ""
        grouped.setdefault(key, []).append(name)

    frames: list[pd.DataFrame] = []
    uid_run_won = False
    for scope, names in grouped.items():
        if scope:
            cands = [
                n for n in shapefile_names
                if shapefile_scopes.get(n, "") in ("", scope)
            ]
        else:
            cands = list(shapefile_names)
            if names:
                logger.warning(
                    "matcher: %d report precinct(s) carry no sub-county scope "
                    "and were matched against the whole county: %s",
                    len(names), names[:5],
                )
        scoped_uids = (
            [uid_of[n] for n in cands if n in uid_of] if unique_ids is not None
            else None
        )
        scoped_map = (
            {k: v for k, v in uid_name_to_pct.items()
             if shapefile_scopes.get(k, "") in ("", scope)}
            if uid_name_to_pct is not None and scope else uid_name_to_pct
        )
        frame = match_precincts(
            names, cands, fips=fips, unique_ids=scoped_uids,
            uid_name_to_pct=scoped_map,
        )
        uid_run_won = uid_run_won or bool(frame.attrs.get("uid_run_won"))
        frames.append(frame)

    if not frames:
        return _to_df([])

    out = pd.concat(frames, ignore_index=True)
    order = {name: i for i, name in enumerate(report_names)}
    out = (
        out.assign(_o=out["precinct_report"].map(order))
        .sort_values("_o", kind="stable")
        .drop(columns="_o")
        .reset_index(drop=True)
    )
    out.attrs["uid_run_won"] = uid_run_won
    logger.info(
        "matcher: matched %d precinct(s) across %d sub-county scope(s); "
        "%d matched",
        len(report_names), len([s for s in grouped if s]),
        int((out["pct_matched"] != "").sum()),
    )
    return out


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
        _refuse_fuzzy_number_conflict(row, pct_report)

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
                _refuse_fuzzy_number_conflict(row, pct_report)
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
            if not _refuse_if_ambiguous_numeric_tail(
                row, pct_report, best_pct_res, norm_pct_list, pct_values,
            ):
                _refuse_fuzzy_number_conflict(row, pct_report)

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


def _digit_string(name: str) -> str:
    """Every digit in ``name``, run together, leading zeros dropped."""
    return "".join(re.findall(r"\d", name)).lstrip("0")


def _refuse_fuzzy_number_conflict(row: dict, pct_report: str) -> bool:
    """Clear a just-committed fuzzy match whose numbers contradict the report.

    Both sides carry numbers and they share none: KS Cowley "Winfield 1A"
    scored 91 against "Winfield Ward 6 A", KS Douglas "W Eudora 52 City" 96
    against "West Eudora Precinct 50 City".  The words agree because every
    precinct in a town shares them; the number is the precinct, and it says
    no.  The candidate is kept in ``fuzzy_candidate_2`` for the reviewer.
    """
    pct = row.get("pct_matched") or ""
    # A leading structural ID is an index, not the precinct's number: TN
    # Sevier "1-1 Caton's Chapel" is the shapefile's "Catons Chapel 8", Sumner
    # "10-1 Vol State" its "1001 Vol State College".  Only numbers in the rest
    # of the label are evidence.
    split = _split_leading_structural_id(pct_report)
    compared = split[1] if split is not None else pct_report
    a, b = set(_numeric_multiset(compared)), set(_numeric_multiset(pct))
    if not a or not b or a & b:
        return False
    # The same digits with the separator moved or dropped are not a
    # contradiction: TN Shelby reports "01-01" for the shapefile's "0101".
    if _digit_string(pct_report) == _digit_string(pct):
        return False
    row["fuzzy_candidate_2"] = f"{pct} ({row.get('confidence')})"
    row["pct_matched"] = ""
    row["unique_id_matched"] = ""
    row["match_method"] = "none"
    row["confidence"] = ""
    row["notes"] = (
        f"Refused fuzzy match: its numbers {sorted(b)} share none with the "
        f"report's {sorted(a)}."
    )
    return True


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


# ---------------------------------------------------------------------------
# Enumerated names: a reported unit that lists the precincts it combines
# ---------------------------------------------------------------------------
#
# Jackson County MO (2026-11-15) reports polling groups by listing precincts, and its
# shapefile splits each precinct into lettered pieces:
#
#     report  "B101,02,03,10,11"   -> B1 precincts 1, 2, 3, 10, 11
#             "B205, B6 03,04,05"  -> B2 5; B6 3, 4, 5        (the code carries forward)
#     shape   "B1-01/A", "B1-01/B", "B1-02/A", ...
#
# and Kansas City, inside it, lists ward precincts:
#
#     report  "Kansas City W6-P3,7,8,20,22"
#     shape   "Kansas City Ward 06 Precinct 03", ...
#
# No similarity score can join "B101,02" to five polygons; reading the list can, and
# exactly.  A name is taken here only if every item it lists is found, and the stage
# steps aside -- leaving the cascade to decide -- for a one-item name that is one polygon.

_ENUM_WP = re.compile(r"^(?P<place>.*?)\s*\bW(?:ARD)?\s*0*(?P<w>\d+)\s*-?\s*P(?:CT|RECINCT)?\s*-?\s*0*(?P<p>\d+)$")
_ENUM_CN = re.compile(r"^(?P<code>[A-Z]{1,3}\d?)\s*[- ]\s*0*(?P<n>\d{1,3})$")
_ENUM_CN_FUSED = re.compile(r"^(?P<code>[A-Z]{1,3}\d?)(?P<n>\d{2})$")
_ENUM_NUM = re.compile(r"^0*(\d{1,3})$")
_SHP_WP = re.compile(r"^(?P<place>.*?)\s*\bWARD\s*0*(?P<w>\d+)\s*,?\s*PRECINCT\s*0*(?P<p>\d+)\s*$")
#: "B1-04/A" and, once, "B1-08A" -- the piece letter with no slash.
_SHP_CN = re.compile(r"^\W*(?P<code>[A-Z]{1,3}\d?)-0*(?P<n>\d{1,3})(?:/\S*|[A-Z])?$")


def _enum_place(text: str) -> str:
    return " ".join(re.findall(r"[A-Z]+", text.upper()))


def _shapefile_enum_index(shapefile_names: list[str]) -> dict[tuple, list[str]]:
    """``{key: [PCT, ...]}`` -- every piece of every precinct, under that precinct's key."""
    index: dict[tuple, list[str]] = {}
    for name in shapefile_names:
        text = " ".join(str(name).upper().split())
        m = _SHP_WP.match(text)
        if m:
            key = ("wp", _enum_place(m.group("place")), int(m.group("w")), int(m.group("p")))
        else:
            m = _SHP_CN.match(text)
            if not m:
                continue
            key = ("cn", m.group("code"), int(m.group("n")))
        index.setdefault(key, []).append(name)
    return index


def _report_enum_keys(name: str, codes: set[str]) -> list[tuple] | None:
    """The precinct keys a reported name lists, or ``None`` if it is not such a list."""
    text = " ".join(str(name).upper().split())
    # Kansas City once writes "W15,P-1,2,4,11" for "W15-P1,2,4,11".
    text = re.sub(r"\bW(\d+)\s*,\s*P\s*-?\s*", r"W\1-P", text)
    items = [p.strip() for p in re.split(r"[,&]", text) if p.strip()]
    if not items:
        return None
    keys: list[tuple] = []
    carry: tuple | None = None          # ("wp", place, ward) or ("cn", code)
    for item in items:
        m = _ENUM_WP.match(item)
        if m:
            carry = ("wp", _enum_place(m.group("place")), int(m.group("w")))
            keys.append((*carry, int(m.group("p"))))
            continue
        m = _ENUM_CN.match(item) or _ENUM_CN_FUSED.match(item)
        if m and m.group("code") in codes:
            carry = ("cn", m.group("code"))
            keys.append((*carry, int(m.group("n"))))
            continue
        m = _ENUM_NUM.match(item)
        if m and carry is not None:
            keys.append((*carry, int(m.group(1))))
            continue
        return None
    return keys


def _resolve_enum_key(key: tuple, index: dict[tuple, list[str]]) -> list[str] | None:
    if key in index:
        return index[key]
    if key[0] == "wp" and not key[1]:
        # No place written on the report ("W6-P3"): only a ward/precinct pair one place has.
        found = [v for k, v in index.items() if k[0] == "wp" and k[2:] == key[2:]]
        return found[0] if len(found) == 1 else None
    if key[0] == "wp":
        # A place the report writes and the shapefile does not ("Kansas City" vs none).
        found = [v for k, v in index.items() if k[0] == "wp" and k[2:] == key[2:]
                 and (not k[1] or k[1] == key[1])]
        return found[0] if len(found) == 1 else None
    return None


def _key_label(key: tuple) -> str:
    return f"Ward {key[2]} Precinct {key[3]}" if key[0] == "wp" else f"{key[1]}-{key[2]:02d}"


def _enumerated_matches(
    report_names: list[str], shapefile_names: list[str], missing: dict[str, str] | None = None,
) -> dict[str, list[str]]:
    """``{report name: [PCT, ...]}`` for the names that list precincts, all of them found.

    ``missing`` collects, per listing name that is not taken, the precincts the shapefile
    does not have -- so a reviewer is told why, rather than left to guess.
    """
    index = _shapefile_enum_index(shapefile_names)
    if not index:
        return {}
    codes = {k[1] for k in index if k[0] == "cn"}
    out: dict[str, list[str]] = {}
    for name in report_names:
        if _is_admin_bucket(name):
            continue
        keys = _report_enum_keys(name, codes)
        if not keys:
            continue
        pcts: list[str] = []
        absent = []
        for key in keys:
            found = _resolve_enum_key(key, index)
            if not found:
                absent.append(_key_label(key))
                continue
            pcts.extend(p for p in found if p not in pcts)
        if absent:
            if missing is not None:
                missing[name] = ("not in the shapefile: " + ", ".join(absent)
                                 + (f"; found: {'|'.join(pcts)}" if pcts else ""))
            continue
        # A ward/precinct pair is an exact key even alone; a lone code-number naming one
        # polygon is an ordinary name match, left to the cascade.
        if len(keys) > 1 or len(pcts) > 1 or keys[0][0] == "wp":
            out[name] = pcts
    # A polygon two reported names both list is a conflict for a person, not for this.
    owners: dict[str, list[str]] = {}
    for name, pcts in out.items():
        for p in pcts:
            owners.setdefault(p, []).append(name)
    contested = {n for names in owners.values() if len(names) > 1 for n in names}
    if contested:
        logger.warning("matcher: %d enumerated name(s) list the same polygon; left to review: %s",
                       len(contested), sorted(contested)[:5])
    return {n: p for n, p in out.items() if n not in contested}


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


# ---------------------------------------------------------------------------
# Multi-polygon precincts
# ---------------------------------------------------------------------------

#: How a shapefile writes "a piece of polygon X": ``X:M`` (Utah), ``X - OSGOOD``
#: (IN Ripley), ``X ANX`` -- and, only for a family whose base isn't drawn,
#: ``X Exclave A`` (Kansas) and a letter on the number (Volusia ``Precinct
#: 103A`` / ``103B``).
#:
#: Measured 2026-11-10: joined to a polygon a row already holds, a lettered
#: piece was right 32 times and wrong 95 (LA County's ``0070005A`` and
#: ``0070005B`` are two precincts; KS Lyon keeps ``04A`` apart and folds ``05A``
#: in), and an exclave 7 and 12.  As a family for a blank row: 50 and 0.
_PIECE_RES = (
    re.compile(r"^(.*\S):[^:]+$"),
    re.compile(r"^(.*\S)\s+-\s*[A-Za-z].*$"),
    re.compile(r"^(.*\S)\s+(?:anx|annex)$", re.I),
)
_FAMILY_ONLY_RES = (
    re.compile(r"^(.*\S)\s+(?:exclave|enclave)\b.*$", re.I),
    re.compile(r"^(.*\d)[A-Za-z]$"),
)

#: Below every exact method on purpose: a polygon joined this way is an
#: inference about how the county drew its pieces, and the row goes to review.
SUB_POLYGON_CONFIDENCE = 90


def _compact(value) -> str:
    """Letters and digits only, upper case: ``11 CC 1`` and ``11CC1`` agree."""
    return re.sub(r"[^0-9A-Za-z]", "", str(value or "")).upper()


def _sub_polygon_parents(label: str, *, family: bool = True) -> list[str]:
    out = []
    for rx in (*_PIECE_RES, *_FAMILY_ONLY_RES) if family else _PIECE_RES:
        m = rx.match(str(label).strip())
        if m and m.group(1).strip() and m.group(1).strip() not in out:
            out.append(m.group(1).strip())
    return out


def attach_sub_polygons(match_df: pd.DataFrame, shapefile_pcts: list[str], fips: str = "") -> pd.DataFrame:
    """Give a precinct the pieces the shapefile draws separately.

    Utah writes ``Precinct 02HOWL`` and ``Precinct 02HOWL:M``, Indiana's Ripley
    ``CENTER 01`` and ``CENTER 01 - OSGOOD``, Kansas ``Florence Ward 1`` and
    ``Florence Ward 1 Exclave``; the results report the precinct once.  The
    matcher found the base polygon and left the piece unclaimed, so the row was
    an incomplete answer (247 of the 324 disagreements in the 2026-11-10
    benchmark) and the piece an orphan.

    Two moves, both only onto polygons **no row claims**:

    * an unclaimed piece joins the one row that claims its base;
    * a reported precinct with no match takes every unclaimed piece whose base
      it names, when the base is not a polygon itself (Volusia ``103`` ->
      ``Precinct 103A|Precinct 103B``, UT Iron ``11 BH`` -> ``11BH:1|11BH:2``)
      and no other blank row names the same base.

    A changed row's method becomes ``sub_polygons`` at
    :data:`SUB_POLYGON_CONFIDENCE`: not an exact method, so the county is
    looked at (it already was, for the orphan).
    """
    if match_df.empty or not shapefile_pcts:
        return match_df
    rows = match_df.to_dict("records")
    universe = [str(p).strip() for p in shapefile_pcts if str(p).strip()]
    uset = set(universe)
    claimed: dict[str, list[int]] = {}
    for i, r in enumerate(rows):
        if r.get("match_method") == "admin_bucket":
            continue
        for part in str(r.get("pct_matched") or "").split("|"):
            if part.strip():
                claimed.setdefault(part.strip(), []).append(i)
    orphans = [p for p in universe if p not in claimed]
    if not orphans:
        return match_df

    def _mark(row: dict, parts: list[str], note: str) -> None:
        row["pct_matched"] = "|".join(parts)
        row["unique_id_matched"] = "|".join(f"{fips}-:-{p}" if fips else p for p in parts)
        row["match_method"] = "sub_polygons"
        conf = row.get("confidence")
        try:
            conf = float(conf)
        except (TypeError, ValueError):
            conf = SUB_POLYGON_CONFIDENCE
        row["confidence"] = min(conf if conf == conf else SUB_POLYGON_CONFIDENCE, SUB_POLYGON_CONFIDENCE)
        row["notes"] = note

    changed = 0
    # 1. A piece joins the row that holds its base.
    by_row: dict[int, list[str]] = {}
    unplaced: list[str] = []
    # A claimed polygon's own base, so a piece can also follow a sibling piece
    # when the base itself isn't drawn (UT Iron "11CC5:1" claimed, "11CC5:2" not).
    #
    # Only a row whose REPORT names the base takes a piece: UT Summit reports
    # "22ECOR:5", one piece, and must not be handed "22ECOR:8" as well.
    def _names(i: int, base: str) -> bool:
        rep = str(rows[i].get("precinct_report") or "")
        if "(" in rep or "(" in base:
            # Normalizing drops a parenthesis, and CT Orange's "(District 1)"
            # is the precinct: "Orange ... Center (District 1)" does not name
            # "Orange ... Center", the base of districts 2 and 3 as well.
            return _compact(rep) == _compact(base)
        return (_normalize_name(rep) == _normalize_name(base)
                or (_compact(rep) != "" and _compact(rep) == _compact(base)))

    sibling_owner: dict[str, set[int]] = {}
    for pct, idx in claimed.items():
        for b in _sub_polygon_parents(pct, family=False):
            if b not in uset:
                sibling_owner.setdefault(b, set()).update(idx)
    for p in orphans:
        bases = _sub_polygon_parents(p, family=False)
        owners = {i for b in bases if b in uset for i in claimed.get(b, []) if _names(i, b)}
        if not owners:
            owners = {i for b in bases for i in sibling_owner.get(b, ()) if _names(i, b)}
        if len(owners) == 1:
            by_row.setdefault(owners.pop(), []).append(p)
        else:
            unplaced.append(p)
    for i, pieces in by_row.items():
        row = rows[i]
        parts = [x for x in str(row["pct_matched"]).split("|") if x.strip()] + sorted(pieces)
        _mark(row, parts, f"Also given the separately drawn piece(s) {sorted(pieces)} of its polygon.")
        changed += 1

    # 2. A blank row takes a family of pieces whose base is not drawn.  The
    # base is compared normalized and also as bare letters and digits, because
    # normalizing reads UT Iron's "11 CC 1" as a sequence number plus "CC 1".
    families: dict[str, set[str]] = {}
    for p in unplaced:
        for b in _sub_polygon_parents(p):
            if b not in uset:
                families.setdefault(b, set()).add(p)
    if families:
        blank_idx = [i for i, r in enumerate(rows)
                     if not r.get("pct_matched") and r.get("match_method") != "admin_bucket"]
        keys = {i: (_normalize_name(str(rows[i].get("precinct_report") or "")),
                    _compact(rows[i].get("precinct_report")))
                for i in blank_idx}
        taken: dict[int, set[str]] = {}
        contested: set[int] = set()
        for base, pieces in families.items():
            bn, bc = _normalize_name(base), _compact(base)
            hits = [i for i in blank_idx
                    if (bn and keys[i][0] == bn) or (bc and keys[i][1] == bc)]
            if len(hits) != 1:
                continue
            if hits[0] in taken:
                contested.add(hits[0])
            taken.setdefault(hits[0], set()).update(pieces)
        for i, pieces in taken.items():
            if i in contested:
                continue  # two different bases named by one report: no guess
            pieces_l = sorted(pieces)
            _mark(rows[i], pieces_l,
                  f"Matched the separately drawn pieces {pieces_l} of one precinct.")
            changed += 1
    if not changed:
        return match_df
    logger.info("matcher: %d row(s) given separately drawn polygon pieces", changed)
    out = _to_df(rows)
    out.attrs.update(match_df.attrs)
    return out
