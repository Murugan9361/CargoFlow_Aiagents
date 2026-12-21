# Local map data for the Research Agent

The Research Agent searches its own copy of OpenStreetMap, held in MySQL, so a search does not depend on
public map servers. It costs nothing and needs no account.

## Load or refresh the data

From the project folder, with the services running:

```sh
sh scripts/import_osm.sh                      # all of India (about 1.7 GB to download)
sh scripts/import_osm.sh india/southern-zone  # South India only (about 560 MB)
sh scripts/import_osm.sh india --keep         # add to what is loaded, deleting nothing
```

The download is kept in `~/.cargoflow-data/osm/`, outside the project. An existing file is reused: delete
it first to fetch newer data. An import replaces the previous copy; only the `osm_` tables are touched.
Until a copy has been imported, the agent uses the public OpenStreetMap servers as before.

## What it can and cannot tell you

- Only what volunteers have mapped. Many organisations are missing, and many have no website or phone.
- A result is a map listing, **not independently verified**, unless its own website confirms it.
- Some kinds (logistics, IT, manufacturing, real estate, wholesale) are rarely tagged, so businesses are
  also matched by words in their name. Such a match says so in its evidence.

## Licence

Map data © OpenStreetMap contributors, [ODbL](https://www.openstreetmap.org/copyright). Keep that credit
wherever the results are shown or shared. Extracts are from [Geofabrik](https://download.geofabrik.de).
