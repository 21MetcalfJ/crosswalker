"""CA San Diego: results write "<sequence>-<precinct>-<PLACE>", the shapefile "<Place> <precinct>"."""
from crosswalker.matcher import match_precincts

SHP = ["Rho Penasquitos 110090", "Rho Penasquitos 111100", "Rho Penasquitos 111120", "Rho Penasquitos 111290",
       "San Pasqual 100000", "National City 515600", "National City 515620"]


def _match(report):
    df = match_precincts(report, SHP, "06073", [f"06073-:-{p.rsplit(' ', 1)[1]}" for p in SHP],
                         {p.rsplit(" ", 1)[1]: p for p in SHP})
    return dict(zip(df.precinct_report, df.pct_matched)), dict(zip(df.precinct_report, df.match_method))


def test_sequence_precinct_place_matches_its_own_number():
    got, how = _match(["0001-100000-SAN PASQUAL", "0090-111100-RHO PENASQUITOS",
                       "0092-111120-RHO PENASQUITOS", "0100-111290-RHO PENASQUITOS"])
    assert got["0001-100000-SAN PASQUAL"] == "San Pasqual 100000"
    assert got["0090-111100-RHO PENASQUITOS"] == "Rho Penasquitos 111100"
    assert got["0092-111120-RHO PENASQUITOS"] == "Rho Penasquitos 111120"
    assert got["0100-111290-RHO PENASQUITOS"] == "Rho Penasquitos 111290"
    assert set(how.values()) == {"seq_id_place"}


def test_a_precinct_number_the_shapefile_lacks_is_not_put_on_a_neighbour():
    got, _ = _match(["1850-515600-NATIONAL CITY", "1851-515610-NATIONAL CITY"])
    assert got["1850-515600-NATIONAL CITY"] == "National City 515600"
    assert not got["1851-515610-NATIONAL CITY"]
