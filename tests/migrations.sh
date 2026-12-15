#!/bin/sh
set -eu
# Run only inside test.sh's disposable Compose project.
docker compose run --rm --no-deps -T migrate sh -se <<'CONTAINER'
cd /sql
export PGDATABASE=avia_upgrade_test
createdb "$PGDATABASE"
trap 'dropdb "$PGDATABASE"' EXIT
psql -Xq -v ON_ERROR_STOP=1 <<'SQL'
CREATE TABLE schema_versions(version int PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now());
\i schema.sql
\i seed.sql
\i migration.sql
\i service.sql
\i booking-flight.sql
\i catalogs.sql
INSERT INTO schema_versions(version) VALUES(1),(3),(4),(5);
SELECT fn_create_booking(61,1,'[{"seat_id":1,"passenger_id":1}]') AS bid \gset
SELECT fn_demo_payment(:bid,1,gen_random_uuid(),'completed');
CREATE TABLE prior_payment AS
  SELECT b.booking_id, t.ticket_id, p.payment_id, p.amount, b.status
  FROM bookings b JOIN tickets t USING(booking_id) JOIN payments p USING(booking_id)
  WHERE b.booking_id=:bid AND b.status='confirmed';
SQL
sh /sql/migrate.sh >/dev/null
psql -Xq -v ON_ERROR_STOP=1 <<'SQL'
DO $$
BEGIN
 IF (SELECT count(*) FROM prior_payment) <> 1 OR EXISTS (
   SELECT * FROM prior_payment EXCEPT
   SELECT b.booking_id,t.ticket_id,p.payment_id,p.amount,b.status
   FROM bookings b JOIN tickets t USING(booking_id) JOIN payments p USING(booking_id)
 ) THEN RAISE EXCEPTION 'Payment changed during upgrade'; END IF;
 BEGIN
   UPDATE flights SET status='cancelled' WHERE flight_id=61;
   RAISE EXCEPTION 'Cancellation accepted with a paid ticket';
 EXCEPTION WHEN check_violation THEN
   IF SQLERRM <> 'Сначала отмените активные бронирования рейса' THEN RAISE; END IF;
 END;
 PERFORM fn_cancel_booking((SELECT booking_id FROM prior_payment),1);
 UPDATE flights SET status='cancelled' WHERE flight_id=61;
 IF NOT EXISTS (SELECT 1 FROM prior_payment p JOIN refunds r USING(payment_id)
                WHERE r.status='succeeded' AND r.amount=p.amount) THEN
   RAISE EXCEPTION 'Missing refund after upgrade';
 END IF;
END $$;
SQL
echo 'PASS migration_v5_to_v6'
snapshot() {
    psql -XAtq -v ON_ERROR_STOP=1 -c "
      SELECT array_agg(version ORDER BY version),max(applied_at),
             (SELECT count(*) FROM bookings),(SELECT count(*) FROM payments),
             (SELECT count(*) FROM refunds),(SELECT count(*) FROM audit_log)
      FROM schema_versions;"
}
before=$(snapshot)
sh /sql/migrate.sh >/dev/null
after=$(snapshot)
test "$before" = "$after"
echo 'PASS migration_replay_preserves_versions_and_counts'
CONTAINER
