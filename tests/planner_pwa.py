"""Exercise the actual Flask routes + PWA on loopback with only synthetic data.

Run: python tests/planner_pwa.py (Playwright Chromium required).
"""
import os
import sys
import tempfile
import threading
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from flask import abort, send_file
from playwright.sync_api import sync_playwright, expect
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def run():
    with tempfile.TemporaryDirectory() as td:
        private = Path(td)
        os.environ["CASHBACK_HERMES_HOME"] = td
        os.environ["CASHBACK_WEB_DATA"] = str(private/"data.json")
        # Never use the operator's config or authentication for this fixture.
        os.environ["CASHBACK_AUTH_FILE"] = str(private/"test-auth.json")
        os.environ["CASHBACK_TIMEZONE"] = "UTC"
        os.environ["CASHBACK_DEFAULT_PROFILE"] = "primary"
        os.environ["CASHBACK_PROFILES_JSON"] = '[["primary","Fixture profile","primary"]]'
        os.environ.pop("CASHBACK_CONFIG_FILE",None)
        import api_server as api
        codes=api.create_auth_file()
        period=datetime.now(api.catalog.TZ).strftime("%Y-%m")
        with closing(api.connect()) as conn, conn:
            for slug in ("vtb","sber"):
                api.catalog.ensure_profile_bank(conn,"primary",api.catalog.resolve_bank(conn,slug)["id"])
            conn.commit(); api.catalog.publish_web(conn)

        @api.app.get("/cashback/",defaults={"name":"index.html"})
        @api.app.get("/cashback/<path:name>")
        def fixture_static(name):
            if name=="data.json": return send_file(private/"data.json")
            allowed={"index.html","styles.css","app.js","editor.js","planner.js","manifest.json","sw.js"}
            if name not in allowed and not (name.endswith(".png") and Path(name).name==name or
                    name.startswith("assets/banks/") and name.count("/")==2 and name.endswith(".png")):
                abort(404)
            return send_file(ROOT/name)

        http=make_server("127.0.0.1",0,api.app,threaded=True)
        origin=f"http://127.0.0.1:{http.server_port}"
        worker=threading.Thread(target=http.serve_forever,daemon=True);worker.start()
        try:
            with patch.object(api,"ORIGIN",origin), sync_playwright() as pw:
                browser=pw.chromium.launch()
                ctx=browser.new_context(viewport={"width":390,"height":844},is_mobile=True,has_touch=True)
                page=ctx.new_page()
                errors=[]; page.on("pageerror",lambda err:errors.append(str(err)))
                page.goto(origin+"/cashback/")
                page.locator("#openPlanner").click()
                page.locator("#editCode").fill(codes["primary"])
                page.locator("#unlockForm button[type=submit]").click()
                dlg=page.locator("#plannerDialog")
                expect(dlg).to_be_visible()
                expect(dlg.locator("[data-go]")).to_have_count(4)  # all configured banks, even empty ones
                assert dlg.evaluate("d=>d.scrollWidth <= d.clientWidth + 2")
                def card(slug):
                    btn=dlg.locator('[data-go="'+slug+'"]')
                    if btn.get_attribute("aria-pressed")!="true":btn.click()
                    return dlg.locator('[data-bank="'+slug+'"]')
                def setup(slug, rows, slots):
                    card(slug).get_by_text("Изменить предложения и места").click()
                    if slots is not None: page.locator("#plSlots").fill(str(slots))
                    for i,(category,rate,unit,auto) in enumerate(rows):
                        if i: dlg.locator("[data-do=add]").click()
                        r=dlg.locator(".pl-row").nth(i)
                        r.locator("[data-f=category]").fill(category)
                        r.locator("[data-f=cashback]").fill(rate)
                        r.locator("[data-f=reward_type]").select_option(unit)
                        if auto:r.locator("[data-f=automatic]").check()
                    dlg.get_by_text("Сохранить предложения",exact=True).click()
                    expect(card(slug)).to_be_visible()
                setup("vtb",[("Аптеки","3","rubles",False),("Кафе","2","rubles",False),
                            ("Кино","8","points",False),("Базовое","1","rubles",True)],2)
                setup("sber",[("Аптеки","7","points",False)],None)
                expect(card("sber")).to_contain_text("лимит неизвестен")
                card("vtb").locator("[data-details]").first.click()
                expect(card("vtb").locator(".pl-peers")).to_contain_text("баллами")
                expect(card("vtb").locator(".pl-amount").first).to_contain_text("рублями")
                def pick(c,i):
                    # Click, rather than expecting immediate optimistic state while the CAS write is pending.
                    c.locator("[data-pick]").nth(i).click()
                    expect(c.locator("[data-pick]").nth(i)).to_be_checked()
                stale=ctx.new_page();stale.goto(origin+"/cashback/");stale.locator("#openPlanner").click()
                stale.locator("[data-go=vtb]").click()
                pick(card("vtb"),0); pick(card("vtb"),1); pick(card("sber"),0)
                stale.locator("[data-pick]").nth(2).click()
                expect(stale.locator(".pl-message")).to_contain_text("снова откройте план")
                expect(stale.locator("[data-pick]").nth(2)).not_to_be_checked()
                stale.close()
                expect(card("vtb").locator("[data-pick]").nth(2)).to_be_disabled()
                expect(card("vtb")).to_contain_text("2 из 2")
                card("vtb").locator("[data-details]").first.click()
                expect(card("vtb").locator(".pl-peers")).to_contain_text("уже в плане")
                page.reload();page.locator("#openPlanner").click()
                expect(card("vtb")).to_contain_text("2 из 2")
                expect(card("sber")).to_contain_text("не подтверждено")
                card("vtb").get_by_text("Сверить с банком").click()
                dlg.locator("[data-actual]").nth(1).uncheck()
                dlg.locator("[data-actual]").nth(2).check()
                dlg.locator("#plManual").check()
                dlg.get_by_text("Подтвердить этот банк",exact=True).click()
                expect(dlg.locator(".pl-actual")).to_contain_text("Кино")
                expect(card("vtb").locator(".pl-actual")).not_to_contain_text("Кафе")
                expect(card("sber").locator(".pl-actual")).to_contain_text("не подтверждено")
                expect(dlg.locator(".pl-summary")).to_contain_text("Аптеки, Кафе")
                dlg.get_by_role("button",name="Закрыть").click()
                expect(page.locator("#banks")).to_contain_text("Кино")
                expect(page.locator("#banks")).not_to_contain_text("Кафе")
                page.locator("#openPlanner").click()
                other="2029-06" if period!="2029-06" else "2029-07"
                dlg.locator(".pl-date>summary").click()
                page.locator("#plPeriod").fill(other)
                expect(card("vtb")).to_contain_text("0 предложений")
                dlg.locator(".pl-date>summary").click()
                page.locator("#plPeriod").fill(period)
                expect(card("vtb")).to_contain_text("2 из 2")
                dlg.locator(".pl-date>summary").click()
                page.locator("#plMode").select_option("week")
                expect(dlg.locator("[data-go]")).to_have_count(1)
                expect(dlg.locator(".pl-bank h3")).to_have_text("Альфа-Банк")
                dlg.locator("[data-do=edit]").click()
                expect(dlg.locator("#plSlots")).to_have_value("1")
                expect(dlg.locator("#plSlots")).to_have_attribute("readonly","")
                assert not errors,errors
                from planner_layout import exercise, verify_cache_upgrade
                exercise(browser,origin,ctx.cookies())
                verify_cache_upgrade(browser,origin)
                browser.close()
        finally:
            http.shutdown();worker.join(5);http.server_close()
        print("PASS: authenticated mobile PWA; two banks, different units, automatic slot, cap, duplicate, reload, partial actual A/C, old period")


if __name__=="__main__":
    run()
