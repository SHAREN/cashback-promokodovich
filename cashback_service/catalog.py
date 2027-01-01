#!/usr/bin/env python3
"""Cashback Промокодович — shared SQLite catalog. No agent runtime is imported."""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

# Shared, private runtime settings for direct CLI, scheduled jobs and editor.
# The file is optional for fresh synthetic installs; explicit environment settings win.
CONFIG_KEYS = {
    "CASHBACK_STATE_DIR", "CASHBACK_HERMES_HOME", "CASHBACK_WEB_DATA", "CASHBACK_HELPER_ROOT",
    "CASHBACK_TIMEZONE", "CASHBACK_DEFAULT_PROFILE", "CASHBACK_PROFILES_JSON",
    "CASHBACK_ORIGIN", "CASHBACK_AUTH_FILE", "CASHBACK_API_PORT",
}
def load_runtime_config() -> dict[str, str]:
    location = Path(os.environ.get("CASHBACK_HERMES_HOME", str(Path.home() / ".hermes")))
    explicit = os.environ.get("CASHBACK_CONFIG_FILE")
    state = Path(os.environ.get("CASHBACK_STATE_DIR", location / "cashback-promokodovich"))
    path = Path(explicit) if explicit else state / "runtime-config.json"
    if not path.is_file():
        if explicit:
            raise ValueError("Explicit runtime configuration file is missing")
        return {}
    if os.name == "posix" and path.stat().st_mode & 0o077:
        raise ValueError("Runtime configuration must be owner-only")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or set(data).difference(CONFIG_KEYS) or any(not isinstance(v, str) for v in data.values()):
        raise ValueError("Invalid runtime configuration schema")
    return data


RUNTIME_CONFIG = load_runtime_config()
def setting(key: str, default: str) -> str:
    return os.environ.get(key, RUNTIME_CONFIG.get(key, default))


HOME = Path(setting("CASHBACK_HERMES_HOME", str(Path.home() / ".hermes")))
STATE_DIR = Path(setting("CASHBACK_STATE_DIR", str(HOME / "cashback-promokodovich")))
DEFAULT_DB = STATE_DIR / "cashback.sqlite3"
WEB_DATA_PATH = Path(setting("CASHBACK_WEB_DATA", str(STATE_DIR / "data.json")))
TZ = ZoneInfo(setting("CASHBACK_TIMEZONE", "UTC"))
DEFAULT_PERSON_KEY = setting("CASHBACK_DEFAULT_PROFILE", "primary")
SEED_PROFILES = json.loads(setting("CASHBACK_PROFILES_JSON", '[["primary","Profile 1","primary"],["secondary","Profile 2","secondary"]]'))
if (not isinstance(SEED_PROFILES, list) or not SEED_PROFILES or
    any(not isinstance(p, list) or len(p) != 3 or
        any(not isinstance(v, str) or not v for v in p) or
        not re.fullmatch(r"[a-zA-Z0-9_-]+", p[0]) for p in SEED_PROFILES)):
    raise ValueError("Invalid configured profiles")
if len({p[0] for p in SEED_PROFILES}) != len(SEED_PROFILES) or DEFAULT_PERSON_KEY not in {p[0] for p in SEED_PROFILES}:
    raise ValueError("Invalid default or duplicate profiles")


SEED_BANKS = [
    ("vtb", "ВТБ", ["втб", "vtb"], "rubles"),
    ("alfa", "Альфа-Банк", ["альфа", "альфа-банк", "alfa", "alfabank"], "rubles"),
    ("sber", "Сбербанк", ["сбер", "сбербанк", "sber", "sberbank"], "points"),
    ("ozon", "Ozon Банк", ["озон", "озон банк", "ozon", "ozon банк", "ozon bank"], "rubles"),
]


def now_iso() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower().replace("ё", "е"))


def slugify(text: str) -> str:
    base = norm(text)
    translit = str.maketrans({
        "а":"a","б":"b","в":"v","г":"g","д":"d","е":"e","ж":"zh","з":"z","и":"i","й":"y",
        "к":"k","л":"l","м":"m","н":"n","о":"o","п":"p","р":"r","с":"s","т":"t","у":"u",
        "ф":"f","х":"h","ц":"c","ч":"ch","ш":"sh","щ":"sch","ъ":"","ы":"y","ь":"","э":"e","ю":"yu","я":"ya"
    })
    base = base.translate(translit)
    base = re.sub(r"[^a-z0-9]+", "-", base).strip("-")
    return base or "bank"


