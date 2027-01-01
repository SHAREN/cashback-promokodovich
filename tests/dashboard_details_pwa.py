"""Exercise dashboard disclosure in real browser; synthetic data only."""
from pathlib import Path
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json,mimetypes,threading,os
from urllib.parse import urlparse,parse_qs
from playwright.sync_api import sync_playwright,expect
ROOT=Path(__file__).resolve().parents[1]
now=datetime.now(ZoneInfo("Asia/Yekaterinburg")).date()
period=now.strftime("%Y-%m")
other="2029-06" if period!="2029-06" else "2029-07"
start=now-timedelta(days=now.weekday())
week=f"{start.isocalendar().year}-W{start.isocalendar().week:02d}"
long="Условия по выбранной категории: только оплата картой; действует в отдельных магазинах. Рублёвый режим отдельно не проверен."
note="Примечание первой строки.\nВторая строка остаётся при раскрытии."
def row(name,rate,unit=None,detail=True):
    return {"category":name,"cashback":rate,"limit_text":"До 500 ₽ за период" if detail else "",
            "conditions":long if detail else "",
            "note":("Начисление: "+unit+". " if unit else "")+(note if detail else "")}
def bank(slug,name,unit,rows,weekly=()):
    return {"slug":slug,"name":name,"reward_type":unit,"complete":True,"entries":rows,"weekly_entries":list(weekly)}
def payload(month):
    prefix="" if month==period else "Другой месяц "
    monthly=row(prefix+"Аптеки","3%","рублями")
    weekly={**row("Недельное предложение","7%","рублями"),"week":week,"week_label":"Недельное предложение Альфы","week_start":start.isoformat(),"week_end":(start+timedelta(days=6)).isoformat()}
    past_start=start-timedelta(days=7)
    past={**row("Прошедшее предложение","2%","рублями"),"week":"2020-W01","week_label":"Прошлая неделя","week_start":past_start.isoformat(),"week_end":(start-timedelta(days=1)).isoformat()}
    primary=[
        bank("alfa","Альфа-Банк","rubles",[monthly,row("Без условий","1%",detail=False)],[weekly,past]),
        bank("yandeks-pey","Яндекс Пэй","points",[row("Супермаркеты","5%","баллами"),row("Такси","5%","рублями")]),
        bank("wildberries-bank","Wildberries Банк","points",[
            row("Автоуслуги и автозапчасти","7%","баллами"),
            row("Заправки","6%","баллами"),row("На всё","2%","баллами"),row("Цветы","15%","баллами")]),
        bank("ozon","Неизвестный банк","unknown",[row("Ставка без типа","5%",detail=False),row("Известная ставка","3%","рублями")]),
        bank("vtb","Смешанный с неизвестной ставкой","rubles",[row("Рубли","3%","рублями"),{**row("Неизвестный тип","5%",detail=False),"reward_type":"unknown"}])]
    return {"period":month,"period_label":month,"calendar_timezone":"Asia/Yekaterinburg","default_profile":"primary",
            "profiles":[{"key":"primary","name":"Fixture","banks":primary},
                        {"key":"secondary","name":"Fixture 2","banks":[bank("sber","Сбербанк","points",[row("Другой профиль","5%","баллами")])]}]}

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_GET(self):
        full=urlparse(self.path);path=full.path
        if path in ("/cashback/data.json","/cashback/api/month"):
            m=parse_qs(full.query).get("month",[period])[0]
            body=json.dumps(payload(m),ensure_ascii=False).encode("utf-8");mime="application/json"
        elif path=="/cashback/api/session":
            body=b'{"authenticated":true,"person":"primary"}';mime="application/json"
        elif path.startswith("/cashback/"):
            name=path.removeprefix("/cashback/") or "index.html"
            allowed={"index.html","styles.css","app.js","editor.js","planner.js","manifest.json","sw.js","brand-mascot-v3.png","app-icon-192-v3.png","app-icon-512-v3.png"}
            if name not in allowed and not (name.startswith("assets/banks/") and name.count("/")==2 and name.endswith(".png") and ".." not in name):
                self.send_error(404);return
            asset=ROOT/name
            if not asset.is_file():self.send_error(404);return
            body=asset.read_bytes();mime=mimetypes.guess_type(name)[0] or "application/octet-stream"
        else:self.send_error(404);return
        self.send_response(200);self.send_header("Content-Type",mime);self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)

