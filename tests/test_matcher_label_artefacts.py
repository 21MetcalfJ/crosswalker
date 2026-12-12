"""Two label artefacts that cost Florida 866 precincts, and the guards on them.

Both were found by running the real crosswalk over Florida's 46 counties and
reading what came back, not by reasoning about the matcher.
"""

from __future__ import annotations

import pytest

from crosswalker.matcher import (
    _normalize_name,
    _strip_tokens,
    _uninformative_tokens,
    match_precincts,
)


def _matched(df) -> dict[str, str]:
    ok = df[df["pct_matched"].fillna("") != ""]
    return dict(zip(ok["precinct_report"], ok["pct_matched"]))


# ---------------------------------------------------------------------------
# A precinct number that has been through a float
# ---------------------------------------------------------------------------

class TestFloatZeroTail:
    """``PRECINCT 110.0`` must be 110, not a coin flip between 110 and 100."""

    def test_a_zero_fraction_is_dropped(self):
        assert _normalize_name("PRECINCT 110.0") == "110"
        assert _normalize_name("Precinct 20.0") == "20"
        assert _normalize_name("PRECINCT 001.0") == "1"

    def test_a_real_fraction_survives(self):
        """Miami-Dade's 100.2 and Monroe's 1.03 are distinct sub-precincts.

        Collapsing them would merge units, which is worse than not matching.
        """
        assert _normalize_name("PRECINCT 100.2") == "100 2"
        # Monroe. The leading zero of "03" is stripped by the pre-existing
        # leading-zero rule, which is fine -- what matters is that the
        # fraction stays a SEPARATE token and 1.03 does not become 1.
        assert _normalize_name("1.03-Elks Lodge 551") == "1 3 elks lodge 551"
        assert _normalize_name("1.03") != _normalize_name("1")

    def test_the_float_tail_no_longer_scores_a_tie(self):
        """The actual defect: '110 0' scored 75 against BOTH '100' and '110'.

        Miami-Dade came back 281 of 772 matched with 476 shapefile precincts
        unclaimed, because its own export writes every precinct as a float and
        the tie was broken arbitrarily -- then one-to-one enforcement cleared
        whichever row lost.
        """
        report = ["PRECINCT 100.0", "PRECINCT 110.0", "PRECINCT 101.0"]
        shapefile = ["Precinct 100", "Precinct 110", "Precinct 101"]
        got = _matched(match_precincts(report, shapefile, fips="12086"))
        assert got == {
            "PRECINCT 100.0": "Precinct 100",
            "PRECINCT 110.0": "Precinct 110",
            "PRECINCT 101.0": "Precinct 101",
        }

    def test_a_float_on_the_shapefile_side_works_too(self):
        """FL26P writes 'Precinct 20.0' in 14 counties. Either side can carry it."""
        got = _matched(match_precincts(
            ["20", "21"], ["Precinct 20.0", "Precinct 21.0"], fips="12055",
        ))
        assert got == {"20": "Precinct 20.0", "21": "Precinct 21.0"}


# ---------------------------------------------------------------------------
# A token that appears in every candidate and no report name
# ---------------------------------------------------------------------------

class TestUninformativeTokens:
    """FL26P writes the county's own name into every PCT of three counties."""

    def test_a_constant_county_name_is_identified(self):
        report = ["101", "102", "103"]
        shapefile = ["Precinct Pinellas 101", "Precinct Pinellas 102",
                     "Precinct Pinellas 103"]
        assert _uninformative_tokens(report, shapefile) == {"pinellas"}

    def test_a_token_the_report_also_uses_is_kept(self):
        """It discriminates on neither side only if it is absent from one."""
        report = ["Pinellas 101", "Pinellas 102"]
        shapefile = ["Precinct Pinellas 101", "Precinct Pinellas 102"]
        assert _uninformative_tokens(report, shapefile) == set()

    def test_a_token_in_only_some_candidates_is_kept(self):
        """Present in some but not all, it is exactly what discriminates."""
        report = ["101", "Bristol"]
        shapefile = ["Precinct Bristol 101", "Precinct Hosford 102"]
        assert _uninformative_tokens(report, shapefile) == set()

    def test_numbers_are_never_stripped(self):
        """A shared number is usually the precinct; dropping it merges units."""
        report = ["a", "b"]
        shapefile = ["Ward 3 A", "Ward 3 B"]
        assert all(not t.isdigit() for t in
                   _uninformative_tokens(report, shapefile))

    @pytest.mark.parametrize("report,shapefile,expected", [
        (["101", "102"],
         ["Precinct Pinellas 101", "Precinct Pinellas 102"],
         {"101": "Precinct Pinellas 101", "102": "Precinct Pinellas 102"}),
        (["Precinct 1", "Precinct 101"],
         ["Precinct Escambia 1", "Precinct Escambia 101"],
         {"Precinct 1": "Precinct Escambia 1",
          "Precinct 101": "Precinct Escambia 101"}),
        (["110", "120"],
         ["Precinct Walton 110", "Precinct Walton 120"],
         {"110": "Precinct Walton 110", "120": "Precinct Walton 120"}),
    ])
    def test_the_three_florida_counties_now_match(self, report, shapefile,
                                                  expected):
        assert _matched(match_precincts(report, shapefile, fips="12103")) \
            == expected

    def test_the_match_reports_the_shapefiles_own_value(self):
        """Never the stripped form.

        A pct_matched the shapefile does not contain is the "runs UID, shows
        PCT" bug: geometry lookup then finds nothing.
        """
        df = match_precincts(["101"], ["Precinct Pinellas 101"], fips="12103")
        assert df.iloc[0]["pct_matched"] == "Precinct Pinellas 101"
        assert df.iloc[0]["unique_id_matched"] == "12103-:-Precinct Pinellas 101"

    def test_strip_tokens_is_word_bounded(self):
        assert _strip_tokens("Precinct Pinellas 101", {"pinellas"}) == \
            "Precinct 101"
        # 'lee' must not eat the 'lee' inside 'Leesburg'
        assert _strip_tokens("Leesburg 4", {"lee"}) == "Leesburg 4"


