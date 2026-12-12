"""Precinct names the cascade leaves open, from the Ohio 2026 general reports (2026-11-22).

Each is a rewording the report and the shapefile agree on exactly, so the match is certain or not
made: the leftover pass only takes a shapefile name that one reported name, and only one, points to.
"""
from crosswalker.matcher import match_precincts


def _pairs(report, shapefile):
    df = match_precincts(report, shapefile)
    return dict(zip(df["precinct_report"], df["pct_matched"].fillna(""))), df


def test_number_first_is_the_same_precinct_number_last():
    """Greene: "002 BEAVERCREEK" is "BEAVERCREEK 002" (the leading number is the precinct's, not a
    sequence number to drop)."""
    rep = ["002 BEAVERCREEK", "003 BEAVERCREEK", "010 BEAVERCREEK", "276 BATH TWP", "277 BATH TWP"]
    shp = ["BEAVERCREEK 002", "BEAVERCREEK 003", "BEAVERCREEK 010", "BATH TWP 276", "BATH TWP 277"]
    got, _ = _pairs(rep, shp)
    assert got == {"002 BEAVERCREEK": "BEAVERCREEK 002", "003 BEAVERCREEK": "BEAVERCREEK 003",
                   "010 BEAVERCREEK": "BEAVERCREEK 010", "276 BATH TWP": "BATH TWP 276",
                   "277 BATH TWP": "BATH TWP 277"}


def test_a_trailing_zero_padded_code_is_not_part_of_the_name():
    """Scioto: "PORTSMOUTH 3-D 0010" is "PORTSMOUTH 3-D"."""
    rep = ["PORTSMOUTH 3-B 0008", "PORTSMOUTH 3-D 0010", "CLAY TOWNSHIP D 0030", "HARRISON D 0039",
           "HARRISON A 0036"]
    shp = ["PORTSMOUTH 3-B", "PORTSMOUTH 3-D", "CLAY TOWNSHIP D", "HARRISON D", "HARRISON A"]
    got, _ = _pairs(rep, shp)
    assert got == dict(zip(rep, shp))


def test_an_abbreviated_place_with_its_number_and_letter():
    """Wayne: "01-01-Orr 1" is ORRVILLE CITY 1, "15-01-Woo 1A" WOOSTER CITY 1-A, "97-01-Wst 1"
    WOOSTER TWP 1 (no WOOSTER CITY 1), "68-01-EU 1" EAST UNION TWP 1."""
    rep = ["01-01-Orr 1", "05-01-Orr 4A", "15-01-Woo 1A", "16-01-Woo 1B", "97-01-Wst 1",
           "68-01-EU 1", "46-01-Ca 2 Creston Vlg", "86-01-Salt 1"]
    shp = ["ORRVILLE CITY 1", "ORRVILLE CITY 4-A", "WOOSTER CITY 1-A", "WOOSTER CITY 1-B",
           "WOOSTER TWP 1", "EAST UNION TWP 1", "CANAAN TWP 2 CRESTON", "SALT CREEK TWP 1"]
    got, _ = _pairs(rep, shp)
    assert got == dict(zip(rep, shp))


def test_the_first_place_of_a_combined_precinct():
    """Morgan: "Bristol 3" is BRISTOL/MANCHESTER, "McConn B & C 10" MCCONN B/MCCONN C, "West Bloom
    2" W.BLOOM/DEERFIELD (the shapefile has no numbers; the report's are sequence numbers)."""
    rep = ["Bristol 3", "Homer 5", "McConn A 9", "McConn B & C 10", "West Bloom 2", "East Bloom 1.1"]
    shp = ["BRISTOL/MANCHESTER", "HOMER/UNION", "MCCONN A/MORGAN", "MCCONN B/MCCONN C",
           "W.BLOOM/DEERFIELD", "EAST BLOOM TOWNSHIP"]
    got, _ = _pairs(rep, shp)
    assert got == dict(zip(rep, shp))


def test_an_abbreviation_that_fits_two_places_stays_open():
    """"Gr 1" could be GREEN TWP 1 or GRANT TWP 1: nothing is guessed."""
    got, _ = _pairs(["75-01-Gr 1"], ["GREEN TWP 1", "GRANT TWP 1"])
    assert got["75-01-Gr 1"] == ""


def test_the_same_number_with_the_place_cut_short():
    """Greene: "405 CEDARVILLE VILLAGE" is CEDAR VLG 405, "430 SPRING VALLEY VILLAGE" SPG VLY VLG 430
    (435 is the township's: the number decides), "228 FAIRBVK" FAIRBORN 228."""
    rep = ["405 CEDARVILLE VILLAGE", "430 SPRING VALLEY VILLAGE", "435 SPRING VALLEY TWP", "228 FAIRBVK",
           "401 JEFFERSON TWP"]
    shp = ["CEDAR VLG 405", "SPG VLY VLG 430", "SPG VLY TWP 435", "FAIRBORN 228", "JEFFERSN TW 401"]
    got, _ = _pairs(rep, shp)
    assert got == dict(zip(rep, shp))


def test_abbreviations_prefer_the_place_they_start():
    """Wayne: "Ca 1" is CANAAN TWP 1 though its letters also run through CHIPPEWA."""
    got, _ = _pairs(["45-01-Ca 1", "53-01-Chip 1"], ["CANAAN TWP 1", "CHIPPEWA TWP 1"])
    assert got == {"45-01-Ca 1": "CANAAN TWP 1", "53-01-Chip 1": "CHIPPEWA TWP 1"}
