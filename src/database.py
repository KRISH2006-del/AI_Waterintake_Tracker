import sqlite3
import os
import hashlib
import secrets
import re
import base64
import hmac
import json
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from dotenv import load_dotenv
from src.units import VALID_DISPLAY_UNITS, validate_timezone

try:
    import psycopg
    DB_INTEGRITY_ERRORS = (sqlite3.IntegrityError, psycopg.IntegrityError)
    DB_OPERATIONAL_ERRORS = (sqlite3.OperationalError, psycopg.Error)
except ImportError:
    psycopg = None
    DB_INTEGRITY_ERRORS = (sqlite3.IntegrityError,)
    DB_OPERATIONAL_ERRORS = (sqlite3.OperationalError,)

load_dotenv()

# Read from env if available, falling back to local database
raw_db_url = os.getenv("DATABASE_URL", "water_tracker.db").strip()
if raw_db_url.startswith(("postgres://", "postgresql://")):
    DB_NAME = raw_db_url
elif "///" in raw_db_url:
    DB_NAME = raw_db_url.split("///")[-1]
else:
    DB_NAME = raw_db_url or "water_tracker.db"


def _is_postgres() -> bool:
    return DB_NAME.startswith(("postgres://", "postgresql://"))


def _translate_qmarks(sql: str) -> str:
    """Convert SQLite '?' placeholders to PostgreSQL '%s' outside string literals."""
    out = []
    in_single_quote = False
    i = 0
    while i < len(sql):
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_single_quote and i + 1 < len(sql) and sql[i + 1] == "'":
                out.append("'")
                i += 1
            else:
                in_single_quote = not in_single_quote
        elif ch == "?" and not in_single_quote:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


class _PostgresCursor:
    def __init__(self, cursor):
        self._cursor = cursor

    def execute(self, sql: str, params=None):
        pg_sql = _translate_qmarks(sql)
        if params is None:
            self._cursor.execute(pg_sql)
        else:
            self._cursor.execute(pg_sql, params)
        return self

    def executemany(self, sql: str, seq_of_params):
        pg_sql = _translate_qmarks(sql)
        self._cursor.executemany(pg_sql, seq_of_params)
        return self

    def fetchone(self):
        return self._cursor.fetchone()

    def fetchall(self):
        return self._cursor.fetchall()

    @property
    def rowcount(self):
        return self._cursor.rowcount

    @property
    def description(self):
        return self._cursor.description


class _PostgresConnection:
    def __init__(self, dsn: str):
        if psycopg is None:
            raise RuntimeError(
                "psycopg is required for PostgreSQL DATABASE_URL connections."
            )
        kwargs = {}
        if "sslmode=" not in dsn:
            kwargs["sslmode"] = "require"
        self._conn = psycopg.connect(dsn, **kwargs)

    def cursor(self):
        return _PostgresCursor(self._conn.cursor())

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


def get_connection():
    if _is_postgres():
        return _PostgresConnection(DB_NAME)
    return sqlite3.connect(DB_NAME)

def _hash_password(password: str, salt: str = None) -> tuple[str, str]:
    if salt is None:
        salt = secrets.token_hex(16)
    derived = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        200_000,
    )
    hash_val = "pbkdf2_sha256$200000$" + base64.b64encode(derived).decode("ascii")
    return hash_val, salt

def _get_session_secret() -> str:
    secret = os.getenv("SESSION_SECRET", "")
    if not secret:
        secret = secrets.token_hex(32)
        os.environ["SESSION_SECRET"] = secret
    return secret

def create_session_token(username: str, expires_seconds: int = 28800) -> str:
    username = username.strip().lower()
    payload = {
        "sub": username,
        "iat": int(time.time()),
        "exp": int(time.time()) + expires_seconds,
    }
    encoded_payload = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":")).encode("utf-8")
    ).rstrip(b"=").decode("ascii")
    signature = hmac.new(
        _get_session_secret().encode("utf-8"),
        encoded_payload.encode("ascii"),
        hashlib.sha256,
    ).digest()
    encoded_signature = base64.urlsafe_b64encode(signature).rstrip(b"=").decode("ascii")
    return f"{encoded_payload}.{encoded_signature}"

def verify_session_token(token: str) -> str | None:
    try:
        encoded_payload, encoded_signature = token.split(".", 1)
        expected = hmac.new(
            _get_session_secret().encode("utf-8"),
            encoded_payload.encode("ascii"),
            hashlib.sha256,
        ).digest()
        supplied = base64.urlsafe_b64decode(encoded_signature + "=" * (-len(encoded_signature) % 4))
        if not hmac.compare_digest(expected, supplied):
            return None
        payload = json.loads(
            base64.urlsafe_b64decode(encoded_payload + "=" * (-len(encoded_payload) % 4))
        )
        if payload["exp"] < int(time.time()):
            return None
        username = str(payload["sub"]).strip().lower()
        return username if user_exists(username) else None
    except (ValueError, KeyError, json.JSONDecodeError, base64.binascii.Error):
        return None

def is_valid_email(email: str) -> bool:
    if not email:
        return False
    pattern = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
    return bool(re.match(pattern, email.strip()))

def calculate_personalized_goal(
    weight_kg: float,
    activity_level: str = "Moderate",
    climate: str = "Temperate",
    exercise_minutes: int = 0,
) -> int:
    base = float(weight_kg or 70.0) * 35
    activity_boost = {
        "Sedentary": 0,
        "Moderate": 250,
        "Active": 500,
        "Very Active": 800,
    }.get(activity_level, 250)
    climate_boost = {
        "Temperate": 0,
        "Hot": 500,
        "Very Hot": 900,
        "Cold": -100,
    }.get(climate, 0)
    exercise_boost = max(0, int(exercise_minutes or 0)) * 12
    return max(500, min(8000, int(base + activity_boost + climate_boost + exercise_boost)))

