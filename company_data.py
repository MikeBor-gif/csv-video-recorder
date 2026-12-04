"""Company storage shared by Flask and the standalone enrichment command."""

import logging
import os
import csv
import io
from contextlib import closing
from enum import IntEnum

import psycopg2
from psycopg2.extras import RealDictCursor, Json
from psycopg2 import sql

logger = logging.getLogger(__name__)

CSV_FIELDS = {
    "Company Name": "company_name", "Language": "language", "Country": "country",
    "Postcode": "postcode", "City": "city", "Street": "street", "HouseNo": "house_no",
    "Web": "web",
}


class CompanyCSVError(ValueError):
    """An invalid CSV upload, safe to display to the user."""


class CompanyStatus(IntEnum):
    OK = 0
    NO_IMPRESSUM_LINK_FOUND = 1
    PARSING_FAILED = 2
    ADDRESS_INCOMPLETE = 3
    ERROR = 4
    NO_WEBSITE = 5


COMPANIES_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS companies (
    id SERIAL PRIMARY KEY,
    company_name TEXT NOT NULL UNIQUE,
    language TEXT, country TEXT, postcode TEXT, city TEXT, street TEXT,
    house_no TEXT, web TEXT,
    status INTEGER,
    impressum_url TEXT, legal_name TEXT, postal_address TEXT,
    handelsregister TEXT, vat_number TEXT, phone TEXT, email TEXT,
    responsible_person TEXT, raw_json JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""


def db_config_from_env():
    required = ("DB_HOST", "DB_NAME", "DB_USER", "DB_PASSWORD")
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        raise RuntimeError("missing environment variable(s): " + ", ".join(missing))
    try:
        port = int(os.environ.get("DB_PORT") or "5432")
    except ValueError:
        raise RuntimeError("invalid DB_PORT: must be an integer") from None
    return dict(host=os.environ["DB_HOST"], port=port,
                dbname=os.environ["DB_NAME"], user=os.environ["DB_USER"],
                password=os.environ["DB_PASSWORD"])


def connect(config):
    logger.debug("opening company database connection")
    return psycopg2.connect(**config, connect_timeout=5, cursor_factory=RealDictCursor)


def init_companies(db):
    """Execute an idempotent migration in the caller's transaction."""
    logger.debug("initializing companies schema")
    with db.cursor() as cursor:
        cursor.execute(COMPANIES_SCHEMA_SQL)
    logger.info("companies schema ready")


def initialize(config):
    with closing(connect(config)) as db, db:
        init_companies(db)


def list_companies(db, status=None, company_name=None):
    clauses, params = [], []
    if status is not None:
        clauses.append("status = %s")
        params.append(int(status))
    if company_name is not None:
        clauses.append("company_name = %s")
        params.append(company_name)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    with db.cursor() as cursor:
        cursor.execute("SELECT * FROM companies" + where + " ORDER BY id", params)
        rows = [dict(row) for row in cursor.fetchall()]
    logger.debug("company read rows=%d status=%s", len(rows), status)
    return rows


def serialize_company(row):
    result = dict(row)
    for key in ("created_at", "updated_at"):
        if result.get(key) is not None:
            result[key] = result[key].isoformat()
    return result


def parse_company_csv(content):
    """Validate the entire file before any database mutation."""
    try:
        text = content.decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=";",
                                quotechar='"', strict=True)
        headers = reader.fieldnames or []
        if (not headers or any(not h for h in headers)
                or len(set(headers)) != len(headers)
                or not {"Company Name", "Web"}.issubset(headers)):
            raise CompanyCSVError("CSV needs unique headers including Company Name and Web")
        if set(headers) - (set(CSV_FIELDS) | {"URL"}):
            raise CompanyCSVError("CSV has unsupported columns")
        rows = []
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise CompanyCSVError("wrong column count at line %d" % reader.line_num)
            if any("\x00" in value for value in row.values()):
                raise CompanyCSVError("NUL character at line %d" % reader.line_num)
            if not row["Company Name"].strip() or not row["Web"].strip():
                raise CompanyCSVError("Company Name and Web required at line %d" % reader.line_num)
            rows.append({column: row[header] for header, column in CSV_FIELDS.items()
                         if header in row})
        logger.debug("CSV validated rows=%d columns=%d", len(rows), len(headers))
        return rows
    except (UnicodeError, csv.Error) as exc:
        raise CompanyCSVError("invalid UTF-8 CSV (%s)" % type(exc).__name__) from None


