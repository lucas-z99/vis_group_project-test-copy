#!/usr/bin/env python3
"""Build ours_data.js from the canonical food-program CSV, poverty tables, donor mix and Feed Ontario demand (+ geo_ridings.js)."""
import csv
import json
import math
import random
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SRC = HERE / "food_programs.csv"
NBHD_SRC = HERE / "toronto_nbhd158_poverty_census2021.csv"
CSD_SRC = HERE / "ontario_csd_poverty_census2021.csv"
OUT = ROOT / "ours_data.js"

TYPE_ORDER = ("food_bank", "meal_program", "food_delivery", "other_food_program")

# Hand-checked type fixes (id -> type), applied on top of food_programs.csv.
# These 5 were "other_food_program" only because a Peel "Multi Service Program" /
# "Emergency Donation Centre" record outranked 211's "Food Banks" listing in the merge;
# each has a Peel food-bank flag (most also a 211 Food Banks entry) (see prototype-shots/other_reclass_proposal.csv).
TYPE_OVERRIDES = {
    "fp329": "food_bank",  # Caledon Community Services - The Exchange
    "fp349": "food_bank",  # Eden Food for Change-1
    "fp368": "food_bank",  # ICNA Relief Canada. Muslim Family Services
    "fp406": "food_bank",  # Seva Food Bank
    "fp431": "food_bank",  # The Mississauga Food Bank
    # Pantry + meals at the same site (Peel food bank flag plus soup kitchen/breakfast): counted as food banks.
    "fp284": "food_bank",  # Knights Table
    "fp350": "food_bank",  # Eden Food for Change-2
    "fp397": "food_bank",  # Sai Dham Food Bank
    "fp430": "food_bank",  # The Compass
}

# Sites removed from the map (hand-checked, see prototype-shots/other_remaining.csv):
# 34 "other" points that duplicate an existing food bank / meal point (same name or same building),
# plus 3 non-food-access stragglers (fp906 garden drop-off, fp1661 mobile market, fp1676 HIV nutrition support),
# plus 22 FBYR social-housing pantries (residents only, Open_to_Public=No).
SITE_DROPS = {
    "fp297",
    "fp472",
    "fp503",
    "fp556",
    "fp557",
    "fp602",
    "fp611",
    "fp714",
    "fp727",
    "fp767",
    "fp773",
    "fp839",
    "fp840",
    "fp849",
    "fp856",
    "fp863",
    "fp903",
    "fp906",
    "fp938",
    "fp950",
    "fp1003",
    "fp1084",
    "fp1095",
    "fp1112",
    "fp1117",
    "fp1121",
    "fp1134",
    "fp1241",
    "fp1261",
    "fp1276",
    "fp1455",
    "fp1474",
    "fp1494",
    "fp1507",
    "fp1556",
    "fp1661",
    "fp1676",
    # FBYR social-housing pantries, residents only
    "fp1541",  # Charles Darrow Housing Co-operative Inc.
    "fp1555",  # Royal Oak Court Manor
    "fp1560",  # Northview Court 1 Housing
    "fp1570",  # Keswick Community Homes Co-operative Housing
    "fp1572",  # Lakeside Residences Housing
    "fp1573",  # Jackson's Point Co-operative Housing
    "fp1591",  # Hagerman's Corners Housing
    "fp1600",  # William Lyon Mackenzie Co-operative Housing
    "fp1599",  # Crown Heights Co-op Housing
    "fp1601",  # Alison Court Housing
    "fp1603",  # Bogart Creek Co-op Housing
    "fp1604",  # Carpenters Local 27 Housing Co-operative
    "fp1610",  # Hamilton Place Housing
    "fp1611",  # Heritage East Housing
    "fp1619",  # Mulock Village Housing
    "fp1621",  # Newmarket Co-operative Housing
    "fp1637",  # Crescent Village Housing
    "fp1638",  # Genesis Place Housing
    "fp1640",  # Landsberg/Lewis Co-op Housing
    "fp1644",  # Spring Brook Gardens Co-op Housing
    "fp1674",  # Eamon Park Co-op Housing
    "fp1675",  # Legion 414 Village Housing
}
REGION_ORDER = ("Toronto", "Peel", "York", "Durham", "Halton", "Other Ontario")

# ColorBrewer Purples, lowest band only slightly darker than #f2f0f7 so it
# reads as "low" rather than "no data" / white. Other four classes unchanged.
POVERTY_COLORS = ["#e6e4f0", "#cbc9e2", "#9e9ac8", "#756bb1", "#54278f"]
TORONTO_CDUID = "3520"
# Food delivery reach guess: normal(mean, sd) km per site, clamped, fixed seed.
REACH_SEED = 9721
REACH_GUESS = {"Toronto": (8.0, 2.0), "_other": (15.0, 4.0)}
REACH_MIN_KM, REACH_MAX_KM = 3.0, 25.0
TORONTO_CSDUID = "3520005"
N_CLASSES = 5


def _num(v):
    if v is None or v == "":
        return None
    try:
        x = float(v)
    except ValueError:
        return None
    if x != x:  # NaN
        return None
    if x == int(x):
        return int(x)
    return x


def _quantile(sorted_vals, p):
    """Linear interpolation quantile (same idea as numpy default)."""
    if not sorted_vals:
        return 0.0
    n = len(sorted_vals)
    if n == 1:
        return float(sorted_vals[0])
    k = (n - 1) * p
    f = int(k)
    c = min(f + 1, n - 1)
    return sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f)


def nice_quantile_breaks(values, n_classes=N_CLASSES):
    """5-class quantile breaks snapped to 0.5, strictly increasing."""
    vals = sorted(float(v) for v in values if v is not None)
    raw = [_quantile(vals, i / n_classes) for i in range(1, n_classes)]
    breaks = [round(x * 2) / 2 for x in raw]
    for i in range(1, len(breaks)):
        if breaks[i] <= breaks[i - 1]:
            breaks[i] = breaks[i - 1] + 0.5
    return breaks, raw


def _fmt_break(x):
    if float(x) == int(x):
        return str(int(x))
    return ("%g" % x)