def create_table():
    is_pg = _is_postgres()
    id_col = "SERIAL PRIMARY KEY" if is_pg else "INTEGER PRIMARY KEY AUTOINCREMENT"
    ts_col = "TEXT" if is_pg else "DATETIME"
    conn = get_connection()
    cursor = conn.cursor()
    
    # Users table for authentication and email storage
    cursor.execute(f'''
        CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY,
            password_hash TEXT NOT NULL,
            salt TEXT NOT NULL,
            email TEXT,
            created_at {ts_col} DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # Primary water intake table
    cursor.execute(f'''
        CREATE TABLE IF NOT EXISTS water_intake (
            id {id_col},
            user_id TEXT NOT NULL,
            intake_ml INTEGER NOT NULL,
            beverage_type TEXT DEFAULT 'Water',
            timestamp {ts_col} DEFAULT CURRENT_TIMESTAMP,
            client_entry_id TEXT,
            notes TEXT DEFAULT ''
        )
    ''')

    # Email dispatch logs table
    cursor.execute(f'''
        CREATE TABLE IF NOT EXISTS email_logs (
            id {id_col},
            user_id TEXT NOT NULL,
            recipient_email TEXT NOT NULL,
            subject TEXT NOT NULL,
            body TEXT,
            status TEXT NOT NULL,
            error_message TEXT,
            timestamp {ts_col} DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # System settings table (for persisting SMTP configuration)
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS system_settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    ''')

    # Persistent reminder automation settings table
    cursor.execute(f'''
        CREATE TABLE IF NOT EXISTS reminder_settings (
            user_id TEXT PRIMARY KEY,
            enabled INTEGER DEFAULT 1,
            inactivity_hours REAL DEFAULT 2.0,
            last_sent {ts_col},
            wake_hour INTEGER DEFAULT 7,
            sleep_hour INTEGER DEFAULT 22,
            weekday_start TEXT,
            weekday_end TEXT,
            snooze_until {ts_col},
            travel_mode INTEGER DEFAULT 0,
            updated_at {ts_col} DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # User profiles table (stores daily goal and optional body metrics)
    cursor.execute(f'''
        CREATE TABLE IF NOT EXISTS user_profiles (
            user_id TEXT PRIMARY KEY,
            daily_goal_ml INTEGER DEFAULT 2500,
            weight_kg REAL,
            activity_level TEXT,
            age INTEGER,
            height_cm REAL,
            climate TEXT DEFAULT 'Temperate',
            exercise_minutes INTEGER DEFAULT 0,
            health_notes TEXT,
            timezone TEXT,
            display_unit TEXT DEFAULT 'ml',
            updated_at {ts_col} DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS appearance_settings (
            user_id TEXT PRIMARY KEY,
            theme TEXT NOT NULL DEFAULT 'light',
            larger_text INTEGER NOT NULL DEFAULT 0,
            high_contrast INTEGER NOT NULL DEFAULT 0
        )
    ''')
    cursor.execute(f'''
        CREATE TABLE IF NOT EXISTS push_subscriptions (
            user_id TEXT NOT NULL,
            endpoint TEXT NOT NULL,
            p256dh TEXT NOT NULL,
            auth TEXT NOT NULL,
            last_sent {ts_col},
            PRIMARY KEY (user_id, endpoint)
        )
    ''')

    cursor.execute(f'''
        CREATE TABLE IF NOT EXISTS hydration_challenges (
            id {id_col},
            name TEXT NOT NULL,
            creator_user_id TEXT NOT NULL,
            invite_code TEXT NOT NULL UNIQUE,
            start_date TEXT NOT NULL,
            duration_days INTEGER NOT NULL,
            created_at {ts_col} DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS hydration_challenge_members (
            challenge_id INTEGER NOT NULL,
            user_id TEXT NOT NULL,
            display_name TEXT NOT NULL,
            joined_date TEXT NOT NULL,
            PRIMARY KEY (challenge_id, user_id)
        )
    ''')

    add_col = "ADD COLUMN IF NOT EXISTS" if is_pg else "ADD COLUMN"

    # Schema migration: ensure beverage_type exists
    try:
        cursor.execute(f"ALTER TABLE water_intake {add_col} beverage_type TEXT DEFAULT 'Water'")
    except DB_OPERATIONAL_ERRORS:
        pass

    # Schema migration: ensure email exists in users table
    try:
        cursor.execute(f"ALTER TABLE users {add_col} email TEXT")
    except DB_OPERATIONAL_ERRORS:
        pass

    reminder_columns = {
        "wake_hour": "INTEGER DEFAULT 7",
        "sleep_hour": "INTEGER DEFAULT 22",
        "weekday_start": "TEXT",
        "weekday_end": "TEXT",
        "snooze_until": ts_col,
        "travel_mode": "INTEGER DEFAULT 0",
    }
    for column, column_type in reminder_columns.items():
        try:
            cursor.execute(f"ALTER TABLE reminder_settings {add_col} {column} {column_type}")
        except DB_OPERATIONAL_ERRORS:
            pass

    profile_columns = {
        "age": "INTEGER",
        "height_cm": "REAL",
        "climate": "TEXT DEFAULT 'Temperate'",
        "exercise_minutes": "INTEGER DEFAULT 0",
        "health_notes": "TEXT",
        "timezone": "TEXT",
        "display_unit": "TEXT DEFAULT 'ml'",
    }
    for column, column_type in profile_columns.items():
        try:
            cursor.execute(f"ALTER TABLE user_profiles {add_col} {column} {column_type}")
        except DB_OPERATIONAL_ERRORS:
            pass

    try:
        cursor.execute(f"ALTER TABLE water_intake {add_col} client_entry_id TEXT")
    except DB_OPERATIONAL_ERRORS:
        pass
    try:
        cursor.execute(f"ALTER TABLE water_intake {add_col} notes TEXT DEFAULT ''")
    except DB_OPERATIONAL_ERRORS:
        pass
    cursor.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_water_intake_client_entry "
        "ON water_intake(user_id, client_entry_id)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_water_intake_user_timestamp "
        "ON water_intake(user_id, timestamp)"
    )

    conn.commit()
    conn.close()

# --- AUTHENTICATION & USER FUNCTIONS ---

def register_user(
    username: str,
    password: str,
    email: str = None,
    daily_goal_ml: int = 2500,
    weight_kg: float = None,
    activity_level: str = "Moderate",
    timezone_name: str = None,
) -> tuple[bool, str]:
    """Register a new user with hashed password, email, and initial profile."""
    username = username.strip().lower()
    if not username:
        return False, "Username cannot be empty."
    if len(password) < 4:
        return False, "Password must be at least 4 characters long."
    
    clean_email = email.strip() if email else ""
    if clean_email and not is_valid_email(clean_email):
        return False, "Please enter a valid email address (e.g. name@example.com)."
    if timezone_name:
        try:
            timezone_name = validate_timezone(timezone_name)
        except ValueError as exc:
            return False, str(exc)

    conn = get_connection()
    cursor = conn.cursor()
    
    cursor.execute("SELECT username FROM users WHERE username = ?", (username,))
    if cursor.fetchone():
        conn.close()
        return False, "Username already exists. Please choose a different one or sign in."

    pwd_hash, salt = _hash_password(password)
    cursor.execute(
        "INSERT INTO users (username, password_hash, salt, email) VALUES (?, ?, ?, ?)",
        (username, pwd_hash, salt, clean_email)
    )
    
    # Create matching profile entry
    cursor.execute('''
        INSERT INTO user_profiles (
            user_id, daily_goal_ml, weight_kg, activity_level, timezone, display_unit
        )
        VALUES (?, ?, ?, ?, ?, 'ml')
    ''', (username, daily_goal_ml, weight_kg, activity_level, timezone_name))
    
    conn.commit()
    conn.close()
    return True, "Registration successful."

def authenticate_user(username: str, password: str) -> bool:
    """Verify user credentials."""
    username = username.strip().lower()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT password_hash, salt FROM users WHERE username = ?", (username,))
    row = cursor.fetchone()
    conn.close()

    if not row:
        return False

    stored_hash, salt = row
    if stored_hash.startswith("pbkdf2_sha256$"):
        computed_hash, _ = _hash_password(password, salt=salt)
        return hmac.compare_digest(computed_hash, stored_hash)

    # Verify legacy SHA-256 records, then upgrade them on successful login.
    legacy_hash = hashlib.sha256((password + salt).encode("utf-8")).hexdigest()
    if hmac.compare_digest(legacy_hash, stored_hash):
        new_hash, _ = _hash_password(password, salt=salt)
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE users SET password_hash = ? WHERE username = ?",
            (new_hash, username),
        )
        conn.commit()
        conn.close()
        return True
    return False

def user_exists(username: str) -> bool:
    """Check if user exists."""
    username = username.strip().lower()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT username FROM users WHERE username = ?", (username,))
    row = cursor.fetchone()
    conn.close()
    return row is not None

def get_user_email(username: str) -> str:
    """Get email address for user."""
    username = username.strip().lower()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT email FROM users WHERE username = ?", (username,))
    row = cursor.fetchone()
    conn.close()
    return row[0] if row and row[0] else ""

def update_user_email(username: str, email: str) -> tuple[bool, str]:
    """Update email address for user."""
    username = username.strip().lower()
    clean_email = email.strip()
    if clean_email and not is_valid_email(clean_email):
        return False, "Invalid email format."

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET email = ? WHERE username = ?", (clean_email, username))
    affected = cursor.rowcount
    conn.commit()
    conn.close()
    if affected > 0:
        return True, "Email updated successfully."
    return False, "User not found."

# --- INTAKE & PROFILE FUNCTIONS ---

def _normalize_user_timestamp(timestamp: str | None, timezone_name: str) -> str:
    zone = ZoneInfo(validate_timezone(timezone_name))
    if timestamp is None:
        value = datetime.now(zone)
    else:
        value = datetime.fromisoformat(timestamp.strip().replace("Z", "+00:00"))
        if value.tzinfo is not None:
            value = value.astimezone(zone).replace(tzinfo=None)
    return value.strftime("%Y-%m-%d %H:%M:%S")


def log_water_intake(
    user_id: str,
    intake_ml: int,
    beverage_type: str = "Water",
    custom_timestamp: str = None,
    client_entry_id: str = None,
    notes: str = "",
) -> int:
    """Log an intake entry using the user's local wall-clock time."""
    user_id = user_id.strip().lower()
    notes = str(notes or "").strip()
    if len(notes) > 500:
        raise ValueError("Notes cannot exceed 500 characters.")
    profile = get_user_profile(user_id)
    timestamp = _normalize_user_timestamp(
        custom_timestamp, profile.get("timezone") or "UTC"
    )
    is_pg = _is_postgres()
    conn = get_connection()
    cursor = conn.cursor()
    insert_sql = '''
        INSERT INTO water_intake
            (user_id, intake_ml, beverage_type, timestamp, client_entry_id, notes)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT DO NOTHING
    '''
    if is_pg:
        insert_sql += " RETURNING id"
    cursor.execute(
        insert_sql,
        (user_id, intake_ml, beverage_type, timestamp, client_entry_id, notes),
    )
    inserted_row = cursor.fetchone() if is_pg else None
    if client_entry_id and cursor.rowcount == 0:
        cursor.execute(
            "SELECT id FROM water_intake WHERE user_id = ? AND client_entry_id = ?",
            (user_id, client_entry_id),
        )
        existing = cursor.fetchone()
        conn.close()
        if existing:
            return int(existing[0])
        raise sqlite3.IntegrityError("Could not save intake entry.")
    conn.commit()
    inserted_id = int(inserted_row[0]) if is_pg else cursor.lastrowid
    conn.close()
    return inserted_id

def import_intake_records(user_id: str, entries: list[dict]) -> dict:
    """Import records in one transaction, skipping exact duplicates."""
    user_id = user_id.strip().lower()
    timezone_name = get_user_profile(user_id)["timezone"] or "UTC"
    conn = get_connection()
    cursor = conn.cursor()
    imported = 0
    skipped = 0
    try:
        for entry in entries:
            intake_ml = int(entry["intake_ml"])
            beverage_type = str(entry.get("beverage_type") or "Water").strip()
            client_entry_id = entry.get("client_entry_id")
            if client_entry_id is not None:
                client_entry_id = str(client_entry_id).strip()
                if not 1 <= len(client_entry_id) <= 80:
                    raise ValueError("An imported record ID must be between 1 and 80 characters.")
            if intake_ml <= 0 or intake_ml > 10000 or not beverage_type:
                raise ValueError("Each imported record needs a positive amount up to 10,000 ml and a beverage.")
            timestamp = _normalize_user_timestamp(entry["timestamp"], timezone_name)
            if client_entry_id:
                cursor.execute(
                    '''
                    SELECT 1 FROM water_intake
                    WHERE user_id = ? AND client_entry_id = ?
                    LIMIT 1
                    ''',
                    (user_id, client_entry_id),
                )
                if cursor.fetchone():
                    skipped += 1
                    continue
            cursor.execute(
                '''
                SELECT 1 FROM water_intake
                WHERE user_id = ? AND intake_ml = ? AND beverage_type = ? AND timestamp = ?
                LIMIT 1
                ''',
                (user_id, intake_ml, beverage_type, timestamp),
            )
            if cursor.fetchone():
                skipped += 1
                continue
            notes = str(entry.get("notes") or "").strip()
            if len(notes) > 500:
                raise ValueError("Imported notes cannot exceed 500 characters.")
            cursor.execute(
                '''
                INSERT INTO water_intake
                    (user_id, intake_ml, beverage_type, timestamp, client_entry_id, notes)
                VALUES (?, ?, ?, ?, ?, ?)
                ''',
                (
                    user_id,
                    intake_ml,
                    beverage_type,
                    timestamp,
                    client_entry_id,
                    notes,
                ),
            )
            imported += 1
        conn.commit()
    except (KeyError, TypeError, ValueError):
        conn.rollback()
        raise
    finally:
        conn.close()
    return {"imported": imported, "skipped": skipped}


def get_daily_intake(
    user_id: str,
    date_str: str = None,
    timezone_name: str = None,
) -> int:
    """Calculate cumulative water intake (in ml) for a given date (defaults to today)."""
    user_id = user_id.strip().lower()
    if date_str is None:
        timezone_name = timezone_name or get_user_profile(user_id)["timezone"] or "UTC"
        date_str = datetime.now(ZoneInfo(validate_timezone(timezone_name or "UTC"))).strftime("%Y-%m-%d")
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT COALESCE(SUM(intake_ml), 0) FROM water_intake
        WHERE user_id = ? AND (timestamp LIKE ? || '%' OR substr(timestamp, 1, 10) = ?)
    ''', (user_id, date_str, date_str))
    result = cursor.fetchone()
    conn.close()
    return int(result[0]) if result else 0

def get_intake_history(user_id: str, limit: int = 50):
    """Retrieve detailed log entries for a user."""
    user_id = user_id.strip().lower()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT id, intake_ml, beverage_type, timestamp FROM water_intake
        WHERE user_id = ?
        ORDER BY timestamp DESC, id DESC
        LIMIT ?
    ''', (user_id, limit))
    history = cursor.fetchall()
    conn.close()
    return history

