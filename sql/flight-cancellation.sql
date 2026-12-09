-- A schedule edit must not bypass the booking cancellation and refund workflow.
CREATE FUNCTION check_flight_cancellation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM tickets
        WHERE flight_id = OLD.flight_id AND status = 'active'
    ) THEN
        RAISE check_violation USING
            CONSTRAINT = 'flight_has_active_tickets',
            MESSAGE = 'Сначала отмените активные бронирования рейса';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER check_flight_cancellation
BEFORE UPDATE OF status ON flights
FOR EACH ROW
WHEN (NEW.status = 'cancelled' AND OLD.status IS DISTINCT FROM NEW.status)
EXECUTE FUNCTION check_flight_cancellation();
