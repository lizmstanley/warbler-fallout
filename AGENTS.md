# warbler-fallout

Python pipeline that forecasts warbler fallouts in the Minneapolis-St. Paul area: the chance of a fallout on a date, which spots birds will land in, and which species. Inputs: NEXRAD weather radar, weather, eBird checklists, migration timing, and habitat. See `README.md`.

## Commands

| Command | Purpose / notes |
| --- | --- |
| `uv run ruff format --check` | Check formatting |
| `uv run ruff check` | Lint |
| `uv run mypy` | Strict typecheck on `src/` and `tests/` |
| `uv run pytest` | Test suite |

## Layout

- `src/warbler_fallout/`: package source (`cli.py`).
- `tests/`: pytest suite (`test_*.py`).
- Gitignored local data and outputs: `data/`, `ebird/`, `output/`, `.cache/`, `.env`.

## Rules and invariants

- eBird data: follow the eBird Data Access Terms. Never commit or publish raw eBird data. Keep downloads in gitignored `ebird/`. Credit eBird on derived output. Derived data passed on carries the same terms. Noncommercial use only.
- Never commit an eBird API key. Keep `EBIRD_API_KEY` in gitignored `.env` or the environment; never log or cache it.
- Minnesota Ornithologists' Union sources: cite them as "the MOU's Seasonal Report Archive" or "the MOU's published species index". Never publish observer names or initials. MOU records that came from eBird are eBird data.
- Tests must run from a fresh clone with no private data: use small synthetic fixtures.
- Licenses: code PolyForm Noncommercial 1.0.0 (`LICENSE.md`); docs, figures, and data products CC BY-NC 4.0 (`LICENSE-CC-BY-NC.txt`).

## CI

`.github/workflows/ci.yml` runs `ruff format --check`, `ruff check`, `mypy`, and `pytest`.
