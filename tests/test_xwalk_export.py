"""The CSV crosswalk export (precinct-merge, 26_vh_mvt): every reported unit -> its Martin key (the shapefile
UNIQUE_ID, or a new key for a consolidation), with the members and the kind of match."""

import csv
import io

import geopandas as gpd
from shapely.geometry import box

from crosswalker.xwalk_export import build_xwalk, xwalk_csv

CONFIG = {"shapefile_pct_col": "PCT", "shapefile_county_col": "COUNTY", "shapefile_fips_col": "FIPS"}


def shapefile(rows):
    """rows: (county, fips, unique_id, pct)"""
    return gpd.GeoDataFrame(
        [{"COUNTY": c, "FIPS": f, "UNIQUE_ID": u, "PCT": p, "geometry": box(i, 0, i + 1, 1)}
         for i, (c, f, u, p) in enumerate(rows)], crs="EPSG:4326")


def county(rows, uses_uid=False, name="BUNCOMBE"):
    """rows: (reported, pct_matched, override, skip, absentee)"""
    return {name: {"county": name, "uses_uid_keys": uses_uid, "rows": [
        {"precinct_sos": r, "pct_matched": m, "override": o, "skip": s, "absentee": a} for r, m, o, s, a in rows]}}


GDF = shapefile([("Buncombe", "37021", "37021-:-08.2", "SHILOH"), ("Buncombe", "37021", "37021-:-08.3", "FAITH"),
                 ("Buncombe", "37021", "37021-:-09.1", "MURPHY"), ("Buncombe", "37021", "37021-:-10.1", "REID"),
                 ("Buncombe", "37021", "37021-:-11.1", "SENIOR"), ("Buncombe", "37021", "37021-:-12.1", "HALL")])


def by_reported(rows):
    return {r["reported"]: r for r in rows}


def test_one_to_one_keeps_shapefile_key():
    rows, merges, problems = build_xwalk(county([("9.1", "MURPHY", None, False, False)]), GDF, CONFIG)
    assert by_reported(rows)["9.1"] | {} == {"county": "BUNCOMBE", "fips": "37021", "reported": "9.1",
                                           "geo_key": "37021-:-09.1", "members": "37021-:-09.1", "kind": "1:1",
                                           "note": ""}
    assert merges == {} and problems == []


def test_consolidation_new_key():
    rows, merges, problems = build_xwalk(county([("08", "SHILOH|FAITH", None, False, False)]), GDF, CONFIG)
    r = by_reported(rows)["08"]
    assert (r["geo_key"], r["members"], r["kind"]) == ("37021-:-08", "37021-:-08.2|37021-:-08.3", "consolidation")
    assert merges == {"37021-:-08": ["37021-:-08.2", "37021-:-08.3"]} and problems == []


def test_override_wins():
    rows, merges, _ = build_xwalk(county([("08", "SHILOH", "SHILOH|FAITH", False, False)]), GDF, CONFIG)
    assert by_reported(rows)["08"]["kind"] == "consolidation"


def test_many_to_one():
    rows, merges, problems = build_xwalk(county([("10A", "REID", None, False, False),
                                                 ("10B", "REID", None, False, False)]), GDF, CONFIG)
    assert {r["kind"] for r in rows} == {"many-to-one"} and {r["geo_key"] for r in rows} == {"37021-:-10.1"}
    assert merges == {} and problems == []


def test_many_to_many_is_problem():
    rows, merges, problems = build_xwalk(county([("A", "SHILOH|FAITH", None, False, False),
                                                 ("B", "FAITH|MURPHY", None, False, False)]), GDF, CONFIG)
    assert {r["kind"] for r in rows} == {"problem"} and merges == {}
    assert len(problems) == 2 and all("37021-:-08.3" in p for p in problems)   # one line per row involved


def test_shared_pct_is_consolidation():
    gdf = shapefile([("Wake", "37183", "37183-:-01-01", "CHURCH"), ("Wake", "37183", "37183-:-01-02", "CHURCH")])
    rows, merges, _ = build_xwalk(county([("01", "CHURCH", None, False, False)], name="WAKE"), gdf, CONFIG)
    assert merges == {"37183-:-01": ["37183-:-01-01", "37183-:-01-02"]}


def test_uid_keyed_county():
    rows, merges, _ = build_xwalk(county([("08", "08.2|08.3", None, False, False),
                                          ("12.1", "12.1", None, False, False)], uses_uid=True), GDF, CONFIG)
    assert merges == {"37021-:-08": ["37021-:-08.2", "37021-:-08.3"]}
    assert by_reported(rows)["12.1"]["geo_key"] == "37021-:-12.1"


def test_skip_absentee_unmatched():
    rows, merges, problems = build_xwalk(county([("ABSENTEE", "", None, False, True), ("CV", "", None, True, False),
                                                 ("EV", "", None, False, False)]), GDF, CONFIG)
    assert {r["reported"]: (r["kind"], r["geo_key"]) for r in rows} == {
        "ABSENTEE": ("absentee", ""), "CV": ("skip", ""), "EV": ("unmatched", "")}
    assert merges == {} and problems == []


def test_new_key_collision_is_problem():
    rows, merges, problems = build_xwalk(county([("09.1", "SHILOH|FAITH", None, False, False),
                                                 ("MURPHY", "MURPHY", None, False, False)]), GDF, CONFIG)
    assert merges == {} and problems and "37021-:-09.1" in problems[0]


def test_unknown_pct_is_problem():
    rows, merges, problems = build_xwalk(county([("X", "NOWHERE", None, False, False)]), GDF, CONFIG)
    assert by_reported(rows)["X"]["kind"] == "problem" and "NOWHERE" in problems[0]


def test_csv_columns():
    rows, _, _ = build_xwalk(county([("08", "SHILOH|FAITH", None, False, False)]), GDF, CONFIG)
    got = list(csv.DictReader(io.StringIO(xwalk_csv(rows))))
    assert list(got[0]) == ["county", "fips", "reported", "geo_key", "members", "kind", "note"]


def test_route_returns_csv():
    import tempfile
    import zipfile
    from pathlib import Path

    from fastapi.testclient import TestClient

    from crosswalker.app import app

    client = TestClient(app)
    with tempfile.TemporaryDirectory() as tmp:
        GDF.to_file(Path(tmp) / "nc.shp")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for f in Path(tmp).glob("nc.*"):
                zf.write(f, f.name)
    assert client.post("/api/upload/shapefile", files={"file": ("nc.zip", buf.getvalue(), "application/zip")}).status_code == 200
    body = "county,precinct,n\nBuncombe,MURPHY,1\nBuncombe,REID,1\n".encode()
    assert client.post("/api/upload/csv", files={"file": ("x.csv", body, "text/csv")}).status_code == 200
    assert client.post("/api/configure", json={"shapefile_pct_col": "PCT", "shapefile_county_col": "COUNTY",
                                               "shapefile_fips_col": "FIPS", "csv_precinct_col": "precinct",
                                               "csv_county_col": "county", "results_cols": ["n"]}).status_code == 200
    assert client.post("/api/crosswalk/run").status_code == 200
    resp = client.get("/api/export/xwalk")
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/csv")
    assert 'filename="37_xwalk.csv"' in resp.headers["content-disposition"]
    got = {r["reported"]: r["geo_key"] for r in csv.DictReader(io.StringIO(resp.text))}
    assert got == {"MURPHY": "37021-:-09.1", "REID": "37021-:-10.1"}