def get_intake_entries(
    user_id: str,
    start_date: str | None = None,
    end_date: str | None = None,
    beverage_query: str = "",
    beverage_type: str | None = None,
    min_ml: int | None = None,
    max_ml: int | None = None,
    limit: int = 2000,
) -> list[dict]:
    """Search a user's intake entries within an inclusive date range."""
    user_id = user_id.strip().lower()
    if (start_date is None) != (end_date is None):
        raise ValueError("Both start and end dates are required when filtering by date.")
    if start_date is not None and end_date is not None:
        try:
            start = datetime.strptime(start_date, "%Y-%m-%d").date()
            end = datetime.strptime(end_date, "%Y-%m-%d").date()
        except (TypeError, ValueError) as exc:
            raise ValueError("Dates must use YYYY-MM-DD format.") from exc
        if end < start:
            raise ValueError("The end date must be on or after the start date.")
    if min_ml is not None and min_ml < 0:
        raise ValueError("The minimum amount cannot be negative.")
    if max_ml is not None and max_ml < 0:
        raise ValueError("The maximum amount cannot be negative.")
    if min_ml is not None and max_ml is not None and min_ml > max_ml:
        raise ValueError("The minimum amount cannot exceed the maximum.")

    clauses = ["user_id = ?"]
    params: list = [user_id]
    if start_date is not None and end_date is not None:
        clauses.extend(
            ["substr(timestamp, 1, 10) >= ?", "substr(timestamp, 1, 10) <= ?"]
        )
        params.extend([start.isoformat(), end.isoformat()])
    if beverage_query:
        escaped_query = (
            beverage_query.strip()
            .replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        clauses.append("beverage_type LIKE ? ESCAPE '\\'")
        params.append(f"%{escaped_query}%")
    if beverage_type:
        clauses.append("beverage_type = ?")
        params.append(beverage_type)
    if min_ml is not None:
        clauses.append("intake_ml >= ?")
        params.append(min_ml)
    if max_ml is not None:
        clauses.append("intake_ml <= ?")
        params.append(max_ml)
    params.append(max(1, min(int(limit), 5000)))

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        f'''
        SELECT id, intake_ml, beverage_type, timestamp, COALESCE(notes, '')
        FROM water_intake
        WHERE {" AND ".join(clauses)}
        ORDER BY timestamp DESC, id DESC
        LIMIT ?
        ''',
        params,
    )
    rows = cursor.fetchall()
    conn.close()
    return [
        {
            "id": row[0],
            "intake_ml": row[1],
            "beverage_type": row[2],
            "timestamp": row[3],
            "notes": row[4],
        }
        for row in rows
    ]

