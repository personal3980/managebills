#!/bin/bash
# Run by the official MySQL entrypoint only when /var/lib/mysql is empty.
# Keep the completion flag in that volume so a failed import cannot pass health checks.
set -eu

run_sql() {
    MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql --protocol=socket -u root "$MYSQL_DATABASE"
}

if [ ! -r /seed ] || [ ! -x /seed ]; then
    echo "The MySQL user cannot read the seed directory." >&2
    exit 1
fi

if [ -e /seed/initial.sql ]; then
    echo "Importing the ManageBills snapshot once."
    test -s /seed/initial.sql || { echo "Empty seed file" >&2; exit 1; }
    run_sql < /seed/initial.sql
    # Embeddings belong to a separate, initially empty Chroma volume.
    run_sql <<'SQL'
UPDATE ledger_bill SET indexed = '';
UPDATE ledger_passage SET indexed = '';
SQL
fi

# Scope privileges for the existing backup verifier and Django's test database.
run_sql <<'SQL'
GRANT ALL ON `mb\_restore\_%`.* TO 'managebills'@'%';
GRANT ALL ON `test\_managebills`.* TO 'managebills'@'%';
SQL
touch /var/lib/mysql/.managebills-ready
