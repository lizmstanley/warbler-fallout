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
- **eBird:** the eBird Basic Dataset, used under the eBird Data Access Terms. Raw eBird data is never stored in this repository. Bring your own download. eBird data courtesy of eBird.org.
- **Migration timing:** the MOU's Seasonal Report Archive.

Not affiliated with the Cornell Lab of Ornithology.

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