def import_companies(db, rows):
    """Upsert CSV columns only; caller owns commit/rollback."""
    counts = dict(imported=0, updated=0, total_rows=len(rows))
    with db.cursor() as cursor:
        # Serialize import counters without relying on PostgreSQL tuple internals.
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", (73823003,))
        for number, row in enumerate(rows, 1):
            cursor.execute("SELECT id FROM companies WHERE company_name=%s", (row["company_name"],))
            existed = cursor.fetchone() is not None
            columns = list(row)
            updates = [sql.SQL("{} = EXCLUDED.{}").format(sql.Identifier(c), sql.Identifier(c))
                       for c in columns if c != "company_name"]
            updates.append(sql.SQL("updated_at = clock_timestamp()"))
            statement = sql.SQL("INSERT INTO companies ({}) VALUES ({}) "
                                "ON CONFLICT (company_name) DO UPDATE SET {}").format(
                sql.SQL(", ").join(map(sql.Identifier, columns)),
                sql.SQL(", ").join(sql.Placeholder() for _ in columns),
                sql.SQL(", ").join(updates))
            cursor.execute(statement, [row[c] for c in columns])
            counts["updated" if existed else "imported"] += 1
            logger.debug("CSV row=%d operation=%s", number, "update" if existed else "insert")
    return counts


def select_for_enrichment(config, company_name=None, status=None, limit=None):
    clauses, params = [], []
    if status is None:
        clauses.append("(status IS NULL OR status <> %s)")
        params.append(int(CompanyStatus.OK))
    else:
        clauses.append("status = %s")
        params.append(int(status))
    if company_name is not None:
        clauses.append("company_name = %s")
        params.append(company_name)
    statement = "SELECT * FROM companies WHERE " + " AND ".join(clauses) + " ORDER BY id"
    if limit is not None:
        statement += " LIMIT %s"
        params.append(limit)
    with closing(connect(config)) as db, db, db.cursor() as cursor:
        cursor.execute(statement, params)
        rows = [dict(row) for row in cursor.fetchall()]
    logger.debug("enrichment selection rows=%d status=%s limit=%s", len(rows), status, limit)
    return rows


def save_enrichment(config, snapshot, changes):
    allowed = {"status", "impressum_url", "legal_name", "postal_address", "handelsregister",
               "vat_number", "phone", "email", "responsible_person", "raw_json"}
    if not changes or set(changes) - allowed:
        raise ValueError("unsupported enrichment update")
    columns = list(changes)
    values = [Json(changes[c]) if c == "raw_json" else changes[c] for c in columns]
    setters = [sql.SQL("{} = %s").format(sql.Identifier(c)) for c in columns]
    setters.append(sql.SQL("updated_at = clock_timestamp()"))
    statement = sql.SQL("UPDATE companies SET {} WHERE id=%s AND updated_at=%s").format(
        sql.SQL(", ").join(setters))
    with closing(connect(config)) as db, db, db.cursor() as cursor:
        cursor.execute(statement, values + [snapshot["id"], snapshot["updated_at"]])
        saved = cursor.rowcount == 1
    if saved:
        logger.debug("enrichment saved id=%s status=%s", snapshot["id"], changes.get("status"))
    else:
        logger.warning("enrichment snapshot changed; skipping id=%s", snapshot["id"])
    return saved


ADDRESS_COLUMNS = ("postcode", "city", "street", "house_no")
# Match Python str.strip(), including tabs and NBSP, in the SQL missing-only guard.
BLANK_CHARS = (" \t\n\r\v\f\x1c\x1d\x1e\x1f\x85\u00a0\u1680"
               "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
               "\u2028\u2029\u202f\u205f\u3000")


def check_address_video_storage(config):
    """Read-only readiness check; never initialize/migrate a user's database."""
    logger.debug('[task5.config] checking companies/videos schema in read-only transaction')
    with closing(connect(config)) as db, db:
        db.set_session(readonly=True)
        with db.cursor() as cursor:
            cursor.execute('SET LOCAL statement_timeout = 5000')
            cursor.execute('SELECT company_name, postcode, city, street, house_no, updated_at FROM companies LIMIT 0')
            cursor.execute('SELECT company_name, video_url FROM videos LIMIT 0')
    logger.debug('[task5.config] companies/videos schema ready')


def find_address_video(config, company_name):
    """Return an already published video; an empty legacy URL is not available."""
    with closing(connect(config)) as db, db, db.cursor() as cursor:
        cursor.execute("SELECT video_url FROM videos WHERE company_name=%s "
                       "AND NULLIF(BTRIM(video_url, %s), '') IS NOT NULL", (company_name, BLANK_CHARS))
        row = cursor.fetchone()
    return row["video_url"] if row else None


