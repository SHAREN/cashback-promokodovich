"""Responsive checks with a fabricated 10-bank offer pool, never personal records."""
from pathlib import Path
import os
from playwright.sync_api import expect

BANKS = ("ВТБ", "Альфа-Банк", "Сбербанк", "Ozon Банк", "Т-Банк", "Ак Барс Банк", "Авито Кошелёк", "Яндекс Пэй", "Апельсин", "Wildberries")
SLUGS = ("vtb","alfa","sber","ozon","t-bank","ak-bars-bank","avito-koshelek","yandeks-pey","apelsin-pay-alfa-bank","wildberries-bank")
CATEGORIES = ("Аптеки","Кафе","Транспорт","Интернет и мобильная связь","Товары для активного отдыха","Музеи и выставки","Доставка","Книги","Развлечения")
def populate():
    banks=[]
    for n,(slug,name) in enumerate(zip(SLUGS,BANKS)):
        offers=[]
        for i,category in enumerate(CATEGORIES[:8 if n==9 else 9]):
            offers.append(dict(category=category if i<2 or n==0 else f"{category} {n}", cashback="" if i==8 else f"{1+(i+n)%8}%", automatic=i==7,
                reward_type="points" if n%2 else "rubles", limit="До 500 ₽ за период",
                conditions="Ставка до 2% для покупок в магазине" if n==0 and i==1 else ("Для покупок в магазине" if i%2 else "Только оплата через приложение"),
                note="Единое примечание для всех предложений банка. Нужен чек."))
        banks.append(dict(slug=slug,name=name,offers=offers,selected=[],actual=[],slots=3 if n%2==0 else None,confirmed=False,pool_complete=False,revision="fixture"))
    return banks

