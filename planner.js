/* Private, authenticated workspace. Deliberately never persisted in browser storage. */
(() => {
  const box = document.querySelector("#plannerDialog");
  const e = v => String(v ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const key = s => String(s).trim().toLowerCase().replace(/ё/g,"е").replace(/\s+/g," ");
  const money = {rubles:"рублями",points:"баллами",unknown:"начисление неизвестно"};
  const escRate = o => e(o.cashback || "процент неизвестен") + " · " + e(money[o.reward_type] || money.unknown);
  let api, dashboard, period, month, profile, zone, banks = [], busy = false, editing = null, confirming = null, generation = 0;
  let notice = "";
  const opts = os => os.map(([v,t]) => '<option value="'+e(v)+'">'+e(t)+'</option>').join("");
  const names = b => b.offers.filter(o => !o.automatic && b.selected.includes(key(o.category))).map(o => o.category);
  const allActual = b => (b.actual || []).map(x => key(x.category));
  const when = () => period.includes("-W") ? "week" : "month";
  function weekOf(date) {
    const d = new Date(date+"T12:00:00Z");
    d.setUTCDate(d.getUTCDate()+4-(d.getUTCDay() || 7));
    return d.getUTCFullYear()+"-W"+String(Math.ceil(((d - Date.UTC(d.getUTCFullYear(),0,1))/86400000+1)/7)).padStart(2,"0");
  }
  function details(o) {
    return [o.limit || o.limit_text,o.conditions,o.note].filter(Boolean).map(e).join(" · ");
  }
  function alternatives(b,o) {
    const peers = banks.filter(a => a.slug !== b.slug).flatMap(a => a.offers.filter(p => key(p.category)===key(o.category)).map(p=>[a,p]));
    if (!peers.length) return "";
    const n = o => Number(String(o.cashback).replace(",",".").replace("%",""));
    return '<div class="pl-alt">Ещё у '+peers.map(([a,p])=>{
      const same = o.reward_type === p.reward_type && p.reward_type !== "unknown";
      const higher = same && o.cashback && p.cashback && n(p)>n(o);
      const picked = a.selected.includes(key(p.category)) || p.automatic;
      return '<span>'+e(a.name)+': '+escRate(p)+(higher?' · выше ставка':'')+(!same?' · другая единица, сравните отдельно':'')+
        (same && p.reward_type==="points"?" · разные бонусные программы":"")+(picked?' · уже в плане':'')+(details(p)?' ('+details(p)+')':'')+'</span>';
    }).join("; ")+'. Дубль можно оставить.</div>';
  }
  function offerRow(b,o,i) {
    const marked = o.automatic || b.selected.includes(key(o.category));
    const full = b.slots !== null && b.selected.length >= b.slots;
    return '<div class="pl-offer"><label><input type="checkbox" data-pick="'+i+'" '+(marked?'checked ':'')+
      (o.automatic || full&&!marked?'disabled ':'')+'><span><b>'+e(o.category)+'</b> · '+escRate(o)+
      (o.automatic?' · автоматически, без слота':'')+'</span></label>'+
      (details(o)?'<small>'+details(o)+'</small>':'')+alternatives(b,o)+'</div>';
  }
  function card(b) {
    const acknowledged = b.confirmed ? (b.actual.map(a=>a.category).join(", ") || "нет категорий") : "не подтверждено";
    return '<article class="pl-bank" data-bank="'+e(b.slug)+'"><div class="pl-bank-title"><h3>'+e(b.name)+'</h3>'+
      '<span>'+b.selected.length+' из '+(b.slots === null ? '? · лимит неизвестен' : b.slots)+'</span></div>'+
      '<p class="pl-state">'+(b.pool_complete?'Полный список':'Список неполный')+' · '+b.offers.length+' предложений</p>'+
      b.offers.map((o,i)=>offerRow(b,o,i)).join("")+
      '<div class="pl-actions"><button type="button" data-do="edit">Изменить предложения и места</button>'+
      '<button type="button" data-do="review" '+(!b.offers.length?'disabled':'')+'>Сверить с банком</button></div>'+
      '<div class="pl-actual">Фактически в банке: '+e(acknowledged)+'</div></article>';
  }
  function render() {
    editing = confirming = null;
    const week = when()==="week";
    box.innerHTML = '<div class="pl-shell"><header class="pl-head"><div><small>ПРОМОКОДОВИЧ</small><h2>План выбора</h2></div>'+
      '<button data-do="close" aria-label="Закрыть">✕</button></header>'+
      '<p>Отметьте категории для переноса в приложения. Это черновик: реальный выбор подтвердите отдельно по каждому банку.</p>'+
      '<div class="pl-period"><label>Период<select id="plMode">'+opts([["month","Месяц · все банки"],["week","Неделя · Альфа"]])+
      '</select></label><label>'+(week?'Неделя':'Месяц')+'<input id="plPeriod" type="'+when()+'" value="'+e(period)+'"></label></div>'+
      '<p role="status" class="pl-message">'+e(notice)+'</p><div class="pl-banks">'+banks.map(card).join("")+'</div>'+
      (!banks.length?'<p>Для профиля нет настроенных банков на этот период. Добавьте банк в основном редакторе.</p>':'')+
      '<section class="pl-summary"><h3>Что выбрать в приложениях</h3>'+banks.map(b=>'<p><b>'+e(b.name)+'</b>: '+e(names(b).join(", ")||"ничего не отмечено")+'</p>').join("")+
      '</section></div>';
    box.querySelector("#plMode").value = when();
  }
  function input(k,label,v,max) {
    return '<label>'+label+'<input data-f="'+k+'" maxlength="'+max+'" value="'+e(v)+'"></label>';
  }
  function offerFields(o,b) {
    const u = o.reward_type ?? b.reward_type;
    return '<fieldset class="pl-row"><legend>Предложение</legend>'+input("category","Категория",o.category,100)+
      input("cashback","Процент (пусто, если неизвестен)",String(o.cashback||"").replace("%",""),6)+
      '<label>Начисление<select data-f="reward_type">'+Object.entries(money).map(([v,t])=>'<option value="'+v+'" '+(u===v?'selected':'')+'>'+t+'</option>').join("")+'</select></label>'+
      input("limit","Лимит вознаграждения",o.limit,160)+input("conditions","Существенные условия",o.conditions,250)+input("note","Примечание",o.note,250)+
      '<label class="pl-check"><input data-f="automatic" type="checkbox" '+(o.automatic?'checked ':'')+(when()==="week"?'disabled':'')+'> Автоматическая / обязательная</label>'+
      '<button type="button" data-do="delete">Убрать предложение</button></fieldset>';
  }
  function heading(b,title) {
    return '<header class="pl-head"><div><small>'+e(period)+' · '+e(b.name)+'</small><h2>'+title+'</h2></div>'+
      '<button type="button" data-do="back" aria-label="Назад">←</button></header><p role="status" class="pl-message"></p>';
  }
  function edit(b) {
    editing=b; confirming=null;
    box.innerHTML='<div class="pl-shell">'+heading(b,"Предложения банка")+'<form id="plForm"><div class="pl-period">'+
      '<label>Количество мест<input id="plSlots" type="number" min="0" max="40" step="1" placeholder="Неизвестно" value="'+e(b.slots)+'" '+(when()==="week"?'readonly':'')+'></label>'+
      '<label class="pl-check"><input id="plComplete" type="checkbox" '+(b.pool_complete?'checked':'')+'> Это полный список предложений</label></div>'+
      '<div id="plRows">'+(b.offers.length?b.offers:[{}]).map(o=>offerFields(o,b)).join("")+'</div>'+
      '<div class="pl-actions"><button type="button" data-do="add">+ Предложение</button><button type="submit">Сохранить предложения</button></div></form></div>';
  }
  function review(b) {
    confirming=b; editing=null;
    const marked = b.confirmed ? allActual(b) : [...b.selected,...b.offers.filter(o=>o.automatic).map(o=>key(o.category))];
    box.innerHTML='<div class="pl-shell">'+heading(b,"Что подключил банк?")+
      '<p>Сверьте с банковским приложением. Если банк принял другие категории, отметьте их здесь. Сам черновик не изменится.</p>'+
      (b.slots === null ? '<p>Банк не сообщил лимит мест. Подтверждайте только то, что видно в приложении.</p>':'')+
      '<form id="plConfirm">'+b.offers.map((o,i)=>'<label class="pl-check"><input data-actual="'+i+'" type="checkbox" '+(marked.includes(key(o.category))?'checked':'')+'> '+e(o.category)+' · '+escRate(o)+'</label>').join("")+
      '<label class="pl-check pl-warn"><input id="plManual" type="checkbox" required> Я проверил фактический выбор в приложении банка</label>'+
      '<button type="submit">Подтвердить этот банк</button></form></div>';
  }
  function feedback(s) { const el=box.querySelector(".pl-message"); if(el) el.textContent=s; }
  async function load(next) {
    const v=++generation;
    const r=await api("planner?period="+encodeURIComponent(next)+"&profile="+encodeURIComponent(profile));
    if(v!==generation) return;
    period=next; banks=r.banks; notice=""; render();
  }
  async function persist(b, action, changes) {
    const r=await api("planner","POST",{action,bank:b.slug,period,profile,revision:b.revision,...changes});
    banks=banks.map(x=>x.slug===b.slug?r.bank:x);
    notice=action==="confirm"?"Фактический выбор сохранён. Другие банки не изменены.":"Черновик сохранён. В банке ничего не изменилось.";
    if(r.warning) notice=r.warning;
    render();
    if(action==="confirm") await dashboard();
  }
  const meta = b => ({offers:b.offers,selected:b.selected,slots:b.slots,pool_complete:b.pool_complete});
  async function guarded(fn) {
    if(busy) return; busy=true; box.inert=true;
    try{await fn();}catch(err){feedback(err.message+" Если данные изменились, закройте и снова откройте план.");}
    finally{busy=false; box.inert=false;}
  }
  box.addEventListener("change", ev=>{
    const t=ev.target;
    if(t.id==="plMode") {
      const now = new Date().toLocaleDateString("sv-SE",{timeZone:zone || "UTC"});
      const basis = month===now.slice(0,7) ? now : month+"-01";
      guarded(()=>load(t.value==="week"?weekOf(basis):month)); return;
    }
    if(t.id==="plPeriod" && t.value) {const next=t.value; guarded(async()=>{await load(next); if(when()==="month") month=next;}); return;}
    if(!t.matches("[data-pick]")) return;
    const b=banks.find(x=>x.slug===t.closest("[data-bank]").dataset.bank);
    const k=key(b.offers[Number(t.dataset.pick)].category), old = b.selected.includes(k);
    const selected=t.checked?[...b.selected,k]:b.selected.filter(x=>x!==k); t.checked=old;
    guarded(()=>persist(b,"draft",{...meta(b),selected}));
  });
  box.addEventListener("click", ev=>{
    const t=ev.target.closest("[data-do]"); if(!t || busy) return;
    const op=t.dataset.do;
    if(op==="close"){box.close();return;}
    if(op==="back"){render(); return;}
    if(op==="add"){box.querySelector("#plRows").insertAdjacentHTML("beforeend",offerFields({},editing));return;}
    if(op==="delete"){t.closest(".pl-row").remove();return;}
    const b=banks.find(x=>x.slug===t.closest("[data-bank]")?.dataset.bank);
    if(op==="edit") edit(b); if(op==="review") review(b);
  });
  box.addEventListener("submit", ev=>{
    ev.preventDefault();
    if(ev.target.id==="plForm") {
      const b=editing, v=box.querySelector("#plSlots").value;
      const offers=[...box.querySelectorAll(".pl-row")].map(r=>Object.fromEntries([...r.querySelectorAll("[data-f]")].map(i=>[i.dataset.f,i.type==="checkbox"?i.checked:i.value.trim()])));
      const keys=offers.filter(o=>!o.automatic).map(o=>key(o.category));
      guarded(()=>persist(b,"draft",{offers,selected:b.selected.filter(k=>keys.includes(k)),slots:v===""?null:Number(v),pool_complete:box.querySelector("#plComplete").checked}));
    } else if(ev.target.id==="plConfirm"){
      const b=confirming;
      const actual=[...box.querySelectorAll("[data-actual]:checked")].map(i=>b.offers[Number(i.dataset.actual)].category);
      guarded(()=>persist(b,"confirm",{actual,manually_confirmed:box.querySelector("#plManual").checked}));
    }
  });
  box.addEventListener("close",()=>{ generation++; banks=[]; editing=confirming=null; box.replaceChildren(); });
  window.CashbackPlanner={async open(args){api=args.request; dashboard=args.reload; month=args.month; profile=args.person; zone=args.zone;
    await load(month); if(!box.open) box.showModal();
  }};
})();