def get_monthly_intake_summary(user_id: str, year: int, month: int) -> dict[str, int]:
    """Return daily intake totals for one calendar month."""
    user_id = user_id.strip().lower()
    if not 1 <= month <= 12:
        raise ValueError("Month must be between 1 and 12.")
    month_prefix = f"{year:04d}-{month:02d}"
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        '''
        SELECT substr(timestamp, 1, 10), SUM(intake_ml)
        FROM water_intake
        WHERE user_id = ? AND substr(timestamp, 1, 7) = ?
        GROUP BY substr(timestamp, 1, 10)
        ''',
        (user_id, month_prefix),
    )
    totals = {row[0]: int(row[1]) for row in cursor.fetchall()}
    conn.close()
    return totals

def get_distinct_beverage_types(user_id: str) -> list[str]:
    user_id = user_id.strip().lower()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        '''
        SELECT DISTINCT beverage_type FROM water_intake
        WHERE user_id = ? AND beverage_type IS NOT NULL AND beverage_type != ''
        ORDER BY beverage_type LIMIT 1000
        ''',
        (user_id,),
    )
    beverages = [row[0] for row in cursor.fetchall()]
    conn.close()
    return beverages

def get_daily_summary(user_id: str, days: int = 7, timezone_name: str = None):
    """Retrieve daily totals for the last N days (useful for trend charts)."""
    user_id = user_id.strip().lower()
    timezone_name = timezone_name or get_user_profile(user_id)["timezone"] or "UTC"
    today = datetime.now(ZoneInfo(validate_timezone(timezone_name))).date()
    conn = get_connection()
    cursor = conn.cursor()
    start_date = (today - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    cursor.execute('''
        SELECT substr(timestamp, 1, 10) AS log_date, SUM(intake_ml) AS total_ml
        FROM water_intake
        WHERE user_id = ? AND substr(timestamp, 1, 10) >= ?
        GROUP BY substr(timestamp, 1, 10)
        ORDER BY log_date ASC
    ''', (user_id, start_date))
    rows = cursor.fetchall()
    conn.close()
    return rows

def get_user_profile(user_id: str) -> dict:
    """Get user profile including email."""
    user_id = user_id.strip().lower()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT p.user_id, p.daily_goal_ml, p.weight_kg, p.activity_level, u.email,
               p.age, p.height_cm, p.climate, p.exercise_minutes, p.health_notes,
               p.timezone, p.display_unit
        FROM user_profiles p
        LEFT JOIN users u ON p.user_id = u.username
        WHERE p.user_id = ?
    ''', (user_id,))
    row = cursor.fetchone()
    conn.close()
    if row:
        return {
            "user_id": row[0],
            "daily_goal_ml": row[1] or 2500,
            "weight_kg": row[2],
            "activity_level": row[3] or "Moderate",
            "email": row[4] or ""
            ,"age": row[5]
            ,"height_cm": row[6]
            ,"climate": row[7] or "Temperate"
            ,"exercise_minutes": row[8] or 0
            ,"health_notes": row[9] or ""
            ,"timezone": row[10] or ""
            ,"display_unit": row[11] if row[11] in VALID_DISPLAY_UNITS else "ml"
        }
    return {
        "user_id": user_id,
        "daily_goal_ml": 2500,
        "weight_kg": None,
        "activity_level": "Moderate",
        "email": "",
        "age": None,
        "height_cm": None,
        "climate": "Temperate",
        "exercise_minutes": 0,
        "health_notes": "",
        "timezone": "",
        "display_unit": "ml",
    }

def set_user_profile(
    user_id: str,
    daily_goal_ml: int,
    weight_kg: float = None,
    activity_level: str = "Moderate",
    age: int = None,
    height_cm: float = None,
    climate: str = "Temperate",
    exercise_minutes: int = 0,
    health_notes: str = "",
    timezone_name: str = None,
    display_unit: str = "ml",
):
    """Create or update user profile metrics."""
    user_id = user_id.strip().lower()
    if timezone_name is None:
        timezone_name = get_user_profile(user_id).get("timezone") or ""
    else:
        timezone_name = validate_timezone(timezone_name) if timezone_name else ""
    if display_unit not in VALID_DISPLAY_UNITS:
        raise ValueError("Unsupported display unit.")
    conn = get_connection()
    cursor = conn.cursor()
    now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    cursor.execute('''
        INSERT INTO user_profiles (
            user_id, daily_goal_ml, weight_kg, activity_level, age, height_cm,
            climate, exercise_minutes, health_notes, timezone, display_unit, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            daily_goal_ml = excluded.daily_goal_ml,
            weight_kg = excluded.weight_kg,
            activity_level = excluded.activity_level,
            age = excluded.age,
            height_cm = excluded.height_cm,
            climate = excluded.climate,
            exercise_minutes = excluded.exercise_minutes,
            health_notes = excluded.health_notes,
            timezone = excluded.timezone,
            display_unit = excluded.display_unit,
            updated_at = excluded.updated_at
    ''', (
        user_id,
        daily_goal_ml,
        weight_kg,
        activity_level,
        age,
        height_cm,
        climate,
        exercise_minutes,
        health_notes,
        timezone_name,
        display_unit,
        now_str,
    ))
    conn.commit()
    conn.close()

def update_intake_entry(
    entry_id: int,
    user_id: str,
    intake_ml: int,
    beverage_type: str,
    timestamp: str,
    notes: str | None = None,
) -> bool:
    user_id = user_id.strip().lower()
    if notes is not None and len(notes) > 500:
        raise ValueError("Notes cannot exceed 500 characters.")
    conn = get_connection()
    cursor = conn.cursor()
    if notes is None:
        cursor.execute(
            '''
            UPDATE water_intake
            SET intake_ml = ?, beverage_type = ?, timestamp = ?
            WHERE id = ? AND user_id = ?
            ''',
            (intake_ml, beverage_type, timestamp, entry_id, user_id),
        )
    else:
        cursor.execute(
            '''
            UPDATE water_intake
            SET intake_ml = ?, beverage_type = ?, timestamp = ?, notes = ?
            WHERE id = ? AND user_id = ?
            ''',
            (intake_ml, beverage_type, timestamp, notes.strip(), entry_id, user_id),
        )
    affected = cursor.rowcount
    conn.commit()
    conn.close()
    return affected > 0

def get_appearance_settings(user_id: str) -> dict:
    user_id = user_id.strip().lower()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT theme, larger_text, high_contrast FROM appearance_settings WHERE user_id = ?",
        (user_id,),
    )
    row = cursor.fetchone()
    conn.close()
    if not row:
        return {"theme": "light", "larger_text": False, "high_contrast": False}
    return {
        "theme": row[0] if row[0] in {"light", "dark"} else "light",
        "larger_text": bool(row[1]),
        "high_contrast": bool(row[2]),
    }

def set_appearance_settings(
    user_id: str,
    theme: str,
    larger_text: bool,
    high_contrast: bool,
) -> None:
    user_id = user_id.strip().lower()
    if theme not in {"light", "dark"}:
        raise ValueError("Theme must be light or dark.")
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        '''
        INSERT INTO appearance_settings (user_id, theme, larger_text, high_contrast)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            theme = excluded.theme,
            larger_text = excluded.larger_text,
            high_contrast = excluded.high_contrast
        ''',
        (user_id, theme, int(larger_text), int(high_contrast)),
    )
    conn.commit()
    conn.close()

def save_push_subscription(
    user_id: str,
    endpoint: str,
    p256dh: str,
    auth: str,
) -> None:
    user_id = user_id.strip().lower()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        '''
        INSERT INTO push_subscriptions (user_id, endpoint, p256dh, auth)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(user_id, endpoint) DO UPDATE SET
            p256dh = excluded.p256dh,
            auth = excluded.auth
        ''',
        (user_id, endpoint, p256dh, auth),
    )
    conn.commit()
    conn.close()

def delete_push_subscription(user_id: str, endpoint: str) -> bool:
    user_id = user_id.strip().lower()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "DELETE FROM push_subscriptions WHERE user_id = ? AND endpoint = ?",
        (user_id, endpoint),
    )
    deleted = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return deleted

def get_push_subscriptions_for_reminders() -> list[dict]:
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        '''
        SELECT s.user_id, s.endpoint, s.p256dh, s.auth, s.last_sent,
               COALESCE(r.inactivity_hours, 2.0),
               COALESCE(NULLIF(p.timezone, ''), 'UTC')
        FROM push_subscriptions s
        LEFT JOIN reminder_settings r ON r.user_id = s.user_id
        LEFT JOIN user_profiles p ON p.user_id = s.user_id
        WHERE COALESCE(r.enabled, 1) = 1
        ORDER BY s.user_id, s.endpoint
        '''
    )
    rows = cursor.fetchall()
    conn.close()
    return [
        {
            "user_id": row[0],
            "endpoint": row[1],
            "p256dh": row[2],
            "auth": row[3],
            "last_sent": row[4],
            "inactivity_hours": float(row[5]),
            "timezone": row[6],
        }
        for row in rows
    ]

def mark_push_subscription_sent(user_id: str, endpoint: str, timezone_name: str) -> None:
    now_str = _normalize_user_timestamp(None, timezone_name)
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE push_subscriptions SET last_sent = ? WHERE user_id = ? AND endpoint = ?",
        (now_str, user_id.strip().lower(), endpoint),
    )
    conn.commit()
    conn.close()

def delete_push_subscription_by_endpoint(endpoint: str) -> None:
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (endpoint,))
    conn.commit()
    conn.close()

def delete_intake_entries(entry_ids: list[int], user_id: str) -> int:
    user_id = user_id.strip().lower()
    if not entry_ids:
        return 0
    conn = get_connection()
    cursor = conn.cursor()
    placeholders = ",".join("?" for _ in entry_ids)
    cursor.execute(
        f"DELETE FROM water_intake WHERE user_id = ? AND id IN ({placeholders})",
        [user_id, *entry_ids],
    )
    affected = cursor.rowcount
    conn.commit()
    conn.close()
    return affected

def get_hydration_analytics(
    user_id: str,
    days: int = 30,
    timezone_name: str = None,
) -> dict:
    user_id = user_id.strip().lower()
    timezone_name = timezone_name or get_user_profile(user_id)["timezone"] or "UTC"
    today = datetime.now(ZoneInfo(validate_timezone(timezone_name))).date()
    conn = get_connection()
    cursor = conn.cursor()
    start_date = (today - timedelta(days=days - 1)).strftime("%Y-%m-%d")

    cursor.execute(
        '''
        SELECT substr(timestamp, 1, 10), SUM(intake_ml)
        FROM water_intake
        WHERE user_id = ? AND substr(timestamp, 1, 10) >= ?
        GROUP BY substr(timestamp, 1, 10)
        ORDER BY substr(timestamp, 1, 10)
        ''',
        (user_id, start_date),
    )
    daily = cursor.fetchall()

    cursor.execute(
        '''
        SELECT CAST(substr(timestamp, 12, 2) AS INTEGER), SUM(intake_ml)
        FROM water_intake
        WHERE user_id = ? AND substr(timestamp, 1, 10) >= ?
        GROUP BY CAST(substr(timestamp, 12, 2) AS INTEGER)
        ORDER BY 1
        ''',
        (user_id, start_date),
    )
    hourly = cursor.fetchall()

    cursor.execute(
        '''
        SELECT beverage_type, SUM(intake_ml)
        FROM water_intake
        WHERE user_id = ? AND substr(timestamp, 1, 10) >= ?
        GROUP BY beverage_type
        ORDER BY SUM(intake_ml) DESC
        ''',
        (user_id, start_date),
    )
    beverages = cursor.fetchall()
    conn.close()

    profile = get_user_profile(user_id)
    goal = int(profile.get("daily_goal_ml") or 2500)
    totals_by_date = {row[0]: int(row[1]) for row in daily}
    achieved_dates = {date for date, total in totals_by_date.items() if total >= goal}

    streak = 0
    cursor_date = today
    while cursor_date.strftime("%Y-%m-%d") in achieved_dates:
        streak += 1
        cursor_date -= timedelta(days=1)

    longest_streak = 0
    run = 0
    previous = None
    for date_str in sorted(totals_by_date):
        date_value = datetime.strptime(date_str, "%Y-%m-%d").date()
        if total := totals_by_date.get(date_str):
            if total >= goal:
                if previous is None or date_value == previous + timedelta(days=1):
                    run += 1
                else:
                    run = 1
                longest_streak = max(longest_streak, run)
                previous = date_value
            else:
                run = 0
                previous = None

    return {
        "daily": [{"date": date, "total_ml": total} for date, total in daily],
        "hourly": [{"hour": hour, "total_ml": total} for hour, total in hourly],
        "beverages": [{"beverage": beverage, "total_ml": total} for beverage, total in beverages],
        "current_streak": streak,
        "longest_streak": longest_streak,
        "goal_completion_days": len(achieved_dates),
        "average_ml": round(sum(totals_by_date.values()) / max(len(totals_by_date), 1)),
    }

def delete_intake_entry(entry_id: int, user_id: str) -> bool:
    """Delete an intake log entry for a specific user."""
    user_id = user_id.strip().lower()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute('''
        DELETE FROM water_intake WHERE id = ? AND user_id = ?
    ''', (entry_id, user_id))
    affected = cursor.rowcount
    conn.commit()
    conn.close()
    return affected > 0

def get_last_intake(user_id: str) -> dict:
    """Retrieve the most recent intake entry for the user."""
    user_id = user_id.strip().lower()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT id, intake_ml, beverage_type, timestamp FROM water_intake
        WHERE user_id = ?
        ORDER BY timestamp DESC, id DESC
        LIMIT 1
    ''', (user_id,))
    row = cursor.fetchone()
    conn.close()
    if row:
        return {
            "id": row[0],
            "intake_ml": row[1],
            "beverage_type": row[2],
            "timestamp": row[3]
        }
    return None

def set_system_setting(key: str, value: str):
    """Save a system setting key/value."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute('''
        INSERT INTO system_settings (key, value)
        VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
    ''', (key, str(value)))
    conn.commit()
    conn.close()

def get_system_setting(key: str, default: str = "") -> str:
    """Get a system setting value."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT value FROM system_settings WHERE key = ?", (key,))
    row = cursor.fetchone()
    conn.close()
    return row[0] if row and row[0] is not None else default

