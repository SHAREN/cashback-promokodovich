#!/usr/bin/env python3
"""Cashback Промокодович — local SQLite cashback catalog for Hermes."""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

# Shared, private runtime settings for direct CLI, scheduled jobs and editor.
# The file is optional for fresh synthetic installs; explicit environment settings win.
CONFIG_KEYS = {
    "CASHBACK_HERMES_HOME", "CASHBACK_WEB_DATA", "CASHBACK_HELPER_ROOT",
    "CASHBACK_TIMEZONE", "CASHBACK_DEFAULT_PROFILE", "CASHBACK_PROFILES_JSON",
    "CASHBACK_ORIGIN", "CASHBACK_AUTH_FILE", "CASHBACK_API_PORT",
}
def load_runtime_config() -> dict[str, str]:
    location = Path(os.environ.get("CASHBACK_HERMES_HOME", str(Path.home() / ".hermes")))
    explicit = os.environ.get("CASHBACK_CONFIG_FILE")
    path = Path(explicit) if explicit else location / "cashback-promokodovich" / "runtime-config.json"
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
DEFAULT_DB = HOME / "cashback-promokodovich" / "cashback.sqlite3"
WEB_DATA_PATH = Path(setting("CASHBACK_WEB_DATA", str(HOME / "cashback-promokodovich" / "data.json")))
HELPER_ROOT = Path(setting("CASHBACK_HELPER_ROOT", str(HOME / "helpers")))
LIFE_ASSISTANT = HELPER_ROOT / "life_assistant.py"
LIFE_CONTEXT = HELPER_ROOT / "life_context.py"
PEOPLE_REMINDERS = HELPER_ROOT / "people_reminders.py"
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
        -- Shared available-offer pool: intentionally compatible with the MCP proposal (#4).
        CREATE TABLE IF NOT EXISTS offer_drafts (
            person_key TEXT NOT NULL REFERENCES profiles(person_key),
            bank_id INTEGER NOT NULL REFERENCES banks(id), period TEXT NOT NULL,
            entries_json TEXT NOT NULL, updated_at TEXT NOT NULL,
            PRIMARY KEY(person_key,bank_id,period)
        );
        CREATE TABLE IF NOT EXISTS planner_bank_plans (
            person_key TEXT NOT NULL REFERENCES profiles(person_key),
            bank_id INTEGER NOT NULL REFERENCES banks(id), period TEXT NOT NULL,
            state_json TEXT NOT NULL, revision INTEGER NOT NULL,
            PRIMARY KEY(person_key,bank_id,period)
        );
        CREATE TABLE IF NOT EXISTS planner_changes (
            id INTEGER PRIMARY KEY, person_key TEXT NOT NULL REFERENCES profiles(person_key),
            bank_id INTEGER NOT NULL REFERENCES banks(id), period TEXT NOT NULL,
            action TEXT NOT NULL, changed_at TEXT NOT NULL, state_json TEXT NOT NULL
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
            "ON CONFLICT(person_key) DO UPDATE SET name=excluded.name,hermes_key=excluded.hermes_key,active=1,updated_at=excluded.updated_at",
            (person_key, name, hermes_key, ts, ts),
        )

    migrate_person_scope(conn)
    if "reward_type" not in table_columns(conn, "cashbacks"):
        conn.execute("ALTER TABLE cashbacks ADD COLUMN reward_type TEXT")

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
        entry.get("reward_type"),
    )
    conn.execute(
        """
        INSERT INTO cashbacks(person_key,bank_id,period,category,category_key,cashback,limit_text,conditions,note,source_type,source_ref,created_at,updated_at,reward_type)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(person_key,bank_id,period,category_key) DO UPDATE SET
          category=excluded.category,
          cashback=excluded.cashback,
          limit_text=excluded.limit_text,
          conditions=excluded.conditions,
          note=excluded.note,
          source_type=excluded.source_type,
          source_ref=excluded.source_ref,
          reward_type=excluded.reward_type,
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
            "SELECT category,cashback,limit_text,conditions,note,updated_at,reward_type FROM cashbacks "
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
                "SELECT category,cashback,limit_text,conditions,note,updated_at,reward_type FROM cashbacks "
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
    # Serialize snapshot creation and the filesystem replace with other catalog
    # writers. An older publisher must not finish last and roll back offline PWA.
    if not conn.in_transaction:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            return _publish_locked(conn, path)
    return _publish_locked(conn, path)


def _publish_locked(conn: sqlite3.Connection, path: Path) -> Path:
    payload = web_payload(conn)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.chmod(0o644)
    tmp.replace(path)
    return path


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


def board_has_title(title: str) -> str | None:
    proc = subprocess.run(
        ["hermes", "kanban", "--board", "life", "list", "--json"],
        text=True,
        capture_output=True,
        timeout=30,
    )
    if proc.returncode != 0:
        return None
    raw = proc.stdout.strip()
    start = raw.find("[")
    if start < 0:
        return None
    try:
        cards = json.loads(raw[start:])
    except json.JSONDecodeError:
        return None
    for card in cards:
        if str(card.get("title", "")).strip() == title and card.get("status") != "done":
            return str(card.get("id", ""))
    return None


def board_cards() -> dict[str, dict[str, Any]]:
    proc = subprocess.run(
        ["hermes", "kanban", "--board", "life", "list", "--json"],
        text=True,
        capture_output=True,
        timeout=30,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Не удалось прочитать Kanban life: {proc.stderr.strip() or proc.stdout.strip()}")
    raw = proc.stdout.strip()
    start = raw.find("[")
    if start < 0:
        raise RuntimeError("Kanban life вернул неожиданный ответ")
    cards = json.loads(raw[start:])
    return {str(card.get("id")): card for card in cards if card.get("id")}


def create_bank_task(
    conn: sqlite3.Connection,
    profile: sqlite3.Row,
    bank: sqlite3.Row,
    period: str,
    cards: dict[str, dict[str, Any]],
) -> str:
    person_key = profile["person_key"]
    existing = conn.execute(
        "SELECT * FROM bank_month_tasks WHERE person_key=? AND bank_id=? AND period=?",
        (person_key, bank["id"], period),
    ).fetchone()
    if existing and existing["task_ref"]:
        card = cards.get(existing["task_ref"])
        if card and card.get("status") not in {"done", "archived"}:
            return existing["task_ref"]

    owner_prefix = "" if person_key == DEFAULT_PERSON_KEY else f"{profile['name']}: "
    title = f"Заполнить кэшбэки {owner_prefix}{bank['name']} — {ru_month(period)}"
    body = (
        f"Cashback Промокодович: профиль {profile['name']}; для {bank['name']} нужно полностью заполнить "
        f"категории/предложения кэшбэка на {ru_month(period)}. "
        "Можно прислать скриншоты из приложения банка или написать данные текстом. "
        "Задача остаётся активной, пока полный набор за месяц не сохранён в базе; частичные данные задачу не закрывают."
    )
    suffix = ""
    if existing and existing["task_ref"] and cards.get(existing["task_ref"], {}).get("status") in {"done", "archived"}:
        suffix = f":retry:{datetime.now(TZ).strftime('%Y%m%d')}"
    key = f"cashback-promokodovich:{person_key}:{period}:{bank['slug']}{suffix}"
    proc = subprocess.run(
        [
            "hermes", "kanban", "--board", "life", "create", title,
            "--body", body,
            "--priority", "3",
            "--idempotency-key", key,
            "--created-by", "cashback-promokodovich",
            "--json",
        ],
        text=True,
        capture_output=True,
        timeout=45,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Не удалось создать задачу {bank['name']}: {proc.stderr.strip() or proc.stdout.strip()}")
    raw = (proc.stdout or "").strip()
    match = re.search(r'"id"\s*:\s*"(t_[0-9a-fA-F]+)"', raw) or re.search(r"t_[0-9a-fA-F]+", raw)
    if not match:
        raise RuntimeError(f"Не удалось определить ID задачи {bank['name']}")
    task_ref = match.group(1) if match.lastindex else match.group(0)

    for cmd in (
        ["python3", str(LIFE_CONTEXT), "location", task_ref, "anywhere"],
        ["python3", str(LIFE_CONTEXT), "lane", task_ref, "today"],
    ):
        helper = subprocess.run(cmd, text=True, capture_output=True, timeout=30)
        if helper.returncode != 0:
            raise RuntimeError(f"Задача {task_ref} создана, но не удалось классифицировать её: {helper.stderr.strip() or helper.stdout.strip()}")

    ts = now_iso()
    conn.execute(
        """
        INSERT INTO bank_month_tasks(person_key,bank_id,period,task_ref,task_title,status,created_at,updated_at)
        VALUES(?,?,?,?,?,?,?,?)
        ON CONFLICT(person_key,bank_id,period) DO UPDATE SET
          task_ref=excluded.task_ref,
          task_title=excluded.task_title,
          status='active',
          updated_at=excluded.updated_at
        """,
        (person_key, bank["id"], period, task_ref, title, "active", ts, ts),
    )
    conn.commit()
    return task_ref


def complete_bank_task(
    conn: sqlite3.Connection,
    profile: sqlite3.Row,
    bank: sqlite3.Row,
    period: str,
    cards: dict[str, dict[str, Any]],
) -> str | None:
    person_key = profile["person_key"]
    row = conn.execute(
        "SELECT * FROM bank_month_tasks WHERE person_key=? AND bank_id=? AND period=?",
        (person_key, bank["id"], period),
    ).fetchone()
    if not row or not row["task_ref"]:
        return None
    task_ref = row["task_ref"]
    card = cards.get(task_ref)
    if card and card.get("status") != "done":
        proc = subprocess.run(
            [
                "hermes", "kanban", "--board", "life", "complete", task_ref,
                "--result", f"Cashback Промокодович: {profile['name']} — {bank['name']} полностью заполнен за {ru_month(period)}.",
            ],
            text=True,
            capture_output=True,
            timeout=30,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Не удалось закрыть задачу {task_ref}: {proc.stderr.strip() or proc.stdout.strip()}")
    conn.execute(
        "UPDATE bank_month_tasks SET status='complete',updated_at=? WHERE person_key=? AND bank_id=? AND period=?",
        (now_iso(), person_key, bank["id"], period),
    )
    conn.commit()
    return task_ref


def send_daily_missing(
    conn: sqlite3.Connection,
    profile: sqlite3.Row,
    period: str,
    missing: list[str],
    on_date: date,
) -> bool:
    if not missing:
        return False
    person_key = profile["person_key"]
    day = on_date.isoformat()
    already = conn.execute(
        "SELECT 1 FROM daily_notifications WHERE person_key=? AND period=? AND notification_date=?",
        (person_key, period, day),
    ).fetchone()
    if already:
        return False

    bullets = "\n".join(f"• {name}" for name in missing)
    if "-W" in period:
        message = (f"Ещё не заполнены недельные кэшбэки ({period_label(period)}):\n{bullets}\n"
                   "Пришли одну категорию, которую выбрал в Альфе (не Апельсинка).")
    else:
        message = (
            f"На {ru_month(period)} ещё не заполнены кэшбэки:\n{bullets}\n"
            "Пришли скриншоты или напиши категории. По каждому банку задача останется активной до полного заполнения."
        )
    proc = subprocess.run(
        [
            "python3", str(PEOPLE_REMINDERS), "send", profile["name"], message,
            "--dedupe-key", f"cashback-promokodovich:{person_key}:{period}:{day}",
            "--sender-label", "Cashback Промокодович",
        ],
        text=True,
        capture_output=True,
        timeout=45,
    )
    if proc.returncode != 0:
        combined = f"{proc.stdout}\n{proc.stderr}"
        # people_reminders reports a dedupe hit as sent=0 with exit 1/2.
        # That still means today's reminder was already delivered earlier.
        if not ('"sent": 0' in combined and '"errors": []' in combined):
            raise RuntimeError(f"Не удалось отправить ежедневное напоминание: {proc.stderr.strip() or proc.stdout.strip()}")
    conn.execute(
        "INSERT OR IGNORE INTO daily_notifications(person_key,period,notification_date,sent_at) VALUES(?,?,?,?)",
        (person_key, period, day, now_iso()),
    )
    conn.commit()
    return True


def daily_sync(
    conn: sqlite3.Connection,
    on_date: date,
    period: str | None = None,
    *,
    person: str | None = None,
    notify: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    period = valid_month(period or on_date.strftime("%Y-%m"))
    profile = resolve_profile(conn, person)
    person_key = profile["person_key"]
    banks = profile_banks(conn, person_key)
    cards = board_cards() if not dry_run else {}
    missing: list[str] = []
    created: list[str] = []
    completed: list[str] = []

    for bank in banks:
        if month_is_complete(conn, person_key, bank["id"], period):
            if not dry_run:
                ref = complete_bank_task(conn, profile, bank, period, cards)
                if ref:
                    completed.append(ref)
            continue
        missing.append(bank["name"])
        if not dry_run:
            before = conn.execute(
                "SELECT task_ref FROM bank_month_tasks WHERE person_key=? AND bank_id=? AND period=?",
                (person_key, bank["id"], period),
            ).fetchone()
            ref = create_bank_task(conn, profile, bank, period, cards)
            if not before or before["task_ref"] != ref:
                created.append(ref)

    notified = False
    if notify and missing and not dry_run:
        notified = send_daily_missing(conn, profile, period, missing, on_date)
    week = week_period(on_date)
    missing_week = weekly_missing(conn, person_key, week) if on_date.weekday() == 0 else []
    weekly_notified = bool(notify and missing_week and not dry_run
                           and send_daily_missing(conn, profile, week, missing_week, on_date))

    return {
        "person": {"key": person_key, "name": profile["name"]},
        "period": period,
        "missing": missing,
        "complete": not missing,
        "created_tasks": created,
        "completed_tasks": completed,
        "notified": notified,
        "weekly_period": week,
        "weekly_missing": missing_week,
        "weekly_notified": weekly_notified,
    }


def task_check(
    conn: sqlite3.Connection,
    on_date: date,
    *,
    person: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    profile = resolve_profile(conn, person)
    person_key = profile["person_key"]
    target = on_date + timedelta(days=2)
    if target.day != 1:
        return {"action": "none", "person": person_key, "date": on_date.isoformat(), "reason": "not_two_days_before_month"}
    period = target.strftime("%Y-%m")
    existing = conn.execute(
        "SELECT * FROM monthly_tasks WHERE person_key=? AND period=?", (person_key, period)
    ).fetchone()
    if existing:
        return {"action": "exists", "person": person_key, "period": period, "task_ref": existing["task_ref"]}

    owner_suffix = "" if person_key == DEFAULT_PERSON_KEY else f" — {profile['name']}"
    title = f"Заполнить кэшбэки на {ru_month(period)}{owner_suffix}"
    board_ref = board_has_title(title)
    if board_ref:
        conn.execute(
            "INSERT OR REPLACE INTO monthly_tasks(person_key,period,task_title,task_ref,status,created_at) VALUES(?,?,?,?,?,?)",
            (person_key, period, title, board_ref, "found_existing", now_iso()),
        )
        conn.commit()
        return {"action": "exists_on_board", "person": person_key, "period": period, "task_ref": board_ref}

    banks = [r["name"] for r in profile_banks(conn, person_key)]
    if not banks:
        return {
            "action": "none",
            "person": person_key,
            "period": period,
            "reason": "no_profile_banks",
        }
    bank_text = ", ".join(banks)
    body = (
        f"Автоматически создано Cashback Промокодович за 2 дня до начала {ru_month_genitive(period)}. "
        f"Профиль: {profile['name']}. Нужно собрать категории/предложения кэшбэка по банкам: {bank_text}. "
        "Данные можно присылать скриншотами из банковских приложений или обычным текстом; Hermes должен распознать их и сохранить в SQLite-базу Cashback Промокодович. "
        "После заполнения проверить сводный список и явно отметить банки, по которым данных нет."
    )
    if dry_run:
        return {"action": "would_create", "person": person_key, "period": period, "title": title, "body": body}

    proc = subprocess.run(
        ["python3", str(LIFE_ASSISTANT), "task-add", title, "--body", body, "--priority", "3"],
        text=True,
        capture_output=True,
        timeout=45,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Не удалось создать life-задачу: {proc.stderr.strip() or proc.stdout.strip()}")
    output = (proc.stdout or "").strip()
    ref_match = re.search(r"t_[0-9a-fA-F]+", output)
    task_ref = ref_match.group(0) if ref_match else ""
    conn.execute(
        "INSERT INTO monthly_tasks(person_key,period,task_title,task_ref,status,created_at) VALUES(?,?,?,?,?,?)",
        (person_key, period, title, task_ref, "created", now_iso()),
    )
    conn.commit()
    return {"action": "created", "person": person_key, "period": period, "task_ref": task_ref, "title": title}


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cashback-promokodovich", description="SQLite-каталог кэшбэков Hermes")
    p.add_argument("--db", default=str(DEFAULT_DB), help="Путь к SQLite (для тестов можно указать другой)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init")
    sub.add_parser("banks")
    sub.add_parser("profiles")
    sub.add_parser("publish-web")

    badd = sub.add_parser("bank-add")
    badd.add_argument("name")
    badd.add_argument("--alias", action="append", default=[])
    badd.add_argument("--reward-type", choices=["rubles", "points"])
    badd.add_argument("--person", default=DEFAULT_PERSON_KEY)

    btype = sub.add_parser("bank-reward-type")
    btype.add_argument("bank")
    btype.add_argument("reward_type", choices=["rubles", "points"])

    ben = sub.add_parser("bank-enable")
    ben.add_argument("bank")
    bdis = sub.add_parser("bank-disable")
    bdis.add_argument("bank")

    add = sub.add_parser("add")
    add.add_argument("--bank", required=True)
    add_period_arguments(add)
    add.add_argument("--person", default=DEFAULT_PERSON_KEY)
    add.add_argument("--category", required=True)
    add.add_argument("--cashback", default="")
    add.add_argument("--limit", default="")
    add.add_argument("--conditions", default="")
    add.add_argument("--note", default="")
    add.add_argument("--source", choices=["manual", "screenshot", "import"], default="manual")
    add.add_argument("--source-ref", default="")

    rep = sub.add_parser("replace-json")
    rep.add_argument("--bank", required=True)
    add_period_arguments(rep)
    rep.add_argument("--person", default=DEFAULT_PERSON_KEY)
    src = rep.add_mutually_exclusive_group(required=True)
    src.add_argument("--json")
    src.add_argument("--file")
    rep.add_argument("--source", choices=["manual", "screenshot", "import"], default="manual")
    rep.add_argument("--source-ref", default="")

    clear = sub.add_parser("clear-month")
    clear.add_argument("--bank", required=True)
    clear.add_argument("--month")
    clear.add_argument("--person", default=DEFAULT_PERSON_KEY)
    clear_week = sub.add_parser("clear-week")
    clear_week.add_argument("--bank", required=True)
    clear_week.add_argument("--week", required=True)
    clear_week.add_argument("--person", default=DEFAULT_PERSON_KEY)

    weekly = sub.add_parser("bank-weekly")
    weekly.add_argument("bank")
    weekly.add_argument("mode", choices=["on", "off"])
    weekly.add_argument("--person", default=DEFAULT_PERSON_KEY)

    ls = sub.add_parser("list")
    add_period_arguments(ls)
    ls.add_argument("--bank")
    ls.add_argument("--person", default=DEFAULT_PERSON_KEY)
    ls.add_argument("--json", action="store_true")

    miss = sub.add_parser("missing")
    add_period_arguments(miss)
    miss.add_argument("--person", default=DEFAULT_PERSON_KEY)

    mark = sub.add_parser("mark-complete")
    mark.add_argument("--bank", required=True)
    mark.add_argument("--month")
    mark.add_argument("--person", default=DEFAULT_PERSON_KEY)
    unmark = sub.add_parser("mark-incomplete")
    unmark.add_argument("--bank", required=True)
    unmark.add_argument("--month")
    unmark.add_argument("--person", default=DEFAULT_PERSON_KEY)

    ds = sub.add_parser("daily-sync")
    ds.add_argument("--date", help="YYYY-MM-DD; по умолчанию сегодня в настроенном часовом поясе")
    ds.add_argument("--month")
    ds.add_argument("--person", default=DEFAULT_PERSON_KEY)
    ds.add_argument("--notify", action="store_true")
    ds.add_argument("--dry-run", action="store_true")
    ds.add_argument("--json", action="store_true")

    tc = sub.add_parser("task-check")
    tc.add_argument("--date", help="YYYY-MM-DD; по умолчанию сегодня в настроенном часовом поясе")
    tc.add_argument("--person", default=DEFAULT_PERSON_KEY)
    tc.add_argument("--dry-run", action="store_true")
    tc.add_argument("--json", action="store_true")
    return p


def main() -> int:
    args = parser().parse_args()
    db_path = Path(args.db).expanduser()
    try:
        conn = connect(db_path)
        if args.cmd == "init":
            print(f"OK: {db_path}")
        elif args.cmd == "banks":
            print(json.dumps(list_banks(conn), ensure_ascii=False, indent=2))
        elif args.cmd == "profiles":
            profiles = [dict(row) for row in conn.execute("SELECT person_key,name,hermes_key,active FROM profiles ORDER BY person_key")]
            print(json.dumps(profiles, ensure_ascii=False, indent=2))
        elif args.cmd == "publish-web":
            path = publish_web(conn)
            print(json.dumps({"ok": True, "path": str(path)}, ensure_ascii=False))
        elif args.cmd == "bank-add":
            profile = resolve_profile(conn, args.person)
            bank = add_bank(conn, args.name, args.alias, args.reward_type, profile["person_key"])
            print(json.dumps({"ok": True, "person": profile["person_key"], "bank": bank["name"], "slug": bank["slug"], "reward_type": bank["reward_type"]}, ensure_ascii=False))
        elif args.cmd == "bank-reward-type":
            set_bank_reward_type(conn, args.bank, args.reward_type)
            print(json.dumps({"ok": True, "bank": args.bank, "reward_type": args.reward_type}, ensure_ascii=False))
        elif args.cmd in {"bank-enable", "bank-disable"}:
            set_bank_active(conn, args.bank, args.cmd == "bank-enable")
            print(json.dumps({"ok": True, "bank": args.bank, "active": args.cmd == "bank-enable"}, ensure_ascii=False))
        elif args.cmd == "bank-weekly":
            profile = resolve_profile(conn, args.person)
            bank = resolve_bank(conn, args.bank)
            require_alfa_week(bank, week_period(datetime.now(TZ).date()))
            if args.mode == "on":
                if bank["id"] not in {row["id"] for row in profile_banks(conn, profile["person_key"])}:
                    raise ValueError("Банк не активен в этом профиле")
                conn.execute("INSERT OR IGNORE INTO weekly_banks(person_key,bank_id) VALUES(?,?)",
                             (profile["person_key"], bank["id"]))
            else:
                conn.execute("DELETE FROM weekly_banks WHERE person_key=? AND bank_id=?",
                             (profile["person_key"], bank["id"]))
            conn.commit()
            print(json.dumps({"ok": True, "person": profile["person_key"], "weekly": args.mode == "on"}))
        elif args.cmd == "add":
            period = selected_period(args.month, args.week)
            profile = resolve_profile(conn, args.person)
            bank = resolve_bank(conn, args.bank)
            entry = {
                "category": args.category,
                "cashback": args.cashback,
                "limit": args.limit,
                "conditions": args.conditions,
                "note": args.note,
            }
            if "-W" in period:
                add_week_choice(conn, profile["person_key"], bank, period, entry, args.source, args.source_ref)
            else:
                upsert_cashback(conn, profile["person_key"], bank["id"], period, entry, args.source, args.source_ref)
            conn.commit()
            print(json.dumps({"ok": True, "person": profile["person_key"], "bank": bank["name"], "period": period, "category": args.category}, ensure_ascii=False))
        elif args.cmd == "replace-json":
            period = selected_period(args.month, args.week)
            profile = resolve_profile(conn, args.person)
            text = args.json if args.json is not None else Path(args.file).read_text(encoding="utf-8")
            entries = extract_json_array(text)
            replace = replace_week if "-W" in period else replace_month
            count = replace(conn, profile["person_key"], args.bank, period, entries, args.source, args.source_ref)
            print(json.dumps({"ok": True, "person": profile["person_key"], "bank": args.bank, "period": period, "count": count}, ensure_ascii=False))
        elif args.cmd in {"clear-month", "clear-week"}:
            period = selected_period(None, args.week) if args.cmd == "clear-week" else valid_month(args.month)
            profile = resolve_profile(conn, args.person)
            bank = resolve_bank(conn, args.bank)
            if args.cmd == "clear-week":
                require_alfa_week(bank, period)
            cur = conn.execute(
                "DELETE FROM cashbacks WHERE person_key=? AND bank_id=? AND period=?",
                (profile["person_key"], bank["id"], period),
            )
            set_month_complete(conn, profile["person_key"], bank["id"], period, False)
            conn.commit()
            print(json.dumps({"ok": True, "person": profile["person_key"], "deleted": cur.rowcount, "bank": bank["name"], "period": period}, ensure_ascii=False))
        elif args.cmd in {"mark-complete", "mark-incomplete"}:
            period = valid_month(args.month)
            profile = resolve_profile(conn, args.person)
            bank = resolve_bank(conn, args.bank)
            set_month_complete(conn, profile["person_key"], bank["id"], period, args.cmd == "mark-complete")
            conn.commit()
            print(json.dumps({"ok": True, "person": profile["person_key"], "bank": bank["name"], "period": period, "complete": args.cmd == "mark-complete"}, ensure_ascii=False))
        elif args.cmd == "list":
            period = selected_period(args.month, args.week)
            profile = resolve_profile(conn, args.person)
            if args.json:
                print(json.dumps(summary_json(conn, profile["person_key"], period), ensure_ascii=False, indent=2))
            else:
                print(format_summary(conn, profile["person_key"], period, args.bank))
        elif args.cmd == "missing":
            period = selected_period(args.month, args.week)
            profile = resolve_profile(conn, args.person)
            missing = []
            if "-W" in period:
                missing = weekly_missing(conn, profile["person_key"], period)
            else:
                for bank in profile_banks(conn, profile["person_key"]):
                    if not month_is_complete(conn, profile["person_key"], bank["id"], period):
                        missing.append(bank["name"])
            print(json.dumps({"person": {"key": profile["person_key"], "name": profile["name"]}, "period": period, "missing": missing, "complete": not missing}, ensure_ascii=False, indent=2))
        elif args.cmd == "daily-sync":
            on_date = date.fromisoformat(args.date) if args.date else datetime.now(TZ).date()
            result = daily_sync(conn, on_date, args.month, person=args.person, notify=args.notify, dry_run=args.dry_run)
            if args.json or result["created_tasks"] or result["completed_tasks"] or result["notified"] or result["weekly_notified"]:
                print(json.dumps(result, ensure_ascii=False))
        elif args.cmd == "task-check":
            on_date = date.fromisoformat(args.date) if args.date else datetime.now(TZ).date()
            result = task_check(conn, on_date, person=args.person, dry_run=args.dry_run)
            if args.json or result.get("action") not in {"none", "exists"}:
                print(json.dumps(result, ensure_ascii=False))

        refresh_web_commands = {
            "init", "bank-add", "bank-reward-type", "bank-enable", "bank-disable", "add", "replace-json",
            "clear-month", "clear-week", "mark-complete", "mark-incomplete", "daily-sync",
        }
        if (
            db_path.resolve() == DEFAULT_DB.resolve()
            and args.cmd in refresh_web_commands
            and not getattr(args, "dry_run", False)
        ):
            try:
                publish_web(conn)
            except Exception as web_exc:
                print(f"WARN: web publish failed: {web_exc}", file=sys.stderr)
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