def valid_month(value: str | None) -> str:
    if not value:
        return datetime.now(TZ).strftime("%Y-%m")
    if not re.fullmatch(r"\d{4}-\d{2}", value):
        raise ValueError("Месяц должен быть в формате YYYY-MM")
    year, month = map(int, value.split("-"))
    if not 1 <= month <= 12 or year < 2000:
        raise ValueError("Некорректный месяц")
    return value


def ru_month(period: str) -> str:
    names = ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"]
    y, m = map(int, period.split("-"))
    return f"{names[m-1]} {y}"


def ru_month_genitive(period: str) -> str:
    names = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]
    y, m = map(int, period.split("-"))
    return f"{names[m-1]} {y}"


def week_period(on_date: date) -> str:
    year, week, _ = on_date.isocalendar()
    return f"{year:04d}-W{week:02d}"


def week_bounds(period: str) -> tuple[date, date]:
    match = re.fullmatch(r"([0-9]{4})-W([0-9]{2})", period)
    if not match or int(match[1]) < 2000:
        raise ValueError("Неделя должна быть в формате YYYY-Www или current")
    start = date.fromisocalendar(int(match[1]), int(match[2]), 1)
    return start, date.fromordinal(min(start.toordinal() + 6, date.max.toordinal()))


def selected_period(month: str | None, week: str | None) -> str:
    if week is None:
        return valid_month(month)
    if week == "current":
        return week_period(datetime.now(TZ).date())
    week_bounds(week)
    return week


def period_label(period: str) -> str:
    if "-W" not in period:
        return ru_month(period)
    start, end = week_bounds(period)
    return f"неделя {start:%d.%m.%Y}–{end:%d.%m.%Y}"


def require_alfa_week(bank: sqlite3.Row, period: str) -> None:
    week_bounds(period)
    if bank["slug"] != "alfa":
        raise ValueError("Недельный выбор доступен только для Альфы, не Апельсинки")


def add_period_arguments(command: argparse.ArgumentParser) -> None:
    group = command.add_mutually_exclusive_group()
    group.add_argument("--month")
    group.add_argument("--week")


def weekly_missing(conn: sqlite3.Connection, person_key: str, period: str) -> list[str]:
    return [
        bank["name"] for bank in profile_banks(conn, person_key)
        if bank["slug"] == "alfa"
        and conn.execute("SELECT 1 FROM weekly_banks WHERE person_key=? AND bank_id=?",
                         (person_key, bank["id"])).fetchone()
        and conn.execute("SELECT count(*) FROM cashbacks WHERE person_key=? AND bank_id=? AND period=?",
                         (person_key, bank["id"], period)).fetchone()[0] != 1
    ]


def add_week_choice(conn: sqlite3.Connection, person_key: str, bank: sqlite3.Row, period: str,
                    entry: dict[str, Any], source_type: str, source_ref: str) -> None:
    require_alfa_week(bank, period)
    with conn:
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        current = conn.execute("SELECT category_key FROM cashbacks WHERE person_key=? AND bank_id=? AND period=?",
                               (person_key, bank["id"], period)).fetchall()
        if current and (len(current) != 1 or current[0]["category_key"] != norm(str(entry["category"]))):
            raise ValueError("Выбор на неделю уже сохранён; для явной замены используй replace-json --week")
        upsert_cashback(conn, person_key, bank["id"], period, entry, source_type, source_ref)
        set_month_complete(conn, person_key, bank["id"], period, True)


def replace_week(conn: sqlite3.Connection, person_key: str, bank_name: str, period: str,
                 entries: list[dict[str, Any]], source_type: str, source_ref: str) -> int:
    bank = resolve_bank(conn, bank_name)
    require_alfa_week(bank, period)
    if not isinstance(entries, list) or len(entries) != 1 or not isinstance(entries[0], dict):
        raise ValueError("За неделю сохраняется ровно одна явно выбранная категория")
    with conn:
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM cashbacks WHERE person_key=? AND bank_id=? AND period=?",
                     (person_key, bank["id"], period))
        upsert_cashback(conn, person_key, bank["id"], period, entries[0], source_type, source_ref)
        set_month_complete(conn, person_key, bank["id"], period, True)
    return 1


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    init_db(conn)
    return conn