def exercise(browser,origin,cookies):
    bs=populate()
    assert sum(len(b["offers"]) for b in bs)==89
    bs[6]["offers"][1].update(category="Рестораны",cashback="7%")
    bs[6]["selected"]=["рестораны"]
    bs[1]["offers"][1].update(category="Кафе и рестораны",cashback="4%",reward_type="rubles")
    many="Рублёвый режим: {}; режим баллами: {}. Условия рублёвого режима отдельно не проверены."
    wb=bs[-1]
    wb["selected"]=["аптеки"]
    wb["offers"][0].update(cashback="",reward_type="unknown",conditions=many.format("5%","6%"))
    wb["offers"][1].update(cashback="",reward_type="unknown",conditions=many.format("2,5%","до 6,5%"))
    wb["offers"][2].update(cashback="",reward_type="unknown",conditions="Рублёвый режим: 5%; режим баллами неизвестен")
    wb["offers"][3].update(cashback="",reward_type="unknown",conditions=many.format("140%","10%"))
    wb["offers"][4].update(cashback="4%",reward_type="rubles",conditions=many.format("5%","6%"))
    wb["offers"][5].update(cashback="",reward_type="points",conditions=many.format("5%","6%"))
    wb["offers"][6].update(cashback="",reward_type="unknown",conditions=many.format("5%","6%")+" и другое")
    # Identical textual format in a non-WB bank must remain unknown.
    bs[1]["offers"][-1].update(cashback="",reward_type="unknown",conditions=many.format("5%","6%"))
    folder=os.environ.get("PLANNER_SCREENSHOTS")
    if folder: Path(folder).mkdir(parents=True,exist_ok=True)
    for w,h in [(360,740),(390,844),(430,900),(1280,920)]:
        ctx=browser.new_context(viewport={"width":w,"height":h},is_mobile=w<600,has_touch=w<600,service_workers="block")
        ctx.add_cookies(cookies); page=ctx.new_page()
        page.route("**/api/planner?*",lambda r:r.fulfill(json={"banks":bs}))
        page.goto(origin+"/cashback/");page.locator("#openPlanner").click()
        dlg=page.locator("#plannerDialog");expect(dlg).to_be_visible()
        new=dlg.locator("[data-go]").count()>0
        if new:
            expect(dlg.locator("[data-go]")).to_have_count(10)
            dlg.locator("[data-go=vtb]").click()
            expect(dlg.locator(".pl-offer")).to_have_count(9)
        else:
            dlg.locator("[data-bank=vtb]").scroll_into_view_if_needed()
            dlg.evaluate("d=>d.scrollTop=d.querySelector('[data-bank=vtb]').offsetTop")
        if folder: page.screenshot(path=str(Path(folder)/f"{'after' if new else 'before'}-{w}.png"))
        assert dlg.evaluate("d=>d.scrollWidth <= d.clientWidth+1")
        if new:
            expect(dlg.locator(".pl-offer").nth(1).locator(".pl-amount strong")).to_have_text("до 2%")
            assert not dlg.locator(".pl-detail-body:visible").count()
            expect(dlg.locator(".pl-common")).to_contain_text("Единое примечание")
            dlg.locator(".pl-common>summary").click()
            expect(dlg.locator(".pl-common li").last).to_be_visible()
            dlg.locator(".pl-common>summary").click()
        if new:
            count=dlg.locator(".pl-pick").evaluate_all("(a)=>a.filter(x=>{const r=x.getBoundingClientRect();return r.top>=0 && r.bottom<=innerHeight}).length")
            assert count>=3, (w,count)
            row=dlg.locator(".pl-offer").first
            assert row.locator("label").bounding_box()["height"]>=44
            row.locator("[data-details]").click()
            expect(row.locator(".pl-peers > li")).to_have_count(9)
            expect(row.locator(".pl-peers")).to_contain_text("баллами")
            expect(row.locator(".pl-peers")).to_contain_text("5% ₽ / 6% балл.")
            expect(row.locator(".pl-picked-preview")).to_contain_text("В плане: WB · 5% ₽ / 6% балл.")
            expect(row.locator(".pl-detail-body")).to_contain_text("Только оплата")
            dlg.locator("[data-go=alfa]").click()
            expect(dlg.locator(".pl-bank h3")).to_have_text("Альфа-Банк")
            expect(dlg.locator(".pl-bank")).to_contain_text("лимит неизвестен")
            expect(dlg.locator(".pl-offer").last).to_contain_text("Ставка не указана")
            cafe=dlg.locator(".pl-offer").nth(1)
            expect(cafe.locator(".pl-picked-preview")).to_contain_text("В плане: Авито · 7% ₽")
            expect(cafe.locator(".pl-picked-preview")).to_contain_text("Частично: рестораны")
            assert cafe.locator(".pl-picked-preview").is_visible()
            assert dlg.evaluate("d=>d.scrollWidth <= d.clientWidth+1")
            # Verify known banks don't break in the middle of a word.
            assert dlg.locator("[data-go=apelsin-pay-alfa-bank] b").evaluate("el=>el.getBoundingClientRect().height <= parseFloat(getComputedStyle(el).lineHeight)+1")
            if folder: page.screenshot(path=str(Path(folder)/f"selected-match-{w}.png"))
            dlg.locator("[data-go=wildberries-bank]").click()
            rows=dlg.locator(".pl-offer")
            expect(rows.nth(0).locator(".pl-dual strong")).to_have_text(["5%","6%"])
            expect(rows.nth(1).locator(".pl-dual strong")).to_have_text(["2,5%","до 6,5%"])
            expect(rows.nth(0).locator(".pl-dual")).to_contain_text("Режим не выбран")
            expect(rows.nth(2).locator(".pl-amount")).to_contain_text("Ставка не указана")
            expect(rows.nth(3).locator(".pl-amount")).to_contain_text("Ставка не указана")
            expect(rows.nth(4).locator(".pl-amount strong")).to_have_text("4%")
            expect(rows.nth(4).locator(".pl-dual")).to_have_count(0)
            expect(rows.nth(5).locator(".pl-dual")).to_have_count(0)
            assert dlg.evaluate("d=>d.scrollWidth <= d.clientWidth+1")
            if folder: page.screenshot(path=str(Path(folder)/f"dual-wb-{w}.png"))
            ctx.close()
        else:ctx.close()

def verify_cache_upgrade(browser,origin):
    """Exercise a real worker activation; keep offline snapshots and unrelated apps."""
    ctx=browser.new_context()
    page=ctx.new_page()
    page.goto(origin+"/cashback/manifest.json")
    result=page.evaluate("""async () => {
      const owned=await caches.open("cashback-promokodovich-v20");
      const unrelated=await caches.open("different-app-test");
      await unrelated.put("/other",new Response("keep"));
      await owned.put("/cashback/api/month?month=2026-03",new Response("snapshot"));
      await owned.put("/cashback/api/session",new Response("must-not-copy"));
      await owned.put("/cashback/data.json",new Response("dashboard"));
      await navigator.serviceWorker.register("./sw.js",{scope:"./"});
      await navigator.serviceWorker.ready;
      if (!navigator.serviceWorker.controller) await new Promise(resolve=>navigator.serviceWorker.addEventListener("controllerchange",resolve,{once:true}));
      const dest=await caches.open("cashback-promokodovich-v21");
      return [(await caches.keys()).includes("different-app-test"),!(await caches.keys()).includes("cashback-promokodovich-v20"),
              await (await dest.match("/cashback/api/month?month=2026-03")).text(),
              await (await dest.match("/cashback/data.json")).text(),!await dest.match("/cashback/api/session")];
    }""")
    assert result==[True,True,"snapshot","dashboard",True],result
    ctx.close()
