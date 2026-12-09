ALTER TABLE bookings ADD COLUMN flight_id int REFERENCES flights;

UPDATE bookings b SET flight_id=t.flight_id
FROM (SELECT booking_id,MIN(flight_id) AS flight_id FROM tickets GROUP BY booking_id) t
WHERE t.booking_id=b.booking_id;

ALTER TABLE bookings ALTER COLUMN flight_id SET NOT NULL;
ALTER TABLE bookings ADD CONSTRAINT booking_flight_key UNIQUE(booking_id,flight_id);
ALTER TABLE tickets ADD CONSTRAINT ticket_order_flight
 FOREIGN KEY(booking_id,flight_id) REFERENCES bookings(booking_id,flight_id);
CREATE INDEX bookings_flight_ix ON bookings(flight_id);

CREATE OR REPLACE FUNCTION fn_create_booking(p_flight int,p_customer int,p_items jsonb)
RETURNS int LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE flight flights; item record; price numeric; seat_class text; bag_price numeric; booking int; ticket int; t timestamptz;
BEGIN
 SELECT * INTO STRICT flight FROM flights WHERE flight_id=p_flight FOR UPDATE;
 t:=clock_timestamp();
 IF flight.status NOT IN ('scheduled','delayed') OR flight.scheduled_departure<=t OR flight.aircraft_id IS NULL THEN
  RAISE check_violation USING MESSAGE='Рейс недоступен для бронирования';
 END IF;
 IF jsonb_typeof(p_items) IS DISTINCT FROM 'array' OR COALESCE(jsonb_array_length(p_items),0) NOT BETWEEN 1 AND 12 THEN
  RAISE check_violation USING MESSAGE='В заказе должно быть от 1 до 12 билетов';
 END IF;
 PERFORM fn_release_expired_holds(p_flight,t);
 INSERT INTO bookings(booking_code,customer_id,flight_id,status,created_at,expires_at)
 VALUES(gen_random_uuid()::text,p_customer,p_flight,'pending',t,t+interval '15 minutes') RETURNING booking_id INTO booking;
 FOR item IN SELECT * FROM jsonb_to_recordset(p_items) AS r(passenger_id int,seat_id int,baggage_kg numeric)
 LOOP
  SELECT fa.base_price,s.service_class INTO STRICT price,seat_class
  FROM aircraft_seats s JOIN fares fa USING(service_class)
  WHERE s.seat_id=item.seat_id AND fa.route_id=flight.route_id
    AND daterange(fa.valid_from,fa.valid_to,'[]') @> (t AT TIME ZONE 'Europe/Moscow')::date;
  INSERT INTO tickets(ticket_number,booking_id,passenger_id,flight_id,seat_id,service_class,status,price)
  VALUES(gen_random_uuid()::text,booking,item.passenger_id,p_flight,item.seat_id,seat_class,'active',price)
  RETURNING ticket_id INTO ticket;
  IF item.baggage_kg IS NOT NULL THEN
   SELECT bt.base_price INTO STRICT bag_price FROM baggage_tariffs bt JOIN routes r USING(airline_id)
   WHERE r.route_id=flight.route_id AND bt.bag_type='checked';
   INSERT INTO baggage(ticket_id,price,weight_kg) VALUES(ticket,bag_price,item.baggage_kg);
  END IF;
 END LOOP;
 RETURN booking;
END $$;

