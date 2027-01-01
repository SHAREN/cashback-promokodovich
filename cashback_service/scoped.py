"""Profile-scoped operations shared by authenticated clients. No network or agent runtime."""

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from . import catalog
from .validation import normal_entries

SCHEMA = """
CREATE TABLE IF NOT EXISTS offer_drafts (
 person_key TEXT NOT NULL REFERENCES profiles(person_key),
 bank_id INTEGER NOT NULL REFERENCES banks(id), period TEXT NOT NULL,
 entries_json TEXT NOT NULL, updated_at TEXT NOT NULL,
 PRIMARY KEY (person_key,bank_id,period));
CREATE TABLE IF NOT EXISTS selection_calendar (
 bank_id INTEGER PRIMARY KEY REFERENCES banks(id), rule TEXT NOT NULL);
"""


def migrate(path):
    """Explicit operator action, not a side effect of receiving a request."""
    path = Path(path).resolve()
    existing = path.exists()
    con = (
        sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)
        if existing
        else catalog.connect(path)
    )
    try:
        if existing:
            required = {
                "profiles",
                "profile_banks",
                "banks",
                "bank_month_status",
                "cashbacks",
                "weekly_banks",
            }
            tables = {
                r[0]
                for r in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if not required <= tables:
                raise ValueError(
                    "Migrate the legacy catalog to the supported weekly baseline on a backup first"
                )
        con.execute("PRAGMA foreign_keys=ON")
        con.executescript("BEGIN IMMEDIATE;\n" + SCHEMA + "\nCOMMIT;")
        if (
            con.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
            or con.execute("PRAGMA foreign_key_check").fetchone()
        ):
            raise RuntimeError("Catalog integrity check failed")
    finally:
        con.close()


class Store:
    def __init__(self, db, web, *, read_only=False, only_profile=None):
        self.db, self.web = Path(db).resolve(), Path(web)
        self.read_only = read_only
        self.only_profile = only_profile
        if read_only and not only_profile:
            raise ValueError("Read-only preview requires exactly one fixed profile")

    @staticmethod
    def has_table(con, name):
        return (
            con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
            ).fetchone()
            is not None
        )

    @contextmanager
    def tx(self, person, write=False):
        if self.only_profile is not None and person != self.only_profile:
            raise ValueError("Profile not available")
        if write and self.read_only:
            raise ValueError("Catalog is read only")
        mode = "rw" if write else "ro"
        con = sqlite3.connect(self.db.as_uri() + "?mode=" + mode, uri=True, timeout=5)
        con.row_factory = sqlite3.Row
        try:
            con.execute("PRAGMA foreign_keys=ON")
            con.execute("PRAGMA trusted_schema=OFF")
            if not write:
                con.execute("PRAGMA query_only=ON")
            con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if not con.execute(
                "SELECT 1 FROM profiles WHERE person_key=? AND active=1", (person,)
            ).fetchone():
                raise ValueError("Profile not available")
            yield con
        finally:
            con.close()

    @staticmethod
    def bank(con, person, slug):
        for b in catalog.profile_banks(con, person):
            if b["slug"] == slug:
                return b
        raise ValueError("Bank is not available for this profile")

    def banks(self, person):
        with self.tx(person) as con:
            return [
                {
                    "bank": b["slug"],
                    "name": b["name"],
                    "reward_type": b["effective_reward_type"],
                }
                for b in catalog.profile_banks(con, person)
            ]

    def profile(self, person):
        with self.tx(person) as con:
            return {
                "profile": person,
                "name": con.execute(
                    "SELECT name FROM profiles WHERE person_key=?", (person,)
                ).fetchone()[0],
            }

    def calendar(self, person):
        with self.tx(person) as con:
            if not self.has_table(con, "selection_calendar"):
                return [
                    {"bank": b["slug"], "rule": None, "available": False}
                    for b in catalog.profile_banks(con, person)
                ]
            rows = con.execute(
                """SELECT b.slug AS bank,c.rule FROM profile_banks p JOIN banks b ON b.id=p.bank_id
                              LEFT JOIN selection_calendar c ON c.bank_id=b.id
                              WHERE p.person_key=? AND p.active=1 AND b.active=1 ORDER BY b.slug""",
                (person,),
            )
            return [dict(r) for r in rows]

    def periods(self, person, bank):
        with self.tx(person) as con:
            b = self.bank(con, person, bank)
            params = (person, b["id"])
            tables = ["cashbacks", "bank_month_status"]
            if self.has_table(con, "offer_drafts"):
                tables.append("offer_drafts")
            sql = " UNION ".join(
                f"SELECT period FROM {table} WHERE person_key=? AND bank_id=?"
                for table in tables
            )
            rows = con.execute(sql + " ORDER BY period DESC", params * len(tables))
            return [r[0] for r in rows]

    def snapshot(self, con, person, bank, period):
        b = self.bank(con, person, bank)
        weekly_available = self.has_table(con, "weekly_banks")
        if "-W" in period:
            if not weekly_available:
                raise ValueError(
                    "Weekly feature is not deployed in the underlying catalog"
                )
            catalog.require_alfa_week(b, period)
        elif not period or catalog.valid_month(period) != period:
            raise ValueError("Explicit YYYY-MM or YYYY-Www required")
        key = (person, b["id"], period)
        args = " WHERE person_key=? AND bank_id=? AND period=?"
        rows = con.execute(
            'SELECT category,cashback,limit_text AS "limit",conditions,note FROM cashbacks'
            + args
            + " ORDER BY category_key",
            key,
        )
        chosen = [dict(r) for r in rows]
        drafts_available = self.has_table(con, "offer_drafts")
        draft = (
            con.execute("SELECT entries_json FROM offer_drafts" + args, key).fetchone()
            if drafts_available
            else None
        )
        confirmed = catalog.month_is_complete(con, *key)
        result = {
            "bank": bank,
            "period": period,
            "selected": chosen if confirmed else [],
            "unconfirmed_entries": [] if confirmed else chosen,
            "available": json.loads(draft[0]) if draft else [],
            "offers_supported": drafts_available,
            "weekly_supported": weekly_available,
            "confirmed": confirmed,
        }
        result["revision"] = hashlib.sha256(
            json.dumps(result, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        return result

    def categories(self, person, bank, period):
        with self.tx(person) as con:
            return self.snapshot(con, person, bank, period)

    def matches(self, person, category, on_date):
        day = date.fromisoformat(on_date)
        with self.tx(person) as con:
            rows = con.execute(
                """SELECT b.slug AS bank,COALESCE(pb.reward_type,b.reward_type) AS reward_type,
                c.period,c.category,c.cashback,c.limit_text,c.conditions FROM cashbacks c
                JOIN banks b ON c.bank_id=b.id JOIN profile_banks pb ON pb.bank_id=b.id AND pb.person_key=c.person_key
                JOIN bank_month_status s ON s.person_key=c.person_key AND s.bank_id=c.bank_id AND s.period=c.period AND s.complete=1
                WHERE c.person_key=? AND b.active=1 AND pb.active=1 AND c.category_key=?
                AND (c.period=? OR (b.slug='alfa' AND c.period=?))
                ORDER BY reward_type, CAST(REPLACE(c.cashback,',','.') AS REAL) DESC,b.slug""",
                (
                    person,
                    catalog.norm(category),
                    day.strftime("%Y-%m"),
                    catalog.week_period(day),
                ),
            )
            return [dict(r) for r in rows]

    def save(self, person, bank, period, items, revision, draft=False):
        items = normal_entries(items)
        if not items:
            raise ValueError("Cannot clear categories using this tool")
        with self.tx(person, True) as con:
            old = self.snapshot(con, person, bank, period)
            if old["revision"] != revision:
                raise ValueError(
                    "Categories changed; read them and confirm the new proposal"
                )
            b = self.bank(con, person, bank)
            if draft:
                con.execute(
                    """INSERT INTO offer_drafts VALUES(?,?,?,?,?) ON CONFLICT(person_key,bank_id,period)
                               DO UPDATE SET entries_json=excluded.entries_json,updated_at=excluded.updated_at""",
                    (
                        person,
                        b["id"],
                        period,
                        json.dumps(items, ensure_ascii=False),
                        catalog.now_iso(),
                    ),
                )
                con.commit()
            else:
                replace = (
                    catalog.replace_week if "-W" in period else catalog.replace_month
                )
                replace(con, person, b["slug"], period, items, "mcp", "")
                try:
                    catalog.publish_web(con, self.web)
                except (OSError, sqlite3.Error):
                    return {
                        "saved": True,
                        "published": False,
                        "message": "Database updated; operator must republish the legacy PWA snapshot",
                    }
        return {"saved": True, "published": not draft}