def table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def migrate_person_scope(conn: sqlite3.Connection) -> None:
    if "person_key" not in table_columns(conn, "cashbacks"):
        conn.executescript(
            f"""
            ALTER TABLE cashbacks RENAME TO cashbacks_legacy_person;
            CREATE TABLE cashbacks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                person_key TEXT NOT NULL REFERENCES profiles(person_key) ON DELETE CASCADE,
                bank_id INTEGER NOT NULL REFERENCES banks(id) ON DELETE CASCADE,
                period TEXT NOT NULL,
                category TEXT NOT NULL,
                category_key TEXT NOT NULL,
                cashback TEXT NOT NULL DEFAULT '',
                limit_text TEXT NOT NULL DEFAULT '',
                conditions TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                source_type TEXT NOT NULL DEFAULT 'manual',
                source_ref TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(person_key, bank_id, period, category_key)
            );
            INSERT INTO cashbacks(
                id,person_key,bank_id,period,category,category_key,cashback,limit_text,conditions,note,
                source_type,source_ref,created_at,updated_at
            )
            SELECT
                id,'{DEFAULT_PERSON_KEY}',bank_id,period,category,category_key,cashback,limit_text,conditions,note,
                source_type,source_ref,created_at,updated_at
            FROM cashbacks_legacy_person;
            DROP TABLE cashbacks_legacy_person;
            """
        )

    if "person_key" not in table_columns(conn, "bank_month_status"):
        conn.executescript(
            f"""
            ALTER TABLE bank_month_status RENAME TO bank_month_status_legacy_person;
            CREATE TABLE bank_month_status (
                person_key TEXT NOT NULL REFERENCES profiles(person_key) ON DELETE CASCADE,
                bank_id INTEGER NOT NULL REFERENCES banks(id) ON DELETE CASCADE,
                period TEXT NOT NULL,
                complete INTEGER NOT NULL DEFAULT 0,
                completed_at TEXT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (person_key, bank_id, period)
            );
            INSERT INTO bank_month_status(person_key,bank_id,period,complete,completed_at,updated_at)
            SELECT '{DEFAULT_PERSON_KEY}',bank_id,period,complete,completed_at,updated_at
            FROM bank_month_status_legacy_person;
            DROP TABLE bank_month_status_legacy_person;
            """
        )

    if "person_key" not in table_columns(conn, "bank_month_tasks"):
        conn.executescript(
            f"""
            ALTER TABLE bank_month_tasks RENAME TO bank_month_tasks_legacy_person;
            CREATE TABLE bank_month_tasks (
                person_key TEXT NOT NULL REFERENCES profiles(person_key) ON DELETE CASCADE,
                bank_id INTEGER NOT NULL REFERENCES banks(id) ON DELETE CASCADE,
                period TEXT NOT NULL,
                task_ref TEXT NOT NULL DEFAULT '',
                task_title TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (person_key, bank_id, period)
            );
            INSERT INTO bank_month_tasks(person_key,bank_id,period,task_ref,task_title,status,created_at,updated_at)
            SELECT '{DEFAULT_PERSON_KEY}',bank_id,period,task_ref,task_title,status,created_at,updated_at
            FROM bank_month_tasks_legacy_person;
            DROP TABLE bank_month_tasks_legacy_person;
            """
        )

    if "person_key" not in table_columns(conn, "monthly_tasks"):
        conn.executescript(
            f"""
            ALTER TABLE monthly_tasks RENAME TO monthly_tasks_legacy_person;
            CREATE TABLE monthly_tasks (
                person_key TEXT NOT NULL REFERENCES profiles(person_key) ON DELETE CASCADE,
                period TEXT NOT NULL,
                task_title TEXT NOT NULL,
                task_ref TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'created',
                created_at TEXT NOT NULL,
                PRIMARY KEY (person_key, period)
            );
            INSERT INTO monthly_tasks(person_key,period,task_title,task_ref,status,created_at)
            SELECT '{DEFAULT_PERSON_KEY}',period,task_title,task_ref,status,created_at
            FROM monthly_tasks_legacy_person;
            DROP TABLE monthly_tasks_legacy_person;
            """
        )

    if "person_key" not in table_columns(conn, "daily_notifications"):
        conn.executescript(
            f"""
            ALTER TABLE daily_notifications RENAME TO daily_notifications_legacy_person;
            CREATE TABLE daily_notifications (
                person_key TEXT NOT NULL REFERENCES profiles(person_key) ON DELETE CASCADE,
                period TEXT NOT NULL,
                notification_date TEXT NOT NULL,
                sent_at TEXT NOT NULL,
                PRIMARY KEY (person_key, period, notification_date)
            );
            INSERT INTO daily_notifications(person_key,period,notification_date,sent_at)
            SELECT '{DEFAULT_PERSON_KEY}',period,notification_date,sent_at
            FROM daily_notifications_legacy_person;
            DROP TABLE daily_notifications_legacy_person;
            """
        )

    conn.execute("CREATE INDEX IF NOT EXISTS idx_cashbacks_period ON cashbacks(person_key,period)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cashbacks_bank_period ON cashbacks(person_key,bank_id,period)")


