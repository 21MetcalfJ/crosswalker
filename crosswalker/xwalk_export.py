"""The CSV crosswalk: every reported unit -> its key in Martin (26_vh_mvt/precinct-merge).

    rows, merges, problems = build_xwalk(session["counties"], session["shapefile_gdf"], session["config"])
    text = xwalk_csv(rows)

Martin's precinct key is the shapefile's UNIQUE_ID. A reviewed row's shapefile identifiers (override, else the
match; `|`-separated) are PCT values, or UNIQUE_ID codes in a county the crosswalker keyed by UID. Each becomes the
UNIQUE_IDs it stands for (a PCT shared by several features stands for all of them). Then, per row:

  kind           geo_key                                   when
  1:1            the one UNIQUE_ID                         one feature, claimed by this row only
  many-to-one    the one UNIQUE_ID                         one feature, claimed by several reported units
  consolidation  <county FIPS>-:-<reported name> (new)     several features, claimed by this row only
  problem        ''                                        a feature shared with another row's consolidation, an
                                                           identifier not in the shapefile, or a new key that is
                                                           already another precinct
  skip / absentee / unmatched   ''                         as reviewed

`merges` = {new key: [member UNIQUE_IDs]} for the consolidations, the input of precinct-merge's merge_from_csv.py.
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict

import pandas as pd

from crosswalker.routes.crosswalk import _normalize_county_key

COLUMNS = ["county", "fips", "reported", "geo_key", "members", "kind", "note"]


def _uid_maps(gdf: pd.DataFrame, config: dict) -> dict[str, tuple[dict, dict, set]]:
    """county key -> (PCT -> [UNIQUE_ID], UID code -> [UNIQUE_ID], every UNIQUE_ID in the county)."""
    pct_col, county_col = config["shapefile_pct_col"], config.get("shapefile_county_col")
    out: dict[str, tuple[dict, dict, set]] = defaultdict(lambda: (defaultdict(list), defaultdict(list), set()))
    for _, r in gdf.iterrows():
        uid = str(r["UNIQUE_ID"]).strip() if pd.notna(r.get("UNIQUE_ID")) else ""
        if not uid:
            continue
        key = _normalize_county_key(str(r[county_col])) if county_col else "ALL"
        by_pct, by_code, every = out[key]
        if pd.notna(r[pct_col]):
            by_pct[str(r[pct_col]).strip()].append(uid)
        by_code[uid.split("-:-", 1)[1].strip() if "-:-" in uid else uid].append(uid)
        every.add(uid)
    return out


def build_xwalk(counties: dict, gdf: pd.DataFrame, config: dict) -> tuple[list[dict], dict[str, list[str]], list[str]]:
    if "UNIQUE_ID" not in gdf.columns:
        raise ValueError("the shapefile has no UNIQUE_ID column: Martin's keys can't be written")
    maps = _uid_maps(gdf, config)
    rows: list[dict] = []
    problems: list[str] = []
    claims: dict[str, list[int]] = defaultdict(list)          # UNIQUE_ID -> indexes of the rows claiming it
    for county_key, cd in counties.items():
        by_pct, by_code, _ = maps.get(county_key, ({}, {}, set()))
        ident_map = by_code if cd.get("uses_uid_keys") else by_pct
        for r in cd["rows"]:
            row = {"county": cd.get("county", county_key), "fips": "", "reported": r["precinct_sos"], "geo_key": "",
                   "members": "", "kind": "", "note": "", "_uids": [], "_county_key": county_key}
            eff = r.get("override") or r.get("pct_matched") or ""
            if r.get("absentee"):
                row["kind"] = "absentee"
            elif r.get("skip"):
                row["kind"] = "skip"
            elif not eff.strip():
                row["kind"] = "unmatched"
            else:
                uids, missing = [], []
                for ident in (p.strip() for p in eff.split("|")):
                    if not ident:
                        continue
                    found = ident_map.get(ident) or by_pct.get(ident) or by_code.get(ident)
                    if found:
                        uids += found
                    else:
                        missing.append(ident)
                if missing:
                    row["kind"] = "problem"
                    row["note"] = f"not in the shapefile's {cd.get('county', county_key)}: {', '.join(missing)}"
                    problems.append(f"{row['county']} | {row['reported']}: {row['note']}")
                row["_uids"] = sorted(set(uids))
                row["members"] = "|".join(row["_uids"])
                if row["_uids"]:
                    row["fips"] = row["_uids"][0].split("-:-", 1)[0]
                for u in row["_uids"]:
                    claims[u].append(len(rows))
            rows.append(row)

    merges: dict[str, list[str]] = {}
    for i, row in enumerate(rows):
        if row["kind"] or not row["_uids"]:
            continue
        uids = row["_uids"]
        shared = sorted(u for u in uids if len(claims[u]) > 1)
        if len(uids) == 1:
            row["kind"] = "many-to-one" if shared else "1:1"
            row["geo_key"] = uids[0]
        elif shared:
            others = sorted({rows[j]["reported"] for u in shared for j in claims[u] if j != i})
            row["kind"] = "problem"
            row["note"] = f"shares {', '.join(shared)} with {', '.join(others)}"
            problems.append(f"{row['county']} | {row['reported']}: consolidation {row['note']}")
        else:
            new_key = f"{row['fips']}-:-{row['reported']}"
            every = maps.get(row["_county_key"], ({}, {}, set()))[2]
            if new_key in every and new_key not in uids:
                row["kind"] = "problem"
                row["note"] = f"new key {new_key} is already another precinct"
                problems.append(f"{row['county']} | {row['reported']}: {row['note']}")
            elif new_key in merges:
                row["kind"] = "problem"
                row["note"] = f"new key {new_key} is used by two consolidations"
                problems.append(f"{row['county']} | {row['reported']}: {row['note']}")
            else:
                row["kind"] = "consolidation"
                row["geo_key"] = new_key
                merges[new_key] = uids
    for row in rows:
        row.pop("_uids"), row.pop("_county_key")
    return rows, merges, problems


def xwalk_csv(rows: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()
