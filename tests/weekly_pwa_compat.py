from pathlib import Path
from datetime import datetime, date
from zoneinfo import ZoneInfo
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json,mimetypes,threading,sys,tempfile
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright,expect
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"hermes"))
import cashback_promokodovich as catalog
now=date(2026,12,31)
period=now.strftime("%Y-%m")
week=catalog.week_period(now)

with tempfile.TemporaryDirectory() as td, closing(catalog.connect(Path(td)/"fixture.db")) as db:
    bank=catalog.resolve_bank(db,"alfa")
    for owner,monthly,weekly in [("primary","MonthlyFixture","WeeklyFixture"),("secondary","OtherMonthly","OtherWeekly")]:
        catalog.replace_month(db,owner,"alfa",period,[{"category":monthly,"cashback":"3%"}],"manual","fixture")
        catalog.add_week_choice(db,owner,bank,week,{"category":weekly,"cashback":"7%"},"manual","fixture")
        catalog.replace_month(db,owner,"alfa","2027-01",[{"category":"January"+monthly,"cashback":"4%"}],"manual","fixture")
    payload=catalog.web_payload(db,period,on_date=now)
    january=catalog.web_payload(db,"2027-01",on_date=date(2027,1,1))
    current_payload={"value":payload}
    bank_catalog={"banks":[{"name":"Alfa","slug":"alfa","reward_type":"rubles"}]}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def do_GET(self):
            path=urlparse(self.path).path
            if path in ("/cashback/data.json","/cashback/api/month"):
                body=json.dumps(current_payload["value"],ensure_ascii=False).encode("utf-8");mime="application/json"
            elif path=="/cashback/api/session":
                body=b'{"authenticated":true,"person":"primary"}';mime="application/json"
            elif path=="/cashback/api/editor-state":
                body=json.dumps({"banks":payload["profiles"][0]["banks"]},ensure_ascii=False).encode("utf-8");mime="application/json"
            elif path=="/cashback/api/catalog":
                body=json.dumps(bank_catalog).encode("utf-8");mime="application/json"
            elif path.startswith("/cashback/"):
                name=path.removeprefix("/cashback/") or "index.html"
                allowed={"index.html","styles.css","app.js","editor.js","planner.js","manifest.json","sw.js","brand-mascot-v3.png","app-icon-192-v3.png","app-icon-512-v3.png"}
                if name not in allowed and not (name.startswith("assets/banks/") and name.count("/")==2 and name.endswith(".png") and ".." not in name):
                    self.send_error(404);return
                asset=ROOT/name
                if not asset.is_file(): self.send_error(404);return
                body=asset.read_bytes();mime=mimetypes.guess_type(name)[0] or "application/octet-stream"
            else:
                self.send_error(404);return
            self.send_response(200);self.send_header("Content-Type",mime);self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)
    server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True)
            ctx=browser.new_context(viewport={"width":390,"height":844},is_mobile=True,has_touch=True)
            page=ctx.new_page()
            errors=[]
            page.on("pageerror",lambda e: errors.append(str(e)))
            page.clock.install(time=datetime(2026,12,31,12,0,tzinfo=catalog.TZ))
            page.goto(f"http://127.0.0.1:{server.server_port}/cashback/")
            expect(page.get_by_text("MonthlyFixture",exact=True)).to_be_visible(timeout=10000)
            expect(page.get_by_text("WeeklyFixture",exact=True)).to_be_visible()
            assert page.get_by_text("OtherWeekly",exact=True).count()==0
            page.locator('#toggleEdit').click()
            page.locator('[data-bank-edit="alfa"]').click()
            expect(page.locator("#cashbackEditForm")).to_be_visible()
            assert page.locator('[data-field="category"]').count()==1
            assert page.locator('[data-field="category"]').input_value()=="MonthlyFixture"
            page.locator('[data-close]').click()
            page.locator('button[data-profile="secondary"]').click()
            expect(page.get_by_text("OtherWeekly",exact=True)).to_be_visible()
            assert page.get_by_text("WeeklyFixture",exact=True).count()==0
            page.locator('button[data-profile="primary"]').click()
            page.wait_for_function("navigator.serviceWorker.controller !== null", timeout=15000)
            page.reload()
            expect(page.get_by_text("WeeklyFixture",exact=True)).to_be_visible()
            # The same ISO week spans the calendar year. Both months keep distinct monthly entries.
            current_payload["value"]=january
            page.clock.set_system_time(datetime(2027,1,1,12,0,tzinfo=catalog.TZ))
            page.reload()
            expect(page.get_by_text("JanuaryMonthlyFixture",exact=True)).to_be_visible(timeout=10000)
            expect(page.get_by_text("WeeklyFixture",exact=True)).to_be_visible()
            assert page.get_by_text("MonthlyFixture",exact=True).count()==0
            ctx.set_offline(True)
            page.reload()
            expect(page.get_by_text("WeeklyFixture",exact=True)).to_be_visible()
            expect(page.get_by_text("JanuaryMonthlyFixture",exact=True)).to_be_visible()
            expect(page.locator("#mode")).to_have_text("офлайн-копия")
            # Move the clock across the exact start of Monday; cached past selection
            # remains history but must not be presented as the active weekly category.
            # Simulate the app returning from background offline, without a reload.
            page.clock.set_system_time(datetime(2027,1,4,0,0,tzinfo=catalog.TZ))
            page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
            expect(page.locator('[aria-label="Недельный кэшбэк"]')).to_have_count(0)
            expect(page.locator('details.weekly-history')).to_be_visible()
            # Simulate an app left continuously open through midnight. Timer, not networking.
            page.clock.set_system_time(datetime(2027,1,3,23,59,45,tzinfo=catalog.TZ))
            page.evaluate("window.dispatchEvent(new Event('focus'))")
            expect(page.locator('[aria-label="Недельный кэшбэк"]')).to_be_visible()
            page.clock.fast_forward(31000)
            expect(page.locator('[aria-label="Недельный кэшбэк"]')).to_have_count(0)
            expect(page.locator('details.weekly-history')).to_be_visible()
            assert not page.locator('details.weekly-history').get_attribute('open')
            assert not errors,errors
            browser.close()
        print("PASS: actual PWA, two profiles, editor excludes week, service-worker offline and Monday expiry")
    finally:
        server.shutdown();server.server_close()