def init_db(conn: sqlite3.Connection) -> None:
    # Do not silently seed the public sample identities into an existing deployment.
    if table_columns(conn, "profiles"):
        existing = {row["person_key"] for row in conn.execute("SELECT person_key FROM profiles")}
        configured = {key for key, _, _ in SEED_PROFILES}
        if existing and not existing.issubset(configured):
            raise ValueError("Configured profile identities do not match existing database")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS profiles (
            person_key TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            hermes_key TEXT NOT NULL UNIQUE,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS banks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL UNIQUE,
            active INTEGER NOT NULL DEFAULT 1,
            reward_type TEXT NOT NULL DEFAULT 'rubles',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS bank_aliases (
            bank_id INTEGER NOT NULL REFERENCES banks(id) ON DELETE CASCADE,
            alias TEXT NOT NULL UNIQUE,
            PRIMARY KEY (bank_id, alias)
        );
        CREATE TABLE IF NOT EXISTS cashbacks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            person_key TEXT NOT NULL REFERENCES profiles(person_key) ON DELETE CASCADE,
            bank_id INTEGER NOT NULL REFERENCES banks(id) ON DELETE CASCADE,
            period TEXT NOT NULL,
            category TEXT NOT NULL,
            category_key TEXT NOT NULL,
            cashback TEXT NOT NULL DEFAULT '',
            limit_text TEXT NOT NULL DEFAULT '',
            conditions TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            source_type TEXT NOT NULL DEFAULT 'manual',
            source_ref TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(person_key, bank_id, period, category_key)
        );
        CREATE TABLE IF NOT EXISTS monthly_tasks (
            person_key TEXT NOT NULL REFERENCES profiles(person_key) ON DELETE CASCADE,
            period TEXT NOT NULL,
            task_title TEXT NOT NULL,
            task_ref TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'created',
            created_at TEXT NOT NULL,
            PRIMARY KEY (person_key, period)
        );
        CREATE TABLE IF NOT EXISTS bank_month_status (
            person_key TEXT NOT NULL REFERENCES profiles(person_key) ON DELETE CASCADE,
            bank_id INTEGER NOT NULL REFERENCES banks(id) ON DELETE CASCADE,
            period TEXT NOT NULL,
            complete INTEGER NOT NULL DEFAULT 0,
            completed_at TEXT,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (person_key, bank_id, period)
        );
        CREATE TABLE IF NOT EXISTS bank_month_tasks (
            person_key TEXT NOT NULL REFERENCES profiles(person_key) ON DELETE CASCADE,
            bank_id INTEGER NOT NULL REFERENCES banks(id) ON DELETE CASCADE,
            period TEXT NOT NULL,
            task_ref TEXT NOT NULL DEFAULT '',
            task_title TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (person_key, bank_id, period)
        );
        CREATE TABLE IF NOT EXISTS daily_notifications (
            person_key TEXT NOT NULL REFERENCES profiles(person_key) ON DELETE CASCADE,
            period TEXT NOT NULL,
            notification_date TEXT NOT NULL,
            sent_at TEXT NOT NULL,
            PRIMARY KEY (person_key, period, notification_date)
        );
        CREATE TABLE IF NOT EXISTS weekly_banks (
            person_key TEXT NOT NULL REFERENCES profiles(person_key) ON DELETE CASCADE,
            bank_id INTEGER NOT NULL REFERENCES banks(id) ON DELETE CASCADE,
            PRIMARY KEY (person_key, bank_id)
        );
        CREATE TABLE IF NOT EXISTS profile_banks (
            person_key TEXT NOT NULL REFERENCES profiles(person_key) ON DELETE CASCADE,
            bank_id INTEGER NOT NULL REFERENCES banks(id) ON DELETE CASCADE,
            active INTEGER NOT NULL DEFAULT 1,
            reward_type TEXT DEFAULT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (person_key, bank_id)
        );
        """
    )
    ts = now_iso()
    for person_key, name, hermes_key in SEED_PROFILES:
        conn.execute(
            "INSERT INTO profiles(person_key,name,hermes_key,active,created_at,updated_at) VALUES(?,?,?,1,?,?) "
            "ON CONFLICT(person_key) DO UPDATE SET name=excluded.name,hermes_key=excluded.hermes_key,updated_at=excluded.updated_at",
            (person_key, name, hermes_key, ts, ts),
        )

    migrate_person_scope(conn)

    profile_bank_columns = {row["name"] for row in conn.execute("PRAGMA table_info(profile_banks)")}
    if "reward_type" not in profile_bank_columns:
        conn.execute("ALTER TABLE profile_banks ADD COLUMN reward_type TEXT DEFAULT NULL")

    bank_columns = {row["name"] for row in conn.execute("PRAGMA table_info(banks)")}
    if "reward_type" not in bank_columns:
        conn.execute("ALTER TABLE banks ADD COLUMN reward_type TEXT NOT NULL DEFAULT 'rubles'")
    for slug, name, aliases, reward_type in SEED_BANKS:
        conn.execute(
            "INSERT INTO banks(slug,name,active,reward_type,created_at,updated_at) VALUES(?,?,1,?,?,?) "
            "ON CONFLICT(slug) DO UPDATE SET name=excluded.name, updated_at=excluded.updated_at",
            (slug, name, reward_type, ts, ts),
        )
        bank_id = conn.execute("SELECT id FROM banks WHERE slug=?", (slug,)).fetchone()["id"]
        for alias in aliases + [name]:
            try:
                conn.execute("INSERT OR IGNORE INTO bank_aliases(bank_id,alias) VALUES(?,?)", (bank_id, norm(alias)))
            except sqlite3.IntegrityError:
                pass

    default_has_profile_banks = conn.execute(
        "SELECT 1 FROM profile_banks WHERE person_key=? LIMIT 1", (DEFAULT_PERSON_KEY,)
    ).fetchone()
    if not default_has_profile_banks:
        conn.execute(
            """
            INSERT OR IGNORE INTO profile_banks(person_key,bank_id,active,created_at,updated_at)
            SELECT ?,id,active,?,? FROM banks
            """,
            (DEFAULT_PERSON_KEY, ts, ts),
        )
    conn.commit()


def resolve_profile(conn: sqlite3.Connection, value: str | None = None) -> sqlite3.Row:
    q = norm(value or DEFAULT_PERSON_KEY)
    row = conn.execute(
        "SELECT * FROM profiles WHERE lower(person_key)=? OR lower(name)=? OR lower(hermes_key)=? LIMIT 1",
        (q, q, q),
    ).fetchone()
    if not row:
        raise ValueError(f"Пользователь не найден: {value}")
    return row


def ensure_profile_bank(conn: sqlite3.Connection, person_key: str, bank_id: int) -> None:
    ts = now_iso()
    conn.execute(
        """
        INSERT INTO profile_banks(person_key,bank_id,active,created_at,updated_at)
        VALUES(?,?,1,?,?)
        ON CONFLICT(person_key,bank_id) DO UPDATE SET active=1,updated_at=excluded.updated_at
        """,
        (person_key, bank_id, ts, ts),
    )


def profile_banks(conn: sqlite3.Connection, person_key: str) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT b.*, COALESCE(pb.reward_type, b.reward_type) AS effective_reward_type
        FROM profile_banks pb
        JOIN banks b ON b.id=pb.bank_id
        WHERE pb.person_key=? AND pb.active=1 AND b.active=1
        ORDER BY b.id
        """,
        (person_key,),
    ).fetchall()


