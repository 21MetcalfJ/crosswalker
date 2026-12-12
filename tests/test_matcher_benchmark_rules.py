"""Matcher rules from the 2026-11-10 benchmark against every confirmed crosswalk.

Each case is a real county shape from ``scripts/benchmark_matcher.py``: what the
matcher said before, what a person accepted, and the rule that closes the gap.
The "refuses" tests are the other half of each rule: the shape it must not
fire on.
"""
from __future__ import annotations

import pandas as pd

from crosswalker.routes.counties import _EXACT_METHODS as EXACT_METHODS
from crosswalker.routes.crosswalk import _with_sub_polygons
from crosswalker.matcher import (
    _names_contradict, _normalize_name, attach_sub_polygons, match_precincts,
)


def _run(report, shapefile, **kw):
    df = match_precincts(report, shapefile, **kw)
    return (dict(zip(df["precinct_report"], df["pct_matched"])),
            dict(zip(df["precinct_report"], df["match_method"])))


def _county(report, shapefile, fips="99001"):
    # The app's per-county path (routes/crosswalk.py): match, then attach separately drawn pieces.
    df = match_precincts(report, shapefile, fips=fips, unique_ids=[f"{fips}-:-{p}" for p in shapefile],
                         uid_name_to_pct={p: p for p in shapefile})
    df = _with_sub_polygons(df, shapefile, fips)
    return (dict(zip(df["precinct_report"], df["pct_matched"])),
            dict(zip(df["precinct_report"], df["match_method"])))


# --- concatenated IDs (TN Shelby) -------------------------------------------

def test_hyphenated_id_takes_the_candidate_with_the_same_digits():
    got, how = _run(["10-01", "02-10", "12-10", "105138"],
                    ["1001", "1101", "0210", "1210", "Precinct 105-138"])
    assert got == {"10-01": "1001", "02-10": "0210", "12-10": "1210",
                   "105138": "Precinct 105-138"}
    assert set(how.values()) == {"concatenated_id"}


def test_two_candidates_with_the_same_digits_is_no_answer():
    _, how = _run(["10-01"], ["1001", "100-1", "1101"])
    assert how["10-01"] not in ("concatenated_id", "suffix_match")


# --- numeric_id refuses a contradicting name (ID Custer, AR St. Francis) -----

def test_names_contradict():
    assert _names_contradict("001 Challis", "Round Valley 1")
    assert _names_contradict("FC Ward 1", "01 - Hughes Ward 1")
    assert not _names_contradict("0505 CIN 5-E", "CINCINNATI 5-E")       # abbreviation
    assert not _names_contradict("6-14 SW Tipton", "06 Tipton West")    # shared word
    assert not _names_contradict("501", "BURLINGTON 1")                 # no words on one side


def test_same_position_number_is_the_id_even_when_the_names_differ():
    # AL Montgomery: the polling place moved, the number is the precinct.
    got, how = _run(["104 MIDTOWN YMCA", "105 MESSIAH LUTHERAN CH"],
                    ["104 WHITFIELD METHODIST", "105 ALDERSGATE METHODIST"])
    assert got == {"104 MIDTOWN YMCA": "104 WHITFIELD METHODIST",
                   "105 MESSIAH LUTHERAN CH": "105 ALDERSGATE METHODIST"}


def test_a_code_is_not_a_place_word():
    # Maricopa's UNIQUE_IDs are MC0001...: "MC" must not contradict "ACACIA".
    assert not _names_contradict("0001 ACACIA", "MC0001")
    got, _ = _run(["0001 ACACIA", "0477 MADISON"], ["MC0001", "MC0477", "MC0478"])
    assert got == {"0001 ACACIA": "MC0001", "0477 MADISON": "MC0477"}


def test_sequence_number_does_not_pick_another_place():
    got, _ = _run(["001 Challis", "004 Round Valley II"],
                  ["Challis 1", "Round Valley 1", "Round Valley 2", "Stanley"])
    assert got["001 Challis"] != "Round Valley 1"
    assert got["004 Round Valley II"] != "Challis 1"


