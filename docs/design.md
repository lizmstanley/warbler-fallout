# Warbler Fallout Forecast: design

## Context

A fallout happens when night-migrating birds come down in large numbers, usually because rain or a wind shift reaches them before dawn.

I want to know the day before. For a given date, the forecast should give:

- the chance of a warbler fallout in the Minneapolis-St. Paul area,
- which parks and habitat patches birds are most likely to land in, whether or not they are eBird hotspots,
- the likelihood of each warbler species at each of those spots.

The use is simple: a birder picks where to go, and when.

Most of the pieces exist as public data. Weather radar sees birds in the air every night. Weather records and forecasts say what happened to them on the way. eBird checklists say what birders found the next morning. Habitat maps say where tired birds look for cover. This project puts them together for one metro area, down to a single park.

## Premises

1. Weather radar measures how many birds are migrating overnight, which way, and how high. NEXRAD Level II data is public, and vol2bird turns it into bird density by altitude.
2. Whether those birds come down depends mostly on overnight weather: rain, a wind shift to the north, a cold front, low cloud near dawn.
3. Where they come down depends on habitat. Migrants concentrate in green patches surrounded by city, along rivers and lake shores, and on wooded edges next to open ground or water.
4. Past mornings are the answer key. eBird checklists with effort data (time, distance, number of observers, and whether every species was reported) show which mornings were big and which were not.
5. Which species turn up depends on the date. Each warbler has its own passage window, and the window shifts year to year with the season.

## How it works

The forecast has three layers. Each one answers a different question and has its own inputs and its own test.

### 1. Will birds come down tonight?

The output is a percent chance for the metro on a date.

- **Birds aloft:** nightly migration traffic, peak density, heading, speed, and flight height from the Chanhassen radar (KMPX) and the radars to its south: Sioux Falls (KFSD), Des Moines (KDMX), and La Crosse (KARX). The southern radars show what is headed this way. Built: #1 through #4.
- **Overnight weather:** wind at dusk, midnight, and before dawn, whether the wind turned north overnight, rain and rain between 2 and 6 AM, temperature drop, pressure change, and ceiling at dawn, from the MSP airport station. Built: #5.
- **Date in season.**
- **Model:** logistic regression trained on past nights, with past eBird mornings as the outcome. Planned.

For a forecast, the weather comes from NWS or GFS forecasts. Radar can't see tomorrow night, so birds aloft has to be forecast from weather too, either by a small model trained on the radar history or by checking the BirdCast forecast map by eye. Planned.

### 2. Where will they land?

The output is a score for any spot: a park, a habitat patch, or an eBird hotspot.

- **Spot features:** tree cover, understory, water, and edges from my microhabitat mapping, plus patch size, how isolated the patch is from other green space, and distance to the Mississippi or Minnesota River.
- **Training:** hotspots with long checklist histories. The model learns which features made a spot pay off on big mornings.
- **Conditions:** where birds land likely depends on the night. A rain landing puts birds on the first cover they reach. A clear dawn with a north wind may spread them along the river corridors. The score should be allowed to change with the night's setup.

This layer carries the most risk, because it has to work at places with no eBird history. See Validation.

### 3. Which species?

The output is a ranked list per spot, each species with a likelihood.

- **Timing:** eBird weekly frequency for the region, and arrival and peak dates from the MOU's Seasonal Report Archive. Is the species passing through yet, and is it near its peak?
- **Weather response:** species may differ in which nights they move on. This can be trained per species from past mornings.
- **Habitat preference:** ground and understory species (Ovenbird, the waterthrushes, Mourning Warbler), canopy species (Tennessee, Cape May, Blackburnian), and water-edge species (Northern Waterthrush, Prothonotary Warbler) get matched to the microhabitat layers.

### The live check at dawn

Once the morning starts, recent eBird reports near the top spots can move the forecast up or down. This doesn't make it a prediction anymore. It's a check that a predicted fallout is happening. Planned.

### Pipeline

What exists today, as commands in this repo:

```
radar fetch     NEXRAD Level II scans for a site and night        #1
radar profile   vol2bird vertical profiles, as VPTS CSV           #2
radar nights    one row per radar per night, with flags           #3
radar backfill  all of the above for whole seasons, resumable     #4
weather nights  overnight MSP weather, one row per night          #5
ebird mornings  warblers per birder-hour per spot and morning     #6
ebird synth     synthetic EBD files with invented effort, tests   #22
```

The formulas, thresholds, and their sources are in [method.md](method.md).

