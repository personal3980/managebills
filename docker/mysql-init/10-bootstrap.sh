#!/bin/bash
# Executed once on an empty volume. Only the migration account owns the schema.
set -eu
[[ "$MYSQL_DATABASE" =~ ^[a-zA-Z0-9_]+$ ]]
[[ "$WEB_PASSWORD" =~ ^[a-f0-9]{64}$ && "$BACKUP_PASSWORD" =~ ^[a-f0-9]{64}$ ]]
MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql --protocol=socket -uroot <<SQL
CREATE USER 'mb_web'@'%' IDENTIFIED BY '$WEB_PASSWORD' REQUIRE SSL;
GRANT SELECT, INSERT, UPDATE, DELETE ON \`$MYSQL_DATABASE\`.* TO 'mb_web'@'%';
CREATE USER 'mb_backup'@'%' IDENTIFIED BY '$BACKUP_PASSWORD' REQUIRE SSL;
GRANT SELECT, SHOW VIEW ON \`$MYSQL_DATABASE\`.* TO 'mb_backup'@'%';
GRANT ALL ON \`mb\_restore\_%\`.* TO 'mb_backup'@'%';
GRANT ALL ON \`test\_$MYSQL_DATABASE\`.* TO 'managebills'@'%';
SQL
touch /var/lib/mysql/.managebills-ready