def run():
    server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    url=f"http://127.0.0.1:{server.server_port}/cashback/"
    folder=os.environ.get("DASHBOARD_SCREENSHOTS")
    if folder:Path(folder).mkdir(parents=True,exist_ok=True)
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True)
            for w,h in [(360,740),(390,844),(430,900),(1280,920)]:
                ctx=browser.new_context(viewport={"width":w,"height":h},is_mobile=w<600,has_touch=w<600)
                page=ctx.new_page();errors=[];writes=[]
                page.on("pageerror",lambda e: errors.append(str(e)))
                page.on("request",lambda r:writes.append(r.url) if r.method not in ["GET","HEAD"] else None)
                page.goto(url);expect(page.locator("#mode")).to_have_text("актуально")
                wb=page.locator(".bank").filter(has_text="Wildberries Банк")
                wb.scroll_into_view_if_needed()
                wb.evaluate("el=>el.scrollIntoView({block:'start'})")
                new=page.locator("[data-entry-toggle]").count()>0
                if folder: page.screenshot(path=str(Path(folder)/f"dashboard-{'after' if new else 'before'}-{w}.png"))
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1")
                assert new,"Expected interactive dashboard disclosure controls"
                if new:
                    toggle=page.locator("[data-entry-toggle]")
                    expect(page.locator(".entry-details:visible")).to_have_count(0)
                    assert not page.locator("[data-entry-toggle][aria-expanded=true]").count()
                    wbrow=wb.locator(".entry").first
                    trigger=wbrow.locator("[data-entry-toggle]")
                    assert trigger.bounding_box()["height"]>=44
                    expect(wbrow.locator(".rate")).to_contain_text("7%")
                    expect(wb.locator(".bank-subtitle")).to_have_text("начисление баллами")
                    expect(wb.locator(".rate small")).to_have_count(0) # uniform card uses header unit only
                    expect(trigger).to_have_attribute("aria-label",__import__("re").compile("баллами"))
                    alfa=page.locator(".bank").filter(has_text="Альфа-Банк")
                    expect(alfa.locator(".rate small")).to_have_count(0) # uniform rubles
                    unknown=page.locator(".bank").filter(has_text="Неизвестный банк")
                    expect(unknown.locator(".bank-subtitle")).to_have_text("тип начисления не указан")
                    expect(unknown.locator(".entry").first.locator(".rate small")).to_have_text("тип не указан")
                    expect(unknown.locator(".entry").nth(1).locator(".rate small")).to_have_text("рублями")
                    mixed_unknown=page.locator(".bank").filter(has_text="Смешанный с неизвестной ставкой")
                    expect(mixed_unknown.locator(".entry").first.locator(".rate small")).to_have_text("рублями")
                    expect(mixed_unknown.locator(".entry").nth(1).locator(".rate small")).to_have_text("тип не указан")
                    mixed=page.locator(".bank").filter(has_text="Яндекс Пэй").locator(".entry").nth(1)
                    expect(mixed.locator(".rate")).to_contain_text("рублями")
                    expect(page.locator(".bank").filter(has_text="Яндекс Пэй").locator(".entry").first.locator(".rate small")).to_have_text("баллами")
                    trigger.click();expect(trigger).to_have_attribute("aria-expanded","true")
                    detail=wbrow.locator(".entry-details");expect(detail).to_be_visible()
                    expect(detail).to_contain_text("До 500 ₽ за период")
                    expect(detail).to_contain_text(long)
                    expect(detail).to_contain_text("Вторая строка остаётся при раскрытии.")
                    if folder:page.screenshot(path=str(Path(folder)/f"dashboard-expanded-{w}.png"))
                    trigger.click();expect(detail).not_to_be_visible()
                    trigger.click()
                    mixed.locator("[data-entry-toggle]").click()
                    expect(trigger).to_have_attribute("aria-expanded","false")
                    expect(page.locator(".entry-details:visible")).to_have_count(1)
                    mixed.locator("[data-entry-toggle]").focus();page.keyboard.press("Space")
                    expect(page.locator(".entry-details:visible")).to_have_count(0)
                    page.keyboard.press("Enter");expect(page.locator(".entry-details:visible")).to_have_count(1)
                    # Weekly entries remain identifiable when collapsed, and share the same global accordion.
                    weeklyrow=page.locator(".entry").filter(has_text="Недельное предложение").first
                    expect(weeklyrow.locator(".entry-week")).to_be_visible()
                    weeklyrow.locator("[data-entry-toggle]").click()
                    expect(page.locator(".entry-details:visible")).to_have_count(1)
                    history=page.locator("details.weekly-history")
                    history.locator("summary").click()
                    pastrow=history.locator(".entry")
                    pastrow.locator("[data-entry-toggle]").click()
                    expect(weeklyrow.locator("[data-entry-toggle]")).to_have_attribute("aria-expanded","false")
                    history.locator("summary").click()
                    expect(pastrow.locator("[data-entry-toggle]")).to_have_attribute("aria-expanded","false")
                    # Open/collapse state is deliberately not saved in cache or across filters.
                    trigger.click()
                    page.locator('button[data-profile="secondary"]').click()
                    expect(page.locator(".entry-details:visible")).to_have_count(0)
                    expect(page.get_by_text("Другой профиль",exact=True)).to_be_visible()
                    page.locator('button[data-profile="primary"]').click()
                    expect(page.locator(".entry-details:visible")).to_have_count(0)
                    page.locator("#monthPick").fill(other)
                    expect(page.get_by_text("Другой месяц Аптеки",exact=True)).to_be_visible()
                    expect(page.locator(".entry-details:visible")).to_have_count(0)
                    page.locator("#monthPick").fill(period)
                    expect(page.get_by_text("Аптеки",exact=True)).to_be_visible()
                    page.locator("[data-entry-toggle]").first.click()
                    page.reload();expect(page.get_by_text("Аптеки",exact=True)).to_be_visible()
                    expect(page.locator(".entry-details:visible")).to_have_count(0)
                    assert not page.locator("[data-entry-toggle][aria-expanded=true]").count()
                    assert not writes,writes
                    assert not errors,errors
                ctx.close()
            browser.close()
        print("PASS: dashboard disclosure 360/390/430/desktop; global single-open, week/history, keyboard, filter/reload, no writes")
    finally:server.shutdown();server.server_close()
if __name__=="__main__":run()