def poverty_labels(breaks):
    labs = ["< %s%%" % _fmt_break(breaks[0])]
    for a, b in zip(breaks, breaks[1:]):
        labs.append("%s–%s%%" % (_fmt_break(a), _fmt_break(b)))
    labs.append("≥ %s%%" % _fmt_break(breaks[-1]))
    return labs


def load_poverty():
    nbhd = {}
    with NBHD_SRC.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            code = str(int(row["AREA_SHORT_CODE"]))
            nbhd[code] = {
                "name": (row.get("AREA_NAME") or "").strip(),
                "med_total": _num(row.get("median_hh_total_income_2020")),
                "med_aftertax": _num(row.get("median_hh_aftertax_income_2020")),
                "lim_count": _num(row.get("lim_at_count")),
                "lim_pct": _num(row.get("lim_at_pct")),
            }

    csd = {}
    n_nodata = 0
    with CSD_SRC.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            uid = (row.get("CSDUID") or "").strip()
            if not uid or uid == TORONTO_CSDUID:
                continue
            rec = {
                "name": (row.get("CSDNAME") or "").strip(),
                "type": (row.get("CSDTYPE") or "").strip() or None,
                "type_label": (row.get("CSDTYPE_LABEL") or "").strip() or None,
                "cduid": (row.get("CDUID") or "").strip() or None,
                "gta_region": (row.get("gta_region") or "").strip() or None,
                "households": _num(row.get("households_2021")),
                "med_total": _num(row.get("median_hh_total_income_2020")),
                "med_aftertax": _num(row.get("median_hh_aftertax_income_2020")),
                "lim_universe": _num(row.get("lim_universe")),
                "lim_count": _num(row.get("lim_at_count")),
                "lim_pct": _num(row.get("lim_at_pct")),
            }
            if rec["lim_pct"] is None:
                n_nodata += 1
            csd[uid] = rec

    rates = [r["lim_pct"] for r in nbhd.values() if r["lim_pct"] is not None]
    rates += [r["lim_pct"] for r in csd.values() if r["lim_pct"] is not None]
    breaks, raw = nice_quantile_breaks(rates)

    meta = {
        "generated": date.today().isoformat(),
        "measure": "Prevalence of low income, LIM-AT, % of people in private households",
        "census": "Census 2021",
        "income_year": 2020,
        "note": "Income figures are for 2020 and were boosted by pandemic benefits (CERB). This is the newest small-area data.",
        "classing": "shared 5-class quantiles of Toronto neighbourhoods and Ontario CSDs (excl. City of Toronto CSD), breaks rounded to 0.5",
        "raw_quantiles": [round(x, 3) for x in raw],
        "breaks": breaks,
        "colors": POVERTY_COLORS,
        "labels": poverty_labels(breaks),
        "toronto_cduid": TORONTO_CDUID,
        "toronto_csduid": TORONTO_CSDUID,
        "n_nbhd": len(nbhd),
        "n_csd": len(csd),
        "n_csd_nodata": n_nodata,
        "n_classed": len(rates),
        "sources": [
            {
                "name": "City of Toronto Neighbourhood Profiles 2021",
                "url": "https://open.toronto.ca/dataset/neighbourhood-profiles/",
                "licence": "Open Government Licence – Toronto",
                "file": "data_src/toronto_nbhd158_poverty_census2021.csv",
            },
            {
                "name": "Statistics Canada tables 98-10-0057-01 and 98-10-0103-01 (census subdivision)",
                "url": "https://www150.statcan.gc.ca/t1/tbl1/en/tv.action?pid=9810010301",
                "licence": "Statistics Canada Open Licence",
                "file": "data_src/ontario_csd_poverty_census2021.csv",
            },
        ],
        "notes_file": "data_src/SOURCES_income.md",
    }
    return {"nbhd": nbhd, "csd": csd, "meta": meta}


# ---------------------------------------------------------------------------
# Donor "balls" for Q0: one entry per food bank, total food input in lb plus
# the published donor-type mix where one exists. Categories are kept exactly
# as published (not harmonized). Source: data_src/donor_mix_expanded.csv
# (copy of food_rescue/donors/donor_mix_expanded.csv).
DONOR_SRC = HERE / "donor_mix_expanded.csv"

# Qualitative palette (Tableau 10 + 2). Same label -> same colour everywhere.
DONOR_PALETTE = [
    "#4e79a7", "#f28e2b", "#59a14f", "#e15759", "#76b7b2", "#edc948",
    "#b07aa1", "#ff9da7", "#9c755f", "#bab0ac", "#86bcb6", "#d37295",
]

