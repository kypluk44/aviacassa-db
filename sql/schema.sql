CREATE EXTENSION btree_gist;
CREATE TABLE cities(city_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), name text NOT NULL);
CREATE TABLE airports(airport_id int PRIMARY KEY, iata_code char(3) UNIQUE NOT NULL, city_id uuid NOT NULL REFERENCES cities);
CREATE TABLE airlines(airline_id int PRIMARY KEY, name text NOT NULL);
CREATE TABLE aircraft(aircraft_id int PRIMARY KEY, airline_id int NOT NULL REFERENCES airlines, seat_capacity int NOT NULL CHECK(seat_capacity>0));
CREATE TABLE aircraft_seats(seat_id int PRIMARY KEY, aircraft_id int NOT NULL REFERENCES aircraft, seat_number text NOT NULL, service_class text NOT NULL, UNIQUE(aircraft_id,seat_number));
CREATE TABLE routes(route_id int PRIMARY KEY, airline_id int NOT NULL REFERENCES airlines, departure_airport_id int NOT NULL REFERENCES airports, arrival_airport_id int NOT NULL REFERENCES airports, CHECK(departure_airport_id<>arrival_airport_id));
CREATE TABLE flights(flight_id int PRIMARY KEY, route_id int NOT NULL REFERENCES routes, aircraft_id int REFERENCES aircraft, scheduled_departure timestamptz NOT NULL, scheduled_arrival timestamptz NOT NULL, status text NOT NULL CHECK(status IN ('scheduled','delayed','departed','arrived','cancelled')), CHECK(scheduled_arrival>scheduled_departure), UNIQUE(route_id,scheduled_departure));
CREATE TABLE flight_status_history(history_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, flight_id int NOT NULL REFERENCES flights, old_status text,new_status text NOT NULL,changed_at timestamptz NOT NULL DEFAULT clock_timestamp());
CREATE TABLE fares(fare_id int PRIMARY KEY,route_id int NOT NULL REFERENCES routes,service_class text NOT NULL, valid_from date NOT NULL,valid_to date,base_price numeric(10,2) NOT NULL CHECK(base_price>=0), EXCLUDE USING gist(route_id WITH =,service_class WITH =,daterange(valid_from,valid_to,'[]') WITH &&));
CREATE TABLE baggage_tariffs(baggage_tariff_id int PRIMARY KEY, airline_id int NOT NULL REFERENCES airlines, bag_type text NOT NULL, UNIQUE(airline_id,bag_type));
CREATE TABLE customers(customer_id int PRIMARY KEY,full_name text NOT NULL);
CREATE TABLE passengers(passenger_id int PRIMARY KEY, passport_number text UNIQUE NOT NULL);
CREATE TABLE bookings(booking_id int PRIMARY KEY, booking_code text UNIQUE NOT NULL, customer_id int NOT NULL REFERENCES customers,status text NOT NULL CHECK(status IN ('pending','confirmed','cancelled')), created_at timestamptz NOT NULL DEFAULT now(),expires_at timestamptz, CHECK(status<>'pending' OR (expires_at IS NOT NULL AND expires_at>=created_at)));
CREATE TABLE tickets(ticket_id int PRIMARY KEY, ticket_number text UNIQUE NOT NULL, booking_id int NOT NULL REFERENCES bookings, passenger_id int NOT NULL REFERENCES passengers,flight_id int NOT NULL REFERENCES flights,seat_id int REFERENCES aircraft_seats,service_class text NOT NULL,status text NOT NULL CHECK(status IN ('active','cancelled')),price numeric(10,2) NOT NULL CHECK(price>=0));
CREATE UNIQUE INDEX one_active_seat ON tickets(flight_id,seat_id) WHERE status='active' AND seat_id IS NOT NULL;
CREATE UNIQUE INDEX one_active_passenger ON tickets(flight_id,passenger_id) WHERE status='active';
CREATE TABLE baggage(baggage_id int PRIMARY KEY,ticket_id int NOT NULL REFERENCES tickets,price numeric(10,2) NOT NULL CHECK(price>=0),weight_kg numeric(5,2) NOT NULL CHECK(weight_kg>0 AND weight_kg<=50));
CREATE TABLE payments(payment_id int PRIMARY KEY,booking_id int NOT NULL REFERENCES bookings,amount numeric(10,2) NOT NULL CHECK(amount>0),currency char(3) NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),paid_at timestamptz,status text NOT NULL CHECK(status IN ('pending','failed','completed','refunded')), CHECK(status NOT IN ('completed','refunded') OR paid_at IS NOT NULL), UNIQUE(booking_id,payment_id));
CREATE TABLE refunds(refund_id int PRIMARY KEY,payment_id int NOT NULL REFERENCES payments,amount numeric(10,2) NOT NULL CHECK(amount>0),status text NOT NULL CHECK(status IN ('pending','succeeded','failed')),completed_at timestamptz,CHECK((status='succeeded')=(completed_at IS NOT NULL)));
CREATE TABLE webhook_events(webhook_event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,provider text NOT NULL,provider_event_id text NOT NULL,object_id text,UNIQUE(provider,provider_event_id));
CREATE TABLE audit_log(audit_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,relation_name text NOT NULL, operation text NOT NULL,changed_at timestamptz NOT NULL DEFAULT clock_timestamp(),old_data jsonb,new_data jsonb);

