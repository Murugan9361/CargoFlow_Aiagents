#!/bin/bash
# Creates the 11 databases and one user per database. Runs once, on an empty data volume.
set -euo pipefail

for name in core research ads outreach whatsapp calling qualifier handoff nurture closing analytics; do
  var="CF_${name^^}_DB_PASSWORD"
  password="${!var:?$var is not set}"
  db="cargoflow_${name}"
  # "_" is a wildcard in the database part of a GRANT, so it has to be escaped.
  grant_db="cargoflow\\_${name}"
  MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot <<SQL
CREATE DATABASE IF NOT EXISTS \`${db}\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS 'cf_${name}'@'%' IDENTIFIED BY '${password}';
GRANT ALL PRIVILEGES ON \`${grant_db}\`.* TO 'cf_${name}'@'%';
SQL
  echo "created ${db} for cf_${name}"
done
