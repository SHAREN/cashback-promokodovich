import sqlite3, tempfile, unittest
from contextlib import closing
from pathlib import Path
from cashback_service import catalog
from cashback_service.backup import copy_new
from cashback_service.scoped import migrate, Store


class MigrationTests(unittest.TestCase):
    def test_idempotent_upgrade_and_rollback_from_committed_wal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "catalog.sqlite3"
            with closing(catalog.connect(db)) as old:
                catalog.replace_month(
                    old,
                    "primary",
                    "alfa",
                    "2030-01",
                    [{"category": "test", "cashback": "3%"}],
                    "fixture",
                    "",
                )
                old.execute("UPDATE profiles SET active=0 WHERE person_key='secondary'")
                old.commit()

                def logical(c):
                    tables = (
                        "profiles",
                        "banks",
                        "profile_banks",
                        "cashbacks",
                        "bank_month_status",
                        "daily_notifications",
                        "weekly_banks",
                    )
                    return {
                        t: [
                            tuple(r)
                            for r in c.execute("SELECT * FROM " + t + " ORDER BY rowid")
                        ]
                        for t in tables
                    }

                before = logical(old)
                dest = root / "snapshot"
                copy_new(db, dest)
                with self.assertRaises(FileExistsError):
                    copy_new(db, dest)
            migrate(db)
            migrate(db)
            with closing(sqlite3.connect(db)) as c:
                self.assertEqual(logical(c), before)
            s = Store(db, root / "web.json")
            with self.assertRaises(ValueError):
                s.profile("secondary")
            self.assertEqual(
                s.categories("primary", "alfa", "2030-01")["selected"][0]["category"],
                "test",
            )
            with self.assertRaises(ValueError):
                s.save(
                    "primary",
                    "alfa",
                    "2030-01",
                    [{"category": "other", "cashback": "1"}],
                    "stale",
                )
            restored = root / "restored"
            copy_new(dest, restored)
            with closing(sqlite3.connect(restored)) as c:
                self.assertEqual(logical(c), before)
                self.assertIsNone(
                    c.execute(
                        "SELECT name FROM sqlite_master WHERE name='offer_drafts'"
                    ).fetchone()
                )
            with closing(catalog.connect(db)) as old:
                self.assertEqual(
                    old.execute(
                        "SELECT active FROM profiles WHERE person_key='secondary'"
                    ).fetchone()[0],
                    0,
                )

    def test_unsupported_legacy_schema_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "db"
            p.touch()
            with self.assertRaises(ValueError):
                migrate(p)
            with closing(sqlite3.connect(p)) as c:
                self.assertEqual(
                    c.execute("SELECT count(*) FROM sqlite_master").fetchone()[0], 0
                )
