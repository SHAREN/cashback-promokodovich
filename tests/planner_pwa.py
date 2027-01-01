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
            api.catalog.add_bank(conn,"Авито Кошелёк",["авито-fixture"],"rubles","primary")
            api.catalog.add_bank(conn,"Т-Банк",["t-bank-fixture"],"rubles","primary")
            api.catalog.add_bank(conn,"Wildberries Банк",["wb-fixture"],"points","primary")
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
                expect(dlg.locator("[data-go]")).to_have_count(7)  # all configured banks, even empty ones
                assert dlg.evaluate("d=>d.scrollWidth <= d.clientWidth + 2")
                def card(slug):
                    btn=dlg.locator('[data-go="'+slug+'"]')
                    if btn.get_attribute("aria-pressed")!="true":btn.click()
                    return dlg.locator('[data-bank="'+slug+'"]')
                def setup(slug, rows, slots):
                    c=card(slug)
                    while c.locator("[data-pick]:checked:not(:disabled)").count():
                        check=c.locator("[data-pick]:checked:not(:disabled)").first
                        check.click()
                        expect(dlg).not_to_have_attribute("inert","")
                    c.get_by_text("Изменить предложения и места").click()
                    if slots is not None: page.locator("#plSlots").fill(str(slots))
                    while dlg.locator(".pl-row").count()>1:
                        last=dlg.locator(".pl-row").last
                        if last.get_attribute("open") is None:last.locator("summary").click()
                        last.locator("[data-do=delete]").click()
                    for i,(category,rate,unit,auto) in enumerate(rows):
                        if i: dlg.locator("[data-do=add]").click()
                        r=dlg.locator(".pl-row").nth(i)
                        if r.get_attribute("open") is None:r.locator("summary").click()
                        r.locator("[data-f=category]").fill(category)
                        r.locator("[data-f=cashback]").fill(rate)
                        r.locator("[data-f=reward_type]").select_option(unit)
                        r.locator("[data-f=automatic]").set_checked(auto)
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
                expect(card("vtb").locator(".pl-peers")).to_contain_text("В плане")
                page.reload();page.locator("#openPlanner").click()
                expect(card("vtb")).to_contain_text("2 из 2")
                expect(card("sber")).to_contain_text("не подтверждено")
                expect(dlg.locator("[data-go=vtb]")).to_have_attribute("data-review-state","none")
                card("vtb").get_by_text("Сверить с банком").click()
                dlg.locator(".pl-head [data-do=back]").click()
                expect(dlg.locator("[data-go=vtb]")).to_have_attribute("data-review-state","none")
                card("vtb").get_by_text("Сверить с банком").click()
                dlg.locator("[data-actual]").nth(1).uncheck()
                dlg.locator("[data-actual]").nth(2).check()
                dlg.locator("#plManual").check()
                dlg.get_by_text("Подтвердить этот банк",exact=True).click()
                expect(dlg.locator(".pl-actual")).to_contain_text("Кино")
                expect(dlg.locator("[data-go=vtb]")).to_have_attribute("data-review-state","changed")
                expect(dlg.locator("[data-go=sber]")).to_have_attribute("data-review-state","none")
                expect(card("vtb").locator(".pl-actual")).not_to_contain_text("Кафе")
                expect(card("sber").locator(".pl-actual")).to_contain_text("не подтверждено")
                expect(dlg.locator(".pl-summary")).to_contain_text("Аптеки, Кафе")
                # Direct monthly limit control preserves every chosen category, the automatic base,
                # and the distinct confirmed list. Invalid decrease never reaches the API.
                vtb=card("vtb")
                expect(vtb.locator(".pl-slot")).to_contain_text("2 из 2")
                vtb.locator("[data-do=slots]").click()
                expect(dlg.locator("#plQuickSlots")).to_have_value("2")
                posted=[]
                page.on("request", lambda r: posted.append(r.url) if r.method=="POST" and r.url.endswith("/api/planner") else None)
                dlg.locator("#plQuickSlots").fill("1")
                dlg.get_by_text("Сохранить лимит",exact=True).click()
                expect(dlg.locator(".pl-slot-error")).to_contain_text("Ничего не удалено")
                assert not posted,posted
                expect(vtb.locator("[data-pick]:checked")).to_have_count(3) # two picks plus automatic
                expect(vtb.locator("[data-pick]").last).to_be_disabled()
                dlg.locator("#plQuickSlots").fill("3")
                expect(dlg.locator(".pl-slot-error")).to_be_empty()
                folder=os.environ.get("PLANNER_SCREENSHOTS")
                if folder:
                    Path(folder).mkdir(parents=True,exist_ok=True)
                    page.screenshot(path=str(Path(folder)/"quick-limit-edit-390.png"))
                dlg.get_by_text("Сохранить лимит",exact=True).click()
                expect(vtb.locator(".pl-slot")).to_contain_text("2 из 3")
                expect(vtb.locator("[data-pick]").nth(2)).to_be_enabled()
                expect(vtb.locator("[data-pick]:checked")).to_have_count(3)
                expect(vtb.locator(".pl-actual")).to_contain_text("Кино")
                expect(vtb.locator(".pl-actual")).not_to_contain_text("Кафе")
                page.reload();page.locator("#openPlanner").click()
                expect(card("vtb").locator(".pl-slot")).to_contain_text("2 из 3")
                # A stale second tab cannot overwrite the freshly changed limit.
                stale=ctx.new_page();stale.goto(origin+"/cashback/");stale.locator("#openPlanner").click()
                stale.locator("[data-go=vtb]").click();stale.locator("[data-do=slots]").click()
                stale.locator("#plQuickSlots").fill("4")
                card("vtb").locator("[data-do=slots]").click()
                dlg.locator("#plQuickSlots").fill("")
                dlg.get_by_text("Сохранить лимит",exact=True).click()
                expect(vtb.locator(".pl-slot")).to_contain_text("2 из ?")
                stale.get_by_text("Сохранить лимит",exact=True).click()
                expect(stale.locator(".pl-message")).to_contain_text("снова откройте план")
                stale.close()
                page.reload();page.locator("#openPlanner").click()
                expect(card("vtb").locator(".pl-slot")).to_contain_text("2 из ?")
                card("vtb").locator("[data-do=slots]").click()
                dlg.locator("#plQuickSlots").fill("2")
                dlg.get_by_text("Сохранить лимит",exact=True).click()
                expect(vtb.locator(".pl-slot")).to_contain_text("2 из 2")
                expect(vtb.locator("[data-pick]:checked")).to_have_count(3)
                expect(vtb.locator(".pl-actual")).to_contain_text("Кино")
                # Compact editor: chosen categories cannot silently disappear.
                vtb.get_by_text("Изменить предложения и места").click()
                expect(dlg.locator(".pl-edit-summary")).to_have_count(4)
                expect(dlg.locator("#plEditorDirty")).to_have_text("Нет изменений")
                first=dlg.locator(".pl-row").first
                first.locator("summary").click()
                first.locator("[data-do=delete]").click()
                expect(first.locator(".pl-row-error")).to_contain_text("Сначала снимите отметку")
                expect(dlg.locator(".pl-row")).to_have_count(4)
                first.locator("[data-f=category]").fill("Переименованная категория")
                dlg.get_by_text("Сохранить предложения",exact=True).click()
                expect(dlg.locator("#plEditorError")).to_contain_text("Выбранные категории нельзя")
                first.locator("[data-f=category]").fill("Аптеки")
                dlg.locator("[data-do=add]").click()
                added=dlg.locator(".pl-row").last
                added.locator("[data-f=category]").fill("Новая проверочная категория")
                added.locator("[data-f=cashback]").fill("6,5")
                added.locator("[data-f=reward_type]").select_option("rubles")
                added.locator("[data-f=limit]").fill("До 300 ₽")
                added.locator("[data-f=conditions]").fill("Условие один\nУсловие два")
                added.locator("[data-f=note]").fill("Заметка один\nЗаметка два")
                expect(dlg.locator("#plEditorDirty")).to_have_text("Есть несохранённые изменения")
                dlg.get_by_text("Сохранить предложения",exact=True).click()
                expect(vtb.locator(".pl-offer")).to_have_count(5)
                expect(vtb.locator("[data-pick]:checked")).to_have_count(3)
                expect(vtb.locator(".pl-actual")).to_contain_text("Кино")
                page.reload();page.locator("#openPlanner").click()
                card("vtb").get_by_text("Изменить предложения и места").click()
                added=dlg.locator(".pl-row").last;added.locator("summary").click()
                expect(added.locator("textarea[data-f=conditions]")).to_have_value("Условие один\nУсловие два")
                expect(added.locator("textarea[data-f=note]")).to_have_value("Заметка один\nЗаметка два")
                added.locator("[data-do=delete]").click()
                expect(dlg.locator(".pl-row")).to_have_count(4)
                dlg.locator(".pl-head [data-do=back]").click()
                expect(dlg.locator("#plDiscard")).to_be_visible()
                dlg.get_by_text("Отменить изменения",exact=True).click()
                expect(card("vtb").locator(".pl-offer")).to_have_count(5)
                # A stale edited form retains unsaved text, and does not overwrite the newer copy.
                stale=ctx.new_page();stale.goto(origin+"/cashback/");stale.locator("#openPlanner").click();stale.locator("[data-go=vtb]").click()
                stale.locator("[data-do=edit]").click();oldrow=stale.locator(".pl-row").last;oldrow.locator("summary").click()
                oldrow.locator("[data-f=note]").fill("Устаревшая правка")
                card("vtb").get_by_text("Изменить предложения и места").click()
                added=dlg.locator(".pl-row").last;added.locator("summary").click();added.locator("[data-f=note]").fill("Новая сохранённая правка")
                dlg.get_by_text("Сохранить предложения",exact=True).click()
                expect(card("vtb").locator(".pl-offer")).to_have_count(5)
                stale.get_by_text("Сохранить предложения",exact=True).click()
                expect(stale.locator("#plEditorError")).to_contain_text("снова откройте план")
                expect(stale.locator("#plEditorDirty")).to_contain_text("несохранённые")
                expect(oldrow.locator("[data-f=note]")).to_have_value("Устаревшая правка")
                stale.locator(".pl-head [data-do=back]").click();stale.get_by_text("Отменить изменения",exact=True).click()
                stale.close()
                card("vtb").get_by_text("Изменить предложения и места").click()
                added=dlg.locator(".pl-row").last;added.locator("summary").click()
                expect(added.locator("[data-f=note]")).to_have_value("Новая сохранённая правка")
                added.locator("[data-do=delete]").click()
                dlg.get_by_text("Сохранить предложения",exact=True).click()
                expect(vtb.locator(".pl-offer")).to_have_count(4)
                expect(vtb.locator("[data-pick]:checked")).to_have_count(3)
                expect(vtb.locator(".pl-actual")).to_contain_text("Кино")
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
                card("vtb").locator("[data-pick]").nth(1).click()
                expect(card("vtb").locator("[data-pick]").nth(1)).not_to_be_checked()
                setup("avito-koshelek",[("Рестораны","7","rubles",False),("Кафе","3","rubles",False),("Мобильная связь","5","rubles",False),("ТВ","6","rubles",False),("Интернет","2","rubles",False)],5)
                setup("alfa",[("Кафе и рестораны","4","rubles",False),("Интернет, мобильная связь и ТВ","4","rubles",False),("Кафе","2","rubles",False),("Рестораны","3","rubles",False),("Фастфуд","8","rubles",False),("Все покупки","1","rubles",False),("Кафе и бренд X","9","rubles",False)],3)
                # Until explicitly chosen the other available offer is not an indicator.
                expect(card("alfa").locator(".pl-picked-preview")).to_have_count(0)
                def row(slug,i):return card(slug).locator(".pl-offer").nth(i)
                def badge(slug,i):return row(slug,i).locator(".pl-picked-preview")
                pick(card("avito-koshelek"),0)
                expect(badge("alfa",0)).to_contain_text("В плане: Авито · 7% ₽")
                expect(badge("alfa",0)).to_contain_text("Частично: рестораны")
                expect(badge("alfa",3)).to_have_text("В плане: Авито · 7% ₽")
                expect(badge("alfa",2)).to_have_count(0) # cafes != restaurants
                expect(badge("alfa",4)).to_have_count(0) # fast food
                expect(badge("alfa",5)).to_have_count(0) # all purchases
                expect(badge("alfa",6)).to_have_count(0) # brand-specific
                assert not row("alfa",0).locator(".pl-detail-body").is_visible()
                row("alfa",0).locator("[data-details]").click()
                expect(row("alfa",0).locator(".pl-peers")).to_contain_text("Рестораны · пересечение: рестораны")
                # Choose a knowingly duplicated category; reverse overlap is visible too.
                pick(card("alfa"),0)
                expect(badge("avito-koshelek",0)).to_contain_text("В плане: Альфа · 4% ₽")
                expect(badge("avito-koshelek",0)).to_contain_text("Частично: рестораны")
                # Another bank's cafes and restaurants paid as points.
                setup("sber",[("Кафе и рестораны","5","points",False),("Рестораны","3","points",True)],None)
                pick(card("sber"),0)
                expect(badge("alfa",0)).to_contain_text("Сбер · 5% балл.")
                expect(badge("alfa",0)).to_contain_text("Авито · 7% ₽")
                expect(badge("alfa",3)).not_to_contain_text("3%") # automatic is not a chosen category
                for i in (2,3,4):pick(card("avito-koshelek"),i)
                expect(badge("alfa",1)).to_contain_text("Частично: мобильная связь")
                expect(badge("alfa",1)).to_contain_text("Частично: ТВ")
                expect(badge("alfa",1)).to_contain_text("+1 в сравнении")
                row("alfa",1).locator("[data-details]").click()
                expect(row("alfa",1).locator(".pl-peers")).to_contain_text("Интернет · пересечение: интернет")
                # Reload: state is server-saved and indicator not local only.
                page.reload();page.locator("#openPlanner").click()
                expect(badge("alfa",0)).to_contain_text("Авито · 7% ₽")
                row("avito-koshelek",0).locator("[data-pick]").click()
                expect(row("avito-koshelek",0).locator("[data-pick]")).not_to_be_checked()
                expect(badge("alfa",0)).not_to_contain_text("Авито")
                expect(badge("alfa",0)).to_contain_text("Сбер")
                # Confirmed != draft: mark actual restaurants while draft remains unchecked.
                card("avito-koshelek").get_by_text("Сверить с банком").click()
                dlg.locator("[data-actual]").nth(0).check();dlg.locator("#plManual").check()
                dlg.get_by_text("Подтвердить этот банк",exact=True).click()
                expect(badge("alfa",0)).to_contain_text("Подтверждено: Авито · 7% ₽")
                expect(badge("alfa",0)).to_contain_text("В плане: Сбер · 5% балл.")
                expect(row("avito-koshelek",0).locator("[data-pick]")).not_to_be_checked()
                # Change the offered rate, leave older actual untouched. Must show confirmed 7%, not new offer 9%.
                setup("avito-koshelek",[("Рестораны","9","rubles",False)],5)
                expect(badge("alfa",0)).to_contain_text("Подтверждено: Авито · 7% ₽")
                expect(badge("alfa",0)).not_to_contain_text("Авито · 9% ₽")
                row("alfa",0).locator("[data-pick]").click()
                expect(row("alfa",0).locator("[data-pick]")).not_to_be_checked()
                row("sber",0).locator("[data-pick]").click()
                expect(row("sber",0).locator("[data-pick]")).not_to_be_checked()
                # Exact requested direction at 360 CSS px: compound Avito -> single T-Bank,
                # plus triple overlap and the negative broad/brand/automatic cases.
                page.set_viewport_size({"width":360,"height":740})
                setup("avito-koshelek",[("Кафе и рестораны","7","rubles",False),("Все покупки","1","rubles",True),("Яндекс Лавка","8","rubles",False),("Магнит в приложении","8","rubles",False)],5)
                setup("t-bank",[("Рестораны","3","rubles",False),("Кафе, бары и рестораны","3","rubles",False),("Бары","3","rubles",False),("Супермаркеты","2","rubles",False),("Фастфуд","2","rubles",False)],3)
                # The earlier confirmed restaurants may exist even without matching draft pool.
                pick(card("avito-koshelek"),0)
                pick(card("avito-koshelek"),2);pick(card("avito-koshelek"),3)
                expect(badge("t-bank",0)).to_contain_text("В плане: Авито · 7% ₽")
                expect(badge("t-bank",0)).to_contain_text("Частично: рестораны")
                expect(badge("t-bank",1)).to_contain_text("Частично: кафе, рестораны")
                expect(badge("t-bank",2)).to_have_count(0)
                expect(badge("t-bank",3)).to_have_count(0)
                expect(badge("t-bank",4)).to_have_count(0)
                assert dlg.evaluate("d=>d.scrollWidth <= d.clientWidth+1")
                # Remove Avito's selected draft; its already-confirmed actual remains distinct.
                row("avito-koshelek",0).locator("[data-pick]").click()
                expect(row("avito-koshelek",0).locator("[data-pick]")).not_to_be_checked()
                expect(badge("t-bank",0)).not_to_contain_text("В плане: Авито")
                expect(badge("t-bank",0)).to_contain_text("Подтверждено: Авито · 7% ₽")
                # Single persisted WB monthly mode. A qualified maximum remains unknown,
                # a manually entered rate not corresponding to the two imported rates is untouched.
                wb="wildberries-bank"
                card(wb).get_by_text("Изменить предложения и места").click()
                dlg.locator("#plSlots").fill("3")
                for i,(category,rate,unit,left,right) in enumerate([
                    ("Кафе","","unknown","5%","6%"),
                    ("Рестораны","","unknown","2,5%","до 6,5%"),
                    ("Книги","","unknown","2,25%","3,15%"),
                    ("Ручная ставка","3","rubles","9%","8%"),
                    ("Подарок","10","points",None,None)]):
                    if i:dlg.locator("[data-do=add]").click()
                    r=dlg.locator(".pl-row").nth(i)
                    r.locator("[data-f=category]").fill(category)
                    r.locator("[data-f=cashback]").fill(rate)
                    r.locator("[data-f=reward_type]").select_option(unit)
                    if left:
                        r.locator("[data-f=conditions]").fill(f"Рублёвый режим: {left}; режим баллами: {right}. Условия не проверены.")
                        r.locator("[data-f=note]").fill("Особое примечание. Режим начисления в плане не выбран.")
                dlg.get_by_text("Сохранить предложения",exact=True).click()
                pick(card(wb),0);pick(card(wb),2)
                expect(card(wb).locator("[data-wb-mode=points]")).to_have_attribute("aria-pressed","false")
                card(wb).locator("[data-wb-mode=points]").click()
                expect(card(wb).locator("[data-wb-mode=points]")).to_have_attribute("aria-pressed","true")
                expect(row(wb,0).locator(".pl-amount strong")).to_have_text("6%")
                expect(row(wb,1).locator(".pl-amount strong")).to_have_text("до 6,5%")
                expect(row(wb,2).locator(".pl-amount strong")).to_have_text("3,15%")
                expect(row(wb,3).locator(".pl-amount strong")).to_have_text("3%")
                expect(row(wb,4).locator(".pl-amount strong")).to_have_text("10%")
                expect(card(wb).locator("[data-pick]:checked")).to_have_count(2)
                expect(card(wb).locator(".pl-actual")).to_contain_text("не подтверждено")
                page.reload();page.locator("#openPlanner").click()
                expect(card(wb).locator("[data-wb-mode=points]")).to_have_attribute("aria-pressed","true")
                expect(card(wb).locator("[data-pick]:checked")).to_have_count(2)
                card(wb).get_by_text("Изменить предложения и места").click()
                expect(dlg.locator(".pl-row").nth(0).locator("[data-f=cashback]")).to_have_value("6")
                expect(dlg.locator(".pl-row").nth(0).locator("[data-f=reward_type]")).to_have_value("points")
                expect(dlg.locator(".pl-row").nth(0).locator("[data-f=conditions]")).to_have_value("Рублёвый режим: 5%; режим баллами: 6%. Условия не проверены.")
                expect(dlg.locator(".pl-row").nth(0).locator("[data-f=note]")).to_have_value("Особое примечание. Режим начисления в плане: баллами.")
                expect(dlg.locator(".pl-row").nth(1).locator("[data-f=cashback]")).to_have_value("")
                expect(dlg.locator(".pl-row").nth(1).locator("[data-f=reward_type]")).to_have_value("unknown")
                dlg.locator(".pl-head [data-do=back]").click()
                folder=os.environ.get("PLANNER_SCREENSHOTS")
                def verify_mode_view(mode,rate,other):
                    unit="баллами" if mode=="points" else "рублями"
                    for width,height in [(360,740),(390,844),(430,900)]:
                        page.set_viewport_size({"width":width,"height":height})
                        page.reload();page.locator("#openPlanner").click()
                        active=card(wb)
                        expect(active.locator("[data-wb-mode="+mode+"]")).to_have_attribute("aria-pressed","true")
                        expect(active.locator("[data-pick]:checked")).to_have_count(2)
                        first=active.locator(".pl-offer").first
                        expect(first.locator(".pl-amount strong")).to_have_count(1)
                        expect(first.locator(".pl-amount strong")).to_have_text(rate)
                        expect(first.locator(".pl-amount small")).to_have_text(unit)
                        expect(active.locator(".pl-dual")).to_have_count(0)
                        expect(active.locator(".pl-mode-note")).to_have_count(0)
                        assert dlg.evaluate("d=>d.scrollWidth <= d.clientWidth+1")
                        if folder: page.screenshot(path=str(Path(folder)/f"wb-{mode}-{width}.png"))
                        first.locator("[data-details]").click()
                        expect(first.locator(".pl-detail-body")).to_contain_text("Рублёвый режим: 5%; режим баллами: 6%")
                        expect(first.locator(".pl-detail-body")).to_contain_text(other)
                        first.locator("[data-details]").click()
                    expect(card(wb).locator("[data-pick]:checked")).to_have_count(2)
                verify_mode_view("points","6%","5%")
                expect(badge("alfa",2)).to_contain_text("В плане: WB · 6% балл.")
                expect(badge("alfa",2)).not_to_contain_text("5% ₽")
                card(wb).get_by_text("Сверить с банком").click()
                dlg.locator("#plManual").check();dlg.get_by_text("Подтвердить этот банк",exact=True).click()
                expect(card(wb).locator(".pl-actual")).to_contain_text("Кафе")
                expect(dlg.locator("[data-go="+wb+"]")).to_have_attribute("data-review-state","matched")
                expect(dlg.locator("[data-go="+wb+"] .pl-review-mark")).to_have_text("✓")
                page.reload();page.locator("#openPlanner").click()
                expect(card(wb).locator(".pl-review-status")).to_have_text("✓Сверено")
                # A stale review cannot change data or falsely mark another saved draft as reviewed.
                stale=ctx.new_page();stale.goto(origin+"/cashback/");stale.locator("#openPlanner").click()
                stale.locator("[data-go="+wb+"]").click()
                stale.get_by_text("Сверить с банком").click();stale.locator("#plManual").check()
                card(wb).locator("[data-wb-mode=rubles]").click()
                stale.get_by_text("Подтвердить этот банк",exact=True).click()
                expect(stale.locator(".pl-message")).to_contain_text("снова откройте план")
                stale.close()
                expect(card(wb).locator("[data-wb-mode=rubles]")).to_have_attribute("aria-pressed","true")
                expect(card(wb).locator("[data-pick]:checked")).to_have_count(2)
                expect(card(wb).locator(".pl-actual")).to_contain_text("Кафе")
                expect(dlg.locator("[data-go="+wb+"]")).to_have_attribute("data-review-state","changed")
                # The actual points rate, not the new ruble draft, is the confirmed rate:
                expect(badge("alfa",2)).to_contain_text("Подтверждено: WB · 6% балл.")
                expect(badge("alfa",2)).to_contain_text("В плане: WB · 5% ₽")
                expect(badge("alfa",2)).not_to_contain_text(" / ")
                verify_mode_view("rubles","5%","6%")
                dlg.locator(".pl-date>summary").click()
                page.locator("#plMode").select_option("week")
                expect(dlg.locator("[data-go]")).to_have_count(1)
                expect(dlg.locator(".pl-bank h3")).to_have_text("Альфа-Банк")
                expect(dlg.locator(".pl-picked-preview")).to_have_count(0)
                expect(dlg.locator("[data-do=slots]")).to_have_count(0)
                dlg.locator("[data-do=edit]").click()
                expect(dlg.locator("#plSlots")).to_have_value("1")
                expect(dlg.locator("#plSlots")).to_have_attribute("readonly","")
                assert not errors,errors
                from planner_layout import exercise, verify_cache_upgrade, exercise_overlap_examples, exercise_review_badges, exercise_editor_layout
                exercise(browser,origin,ctx.cookies())
                exercise_overlap_examples(browser,origin,ctx.cookies())
                exercise_review_badges(browser,origin,ctx.cookies())
                exercise_editor_layout(browser,origin,ctx.cookies())
                verify_cache_upgrade(browser,origin)
                browser.close()
        finally:
            http.shutdown();worker.join(5);http.server_close()
        print("PASS: authenticated mobile PWA; two banks, different units, automatic slot, cap, duplicate, reload, partial actual A/C, old period")


if __name__=="__main__":
    run()
