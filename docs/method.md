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
