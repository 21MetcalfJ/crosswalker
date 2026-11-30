"""Matcher: a Wisconsin town's results never land on the village of the same name.

Wisconsin reports put the municipality type in front ("T. PLAINFIELD",
"V Oregon Wds 1-4", "Village of Greenleaf W3-4"); the shapefile puts it after
("Plainfield Town, Ward 1").  Normalizing drops "Village" but not "Town", so
"T. PLAINFIELD" scored closer to the village.  Waushara (Plainfield, Hancock)
and Dane (Oregon) were written swapped on 2026-11-16; Josh caught it 2026-11-29.
"""
from __future__ import annotations

from crosswalker.matcher import _report_place_kind, match_precincts


def _pct(report, shapefile):
    df = match_precincts(report, shapefile)
    return dict(zip(df["precinct_report"], df["pct_matched"]))


WAUSHARA = [
    "Plainfield Village, Ward 1", "Plainfield Town, Ward 1",
    "Hancock Village, Ward 1", "Hancock Town, Ward 1",
    "Wautoma City, Ward 1", "Wautoma Town, Ward 1",
]


def test_waushara_towns_and_villages_stay_apart():
    got = _pct(["T. PLAINFIELD", "V. PLAINFIELD", "T. HANCOCK", "V. HANCOCK",
                "C. WAUTOMA", "T. WAUTOMA"], WAUSHARA)
    assert got["T. PLAINFIELD"] == "Plainfield Town, Ward 1"
    assert got["V. PLAINFIELD"] == "Plainfield Village, Ward 1"
    assert got["T. HANCOCK"] == "Hancock Town, Ward 1"
    assert got["V. HANCOCK"] == "Hancock Village, Ward 1"
    assert got["C. WAUTOMA"] == "Wautoma City, Ward 1"
    assert got["T. WAUTOMA"] == "Wautoma Town, Ward 1"


def test_dane_oregon_wards_go_to_their_own_municipality():
    shapefile = ["Oregon Village, Wards 1-4", "Oregon Town, Wards 1-4",
                 "Oregon Village, Wards 5-9", "Oregon Village, Wards 10-15", "Oregon Village, Ward 16"]
    got = _pct(["T Oregon Wds 1-4", "V Oregon Wds 1-4", "V Oregon Wds 5-9",
                "V Oregon Wds 10-15", "V Oregon Wd 16"], shapefile)
    assert got["T Oregon Wds 1-4"] == "Oregon Town, Wards 1-4"
    assert got["V Oregon Wds 1-4"] == "Oregon Village, Wards 1-4"
    assert got["V Oregon Wds 5-9"] == "Oregon Village, Wards 5-9"


def test_spelled_out_prefix_is_read_too():
    got = _pct(["Town of Plainfield Ward 1", "Village of Plainfield Ward 1"],
               ["Plainfield Village, Ward 1", "Plainfield Town, Ward 1"])
    assert got["Town of Plainfield Ward 1"] == "Plainfield Town, Ward 1"
    assert got["Village of Plainfield Ward 1"] == "Plainfield Village, Ward 1"


def test_report_place_kind():
    assert _report_place_kind("T. PLAINFIELD") == ("town", "plainfield")
    assert _report_place_kind("V Oregon Wds 1-4") == ("village", "oregon")
    assert _report_place_kind("C. BERLIN") == ("city", "berlin")
    assert _report_place_kind("Village of GENOA CITY Wards 1-5") == ("village", "genoa city")
    assert _report_place_kind("Town of CITY POINT Ward 1") == ("town", "city point")
    # Not a type prefix: a place that merely starts with a letter.
    assert _report_place_kind("T11 R4 WELS") is None
    assert _report_place_kind("Precinct 4") is None


def test_a_town_numbered_differently_from_the_village_still_finds_its_polygon():
    # Polk / Trempealeau: the town's polygon groups wards the village's doesn't.
    got = _pct(["T. Balsam Lake", "V. Balsam Lake", "TOWN OF ETTRICK W1-2", "VILLAGE OF ETTRICK W1"],
               ["Balsam Lake Village, Ward 1", "Balsam Lake Town, Wards 1-2",
                "Ettrick Village, Ward 1", "Ettrick Town, Wards 1-2"])
    assert got["T. Balsam Lake"] == "Balsam Lake Town, Wards 1-2"
    assert got["V. Balsam Lake"] == "Balsam Lake Village, Ward 1"
    assert got["TOWN OF ETTRICK W1-2"] == "Ettrick Town, Wards 1-2"
    assert got["VILLAGE OF ETTRICK W1"] == "Ettrick Village, Ward 1"


def test_a_county_note_in_the_polygon_name_is_not_the_place():
    got = _pct(["T. Clayton", "V. Clayton"],
               ["Clayton Village, Ward 1", "Clayton Town (Polk County), Ward 1"])
    assert got["T. Clayton"] == "Clayton Town (Polk County), Ward 1"
    assert got["V. Clayton"] == "Clayton Village, Ward 1"


def test_a_type_with_no_polygon_of_its_own_is_left_alone():
    # Only the village is drawn: the town row may not be moved anywhere new,
    # and the village row keeps its polygon.
    got = _pct(["V. PLAINFIELD"], ["Plainfield Village, Ward 1", "Plainfield Town, Ward 1"])
    assert got["V. PLAINFIELD"] == "Plainfield Village, Ward 1"