## Why effort data matters

The outcome the model learns from is "this was a big morning at this spot." Raw counts can't say that, because raw counts mostly track how many people went birding.

- A sunny Saturday in May has far more birders out than a rainy Tuesday. Raw counts make the Saturday look bigger even when the Tuesday was the fallout.
- Fallouts often happen in bad weather, which is exactly when fewer people go out.
- Once a fallout gets posted, more birders show up, so the counts reflect the crowd as much as the birds.
- A complete checklist with no warblers says something. A list of sightings can't tell "not seen" from "not reported."

So the eBird loader keeps only complete checklists with stationary or traveling protocols, caps duration and distance, fills in zero for warblers not reported, and measures warblers per birder-hour. Even so, the outcome is defined against what is normal for that spot and that week of the season.

## Rejected options

- **BirdCast forecast maps and AeroEco Lights Out forecasts as model inputs.** Neither offers an API or a download. Both forecast birds in flight; neither forecasts birds on the ground (BirdCast says so on its forecast page). They're useful as a visual check.
- **eBird morning reports as a forecast input.** They report a fallout in progress. They're used as training outcomes for past nights and as the live check at dawn.
- **The eBird API for history.** It isn't built for pulling years of checklists with effort data. The eBird Basic Dataset is.
- **bioRad or vol2birdR in R.** Adds R to a Python project. vol2bird runs in Docker, pinned by digest.
- **Writing our own bird-profile algorithm.** vol2bird is the published, tested method.

## Validation

- **Layer 1:** hold out whole seasons. A forecast of 35% should come true about 35% of the time, checked across the held-out nights.
- **Layer 2:** hold out whole hotspots. If spot scores don't hold up at hotspots the model never saw, unlisted spots get shown as a habitat match without a percent.
- **Independent check:** the MOU's Seasonal Report Archive describes notable fallouts with dates and places. Those make test cases that don't come from eBird, including years before eBird was in wide use.
- **Negative results get published.** If radar and weather explain few of the big mornings, that's a result too.

## Data and terms

- **eBird:** used under the eBird Data Access Terms. Noncommercial only. Raw eBird data is never committed or published. Derived output credits eBird and carries the same terms. Published products go to eBird as the terms ask. Each user brings their own eBird Basic Dataset download, and the tests use synthetic data.
- **NEXRAD:** NOAA open data, credited in the README. Profiles are derived data and aren't presented as original NOAA data.
- **Weather:** Iowa Environmental Mesonet ASOS observations, credited in the README.
- **MOU:** the Seasonal Report Archive and published species index, credited where used. No observer names or initials in anything published.
- **Licenses:** code under PolyForm Noncommercial 1.0.0, docs and data products under CC BY-NC 4.0.

## Costs and limits

- **Radar volume:** a KMPX scan is about 5.5 MB, and the two test nights had 68 and 107 scans. Two nights took 11 minutes on 2 workers, with about 1.6 GB of scans on disk at peak and under 1 MB kept after. The full KMPX spring 2024 run, 57 nights, took 4 hours on 2 workers, so one year of both seasons for four radars works out to about 35 hours.
- **Rain:** the nightly summary flags rain rather than dropping the night. On May 15, 2024, 35 of 107 KMPX scans were mostly rain. Rain nights are exactly the nights that matter here, so they stay in.
- **Bird size:** vol2bird assumes 11 cm² of radar cross-section per bird by default. Warblers are smaller, so absolute counts run low on warbler nights. The setting is recorded in every row, so counts can be rescaled.
- **Sample size:** roughly 15 years of usable eBird springs and falls (an estimate until the data arrives), with a few dozen key nights each. True fallouts are rare here. If there are too few, the target becomes "big day" in place of "fallout."
- **Checklist bias:** weekends, holidays, and posted reports all pull birders out. Effort adjustment helps, and day of week can go in the model.

## Open questions

- Should the forecast for birds aloft come from our own model trained on the radar history, or is reading BirdCast's map by eye enough?
- What counts as a fallout: above the 90th percentile of warblers per birder-hour for that spot and week, or something looser?
- Do spot scores hold up at places with no eBird history, or does that layer show habitat match only?
- How does a public tool do the dawn check? The eBird API terms don't allow sharing a key, so each user may need their own.
- Is KMPX alone enough, or do the southern radars add skill? The backfill will answer this.
- How far back should the radar history go? At about 35 hours per year for four radars, the answer depends on how many years of eBird data turn out to be usable.
