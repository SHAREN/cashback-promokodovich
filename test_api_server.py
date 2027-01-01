#!/usr/bin/env python3
"""Offline test suite for profile isolation and manual editing."""
import json
import sys
import types
from contextlib import closing
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import api_server as api


class EditorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        home = Path(self.temp.name)
        self.auth_patch = patch.object(api, "AUTH_PATH", home / "auth.json")
        self.db_patch = patch.object(api.catalog, "DEFAULT_DB", home / "db.sqlite3")
        self.publish_patch = patch.object(api.catalog, "publish_web", lambda conn: home / "data.json")
        for p in (self.auth_patch, self.db_patch, self.publish_patch):
            p.start()
            self.addCleanup(p.stop)
        api._failures.clear()
        api._otp_challenges.clear()
        api._otp_last_request.clear()
        api._otp_ip_requests.clear()
        self.codes = api.create_auth_file()
        self.client = api.app.test_client()
        self.headers = {"Origin":"https://example.invalid",
                        "X-Cashback-Editor":"1"}
        api.catalog.connect(api.catalog.DEFAULT_DB).close()

    def post(self, url, body):
        return self.client.post("/cashback/api/" + url, json=body, headers=self.headers)

    def login(self, person):
        response = self.post("login", {"person":person,"code":self.codes[person]})
        self.assertEqual(response.status_code,200,response.get_json())

    def save(self, name="Новый Банк", slug="", rate="7%", month="2026-11"):
        state = self.client.get("/cashback/api/editor-state?month="+month).get_json().get("banks", [])
        rev = next((b["actual_revision"] for b in state if b["slug"] == slug or b["name"] == name), "new")
        return self.post("save", {
            "actual_revision":rev, "month":month,"bank_slug":slug,"bank_name":name,
            "reward_type":"rubles","complete":True,
            "entries":[{"category":"Кафе и рестораны","cashback":rate,
                        "limit":"до 500 ₽","conditions":"от 1000 ₽"}]})

    def test_existing_profile_identity_mismatch_fails_closed(self):
        with closing(api.catalog.connect(api.catalog.DEFAULT_DB)) as conn:
            with patch.object(api.catalog, "SEED_PROFILES", [["different", "Other", "different"]]):
                with self.assertRaisesRegex(ValueError, "Configured profile identities"):
                    api.catalog.init_db(conn)
            self.assertEqual({row["person_key"] for row in conn.execute("SELECT person_key FROM profiles")}, {"primary", "secondary"})

    def test_needs_auth_and_valid_origin(self):
        self.assertEqual(self.save().status_code,401)
        bad = self.client.post("/cashback/api/login",json={
            "person":"primary","code":self.codes["primary"]},headers={"X-Cashback-Editor":"1"})
        self.assertEqual(bad.status_code,403)
        self.login("primary")
        self.assertEqual(self.save().status_code,200)

    def test_two_users_are_isolated(self):
        self.login("primary")
        saved = self.save(rate="7%")
        self.assertEqual(saved.status_code,200,saved.get_json())
        primary = self.client.get("/cashback/api/month?month=2026-11").get_json()
        bank = next(b for b in primary["profiles"][0]["banks"] if b["name"]=="Новый Банк")
        slug = bank["slug"]
        self.assertEqual(bank["entries"][0]["cashback"],"7%")
        secondary = next(p for p in primary["profiles"] if p["key"]=="secondary")
        self.assertFalse(secondary["banks"])

        self.login("secondary")
        response = self.save(name="Новый Банк",slug=slug,rate="3%")
        self.assertEqual(response.status_code,200,response.get_json())
        after = self.client.get("/cashback/api/month?month=2026-11").get_json()
        owners = {p["key"]:p for p in after["profiles"]}
        self.assertEqual(owners["primary"]["banks"][-1]["entries"][0]["cashback"],"7%")
        self.assertEqual(owners["secondary"]["banks"][0]["entries"][0]["cashback"],"3%")

    def test_removal_only_hides_bank_for_current_profile_and_can_be_restored(self):
        self.login("primary")
        self.assertEqual(self.save(rate="7%").status_code, 200)
        data = self.client.get("/cashback/api/month?month=2026-11").get_json()
        slug = next(b["slug"] for b in data["profiles"][0]["banks"]
                    if b["name"] == "Новый Банк")
        self.login("secondary")
        self.assertEqual(self.save(slug=slug, rate="3%").status_code, 200)
        self.assertEqual(self.post("remove-bank", {"bank_slug": slug}).status_code, 400)
        result = self.post("remove-bank", {"bank_slug": slug, "confirm": True})
        self.assertEqual(result.status_code, 200, result.get_json())
        self.assertTrue(result.get_json()["history_preserved"])
        page = self.client.get("/cashback/api/month?month=2026-11").get_json()
        owners = {p["key"]: p for p in page["profiles"]}
        self.assertEqual(owners["primary"]["banks"][-1]["name"], "Новый Банк")
        self.assertEqual(owners["secondary"]["banks"], [])
        with closing(api.connect()) as conn:
            stored = conn.execute(
                "SELECT COUNT(*) AS n FROM cashbacks WHERE person_key='secondary'"
            ).fetchone()["n"]
            self.assertEqual(stored, 1)
        restored = self.save(slug=slug, rate="5%")
        self.assertEqual(restored.status_code, 200, restored.get_json())
        page = self.client.get("/cashback/api/month?month=2026-11").get_json()
        owners = {p["key"]: p for p in page["profiles"]}
        self.assertEqual(owners["secondary"]["banks"][0]["entries"][0]["cashback"], "5%")
        self.assertEqual(owners["primary"]["banks"][-1]["entries"][0]["cashback"], "7%")

    def test_remove_bank_requires_session(self):
        response = self.post("remove-bank", {"bank_slug": "vtb", "confirm": True})
        self.assertEqual(response.status_code, 401)

    def test_rate_is_numeric_without_percent_and_uses_bank_percent_in_storage(self):
        self.login("primary")
        for rate, expected in (("3", "3%"), ("1,5", "1,5%"), ("2.5", "2,5%")):
            result = self.save(rate=rate)
            self.assertEqual(result.status_code, 200, result.get_json())
            data = self.client.get("/cashback/api/month?month=2026-11").get_json()
            self.assertEqual(data["profiles"][0]["banks"][-1]["entries"][0]["cashback"], expected)

    def test_reward_type_can_change_only_for_active_profile(self):
        self.login("primary")
        self.assertEqual(self.save(rate="5").status_code, 200)
        data = self.client.get("/cashback/api/month?month=2026-11").get_json()
        slug = data["profiles"][0]["banks"][-1]["slug"]
        self.login("secondary")
        self.assertEqual(self.save(slug=slug, rate="2").status_code, 200)
        self.login("primary")
        state = self.client.get("/cashback/api/editor-state?month=2026-11").get_json()["banks"]
        rev = next(b["actual_revision"] for b in state if b["slug"] == slug)
        response = self.post("save", {
            "actual_revision": rev, "month": "2026-11", "bank_slug": slug, "reward_type": "points",
            "complete": True, "entries": [{"category": "Кафе", "cashback": "5"}],
        })
        self.assertEqual(response.status_code, 200, response.get_json())
        data = self.client.get("/cashback/api/month?month=2026-11").get_json()
        owners = {p["key"]: p for p in data["profiles"]}
        self.assertEqual(owners["primary"]["banks"][-1]["reward_type"], "points")
        self.assertEqual(owners["secondary"]["banks"][0]["reward_type"], "rubles")

    def test_telegram_otp_is_private_one_time_expiring_and_rate_limited(self):
        sent = []
        with patch.object(api, "send_otp_telegram", side_effect=lambda p, c: sent.append((p,c))):
            response = self.post("request-code", {"person":"primary"})
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertNotIn(sent[0][1], json.dumps(response.get_json()))
        self.assertEqual(sent[0][0], "primary")
        self.assertEqual(len(sent[0][1]), 8)
        self.assertEqual(self.post("request-code", {"person":"primary"}).status_code, 429)
        self.assertNotIn(sent[0][1], str(api._otp_challenges))
        self.assertEqual(self.post("login", {"person":"secondary", "code":sent[0][1]}).status_code, 401)
        self.assertEqual(self.post("login", {"person":"primary", "code":sent[0][1]}).status_code, 200)
        self.assertEqual(self.post("logout", {}).status_code, 200)
        self.assertEqual(self.post("login", {"person":"primary", "code":sent[0][1]}).status_code, 401)

    def test_otp_rejects_malformed_profile_type(self):
        for person in ([], {}, 42, None):
            self.assertEqual(self.post("request-code", {"person": person}).status_code, 400)

    def test_otp_uses_configured_hermes_key_and_rejects_wrong_recipient(self):
        helper = types.ModuleType("people_reminders")
        helper.resolve_person = lambda name: ("recipient_a", {"telegram_target": "telegram:fixture-a"})
        calls = []
        helper.send_telegram = lambda target, message: calls.append(target)
        with patch.object(api.catalog, "SEED_PROFILES", [["primary", "Profile 1", "recipient_a"]]), patch.dict(sys.modules, {"people_reminders": helper}):
            api.send_otp_telegram("primary", "12345678")
            helper.resolve_person = lambda name: ("wrong", {"telegram_target": "telegram:fixture-b"})
            with self.assertRaises(RuntimeError):
                api.send_otp_telegram("primary", "12345678")
        self.assertEqual(calls, ["telegram:fixture-a"])

    def test_telegram_otp_expiration_and_delivery_failure(self):
        with patch.object(api, "send_otp_telegram", side_effect=RuntimeError("secret")):
            response = self.post("request-code", {"person":"secondary"})
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("secret", json.dumps(response.get_json()))
        with patch.object(api, "send_otp_telegram", return_value=None):
            response = self.post("request-code", {"person":"secondary"})
        self.assertEqual(response.status_code, 200)
        challenge = api._otp_challenges["secondary"]
        challenge["expires"] = 0
        self.assertEqual(self.post("login", {"person":"secondary","code":"00000000"}).status_code, 401)

    def test_hermes_delivery_uses_only_fixed_profile_mapping_without_llm(self):
        people_reminders = types.ModuleType("people_reminders")
        recipients = {"Profile 1": ("primary", {"telegram_target": "telegram:fixture-one"}),
                      "Profile 2": ("secondary", {"telegram_target": "telegram:fixture-two"})}
        people_reminders.resolve_person = recipients.__getitem__
        calls = []
        people_reminders.send_telegram = lambda target, message: calls.append((target, message))
        with patch.dict(sys.modules, {"people_reminders": people_reminders}):
            api.send_otp_telegram("primary", "12345678")
            api.send_otp_telegram("secondary", "87654321")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][0], people_reminders.resolve_person("Profile 1")[1]["telegram_target"])
        self.assertEqual(calls[1][0], people_reminders.resolve_person("Profile 2")[1]["telegram_target"])
        self.assertNotEqual(calls[0][0], calls[1][0])
        self.assertIn("12345678", calls[0][1])
        self.assertIn("87654321", calls[1][1])
        self.assertNotIn("12345678", calls[1][1])

    def test_future_month_copy_is_draft_and_refuses_overwrite(self):
        self.login("primary")
        self.assertEqual(self.save().status_code,200)
        info = self.client.get("/cashback/api/month?month=2026-11").get_json()
        slug = next(b["slug"] for b in info["profiles"][0]["banks"] if b["name"]=="Новый Банк")
        body = {"source_month":"2026-11","target_month":"2026-12","bank_slug":slug}
        first = self.post("copy",body)
        self.assertEqual(first.status_code,200,first.get_json())
        self.assertFalse(first.get_json()["complete"])
        self.assertEqual(self.post("copy",body).status_code,409)
        data = self.client.get("/cashback/api/month?month=2026-12").get_json()
        copied = next(b for b in data["profiles"][0]["banks"] if b["slug"]==slug)
        self.assertFalse(copied["complete"])
        self.assertEqual(copied["entries"][0]["cashback"],"7%")

    def test_changing_entire_month_updates_one_profile_only(self):
        self.login("primary")
        self.assertEqual(self.save().status_code,200)
        info = self.client.get("/cashback/api/month?month=2026-11").get_json()
        slug = next(b["slug"] for b in info["profiles"][0]["banks"] if b["name"]=="Новый Банк")
        state = self.client.get("/cashback/api/editor-state?month=2026-11").get_json()["banks"]
        rev = next(b["actual_revision"] for b in state if b["slug"] == slug)
        result = self.post("save",{"actual_revision":rev,"month":"2026-11","bank_slug":slug,
            "reward_type":"rubles","complete":False,
            "entries":[{"category":"Все покупки","cashback":"1,5%"}]})
        self.assertEqual(result.status_code,200,result.get_json())
        page = self.client.get("/cashback/api/month?month=2026-11").get_json()
        bank = next(b for b in page["profiles"][0]["banks"] if b["slug"]==slug)
        self.assertEqual([x["category"] for x in bank["entries"]],["Все покупки"])
        self.assertFalse(bank["complete"])


if __name__ == "__main__":
    unittest.main()