# Per food bank: which year/metric is the total, which year/metric is the mix,
# and where to place it. "site" = name in food_programs.csv; "at" = geocoded
# (lat, lon) when the site list has no match. "note_total" = a figure copied
# from a CSV note row ("over"/"nearly" X lb), used when no numeric total exists.
DONOR_PLAN = [
    {"source": "Food for Life", "year": "2025", "total": "total_rescued_lb",
     "mix": "donor_type_pct", "site": "Food For Life", "site_id": "fp41"},
    {"source": "Food Banks Mississauga", "year": "FY2025", "total": "total_distributed_lb",
     "mix": "donor_type_pct", "site": "Food Banks Mississauga", "site_id": "fp359"},
    {"source": "Food Bank of York Region", "year": "2024", "mix": "donor_type_pct",
     "note_total": (2000000, "over 2 million lb donated food collected and delivered (2024 note)"),
     "at": (43.7854, -79.4955, "8201 Keele St, Concord (fbyr.ca; street-level geocode)")},
    {"source": "Cambridge Food Bank", "year": "FY2025", "total": "donated_lb",
     "mix": "donor_type_lb", "site": "Cambridge Self-Help Food Bank", "site_id": "fp209"},
    {"source": "House of Lazarus", "year": "2025-26", "total_year": "2024-25",
     "total": "total_distributed_lb", "mix": "donor_type_pct", "site": "House Of Lazarus Food Bank", "site_id": "fp220"},
    {"source": "Kawartha Lakes Food Source", "year": "2024", "total": "sum",
     "mix": "donor_type_lb", "site": "Kawartha Lakes Food Source", "site_id": "fp112"},
    {"source": "Ottawa Food Bank", "year": "2024-25", "total": "total_distributed_lb",
     "mix": ("purchased_lb", "donated_lb"), "site": "Ottawa Food Bank Warehouse", "site_id": "fp226"},
    # totals only
    {"source": "Daily Bread Food Bank", "year": "FY2025", "total": "total_distributed_lb",
     "at": (43.6065, -79.5041, "191 New Toronto St, Etobicoke (Nominatim)")},
    {"source": "Feed the Need in Durham", "year": "FY2025",
     "note_total": (2000000, "distributes over 2 million lb (FY2025 note)"),
     "site": "Feed the Need in Durham", "site_id": "fp15"},
    {"source": "Food Bank of Waterloo Region", "year": "2025-26", "total": "total_distributed_lb",
     "site": "Food Bank of Waterloo Region", "site_id": "fp107"},
    {"source": "London Food Bank", "year": "2025", "total": "total_received_lb",
     "site": "London Food Bank", "site_id": "fp114"},
    {"source": "Hamilton Food Share", "year": "2024-25",
     "note_total": (4700000, "over 4.7 million lb donated and purchased (2024-25 note)"),
     "site": "Hamilton Food Share (hub)", "site_id": "fp90"},
    {"source": "Partners in Mission Food Bank", "year": "2025", "total": "total_distributed_lb",
     "site": "Partners in Mission", "site_id": "fp105"},
    {"source": "Burlington Food Bank", "year": "2023", "total": "total_distributed_lb",
     "site": "Burlington Food Bank", "site_id": "fp39"},
    {"source": "Stratford House of Blessing", "year": "2025", "total": "donated_lb",
     "site": "Stratford House of Blessing", "site_id": "fp174"},
    {"source": "Northumberland County Food 4 All", "year": "2025", "total": "total_distributed_lb",
     "at": (43.9657, -78.1834, "600 William St, Cobourg (Nominatim)")},
    {"source": "The Sharing Place Food Centre", "year": "2024-25", "total": "program_or_source_lb",
     "total_cat": "food recovered", "site": "The Sharing Place Food Bank", "site_id": "fp130"},
]

DONOR_SKIPPED = [
    ("The Inn of the Good Shepherd", "2025-26 % mix but no lb total (only $ value of donated food)"),
    ("Second Harvest", "national (Canada-wide) rescue, not one service area; would dwarf every ball"),
    ("Feed Halton", "no total, no mix"),
    ("Kerr Street Mission", "no total, no mix"),
    ("Unemployed Help Centre (Plentiful Harvest)", "only a cumulative since-2012 figure"),
    ("Barrie Food Bank", "no lb total ($ only)"),
    ("Kawartha Food Share", "no report found"),
    ("Sudbury Food Bank", "only a grocery-partner figure, not a total"),
    ("Regional Food Distribution Association of NW Ontario", "no report obtained"),
    ("St. Thomas Elgin Food Bank", "no total lb"),
    ("Centre Wellington Food Bank", "lb figure truncated in source ($ only)"),
    ("North York Harvest Food Bank", "only a partial-period figure (Sep 2024-Feb 2025)"),
]


def _metric_lb(rows, metric, category=None):
    for r in rows:
        if r["metric"] == metric and (category is None or r["category"] == category):
            v = _num(r["lb"])
            if v is not None:
                return v
    return None


def load_donors():
    with DONOR_SRC.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    with SRC.open(newline="", encoding="utf-8") as f:
        sites = {"fp" + str(r["id"]): r for r in csv.DictReader(f)}

    colors = {}
    donors = []
    for plan in DONOR_PLAN:
        src = plan["source"]
        mix_year = plan["year"]
        total_year = plan.get("total_year", mix_year)
        mix_rows = [r for r in rows if r["source"] == src and r["year"] == mix_year]
        tot_rows = [r for r in rows if r["source"] == src and r["year"] == total_year]

        parts = []
        mix = plan.get("mix")
        if mix == "donor_type_pct":
            _raw = [(r["category"], float(r["pct"])) for r in mix_rows if r["metric"] == mix]
            parts = [{"cat": _c, "pct": _p} for _c, _p in _raw]
        elif mix == "donor_type_lb" or isinstance(mix, tuple):
            _ms = (mix,) if isinstance(mix, str) else mix
            _raw = [(r["category"], float(r["lb"])) for r in mix_rows if r["metric"] in _ms]
            _s = sum(_v for _, _v in _raw)
            parts = [{"cat": _c, "lb": int(round(_v)), "pct": round(100 * _v / _s, 1)} for _c, _v in _raw]

        note = None
        if plan.get("note_total"):
            total, note = plan["note_total"]
            total_basis = "note"
        elif plan.get("total") == "sum":
            total = int(round(sum(p["lb"] for p in parts)))
            total_basis = "sum of published donor lb"
        else:
            total = _metric_lb(tot_rows, plan["total"], plan.get("total_cat"))
            total_basis = plan["total"]
        if total is None:
            raise SystemExit("no total for %s" % src)

        # % mixes: multiply out to lb against the total.
        if mix == "donor_type_pct":
            for p in parts:
                p["lb"] = int(round(total * p["pct"] / 100.0))

        # colours: reuse a label's colour; otherwise first palette colour not
        # already used inside this ball (least used overall as tie-break).
        _used_here = set()
        _uses = Counter(colors.values())
        for p in parts:
            c = colors.get(p["cat"])
            if c is None or c in _used_here:
                _free = [x for x in DONOR_PALETTE if x not in _used_here] or DONOR_PALETTE
                c = min(_free, key=lambda x: (_uses[x], DONOR_PALETTE.index(x)))
                colors.setdefault(p["cat"], c)
            _used_here.add(c)
            _uses[c] += 1
            p["color"] = c

        if "site_id" in plan:
            s = sites[plan["site_id"]]
            lat, lon, where = float(s["lat"]), float(s["lon"]), "site: " + plan.get("site", s["name"])
        elif "site" in plan:
            s = next((v for v in sites.values() if v["name"] == plan["site"]), None)
            if s is None:
                raise SystemExit("site not found: %s" % plan["site"])
            lat, lon, where = float(s["lat"]), float(s["lon"]), "site: " + plan["site"]
        else:
            lat, lon, where = plan["at"]

        url = next((r["url"] for r in (mix_rows or tot_rows) if r.get("url")), "")
        _id = "".join(ch for ch in src.lower() if ch.isalnum())[:24]
        donors.append({
            "id": _id,
            "name": src,
            "region": (mix_rows or tot_rows or [{}])[0].get("region", ""),
            "year": mix_year if total_year == mix_year else "%s (total %s)" % (mix_year, total_year),
            "total_lb": int(round(total)),
            "total_basis": total_basis,
            "total_note": note,
            "approx_total": bool(note),
            "parts": parts,
            "lat": lat,
            "lon": lon,
            "where": where,
            "url": url,
        })
    meta = {
        "source_file": "data_src/donor_mix_expanded.csv",
        "unit": "lb",
        "rule": (
            "One ball per food bank. Total = food input in lb where published "
            "(rescued / received / donated), else total distributed; % mixes multiplied "
            "out against that total; lb mixes shown as share of the itemized sum. "
            "Categories kept as published (not harmonized)."
        ),
        "n": len(donors),
        "n_mix": sum(1 for d in donors if d["parts"]),
        "skipped": [{"name": n, "reason": r} for n, r in DONOR_SKIPPED],
    }
    return {"list": donors, "meta": meta}


