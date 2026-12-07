# Income & low-income layer (Census 2021, income year 2020)

Used by Q0 on ours.html, built into ours_data.js by build_ours_data.py.

## Measures
- Prevalence of low income, LIM-AT (% of persons in private households)
- Median household total and after-tax income (2020 dollars)

Income figures are for 2020 and were boosted by pandemic benefits (CERB). This is the newest small-area data; 2026 Census income results are not out yet.

## Geography
- City of Toronto: 158 neighbourhoods (Neighbourhood Profiles 2021). The City of Toronto census subdivision (CSDUID 3520005) is not filled; its census division outline is kept.
- Rest of Ontario: 2021 census subdivisions (municipalities, townships, towns, reserves, unorganized areas), 576 polygons. Census division boundaries remain as outlines only, with the five GTA divisions drawn darker.

## Classing
Shared 5-class quantiles of all drawn units with a published LIM-AT rate (158 neighbourhoods + 477 CSDs). Raw quintiles were 7.6, 10.26, 12.5, 16.62; breaks are rounded to 0.5: <7.5, 7.5–10.5, 10.5–12.5, 12.5–16.5, ≥16.5%. The lowest fill is a slightly darker ColorBrewer Purples than the default lightest swatch, so low-poverty areas do not read as missing data.

*(UI update: `v2.html` now renders the `Low income` view using a continuous ColorBrewer Blues ramp from 5% to 20%+ so it stays distinct from the purple `Food bank` riding layer; `ours_data.js` still retains the 5-class quantile metadata.)*

CSDs with suppressed or unpublished LIM-AT (typically small reserves and some unorganized areas; 99 of 576) are drawn in a neutral grey “no data” style.

## Data files
- `toronto_nbhd158_poverty_census2021.csv` — 158 neighbourhoods, from City of Toronto Neighbourhood Profiles 2021.
- `ontario_csd_poverty_census2021.csv` — 577 Ontario CSDs (including Toronto, unused for fills), from Statistics Canada tables 98-10-0057-01 (household income) and 98-10-0103-01 (LIM-AT), Census 2021. Extracted from the same downloaded CSVs used by VIS P Data Guy (`/workspace/food_rescue/raw/income/98100057.csv` and `98100103.csv`).
- `ontario_cd_poverty_census2021.csv` — retained census-division table from the earlier CD-level layer; not loaded into ours_data.js.

## Sources and licences
- Statistics Canada table 98-10-0057-01 https://www150.statcan.gc.ca/t1/tbl1/en/tv.action?pid=9810005701
- Statistics Canada table 98-10-0103-01 https://www150.statcan.gc.ca/t1/tbl1/en/tv.action?pid=9810010301
- City of Toronto Neighbourhood Profiles 2021 https://open.toronto.ca/dataset/neighbourhood-profiles/ (Open Government Licence – Toronto)
- Boundaries: Statistics Canada 2021 cartographic boundary files, CSD layer `lcsd000b21s_e` via https://geo.statcan.gc.ca/geo_wa/rest/services/2021/Cartographic_boundary_files/MapServer/9 (PRUID='35', outSR=4326, maxAllowableOffset=0.005), then mapshaper visvalingam 15% keep-shapes, precision 0.0001. The official zip (`lcsd000b21a_e`) returned 403, so the REST service was used, as with the CD layer. Census division and Toronto neighbourhood boundary sources are unchanged (see geo.js meta). Statistics Canada Open Licence: https://www.statcan.gc.ca/en/reference/licence

T1FF (tax-filer) small-area data for 2023 exists (Community Data Program) but is members-only; public StatCan T1FF tables only go to CMA/CA level, so they are not used.
