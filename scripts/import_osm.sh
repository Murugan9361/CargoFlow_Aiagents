#!/bin/sh
# Downloads OpenStreetMap data and loads it into the Research Agent's database. Free, no account.
# Safe to run again to refresh the data: only the three osm_ tables are replaced.
# Data (c) OpenStreetMap contributors, ODbL. Extracts by https://download.geofabrik.de
#   sh scripts/import_osm.sh                      # all of India
#   sh scripts/import_osm.sh india/southern-zone  # one zone
#   sh scripts/import_osm.sh india --keep         # add to what is there, deleting nothing
set -eu
region="${1:-india}"
data="${OSM_DATA_DIR:-$HOME/.cargoflow-data/osm}"
root=$(cd "$(dirname "$0")/.." && pwd)
file="$(basename "$region")-latest.osm.pbf"
mkdir -p "$data"
if [ ! -f "$data/$file" ]; then
    curl -fL --retry 5 -C - -o "$data/$file.part" "https://download.geofabrik.de/asia/$region-latest.osm.pbf"
    mv "$data/$file.part" "$data/$file"
fi
OSM_DATA_DIR="$data" docker compose -f "$root/infra/docker-compose.yml" --profile tools build osm-import
OSM_DATA_DIR="$data" docker compose -f "$root/infra/docker-compose.yml" --profile tools run --rm --no-deps \
    osm-import sh /srv/app/app/osm_import.sh "$file" "$(basename "$region")" ${2:-}
