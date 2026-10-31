"""Tests for the precinct name matching engine."""

from crosswalker.matcher import (
    match_precincts,
    CROSSWALK_COLUMNS,
    _normalize_name,
    _extract_numeric_id,
)


def test_exact_match():
    report = ["Precinct 1", "Precinct 2"]
    shapefile = ["Precinct 1", "Precinct 2", "Precinct 3"]
    df = match_precincts(report, shapefile)
    assert list(df.columns) == CROSSWALK_COLUMNS
    assert len(df) == 2
    row1 = df[df["precinct_report"] == "Precinct 1"].iloc[0]
    assert row1["pct_matched"] == "Precinct 1"
    assert row1["match_method"] == "exact_pct"
    assert row1["confidence"] == 100


def test_case_insensitive_exact():
    df = match_precincts(["precinct 1"], ["Precinct 1"])
    assert df.iloc[0]["pct_matched"] == "Precinct 1"
    assert df.iloc[0]["match_method"] == "exact_pct"


def test_normalized_match():
    df = match_precincts(["PCT 001"], ["Precinct 1"])
    row = df.iloc[0]
    assert row["pct_matched"] == "Precinct 1"
    assert row["match_method"] == "normalized_pct"


def test_numeric_id_match():
    df = match_precincts(["01  Grace Fellowship Church"], ["Precinct 1"])
    row = df.iloc[0]
    assert row["pct_matched"] == "Precinct 1"
    assert row["match_method"] == "numeric_id"


def test_fuzzy_match():
    df = match_precincts(
        ["Springfeld Township"],
        ["Springfield Township", "Greenville Borough"],
    )
    row = df.iloc[0]
    assert row["pct_matched"] == "Springfield Township"
    assert "fuzzy" in row["match_method"]
    assert row["confidence"] >= 80


def test_no_match():
    df = match_precincts(["ZZZZZ"], ["Alpha", "Beta"])
    row = df.iloc[0]
    assert row["pct_matched"] == ""
    assert row["match_method"] == "none"


def test_admin_bucket_detected():
    df = match_precincts(["Provisional Ballots", "Precinct 1"], ["Precinct 1"])
    admin_row = df[df["precinct_report"] == "Provisional Ballots"].iloc[0]
    assert admin_row["match_method"] == "admin_bucket"


def test_fips_uid_matching():
    report = ["Downtown"]
    shapefile = ["Downtown", "Uptown"]
    df = match_precincts(report, shapefile, fips="12345")
    row = df.iloc[0]
    assert row["pct_matched"] == "Downtown"
    assert row["unique_id_matched"] == "12345-:-Downtown"


def test_empty_shapefile_returns_all_unmatched():
    df = match_precincts(["A", "B"], [])
    assert len(df) == 2
    assert all(df["match_method"] == "none")


def test_compass_expansion():
    df = match_precincts(["1NE"], ["1 Northeast"])
    row = df.iloc[0]
    assert row["pct_matched"] == "1 Northeast"


def test_sequence_prefix_strip():
    """Nebraska-style: '11 1-A' should match '1A'."""
    df = match_precincts(["11 1-A"], ["1A"])
    row = df.iloc[0]
    assert row["pct_matched"] == "1A"
    assert row["match_method"] in ("normalized_pct", "exact_pct")


def test_hyphen_sequence_prefix_strip():
    """CT-style: '1-Chesprocott - District 3-1' should match 'Chesprocott - District 3-1'."""
    df = match_precincts(
        ["1-Chesprocott - District 3-1"],
        ["Chesprocott - District 3-1"],
    )
    row = df.iloc[0]
    assert row["pct_matched"] == "Chesprocott - District 3-1"
    assert row["match_method"] == "normalized_pct"


# ---------------------------------------------------------------------------
# Normalization unit tests
# ---------------------------------------------------------------------------


def test_normalize_ordinals():
    """1st Ward → 1, 2nd Precinct → 2."""
    assert _normalize_name("1st Ward") == "1"
    assert _normalize_name("2nd Precinct") == "2"
    assert _normalize_name("3rd District") == "3"
    assert _normalize_name("10th Ward") == "10"


