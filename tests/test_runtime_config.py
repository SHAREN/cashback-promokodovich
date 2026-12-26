import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
CLI=ROOT/"hermes"/"cashback_promokodovich.py"


class RuntimeConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        home=Path(self.temp.name)
        self.state=home/"cashback-promokodovich"
        self.state.mkdir()
        self.config=self.state/"runtime-config.json"
        self.env={k:v for k,v in os.environ.items() if not k.startswith("CASHBACK_")}
        self.env.update({"CASHBACK_HERMES_HOME":str(home), "PYTHONIOENCODING":"utf-8"})
        self.settings={
            "CASHBACK_PROFILES_JSON":json.dumps([["owner_sample","Owner Fixture","recipient_a"],
                                                 ["guest_sample","Guest Fixture","recipient_b"]]),
            "CASHBACK_DEFAULT_PROFILE":"owner_sample",
            "CASHBACK_TIMEZONE":"Pacific/Auckland",
            "CASHBACK_WEB_DATA":str(self.state/"test-data.json"),
            "CASHBACK_AUTH_FILE":str(self.state/"test-auth.json"),
            "CASHBACK_ORIGIN":"https://fixture.invalid",
        }

    def write_config(self, value=None):
        self.config.write_text(json.dumps(self.settings if value is None else value),encoding="utf-8")
        self.config.chmod(0o600)

    def cli(self,*args,ok=True,env=None):
        cmd=subprocess.run([sys.executable,"-B",str(CLI),*args],cwd=ROOT,
                           env=env or self.env, capture_output=True,encoding="utf-8")
        self.assertEqual(cmd.returncode==0,ok,cmd.stderr)
        return cmd.stdout

    def test_absent_implicit_config_is_fresh_only_and_explicit_missing_fails(self):
        data=json.loads(self.cli("profiles"))
        self.assertEqual({row["person_key"] for row in data},{"primary","secondary"})
        self.cli("profiles",ok=False,env={**self.env,"CASHBACK_CONFIG_FILE":str(self.state/"missing.json")})
        self.write_config()
        self.cli("profiles",ok=False) # Existing example DB cannot silently change identity.

    def test_legacy_cron_command_and_profiles_use_shared_config(self):
        self.write_config()
        rows=json.loads(self.cli("profiles"))
        self.assertEqual({r["person_key"] for r in rows},{"owner_sample","guest_sample"})
        self.cli("bank-weekly","alfa","on","--person","owner_sample")
        # Same command structure as existing scheduler; dry-run guarantees no external send.
        result=json.loads(self.cli("daily-sync","--notify","--dry-run","--date","2026-12-28","--json"))
        self.assertEqual(result["person"]["key"],"owner_sample")
        self.assertEqual(result["weekly_period"],"2026-W53")
        self.assertEqual(len(result["weekly_missing"]),1)
        self.assertFalse(result["weekly_notified"])
        other=json.loads(self.cli("daily-sync","--notify","--dry-run","--date","2026-12-28","--person","guest_sample","--json"))
        self.assertFalse(other["weekly_missing"])
        self.assertFalse(other["weekly_notified"])
        self.cli("profiles",ok=False,env={**self.env,"CASHBACK_DEFAULT_PROFILE":"unknown"})

    def test_malformed_and_unknown_config_fail_closed_with_no_database(self):
        for bad in ({"SECRET":"not-an-allowed-config-key"},{"CASHBACK_TIMEZONE":42},[],{"CASHBACK_DEFAULT_PROFILE":"not-configured"}):
            self.write_config(bad)
            self.cli("profiles",ok=False)
        self.assertFalse((self.state/"cashback.sqlite3").exists())

    def test_environment_overrides_shared_file_without_touching_data(self):
        self.write_config()
        code="import api_server as api; assert api.ORIGIN=='https://override.invalid'; assert api.catalog.TZ.key=='UTC'; assert api.catalog.DEFAULT_PERSON_KEY=='owner_sample'; print('PASS')"
        result=subprocess.run([sys.executable,"-B","-c",code],cwd=ROOT,
                              env={**self.env,"CASHBACK_ORIGIN":"https://override.invalid","CASHBACK_TIMEZONE":"UTC"},
                              capture_output=True,encoding="utf-8")
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stdout.strip(),"PASS")
        self.assertFalse((self.state/"cashback.sqlite3").exists())

    def test_api_otp_resolves_both_configured_recipient_keys_separately(self):
        self.write_config()
        code=r"""
import api_server as api
import types,sys
from unittest.mock import patch
assert api.ORIGIN=="https://fixture.invalid"
assert api.catalog.TZ.key=="Pacific/Auckland"
assert api.catalog.DEFAULT_PERSON_KEY=="owner_sample"
codes=api.create_auth_file()
assert set(codes)=={"owner_sample","guest_sample"}
helper=types.ModuleType("people_reminders")
helper.resolve_person=lambda name: {"Owner Fixture":("recipient_a",{"telegram_target":"telegram:test-a"}),"Guest Fixture":("recipient_b",{"telegram_target":"telegram:test-b"})}[name]
calls=[]
helper.send_telegram=lambda target,message: calls.append((target,message))
headers={"Origin":api.ORIGIN,"X-Cashback-Editor":"1"}
client=api.app.test_client()
with patch.dict(sys.modules,{"people_reminders":helper}), patch.object(api.secrets,"randbelow",side_effect=[12345678,87654321]):
    for person in ("owner_sample","guest_sample"):
        assert client.post("/cashback/api/request-code",json={"person":person},headers=headers).status_code==200
    assert [r[0] for r in calls]==["telegram:test-a","telegram:test-b"]
    assert client.post("/cashback/api/login",json={"person":"guest_sample","code":"12345678"},headers=headers).status_code==401
    assert client.post("/cashback/api/login",json={"person":"owner_sample","code":"12345678"},headers=headers).status_code==200
    assert client.post("/cashback/api/login",json={"person":"guest_sample","code":"87654321"},headers=headers).status_code==200
print("PASS")
"""
        result=subprocess.run([sys.executable,"-B","-c",code],cwd=ROOT,env=self.env,capture_output=True,encoding="utf-8")
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stdout.strip(),"PASS")


if __name__=="__main__":
    unittest.main()
