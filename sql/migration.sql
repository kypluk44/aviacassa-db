BEGIN;
CREATE TABLE booking_confirmations(
  booking_id int PRIMARY KEY REFERENCES bookings,
  payment_id int UNIQUE NOT NULL,
  confirmed_at timestamptz NOT NULL,
  FOREIGN KEY(booking_id,payment_id) REFERENCES payments(booking_id,payment_id)
);
DO $$
BEGIN
 IF EXISTS (
  SELECT b.booking_id FROM bookings b LEFT JOIN payments p ON p.booking_id=b.booking_id AND p.paid_at IS NOT NULL
  WHERE b.status='confirmed' GROUP BY b.booking_id HAVING COUNT(p.payment_id)<>1
 ) THEN RAISE EXCEPTION 'Неоднозначная историческая оплата'; END IF;
END $$;
INSERT INTO booking_confirmations
SELECT b.booking_id,p.payment_id,p.paid_at
FROM bookings b JOIN payments p USING(booking_id) WHERE b.status='confirmed' AND p.paid_at IS NOT NULL;
INSERT INTO schema_versions(version) VALUES(2);

COMMIT;
