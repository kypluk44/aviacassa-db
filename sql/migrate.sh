#!/bin/sh
set -eu
cd /sql
psql -X -v ON_ERROR_STOP=1 <<'SQL'
SELECT pg_advisory_lock(610270);
CREATE TABLE IF NOT EXISTS schema_versions(version int PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now());
SELECT NOT EXISTS(SELECT FROM schema_versions WHERE version=1) AS needs_v1 \gset
\if :needs_v1
BEGIN;
\i schema.sql
\i seed.sql
INSERT INTO schema_versions(version) VALUES(1);
COMMIT;
\endif
SELECT NOT EXISTS(SELECT FROM schema_versions WHERE version=2) AS needs_v2 \gset
\if :needs_v2
\i migration.sql
\endif
SELECT NOT EXISTS(SELECT FROM schema_versions WHERE version=3) AS needs_v3 \gset
\if :needs_v3
BEGIN;
\i service.sql
INSERT INTO schema_versions(version) VALUES(3);
COMMIT;
\endif
SELECT NOT EXISTS(SELECT FROM schema_versions WHERE version=4) AS needs_v4 \gset
\if :needs_v4
BEGIN;
\i booking-flight.sql
INSERT INTO schema_versions(version) VALUES(4);
COMMIT;
\endif
SELECT NOT EXISTS(SELECT FROM schema_versions WHERE version=5) AS needs_v5 \gset
\if :needs_v5
BEGIN;
\i catalogs.sql
INSERT INTO schema_versions(version) VALUES(5);
COMMIT;
\endif
SELECT NOT EXISTS(SELECT FROM schema_versions WHERE version=6) AS needs_v6 \gset
\if :needs_v6
BEGIN;
\i flight-cancellation.sql
INSERT INTO schema_versions(version) VALUES(6);
COMMIT;
\endif
\getenv app_password APP_DB_PASSWORD
SELECT format('CREATE ROLE avia_app LOGIN PASSWORD %L', :'app_password')
 WHERE NOT EXISTS(SELECT FROM pg_roles WHERE rolname='avia_app') \gexec
ALTER ROLE avia_app PASSWORD :'app_password';
\i grants.sql
SELECT pg_advisory_unlock(610270);
SQL