def resolve_bank(conn: sqlite3.Connection, value: str, *, create: bool = False) -> sqlite3.Row:
    q = norm(value)
    row = conn.execute(
        "SELECT b.* FROM banks b LEFT JOIN bank_aliases a ON a.bank_id=b.id "
        "WHERE lower(b.slug)=? OR lower(b.name)=? OR a.alias=? LIMIT 1",
        (q, q, q),
    ).fetchone()
    if row:
        return row
    if not create:
        raise ValueError(f"Банк не найден: {value}. Сначала добавьте его командой bank-add.")
    slug = slugify(value)
    base = slug
    n = 2
    while conn.execute("SELECT 1 FROM banks WHERE slug=?", (slug,)).fetchone():
        slug = f"{base}-{n}"
        n += 1
    ts = now_iso()
    cur = conn.execute("INSERT INTO banks(slug,name,active,created_at,updated_at) VALUES(?,?,1,?,?)", (slug, value.strip(), ts, ts))
    bank_id = cur.lastrowid
    conn.execute("INSERT OR IGNORE INTO bank_aliases(bank_id,alias) VALUES(?,?)", (bank_id, q))
    conn.commit()
    return conn.execute("SELECT * FROM banks WHERE id=?", (bank_id,)).fetchone()


def add_bank(
    conn: sqlite3.Connection,
    name: str,
    aliases: list[str],
    reward_type: str | None = None,
    person: str | None = None,
) -> sqlite3.Row:
    if reward_type is not None and reward_type not in {"rubles", "points"}:
        raise ValueError("Тип кэшбэка должен быть rubles или points")
    profile = resolve_profile(conn, person)
    bank = resolve_bank(conn, name, create=True)
    if reward_type is not None:
        conn.execute("UPDATE banks SET reward_type=?,updated_at=? WHERE id=?", (reward_type, now_iso(), bank["id"]))
    for alias in aliases:
        alias_n = norm(alias)
        existing = conn.execute("SELECT bank_id FROM bank_aliases WHERE alias=?", (alias_n,)).fetchone()
        if existing and existing["bank_id"] != bank["id"]:
            raise ValueError(f"Псевдоним «{alias}» уже принадлежит другому банку")
        conn.execute("INSERT OR IGNORE INTO bank_aliases(bank_id,alias) VALUES(?,?)", (bank["id"], alias_n))
    ensure_profile_bank(conn, profile["person_key"], bank["id"])
    conn.commit()
    return conn.execute("SELECT * FROM banks WHERE id=?", (bank["id"],)).fetchone()


