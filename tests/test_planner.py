"""Repository-only fixtures, in a disposable SQLite DB, no external traffic."""
import json
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import api_server as api


class PlannerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        for obj, attr, val in [(api, "AUTH_PATH", home / "auth"), (api.catalog, "DEFAULT_DB", home / "db"),
                               (api.catalog, "publish_web", lambda c: None)]:
            p = patch.object(obj, attr, val)
            p.start()
            self.addCleanup(p.stop)
        self.client = api.app.test_client()
        self.codes = api.create_auth_file()
        self.headers = {"Origin":api.ORIGIN, "X-Cashback-Editor":"1"}
        self.period = "2027-01"
        with closing(api.connect()) as conn, conn:
            for slug in ("vtb","alfa","sber"):
                api.catalog.ensure_profile_bank(conn,"primary",api.catalog.resolve_bank(conn,slug)["id"])
        self.login()

    def login(self, profile="primary"):
        self.assertEqual(self.post("login", {"person":profile, "code":self.codes[profile]}).status_code, 200)

    def post(self, endpoint, body):
        return self.client.post("/cashback/api/"+endpoint,json=body,headers=self.headers)

    def banks(self):
        r = self.client.get("/cashback/api/planner?period="+self.period)
        self.assertEqual(r.status_code,200)
        return {b["slug"]:b for b in r.json["banks"]}

    def write(self, b, op, **args):
        return self.post("planner", dict(period=self.period,bank=b["slug"],revision=b["revision"],action=op,**args))

    def draft(self, b, slots=2, selected=("A","B"), **extra):
        data = dict(slots=slots,pool_complete=False,selected=list(selected),offers=[
            {"category":"A","cashback":"4","reward_type":"points","conditions":"порог"},
            {"category":"B","cashback":"3","limit":"500"},
            {"category":"C","cashback":"7"},
            {"category":"Base","cashback":"1","automatic":True}])
        return self.write(b,"draft",**{**data,**extra})

    def test_partial_confirmation_is_actual_not_plan_and_published_per_bank(self):
        b = self.banks()
        one = self.draft(b["vtb"]); self.assertEqual(one.status_code,200,one.json)
        two = self.draft(b["sber"],1,("C",)); self.assertEqual(two.status_code,200,two.json)
        staged = self.banks()
        self.assertEqual(staged["vtb"]["selected"],["a","b"])
        self.assertFalse(staged["vtb"]["confirmed"])
        self.assertEqual(staged["vtb"]["actual"],[])
        with closing(api.connect()) as c:
            self.assertEqual(c.execute("select count(*) from cashbacks").fetchone()[0],0)
            self.assertFalse(api.catalog.month_is_complete(c,"primary",api.catalog.resolve_bank(c,"vtb")["id"],self.period))
        self.assertEqual(self.write(staged["vtb"],"confirm",actual=["A"]).status_code,400)
        r=self.write(staged["vtb"],"confirm",actual=["A","C","Base"],manually_confirmed=True)
        self.assertEqual(r.status_code,200,r.json)
        after=self.banks()
        self.assertEqual(after["vtb"]["selected"],["a","b"])
        self.assertEqual({x["category"] for x in after["vtb"]["actual"]},{"A","C","Base"})
        self.assertTrue(after["vtb"]["confirmed"]); self.assertFalse(after["sber"]["confirmed"])
        self.assertEqual(after["sber"]["selected"],["c"])
        public=self.client.get("/cashback/api/month?month="+self.period).json["banks"]
        tab={b["slug"]:b for b in public}
        self.assertEqual(tab["sber"]["entries"],[])
        self.assertIn("баллами",next(x for x in tab["vtb"]["entries"] if x["category"]=="A")["note"])
        self.assertEqual(next(x for x in after["vtb"]["actual"] if x["category"]=="A")["reward_type"],"points")
        with closing(api.connect()) as c:
            self.assertTrue(api.catalog.month_is_complete(c,"primary",api.catalog.resolve_bank(c,"vtb")["id"],self.period))
            self.assertFalse(api.catalog.month_is_complete(c,"primary",api.catalog.resolve_bank(c,"sber")["id"],self.period))

    def test_limit_zero_unknown_automatic_and_incomplete(self):
        b=self.banks()["alfa"]
        self.assertIsNone(b["slots"]); self.assertFalse(b["pool_complete"])
        self.assertEqual(self.draft(b,0,("A",)).status_code,400)
        self.assertEqual(self.draft(b,1,("A","B")).status_code,400)
        self.assertEqual(self.draft(b,2,("Base",)).status_code,400)
        self.assertEqual(self.draft(b,True,()).status_code,400)
        r=self.draft(b,None,("A","B")); self.assertEqual(r.status_code,200)
        self.assertIsNone(r.json["bank"]["slots"])
        b=r.json["bank"]
        r=self.draft(b,1,("A",),offers=[dict(category="A",cashback="",reward_type="unknown")])
        self.assertEqual(r.status_code,200)
        self.assertEqual(self.write(r.json["bank"],"confirm",actual=["A"],manually_confirmed=True).status_code,400)

    def test_stale_writes_mcp_changes_and_history(self):
        first=self.banks()["vtb"]
        b=self.draft(first).json["bank"]
        self.assertEqual(self.draft(first,selected=[]).status_code,409)
        self.assertEqual(self.draft(b).json["bank"]["revision"],b["revision"]) # no-op does not add a revision
        with closing(api.connect()) as c, c:
            self.assertEqual(c.execute("select count(*) from planner_changes").fetchone()[0],1)
            c.execute("UPDATE offer_drafts SET entries_json=?", (json.dumps([dict(category="Changed",cashback="2%")]),))
        self.assertEqual(self.write(b,"confirm",actual=["A"],manually_confirmed=True).status_code,409)
        b=self.banks()["vtb"]
        self.assertEqual(b["offers"][0]["category"],"Changed")
        before=b["actual_revision"]
        accepted=self.write(b,"confirm",actual=["Changed"],manually_confirmed=True)
        self.assertEqual(accepted.status_code,200,accepted.json)
        legacy=dict(month=self.period,bank_slug="vtb",reward_type="rubles",complete=True,
                    entries=[dict(category="Old",cashback="1")])
        self.assertEqual(self.post("save",dict(legacy,actual_revision=before)).status_code,409)
        self.assertEqual(self.post("save",legacy).status_code,409)
        stored=self.banks()["vtb"]
        self.assertEqual(self.post("save",dict(legacy,actual_revision=stored["actual_revision"])).status_code,200)
        self.assertEqual(self.write(stored,"confirm",actual=["Changed"],manually_confirmed=True).status_code,409)

    def test_profile_switch_and_publication_failure(self):
        old = self.banks()["vtb"]
        self.assertEqual(self.write(old,"draft",profile="secondary").status_code,409)
        b = self.draft(old).json["bank"]
        with patch.object(api.catalog, "publish_web", side_effect=OSError("fixture disk")):
            r = self.write(b,"confirm",actual=["A"],manually_confirmed=True)
        self.assertEqual(r.status_code,200)
        self.assertIn("warning",r.json)
        self.assertEqual(self.banks()["vtb"]["actual"][0]["category"],"A")

    def test_two_tabs_racing_same_bank(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        b = self.banks()["vtb"]
        gate = Barrier(2)
        def submit(name):
            client = api.app.test_client()
            client.post("/cashback/api/login", json=dict(person="primary",code=self.codes["primary"]), headers=self.headers)
            gate.wait(timeout=5)
            return client.post("/cashback/api/planner", json=dict(action="draft",period=self.period,
                bank="vtb",revision=b["revision"],slots=1,pool_complete=True,selected=[name],
                offers=[dict(category=name,cashback="1")]), headers=self.headers).status_code
        with ThreadPoolExecutor(max_workers=2) as ex:
            self.assertEqual(sorted(ex.map(submit,["One","Two"])),[200,409])
        self.assertEqual(len(self.banks()["vtb"]["selected"]),1)

    def test_week_month_profile_are_separate(self):
        b=self.banks()["alfa"]; self.assertEqual(self.draft(b).status_code,200)
        self.period="2027-W01"
        weekly=self.banks(); self.assertEqual(set(weekly),{"alfa"}); w=weekly["alfa"]
        self.assertEqual((w["slots"],w["offers"]),(1,[]))
        r=self.draft(w,1,("A",),offers=[dict(category="A",cashback="9")])
        self.assertEqual(r.status_code,200,r.json)
        self.assertEqual(self.write(r.json["bank"],"confirm",actual=["A"],manually_confirmed=True).status_code,200)
        self.period="2027-02"; self.assertEqual(self.banks()["alfa"]["offers"],[])
        self.period="2027-01"; month=self.banks()["alfa"]
        self.assertEqual(month["selected"],["a","b"]);self.assertFalse(month["confirmed"])
        self.login("secondary"); self.assertEqual(self.banks(),{})
        self.assertEqual(self.draft(month).status_code,403)
        self.post("logout",{}); self.assertEqual(self.client.get("/cashback/api/planner?period="+self.period).status_code,401)