# --- placeholder zero (TX Dallas) -------------------------------------------

def test_placeholder_zero_needs_a_word():
    assert _normalize_name("32A0-01") != _normalize_name("32A1")
    assert _normalize_name("Smith 0 5") == "smith 5"


# --- multi-polygon precincts (UT, IN Ripley, FL Volusia, KS) -----------------

def test_unclaimed_piece_joins_its_base():
    got, how = _county(["02HOWL", "Center 1"],
                       ["Precinct 02HOWL", "Precinct 02HOWL:M",
                        "CENTER 01", "CENTER 01 - OSGOOD"])
    assert got["02HOWL"] == "Precinct 02HOWL|Precinct 02HOWL:M"
    assert got["Center 1"] == "CENTER 01|CENTER 01 - OSGOOD"
    assert set(how.values()) == {"sub_polygons"}
    assert "sub_polygons" not in EXACT_METHODS


def test_lettered_or_exclave_piece_is_not_joined_to_a_claimed_polygon():
    # Measured: right 32 / wrong 95 for letters (LA County 0070005A and B are two
    # precincts), 7 / 12 for exclaves.
    got, _ = _county(["Precinct 04", "Florence Ward 1"],
                     ["Precinct 04", "Precinct 04A", "Florence Ward 1", "Florence Ward 1 Exclave"])
    assert got == {"Precinct 04": "Precinct 04", "Florence Ward 1": "Florence Ward 1"}


def test_a_report_that_names_one_piece_takes_no_siblings():
    got, _ = _county(["22ECOR:5"], ["Precinct 22ECOR:5", "Precinct 22ECOR:8"])
    assert got["22ECOR:5"] == "Precinct 22ECOR:5"


def test_blank_report_takes_the_family_of_pieces():
    got, _ = _county(["103", "11 BH", "204"],
                     ["Precinct 103A", "Precinct 103B", "11BH:1", "11BH:2", "Precinct 204"])
    assert got["103"] == "Precinct 103A|Precinct 103B"
    assert got["11 BH"] == "11BH:1|11BH:2"
    assert got["204"] == "Precinct 204"


def test_piece_follows_a_claimed_sibling():
    got, _ = _county(["Adams 2"], ["ADAMS 02 - COUNTY", "ADAMS 02 -SUNMAN"])
    assert got["Adams 2"] == "ADAMS 02 - COUNTY|ADAMS 02 -SUNMAN"


def test_claimed_polygon_is_never_added():
    # "CP 21A" is reported on its own: it is not a piece of CP 21.
    got, _ = _county(["CP 21", "CP 21A"], ["CP 21", "CP 21A"])
    assert got == {"CP 21": "CP 21", "CP 21A": "CP 21A"}


def test_a_parenthesis_is_part_of_the_name():
    got, _ = _county(["Orange Center (District 1)"],
                     ["Orange Center - Gym (District 1)", "Orange Center - Cafeteria (District 3)"])
    assert got["Orange Center (District 1)"] in ("", "Orange Center - Gym (District 1)")


def test_piece_with_two_possible_owners_is_left():
    df = pd.DataFrame({"precinct_report": ["A", "B"], "pct_matched": ["X", "X"],
                       "match_method": ["exact_pct", "exact_pct"], "confidence": [100, 100]})
    out = attach_sub_polygons(df, ["X", "X:M"])
    assert list(out["pct_matched"]) == ["X", "X"]


# --- coded splits (AR Sebastian, LA East Baton Rouge) -----------------------

def test_decimal_splits_of_a_code_written_without_separators():
    got, how = _run(["10F124.1", "10F124.2", "11F119.1"], ["10-F1-24", "11-F1-19", "11-F1-20"])
    assert got == {"10F124.1": "10-F1-24", "10F124.2": "10-F1-24", "11F119.1": "11-F1-19"}
    assert set(how.values()) == {"split_of_base"}