def select_for_address_video(config, company_name=None, limit=None):
    clauses = ["NOT EXISTS (SELECT 1 FROM videos v WHERE v.company_name=c.company_name "
               "AND NULLIF(BTRIM(v.video_url, %s), '') IS NOT NULL)"]
    params = [BLANK_CHARS]
    if company_name is not None:
        clauses.append("c.company_name=%s")
        params.append(company_name)
    statement = "SELECT c.* FROM companies c WHERE " + " AND ".join(clauses) + " ORDER BY c.id"
    if limit is not None:
        if not isinstance(limit, int) or limit < 1:
            raise ValueError("limit must be positive")
        statement += " LIMIT %s"
        params.append(limit)
    with closing(connect(config)) as db, db, db.cursor() as cursor:
        cursor.execute(statement, params)
        rows = [dict(row) for row in cursor.fetchall()]
    logger.info("[FIX:task5] selected=%d company=%s limit=%s", len(rows), company_name, limit)
    return rows


def get_company_snapshot(config, company_id):
    with closing(connect(config)) as db, db, db.cursor() as cursor:
        cursor.execute("SELECT * FROM companies WHERE id=%s", (company_id,))
        row = cursor.fetchone()
    return dict(row) if row else None


def save_missing_address(config, snapshot, extracted_address, enrichment_changes):
    """One optimistic transaction; never replace a nonempty address component.

    Returns the committed snapshot, or None when a concurrent import changed it.
    This deliberately does not broaden Task 3's save_enrichment whitelist.
    """
    allowed = {"impressum_url", "legal_name", "postal_address", "handelsregister",
               "vat_number", "phone", "email", "responsible_person", "raw_json"}
    changes = {k: v for k, v in enrichment_changes.items() if k in allowed}
    if set(extracted_address) - set(ADDRESS_COLUMNS) - {"country"}:
        raise ValueError("unsupported address component")
    setters, values = [], []
    for column in ADDRESS_COLUMNS:
        value = extracted_address.get(column)
        if value is not None and not isinstance(value, str):
            raise ValueError("address components must be strings")
        setters.append(sql.SQL("{0}=CASE WHEN NULLIF(BTRIM({0}, %s), '') IS NULL "
                               "THEN %s ELSE {0} END").format(sql.Identifier(column)))
        values.extend((BLANK_CHARS, value.strip() or None if value else None))
    for column, value in changes.items():
        setters.append(sql.SQL("{}=%s").format(sql.Identifier(column)))
        values.append(Json(value) if column == "raw_json" else value)
    # Completeness must be evaluated against the values returned by UPDATE,
    # not extraction's status (the existing columns may supply its missing parts).
    setters.append(sql.SQL("updated_at=clock_timestamp()"))
    statement = sql.SQL("UPDATE companies SET {} WHERE id=%s AND updated_at=%s RETURNING *").format(
        sql.SQL(", ").join(setters))
    with closing(connect(config)) as db, db, db.cursor() as cursor:
        cursor.execute(statement, values + [snapshot["id"], snapshot["updated_at"]])
        row = cursor.fetchone()
        if row is None:
            logger.warning("[FIX:address-merge] snapshot conflict id=%s", snapshot["id"])
            return None
        complete = all((row.get(k) or "").strip() for k in ADDRESS_COLUMNS)
        status = int(CompanyStatus.OK if complete else CompanyStatus.ADDRESS_INCOMPLETE)
        cursor.execute("UPDATE companies SET status=%s WHERE id=%s RETURNING *", (status, row["id"]))
        result = dict(cursor.fetchone())
    logger.info("[FIX:address-merge] saved id=%s complete=%s", snapshot["id"], complete)
    return result


def finish_address_video(config, snapshot):
    """Mark the successful address workflow without overwriting a concurrent import."""
    with closing(connect(config)) as db, db, db.cursor() as cursor:
        cursor.execute("UPDATE companies SET status=%s, updated_at=clock_timestamp() "
                       "WHERE id=%s AND updated_at=%s RETURNING *",
                       (int(CompanyStatus.OK), snapshot["id"], snapshot["updated_at"]))
        row = cursor.fetchone()
    logger.info("[FIX:task5] company final update id=%s saved=%s", snapshot["id"], row is not None)
    return dict(row) if row else None
