import csv
import io
import re
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg
from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import AwareDatetime, BaseModel, Field, model_validator

app = FastAPI(title="АвиаКасса", version="1.0", description="Учебный API бронирования авиабилетов")
moscow = ZoneInfo("Europe/Moscow")
ident = Annotated[int, Field(gt=0)]
iata = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]

source = Path(__file__).resolve().parents[1] / "sql" / "queries.txt"
queries = {}
for block in source.read_text(encoding="utf-8").split("\n$ ")[1:]:
    title, statement = block.split("\n", 1)
    queries[title.split()[0]] = re.sub(r"(?<!:):([a-z_]+)", r"%(\1)s", statement.strip().rstrip(";"))


@contextmanager
def database():
    with psycopg.connect(row_factory=dict_row, connect_timeout=3) as connection:
        connection.execute("SET LOCAL statement_timeout = '10s'")
        yield connection


@app.exception_handler(psycopg.Error)
async def pg_error(_: Request, error: psycopg.Error):
    state = error.sqlstate
    status, detail = {
        "23505": (409, "Конфликт уникальности или ключа повторной операции"),
        "23503": (409, "Запись используется или указана отсутствующая связь"),
        "23514": (409, "Нарушено правило предметной области"),
        "23P01": (409, "Пересекаются сроки действия тарифов"),
        "P0002": (404, "Запись или подходящий тариф не найдены"),
        "40P01": (409, "Конфликт транзакций, повторите запрос"),
        "40001": (409, "Конфликт транзакций, повторите запрос"),
        "57014": (503, "Истекло время выполнения операции"),
    }.get(state, (503, "База данных недоступна"))
    if error.diag.constraint_name == "flight_has_active_tickets":
        detail = "Сначала отмените активные бронирования рейса"
    if error.diag.constraint_name == "one_active_seat":
        detail = "Место уже занято"
    if error.diag.constraint_name == "one_active_passenger":
        detail = "У пассажира уже есть активный билет на этот рейс"
    return JSONResponse(status_code=status, content={"detail": detail, "sqlstate": state})


def row_or_404(row):
    if row is None:
        raise HTTPException(404, "Запись не найдена")
    return row


class Airport(BaseModel):
    iata_code: iata
    city_id: UUID


class Passenger(BaseModel):
    passport_number: Annotated[str, Field(min_length=3, max_length=20, pattern=r"^[A-Z0-9-]+$")]


class Customer(BaseModel):
    full_name: Annotated[str, Field(min_length=2, max_length=150)]


class Flight(BaseModel):
    route_id: ident
    aircraft_id: ident | None = None
    scheduled_departure: AwareDatetime
    scheduled_arrival: AwareDatetime
    status: Literal["scheduled", "delayed", "departed", "arrived", "cancelled"] = "scheduled"

    @model_validator(mode="after")
    def chronological(self):
        if self.scheduled_arrival <= self.scheduled_departure:
            raise ValueError("Прибытие должно быть позже вылета")
        return self


class Fare(BaseModel):
    route_id: ident
    service_class: Literal["economy", "business"]
    valid_from: date
    valid_to: date | None = None
    base_price: Annotated[Decimal, Field(gt=0, decimal_places=2, max_digits=10)]

    @model_validator(mode="after")
    def chronological(self):
        if self.valid_to is not None and self.valid_to < self.valid_from:
            raise ValueError("Конец действия тарифа не может предшествовать началу")
        return self