# ---------------------------------------------------------------------------
# Food demand (Feed Ontario Hunger Report) per provincial riding (ED_ID).
# Counted by the client's home location; Feed Ontario members only; it is
# food bank use, not food insecurity. Geometry: ontario_ridings_simplified.geojson,
# made with mapshaper from food_rescue/demand/ontario_ridings_boundaries.geojson:
#   mapshaper ontario_ridings_boundaries.geojson -simplify 6% weighted keep-shapes \
#     -o ontario_ridings_simplified.geojson precision=0.0001 format=geojson
# (no -clean: it dropped features before). Written to geo_ridings.js.
PANEL_SRC = HERE / "feedontario_riding_panel_2016_2024.csv"
PROFILE_SRC = HERE / "feedontario_riding_profile_2024.csv"
RIDINGS_SRC = HERE / "ontario_ridings_simplified.geojson"
RIDINGS_OUT = ROOT / "geo_ridings.js"
DEMAND_YEARS = (2016, 2017, 2018, 2019, 2020, 2021, 2022, 2023, 2024)  # 2020 absent in source
DEMAND_BREAKS = [30, 45, 65, 90]  # clients per 1,000 residents, 2024 (nice quantile-ish bins)
DEMAND_COLORS = ["#edf8fb", "#b2e2e2", "#66c2a4", "#2ca25f", "#006d2c"]  # ColorBrewer BuGn
# profile columns (truncated ArcGIS names) -> readable labels; shares are of
# households with a known value (unknown excluded).
HH_COLS = [("single", "Single adults"), ("tw_prn_", "Two-parent families"),
           ("cpls___", "Couples, no children"), ("sngl_p_", "Single parents"), ("other_x", "Other")]
INC_COLS = [("no_incm", "No income"), ("scl_sss", "Social assistance"), ("disblty", "Disability support"),
            ("emplym_", "Employment"), ("pension", "Pension"), ("EI", "EI"),
            ("stdnt_l", "Student loans"), ("other", "Other")]


def _all_shares(row, cols):
    """Every category's share (same order as cols), for the compare-on-hover deltas."""
    _vals = [_num(row.get(col)) or 0 for col, _ in cols]
    _tot = sum(_vals)
    return [round(100.0 * v / _tot, 1) for v in _vals] if _tot else []


def load_demand():
    geo = json.loads(RIDINGS_SRC.read_text(encoding="utf-8"))
    pops = {int(f["properties"]["ED_ID"]): f["properties"].get("population") for f in geo["features"]}
    with PANEL_SRC.open(newline="", encoding="utf-8") as f:
        panel = list(csv.DictReader(f))
    with PROFILE_SRC.open(newline="", encoding="utf-8") as f:
        profile = {int(r["ED_ID"]): r for r in csv.DictReader(f)}

    ridings = {}
    for r in panel:
        _id = int(r["ED_ID"])
        rec = ridings.setdefault(_id, {"name": r["riding"], "region": r["region"], "series": {}})
        rec["series"][int(r["year"])] = {"clients": _num(r["clients"]), "visits": _num(r["visits"])}

    out = {}
    missing = []
    for _id, rec in sorted(ridings.items()):
        pop = pops.get(_id)
        cur = rec["series"].get(2024, {})
        clients, visits = cur.get("clients"), cur.get("visits")
        # 0 clients in 2024 (and blank in 2018/2021) = no member data, not zero use.
        has = bool(clients) and bool(pop)
        per1k = round(1000.0 * clients / pop, 1) if has else None
        if not has:
            missing.append("%s (ED %d): clients=%s, population=%s" % (rec["name"], _id, clients, pop))
        bin_ = None
        if per1k is not None:
            bin_ = sum(1 for b in DEMAND_BREAKS if per1k >= b)
        spark = [(rec["series"].get(y) or {}).get("clients") or None for y in DEMAND_YEARS]
        prof = profile.get(_id)
        out[str(_id)] = {
            "name": rec["name"],
            "region": rec["region"],
            "pop": pop,
            "clients": clients if has else None,
            "visits": visits if has else None,
            "per1k": per1k,
            "bin": bin_,
            "spark": spark,
            "hhA": _all_shares(prof, HH_COLS) if prof and has else [],
            "incA": _all_shares(prof, INC_COLS) if prof and has else [],
        }
    labels = ["< %d" % DEMAND_BREAKS[0]] + ["%d–%d" % (a, b) for a, b in zip(DEMAND_BREAKS, DEMAND_BREAKS[1:])] + ["≥ %d" % DEMAND_BREAKS[-1]]
    meta = {
        "source": "Feed Ontario, Hunger Report (ArcGIS layers)",
        "files": ["data_src/feedontario_riding_panel_2016_2024.csv", "data_src/feedontario_riding_profile_2024.csv"],
        "metric": "2024 food bank clients per 1,000 residents (riding population from boundary file)",
        "years": list(DEMAND_YEARS),
        "breaks": DEMAND_BREAKS,
        "labels": labels,
        "colors": DEMAND_COLORS,
        "hhLabels": [lab for _, lab in HH_COLS],
        "incLabels": [lab for _, lab in INC_COLS],
        "missing": missing,
        "note": "Counted by client home location; Feed Ontario members only; food bank use, not food insecurity.",
    }
    # geometry file
    feats = [{"type": "Feature", "properties": {"ED_ID": int(f["properties"]["ED_ID"]), "riding": f["properties"]["riding"]},
              "geometry": f["geometry"]} for f in geo["features"]]
    gj = {"type": "FeatureCollection", "features": feats,
          "meta": {"source": "Ontario provincial electoral districts via Feed Ontario Hunger Report layers (food_rescue/demand)",
                   "note": "Simplified with mapshaper (6% weighted, keep-shapes); display only.", "count": len(feats)}}
    RIDINGS_OUT.write_text("/* Ontario provincial ridings (124) for the Q0 food-demand layer. */\nwindow.GEO_RIDINGS=" +
                           json.dumps(gj, ensure_ascii=False, separators=(",", ":")) + ";\n", encoding="utf-8")
    return {"ridings": out, "meta": meta}