def set_bank_reward_type(conn: sqlite3.Connection, bank_name: str, reward_type: str) -> None:
    if reward_type not in {"rubles", "points"}:
        raise ValueError("Тип кэшбэка должен быть rubles или points")
    bank = resolve_bank(conn, bank_name)
    conn.execute("UPDATE banks SET reward_type=?,updated_at=? WHERE id=?", (reward_type, now_iso(), bank["id"]))
    conn.commit()


def upsert_cashback(
    conn: sqlite3.Connection,
    person_key: str,
    bank_id: int,
    period: str,
    entry: dict[str, Any],
    source_type: str,
    source_ref: str,
) -> None:
    category = str(entry.get("category", "")).strip()
    if not category:
        raise ValueError("У каждой записи нужна категория")
    ensure_profile_bank(conn, person_key, bank_id)
    ts = now_iso()
    values = (
        person_key,
        bank_id,
        period,
        category,
        norm(category),
        str(entry.get("cashback", entry.get("rate", ""))).strip(),
        str(entry.get("limit", entry.get("limit_text", ""))).strip(),
        str(entry.get("conditions", "")).strip(),
        str(entry.get("note", "")).strip(),
        source_type,
        source_ref,
        ts,
        ts,
    )
    conn.execute(
        """
        INSERT INTO cashbacks(person_key,bank_id,period,category,category_key,cashback,limit_text,conditions,note,source_type,source_ref,created_at,updated_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(person_key,bank_id,period,category_key) DO UPDATE SET
          category=excluded.category,
          cashback=excluded.cashback,
          limit_text=excluded.limit_text,
          conditions=excluded.conditions,
          note=excluded.note,
          source_type=excluded.source_type,
          source_ref=excluded.source_ref,
          updated_at=excluded.updated_at
        """,
        values,
    )


def set_month_complete(conn: sqlite3.Connection, person_key: str, bank_id: int, period: str, complete: bool) -> None:
    ts = now_iso()
    ensure_profile_bank(conn, person_key, bank_id)
    conn.execute(
        """
        INSERT INTO bank_month_status(person_key,bank_id,period,complete,completed_at,updated_at)
        VALUES(?,?,?,?,?,?)
        ON CONFLICT(person_key,bank_id,period) DO UPDATE SET
          complete=excluded.complete,
          completed_at=excluded.completed_at,
          updated_at=excluded.updated_at
        """,
        (person_key, bank_id, period, 1 if complete else 0, ts if complete else None, ts),
    )


def month_is_complete(conn: sqlite3.Connection, person_key: str, bank_id: int, period: str) -> bool:
    row = conn.execute(
        "SELECT complete FROM bank_month_status WHERE person_key=? AND bank_id=? AND period=?",
        (person_key, bank_id, period),
    ).fetchone()
    return bool(row and row["complete"])