def add_catalog(path, table_name, key, model):
    table = sql.Identifier(table_name)
    pk = sql.Identifier(key)
    fields = sql.SQL(", ").join(map(sql.Identifier, model.model_fields))
    placeholders = sql.SQL(", ").join(sql.Placeholder() for _ in model.model_fields)
    assignments = sql.SQL(", ").join(
        sql.SQL("{} = {}").format(sql.Identifier(field), sql.Placeholder())
        for field in model.model_fields
    )

    @app.get(path, name=f"Список {table_name}")
    def list_rows(
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        offset: Annotated[int, Query(ge=0, le=100000)] = 0,
        sort: Literal["asc", "desc"] = "asc",
        min_id: Annotated[int, Query(ge=0)] = 0,
    ):
        query = sql.SQL("SELECT * FROM {} WHERE {} >= %s ORDER BY {} {} LIMIT %s OFFSET %s").format(
            table, pk, pk, sql.SQL("ASC" if sort == "asc" else "DESC")
        )
        with database() as conn:
            return conn.execute(query, (min_id, limit, offset)).fetchall()

    @app.post(path, status_code=201, name=f"Добавить {table_name}")
    def create_row(body: model):
        query = sql.SQL("INSERT INTO {} ({}) VALUES ({}) RETURNING *").format(table, fields, placeholders)
        with database() as conn:
            return conn.execute(query, tuple(body.model_dump().values())).fetchone()

    @app.get(path + "/{row_id}", name=f"Прочитать {table_name}")
    def get_row(row_id: ident):
        with database() as conn:
            return row_or_404(conn.execute(sql.SQL("SELECT * FROM {} WHERE {} = %s").format(table, pk), (row_id,)).fetchone())

    @app.put(path + "/{row_id}", name=f"Изменить {table_name}")
    def update_row(row_id: ident, body: model):
        query = sql.SQL("UPDATE {} SET {} WHERE {} = %s RETURNING *").format(table, assignments, pk)
        with database() as conn:
            return row_or_404(conn.execute(query, (*body.model_dump().values(), row_id)).fetchone())

    @app.delete(path + "/{row_id}", name=f"Удалить {table_name}")
    def delete_row(row_id: ident):
        query = sql.SQL("DELETE FROM {} WHERE {} = %s RETURNING {}").format(table, pk, pk)
        with database() as conn:
            return row_or_404(conn.execute(query, (row_id,)).fetchone())


add_catalog("/airports", "airports", "airport_id", Airport)
add_catalog("/passengers", "passengers", "passenger_id", Passenger)
add_catalog("/customers", "customers", "customer_id", Customer)
add_catalog("/schedule", "flights", "flight_id", Flight)
add_catalog("/fares", "fares", "fare_id", Fare)


@app.get("/health")
def health():
    with database() as conn:
        return conn.execute("SELECT current_user AS role").fetchone()


@app.get("/cities")
def cities():
    with database() as conn:
        return conn.execute("SELECT * FROM cities ORDER BY name").fetchall()


@app.get("/flights")
def find_flights(
    origin: iata,
    destination: iata,
    starts_at: AwareDatetime,
    ends_at: AwareDatetime,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=100000)] = 0,
    sort: Literal["asc", "desc"] = "asc",
):
    if ends_at <= starts_at:
        raise HTTPException(422, "Конец периода должен быть позже начала")
    order = sql.SQL("scheduled_departure {}, flight_id {}").format(
        *([sql.SQL("ASC" if sort == "asc" else "DESC")] * 2)
    )
    query = sql.SQL("SELECT * FROM ({}) q ORDER BY {} LIMIT %(page_size)s OFFSET %(offset)s").format(
        sql.SQL(queries["Q1"].split("ORDER BY", 1)[0]), order
    )
    with database() as conn:
        return conn.execute(query, dict(origin=origin, destination=destination, starts_at=starts_at,
                                        ends_at=ends_at, page_size=limit, offset=offset)).fetchall()


@app.get("/flights/{flight_id}/seats")
def seats(flight_id: ident, service_class: Literal["economy", "business"] = "economy"):
    with database() as conn:
        row_or_404(conn.execute("SELECT 1 FROM flights WHERE flight_id=%s", (flight_id,)).fetchone())
        return conn.execute(queries["Q2"], dict(flight_id=flight_id, service_class=service_class,
                                               checked_at=datetime.now(timezone.utc))).fetchall()


class TicketInput(BaseModel):
    passenger_id: ident
    seat_id: ident
    baggage_kg: Annotated[Decimal, Field(gt=0, le=50, max_digits=5, decimal_places=2)] | None = None


class BookingInput(BaseModel):
    flight_id: ident
    customer_id: ident
    tickets: Annotated[list[TicketInput], Field(min_length=1, max_length=12)]


def booking_view(conn, booking_id, customer_id):
    order = row_or_404(conn.execute(
        """SELECT v.*, b.flight_id FROM v_bookings_effective v JOIN bookings b USING(booking_id)
           WHERE v.booking_id=%s AND v.customer_id=%s""",
        (booking_id, customer_id),
    ).fetchone())
    order["tickets"] = conn.execute(queries["Q3"], dict(booking_id=booking_id, customer_id=customer_id)).fetchall()
    return order


