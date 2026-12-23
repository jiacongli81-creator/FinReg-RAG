#!/bin/sh
set -eu
export MYSQL_PWD="${MYSQL_ROOT_PASSWORD:?MYSQL_ROOT_PASSWORD is required}"
mysql --host=mysql --user=root --batch --skip-column-names <<SQL
CREATE DATABASE IF NOT EXISTS finreg_auth CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
GRANT ALL PRIVILEGES ON finreg_auth.* TO '${MYSQL_USER}'@'%';
SQL