# ---------------------------------------------------------------------------
# The guard that keeps the retry from making anything worse
# ---------------------------------------------------------------------------

def test_a_strip_that_would_collide_is_refused():
    """Two candidates collapsing to one name cannot be remapped back."""
    report = ["1", "2"]
    shapefile = ["Precinct Alpha 1", "Precinct Alpha 1 Alpha"]
    df = match_precincts(report, shapefile, fips="99999")
    for value in df["pct_matched"].fillna(""):
        assert value in ("", *shapefile)


def test_matching_is_unchanged_when_no_token_is_uninformative():
    """The common case must be bit-identical -- this runs on every county."""
    report = ["Precinct 1", "Precinct 2"]
    shapefile = ["Precinct 1", "Precinct 2"]
    got = _matched(match_precincts(report, shapefile, fips="12001"))
    assert got == {"Precinct 1": "Precinct 1", "Precinct 2": "Precinct 2"}


# ---------------------------------------------------------------------------
# A label word with no word boundary after it
# ---------------------------------------------------------------------------

class TestUnspacedLabelPrefix:
    """``PCT101`` — ``\bpct\b`` cannot see a boundary before a digit."""

    def test_the_label_is_stripped_once_the_digit_split_creates_a_boundary(self):
        assert _normalize_name("PCT101") == "101"
        assert _normalize_name("PCT595") == "595"
        assert _normalize_name("PCT101") == _normalize_name("Precinct 101")

    def test_collier_matches_exactly_instead_of_fuzzily(self):
        """It matched before -- at fuzzy confidence 88.

        Fuzzy at 88 across a county of three-digit precinct numbers is a coin
        toss waiting to happen; all 67 of Collier's precincts rode on it.
        """
        report = ["PCT101", "PCT110", "PCT111"]
        shapefile = ["Precinct 101", "Precinct 110", "Precinct 111"]
        df = match_precincts(report, shapefile, fips="12021")
        assert _matched(df) == {
            "PCT101": "Precinct 101",
            "PCT110": "Precinct 110",
            "PCT111": "Precinct 111",
        }
        assert set(df["match_method"]) <= {"exact_pct", "exact_uid",
                                           "normalized_pct", "normalized_uid"}

    def test_a_name_that_is_only_a_label_word_is_not_emptied_further(self):
        """The re-strip must never turn a name into nothing it wasn't already."""
        assert _normalize_name("Bristol") == "bristol"
        assert _normalize_name("Ward 3") == "3"


# ---------------------------------------------------------------------------
# A split precinct may only map to its base
# ---------------------------------------------------------------------------

class TestSubPrecinctGuard:
    """Fuzzy offered nine digit-transpositions in Miami-Dade alone."""

    def test_a_transposition_is_refused_even_when_nothing_else_claims_it(self):
        """745.1 -> 451 is the same digits rearranged.

        Every real instance happened to be cleared by one-to-one enforcement
        because the transposed precinct was already claimed. That is luck.
        Here the transposed precinct is free, and it must still be refused.
        """
        df = match_precincts(["PRECINCT 745.1"],
                             ["Precinct 451", "Precinct 999"], fips="12086")
        row = df.iloc[0]
        assert row["pct_matched"] == ""
        assert row["match_method"] == "none"
        # Since 2026-11-18 the suffix rule only lines up with whole numbers, so "7451"
        # never proposes "451" and the sub-precinct guard has nothing left to explain.
        assert row["notes"] == "" or "may only map to its base" in row["notes"]

    def test_a_sub_precinct_still_matches_its_own_base(self):
        df = match_precincts(["PRECINCT 745.1"], ["Precinct 745"], fips="12086")
        assert df.iloc[0]["pct_matched"] == "Precinct 745"

    def test_monroes_decimal_numbering_is_not_disturbed(self):
        """Monroe writes every precinct as "11.01-Bernstein Park"."""
        report = ["11.01-Bernstein Park", "12.01-BC Fire Station"]
        shapefile = ["Precinct 11", "Precinct 12"]
        assert _matched(match_precincts(report, shapefile, fips="12087")) == {
            "11.01-Bernstein Park": "Precinct 11",
            "12.01-BC Fire Station": "Precinct 12",
        }

    def test_a_float_tail_is_not_treated_as_a_sub_precinct(self):
        """"222.0" is precinct 222, not a split of it."""
        df = match_precincts(["PRECINCT 222.0"], ["Precinct 222"], fips="12086")
        assert df.iloc[0]["pct_matched"] == "Precinct 222"
