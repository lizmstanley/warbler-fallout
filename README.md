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

## Development

```sh
uv sync
uv run ruff format --check
uv run ruff check
uv run mypy
uv run pytest
```

## Method

See [docs/method.md](docs/method.md).

## License

Code: [PolyForm Noncommercial 1.0.0](LICENSE.md). Docs, figures, and data products: [CC BY-NC 4.0](LICENSE-CC-BY-NC.txt).
