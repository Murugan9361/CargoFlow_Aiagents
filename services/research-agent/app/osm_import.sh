#!/bin/sh
# Inside the osm-import container: keep what we search, then stream it into MySQL.
set -eu
file="/data/$1"
kept=/tmp/kept.osm.pbf
day=$(osmium fileinfo -g header.option.osmosis_replication_timestamp "$file" | cut -c1-10)
[ -n "$day" ] || day=$(date -r "$file" +%F)
osmium tags-filter "$file" \
    nwr/amenity nwr/shop nwr/office nwr/tourism nwr/healthcare nwr/craft nwr/industrial nwr/leisure \
    nwr/man_made=works nwr/building=industrial,warehouse,commercial,office nwr/landuse=industrial,commercial \
    nwr/place=city,town,suburb,quarter,neighbourhood,village,locality nwr/aeroway=aerodrome nwr/railway=station \
    -o "$kept" --overwrite
osmium export "$kept" -f geojsonseq --add-unique-id=type_id | python -m app.osm_import "$2" "$day" ${3:-}
