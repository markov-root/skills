# Map data

`countries-110m.json` is derived from **Natural Earth**, "Admin 0 - Countries", 1:110 million
scale (https://www.naturalearthdata.com/, GitHub mirror `nvkelso/natural-earth-vector`).

Natural Earth is in the **public domain**: "All versions of Natural Earth raster + vector map data
found on this website are in the public domain. You may use the maps in any manner, including
modifying the content and design, electronically, in printed form or as a part of a mobile
application. No permission is needed" (Natural Earth terms of use). Attribution is not required;
this file records the source for provenance.

Changes made: Antarctica dropped; per country only `iso` (ISO_A3_EH, else ADM0_A3 where the ISO
code is -99, e.g. France, Norway), `name`, `continent` and the rings, rounded to 0.1 degree.
Regenerate with `dev/tools/gen_map_data.py`. The map's borders are Natural Earth's, drawn at a
scale where disputed boundaries are generalised; the library takes no position on them.
