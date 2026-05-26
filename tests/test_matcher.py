"""Tests for the precinct name matching engine."""

from crosswalker.matcher import match_precincts, CROSSWALK_COLUMNS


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
    df = match_precincts(["Springfeld Township"], ["Springfield Township"])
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