# ---------------------------------------------------------------------------
# UberCharity: FICTIONAL concept layer. Sample open delivery requests (volunteer
# drivers move surplus food for free). Pickups/drop-offs mostly reuse real sites;
# generic "(sample)" points are invented near real places. src = sample_concept.
UBER_SEED = 1207
UBER_N = 16
UBER_ITEMS = [  # item, kg range, tags, expires range (min)
    ("Cooked meals (trays)", (8, 30), ["Fridge"], (60, 180)),
    ("Fresh produce", (15, 80), [], (300, 1800)),
    ("Bread and baked goods", (5, 25), [], (240, 720)),
    ("Dairy (milk, yogurt)", (10, 40), ["Fridge"], (120, 600)),
    ("Frozen meat", (10, 45), ["Frozen"], (90, 240)),
    ("Canned and dry goods", (30, 120), [], (1440, 4320)),
    ("Prepared sandwiches", (5, 15), ["Fridge"], (60, 150)),
]
UBER_GENERIC = [("Grocery store (sample)", "grocery", "Daily 8am–10pm"),
                ("Farm (sample)", "farm", "Pickup 7–11am"),
                ("Restaurant (sample)", "restaurant", "After close, 9–10pm"),
                ("Bakery (sample)", "bakery", "After 6pm")]


UBER_BY_TYPE = {
    "food_bank": ("Fresh produce", "Dairy (milk, yogurt)", "Frozen meat", "Canned and dry goods", "Bread and baked goods"),
    "grocery": ("Fresh produce", "Dairy (milk, yogurt)", "Frozen meat", "Canned and dry goods", "Bread and baked goods"),
    "farm": ("Fresh produce",),
    "restaurant": ("Cooked meals (trays)", "Prepared sandwiches"),
    "bakery": ("Bread and baked goods",),
}