def test_normalize_ward_abbreviation():
    """W+digit (no space) → stripped to bare number.

    A standalone "W" with a space falls through to the bare-letter compass
    rule (W → west) — disambiguating spaced ward labels from W-prefixed
    place names was unsafe, so the no-space variant is the only one we
    treat as a ward abbreviation.
    """
    assert _normalize_name("W1") == "1"
    assert _normalize_name("w3") == "3"
    assert _normalize_name("W 2") == "west 2"


def test_normalize_parenthetical():
    """(AG) Allens Grove → allens grove."""
    assert _normalize_name("(AG) Allens Grove") == "allens grove"


def test_normalize_letter_digit_split():
    """CV01 → cv 1, 10A → 10 a."""
    assert _normalize_name("CV01") == "cv 1"
    assert _normalize_name("10A") == "10 a"


def test_normalize_hyphen_to_space():
    """Hyphens become spaces, not concatenation."""
    assert _normalize_name("GRAND RIVER-MONROE") == "grand river monroe"


# ---------------------------------------------------------------------------
# Numeric ID extraction — tightened
# ---------------------------------------------------------------------------


def test_numid_double_space():
    assert _extract_numeric_id("01  Grace Fellowship Church") == "1"


def test_numid_simple_precinct():
    assert _extract_numeric_id("Precinct 1") == "1"


def test_numid_rejects_long_name():
    """Names with long non-numeric tokens should NOT yield a numeric ID."""
    assert _extract_numeric_id("EVANSDALE WARD 1") is None
    assert _extract_numeric_id("Grace Fellowship Church 3") is None


def test_numid_allows_short_label():
    """Short labels like P1 should still work."""
    assert _extract_numeric_id("P1") == "1"
    assert _extract_numeric_id("P 1") == "1"


# ---------------------------------------------------------------------------
# Prefix match
# ---------------------------------------------------------------------------


def test_prefix_match_short_to_long():
    """Report 'ALLEMAN' should match shapefile 'ALLEMAN 1' via prefix."""
    df = match_precincts(["ALLEMAN"], ["ALLEMAN 1", "BELMOND 1"])
    row = df.iloc[0]
    assert row["pct_matched"] == "ALLEMAN 1"
    assert row["match_method"] == "prefix_match"
    assert row["confidence"] == 95


def test_prefix_match_long_to_short():
    """Report 'AUBURN PCT 8' should match shapefile 'Auburn' via prefix."""
    df = match_precincts(["AUBURN PCT 8"], ["Auburn", "Baker"])
    row = df.iloc[0]
    assert row["pct_matched"] == "Auburn"
    assert row["match_method"] == "prefix_match"
    assert row["confidence"] == 95


def test_prefix_match_requires_unique():
    """Prefix match should NOT fire when multiple candidates match."""
    df = match_precincts(
        ["ALLEMAN"],
        ["ALLEMAN 1", "ALLEMAN 2", "BELMOND 1"],
    )
    row = df.iloc[0]
    # Should NOT be prefix_match (ambiguous — both ALLEMAN 1 and ALLEMAN 2)
    assert row["match_method"] != "prefix_match"


def test_prefix_match_low_coverage():
    """Prefix match should work even when report name is much longer."""
    df = match_precincts(
        ["Goshen/City of Atalissa"],
        ["GOSHEN", "LAKE", "MOSCOW"],
    )
    row = df.iloc[0]
    assert row["pct_matched"] == "GOSHEN"
    assert row["match_method"] == "prefix_match"


def test_written_ordinal_normalization():
    """'Muscatine First' should match 'MUSCATINE 1'."""
    df = match_precincts(
        ["Muscatine First", "Muscatine Tenth"],
        ["MUSCATINE 1", "MUSCATINE 10", "MUSCATINE 2"],
    )
    row1 = df[df["precinct_report"] == "Muscatine First"].iloc[0]
    assert row1["pct_matched"] == "MUSCATINE 1"
    assert row1["match_method"] == "normalized_pct"

    row10 = df[df["precinct_report"] == "Muscatine Tenth"].iloc[0]
    assert row10["pct_matched"] == "MUSCATINE 10"
    assert row10["match_method"] == "normalized_pct"


