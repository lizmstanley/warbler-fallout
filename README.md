# Warbler Fallout Forecast

**Will tonight's migrants come down in the Twin Cities tomorrow morning, where, and which warblers?**

A fallout happens when night-migrating birds are forced down in large numbers, often by rain or a wind shift before dawn. Warbler Fallout Forecast aims to give, the day before:

- the chance of a warbler fallout in the Minneapolis-St. Paul area,
- the parks and habitat patches where birds are most likely to land, eBird hotspots or not,
- the likelihood of each warbler species at each spot.

It combines NEXRAD weather radar, weather forecasts, eBird checklists, migration timing, and habitat mapping.

**Status:** early work. The radar pipeline comes first.

## Data

- **Weather radar:** NOAA NEXRAD Level II, from the NOAA open data program on AWS.
- **Overnight weather:** routine hourly reports (ASOS) from Minneapolis-St. Paul airport (`MSP`), from the [Iowa Environmental Mesonet](https://mesonet.agron.iastate.edu/) (IEM) at Iowa State University. Weather data courtesy of the Iowa Environmental Mesonet, Iowa State University.
- **eBird:** the eBird Basic Dataset, used under the eBird Data Access Terms. Raw eBird data is never stored in this repository. Bring your own download. eBird data courtesy of eBird.org.
- **Migration timing:** the MOU's Seasonal Report Archive.

Not affiliated with the Cornell Lab of Ornithology.

NEXRAD Level II data courtesy of NOAA's National Centers for Environmental Information, through the NOAA Open Data Dissemination program. Products built from it here are modified data, not original NOAA data.

## Radar scans

Save every scan a radar recorded from local sunset to the next local sunrise, for each night in a date range:

```sh
uv run warbler-fallout radar fetch --site KMPX --start 2024-05-10 --end 2024-05-20
```

- `--site`: one of KMPX (Twin Cities), KFSD (Sioux Falls), KDMX (Des Moines), KARX (La Crosse).
- `--start`, `--end`: the first and last night, by the local date of the sunset.
- `--data-dir`: where to save scans. Default `data/nexrad`. Files land in `<SITE>/<YYYY>/<MM>/<DD>/` by the scan's UTC date, as in the archive.

Scans come from the public `unidata-nexrad-level2` bucket on AWS over HTTPS; no AWS account is needed. A night holds about 70 to 120 scans of 2 to 8 MB each. Where the archive holds one scan twice, as `_V06` and `_V06.gz`, only the first by name is saved. Running the command again skips scans already saved. A scan that fails three times is reported, the rest of the night continues, and the command exits with status 1. If a day's file listing still fails after three tries, the command stops, reports the nights so far, and exits with status 1.

## Birds aloft

Turn saved scans into vertical profiles of birds aloft: density, speed, and direction in 200 m altitude bins up to 5000 m.

```sh
uv run warbler-fallout radar profile data/nexrad/KMPX/2024/05/16 --out output/profiles.csv
```

- Arguments: scan files, used as given, or folders, searched for volume scans (`_MDM` metadata files are skipped).
- `--out`: a [VPTS CSV 1.1](https://aloftdata.eu/vpts-csv/) file, one row per scan and altitude bin. New rows are appended. A scan whose file name is already in the file is skipped, so rerunning a night adds only new scans.

Needs Docker and nothing else. The command runs [vol2bird](https://github.com/adokter/vol2bird) (Dokter et al. 2011, MIT license) from the `adokter/vol2bird` image, pinned by digest (vol2bird 0.5.0), with its default settings. The first run pulls the image. One container runs per folder of scans, with no network. A scan vol2bird cannot profile, or whose profile cannot be read as rows, is reported, the rest continue, and the command exits with status 1. See [docs/method.md](docs/method.md#birds-aloft) for the columns.

## Radar nights

Reduce a radar's profiles to one row per night: birds crossing, the peak, heading, speed, and height.

```sh
uv run warbler-fallout radar nights --profiles output/profiles.csv --site KMPX \
  --start 2024-05-10 --end 2024-05-20 --out output/nights.csv
```

- `--profiles`: a VPTS CSV file from `radar profile`. Rows for other radars are ignored.
- `--site`, `--start`, `--end`: as for `radar fetch`.
- `--out`: the CSV file to write, replaced if it exists.

Every night in the range gets a row. A night with too few profiles or mostly rain is flagged in `gap_flag` or `rain_flag`, not dropped. See [docs/method.md](docs/method.md#radar-nights) for the formulas, columns, and thresholds.

## Radar backfill

Fetch, profile, and summarize every night of the migration seasons in one command:

```sh
uv run warbler-fallout radar backfill --years 2022 2023 2024
```

- `--sites`: radars to run. Default all four: KMPX, KFSD, KDMX, KARX.
- `--years`: years to run. Required.
- `--season`: `spring` (April 15 to June 10), `fall` (August 10 to October 15), or `both`. Default `both`.
- `--workers`: nights run at once. Default 2.
- `--keep-scans`: keep raw scans. By default a night's scans are deleted once the night is done.
- `--data-dir`: where scans go while a night runs. Default `data/nexrad`.
- `--out-dir`: where results go. Default `output/radar`.

Each radar-night runs `radar fetch`, `radar profile`, and `radar nights` for that one night. Under `--out-dir`, each radar gets:

- `<SITE>/profiles/<night>.csv`: the night's VPTS CSV profiles.
- `<SITE>/done/<night>.csv`: the night's summary row. Its presence marks the night done.
- `<SITE>/nights.csv`: every done night of the radar, one row each, rebuilt at the end of each run.

Stop the command at any time with Ctrl-C or SIGTERM and run it again. The first stop starts no new night, lets the nights in progress finish and get done markers, writes the table and run log, and exits with status 130 (SIGINT) or 143 (SIGTERM). A second stop removes the vol2bird containers, writes the run log, and exits at once; a night cut off this way gets no done marker and keeps its downloaded scans. Either way no vol2bird container outlives the command, and the next run skips done nights and runs the rest. A night that fails (a scan that will not download, a listing that fails, Docker trouble) gets no done marker and runs again next time; its scans stay on disk. A night with gaps, mostly rain, or more than 10% of its scans with no profile is done but flagged. A few scans with no profile, often truncated archive files, do not flag a night. A run stopped at once, or by an unexpected error, writes its run log but no table; the next run writes the table.

Each run writes `backfill-<UTC start>.log` to `--out-dir`: how many nights were done, flagged, already done, and failed, how many were not run if the run stopped early, then one line per flagged or failed night with the reason, then a `note` line for each night with scans with no profile at or under 10%, giving the count. The command exits with status 1 if any night failed. If nights are pending and Docker is not available, it exits with status 2 before any night runs and writes no log.

Nights that have not ended at least a day ago are left out, so the archive holds all their scans before a night is marked done.

Each worker holds one night's scans on disk while the night runs. Two May nights at KMPX had 68 and 107 scans, 1.6 GB together, and took 11 minutes with 2 workers.

## Overnight weather

```sh
uv run warbler-fallout weather nights --start 2024-05-01 --end 2024-05-31 --out weather_nights.csv
```

Writes one row per night. A night runs from sunset to sunrise in America/Chicago and is named by the date it begins. Sun times come from the NOAA sunrise equation for the airport, within a minute or two.

| Column | Meaning |
| --- | --- |
| `night` | The date the night begins. |
| `sunset`, `sunrise` | Local times that bound the night. |
| `wind_dusk_ms`, `wind_dusk_deg` | Wind speed (m/s) and the direction it blows from (degrees) in the report nearest sunset. |
| `wind_midnight_ms`, `wind_midnight_deg` | The same, nearest local midnight. |
| `wind_predawn_ms`, `wind_predawn_deg` | The same, nearest an hour before sunrise. |
| `north_shift` | `true` when a wind from 300 to 060 degrees follows, later that night, a wind from 120 to 240 degrees, both at least 3 m/s. |
| `rain_mm`, `rain_hours` | Precipitation in the hourly reports from sunset to sunrise, and the reports with any, a trace included. Each report covers the hour before it. |
| `rain_2_6am_mm` | Precipitation in the reports from 2 to 6 AM local. |
| `temp_drop_c` | Temperature at dusk less temperature at dawn (°C). |
| `pressure_change_hpa` | Altimeter setting at dawn less that at dusk (hPa); positive is rising. |
| `ceiling_dawn_m` | The lowest broken, overcast, or obscured layer at dawn (m). |

A blank cell is unknown: no report within 40 minutes of the time, or a report without that value. Precipitation is blank when an hourly report in its span is missing or lacks a reading. `north_shift` is blank when an overnight report is missing and the reports present show no shift. A calm wind has no direction. `ceiling_dawn_m` is also blank when the dawn report has no ceiling layer.

The command makes one IEM request per calendar month, two seconds apart, and retries when IEM answers 429 or 503. Downloads are kept in `data/iem/` (gitignored). A month that ended less than three days ago is downloaded fresh each run, because IEM is still filling it in. A download that does not parse stops the run and names its URL; delete its file in `data/iem/` and rerun.

## Synthetic eBird input

```sh
uv run warbler-fallout ebird synth --sightings sightings.csv --out-dir data/synthetic --seed 0
```

Builds EBD-format files, `synthetic_ebd_obs.txt` and `synthetic_ebd_sampling.txt`, from a sighting list that has no effort data, so `ebird mornings` can run at full scale without an EBD download. The CSV needs the columns `observer_key`, `location_key`, `county_code`, `observation_date`, `common_name`, `scientific_name`, and `count`. An empty `count` means present with no count. Each observer, location, county, and date makes one checklist. Its IDs are hashes of those keys, so observer keys stay out of the files. Use opaque tokens as observer keys, never names or initials: a hash of a short name can be guessed back. The command also writes `synthetic_ebd.attribution.txt`, crediting eBird, because the sightings may come from eBird.

The effort on each checklist is invented: a start before noon, a stationary or traveling protocol, up to 300 minutes and 5 km, one observer. The same input and seed give the same files. Use the output for pipeline tests only: its per-birder-hour rates mean nothing.

## Development

```sh
uv sync
uv run ruff format --check
uv run ruff check
uv run mypy
uv run pytest
```

## Method

See [docs/design.md](docs/design.md) for the design and [docs/method.md](docs/method.md) for the formulas.

## License

Code: [PolyForm Noncommercial 1.0.0](LICENSE.md). Docs, figures, and data products: [CC BY-NC 4.0](LICENSE-CC-BY-NC.txt).
