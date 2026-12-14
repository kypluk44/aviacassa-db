"""Measure eight-query catalog examples on a fresh isolated database."""
import json
from pathlib import Path
import re
import subprocess
import argparse

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--scale", type=int, default=1, choices=range(1, 11))
scale = parser.parse_args().scale

root = Path(__file__).resolve().parents[1]
database = "avia_perf"
out = root / "evidence" / "benchmark"
out.mkdir(parents=True, exist_ok=True)
queries = {}
for block in root.joinpath("sql", "queries.txt").read_text().split("\n$ ")[1:]:
    title, statement = block.split("\n", 1)
    queries[title.split()[0]] = statement.strip().rstrip(";")


def sql(db, body):
    command = ["docker", "compose", "exec", "-T", "db", "psql", "-XAtq", "-v",
               "ON_ERROR_STOP=1", "-U", "postgres", "-d", db]
    job = subprocess.run(command, input=body, text=True, capture_output=True)
    if job.returncode:
        raise RuntimeError(job.stderr)
    return job.stdout.strip()


def bind(name, params):
    return re.sub(r"(?<!:):([a-z_]+)", lambda match: params[match[1]], queries[name])


def nodes(plan):
    yield plan["Node Type"] + (f' [{plan["Index Name"]}]' if "Index Name" in plan else "")
    for child in plan.get("Plans", []):
        yield from nodes(child)


def measure(name, statement, stage, write=False):
    explain = "EXPLAIN (ANALYZE, BUFFERS, WAL, FORMAT JSON) " + statement + ";"
    if write:
        explain = "BEGIN; " + explain + " ROLLBACK;"
    sql(database, explain)
    plans = [json.loads(sql(database, explain))[0] for _ in range(5)]
    median = sorted(plans, key=lambda x: x["Execution Time"])[2]
    node = median["Plan"]
    out.joinpath(f"{name}-{stage}.json").write_text(json.dumps(plans, indent=2) + "\n")
    return {"ms": median["Execution Time"], "hits": node["Shared Hit Blocks"],
            "reads": node["Shared Read Blocks"], "dirtied": node["Shared Dirtied Blocks"],
            "wal_bytes": node.get("WAL Bytes", 0), "nodes": list(dict.fromkeys(nodes(node)))}


p = {"starts_at": "TIMESTAMPTZ '2030-01-01+03'", "ends_at": "TIMESTAMPTZ '2030-03-01+03'",
     "origin": "'ABX'", "destination": "'ACX'", "page_size": "20", "flight_id": "1",
     "checked_at": "TIMESTAMPTZ '2029-12-01+03'", "service_class": "'economy'",
     "first_day": "DATE '2030-01-03'", "end_day": "DATE '2030-01-04'", "currency": "'RUB'"}
workload = {"Q1": bind("Q1", p), "Q2": bind("Q2", p),
            "Q8": bind("Q8", {**p, "starts_at": "TIMESTAMPTZ '2030-01-03+03'",
                             "ends_at": "TIMESTAMPTZ '2030-01-04+03'"})}

sql("postgres", f"CREATE DATABASE {database};")
try:
    for name in ("schema.sql", "load.sql"):
        sql(database, root.joinpath("sql", name).read_text().replace(":scale", str(scale)))
    sql(database, "CREATE TABLE schema_versions(version int PRIMARY KEY);")
    for name in ("migration.sql", "service.sql", "booking-flight.sql", "catalogs.sql", "flight-cancellation.sql"):
        sql(database, root.joinpath("sql", name).read_text())
    sql(database, "DROP INDEX routes_airports_ix, payments_currency_paid_ix, refunds_completed_ix; ANALYZE;")
    report = {"version": sql(database, "SHOW server_version;"),
              "load_counts": sql(database, """SELECT (SELECT count(*) FROM flights),(SELECT count(*) FROM bookings),
                 (SELECT count(*) FROM tickets),(SELECT count(*) FROM payments),(SELECT count(*) FROM refunds);"""),
              "measurements": {}}
    mismatches = sql(database, """
        SELECT COUNT(*) FROM payments p
        JOIN (SELECT booking_id, SUM(price) AS total FROM tickets GROUP BY booking_id) t
          USING (booking_id)
        WHERE p.amount <> t.total;
    """)
    if mismatches != "0":
        raise RuntimeError(f"Incorrect booking totals in benchmark data: {mismatches}")
    report["payment_mismatches"] = int(mismatches)
    expected = {name: sql(database, statement + ";") for name, statement in workload.items()}
    payment_insert = """INSERT INTO payments
      (payment_id,booking_id,amount,currency,created_at,status)
      SELECT -booking_id, booking_id, 5000, 'RUB', TIMESTAMPTZ '2030-01-03+03', 'pending'
      FROM bookings WHERE booking_id BETWEEN 1 AND 1000"""
    for stage in ("before", "after"):
        if stage == "after":
            sql(database, """CREATE INDEX routes_airports_ix ON routes(departure_airport_id,arrival_airport_id);
              CREATE INDEX seats_aircraft_class_ix ON aircraft_seats(aircraft_id,service_class,seat_number);
              CREATE INDEX payments_currency_paid_ix ON payments(currency,paid_at);
              CREATE INDEX refunds_completed_ix ON refunds(completed_at,payment_id) WHERE status='succeeded';
              ANALYZE;""")
        for name, statement in workload.items():
            assert sql(database, statement + ";") == expected[name], name
            result = measure(name, statement, stage)
            report["measurements"].setdefault(name, {})[stage] = result
            print(name, stage, result, flush=True)
        change = measure("W1", payment_insert, stage, write=True)
        assert sql(database, "SELECT count(*) FROM payments WHERE payment_id < 0;") == "0"
        report["measurements"].setdefault("W1", {})[stage] = change
        print("W1", stage, change, flush=True)
    out.joinpath("results.json").write_text(json.dumps(report, indent=2) + "\n")
finally:
    sql("postgres", f"DROP DATABASE {database};")
