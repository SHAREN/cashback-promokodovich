"""The existing monthly database can be read without schema or row modifications."""

import sqlite3, tempfile, unittest
from pathlib import Path
from contextlib import closing
from cashback_service import catalog
from cashback_service.scoped import Store


class LegacyReadOnlyTests(unittest.TestCase):
    def test_existing_baseline_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "legacy.db"
            with closing(catalog.connect(path)) as con:
                catalog.replace_month(
                    con,
                    "primary",
                    "alfa",
                    "2030-01",
                    [{"category": "Owner fixture", "cashback": "4%"}],
                    "test",
                    "",
                )
                catalog.ensure_profile_bank(
                    con, "secondary", catalog.resolve_bank(con, "alfa")["id"]
                )
                catalog.replace_month(
                    con,
                    "secondary",
                    "alfa",
                    "2030-01",
                    [{"category": "Other fixture", "cashback": "6%"}],
                    "test",
                    "",
                )
                con.execute("DROP TABLE weekly_banks")
                con.commit()
                before = list(con.iterdump())
            store = Store(
                path, Path(tmp) / "web.json", read_only=True, only_profile="primary"
            )
            self.assertEqual(store.profile("primary")["profile"], "primary")
            self.assertEqual(store.periods("primary", "alfa"), ["2030-01"])
            read = store.categories("primary", "alfa", "2030-01")
            self.assertEqual(read["selected"][0]["category"], "Owner fixture")
            self.assertFalse(read["offers_supported"])
            self.assertFalse(read["weekly_supported"])
            self.assertIsNone(store.calendar("primary")[0]["rule"])
            with self.assertRaises(ValueError):
                store.profile("secondary")
            with self.assertRaises(ValueError):
                store.categories("primary", "alfa", "2030-W01")
            with self.assertRaises(ValueError):
                store.save(
                    "primary",
                    "alfa",
                    "2030-01",
                    [{"category": "Test", "cashback": "1"}],
                    read["revision"],
                )
            with store.tx("primary") as con:
                with self.assertRaises(sqlite3.OperationalError):
                    con.execute("UPDATE cashbacks SET cashback='99%'")
            self.assertFalse((Path(tmp) / "web.json").exists())
            with closing(sqlite3.connect(path)) as con:
                self.assertEqual(list(con.iterdump()), before)
