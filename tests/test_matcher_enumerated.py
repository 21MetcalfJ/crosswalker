"""Reported units that list the precincts they combine (Jackson County MO, 2026-11-15)."""
from crosswalker.matcher import match_precincts

SHAPE = [
    "B1-01/A", "B1-01/B", "B1-02/A", "B1-04/A", "B1-04/B", "B1-08A", "B2-05/A", "B6-03/A",
    "B6-04/A", "SN-52/A",
    "Kansas City Ward 06 Precinct 03", "Kansas City Ward 06 Precinct 07",
    "Kansas City Ward 15 Precinct 01", "Kansas City Ward 15 Precinct 02",
    "Kansas City Ward 19 Precinct 08", "Kansas City Ward 08 Precinct 19",
]


def run(names):
    m = match_precincts(names, SHAPE)
    return {r.precinct_report: (r.pct_matched, r.match_method, r.notes) for r in m.itertuples()}


def test_a_code_list_with_a_fused_first_item_takes_every_piece():
    got = run(["B101,02"])["B101,02"]
    assert got[:2] == ("B1-01/A|B1-01/B|B1-02/A", "enumerated")


def test_the_code_carries_forward_and_a_new_code_switches_it():
    assert run(["B205, B6 03,04"])["B205, B6 03,04"][0] == "B2-05/A|B6-03/A|B6-04/A"


def test_one_precinct_in_pieces_is_all_its_pieces_and_the_slashless_piece_counts():
    got = run(["B1 04", "B1 08"])
    assert got["B1 04"][0] == "B1-04/A|B1-04/B"
    assert got["B1 08"][0] == "B1-08A"


def test_kansas_city_ward_precinct_lists_including_its_typo():
    got = run(["Kansas City W6-P3,7", "Kansas City W15,P-1,2", "Kansas City W19-P8"])
    assert got["Kansas City W6-P3,7"][0] == "Kansas City Ward 06 Precinct 03|Kansas City Ward 06 Precinct 07"
    assert got["Kansas City W15,P-1,2"][0] == "Kansas City Ward 15 Precinct 01|Kansas City Ward 15 Precinct 02"
    # A ward/precinct pair is exact: never Ward 08 Precinct 19 by similarity.
    assert got["Kansas City W19-P8"][0] == "Kansas City Ward 19 Precinct 08"


def test_a_listing_with_a_precinct_the_shapefile_lacks_is_left_open_and_says_why():
    got = run(["Kansas City W6-P3,14", "SN 53"])
    assert got["Kansas City W6-P3,14"][0] == "" and "Ward 6 Precinct 14" in got["Kansas City W6-P3,14"][2]
    assert got["SN 53"][0] == "" and "SN-53" in got["SN 53"][2]


def test_ordinary_names_are_left_to_the_cascade():
    m = match_precincts(["Precinct 1", "Precinct 2"], ["Precinct 1", "Precinct 2"])
    assert set(m.match_method) == {"exact_pct"}
