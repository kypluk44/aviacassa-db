REVOKE ALL ON DATABASE aviacassa FROM PUBLIC;
GRANT CONNECT ON DATABASE aviacassa TO avia_app;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;
-- Explicitly retain access to functions used by PostgreSQL constraints or defaults.
GRANT EXECUTE ON FUNCTION gen_random_uuid() TO avia_app;
GRANT USAGE ON SCHEMA public TO avia_app;
GRANT SELECT ON cities,airports,airlines,aircraft,aircraft_seats,routes,flights,fares,
 customers,passengers,bookings,tickets,baggage,payments,refunds,
 v_bookings_effective,v_flight_occupancy,mv_daily_cash_flow,report_refresh TO avia_app;
GRANT INSERT,UPDATE,DELETE ON airports,customers,passengers,flights,fares TO avia_app;
GRANT USAGE ON SEQUENCE airports_airport_id_seq,customers_customer_id_seq,passengers_passenger_id_seq,flights_flight_id_seq,fares_fare_id_seq TO avia_app;
GRANT EXECUTE ON FUNCTION validate_flight(),log_flight_status() TO avia_app;
GRANT EXECUTE ON FUNCTION fn_create_booking(int,int,jsonb),fn_demo_payment(int,int,uuid,text),
 fn_cancel_booking(int,int),fn_import_airports(uuid,jsonb),fn_refresh_cash_flow() TO avia_app;
