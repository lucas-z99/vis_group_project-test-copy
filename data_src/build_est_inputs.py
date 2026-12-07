#!/usr/bin/env python3
"""Prepare the inputs for the modelled 'in-demand' (deep poverty) layer.

Run once (needs shapely); build_ours_data.py then reads the two CSVs it writes, with the stdlib only.

Raw downloads (kept outside the repo, under /workspace/food_rescue/poverty/raw/):
  census2021_profile_{ct,csd}_canada_sel.csv  Census 2021 Profile (98-401-X2021), StatCan SDMX API, selected rows:
      https://api.statcan.gc.ca/census-recensement/profile/sdmx/rest/data/STC_CP,DF_{CT,CSD}/A5..1.<chars>.1?format=csv
  census2021_profile_da_canada_pop.csv        same API, DF_DA, characteristics 1 (population) and 57 (persons in private households)
  geo/{da,ct,csd}_on_2021.geojson             2021 cartographic boundary files, PRUID='35', via
      https://geo.statcan.gc.ca/geo_wa/rest/services/2021/Cartographic_boundary_files/MapServer/{12,11,9} (outSR 4326, maxAllowableOffset 0.0005)
  ../../demand/ontario_ridings_boundaries.geojson  Feed Ontario riding polygons (124 Ontario provincial EDs)

Writes:
  ontario_ct_csd_income_census2021.csv  one row per Ontario census tract (CT) and census subdivision (CSD)
  est_da_crosswalk_ridings.csv          dissemination-area population summed by (CT, CSD, riding): DA centroid -> CT / CSD / riding
"""
import argparse
import csv
import json
import os
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_RAW = Path(os.environ.get("FOOD_RESCUE_RAW_DIR", "/workspace/food_rescue/poverty/raw"))
DEFAULT_RIDINGS = Path(os.environ.get("FOOD_RESCUE_RIDINGS", "/workspace/food_rescue/demand/ontario_ridings_boundaries.geojson"))
OUT_INC = HERE / "ontario_ct_csd_income_census2021.csv"
OUT_XW = HERE / "est_da_crosswalk_ridings.csv"

# Census Profile 2021 characteristic ids -> column names
CHARS = {1: "pop", 50: "hh", 56: "avg_hh_size", 57: "pop_priv_hh",
         321: "lim_universe", 326: "lim_at_n", 331: "lim_at_pct", 336: "lico_universe", 341: "lico_at_n", 346: "lico_at_pct",
         351: "dec_universe", 353: "dec1_n", 367: "gini_adj_at", 368: "p90p10_adj_at"}
# household after-tax income groups (leaf bins); upper bound in $ (None = open top)
BINS = [(268, 5000), (269, 10000), (270, 15000), (271, 20000), (272, 25000), (273, 30000), (274, 35000), (275, 40000),
        (276, 45000), (277, 50000), (278, 60000), (279, 70000), (280, 80000), (281, 90000), (282, 100000),
        (284, 125000), (285, 150000), (286, None)]
BIN_COLS = ["at_lt%d" % (ub // 1000) if ub else "at_ge150" for _, ub in BINS]


def profile_rows(path, level):
    by = defaultdict(dict)
    with path.open(newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["PROV_TERR"] != "35":
                continue
            by[r["ALT_GEO_CODE"]][int(r["CHARACTERISTIC"])] = r["OBS_VALUE"]
    out = []
    for code, v in sorted(by.items()):
        row = {"level": level, "code": code}
        for cid, col in CHARS.items():
            row[col] = v.get(cid, "")
        row["hh_at_total"] = v.get(267, "")
        for (cid, _), col in zip(BINS, BIN_COLS):
            row[col] = v.get(cid, "")
        out.append(row)
    return out


def parse_args():
    ap = argparse.ArgumentParser(description="Build Census 2021 income and DA->riding crosswalk CSVs.")
    ap.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW, help="Directory with raw StatCan profile CSVs and geo/ boundaries")
    ap.add_argument("--ridings", type=Path, default=DEFAULT_RIDINGS, help="Path to Ontario ridings GeoJSON")
    return ap.parse_args()


def main():
    args = parse_args()
    raw, ridings = args.raw_dir, args.ridings
    missing = [p for p in (raw, ridings) if not p.exists()]
    if missing:
        raise SystemExit("Missing input path(s): " + ", ".join(str(p) for p in missing))

    from shapely.geometry import shape
    from shapely.strtree import STRtree

    rows = profile_rows(raw / "census2021_profile_ct_canada_sel.csv", "CT") + profile_rows(raw / "census2021_profile_csd_canada_sel.csv", "CSD")
    cols = ["level", "code"] + list(CHARS.values()) + ["hh_at_total"] + BIN_COLS
    with OUT_INC.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    print("wrote", OUT_INC.name, len(rows), "rows")

    def load(p, key):
        fs = json.loads(Path(p).read_text(encoding="utf-8"))["features"]
        return [shape(f["geometry"]) for f in fs], [f["properties"][key] for f in fs]

    ct_g, ct_id = load(raw / "geo/ct_on_2021.geojson", "CTUID")
    csd_g, csd_id = load(raw / "geo/csd_on_2021.geojson", "CSDUID")
    rd_g, rd_id = load(ridings, "ED_ID")
    rd_g = [g.buffer(0) for g in rd_g]
    trees = {n: (STRtree(g), g, i) for n, g, i in (("ct", ct_g, ct_id), ("csd", csd_g, csd_id), ("rd", rd_g, rd_id))}

    def locate(n, pt, nearest=False):
        tree, gs, ids = trees[n]
        for k in tree.query(pt, predicate="intersects"):
            return ids[k]
        return ids[tree.nearest(pt)] if nearest else ""

    pop = defaultdict(dict)
    with (raw / "census2021_profile_da_canada_pop.csv").open(newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["PROV_TERR"] == "35":
                pop[r["ALT_GEO_CODE"]][int(r["CHARACTERISTIC"])] = r["OBS_VALUE"]
    agg = defaultdict(lambda: [0, 0, 0])
    n_near = 0
    for f in json.loads((raw / "geo/da_on_2021.geojson").read_text(encoding="utf-8"))["features"]:
        da = f["properties"]["DAUID"]
        pt = shape(f["geometry"]).representative_point()
        ed = locate("rd", pt)
        if ed == "":
            ed = locate("rd", pt, nearest=True)
            n_near += 1
        key = (locate("ct", pt), locate("csd", pt, nearest=True), ed)
        p = pop.get(da, {})
        a = agg[key]
        a[0] += 1
        a[1] += int(float(p.get(1) or 0))
        a[2] += int(float(p.get(57) or 0))
    with OUT_XW.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["ctuid", "csduid", "ED_ID", "n_da", "pop", "pop_priv_hh"])
        for (ct, csd, ed), (n, p1, p57) in sorted(agg.items(), key=lambda kv: (kv[0][2], kv[0][1], kv[0][0])):
            w.writerow([ct, csd, ed, n, p1, p57])
    print("wrote", OUT_XW.name, len(agg), "rows; DAs snapped to nearest riding:", n_near,
          "; pop", sum(a[1] for a in agg.values()))


if __name__ == "__main__":
    main()
