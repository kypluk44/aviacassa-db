"""Hold a transaction open until the competing PostgreSQL backend is waiting."""
import json
import subprocess
import time

from concurrent.futures import ThreadPoolExecutor


def psql():
    return ["docker", "compose", "exec", "-T", "db", "psql", "-XAtq", "-v",
            "ON_ERROR_STOP=1", "-U", "postgres", "-d", "aviacassa"]


def run(query):
    return subprocess.run(psql(), input=query, capture_output=True, text=True, timeout=12)


def order(flight, seat, passenger):
    lines = json.dumps([{"seat_id": seat, "passenger_id": passenger}])
    return f"SELECT fn_create_booking({flight},1,'{lines}');"


def race(flight, seat, commit, *, other_seat=None):
    session_a = order(flight, seat, 50)
    session_b = order(flight, seat if other_seat is None else other_seat, 51)
    label = f"avia_verify_{flight}"

    def contender():
        return run(f"\\set VERBOSITY verbose\nSET application_name='{label}';\n{session_b}")

    with subprocess.Popen(psql(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True) as a, ThreadPoolExecutor(1) as pool:
        a.stdin.write(f"BEGIN; SET LOCAL statement_timeout='10s'; {session_a}\n")
        a.stdin.flush()
        # psql emits the booking primary key after the function has obtained its locks.
        id_a = a.stdout.readline().strip()
        assert id_a.isdecimal(), a.stderr.read()
        started = time.monotonic()
        b = pool.submit(contender)
        try:
            for _ in range(60):
                waited = run(f"SELECT count(*) FROM pg_stat_activity WHERE application_name='{label}' AND wait_event_type='Lock';")
                if waited.stdout.strip() == "1":
                    observed_ms = (time.monotonic() - started) * 1000
                    print(f"Lock observed after {observed_ms:.0f} ms on flight {flight}", flush=True)
                    break
                time.sleep(.04)
            else:
                raise AssertionError("Session B did not wait for session A")
        finally:
            a.stdin.write(("COMMIT" if commit else "ROLLBACK") + ";\n\\q\n")
            a.stdin.flush()
        result_b = b.result(timeout=12)
        assert a.wait(timeout=12) == 0
    if other_seat is not None:
        assert commit and other_seat != seat
        assert result_b.returncode == 0, result_b.stderr
        pairs = run(f"""SELECT seat_id,booking_id FROM tickets
                       WHERE flight_id={flight} AND status='active'
                       AND seat_id IN ({seat},{other_seat})""")
        assert set(pairs.stdout.splitlines()) == {f"{seat}|{id_a}", f"{other_seat}|{result_b.stdout.strip()}"}
        return "two winners, B waited"
    if commit:
        assert result_b.returncode != 0 and "23505" in result_b.stderr and "one_active_seat" in result_b.stderr
        winner = id_a
    else:
        assert result_b.returncode == 0, result_b.stderr
        winner = result_b.stdout.strip()
        assert run(f"SELECT count(*) FROM bookings WHERE booking_id={id_a};").stdout.strip() == "0"
    query = f"""SELECT count(*),min(booking_id) FROM tickets
                WHERE flight_id={flight} AND seat_id={seat} AND status='active';"""
    assert run(query).stdout.strip() == f"1|{winner}"
    return "one winner, B waited; " + ("23505 after COMMIT" if commit else "success after ROLLBACK")
