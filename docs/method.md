# Method

## eBird mornings

`warbler-fallout ebird mornings` turns an eBird Basic Dataset (EBD) download into one row per eBird location per morning. Past mornings with high warbler counts, adjusted for birder effort, are the answer key for training.

```sh
uv run warbler-fallout ebird mornings \
  --obs ebird/ebd_US-MN_relNov-2026.txt \
  --sampling ebird/ebd_US-MN_relNov-2026_sampling.txt \
  --counties US-MN-053,US-MN-123 \
  --start 2025-04-15 --end 2025-06-10 \
  --out output/mornings.csv
```

Keep downloads in the gitignored `ebird/` folder. The command creates the output folder and writes `<out>.attribution.txt` with the eBird credit. Output derived from eBird data carries the eBird Data Access Terms: credit eBird, noncommercial use only.

### Checklists kept

A checklist from the sampling event file is kept when all of these hold:

- Its county code is in `--counties`, and its date is from `--start` through `--end`.
- It is complete (`ALL SPECIES REPORTED` is 1), so a warbler not reported counts as zero.
- Its protocol is stationary (`P21`) or traveling (`P22`).
- It started before noon local time. EBD start times are already local.
- Its duration is more than 0 and at most 5 hours, and it gives a number of observers.
- A traveling checklist gives a distance of at most 5 km.

Copies of a shared group checklist (same `GROUP IDENTIFIER`) count once: the copy with the lowest sampling event ID that passes the filters.

### Measures

| Column | Meaning |
| --- | --- |
| `checklists` | Checklists kept at the location that morning |
| `birder_hours` | Sum of duration in hours times number of observers |
| `warbler_species` | Distinct wood-warbler species reported |
| `warbler_individuals` | Sum of warbler counts; an `X` (present, not counted) adds a species but no individuals |
| `warblers_per_birder_hour` | `warbler_individuals / birder_hours` |

Kept checklists with no warblers still count toward `checklists` and `birder_hours`, so a morning with effort and no warblers shows zeros.

### Warbler list

`src/warbler_fallout/data/parulidae.csv` lists the wood-warblers (Parulidae) that breed in or migrate regularly through the United States and Canada, leaving out rare vagrants, by eBird/Clements v2025 scientific names. Observations match on the species-level `SCIENTIFIC NAME`, so subspecies groups and forms count as their species, and spuhs, slashes, and hybrids do not count. v2025 splits Yellow Warbler, so both Northern Yellow Warbler (*Setophaga aestiva*) and Mangrove Yellow Warbler (*S. petechia*) are listed. Yellow-breasted Chat (Icteriidae) and Olive Warbler (Peucedramidae) are not wood-warblers.

### Column names

Column names follow the EBD metadata, as seen in the EBD-format sample files of the Cornell Lab's [auk](https://github.com/CornellLabofOrnithology/auk) package (`inst/extdata`). The command checks the header of each file and names any missing column.

## Birds aloft

`warbler-fallout radar profile` runs vol2bird on each NEXRAD Level II scan and writes its vertical profile as [VPTS CSV 1.1](https://aloftdata.eu/vpts-csv/), the format the aloft data repository uses. vol2bird separates bird echoes from rain and clutter within 35 km of the radar and estimates, for each 200 m altitude bin, how many birds are flying and their ground speed and heading.

Dokter, A. M., Liechti, F., Stark, H., Delobbe, L., Tabary, P., and Holleman, I. (2011). Bird migration flight altitudes studied by a network of operational weather radars. *Journal of the Royal Society Interface* 8(54), 30-43.

### Settings

vol2bird runs with its defaults, unchanged. Two of them are in every row, so counts can be rescaled later:

- `rcs`: radar cross-section per bird, 11 cm². `dens` is `eta / rcs`. A different cross-section for warblers rescales `dens` by the ratio.
- `sd_vvp_threshold`: 1 m/s. Bins where radial velocities vary less than this are treated as non-bird (rain or insects) and their bird quantities are set to 0.

### Columns

| Column | Meaning |
| --- | --- |
| `radar`, `datetime` | Radar ID and the scan's nominal time in UTC. |
| `height` | Bottom of the 200 m altitude bin, in m. |
| `height_reference` | `sea`: vol2bird counts heights from mean sea level. At KMPX (antenna 288 m) the 0 m bin is always empty. |
| `dens` | Birds per km³. |
| `eta` | Bird reflectivity, cm²/km³. |
| `u`, `v`, `ff`, `dd` | Ground speed east and north, speed (m/s), and the direction birds fly toward (degrees from north). |
| `w`, `sd_vvp`, `gap`, `dbz`, `dbz_all`, `n`, `n_dbz`, `n_all`, `n_dbz_all` | As defined by VPTS CSV. |
| `vcp`, `radar_latitude`, `radar_longitude`, `radar_height`, `radar_wavelength` | From the scan. |
| `source_file` | The scan's file name. |

A blank cell is no data: vol2bird had too few points in the bin to estimate the value. `NaN` is vol2bird's `undetect`: the bin was measured but the value could not be estimated. Where `gap` is `TRUE`, `u`, `v`, `w`, `ff`, and `dd` are `NaN` even when `dens` shows birds. Numbers are written at vol2bird's single precision.

### vol2bird version

The Docker image `adokter/vol2bird` is pinned by digest at vol2bird 0.5.0.9169, the newest image published. vol2bird 0.6.0 exists only as source. On a KMPX scan from 2024-05-16 04:04 UTC (the night of 2024-05-15), the 0.5.0 image gave about 150 birds/km³ at 400-800 m, flying north at 15-17 m/s.
