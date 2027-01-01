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
  const units = {rubles:"рублями",points:"баллами",unknown:"тип не указан"};
  const shortName = {"vtb":"ВТБ","alfa":"Альфа","sber":"Сбер","ozon":"Ozon","t-bank":"Т-Банк","ak-bars-bank":"Ак Барс","avito-koshelek":"Авито","yandeks-pey":"Яндекс Пэй","apelsin-pay-alfa-bank":"Апельсин","wildberries-bank":"WB"};
  const labelOf = b => shortName[b.slug] || b.name;
  const terms = o => [...new Set([o.limit || o.limit_text,o.conditions,o.note].map(v=>String(v||"").trim()).filter(Boolean))];
  const commonTerms = b => b.offers.length<2 ? [] : terms(b.offers[0]).filter(t=>b.offers.every(o=>terms(o).includes(t)));
  const count = (n,one,few,many) => n+" "+(n%10===1 && n%100!==11?one:n%10>=2 && n%10<=4 && !(n%100>=12 && n%100<=14)?few:many);
  const links = (b,o) => banks.filter(peer=>peer.slug!==b.slug).flatMap(peer=>peer.offers.filter(p=>key(p.category)===key(o.category)).map(p=>[peer,p]));
  let activeSlug = null, expanded = null;
  const draftSize = () => banks.reduce((n,b)=>n+b.selected.length,0);
  const pos = b => b.selected.length+" / "+(b.slots===null?"?":b.slots);
  function reward(o) {
    const rate=String(o.cashback??"").trim();
    if(!rate) return {rate:"—",unit:"Ставка не указана"};
    const num=rate.match(/\d+(?:[.,]\d+)?/)?.[0];
    const max=num && terms(o).some(t=>new RegExp("до\\s*"+num.replace(/[.,]/,"[.,]")+"\\s*%","i").test(t));
    return {rate: (max && !/^до\s/i.test(rate)?"до ":"")+rate.replace(/(\d)\.(\d)/,"$1,$2"), unit:units[o.reward_type]||units.unknown};
  }
  function periodTitle() {
    if(when()==="week") return "Неделя "+Number(period.split("W")[1])+" · "+period.slice(0,4);
    const title=new Intl.DateTimeFormat("ru",{month:"long",year:"numeric",timeZone:"UTC"}).format(new Date(period+"-01T12:00:00Z")).replace(/\s*г\.$/,"");
    return title[0].toLocaleUpperCase("ru")+title.slice(1);
  }
  function peerList(peers) {
    if(!peers.length) return "";
    return '<div class="pl-eyebrow">В других банках</div><ul class="pl-peers">'+peers.map(([b,o])=>{
      const r=reward(o), details=terms(o), picked=b.selected.includes(key(o.category))||o.automatic;
      return '<li><div><b>'+e(b.name)+'</b><strong>'+e(r.rate)+'</strong><span>'+e(r.unit)+(picked?' · уже в плане':'')+'</span></div>'+
        (details.length?'<details><summary>Условия</summary><ul>'+details.map(t=>'<li>'+e(t)+'</li>').join("")+'</ul></details>':'')+'</li>';
    }).join("")+'</ul><p class="pl-footnote">Баллы разных программ и рубли могут отличаться по ценности.</p>';
  }
  function offerRow(b,o,i,common) {
    const marked=o.automatic||b.selected.includes(key(o.category)), full=b.slots!==null&&b.selected.length>=b.slots;
    const peers=links(b,o), detail=terms(o).filter(t=>!common.includes(t)), open=expanded===i, r=reward(o);
    const more=peers.length ? count(peers.length,"банк","банка","банков") : "";
    const caption=peers.length ? "Ещё "+more : "Условия";
    return '<div class="pl-offer'+(marked?' is-picked':'')+'"><div class="pl-offer-line"><label class="pl-pick">'+
      '<input data-pick="'+i+'" type="checkbox" '+(marked?'checked ':'')+(o.automatic||full&&!marked?'disabled ':'')+'>'+
      '<span class="pl-category">'+e(o.category)+(o.automatic?'<small>Автоматически · без места</small>':'')+'</span>'+
      '<span class="pl-amount"><strong>'+e(r.rate)+'</strong><small>'+e(r.unit)+'</small></span></label>'+
      (peers.length||detail.length?'<button type="button" class="pl-disclose" data-details="'+i+'" aria-expanded="'+open+'" aria-controls="pl-extra-'+i+'" aria-label="'+e(caption+' · '+o.category)+'"><span>'+e(caption)+'</span><i aria-hidden="true"></i></button>':'')+'</div>'+
      (peers.length||detail.length?'<div class="pl-detail-body" id="pl-extra-'+i+'"'+(open?'':' hidden')+'>'+
        (detail.length?'<div class="pl-eyebrow">Условия категории</div><ul class="pl-terms">'+detail.map(t=>'<li>'+e(t)+'</li>').join("")+'</ul>':'')+
        peerList(peers)+'</div>':'')+'</div>';
  }
  function card(b) {
    const common=commonTerms(b), acknowledged=b.confirmed?(b.actual.map(a=>a.category).join(", ")||"нет категорий"):"не подтверждено";
    return '<article class="pl-bank" data-bank="'+e(b.slug)+'"><div class="pl-bank-heading"><div><div class="pl-eyebrow">Категории банка</div><h3>'+e(b.name)+'</h3></div>'+
      '<div class="pl-slot"><b>'+b.selected.length+' из '+(b.slots===null?'?':b.slots)+'</b><small>'+(b.slots===null?'лимит неизвестен':'выбрано')+'</small></div></div>'+
      '<div class="pl-meta"><span>'+count(b.offers.length,"предложение","предложения","предложений")+' · '+(b.pool_complete?'полный список':'список неполный')+'</span></div>'+
      (common.length?'<details class="pl-common"><summary>Общие условия банка</summary><ul>'+common.map(t=>'<li>'+e(t)+'</li>').join("")+'</ul></details>':'')+
      '<div class="pl-rows">'+b.offers.map((o,i)=>offerRow(b,o,i,common)).join("")+'</div>'+
      (!b.offers.length?'<p class="pl-empty">Предложений пока нет. Их можно добавить вручную.</p>':'')+
      '<footer class="pl-bank-footer"><div class="pl-actual"><small>В приложении банка</small><span>'+e(acknowledged)+'</span></div>'+
      '<div class="pl-actions"><button type="button" data-do="review" '+(!b.offers.length?'disabled':'')+'>Сверить с банком</button>'+
      '<button type="button" data-do="edit">Изменить предложения и места</button></div></footer></article>';
  }
  function render() {
    editing=confirming=null;
    const b=banks.find(x=>x.slug===activeSlug)||banks.find(x=>x.offers.length)||banks[0];
    activeSlug=b?.slug??null;
    box.innerHTML='<div class="pl-shell pl-work"><header class="pl-head"><div><div class="pl-eyebrow">Промокодович</div><h2>План выбора</h2></div>'+
      '<button type="button" data-do="close" aria-label="Закрыть">×</button></header>'+
      '<div class="pl-tools"><details class="pl-date"><summary aria-label="Изменить период">'+e(periodTitle())+'</summary>'+
      '<div class="pl-period"><label>Режим<select id="plMode">'+opts([["month","Месяц · все банки"],["week","Неделя · Альфа"]])+
      '</select></label><label>'+(when()==="week"?'Неделя':'Месяц')+'<input id="plPeriod" type="'+when()+'" value="'+e(period)+'"></label></div></details>'+
      '<span class="pl-progress">В черновике <b>'+draftSize()+'</b></span></div>'+
      '<div class="pl-layout"><nav class="pl-nav" aria-label="Выбрать банк">'+banks.map(x=>'<button data-go="'+e(x.slug)+'" aria-pressed="'+(x===b)+'" aria-label="'+e(x.name+', выбрано '+pos(x))+'"><b>'+e(labelOf(x))+'</b><span>'+pos(x)+'</span></button>').join("")+'</nav>'+
      '<main class="pl-main"><p role="status" class="pl-message'+(notice==="Черновик сохранён"?" pl-sr":"")+'">'+e(notice)+'</p>'+(b?card(b):'<p>Банков пока нет. Добавьте банк в основном редакторе.</p>')+
      '<details class="pl-summary"><summary>Что выбрать в приложениях <span>'+draftSize()+'</span></summary><p>Это черновик. В банках категории нужно выбрать отдельно.</p>'+
      banks.map(x=>'<p><b>'+e(x.name)+'</b>: '+e(names(x).join(", ")||"ничего не отмечено")+'</p>').join("")+'</details></main></div></div>';
    box.querySelector("#plMode").value=when();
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
  function feedback(s) { const el=box.querySelector(".pl-message"); if(el) {el.classList.remove("pl-sr");el.textContent=s; el.scrollIntoView({block:"center"});} }
  async function load(next) {
    const v=++generation;
    const r=await api("planner?period="+encodeURIComponent(next)+"&profile="+encodeURIComponent(profile));
    if(v!==generation) return;
    period=next; banks=r.banks; notice=""; expanded=null; render(); box.scrollTop=0;
  }
  async function persist(b, action, changes) {
    const scroll=box.scrollTop;
    const r=await api("planner","POST",{action,bank:b.slug,period,profile,revision:b.revision,...changes});
    banks=banks.map(x=>x.slug===b.slug?r.bank:x);
    notice=action==="confirm"?"Фактический выбор сохранён. Другие банки не изменены.":"Черновик сохранён";
    if(r.warning) notice=r.warning;
    render();
    box.scrollTop=action==="draft"&&changes.selected?scroll:0;
    if(action==="confirm") await dashboard();
  }
  const meta = b => ({offers:b.offers,selected:b.selected,slots:b.slots,pool_complete:b.pool_complete});
  async function guarded(fn) {
    if(busy) return; const pick=document.activeElement?.dataset.pick; busy=true; box.inert=true;
    try{await fn();}catch(err){feedback(err.message+" Если данные изменились, закройте и снова откройте план.");}
    finally{busy=false; box.inert=false; if(pick!==undefined) box.querySelector('[data-pick="'+pick+'"]')?.focus({preventScroll:true});}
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
    if (busy) return;
    const go=ev.target.closest("[data-go]");
    if(go){
      activeSlug=go.dataset.go; expanded=null; notice=""; render(); box.scrollTop=0;
      box.querySelector('[data-go][aria-pressed="true"]')?.focus({preventScroll:true}); return;
    }
    const more=ev.target.closest("[data-details]");
    if(more){
      const idx=Number(more.dataset.details);
      expanded=expanded===idx?null:idx;
      for(const btn of box.querySelectorAll("[data-details]")){
        const open=expanded===Number(btn.dataset.details);
        btn.setAttribute("aria-expanded",String(open)); document.getElementById(btn.getAttribute("aria-controls")).hidden=!open;
      }return;
    }
    const t=ev.target.closest("[data-do]"); if(!t) return;
    const op=t.dataset.do;
    if(op==="close"){box.close();return;}
    if(op==="back"){render(); box.scrollTop=0; return;}
    if(op==="add"){box.querySelector("#plRows").insertAdjacentHTML("beforeend",offerFields({},editing));return;}
    if(op==="delete"){t.closest(".pl-row").remove();return;}
    const b=banks.find(x=>x.slug===t.closest("[data-bank]")?.dataset.bank);
    if(op==="edit") {edit(b);box.scrollTop=0;} if(op==="review") {review(b);box.scrollTop=0;}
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
  box.addEventListener("close",()=>{ generation++; banks=[]; expanded=activeSlug=editing=confirming=null; box.replaceChildren(); });
  window.CashbackPlanner={async open(args){api=args.request; dashboard=args.reload; month=args.month; profile=args.person; zone=args.zone;
    await load(month); if(!box.open) box.showModal();
  }};
})();
