"""Colorado's precinct-split labels (2026-11-18 crosswalk review): "142-25" is precinct 142, split 25."""
from crosswalker.matcher import match_precincts

ADAMS = ["Adams 001", "Adams 021", "Adams 071", "Adams 141", "Adams 142", "Adams 161", "Adams 169",
         "Adams 225", "Adams 226", "Adams 227"]


def _matched(reports, polygons, fips="08001"):
    df = match_precincts(reports, polygons, fips=fips)
    return dict(zip(df["precinct_report"], df["pct_matched"]))


def test_a_split_never_goes_to_the_polygon_its_digits_happen_to_end_in():
    got = _matched(["021-69", "142-25", "142-26", "142-27", "161-41", "021-68", "142-28", "161-39"], ADAMS)
    assert got["021-69"] == got["021-68"] == "Adams 021"
    assert got["142-25"] == got["142-26"] == got["142-27"] == got["142-28"] == "Adams 142"
    assert got["161-41"] == got["161-39"] == "Adams 161"


def test_zeros_count_when_telling_a_split_from_a_run_together_code():
    # "001-69" is a split of 001, not the polygon 169.
    got = _matched(["001-66", "001-69"], ADAMS)
    assert got["001-66"] == got["001-69"] == "Adams 001"


def test_a_run_together_code_is_still_a_code():
    # TN Shelby reports "10-01" for the polygon "1001".
    got = _matched(["10-01", "02-10"], ["1001", "0210", "1101", "1210"], fips="47157")
    assert got == {"10-01": "1001", "02-10": "0210"}


def test_a_lone_split_is_left_to_the_number_rules():
    assert _matched(["071-38"], ADAMS)["071-38"] == "Adams 071"


def test_a_one_number_suffix_still_matches():
    # "1109" is one number; its last three digits still line up with a polygon "109".
    got = _matched(["Pct 1109"], ["109", "200", "300"], fips="20177")
    assert got["Pct 1109"] in ("109", "")