def replace_month(
    conn: sqlite3.Connection,
    person_key: str,
    bank_name: str,
    period: str,
    entries: list[dict[str, Any]],
    source_type: str,
    source_ref: str,
) -> int:
    bank = resolve_bank(conn, bank_name, create=False)
    if not isinstance(entries, list):
        raise ValueError("JSON должен содержать список записей")
    with conn:
        ensure_profile_bank(conn, person_key, bank["id"])
        conn.execute(
            "DELETE FROM cashbacks WHERE person_key=? AND bank_id=? AND period=?",
            (person_key, bank["id"], period),
        )
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError("Каждая запись должна быть JSON-объектом")
            upsert_cashback(conn, person_key, bank["id"], period, entry, source_type, source_ref)
        set_month_complete(conn, person_key, bank["id"], period, True)
    return len(entries)


def format_summary(conn: sqlite3.Connection, person_key: str, period: str, only_bank: str | None = None) -> str:
    profile = resolve_profile(conn, person_key)
    if only_bank:
        bank = resolve_bank(conn, only_bank)
        banks = [bank]
    else:
        banks = profile_banks(conn, profile["person_key"])
        banks = sorted(banks, key=lambda bank: (bank["reward_type"] == "points", bank["id"]))
    if "-W" in period:
        banks = [bank for bank in banks if bank["slug"] == "alfa"]
    lines = [f"Cashback Промокодович — {profile['name']} — {period_label(period)}"]
    last_reward_type = None
    for bank in banks:
        reward_type = bank["reward_type"] if "reward_type" in bank.keys() else "rubles"
        if not only_bank and reward_type != last_reward_type:
            lines.append("")
            lines.append("Балловые" if reward_type == "points" else "Рублёвые")
            last_reward_type = reward_type
        rows = conn.execute(
            "SELECT * FROM cashbacks WHERE person_key=? AND bank_id=? AND period=? ORDER BY category COLLATE NOCASE",
            (profile["person_key"], bank["id"], period),
        ).fetchall()
        lines.append("")
        lines.append(f"{bank['name']}:")
        if not rows:
            lines.append("  — не заполнено")
            continue
        for row in rows:
            details = []
            if row["cashback"]:
                details.append(row["cashback"])
            if row["limit_text"]:
                details.append(f"лимит: {row['limit_text']}")
            if row["conditions"]:
                details.append(row["conditions"])
            suffix = " — " + "; ".join(details) if details else ""
            lines.append(f"  • {row['category']}{suffix}")
            if row["note"]:
                lines.append(f"    примечание: {row['note']}")
    if not banks:
        lines.extend(["", "— банки для этого пользователя ещё не добавлены"])
    return "\n".join(lines)


def summary_json(conn: sqlite3.Connection, person_key: str, period: str) -> dict[str, Any]:
    profile = resolve_profile(conn, person_key)
    result: dict[str, Any] = {
        "period": period,
        "person": {"key": profile["person_key"], "name": profile["name"], "hermes_key": profile["hermes_key"]},
        "banks": [],
    }
    for bank in profile_banks(conn, profile["person_key"]):
        if "-W" in period and bank["slug"] != "alfa":
            continue
        rows = conn.execute(
            "SELECT category,cashback,limit_text,conditions,note,source_type,source_ref,updated_at FROM cashbacks "
            "WHERE person_key=? AND bank_id=? AND period=? ORDER BY category COLLATE NOCASE",
            (profile["person_key"], bank["id"], period),
        ).fetchall()
        result["banks"].append({
            "name": bank["name"],
            "slug": bank["slug"],
            "reward_type": bank["reward_type"] if "reward_type" in bank.keys() else "rubles",
            "entries": [dict(r) for r in rows],
        })
    return result


def weekly_entries_for_month(conn: sqlite3.Connection, person_key: str, bank: sqlite3.Row,
                             period: str, on_date: date) -> list[dict[str, Any]]:
    if bank["slug"] != "alfa":
        return []
    month_start = date.fromisoformat(period + "-01")
    start = month_start - timedelta(days=month_start.weekday())
    result = []
    while start <= on_date and (start < month_start or start.strftime("%Y-%m") == period):
        week = week_period(start)
        rows = conn.execute(
            "SELECT category,cashback,limit_text,conditions,note,updated_at FROM cashbacks "
            "WHERE person_key=? AND bank_id=? AND period=?",
            (person_key, bank["id"], week),
        ).fetchall()
        if len(rows) == 1:
            week_start, week_end = week_bounds(week)
            result.append({**dict(rows[0]), "week": week, "week_label": period_label(week),
                           "week_start": week_start.isoformat(), "week_end": week_end.isoformat()})
        if start.toordinal() + 7 > date.max.toordinal():
            break
        start += timedelta(days=7)
    return result