def test_dotted_uid_codes_survive_sub_precinct_guard():
    """NC Buncombe 2026: the ENR reports codes ("01.1"), PCT holds polling-place
    names, and the codes live in UNIQUE_ID. The UID run matches every code, then
    pct_matched becomes the name; the sub-precinct guard must judge the code it
    matched, not the name (which has no digits), or every match is cleared."""
    codes = ["01.1", "02.1", "08.2", "08.3", "14.2"]
    names = ["STEPHENS LEE COMMUNITY CENTER", "MONTFORD COMMUNITY CENTER",
             "SHILOH COMMUNITY CENTER", "FAITH TABERNACLE CHRISTIAN CENTER",
             "ASHEVILLE PRE-SCHOOL"]
    df = match_precincts(
        codes, names, fips="37021",
        unique_ids=[f"37021-:-{c}" for c in codes],
        uid_name_to_pct=dict(zip(codes, names)),
    )
    got = dict(zip(df["precinct_report"], df["pct_matched"]))
    assert got == dict(zip(codes, names))
    assert set(df["match_method"]) == {"exact_uid"}


def test_sub_precinct_guard_still_clears_transposed_uid_match():
    """The guard still applies on the UID run: "745.1" may only land on 745."""
    df = match_precincts(
        ["745.1"], ["PLACE A", "PLACE B"], fips="12086",
        unique_ids=["12086-:-451", "12086-:-999"],
        uid_name_to_pct={"451": "PLACE A", "999": "PLACE B"},
    )
    assert df.iloc[0]["pct_matched"] in ("", None)


# --- OH 2026-11-03 ENR files (Josh 2026-10-30: "improve the matcher in Cuyahoga ... summit as well") -------------

def test_parse_structural_drops_a_sequence_number():
    """Summit's ENR names lead with a sequence number ("001 AKRON 1-A"); left on, every precinct was its own group."""
    from crosswalker.matcher import _parse_structural
    assert _parse_structural("001 AKRON 1-A") == ("AKRON", "1", "A")
    assert _parse_structural("316 BATH TWP A") == ("BATH TWP", "", "A")
    assert _parse_structural("AK01-A") == ("AK", "1", "A")


def test_parse_structural_hyphenated_ward():
    """Cuyahoga: "BEDFORD -01-A" (ENR) and "BEDFORD-01-A" (shapefile) are town, ward, letter."""
    from crosswalker.matcher import _parse_structural
    assert _parse_structural("BEDFORD -01-A") == ("BEDFORD", "1", "A")
    assert _parse_structural("BEDFORD-01-A") == ("BEDFORD", "1", "A")
    assert _parse_structural("BAY VILLAGE-02-C") == ("BAY VILLAGE", "2", "C")
    assert _parse_structural("BRECKSVILLE -00-H") == ("BRECKSVILLE", "0", "H")


def test_cuyahoga_heights_towns_stay_apart():
    """Stripping "heights" merges BEDFORD and BEDFORD HEIGHTS; the structural step keeps the towns apart."""
    shp = [f"{t}-0{w}-{l}" for t in ("BEDFORD", "BEDFORD HEIGHTS") for w in (1, 2) for l in "AB"]
    rpt = [f"{t} -0{w}-{l}" for t in ("BEDFORD", "BEDFORD HEIGHTS") for w in (1, 2) for l in "AB"]
    df = match_precincts(rpt, shp, fips="39035")
    got = dict(zip(df["precinct_report"], df["pct_matched"]))
    assert got == {r: r.replace(" -", "-") for r in rpt}


def test_summit_abbreviated_towns():
    """Summit's shapefile abbreviates the towns: AKRON 1-A is AK01-A, NFLD CTR TWP A is NOFI-A."""
    shp = [f"AK0{w}-{l}" for w in (1, 2) for l in "ABC"] + [f"NOFI-{l}" for l in "ABCD"] + [f"COPL-{l}" for l in "ABC"]
    rpt = ([f"{i:03d} AKRON {w}-{l}" for i, (w, l) in enumerate([(w, l) for w in (1, 2) for l in "ABC"], 1)]
           + [f"{344 + i} NFLD CTR TWP {l}" for i, l in enumerate("ABCD")] + [f"{325 + i} COPLEY TWP {l}" for i, l in enumerate("ABC")])
    df = match_precincts(rpt, shp, fips="39153")
    got = dict(zip(df["precinct_report"], df["pct_matched"]))
    assert got["001 AKRON 1-A"] == "AK01-A" and got["006 AKRON 2-C"] == "AK02-C"
    assert got["344 NFLD CTR TWP A"] == "NOFI-A" and got["347 NFLD CTR TWP D"] == "NOFI-D"
    assert got["325 COPLEY TWP A"] == "COPL-A"