@app.post("/bookings", status_code=201)
def create_booking(body: BookingInput):
    items = [item.model_dump(mode="json") for item in body.tickets]
    with database() as conn:
        result = conn.execute("SELECT fn_create_booking(%s,%s,%s) AS booking_id",
                              (body.flight_id, body.customer_id, Jsonb(items))).fetchone()
        return booking_view(conn, result["booking_id"], body.customer_id)


@app.get("/bookings/{booking_id}")
def get_booking(booking_id: ident, customer_id: ident):
    with database() as conn:
        return booking_view(conn, booking_id, customer_id)


class PaymentInput(BaseModel):
    customer_id: ident
    event_id: UUID
    result: Literal["completed", "failed"]


@app.post("/bookings/{booking_id}/payments")
def pay(booking_id: ident, body: PaymentInput):
    with database() as conn:
        result = conn.execute("SELECT fn_demo_payment(%s,%s,%s,%s) AS payment_id",
                              (booking_id, body.customer_id, body.event_id, body.result)).fetchone()
        return conn.execute("SELECT payment_id,booking_id,amount,currency,status FROM payments WHERE payment_id=%s",
                            (result["payment_id"],)).fetchone()


@app.post("/bookings/{booking_id}/cancel")
def cancel(booking_id: ident, customer_id: ident):
    with database() as conn:
        result = conn.execute("SELECT fn_cancel_booking(%s,%s) AS refund_id", (booking_id, customer_id)).fetchone()
        return {"booking": booking_view(conn, booking_id, customer_id), **result}


reports = {"expiring": "Q4", "sales": "Q5", "payment-attempts": "Q6", "occupancy": "Q7", "cash-flow": "Q8"}


@app.get("/reports/{name}")
def report(
    name: Literal["expiring", "sales", "payment-attempts", "occupancy", "cash-flow"],
    first_day: date | None = None,
    end_day: date | None = None,
    min_sales: Annotated[int, Query(ge=1)] = 1,
    currency: Literal["RUB"] = "RUB",
):
    today = datetime.now(moscow).date()
    first_day = first_day or today - timedelta(days=30)
    end_day = end_day or today + timedelta(days=1)
    if not 0 < (end_day - first_day).days <= 366:
        raise HTTPException(422, "Период должен составлять от 1 до 366 дней")
    params = dict(first_day=first_day, end_day=end_day, currency=currency,
                  starts_at=datetime.combine(first_day, time(), moscow),
                  ends_at=datetime.combine(end_day, time(), moscow),
                  checked_at=datetime.now(timezone.utc), min_sales=min_sales)
    with database() as conn:
        return conn.execute(queries[reports[name]], params).fetchall()


@app.post("/dashboard/refresh")
def refresh_dashboard():
    with database() as conn:
        return conn.execute("SELECT fn_refresh_cash_flow() AS refreshed_at").fetchone()


@app.get("/dashboard/cash")
def cash_dashboard(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0, le=100000)] = 0,
):
    with database() as conn:
        updated = conn.execute("SELECT refreshed_at FROM report_refresh").fetchone()
        rows = conn.execute(
            "SELECT * FROM mv_daily_cash_flow ORDER BY report_day DESC,currency LIMIT %s OFFSET %s",
            (limit, offset),
        ).fetchall()
        return {"updated": updated["refreshed_at"], "rows": rows}


@app.post("/imports/airports/{batch_id}")
def import_airports(batch_id: UUID, document: Annotated[str, Body(media_type="text/csv", max_length=64000)]):
    try:
        reader = csv.DictReader(io.StringIO(document), strict=True)
        if reader.fieldnames != ["iata_code", "city_id"]:
            raise HTTPException(422, "Заголовок CSV должен быть iata_code,city_id")
        rows = []
        for record in reader:
            if None in record or None in record.values():
                raise HTTPException(422, f"Неверное число полей в строке {reader.line_num}")
            rows.append({"line": reader.line_num, **record})
            if len(rows) > 500:
                raise HTTPException(422, "Максимум 500 строк в одном пакете")
    except csv.Error as error:
        raise HTTPException(422, f"Некорректный CSV: {error}") from error
    with database() as conn:
        return conn.execute("SELECT fn_import_airports(%s,%s) AS results",
                            (batch_id, Jsonb(rows))).fetchone()["results"]
