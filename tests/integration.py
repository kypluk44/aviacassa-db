"""Integration and database assertions against a disposable Compose project."""
import csv
import io
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from concurrency import race

base = os.environ.get("AVIA_TEST_URL", "http://127.0.0.1:18099")
opener = build_opener(ProxyHandler({}))
checks = []


def call(path, *, method="GET", body=None, params=None, expected=200):
    url = base + path
    if params:
        url += "?" + urlencode(params)
    content_type = "text/csv" if isinstance(body, str) else "application/json"
    data = None if body is None else (body if isinstance(body, str) else json.dumps(body)).encode()
    try:
        response = opener.open(Request(url, data=data, method=method, headers={"Content-Type": content_type}), timeout=20)
    except HTTPError as error:
        response = error
    with response:
        payload = json.load(response)
        assert response.code == expected, (url, method, response.code, payload)
        return payload


def sql(statement):
    result = subprocess.run(
        ["docker", "compose", "exec", "-T", "db", "psql", "-XAtq", "-v", "ON_ERROR_STOP=1",
         "-U", "postgres", "-d", "aviacassa"],
        input=statement, text=True, capture_output=True, check=True,
    )
    return result.stdout.strip()


def check(label, actual, expected):
    assert actual == expected, (label, actual, expected)
    checks.append(label)
    print(f"PASS {label}: {actual}", flush=True)


now = datetime.now(timezone.utc)
migrations = sql("SELECT array_agg(version) FROM schema_versions;")
check("versions_applied", migrations, "{1,2,3,4,5,6}")
check("historical_rows_and_confirmations",
      sql("SELECT (SELECT count(*) FROM bookings),(SELECT count(*) FROM payments),(SELECT count(*) FROM booking_confirmations);"),
      "400|400|320")
check("operational_seed", sql("""SELECT (SELECT count(*) FROM flights)+(SELECT count(*) FROM bookings)
     +(SELECT count(*) FROM tickets)+(SELECT count(*) FROM payments)+(SELECT count(*) FROM baggage);"""), "1650")
check("runtime_role", call("/health")["role"], "avia_app")
check("role_cannot_write_protected_tables",
      sql("""SELECT has_table_privilege('avia_app','tickets','INSERT'),
                  has_table_privilege('avia_app','audit_log','UPDATE'),
                  has_function_privilege('avia_app','fn_release_expired_holds(integer,timestamptz)','EXECUTE');"""),
      "f|f|f")
check("openapi_operation", "post" in call("/openapi.json")["paths"]["/bookings"], True)

try_airport = call("/airports", method="POST", expected=422, body={"iata_code": "bad!", "city_id": str(uuid4())})
check("input_validation", try_airport["detail"][0]["loc"][-1], "iata_code")
passenger = call("/passengers", method="POST", body={"passport_number": "TEST001"}, expected=201)
pid = passenger["passenger_id"]
check("crud_create_and_read", call(f"/passengers/{pid}"), passenger)
updated_passenger = call(f"/passengers/{pid}", method="PUT", body={"passport_number": "TEST002"})
check("crud_update_and_filter", call("/passengers", params={"min_id": pid, "limit": 1, "sort": "desc"}), [updated_passenger])
check("crud_delete", call(f"/passengers/{pid}", method="DELETE")["passenger_id"], pid)
call(f"/passengers/{pid}", expected=404)

city = call("/cities")[0]["city_id"]
out = io.StringIO()
writer = csv.writer(out)
writer.writerows([("iata_code","city_id"), ("ZAA",city), ("ZAA",city), ("BAD",str(uuid4())), ("x",city)])
batch_path = f"/imports/airports/{uuid4()}"
batch = call(batch_path, method="POST", body=out.getvalue())
check("import_accepts_valid_rows", [item["line"] for item in batch if item["airport_id"]], [2])
check("import_reports_errors", [item["error"] is not None for item in batch], [False, True, True, True])
check("import_replay_is_idempotent", call(batch_path, method="POST", body=out.getvalue()), batch)
call(batch_path, method="POST", body=out.getvalue().replace("ZAA", "ZAB"), expected=409)

departure = (now + timedelta(days=180)).replace(hour=10, minute=0, second=0, microsecond=0)
start_day = departure.date()
end_day = start_day + timedelta(days=1)


def create_flight(hours):
    start = departure + timedelta(hours=hours)
    return call("/schedule", method="POST", expected=201, body={
        "route_id": 1, "aircraft_id": 1, "scheduled_departure": start.isoformat(),
        "scheduled_arrival": (start + timedelta(hours=2)).isoformat(),
    })["flight_id"]


flight = create_flight(0)
empty_flight = create_flight(2)
found = {"origin": "SVO", "destination": "LED",
         "starts_at": (departure - timedelta(hours=1)).isoformat(),
         "ends_at": (departure + timedelta(hours=4)).isoformat(), "limit": 1}