def test_exact_match_ignores_spacing_around_hyphens():
    """Cuyahoga's ENR "BEDFORD -06-A" is the shapefile's "BEDFORD-06-A" exactly. When BEDFORD's ENR list has a
    precinct the shapefile lacks (-06-B), the structural step can't pair the towns, and stripping "heights" makes
    BEDFORD and BEDFORD HEIGHTS look alike; the exact match must not need either."""
    shp = ["BEDFORD-06-A", "BEDFORD HEIGHTS-06-A", "BEDFORD HEIGHTS-06-B", "CLEVELAND HEIGHTS-04-F"]
    rpt = ["BEDFORD -06-A", "BEDFORD -06-B", "BEDFORD HEIGHTS -06-A", "BEDFORD HEIGHTS -06-B",
           "CLEVELAND -04-F", "CLEVELAND HEIGHTS -04-F"]
    df = match_precincts(rpt, shp, fips="39035")
    got = dict(zip(df["precinct_report"], df["pct_matched"].fillna("")))
    meth = dict(zip(df["precinct_report"], df["match_method"]))
    assert got["BEDFORD -06-A"] == "BEDFORD-06-A" and meth["BEDFORD -06-A"] == "exact_pct"
    assert got["BEDFORD HEIGHTS -06-B"] == "BEDFORD HEIGHTS-06-B"
    assert got["CLEVELAND HEIGHTS -04-F"] == "CLEVELAND HEIGHTS-04-F"
    assert got["CLEVELAND -04-F"] != "CLEVELAND HEIGHTS-04-F"
    assert got["BEDFORD -06-B"] not in ("BEDFORD HEIGHTS-06-B",)


def test_cuyahoga_codes_with_the_same_ward_sets():
    """The 2026-10-31 shapefile names Cuyahoga's precincts by town code (BAYV01A). Towns with the same ward set must
    pair by abbreviation, not by chance: Bay Village / Brook Park / Parma Heights, Maple / Mayfield Heights, and the
    one-precinct villages, where a trailing V is an unwritten "Village" (BHV, HHV, HVV, WDMV)."""
    sets = {"BAY VILLAGE": "BAYV", "BROOK PARK": "BRPK", "PARMA HEIGHTS": "PAHT"}
    two = {"MAPLE HEIGHTS": "MPHT", "MAYFIELD HEIGHTS": "MAHT"}
    one = {"BROOKLYN HEIGHTS": "BHV", "BRATENAHL": "BRTNL", "BENTLEYVILLE": "BNTLY", "HIGHLAND HILLS": "HHV",
           "HUNTING VALLEY": "HVV", "WOODMERE": "WDMV", "NEWBURGH HEIGHTS": "NEHT", "NORTH RANDALL": "NRAN"}
    rpt, truth = [], {}
    for town, code in sets.items():
        for w in (1, 2):
            for l in "AB":
                truth[f"{town} -0{w}-{l}"] = f"{code}0{w}{l}"
    for town, code in two.items():
        for l in "ABC":
            truth[f"{town} -01-{l}"] = f"{code}01{l}"
    for town, code in one.items():
        truth[f"{town} -00-A"] = f"{code}00A"
    rpt = list(truth)
    df = match_precincts(rpt, sorted(truth.values()), fips="39035")
    got = dict(zip(df["precinct_report"], df["pct_matched"].fillna("")))
    assert got == truth


def test_cleveland_ward_sets_nearly_agree():
    """ENR CLEVELAND has a precinct the shapefile lacks; the near-equal ward sets still pair, the extra stays empty."""
    shp = [f"CLEVE0{w}{l}" for w in (1, 2, 3) for l in "ABC"] + [f"CLHT0{w}{l}" for w in (1, 2) for l in "AB"]
    rpt = [f"CLEVELAND -0{w}-{l}" for w in (1, 2, 3) for l in "ABC"] + ["CLEVELAND -03-D"] + \
          [f"CLEVELAND HEIGHTS -0{w}-{l}" for w in (1, 2) for l in "AB"]
    df = match_precincts(rpt, shp, fips="39035")
    got = dict(zip(df["precinct_report"], df["pct_matched"].fillna("")))
    assert got["CLEVELAND -02-B"] == "CLEVE02B" and got["CLEVELAND HEIGHTS -02-A"] == "CLHT02A"
    assert got["CLEVELAND -03-D"] == ""
