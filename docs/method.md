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

## Radar nights

`warbler-fallout radar nights` reduces a radar's VPTS CSV profiles to one row per night, so nights can be ranked and lined up with weather and morning bird counts.

```sh
uv run warbler-fallout radar nights --profiles output/profiles.csv --site KMPX \
  --start 2024-05-10 --end 2024-05-20 --out output/nights.csv
```

A night runs from local sunset to the next local sunrise at the radar, the same window `radar fetch` downloads, and is named by the date of the sunset. Profiles from other radars, and profiles taken in daylight, are ignored. Where two scan files give a profile at one time, as when the archive held a scan as both `_V06` and `_V06.gz`, only the profile from the first file by name counts. A profile that repeats an altitude bin, as when two profile files are joined, stops the command. Every night in the range gets a row, even one with no profiles.

### Integration

The quantities follow `integrate_profile` in bioRad 0.13.0 with its defaults: no altitude limits (`alt_min = 0`, `alt_max = Inf`), so every bin counts, and no migration direction (`alpha = NA`), so traffic counts birds flying any way.

Dokter, A. M., et al. (2019). bioRad: biological analysis and visualization of weather radar data. *Ecography* 42, 852-860. https://doi.org/10.1111/ecog.04028. Function reference: https://adriaandokter.com/bioRad/reference/integrate_profile.html

For each profile, with bins *i* of width Δh (km, 0.2 for vol2bird), density `dens` (birds/km³), and ground speed `ff` (m/s):

- Vertically integrated density, birds/km²: vid = Σ densᵢ · Δh.
- Migration traffic rate, birds per km of front per hour: mtr = 3.6 · Σ densᵢ · ffᵢ · Δh. The 3.6 turns m/s into km/h.

Blank and `NaN` cells add nothing, as with bioRad's `na.rm = TRUE`. A bin with birds but `NaN` speed (vol2bird's `gap`) counts toward vid but not mtr.

Each profile stands for half the time to the profile before it plus half the time to the one after (the first and last stand for half a gap). A gap of an hour or more (bioRad's `interval_max`, 3600 s) counts as the mean of the shorter gaps that night. This follows bioRad's documentation. bioRad's code instead caps every profile's time at that mean, which undercounts a night that mixes 5- and 10-minute scans.

### Columns

| Column | Meaning |
| --- | --- |
| `radar`, `night` | Radar ID and the local date of the sunset. |
| `night_start`, `night_end` | Sunset and sunrise, UTC. |
| `scans` | Profiles in the night. |
| `expected_scans` | Night length divided by the median time between profiles. Blank with fewer than two profiles. |
| `migration_traffic` | Birds per km of front crossing during the night: Σ mtr · hours each profile stands for. Blank with no profiles. |
| `peak_density`, `peak_time` | The highest vid (birds/km²) and the time of its profile. |
| `direction` | Direction birds fly toward, degrees from north, from the mean east and north ground speeds. |
| `ground_speed` | Mean ground speed, m/s. |
| `flight_height` | Mean flight height, m above sea level, at the middle of each bin. |
| `rain_scans` | Profiles that look rain-dominated. |
| `gap_flag`, `rain_flag` | `TRUE` for a night to treat with care. See below. |

Means are weighted by densᵢ · Δh, as bioRad weights its per-profile `u`, `v`, `ff`, and `height`, times the hours each profile stands for. bioRad defines no nightly mean; the time weight matches how traffic is summed. `direction` comes from the mean of `u` and `v`, so it is the heading of the night's net flow. `ground_speed` is the mean of `ff`, which is larger than the speed of the net flow when birds at different heights fly different ways.

### Flags

Flagged nights stay in the output.

- `gap_flag`: fewer than 60% of the expected profiles are present, or the night has fewer than two. The 60% is an assumption, not a published threshold. Expected profiles come from the night's own median interval, so the flag catches blocks of missing scans; losses spread evenly through the night stretch the median and can pass.
- `rain_flag`: more than 25% of the night's profiles are rain-dominated. The 25% is an assumption.

A profile is rain-dominated when, over its bins with a total reflectivity (`dbz_all`):

- total reflectivity is at least 10 dB above bird reflectivity (`dbz`), summed as linear Z, so birds make up under 10% of the echo; and
- the mean total reflectivity is at least 7 dBZ, about 0.1 mm/h of rain by Marshall and Palmer's Z = 200 R^1.6. Weak clear-air echo with no birds does not count as rain.

Neither bioRad nor vol2bird publishes a rain threshold for profiles; vol2bird removes rain within each scan using correlation coefficient (`RHOHVMIN = 0.95`) and radial velocity spread (`STDEV_BIRD = 2.0`) before profiling, so rain left in `dbz_all` but not `dbz` is rain it set aside. Both numbers above are assumptions.

Marshall, J. S., and Palmer, W. McK. (1948). The distribution of raindrops with size. *Journal of Meteorology* 5(4), 165-166.