check("flight_search", call("/flights", params=found)[0]["flight_id"], flight)
check("flight_pagination", call("/flights", params={**found, "offset": 1})[0]["flight_id"], empty_flight)
check("flight_sort", call("/flights", params={**found, "sort": "desc"})[0]["flight_id"], empty_flight)
check("free_seats", len(call(f"/flights/{flight}/seats")), 24)


def booking_data(seat, passenger_id, *, bag=None):
    return {"customer_id": 1, "flight_id": flight, "tickets": [
        {"seat_id": seat, "passenger_id": passenger_id, "baggage_kg": bag}
    ]}


counts = "SELECT (SELECT count(*) FROM bookings),(SELECT count(*) FROM tickets),(SELECT count(*) FROM audit_log);"
before = sql(counts)
bad = booking_data(1, 21)
bad["tickets"].append({"seat_id": 999999, "passenger_id": 22})
call("/bookings", method="POST", body=bad, expected=404)
check("whole_booking_rollback_on_second_ticket", sql(counts), before)
accepted = call("/bookings", method="POST", body=booking_data(1, 21, bag=10), expected=201)
booking = accepted["booking_id"]
check("create_order_with_baggage", accepted["tickets"][0]["bag_count"], 1)
check("hold_removes_seat", len(call(f"/flights/{flight}/seats")), 23)
read_back = call(f"/bookings/{booking}", params={"customer_id": 1})
for order in (accepted, read_back):
    ticket = order["tickets"][0]
    check("ticket_details_" + ("create" if order is accepted else "read"),
          (ticket["passenger_id"], ticket["seat_id"], ticket["seat_number"], ticket["ticket_status"]),
          (21, 1, "A01", "active"))
check("booking_read", (read_back["status"], read_back["flight_id"]), ("pending", flight))
sql(f"""DO $$ BEGIN
  INSERT INTO tickets(ticket_number,booking_id,passenger_id,flight_id,seat_id,service_class,status,price)
  VALUES('VERIFY-WRONG-FLIGHT',{booking},49,{empty_flight},4,'economy','active',5000);
  RAISE EXCEPTION 'Заказ принял билет на другой рейс';
EXCEPTION WHEN foreign_key_violation THEN NULL;
END $$;""")
check("database_rejects_ticket_on_another_flight",
      sql("SELECT count(*) FROM tickets WHERE ticket_number='VERIFY-WRONG-FLIGHT';"), "0")
call(f"/bookings/{booking}", params={"customer_id": 999}, expected=404)
today = (now + timedelta(hours=3)).date()
cash = {"first_day": today, "end_day": today + timedelta(days=1)}
cash_before = Decimal(str(call("/reports/cash-flow", params=cash)[0]["net"]))
attempt = {"customer_id": 1, "event_id": str(uuid4()), "result": "failed"}
payment_path = f"/bookings/{booking}/payments"
check("failed_payment_keeps_hold", call(payment_path, method="POST", body=attempt)["status"], "failed")
direct_event = str(uuid4())
sql(f"BEGIN; SELECT fn_demo_payment({booking},1,'{direct_event}','completed'); ROLLBACK;")
check("payment_transaction_rollback",
      sql(f"SELECT status,(SELECT count(*) FROM payments WHERE operation_key='{direct_event}'),(SELECT count(*) FROM webhook_events WHERE provider_event_id='{direct_event}') FROM bookings WHERE booking_id={booking};"),
      "pending|0|0")
event = {**attempt, "event_id": str(uuid4()), "result": "completed"}
paid = call(payment_path, method="POST", body=event)
check("payment_with_price_and_baggage", (paid["status"], Decimal(paid["amount"])), ("completed", Decimal(5500)))
check("payment_replay", call(payment_path, method="POST", body=event)["payment_id"], paid["payment_id"])
check("payment_confirmation", call(f"/bookings/{booking}", params={"customer_id": 1})["status"], "confirmed")
attempts = call("/reports/payment-attempts", params=cash)
check("Q6_counts_payment_attempts", next(row for row in attempts if row["booking_id"] == booking),
      {"booking_id": booking, "attempts": 2, "failed": 1})

check("draft_flight_consistency",
      sql(f"SELECT count(*) FROM tickets t JOIN bookings b USING(booking_id) WHERE t.flight_id<>b.flight_id;"), "0")
flight_update = call(f"/schedule/{flight}")
flight_update["status"] = "cancelled"
blocked_cancel = call(f"/schedule/{flight}", method="PUT", body=flight_update, expected=409)
check("prevent_cancellation_with_paid_tickets", blocked_cancel["sqlstate"], "23514")
check("blocked_cancellation_keeps_schedule", call(f"/schedule/{flight}")["status"], "scheduled")
blocked_delete = call(f"/schedule/{flight}", method="DELETE", expected=409)
check("schedule_preserves_ticketed_flight", blocked_delete["sqlstate"], "23503")
check("audit_for_both_entities",
      sql(f"""SELECT count(DISTINCT relation_name) FROM audit_log WHERE
      relation_name IN ('bookings','payments') AND new_data->>'booking_id'='{booking}';"""), "2")
check("Q5_expected_sales", call("/reports/sales", params={"first_day": start_day, "end_day": end_day, "min_sales": 1}),
      [{"route_id": 1, "sold": 1}])