def _km(a, b):
    _la1, _lo1, _la2, _lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    _h = math.sin((_la2 - _la1) / 2) ** 2 + math.cos(_la1) * math.cos(_la2) * math.sin((_lo2 - _lo1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(_h))


def load_uber(sites):
    rng = random.Random(UBER_SEED)
    gta = [s for s in sites if s["region"] in ("Toronto", "Peel", "York", "Durham", "Halton") and not s["approx"]]
    banks = [s for s in gta if s["type"] == "food_bank"]
    drops = [s for s in gta if s["type"] in ("food_bank", "meal_program")]
    out = []
    _i = 0
    while len(out) < UBER_N and _i < 500:
        _i += 1
        if len(out) % 2 == 0:
            _s = rng.choice(banks)
            pick = {"name": _s["name"], "type": "food_bank", "address": _s["address"] or _s["region"],
                    "hours": "Mon–Fri 9am–5pm (sample)", "lat": _s["lat"], "lon": _s["lon"]}
        else:
            _g = rng.choice(UBER_GENERIC)
            _s = rng.choice(gta)
            pick = {"name": _g[0], "type": _g[1], "address": "near " + (_s["address"] or _s["region"]).split("  ")[-1],
                    "hours": _g[2], "lat": round(_s["lat"] + rng.uniform(-.006, .006), 5),
                    "lon": round(_s["lon"] + rng.uniform(-.008, .008), 5)}
        _p = (pick["lat"], pick["lon"])
        if rng.random() < .12:
            _d = rng.choice(gta)
            drop = {"name": "Private home (approx.)", "type": "home", "address": "approx. location (sample)",
                    "lat": round(_d["lat"] + rng.uniform(-.01, .01), 5), "lon": round(_d["lon"] + rng.uniform(-.012, .012), 5)}
        else:
            _cand = [s for s in drops if 2.5 <= _km(_p, (s["lat"], s["lon"])) <= 18 and s["name"] != pick["name"]]
            if not _cand:
                continue
            _d = rng.choice(_cand)
            drop = {"name": _d["name"], "type": _d["type"], "address": _d["address"] or _d["region"],
                    "lat": _d["lat"], "lon": _d["lon"]}
        dist = round(_km(_p, (drop["lat"], drop["lon"])), 1)
        if dist < 1 or dist > 25:
            continue
        item, kgr, tags, exr = rng.choice([_x for _x in UBER_ITEMS if _x[0] in UBER_BY_TYPE[pick['type']]])
        kg = rng.randint(*kgr)
        tags = list(tags) + (["Heavy"] if kg >= 40 else [])
        if "meat" in item.lower(): tags.append("Meat")
        if item.startswith(("Bread", "Fresh produce", "Dairy")): tags.append("Fragile")
        exp = rng.randint(*exr)
        size = "sedan" if kg < 25 else ("SUV" if kg < 60 else "van")
        karma = int(round(5 + dist * .8 + kg / 10 + (5 if exp < 120 else 0)))
        out.append({"id": "uc%02d" % (len(out) + 1), "pickup": pick, "dropoff": drop, "item": item,
                    "amount_kg": kg, "size_hint": size, "tags": tags, "expires_in_min": exp,
                    "distance_km": dist, "karma": karma, "src": "sample_concept"})
    meta = {"note": "FICTIONAL concept scenario (UberCharity). Sample requests generated with seed %d; "
                    "pickups/drop-offs reuse real sites where named, '(sample)' points are invented; "
                    "distance is straight-line." % UBER_SEED,
            "seed": UBER_SEED, "n": len(out),
            "leaderboard": [{"name": "Priya S.", "karma": 412}, {"name": "Marc L.", "karma": 365},
                            {"name": "Jamal O.", "karma": 298}, {"name": "Wen T.", "karma": 251}]}
    return {"requests": out, "meta": meta}


# ---------------------------------------------------------------------------
# In-demand (est.): MODELLED head count of people in deep poverty per riding.
# Not observed data. Per census tract (CT; CSD outside tracted areas) we fit a
# log-logistic (Fisk) curve to the observed household after-tax income groups
# (binned MLE), keep its shape (beta), and pin its level so the share below the
# low-income line equals the published LIM-AT rate (that rate is per person and
# already size-adjusted). Deep poverty = share below EST_CUTOFF x that line:
#   logit(deep) = logit(LIM-AT share) + beta * ln(EST_CUTOFF)
# Persons = share x persons in private households, summed into ridings through
# dissemination-area (DA) centroids (est_da_crosswalk_ridings.csv, made by
# build_est_inputs.py). Units with suppressed income data fall back to the CSD.
EST_INC_SRC = HERE / "ontario_ct_csd_income_census2021.csv"
EST_XW_SRC = HERE / "est_da_crosswalk_ridings.csv"
EST_CUTOFF = 0.5  # share of the LIM-AT line ("deep" poverty); 0.4 printed as a sensitivity
EST_BIN_UB = [5000, 10000, 15000, 20000, 25000, 30000, 35000, 40000, 45000, 50000, 60000, 70000, 80000, 90000,
              100000, 125000, 150000, None]
EST_BIN_COLS = ["at_lt%d" % (u // 1000) if u else "at_ge150" for u in EST_BIN_UB]
EST_MIN_HH = 40  # fewer households with an income than this: too thin to fit, use the CSD


def _fisk_cdf(x, a, b):
    z = -b * (math.log(x) - a)
    return 1.0 / (1.0 + math.exp(z)) if z < 700 else 0.0


def _fisk_nll(a, b, counts):
    if b <= 0.3 or b > 20:
        return 1e18
    tot, prev = 0.0, 0.0
    for ub, n in zip(EST_BIN_UB, counts):
        c = 1.0 if ub is None else _fisk_cdf(ub, a, b)
        if n:
            tot -= n * math.log(max(c - prev, 1e-12))
        prev = c
    return tot


def _nelder_mead2(f, x0, step, iters=300, tol=1e-10):
    pts = [list(x0), [x0[0] + step[0], x0[1]], [x0[0], x0[1] + step[1]]]
    vals = [f(*p) for p in pts]
    for _ in range(iters):
        order = sorted(range(3), key=lambda i: vals[i])
        pts, vals = [pts[i] for i in order], [vals[i] for i in order]
        if abs(vals[2] - vals[0]) <= tol * max(1.0, abs(vals[0])):
            break
        c = [(pts[0][j] + pts[1][j]) / 2 for j in range(2)]
        r = [2 * c[j] - pts[2][j] for j in range(2)]
        fr = f(*r)
        if fr < vals[0]:
            e = [3 * c[j] - 2 * pts[2][j] for j in range(2)]
            fe = f(*e)
            pts[2], vals[2] = (e, fe) if fe < fr else (r, fr)
        elif fr < vals[1]:
            pts[2], vals[2] = r, fr
        else:
            k = [(c[j] + pts[2][j]) / 2 for j in range(2)]
            fk = f(*k)
            if fk < vals[2]:
                pts[2], vals[2] = k, fk
            else:
                for i in (1, 2):
                    pts[i] = [(pts[0][j] + pts[i][j]) / 2 for j in range(2)]
                    vals[i] = f(*pts[i])
    return pts[0]


def est_fit_unit(counts):
    """Binned MLE of a log-logistic curve. Returns (ln alpha, beta, max |CDF error|)."""
    tot = float(sum(counts))
    cum, med = 0.0, 80000.0
    for ub, n in zip(EST_BIN_UB, counts):  # start at the observed median bin
        cum += n
        if cum >= tot / 2 and ub:
            med = ub
            break
    a, b = _nelder_mead2(lambda a, b: _fisk_nll(a, b, counts), (math.log(med), 2.2), (0.15, 0.3))
    cum, err = 0.0, 0.0
    for ub, n in zip(EST_BIN_UB[:-1], counts[:-1]):
        cum += n
        err = max(err, abs(cum / tot - _fisk_cdf(ub, a, b)))
    return a, b, err


def est_deep_share(lim_share, beta, cutoff=EST_CUTOFF):
    if lim_share <= 0:
        return 0.0
    if lim_share >= 1:
        return 1.0
    z = math.log(lim_share / (1 - lim_share)) + beta * math.log(cutoff)
    return 1.0 / (1.0 + math.exp(-z))


def _pearson(xs, ys):
    pts = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None]
    n = len(pts)
    if n < 3:
        return None
    mx, my = sum(p[0] for p in pts) / n, sum(p[1] for p in pts) / n
    sxy = sum((x - mx) * (y - my) for x, y in pts)
    sx = math.sqrt(sum((x - mx) ** 2 for x, _ in pts))
    sy = math.sqrt(sum((y - my) ** 2 for _, y in pts))
    return round(sxy / (sx * sy), 3) if sx and sy else None


def load_est_demand(demand):
    units = {}
    with EST_INC_SRC.open(newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            counts = [_num(r[c]) or 0 for c in EST_BIN_COLS]
            lim_u, lim_n, lico = _num(r["lim_universe"]), _num(r["lim_at_n"]), _num(r["lico_at_pct"])
            ok = sum(counts) >= EST_MIN_HH and lim_u and lim_n is not None
            u = {"ok": bool(ok), "pop": _num(r["pop"]), "lim": (lim_n / lim_u) if ok else None,
                 "lico": lico / 100.0 if (ok and lico is not None) else None, "hh": sum(counts)}
            if ok:
                u["a"], u["b"], u["err"] = est_fit_unit(counts)
                u["deep"] = est_deep_share(u["lim"], u["b"])
                u["deep40"] = est_deep_share(u["lim"], u["b"], 0.4)
            units[(r["level"], r["code"])] = u

    agg = defaultdict(lambda: {"pop": 0, "pp": 0, "cov": 0, "est": 0.0, "est40": 0.0, "lim": 0.0, "lico": 0.0, "lico_pp": 0})
    n_ct = n_csd = 0
    with EST_XW_SRC.open(newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            ed = int(r["ED_ID"])
            pop, pp = int(r["pop"]), int(r["pop_priv_hh"])
            u = units.get(("CT", r["ctuid"])) if r["ctuid"] else None
            if u and u["ok"]:
                n_ct += pp
            else:
                u = units.get(("CSD", r["csduid"]))
                if u and u["ok"]:
                    n_csd += pp
            a = agg[ed]
            a["pop"] += pop
            a["pp"] += pp
            if u and u["ok"]:
                a["cov"] += pp
                a["est"] += pp * u["deep"]
                a["est40"] += pp * u["deep40"]
                a["lim"] += pp * u["lim"]
                if u["lico"] is not None:
                    a["lico"] += pp * u["lico"]
                    a["lico_pp"] += pp

    out, _val = {}, {}
    for ed, a in sorted(agg.items()):
        rec = demand["ridings"].get(str(ed), {})
        pop = rec.get("pop") or a["pop"]
        est = a["est"]
        out[str(ed)] = {
            "est_n": int(round(est, -1)),
            "est_per1k": round(1000.0 * est / pop, 1) if pop else None,
            "est_share": round(100.0 * est / a["cov"], 2) if a["cov"] else None,
            "est_cov": round(100.0 * a["cov"] / a["pp"], 1) if a["pp"] else None,
            "est_ratio": round(rec["clients"] / est, 2) if rec.get("clients") and est else None,
        }
        _val[str(ed)] = (100.0 * a["lim"] / a["cov"] if a["cov"] else None,
                         100.0 * a["lico"] / a["lico_pp"] if a["lico_pp"] else None,
                         rec.get("clients"), rec.get("per1k"))
    fitted = [u for u in units.values() if u["ok"]]
    errs = sorted(u["err"] for u in fitted)
    tot = sum(a["est"] for a in agg.values())
    _ids = sorted(out, key=int)
    _sh = [out[i]["est_share"] for i in _ids]
    validation = {
        "r_share_vs_lim_at_pct": _pearson(_sh, [_val[i][0] for i in _ids]),
        "r_share_vs_lico_at_pct": _pearson(_sh, [_val[i][1] for i in _ids]),
        "r_count_vs_clients_2024": _pearson([out[i]["est_n"] for i in _ids], [_val[i][2] for i in _ids]),
        "r_per1k_vs_clients_per1k_2024": _pearson([out[i]["est_per1k"] for i in _ids], [_val[i][3] for i in _ids]),
        "r_lim_at_pct_vs_clients_per1k_2024": _pearson([_val[i][0] for i in _ids], [_val[i][3] for i in _ids]),
        "min_cov_pct": min(out[i]["est_cov"] for i in _ids if out[i]["est_cov"] is not None),
        "note": "Pearson r across ridings. LICO-AT excludes reserves, so it is a weak check in the north.",
    }
    meta = {
        "modelled": True,
        "label": "In-demand (est.)",
        "unit": "persons in deep poverty (modelled estimate)",
        "cutoff": "below %d%% of the LIM-AT low-income line (2020 after-tax, size-adjusted)" % round(EST_CUTOFF * 100),
        "method": ("Per census tract (census subdivision outside tracted areas), a log-logistic curve is fitted by binned "
                   "maximum likelihood to the observed household after-tax income groups; its shape is kept and its level "
                   "pinned so the share below the LIM-AT line equals the published LIM-AT rate (size-adjusted, per person). "
                   "Deep share = share below %g x the line; persons = share x persons in private households, summed into "
                   "ridings by dissemination-area centroid." % EST_CUTOFF),
        "source": "Statistics Canada, Census of Population 2021, Census Profile 98-401-X2021 (income year 2020), via the census profile SDMX API; 2021 boundary files",
        "files": ["data_src/ontario_ct_csd_income_census2021.csv", "data_src/est_da_crosswalk_ridings.csv"],
        "caveats": ("Income year 2020 (CERB-boosted). Tracts or reserves with suppressed or incompletely enumerated "
                    "income data are not covered (est_cov = % of private-household population covered). Homeless and "
                    "institutional residents are outside the census income universe. Students and households living on "
                    "savings or unreported foreign income show low census income, so campus and some suburban areas may "
                    "read high."),
        "validation": validation,
        "n_units_fitted": len(fitted),
        "n_ct_fitted": sum(1 for k, u in units.items() if u["ok"] and k[0] == "CT"),
        "fit_max_cdf_err_median": round(_quantile(errs, 0.5), 4),
        "fit_max_cdf_err_p90": round(_quantile(errs, 0.9), 4),
        "ontario_est_n": int(round(tot, -3)),
        "ontario_est_n_cutoff40": int(round(sum(a["est40"] for a in agg.values()), -3)),
        "pop_share_ct": round(100.0 * n_ct / sum(a["pp"] for a in agg.values()), 1),
        "pop_share_csd_fallback": round(100.0 * n_csd / sum(a["pp"] for a in agg.values()), 1),
    }
    return {"ridings": out, "meta": meta}


def main():
    with SRC.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    all_ids = {"fp" + str(r["id"]) for r in rows}
    bad_overrides = sorted(k for k in TYPE_OVERRIDES if k not in all_ids)
    bad_drops = sorted(k for k in SITE_DROPS if k not in all_ids)
    if bad_overrides or bad_drops:
        raise SystemExit(
            f"Unknown site IDs in food_programs.csv: overrides={bad_overrides}, drops={bad_drops}"
        )

    sites = []
    skipped = []
    _csv_type = {}
    dropped = []
    _uber_pool = []
    _reach_rng = random.Random(REACH_SEED)
    source_tokens = Counter()
    for row in rows:
        lat, lon = row.get("lat") or "", row.get("lon") or ""
        if not lat or not lon or row.get("geocode") == "failed":
            skipped.append({
                "id": row.get("id"),
                "name": row.get("name"),
                "reason": row.get("geocode") or "missing coordinates",
            })
            continue
        if "fp" + str(row["id"]) in SITE_DROPS:
            dropped.append("fp" + str(row["id"]))
            # still part of the frozen UberCharity draw pool (same order), just not on the map
            _uber_pool.append({"name": (row.get("name") or "").strip(), "type": (row.get("type") or "").strip(),
                               "lat": float(lat), "lon": float(lon), "region": (row.get("region") or "").strip(),
                               "address": (row.get("address") or "").strip(),
                               "approx": (row.get("geocode") or "") == "town_centroid"})
            continue
        sources = (row.get("sources") or "").strip()
        for tok in sources.split(";"):
            tok = tok.strip()
            if tok:
                source_tokens[tok] += 1
        sites.append({
            "id": "fp" + str(row["id"]),
            "name": (row.get("name") or "").strip(),
            "type": TYPE_OVERRIDES.get("fp" + str(row["id"]), (row.get("type") or "").strip()),
            "lat": float(lat),
            "lon": float(lon),
            "region": (row.get("region") or "").strip(),
            "address": (row.get("address") or "").strip(),
            "source": sources,
            "approx": (row.get("geocode") or "") == "town_centroid",
        })
        _csv_type[sites[-1]["id"]] = (row.get("type") or "").strip()
        _uber_pool.append(dict(sites[-1], type=_csv_type[sites[-1]["id"]]))
        if sites[-1]["type"] == "food_delivery":
            # No published service areas: a randomised guess per site ("guess ranged").
            _mu, _sd = REACH_GUESS.get(sites[-1]["region"], REACH_GUESS["_other"])
            sites[-1]["reach_km"] = round(min(REACH_MAX_KM, max(REACH_MIN_KM, _reach_rng.gauss(_mu, _sd))), 1)
            sites[-1]["reach_src"] = "guess_ranged"

    by_type = Counter(s["type"] for s in sites)
    by_region = Counter(s["region"] for s in sites)
    type_counts = {k: by_type[k] for k in TYPE_ORDER if k in by_type}
    type_counts.update({k: n for k, n in sorted(by_type.items()) if k not in TYPE_ORDER})
    region_counts = {k: by_region[k] for k in REGION_ORDER if k in by_region}
    region_counts.update({k: n for k, n in sorted(by_region.items()) if k not in REGION_ORDER})

    extra = ""
    if skipped:
        extra = ": " + "; ".join("%s (%s)" % (s["name"], s["reason"]) for s in skipped)

    meta = {
        "generated": date.today().isoformat(),
        "source_file": "data_src/food_programs.csv",
        "source_name": "VIS P Data Guy filtered food-program list (excl. school programs and Good Food Box)",
        "n": len(sites),
        "n_source_rows": len(rows),
        "excluded": "%d unlocated site(s) with failed or missing coordinates%s" % (len(skipped), extra),
        "approx": "approx=true when geocode is town_centroid (placed at town centre)",
        "farms": (
            "skipped; no Ontario-wide farm point dataset on the box. "
            "York Region Food Network 2024 asset map has 61 Agriculture-sector records "
            "(York only; farms, farm stores, farmers markets) that were dropped from this food-program list."
        ),
        "counts_by_type": type_counts,
        "counts_by_region": region_counts,
        "approx_n": sum(1 for s in sites if s["approx"]),
        "dropped": "%d hand-checked site(s) removed via SITE_DROPS (duplicates / non-food-access / residents-only co-op pantries)" % len(dropped),
        "reach": ("food_delivery only: reach_km is a guess (reach_src=guess_ranged), normal(8, 2) km in Toronto, "
                  "normal(15, 4) km elsewhere, clamped %g-%g km, random seed %d; no published service areas"
                  % (REACH_MIN_KM, REACH_MAX_KM, REACH_SEED)),
        "sources": dict(source_tokens.most_common()),
    }

    poverty = load_poverty()
    donors = load_donors()
    demand = load_demand()
    # UberCharity is an illustrative random sample: draw it from the CSV rows as-is (pre-override,
    # pre-drop) so TYPE_OVERRIDES / SITE_DROPS don't reshuffle the sample requests.
    uber = load_uber(_uber_pool)
    est = load_est_demand(demand)
    payload = {"sites": sites, "meta": meta, "poverty": poverty, "donors": donors, "demand": demand, "uber": uber, "est": est}
    for _u in uber["requests"]:
        print("uber:", _u["id"], _u["pickup"]["name"][:30], "->", _u["dropoff"]["name"][:30], _u["item"], _u["amount_kg"], _u["tags"], _u["expires_in_min"], _u["distance_km"], _u["karma"])
    text = "window.OURS_DATA = " + json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + ";\n"
    OUT.write_text(text, encoding="utf-8")
    print("wrote %s (%d bytes, %d sites, skipped %d)" % (OUT, OUT.stat().st_size, len(sites), len(skipped)))
    print("by type:", dict(meta["counts_by_type"]))
    print("by region:", dict(meta["counts_by_region"]))
    print("approx:", meta["approx_n"])
    for _d in donors["list"]:
        print("donor:", _d["name"], _d["year"], _d["total_lb"], _d["total_basis"], len(_d["parts"]), "parts", _d["where"])
    _dv = [r["bin"] for r in demand["ridings"].values()]
    print("demand ridings:", len(_dv), "bins:", [_dv.count(i) for i in range(5)], "missing:", demand["meta"]["missing"])
    em = est["meta"]
    print("est (MODELLED) deep poverty:", em["ontario_est_n"], "persons (cutoff 40%:", em["ontario_est_n_cutoff40"], ")",
          "units fitted:", em["n_units_fitted"], "CT pop %:", em["pop_share_ct"], "fit max CDF err median/p90:",
          em["fit_max_cdf_err_median"], em["fit_max_cdf_err_p90"])
    print("est validation:", em["validation"])
    pm = poverty["meta"]
    print(
        "poverty nbhd:", pm["n_nbhd"],
        "csd:", pm["n_csd"],
        "nodata:", pm["n_csd_nodata"],
        "classed:", pm["n_classed"],
        "raw q:", pm["raw_quantiles"],
        "breaks:", pm["breaks"],
        "labels:", pm["labels"],
    )


if __name__ == "__main__":
    main()