CREATE FUNCTION validate_seat() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.seat_id IS NOT NULL AND NOT EXISTS (
   SELECT 1 FROM flights f JOIN aircraft_seats s USING(aircraft_id)
   WHERE f.flight_id=NEW.flight_id AND s.seat_id=NEW.seat_id AND s.service_class=NEW.service_class
 ) THEN RAISE check_violation USING MESSAGE='Место не соответствует рейсу и классу'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER validate_seat BEFORE INSERT OR UPDATE OF seat_id,flight_id,service_class ON tickets FOR EACH ROW EXECUTE FUNCTION validate_seat();
CREATE FUNCTION log_flight_status() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
BEGIN
 IF TG_OP='INSERT' OR OLD.status IS DISTINCT FROM NEW.status THEN
 INSERT INTO flight_status_history(flight_id,old_status,new_status) VALUES(NEW.flight_id,OLD.status,NEW.status);
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER log_flight AFTER INSERT OR UPDATE OF status ON flights FOR EACH ROW EXECUTE FUNCTION log_flight_status();
CREATE FUNCTION audit_changes() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 INSERT INTO audit_log(relation_name,operation,old_data,new_data)
 VALUES(TG_TABLE_NAME,TG_OP,to_jsonb(OLD),to_jsonb(NEW));
 RETURN NULL;
END $$;
CREATE TRIGGER audit_bookings AFTER INSERT OR UPDATE OR DELETE ON bookings FOR EACH ROW EXECUTE FUNCTION audit_changes();
CREATE TRIGGER audit_payments AFTER INSERT OR UPDATE OR DELETE ON payments FOR EACH ROW EXECUTE FUNCTION audit_changes();

CREATE VIEW v_bookings_effective AS
SELECT b.*, CASE WHEN status='pending' AND expires_at<statement_timestamp() THEN 'expired' ELSE status END AS effective_status FROM bookings b;
CREATE VIEW v_flight_occupancy AS
SELECT f.flight_id,a.seat_capacity,COUNT(b.booking_id) AS sold
FROM flights f JOIN aircraft a USING(aircraft_id)
LEFT JOIN tickets t ON t.flight_id=f.flight_id AND t.status='active'
LEFT JOIN bookings b ON b.booking_id=t.booking_id AND b.status='confirmed'
GROUP BY f.flight_id,a.seat_capacity;
CREATE MATERIALIZED VIEW mv_daily_cash_flow AS
SELECT report_day,currency,SUM(net) AS net FROM (
 SELECT (paid_at AT TIME ZONE 'Europe/Moscow')::date AS report_day,currency,amount AS net FROM payments WHERE paid_at IS NOT NULL
 UNION ALL SELECT (r.completed_at AT TIME ZONE 'Europe/Moscow')::date,p.currency,-r.amount
 FROM refunds r JOIN payments p USING(payment_id) WHERE r.status='succeeded'
) events GROUP BY report_day,currency;
CREATE UNIQUE INDEX mv_cash_key ON mv_daily_cash_flow(report_day,currency);