report = call("/reports/occupancy", params={"first_day": start_day, "end_day": end_day})[0]
check("Q7_expected_occupancy", (report["sold_seats"], report["available_seats"], Decimal(str(report["occupancy_percent"]))),
      (1, 48, Decimal("2.08")))
check("Q8_expected_payment_delta", Decimal(str(call("/reports/cash-flow", params=cash)[0]["net"])) - cash_before, Decimal(5500))
cancelled = call(f"/bookings/{booking}/cancel", method="POST", params={"customer_id": 1})
check("cancellation_with_refund", (cancelled["booking"]["status"], cancelled["refund_id"] is not None), ("cancelled", True))
check("repeat_cancellation", call(f"/bookings/{booking}/cancel", method="POST", params={"customer_id": 1})["refund_id"],
      cancelled["refund_id"])
check("Q8_expected_refund_delta", Decimal(str(call("/reports/cash-flow", params=cash)[0]["net"])), cash_before)
check("cancel_frees_seat", len(call(f"/flights/{flight}/seats")), 24)
call("/dashboard/refresh", method="POST")
dashboard = call("/dashboard/cash")
check("materialized_refresh", Decimal(next(r["net"] for r in dashboard["rows"] if r["report_day"] == str(today))), cash_before)


def contender(passenger_id):
    try:
        call("/bookings", method="POST", body=booking_data(2, passenger_id), expected=201)
        return "accepted"
    except AssertionError as error:
        _, _, status, detail = error.args[0]
        if (status, detail.get("sqlstate")) != (409, "23505"):
            raise
        return "conflict"


with ThreadPoolExecutor(2) as pool:
    outcomes = sorted(pool.map(contender, [41, 42]))
check("parallel_http_single_winner", outcomes, ["accepted", "conflict"])
check("parallel_active_ticket_invariant", sql(f"SELECT count(*) FROM tickets WHERE flight_id={flight} AND seat_id=2 AND status='active';"), "1")
check("no_partial_order_after_race", sql(f"""SELECT count(*) FROM bookings b
    WHERE b.booking_id>=10000 AND NOT EXISTS(SELECT 1 FROM tickets t WHERE t.booking_id=b.booking_id);"""), "0")
check("two_sessions_commit", race(empty_flight, 3, True), "one winner, B waited; 23505 after COMMIT")
check("different_seats_same_flight", race(create_flight(6), 1, True, other_seat=2), "two winners, B waited")
third_flight = create_flight(3)
check("two_sessions_rollback", race(third_flight, 3, False), "one winner, B waited; success after ROLLBACK")
expired = call("/bookings", method="POST", body=booking_data(4, 25), expected=201)
sql(f"""UPDATE bookings SET created_at=now()-interval '16 minutes',
        expires_at=now()-interval '1 minute' WHERE booking_id={expired['booking_id']};""")
check("effective_expiration", call(f"/bookings/{expired['booking_id']}", params={"customer_id": 1})["effective_status"], "expired")
check("Q4_lists_expired_hold",
      expired["booking_id"] in {row["booking_id"] for row in call("/reports/expiring")}, True)

check("reuse_expired_seat", call("/bookings", method="POST", body=booking_data(4, 26), expected=201)["status"], "pending")
check("expired_order_cancelled_atomically", sql(f"""SELECT b.status,t.status
    FROM bookings b JOIN tickets t USING(booking_id) WHERE b.booking_id={expired['booking_id']};"""), "cancelled|cancelled")
removable = create_flight(4)
scheduled_row = call(f"/schedule/{removable}")
params = {k: scheduled_row[k] for k in ("route_id", "aircraft_id", "scheduled_departure", "scheduled_arrival")}
check("schedule_update", call(f"/schedule/{removable}", method="PUT", body={**params, "status": "delayed"})["status"], "delayed")
check("schedule_delete_unused", call(f"/schedule/{removable}", method="DELETE")["flight_id"], removable)
check("schedule_delete_cascades_history",
      sql(f"SELECT count(*) FROM flight_status_history WHERE flight_id={removable};"), "0")
new_fare = {"route_id": 1, "service_class": "business", "base_price": 8000, "valid_from": str(start_day)}
fare = call("/fares", method="POST", body=new_fare, expected=201)
duplicate = call("/fares", method="POST", body=new_fare, expected=409)
check("tariff_exclusion_sqlstate", duplicate["sqlstate"], "23P01")
fare_path = f"/fares/{fare['fare_id']}"
check("tariff_update", call(fare_path, method="PUT", body={**new_fare, "base_price": 8100})["base_price"], 8100)
check("tariff_delete", call(fare_path, method="DELETE")["fare_id"], fare["fare_id"])
unused = create_flight(5)
unused_update = call(f"/schedule/{unused}")
unused_update["status"] = "cancelled"
check("cancel_empty_flight", call(f"/schedule/{unused}", method="PUT", body=unused_update)["status"], "cancelled")
print(f"{len(checks)} checks passed.")