def test_decimal_split_that_is_drawn_keeps_its_own_polygon():
    got, _ = _run(["10F124.1"], ["10-F1-24", "10F124.1"])
    assert got["10F124.1"] == "10F124.1"


def test_lettered_splits_go_to_the_base():
    got, how = _run(["01 002 A", "01 002 B", "01 003"], ["1-2", "1-3"])
    assert got == {"01 002 A": "1-2", "01 002 B": "1-2", "01 003": "1-3"}
    assert how["01 002 A"] == "split_of_base"


def test_a_lone_letter_is_not_a_split():
    df = match_precincts(["01 002 A", "01 003"], ["1-2", "1-3"])
    assert "split_of_base" not in set(df["match_method"])


# --- place words + numbers in order (NY Westchester, NJ Hudson / Essex) ------

def test_numbers_in_order_decide_ward_and_district():
    shp = ["Yonkers Ward 01 ED 02", "Yonkers Ward 02 ED 01", "Yonkers Ward 01 ED 01",
           "Bedford 01", "Mount Vernon Ward 01 ED 02"]
    got, how = _run(["Yonkers Ward 02 01", "Yonkers Ward 01 02"], shp)
    assert got == {"Yonkers Ward 02 01": "Yonkers Ward 02 ED 01",
                   "Yonkers Ward 01 02": "Yonkers Ward 01 ED 02"}
    assert set(how.values()) == {"place_numbers"}


def test_single_letter_ward_initial():
    shp = ["Newark City Ward Central District 01", "Newark City Ward East District 01",
           "Newark City Ward Central District 02"]
    got, _ = _run(["Newark C-1", "Newark C-2"], shp)
    assert got == {"Newark C-1": "Newark City Ward Central District 01",
                   "Newark C-2": "Newark City Ward Central District 02"}


def test_place_numbers_refuses_leftover_unit_letters():
    _, how = _run(["Pittsburg Ward 1 Precinct 2"], ["Pittsburg 1p-2w", "Pittsburg 2p-1w", "Frontenac 1"])
    assert how["Pittsburg Ward 1 Precinct 2"] != "place_numbers"


def test_place_numbers_needs_one_candidate():
    _, how = _run(["Guttenberg Ward 1 District 4"],
                  ["Guttenberg Town Ward 01 District 04", "Guttenberg East Ward 01 District 04",
                   "Hoboken Ward 01 District 01"])
    assert how["Guttenberg Ward 1 District 4"] != "place_numbers"


# --- fused ward-precinct against hyphenated labels (SD Minnehaha) -----------

def test_fused_number_against_hyphen_labels():
    got, how = _run(["Precinct-0104", "Precinct-0210"], ["Precinct 1-4", "Precinct 2-10", "Precinct 1-5"])
    assert got == {"Precinct-0104": "Precinct 1-4", "Precinct-0210": "Precinct 2-10"}
    assert set(how.values()) == {"fused_ward_precinct"}


def test_fused_number_that_is_drawn_as_a_number_is_not_split():
    got, _ = _run(["Precinct-0104"], ["Precinct 1-4", "Precinct 104"])
    assert got["Precinct-0104"] == "Precinct 104"


# --- leading code (UT Wasatch, IA Wayne) ------------------------------------

def test_leading_code_is_the_polygon():
    got, how = _run(["26-100 Heber City NW", "A01 Allerton", "C02 Corydon"],
                    ["26-100", "26-101", "A01", "C02"])
    assert got == {"26-100 Heber City NW": "26-100", "A01 Allerton": "A01", "C02 Corydon": "C02"}
    assert set(how.values()) == {"leading_code"}


def test_a_bare_leading_number_is_not_a_code():
    _, how = _run(["6 Natchez Trace"], ["6", "4-6 1st Baptist"])
    assert how["6 Natchez Trace"] != "leading_code"


# --- abbreviations ----------------------------------------------------------

def test_twsp_is_township():
    assert _normalize_name("ALLEN TWSP NORTH") == _normalize_name("ALLEN TOWNSHIP NORTH")