def log_email_dispatch(user_id: str, recipient: str, subject: str, body: str, status: str, error_message: str = None) -> int:
    """Record an email dispatch attempt."""
    is_pg = _is_postgres()
    conn = get_connection()
    cursor = conn.cursor()
    now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    sql = '''
        INSERT INTO email_logs (user_id, recipient_email, subject, body, status, error_message, timestamp)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    '''
    if is_pg:
        sql += " RETURNING id"
    cursor.execute(sql, (user_id.strip().lower(), recipient.strip(), subject, body, status, error_message, now_str))
    inserted_row = cursor.fetchone() if is_pg else None
    conn.commit()
    log_id = int(inserted_row[0]) if is_pg else cursor.lastrowid
    conn.close()
    return log_id

def get_email_logs(user_id: str, limit: int = 15):
    """Retrieve recent email dispatch attempts for user."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT id, recipient_email, subject, body, status, error_message, timestamp
        FROM email_logs
        WHERE user_id = ?
        ORDER BY timestamp DESC, id DESC
        LIMIT ?
    ''', (user_id.strip().lower(), limit))
    rows = cursor.fetchall()
    conn.close()
    return rows

def get_user_reminder_setting(user_id: str) -> dict:
    """Retrieve automated reminder settings for user."""
    user_id = user_id.strip().lower()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT enabled, inactivity_hours, last_sent, wake_hour, sleep_hour,
               weekday_start, weekday_end, snooze_until, travel_mode
        FROM reminder_settings
        WHERE user_id = ?
    ''', (user_id,))
    row = cursor.fetchone()
    conn.close()
    if row:
        return {
            "enabled": bool(row[0]),
            "inactivity_hours": float(row[1]) if row[1] else 2.0,
            "last_sent": row[2],
            "wake_hour": int(row[3] or 7),
            "sleep_hour": int(row[4] or 22),
            "weekday_start": row[5] or "",
            "weekday_end": row[6] or "",
            "snooze_until": row[7],
            "travel_mode": bool(row[8]),
        }
    return {
        "enabled": True,
        "inactivity_hours": 2.0,
        "last_sent": None,
        "wake_hour": 7,
        "sleep_hour": 22,
        "weekday_start": "",
        "weekday_end": "",
        "snooze_until": None,
        "travel_mode": False,
    }

def set_user_reminder_setting(
    user_id: str,
    enabled: bool,
    inactivity_hours: float,
    wake_hour: int = 7,
    sleep_hour: int = 22,
    weekday_start: str = "",
    weekday_end: str = "",
    snooze_until: str = None,
    travel_mode: bool = False,
):
    """Save automated reminder configuration for user."""
    user_id = user_id.strip().lower()
    conn = get_connection()
    cursor = conn.cursor()
    now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    cursor.execute('''
        INSERT INTO reminder_settings (
            user_id, enabled, inactivity_hours, wake_hour, sleep_hour,
            weekday_start, weekday_end, snooze_until, travel_mode, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            enabled = excluded.enabled,
            inactivity_hours = excluded.inactivity_hours,
            wake_hour = excluded.wake_hour,
            sleep_hour = excluded.sleep_hour,
            weekday_start = excluded.weekday_start,
            weekday_end = excluded.weekday_end,
            snooze_until = excluded.snooze_until,
            travel_mode = excluded.travel_mode,
            updated_at = excluded.updated_at
    ''', (
        user_id,
        1 if enabled else 0,
        inactivity_hours,
        wake_hour,
        sleep_hour,
        weekday_start,
        weekday_end,
        snooze_until,
        1 if travel_mode else 0,
        now_str,
    ))
    conn.commit()
    conn.close()

def update_last_reminder_sent(user_id: str, timezone_name: str = "UTC"):
    """Update last reminder dispatch timestamp."""
    user_id = user_id.strip().lower()
    conn = get_connection()
    cursor = conn.cursor()
    now_str = _normalize_user_timestamp(None, timezone_name)
    cursor.execute('''
        UPDATE reminder_settings SET last_sent = ? WHERE user_id = ?
    ''', (now_str, user_id))
    conn.commit()
    conn.close()

def get_all_active_reminder_users() -> list[dict]:
    """Retrieve all users with active reminders and valid email addresses."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT u.username, u.email, COALESCE(r.enabled, 1) AS enabled,
               COALESCE(r.inactivity_hours, 2.0) AS inactivity_hours, r.last_sent,
               COALESCE(r.wake_hour, 7), COALESCE(r.sleep_hour, 22),
               r.weekday_start, r.weekday_end, r.snooze_until,
               COALESCE(r.travel_mode, 0), COALESCE(NULLIF(p.timezone, ''), 'UTC')
        FROM users u
        LEFT JOIN reminder_settings r ON u.username = r.user_id
        LEFT JOIN user_profiles p ON u.username = p.user_id
        WHERE u.email IS NOT NULL AND u.email != '' AND COALESCE(r.enabled, 1) = 1
    ''')
    rows = cursor.fetchall()
    conn.close()
    result = []
    for r in rows:
        result.append({
            "user_id": r[0],
            "email": r[1],
            "enabled": bool(r[2]),
            "inactivity_hours": float(r[3]),
            "last_sent": r[4],
            "wake_hour": int(r[5]),
            "sleep_hour": int(r[6]),
            "weekday_start": r[7] or "",
            "weekday_end": r[8] or "",
            "snooze_until": r[9],
            "travel_mode": bool(r[10]),
            "timezone": r[11],
        })
    return result


def create_hydration_challenge(
    user_id: str,
    name: str,
    display_name: str,
    duration_days: int = 7,
) -> dict:
    user_id = user_id.strip().lower()
    clean_name = name.strip()
    clean_display_name = display_name.strip()
    if not 3 <= len(clean_name) <= 60:
        raise ValueError("Challenge name must be between 3 and 60 characters.")
    if not 1 <= len(clean_display_name) <= 24:
        raise ValueError("Display name must be between 1 and 24 characters.")
    if duration_days not in (7, 14, 30):
        raise ValueError("Challenge duration must be 7, 14, or 30 days.")

    timezone_name = get_user_profile(user_id)["timezone"] or "UTC"
    start_date = datetime.now(ZoneInfo(timezone_name)).date().isoformat()
    is_pg = _is_postgres()
    conn = get_connection()
    cursor = conn.cursor()
    for _ in range(5):
        invite_code = secrets.token_urlsafe(6).replace("-", "").replace("_", "").upper()
        try:
            sql = '''
                INSERT INTO hydration_challenges
                    (name, creator_user_id, invite_code, start_date, duration_days)
                VALUES (?, ?, ?, ?, ?)
            '''
            if is_pg:
                sql += " RETURNING id"
            cursor.execute(
                sql,
                (clean_name, user_id, invite_code, start_date, duration_days),
            )
            challenge_id = int(cursor.fetchone()[0]) if is_pg else cursor.lastrowid
            cursor.execute(
                '''
                INSERT INTO hydration_challenge_members
                    (challenge_id, user_id, display_name, joined_date)
                VALUES (?, ?, ?, ?)
                ''',
                (challenge_id, user_id, clean_display_name, start_date),
            )
            conn.commit()
            conn.close()
            return {
                "id": challenge_id,
                "name": clean_name,
                "invite_code": invite_code,
                "start_date": start_date,
                "duration_days": duration_days,
            }
        except DB_INTEGRITY_ERRORS:
            conn.rollback()
    conn.close()
    raise sqlite3.IntegrityError("Could not create a unique challenge invite code.")


def join_hydration_challenge(
    user_id: str,
    invite_code: str,
    display_name: str,
) -> bool:
    user_id = user_id.strip().lower()
    clean_display_name = display_name.strip()
    if not 1 <= len(clean_display_name) <= 24:
        raise ValueError("Display name must be between 1 and 24 characters.")
    timezone_name = get_user_profile(user_id)["timezone"] or "UTC"
    joined_date = datetime.now(ZoneInfo(timezone_name)).date().isoformat()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        '''
        SELECT id, start_date, duration_days
        FROM hydration_challenges
        WHERE invite_code = ?
        ''',
        (invite_code.strip().upper(),),
    )
    challenge = cursor.fetchone()
    if not challenge:
        conn.close()
        return False
    end_date = (
        datetime.strptime(challenge[1], "%Y-%m-%d").date()
        + timedelta(days=int(challenge[2]) - 1)
    ).isoformat()
    if joined_date > end_date:
        conn.close()
        return False
    cursor.execute(
        '''
        INSERT INTO hydration_challenge_members
            (challenge_id, user_id, display_name, joined_date)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(challenge_id, user_id) DO UPDATE SET
            display_name = excluded.display_name
        ''',
        (challenge[0], user_id, clean_display_name, joined_date),
    )
    conn.commit()
    conn.close()
    return True


def get_user_challenges(user_id: str) -> list[dict]:
    user_id = user_id.strip().lower()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        '''
        SELECT c.id, c.name, c.creator_user_id, c.invite_code, c.start_date,
               c.duration_days, m.display_name
        FROM hydration_challenges c
        JOIN hydration_challenge_members m ON m.challenge_id = c.id
        WHERE m.user_id = ?
        ORDER BY c.start_date DESC, c.id DESC
        ''',
        (user_id,),
    )
    rows = cursor.fetchall()
    conn.close()
    today = datetime.now(
        ZoneInfo(get_user_profile(user_id)["timezone"] or "UTC")
    ).date()
    result = []
    for row in rows:
        end_date = (
            datetime.strptime(row[4], "%Y-%m-%d").date()
            + timedelta(days=int(row[5]) - 1)
        )
        result.append({
            "id": row[0],
            "name": row[1],
            "creator_user_id": row[2],
            "invite_code": row[3],
            "start_date": row[4],
            "end_date": end_date.isoformat(),
            "duration_days": int(row[5]),
            "display_name": row[6],
            "active": datetime.strptime(row[4], "%Y-%m-%d").date() <= today <= end_date,
        })
    return result


def get_challenge_progress(user_id: str, challenge_id: int) -> list[dict]:
    user_id = user_id.strip().lower()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        '''
        SELECT c.start_date, c.duration_days, m.user_id, m.display_name,
               m.joined_date, COALESCE(p.daily_goal_ml, 2500)
        FROM hydration_challenges c
        JOIN hydration_challenge_members viewer
            ON viewer.challenge_id = c.id AND viewer.user_id = ?
        JOIN hydration_challenge_members m ON m.challenge_id = c.id
        LEFT JOIN user_profiles p ON p.user_id = m.user_id
        WHERE c.id = ?
        ORDER BY m.display_name COLLATE NOCASE
        ''',
        (user_id, challenge_id),
    )
    members = cursor.fetchall()
    if not members:
        conn.close()
        return []

    today = datetime.now(
        ZoneInfo(get_user_profile(user_id)["timezone"] or "UTC")
    ).date()
    result = []
    for start_text, duration_days, member_id, display_name, joined_text, goal_ml in members:
        challenge_start = datetime.strptime(start_text, "%Y-%m-%d").date()
        challenge_end = challenge_start + timedelta(days=int(duration_days) - 1)
        if today < challenge_start:
            elapsed_days = 0
            total_ml = 0
        else:
            effective_start = max(challenge_start, datetime.strptime(joined_text, "%Y-%m-%d").date())
            effective_end = min(today, challenge_end)
            elapsed_days = max(0, (effective_end - effective_start).days + 1)
            if elapsed_days:
                cursor.execute(
                    '''
                    SELECT COALESCE(SUM(intake_ml), 0)
                    FROM water_intake
                    WHERE user_id = ? AND substr(timestamp, 1, 10) BETWEEN ? AND ?
                    ''',
                    (member_id, effective_start.isoformat(), effective_end.isoformat()),
                )
                total_ml = int(cursor.fetchone()[0])
            else:
                total_ml = 0
        target_ml = int(goal_ml or 2500) * elapsed_days
        progress = round(min(100.0, total_ml * 100.0 / target_ml), 1) if target_ml else 0.0
        result.append({"display_name": display_name, "goal_progress_pct": progress})
    conn.close()
    return result


def export_user_data(user_id: str) -> dict:
    user_id = user_id.strip().lower()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        '''
        SELECT intake_ml, beverage_type, timestamp, COALESCE(notes, '')
        FROM water_intake WHERE user_id = ?
        ORDER BY timestamp, id
        ''',
        (user_id,),
    )
    intake = [
        {
            "intake_ml": row[0],
            "beverage_type": row[1],
            "timestamp": row[2],
            "notes": row[3],
        }
        for row in cursor.fetchall()
    ]
    cursor.execute(
        '''
        SELECT recipient_email, subject, body, status, error_message, timestamp
        FROM email_logs WHERE user_id = ?
        ORDER BY timestamp, id
        ''',
        (user_id,),
    )
    email_logs = [
        {
            "recipient_email": row[0],
            "subject": row[1],
            "body": row[2],
            "status": row[3],
            "error_message": row[4],
            "timestamp": row[5],
        }
        for row in cursor.fetchall()
    ]
    cursor.execute(
        '''
        SELECT c.name, c.start_date, c.duration_days, m.display_name
        FROM hydration_challenges c
        JOIN hydration_challenge_members m ON m.challenge_id = c.id
        WHERE m.user_id = ?
        ORDER BY c.start_date
        ''',
        (user_id,),
    )
    challenges = [
        {"name": row[0], "start_date": row[1], "duration_days": row[2], "display_name": row[3]}
        for row in cursor.fetchall()
    ]
    conn.close()
    return {
        "username": user_id,
        "profile": get_user_profile(user_id),
        "appearance_settings": get_appearance_settings(user_id),
        "reminder_settings": get_user_reminder_setting(user_id),
        "intake_history": intake,
        "email_delivery_history": email_logs,
        "challenges": challenges,
        "exported_at": datetime.now().isoformat(timespec="seconds"),
    }


def delete_user_account(user_id: str) -> bool:
    user_id = user_id.strip().lower()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM hydration_challenges WHERE creator_user_id = ?", (user_id,))
    challenge_ids = [row[0] for row in cursor.fetchall()]
    if challenge_ids:
        placeholders = ",".join("?" for _ in challenge_ids)
        cursor.execute(
            f"DELETE FROM hydration_challenge_members WHERE challenge_id IN ({placeholders})",
            challenge_ids,
        )
        cursor.execute(
            f"DELETE FROM hydration_challenges WHERE id IN ({placeholders})",
            challenge_ids,
        )
    cursor.execute("DELETE FROM hydration_challenge_members WHERE user_id = ?", (user_id,))
    cursor.execute("DELETE FROM water_intake WHERE user_id = ?", (user_id,))
    cursor.execute("DELETE FROM email_logs WHERE user_id = ?", (user_id,))
    cursor.execute("DELETE FROM reminder_settings WHERE user_id = ?", (user_id,))
    cursor.execute("DELETE FROM appearance_settings WHERE user_id = ?", (user_id,))
    cursor.execute("DELETE FROM push_subscriptions WHERE user_id = ?", (user_id,))
    cursor.execute("DELETE FROM user_profiles WHERE user_id = ?", (user_id,))
    cursor.execute("DELETE FROM users WHERE username = ?", (user_id,))
    deleted = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return deleted


# Ensure table setup and migrations on import
create_table()
