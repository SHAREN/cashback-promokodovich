from contextlib import closing
from datetime import date
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/"hermes"))
import cashback_promokodovich as catalog
import api_server as api


class WeeklyCompatTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home=Path(self.temp.name)
        self.db=self.home/"fixture.db"
        self.conn=catalog.connect(self.db)
        self.addCleanup(self.conn.close)
        self.bank=catalog.resolve_bank(self.conn,"alfa")
        self.default="primary"
        self.other="secondary"

    def cli(self,*args,ok=True):
        result=subprocess.run([sys.executable,"-B",str(ROOT/"hermes"/"cashback_promokodovich.py"),
                               "--db",str(self.db),*args],capture_output=True,encoding="utf-8",
                              env={**__import__("os").environ,"PYTHONIOENCODING":"utf-8"})
        self.assertEqual(result.returncode == 0,ok,result.stderr)
        return result.stdout

    def save(self,owner,period,rate,category="Synthetic Fuel"):
        catalog.add_week_choice(self.conn,owner,self.bank,period,{"category":category,"cashback":rate},"manual","fixture")

    def get_bank(self,payload,owner):
        return next(b for p in payload["profiles"] if p["key"]==owner for b in p["banks"] if b["slug"]=="alfa")

    def test_existing_months_and_two_profiles_unchanged(self):
        catalog.replace_month(self.conn,self.default,"alfa","2026-12",[{"category":"Synthetic Fuel","cashback":"3%"}],"manual","fixture")
        catalog.replace_month(self.conn,self.other,"alfa","2026-12",[{"category":"Synthetic Fuel","cashback":"4%"}],"manual","fixture")
        self.save(self.default,"2026-W53","7%")
        self.save(self.other,"2026-W53","8%")
        shown=catalog.web_payload(self.conn,"2026-12",on_date=date(2026,12,31))
        for owner,month_rate,week_rate in [(self.default,"3%","7%"),(self.other,"4%","8%")]:
            b=self.get_bank(shown,owner)
            self.assertEqual([x["cashback"] for x in b["entries"]],[month_rate])
            self.assertEqual([x["cashback"] for x in b["weekly_entries"]],[week_rate])
        catalog.replace_month(self.conn,self.default,"alfa","2026-12",[{"category":"Changed month","cashback":"5%"}],"manual","fixture")
        self.assertEqual(self.get_bank(catalog.web_payload(self.conn,"2026-12",on_date=date(2026,12,31)),self.default)["weekly_entries"][0]["cashback"],"7%")

    def test_exactly_one_and_explicit_replacement(self):
        self.save(self.default,"2026-W53","7%")
        with self.assertRaises(ValueError): self.save(self.default,"2026-W53","9%","Another")
        with self.assertRaises(ValueError): catalog.replace_week(self.conn,self.default,"alfa","2026-W53",[],"manual","fixture")
        with self.assertRaises(ValueError): catalog.replace_week(self.conn,self.default,"alfa","2026-W53",[{}],"manual","fixture")
        catalog.replace_week(self.conn,self.default,"alfa","2026-W53",[{"category":"New choice","cashback":"6%"}],"manual","fixture")
        rows=self.conn.execute("SELECT category FROM cashbacks WHERE person_key=? AND period=?",(self.default,"2026-W53")).fetchall()
        self.assertEqual([r[0] for r in rows],["New choice"])
        with self.assertRaises(ValueError):
            catalog.add_week_choice(self.conn,self.default,catalog.resolve_bank(self.conn,"vtb"),"2026-W53",{"category":"Bad"},"manual","fixture")

    def test_iso_cross_year_history(self):
        self.save(self.default,"2026-W53","7%")
        self.save(self.default,"2027-W01","8%")
        for day in (date(2026,12,31),date(2027,1,1),date(2027,1,3)):
            b=self.get_bank(catalog.web_payload(self.conn,on_date=day),self.default)
            self.assertEqual([x["cashback"] for x in b["weekly_entries"]],["7%"])
        b=self.get_bank(catalog.web_payload(self.conn,on_date=date(2027,1,4)),self.default)
        self.assertEqual([x["cashback"] for x in b["weekly_entries"]],["7%","8%"])
        self.assertEqual(b["weekly_entries"][0]["week_end"],"2027-01-03")
        with self.assertRaises(ValueError): catalog.week_bounds("2027-W53")

    def test_cli_and_opt_in_isolation(self):
        self.cli("bank-weekly","alfa","on","--person",self.default)
        result=json.loads(self.cli("missing","--week","2026-W53","--person",self.default))
        self.assertFalse(result["complete"])
        result=json.loads(self.cli("missing","--week","2026-W53","--person",self.other))
        self.assertTrue(result["complete"])
        self.cli("add","--bank","alfa","--week","2026-W53","--month","2026-12","--category","Bad",ok=False)
        self.cli("add","--bank","alfa","--week","2026-W53","--category","Synthetic","--cashback","5%")
        self.assertIn("5%",self.cli("list","--week","2026-W53","--bank","alfa"))
        self.cli("clear-week","--bank","vtb","--week","2026-W53",ok=False)
        self.cli("clear-week","--bank","alfa","--week","2026-W53")
        self.assertNotIn("5%",self.cli("list","--week","2026-W53","--bank","alfa"))

    def test_only_monday_reminder_and_dedupe(self):
        for bank in catalog.profile_banks(self.conn,self.default):
            catalog.set_month_complete(self.conn,self.default,bank["id"],"2026-12",True)
        self.conn.commit()
        self.cli("bank-weekly","alfa","on","--person",self.default)
        with patch.object(catalog,"board_cards",return_value={}),patch.object(catalog,"complete_bank_task",return_value=None),patch.object(catalog.subprocess,"run",return_value=subprocess.CompletedProcess([],0)) as run:
            monday=date(2026,12,28)
            r=catalog.daily_sync(self.conn,monday,person=self.default,notify=True)
            self.assertTrue(r["weekly_notified"])
            self.assertFalse(r["notified"])
            self.assertFalse(catalog.daily_sync(self.conn,monday,person=self.default,notify=True)["weekly_notified"])
            self.assertFalse(catalog.daily_sync(self.conn,date(2026,12,29),person=self.default,notify=True)["weekly_notified"])
            self.assertFalse(catalog.daily_sync(self.conn,monday,person=self.other,notify=True)["weekly_notified"])
            self.assertEqual(run.call_count,1)
            self.assertTrue(any("2026-W53:2026-12-28" in x for x in run.call_args.args[0]))
            self.save(self.default,"2026-W53","7%")
            self.assertFalse(catalog.daily_sync(self.conn,monday,person=self.default,notify=True)["weekly_notified"])

    def test_actual_month_editor_api_preserves_weekly(self):
        today=catalog.datetime.now(catalog.TZ).date()
        period=today.strftime("%Y-%m")
        week=catalog.week_period(today)
        self.save(self.default,week,"7%")
        self.save(self.other,week,"9%")
        with patch.object(api,"AUTH_PATH",self.home/"auth.json"),patch.object(api.catalog,"DEFAULT_DB",self.db),patch.object(api.catalog,"publish_web",return_value=self.home/"fixture.json"):
            api._failures.clear()
            codes=api.create_auth_file()
            client=api.app.test_client()
            headers={"Origin":api.ORIGIN,"X-Cashback-Editor":"1"}
            r=client.post("/cashback/api/login",json={"person":self.default,"code":codes[self.default]},headers=headers)
            self.assertEqual(r.status_code,200)
            r=client.post("/cashback/api/save", json={"month":period,"bank_slug":"alfa","bank_name":"Alfa",
                    "reward_type":"rubles","complete":True,"entries":[{"category":"Synthetic","cashback":"3%"}]},headers=headers)
            self.assertEqual(r.status_code,200,r.get_json())
            r=client.get("/cashback/api/month?month="+period)
            self.assertEqual(r.status_code,200)
            payload=r.get_json()
            b=self.get_bank(payload,self.default)
            self.assertEqual([x["cashback"] for x in b["entries"]],["3%"])
            self.assertEqual([x["cashback"] for x in b["weekly_entries"]],["7%"])
            self.assertEqual([x["cashback"] for x in self.get_bank(payload,self.other)["weekly_entries"]],["9%"])


if __name__=="__main__":
    unittest.main()