def web_payload(conn: sqlite3.Connection, period: str | None = None, *,
                on_date: date | None = None) -> dict[str, Any]:
    on_date = on_date or datetime.now(TZ).date()
    period = valid_month(period or on_date.strftime("%Y-%m"))
    profiles_payload: list[dict[str, Any]] = []
    update_times: list[str] = []

    for profile in conn.execute("SELECT * FROM profiles WHERE active=1 ORDER BY CASE person_key WHEN ? THEN 0 ELSE 1 END,name", (DEFAULT_PERSON_KEY,)):
        banks: list[dict[str, Any]] = []
        for bank in profile_banks(conn, profile["person_key"]):
            rows = conn.execute(
                "SELECT category,cashback,limit_text,conditions,note,updated_at FROM cashbacks "
                "WHERE person_key=? AND bank_id=? AND period=? ORDER BY category COLLATE NOCASE",
                (profile["person_key"], bank["id"], period),
            ).fetchall()
            status = conn.execute(
                "SELECT complete,updated_at FROM bank_month_status WHERE person_key=? AND bank_id=? AND period=?",
                (profile["person_key"], bank["id"], period),
            ).fetchone()
            if status and status["updated_at"]:
                update_times.append(status["updated_at"])
            weekly = weekly_entries_for_month(conn, profile["person_key"], bank, period, on_date)
            for row in [*rows, *weekly]:
                if row["updated_at"]:
                    update_times.append(row["updated_at"])
            banks.append({
                "name": bank["name"],
                "slug": bank["slug"],
                "reward_type": bank["effective_reward_type"] if "effective_reward_type" in bank.keys() else bank["reward_type"],
                "complete": bool(status and status["complete"]),
                "entries": [dict(row) for row in rows],
                "weekly_entries": weekly,
            })
        profiles_payload.append({
            "key": profile["person_key"],
            "name": profile["name"],
            "hermes_key": profile["hermes_key"],
            "banks": banks,
        })

    default_profile = next((profile for profile in profiles_payload if profile["key"] == DEFAULT_PERSON_KEY), None)
    return {
        "period": period,
        "period_label": ru_month(period).capitalize(),
        "generated_at": now_iso(),
        "calendar_timezone": TZ.key,
        "updated_at": max(update_times) if update_times else now_iso(),
        "default_profile": DEFAULT_PERSON_KEY,
        "profiles": profiles_payload,
        "banks": default_profile["banks"] if default_profile else [],
    }


def publish_web(conn: sqlite3.Connection, path: Path = WEB_DATA_PATH) -> Path:
    # Serialize snapshot generation and replacement across CLI, editor and MCP.
    # All callers commit their catalog changes first. Never publish an uncommitted view.
    if conn.in_transaction:
        raise RuntimeError("Commit catalog changes before publishing")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        payload = web_payload(conn)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".snapshot-", suffix=".tmp", delete=False) as stream:
            tmp = Path(stream.name)
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        tmp.chmod((path.stat().st_mode & 0o777) if path.exists() else 0o644)
        tmp.replace(path)
        return path
    finally:
        conn.rollback()  # only the read lock/snapshot
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def list_banks(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    out = []
    for bank in conn.execute("SELECT * FROM banks ORDER BY active DESC,id"):
        aliases = [r["alias"] for r in conn.execute("SELECT alias FROM bank_aliases WHERE bank_id=? ORDER BY alias", (bank["id"],))]
        out.append({
            "slug": bank["slug"],
            "name": bank["name"],
            "active": bool(bank["active"]),
            "reward_type": bank["reward_type"] if "reward_type" in bank.keys() else "rubles",
            "aliases": aliases,
        })
    return out


def set_bank_active(conn: sqlite3.Connection, bank_name: str, active: bool) -> None:
    bank = resolve_bank(conn, bank_name)
    conn.execute("UPDATE banks SET active=?,updated_at=? WHERE id=?", (1 if active else 0, now_iso(), bank["id"]))
    conn.commit()


def extract_json_array(text: str) -> list[Any]:
    obj = json.loads(text)
    if isinstance(obj, dict) and "entries" in obj:
        obj = obj["entries"]
    if not isinstance(obj, list):
        raise ValueError("Ожидается JSON-массив или объект с полем entries")
    return obj
