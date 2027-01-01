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
  const commonTerms = b => b.offers.length<2 ? [] : terms(b.offers[0]).filter(t=>b.offers.every(o=>terms(o).includes(t))&&!b.offers.some(o=>dualRates(b,o)&&t===o.conditions?.trim()));
  const count = (n,one,few,many) => n+" "+(n%10===1 && n%100!==11?one:n%10>=2 && n%10<=4 && !(n%100>=12 && n%100<=14)?few:many);
  // Common bank categories are sometimes bundled with "и", commas or slashes.
  // Interpret a bundle only when *every* component is a known general category.
  // Unknown labels (including brands, promotions and "all purchases") use exact
  // equality so a brand-specific offer cannot masquerade as broad coverage.
  const components = new Map([
    ["кафе","кафе"],["ресторан","рестораны"],["рестораны","рестораны"],
    ["бары","бары"],["бар","бары"],["фастфуд","фастфуд"],["фаст-фуд","фастфуд"],
    ["интернет","интернет"],["домашний интернет","домашний интернет"],
    ["мобильная связь","мобильная связь"],["сотовая связь","мобильная связь"],
    ["тв","ТВ"],["телевидение","ТВ"],
    ["одежда","одежда"],["обувь","обувь"],["аксессуары","аксессуары"],
    ["аптеки","аптеки"],["аптека","аптеки"],
    ["товары для спорта","спорттовары"],["спортивные товары","спорттовары"],["спорттовары","спорттовары"],
    ["спорт","спорт"],["спортивные мероприятия","спортивные мероприятия"],["спортивные билеты","спортивные билеты"],
    ["косметика","косметика"],["парфюмерия","парфюмерия"],["красота","красота"],["здоровье","здоровье"],
    ["книги","книги"],["канцтовары","канцтовары"],["цветы","цветы"],["подарки","подарки"],
    ["кино","кино"],["театры","театры"],["музеи","музеи"],["выставки","выставки"],["концерты","концерты"],
    ["продукты","продукты"],["продукты питания","продукты"],["супермаркеты","супермаркеты"],
    ["бытовая техника","бытовая техника"],["электроника","электроника"],["медицина","медицина"],
    ["фитнес-клубы","фитнес-клубы"],["салоны красоты","салоны красоты"],["гостиницы","отели"],["отели","отели"],
    ["доставка еды","доставка еды"],["доставка","доставка"],["ювелирные изделия","ювелирные изделия"],
    ["такси","такси"],["транспорт","транспорт"],
    ["азс","топливо"],["топливо","топливо"],["заправки","топливо"],["автозаправки","топливо"],
    ["автоуслуги","автоуслуги"],["автозапчасти","автозапчасти"],["автосервисы","автосервисы"],
    ["связь","связь"],["билеты на спортивные матчи","спортивные билеты"],
    ["любые покупки","все покупки"],["все покупки","все покупки"],["на все покупки","все покупки"],["на все","все покупки"],
    ["ювелирные украшения","ювелирные изделия"],
    ["товары для детей","детские товары"],
    ["детские товары","детские товары"],["зоотовары","зоотовары"],["товары для дома","товары для дома"]
  ]);
  function categoryParts(category,bank) {
    // The user's Apelsin offer is recorded as the short name "Техника".
    // It overlaps electronics, but does not establish coverage of appliances.
    if(bank?.slug==="apelsin-pay-alfa-bank"&&key(category)==="техника") return ["электроника"];
    const parts=key(category).split(/\s*(?:[,;/+&]|\s+(?:и|или)\s+)\s*/);
    if(parts.some(p=>!components.has(p))) return null;
    return [...new Set(parts.map(p=>components.get(p)))];
  }
  function overlap(a,b,bankA,bankB) {
    if(key(a)===key(b)) return {partial:false,parts:[]};
    const left=categoryParts(a,bankA),right=categoryParts(b,bankB);
    if(!left||!right) return null;
    const shared=left.filter(x=>right.includes(x));
    if(!shared.length) return null;
    return {partial:shared.length!==left.length||shared.length!==right.length,parts:shared};
  }
  function links(b,o) {
    return banks.filter(peer=>peer.slug!==b.slug).flatMap(peer=>{
      const actuals=peer.confirmed?(peer.actual||[]):[];
      const rows=peer.offers.map(offer=>{
        const match=overlap(o.category,offer.category,b,peer);
        const actual=actuals.find(p=>key(p.category)===key(offer.category));
        const chosen=!offer.automatic&&peer.selected.includes(key(offer.category));
        return {bank:peer,offer,actual,chosen,match};
      }).filter(p=>p.match);
      // A confirmed offer may no longer be present in the current draft pool.
      for(const actual of actuals){
        if(rows.some(p=>p.actual===actual)) continue;
        const match=overlap(o.category,actual.category,b,peer);
        if(match) rows.push({bank:peer,actual,chosen:false,match});
      }
      return rows;
    });
  }

  const pickedStates = p => {
    const states=[];
    if(p.actual) states.push({kind:"confirmed",offer:p.actual});
    // If the draft differs from the bank-confirmed rate or reward type, show both.
    if(p.chosen&&(!p.actual||reward(p.actual).rate!==reward(p.offer).rate||p.actual.reward_type!==p.offer.reward_type))
      states.push({kind:"draft",offer:p.offer});
    return states;
  };
  const labels = {confirmed:"Подтверждено",draft:"В плане"};
  // A single WB draft mode is represented using the existing offer fields.
  // Both imported options remain in their original conditions; confirmed rows
  // are never edited by the mode control. A qualified "до" cannot become a
  // definite numeric rate by selecting the mode.
  const wbModeNote = /Режим начисления в плане\s*(?::\s*(баллами|рублями)|не выбран)\./i;
  const modeName = {points:"баллами",rubles:"рублями"};
  const normRate = v => String(v??"").trim().toLowerCase().replace(",",".");
  function dualRates(bank,o) {
    if(bank.slug!=="wildberries-bank") return null;
    const m=String(o.conditions||"").match(/^рубл[её]вый режим:\s*((?:до\s+)?\d{1,3}(?:[.,]\d{1,2})?%)\s*;\s*режим баллами:\s*((?:до\s+)?\d{1,3}(?:[.,]\d{1,2})?%)(?=\s*[.;]|\s*$)/i);
    if(!m||m.slice(1).some(v=>Number(v.replace(/до\s+/i,"").replace("%","").replace(",","."))>100)) return null;
    const rates=[
      {rate:m[1].toLowerCase().replace(".",","),unit:"рублями",mini:"₽",mode:"rubles"},
      {rate:m[2].toLowerCase().replace(".",","),unit:"баллами",mini:"балл.",mode:"points"}
    ];
    // Unknown imported entries or a deliberately chosen matching mode only.
    // A manually entered different rate must stay authoritative.
    const empty=!String(o.cashback??"").trim()&&o.reward_type==="unknown";
    const known=rates.some(r=>r.mode===o.reward_type&&normRate(r.rate)===normRate(o.cashback));
    return empty||known ? rates : null;
  }
  function offerMode(o,rates) {
    if(o.cashback) return rates.find(r=>r.mode===o.reward_type&&normRate(r.rate)===normRate(o.cashback))?.mode||null;
    const note=String(o.note||"").match(wbModeNote)?.[1]?.toLowerCase();
    return note==="баллами"?"points":note==="рублями"?"rubles":null;
  }
  function wbDraftMode(b) {
    const offers=b.offers.map(o=>[o,dualRates(b,o)]).filter(([,r])=>r);
    const modes=new Set(offers.map(([o,r])=>offerMode(o,r)));
    return offers.length ? {mode:modes.size===1?[...modes][0]:null}:null;
  }
  function displayedRates(dual,mode) {
    return mode?dual.filter(r=>r.mode===mode):dual;
  }
  function compactRate(o,bank,allowDual=true) {
    const dual=allowDual&&dualRates(bank,o);
    if(dual) return displayedRates(dual,offerMode(o,dual)).map(r=>r.rate+" "+r.mini).join(" / ");
    const r=reward(o);
    if(!o.cashback) return "ставка не указана";
    return r.rate+" "+({rubles:"₽",points:"балл.",unknown:"тип?"}[o.reward_type]||"тип?");
  }
  function amount(bank,o) {
    const dual=dualRates(bank,o);
    if(dual) {
      const mode=offerMode(o,dual);
      if(mode) {
        const r=dual.find(x=>x.mode===mode);
        return '<span class="pl-amount"><strong>'+e(r.rate)+'</strong><small>'+e(r.unit)+'</small></span>';
      }
      return '<span class="pl-amount pl-dual">'+dual.map(r=>'<span><strong>'+e(r.rate)+'</strong><small>'+e(r.unit)+'</small></span>').join("")+'<small class="pl-mode-note">Режим не выбран</small></span>';
    }
    const r=reward(o);
    return '<span class="pl-amount"><strong>'+e(r.rate)+'</strong><small>'+e(r.unit)+'</small></span>';
  }
  function modeRow(b) {
    const wb=wbDraftMode(b);
    if(!wb) return "";
    return '<div class="pl-wb-mode"><span>Режим WB в плане</span>'+
      '<div>'+["points","rubles"].map(mode=>'<button type="button" data-wb-mode="'+mode+'" aria-pressed="'+(wb.mode===mode)+'">'+(mode==="points"?"Баллами":"Рублями")+'</button>').join("")+'</div>'+
      '<small>Только черновик, не подключение в банке.</small></div>';
  }
  function setWbDraftMode(b,mode) {
    const offers=b.offers.map(o=>{
      const dual=dualRates(b,o);
      if(!dual) return o;
      const r=dual.find(x=>x.mode===mode), label="Режим начисления в плане: "+modeName[mode]+".";
      const note=String(o.note||"");
      const nextNote=wbModeNote.test(note)?note.replace(wbModeNote,label):[note,label].filter(Boolean).join(" ");
      if(nextNote.length>250) throw Error("Примечание слишком длинное для сохранения режима; уточните его в редакторе.");
      const exact=!/^до\s/i.test(r.rate);
      return {...o,cashback:exact?r.rate:"",reward_type:exact?mode:"unknown",note:nextNote};
    });
    return persist(b,"draft",{...meta(b),offers});
  }

  function pickedPreview(peers) {
    const picked=peers.flatMap(p=>pickedStates(p).map(s=>({p,...s})))
      .sort((a,b)=>Number(b.kind==="confirmed")-Number(a.kind==="confirmed")
        ||Number(a.p.match.partial)-Number(b.p.match.partial));
    if(!picked.length) return "";
    return '<span class="pl-picked-preview">'+picked.slice(0,2).map(({p,kind,offer})=>
      '<span class="pl-picked-item '+kind+'"><b>'+labels[kind]+':</b> '+e(labelOf(p.bank))+' · <strong>'+e(compactRate(offer,p.bank,kind!=="confirmed"))+'</strong>'+
        (kind!=="confirmed"&&dualRates(p.bank,offer)&&!offerMode(offer,dualRates(p.bank,offer))?'<small class="pl-match">'+"Режим не выбран"+'</small>':'')+
        (p.match.partial?'<small class="pl-match">Частично: '+e(p.match.parts.join(", "))+'</small>':'')+'</span>'
    ).join("")+(picked.length>2?'<span class="pl-picked-item pl-picked-more">+'+(picked.length-2)+' в сравнении</span>':'')+'</span>';
  }

  let activeSlug = null, expanded = null, slotEditing = false;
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
    const sorted=[...peers].sort((a,b)=>Number(pickedStates(b).length>0)-Number(pickedStates(a).length>0));
    return '<div class="pl-eyebrow">В других банках</div><ul class="pl-peers">'+sorted.map(p=>{
      const offer=p.offer, actual=p.actual, bank=p.bank;
      const same=offer&&actual&&reward(actual).rate===reward(offer).rate&&actual.reward_type===offer.reward_type;
      const show=(o,status)=>{const r=reward(o), details=terms(o), dual=status!=="Подтверждено"&&dualRates(bank,o);
        return '<div><b>'+e(bank.name)+'</b><strong>'+e(dual?compactRate(o,bank):r.rate)+'</strong><span>'+(dual?(offerMode(o,dual)?"":"Режим не выбран · "):e(r.unit)+" · ")+status+'</span></div>'+
          (p.match.partial?'<p class="pl-peer-match">'+e(o.category)+' · пересечение: '+e(p.match.parts.join(", "))+'</p>':'')+
          (details.length?'<details><summary>Условия · '+status+'</summary><ul>'+details.map(t=>'<li>'+e(t)+'</li>').join("")+'</ul></details>':'');
      };
      return '<li>'+ (actual?show(actual,"Подтверждено"):"")+
        (offer&&(!same||!actual) ? show(offer,p.chosen?"В плане":offer.automatic?"Автоматически":"Доступно"):"")+'</li>';
    }).join("")+'</ul><p class="pl-footnote">Баллы разных программ и рубли могут отличаться по ценности.</p>';
  }

  function offerRow(b,o,i,common) {
    const marked=o.automatic||b.selected.includes(key(o.category)), full=b.slots!==null&&b.selected.length>=b.slots;
    const peers=links(b,o), detail=terms(o).filter(t=>!common.includes(t)), open=expanded===i;
    const nPeers=new Set(peers.map(p=>p.bank.slug)).size;
    const more=nPeers ? count(nPeers,"банк","банка","банков") : "";
    const caption=peers.length ? "Ещё "+more : "Условия";
    return '<div class="pl-offer'+(marked?' is-picked':'')+'"><div class="pl-offer-line"><label class="pl-pick">'+
      '<input data-pick="'+i+'" type="checkbox" '+(marked?'checked ':'')+(o.automatic||full&&!marked?'disabled ':'')+'>'+
      '<span class="pl-category">'+e(o.category)+(o.automatic?'<small>Автоматически · без места</small>':'')+pickedPreview(peers)+'</span>'+
      amount(b,o)+'</label>'+
      (peers.length||detail.length?'<button type="button" class="pl-disclose" data-details="'+i+'" aria-expanded="'+open+'" aria-controls="pl-extra-'+i+'" aria-label="'+e(caption+' · '+o.category)+'"><span>'+e(caption)+'</span><i aria-hidden="true"></i></button>':'')+'</div>'+
      (peers.length||detail.length?'<div class="pl-detail-body" id="pl-extra-'+i+'"'+(open?'':' hidden')+'>'+
        (detail.length?'<div class="pl-eyebrow">Условия категории</div><ul class="pl-terms">'+detail.map(t=>'<li>'+e(t)+'</li>').join("")+'</ul>':'')+
        peerList(peers)+'</div>':'')+'</div>';
  }
  // The actual list is supplied by the existing authenticated API. A completed
  // old review does not certify a subsequently edited draft. No writes or
  // optimistic state are involved in this badge.
  const reviewLabels={
    matched:{icon:"✓",label:"Сверено",info:"План совпадает с подтверждёнными категориями"},
    changed:{icon:"≠",label:"Расхождение",info:"План отличается от подтверждённого выбора"},
    partial:{icon:"◐",label:"Частично",info:"Не все фактические данные подтверждены"},
    none:{icon:"",label:"Не сверено",info:"Выбор в приложении банка ещё не подтверждён"}
  };
  function reviewRate(o) {
    const raw=String(o.cashback??"").trim().replace(",",".");
    if(!/^\d+(?:\.\d+)?%?$/.test(raw)) return null;
    return Number(raw.replace("%",""));
  }
  function reviewState(b) {
    const actual=b.actual||[];
    if(!b.confirmed) return actual.length?"partial":"none";
    const planned=b.offers.filter(o=>o.automatic||b.selected.includes(key(o.category)));
    const byName=new Map(actual.map(o=>[key(o.category),o]));
    if(planned.length!==actual.length||planned.some(o=>!byName.has(key(o.category)))) return "changed";
    let incomplete=false;
    for(const o of planned){
      const a=byName.get(key(o.category)), planRate=reviewRate(o), actualRate=reviewRate(a);
      if(planRate!==null&&actualRate!==null&&planRate!==actualRate) return "changed";
      if(planRate===null||actualRate===null||!["rubles","points"].includes(o.reward_type)||!["rubles","points"].includes(a.reward_type)) incomplete=true;
      else if(o.reward_type!==a.reward_type) return "changed";
      const cap=x=>key(x.limit??x.limit_text??"");
      if(cap(o)!==cap(a)||key(o.conditions??"")!==key(a.conditions??"")) return "changed";
    }
    return incomplete?"partial":"matched";
  }
  function reviewMark(state) {
    return state==="none"?"":'<span class="pl-review-mark '+state+'" aria-hidden="true">'+reviewLabels[state].icon+'</span>';
  }
  function bankTile(b,active) {
    const state=reviewState(b), status=reviewLabels[state];
    return '<button data-go="'+e(b.slug)+'" data-review-state="'+state+'" aria-pressed="'+(b===active)+'" aria-label="'+e(b.name+', выбрано '+pos(b)+', '+status.label)+'"><b>'+e(labelOf(b))+'</b>'+
      '<span class="pl-nav-count">'+pos(b)+reviewMark(state)+'</span></button>';
  }
  function reviewLegend() {
    const states=new Set(banks.map(reviewState));
    const present=["matched","changed","partial"].filter(k=>states.has(k));
    if(!present.length) return "";
    return '<div class="pl-review-legend" aria-label="Статусы сверки">'+present.map(k=>'<span>'+reviewMark(k)+e(reviewLabels[k].label)+'</span>').join("")+'</div>';
  }
  function reviewSummary(b) {
    const state=reviewState(b), status=reviewLabels[state];
    return '<span class="pl-review-status '+state+'" title="'+e(status.info)+'">'+reviewMark(state)+e(status.label)+'</span>';
  }
  function slotCounter(b) {
    const quantity=b.selected.length+' из '+(b.slots===null?'?':b.slots);
    const caption=b.slots===null?"лимит неизвестен":"Изменить лимит";
    const icon='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20l5-1 11-11-4-4L5 15zM13 7l4 4"/></svg>';
    if(when()==="week") return '<div class="pl-slot"><b>'+quantity+'</b><small>Недельный лимит</small></div>';
    return '<button type="button" class="pl-slot pl-slot-button" data-do="slots" aria-expanded="'+slotEditing+'" aria-label="Изменить лимит мест, выбрано '+quantity+'"><b>'+quantity+' '+icon+'</b><small>'+caption+'</small></button>';
  }
  function slotEditor(b) {
    if(!slotEditing||when()==="week") return "";
    return '<form id="plSlotForm" class="pl-slot-form"><label>Сколько мест доступно в банке?<input id="plQuickSlots" type="number" inputmode="numeric" min="0" max="40" step="1" placeholder="Неизвестно" value="'+e(b.slots)+'"></label>'+
      '<small>Сейчас выбрано '+b.selected.length+'. Автоматические категории не занимают места. Пустое поле — лимит неизвестен.</small>'+
      '<p class="pl-slot-error" role="alert"></p><div class="pl-actions"><button type="submit">Сохранить лимит</button><button type="button" data-do="cancel-slots">Отмена</button></div></form>';
  }
  async function saveSlots(b,slots) {
    slotEditing=false;
    try{
      if(slots===b.slots){render();return;}
      await persist(b,"draft",{...meta(b),slots});
    }catch(error){slotEditing=true;throw error;}
  }
  function card(b) {
    const common=commonTerms(b), acknowledged=b.confirmed?(b.actual.map(a=>a.category).join(", ")||"нет категорий"):"не подтверждено";
    return '<article class="pl-bank" data-bank="'+e(b.slug)+'"><div class="pl-bank-heading"><div><div class="pl-eyebrow">Категории банка</div><h3>'+e(b.name)+'</h3></div>'+
      slotCounter(b)+'</div>'+slotEditor(b)+
      '<div class="pl-meta"><span>'+count(b.offers.length,"предложение","предложения","предложений")+' · '+(b.pool_complete?'полный список':'список неполный')+'</span>'+reviewSummary(b)+'</div>'+
      modeRow(b)+(common.length?'<details class="pl-common"><summary>Общие условия банка</summary><ul>'+common.map(t=>'<li>'+e(t)+'</li>').join("")+'</ul></details>':'')+
      '<div class="pl-rows">'+b.offers.map((o,i)=>offerRow(b,o,i,common)).join("")+'</div>'+
      (!b.offers.length?'<p class="pl-empty">Предложений пока нет. Их можно добавить вручную.</p>':'')+
      '<footer class="pl-bank-footer"><div class="pl-actual"><small>В приложении банка</small><span>'+e(acknowledged)+'</span></div>'+
      '<div class="pl-actions"><button type="button" data-do="review" '+(!b.offers.length?'disabled':'')+'>Сверить с банком</button>'+
      '<button type="button" data-do="edit">Изменить предложения и места</button></div></footer></article>';
  }
  function render() {
    markEditorDirty(false);editorBaseline=editorReturnFocus=null;editing=confirming=null;
    const b=banks.find(x=>x.slug===activeSlug)||banks.find(x=>x.offers.length)||banks[0];
    activeSlug=b?.slug??null;
    box.innerHTML='<div class="pl-shell pl-work"><header class="pl-head"><div><div class="pl-eyebrow">Промокодович</div><h2>План выбора</h2></div>'+
      '<button type="button" data-do="close" aria-label="Закрыть">×</button></header>'+
      '<div class="pl-tools"><details class="pl-date"><summary aria-label="Изменить период">'+e(periodTitle())+'</summary>'+
      '<div class="pl-period"><label>Режим<select id="plMode">'+opts([["month","Месяц · все банки"],["week","Неделя · Альфа"]])+
      '</select></label><label>'+(when()==="week"?'Неделя':'Месяц')+'<input id="plPeriod" type="'+when()+'" value="'+e(period)+'"></label></div></details>'+
      '<span class="pl-progress">В черновике <b>'+draftSize()+'</b></span></div>'+
      '<div class="pl-layout"><nav class="pl-nav" aria-label="Выбрать банк">'+banks.map(x=>bankTile(x,b)).join("")+reviewLegend()+'</nav>'+
      '<main class="pl-main"><p role="status" class="pl-message'+(notice==="Черновик сохранён"?" pl-sr":"")+'">'+e(notice)+'</p>'+(b?card(b):'<p>Банков пока нет. Добавьте банк в основном редакторе.</p>')+
      '<details class="pl-summary"><summary>Что выбрать в приложениях <span>'+draftSize()+'</span></summary><p>Это черновик. В банках категории нужно выбрать отдельно.</p>'+
      banks.map(x=>'<p><b>'+e(x.name)+'</b>: '+e(names(x).join(", ")||"ничего не отмечено")+'</p>').join("")+'</details></main></div></div>';
    box.querySelector("#plMode").value=when();
  }

  let editorBaseline = null, editorDirty = false, editorReturnFocus = null;
  function beforeEditorUnload(ev) { ev.preventDefault(); ev.returnValue=""; }
  function markEditorDirty(dirty) {
    if(dirty!==editorDirty){
      editorDirty=dirty;
      if(dirty) window.addEventListener("beforeunload",beforeEditorUnload);
      else window.removeEventListener("beforeunload",beforeEditorUnload);
    }
    const el=box.querySelector("#plEditorDirty");
    if(el){el.textContent=dirty?"Есть несохранённые изменения":"Нет изменений";el.classList.toggle("dirty",dirty);}
  }
  function editorValues() {
    return {slots:box.querySelector("#plSlots").value,
      pool_complete:box.querySelector("#plComplete").checked,
      offers:[...box.querySelectorAll(".pl-row")].map(rowData)};
  }
  function rowData(row) {
    return Object.fromEntries([...row.querySelectorAll("[data-f]")].map(i=>[i.dataset.f,i.type==="checkbox"?i.checked:i.value.trim()]));
  }
  function rowSummary(o,b,original="") {
    const raw=String(o.cashback||"").trim(), shown={...o,cashback:raw&&/^[0-9]+(?:[.,][0-9]+)?$/.test(raw)?raw+"%":raw};
    const tags=[b.selected.includes(original)?"В плане":"",o.automatic?"Авто":"",o.limit||o.limit_text?"Лимит":"",o.conditions?"Условия":"",o.note?"Заметка":""].filter(Boolean);
    return '<span class="pl-edit-category"><strong>'+e(o.category||"Новая категория")+'</strong><small>'+e(tags.join(" · ")||"Без дополнительных условий")+'</small></span>'+
      amount(b,shown)+'<span class="pl-edit-chevron" aria-hidden="true"></span>';
  }
  function refreshEditor(row) {
    if(!editing||!box.querySelector("#plForm")) return;
    if(row)row.querySelector("summary").innerHTML=rowSummary(rowData(row),editing,row.dataset.original);
    box.querySelector("#plEditEmpty").hidden=box.querySelectorAll(".pl-row").length>0;
    box.querySelector("#plEditCount").textContent=box.querySelectorAll(".pl-row").length;
    markEditorDirty(JSON.stringify(editorValues())!==editorBaseline);
  }
  function input(k,label,v,max,opts="") {
    return '<label>'+label+'<input data-f="'+k+'" maxlength="'+max+'" value="'+e(v)+'" '+opts+'></label>';
  }
  function textarea(k,label,v,max,rows=3) {
    return '<label>'+label+'<textarea data-f="'+k+'" rows="'+rows+'" maxlength="'+max+'">'+e(v)+'</textarea></label>';
  }
  function offerFields(o,b,open=false) {
    const u=o.reward_type ?? b.reward_type ?? "unknown", original=o.category?key(o.category):"";
    const picked=b.selected.includes(original);
    return '<details class="pl-row pl-edit-row" data-original="'+e(original)+'"'+(open?' open':'')+'><summary class="pl-edit-summary">'+rowSummary({...o,reward_type:u},b,original)+'</summary>'+
      '<div class="pl-edit-fields">'+
      input("category","Категория",o.category,100)+
      '<div class="pl-edit-rate">'+input("cashback","Процент, %",String(o.cashback||"").replace("%",""),6,'inputmode="decimal" placeholder="Неизвестен"')+
      '<label>Начисление<select data-f="reward_type">'+Object.entries(money).map(([v,t])=>'<option value="'+v+'" '+(u===v?'selected':'')+'>'+t+'</option>').join("")+'</select></label></div>'+
      textarea("limit","Лимит вознаграждения",o.limit??o.limit_text,160,2)+textarea("conditions","Условия",o.conditions,250)+textarea("note","Примечание",o.note,250)+
      '<label class="pl-edit-auto"><input data-f="automatic" type="checkbox" '+(o.automatic?'checked ':'')+(when()==="week"?'disabled':'')+'> Автоматическая категория <small>Без места в плане</small></label>'+
      (picked?'<p class="pl-edit-picked">Категория уже отмечена в плане. Ставку и условия можно править, но для переименования или удаления сначала снимите отметку в плане.</p>':'')+
      '<p class="pl-row-error" role="alert"></p><button class="pl-edit-delete" type="button" data-do="delete">Убрать предложение</button></div></details>';
  }
  function heading(b,title) {
    return '<header class="pl-head"><div><small>'+e(period)+' · '+e(b.name)+'</small><h2>'+title+'</h2></div>'+
      '<button type="button" data-do="back" aria-label="Назад">←</button></header><p role="status" class="pl-message"></p>';
  }
  function edit(b) {
    editing=b; confirming=null;
    box.innerHTML='<div class="pl-shell pl-edit-shell">'+heading(b,"Предложения банка")+'<form id="plForm">'+
      '<section class="pl-editor-meta"><label>Доступно мест<input id="plSlots" type="number" inputmode="numeric" min="0" max="40" step="1" placeholder="Неизвестно" value="'+e(b.slots)+'" '+(when()==="week"?'readonly':'')+'></label>'+
      '<label class="pl-editor-complete"><input id="plComplete" type="checkbox" '+(b.pool_complete?'checked':'')+'><span>Полный список<small>Все предложения внесены</small></span></label></section>'+
      '<div class="pl-editor-list-head"><h3>Категории · <span id="plEditCount">'+b.offers.length+'</span></h3><span>Нажмите для редактирования</span></div>'+
      '<div id="plRows">'+(b.offers.length?b.offers.map(o=>offerFields(o,b)).join(""):offerFields({},b,true))+'</div>'+
      '<p id="plEditEmpty" hidden>Предложений пока нет. Нажмите «+ Предложение».</p>'+
      '<footer class="pl-edit-footer"><p id="plEditorError" role="alert"></p>'+
      '<div id="plDiscard" hidden role="alert"><p>Несохранённые изменения будут потеряны.</p><div><button type="button" data-do="keep-editing">Продолжить редактирование</button><button type="button" data-do="discard">Отменить изменения</button></div></div>'+
      '<div class="pl-edit-tools"><span id="plEditorDirty" role="status">Нет изменений</span><button type="button" data-do="add">+ Предложение</button></div>'+
      '<div class="pl-edit-actions"><button type="button" data-do="back">Отмена</button><button class="pl-edit-save" type="submit">Сохранить предложения</button></div></footer></form></div>';
    editorBaseline=JSON.stringify(editorValues());
    refreshEditor();
  }
  function leaveEditor(discard=false) {
    if(editing&&editorDirty&&!discard) {
      const prompt=box.querySelector("#plDiscard");editorReturnFocus=document.activeElement;prompt.hidden=false;prompt.querySelector("[data-do=keep-editing]").focus();
      return;
    }
    render();box.scrollTop=0;
  }
  function openEditRow(row) {
    for(const other of box.querySelectorAll(".pl-edit-row[open]"))if(other!==row)other.open=false;
    row.open=true;
  }
  function editorError(message,row=null,field=null) {
    if(row){
      openEditRow(row);row.querySelector(".pl-row-error").textContent=message;
      row.querySelector(field||"summary").focus();
    }
    const error=box.querySelector("#plEditorError");error.textContent=message;
  }

  function review(b) {
    confirming=b; editing=null;
    const marked = b.confirmed ? allActual(b) : [...b.selected,...b.offers.filter(o=>o.automatic).map(o=>key(o.category))];
    box.innerHTML='<div class="pl-shell">'+heading(b,"Что подключил банк?")+
      '<p>Сверьте с банковским приложением. Если банк принял другие категории, отметьте их здесь. Сам черновик не изменится.</p>'+
      (b.slots === null ? '<p>Банк не сообщил лимит мест. Подтверждайте только то, что видно в приложении.</p>':'')+
      (b.offers.some(o=>dualRates(b,o)&&(!o.cashback||o.reward_type==="unknown"))?'<p>У Wildberries несколько способов начисления. Для подтверждения категории укажите фактическую ставку и режим в редакторе предложений.</p>':'')+
      '<form id="plConfirm">'+b.offers.map((o,i)=>'<label class="pl-check"><input data-actual="'+i+'" type="checkbox" '+(marked.includes(key(o.category))?'checked':'')+'> '+e(o.category)+' · '+(dualRates(b,o)?e(compactRate(o,b))+(offerMode(o,dualRates(b,o))?'':' (режим не выбран)'):escRate(o))+'</label>').join("")+
      '<label class="pl-check pl-warn"><input id="plManual" type="checkbox" required> Я проверил фактический выбор в приложении банка</label>'+
      '<button type="submit">Подтвердить этот банк</button></form></div>';
  }
  function feedback(s) {
    const el=box.querySelector(editing?"#plEditorError":".pl-message");
    if(el) {el.classList.remove("pl-sr");el.textContent=s; el.scrollIntoView({block:"nearest"});}
  }
  async function load(next) {
    const v=++generation;
    const r=await api("planner?period="+encodeURIComponent(next)+"&profile="+encodeURIComponent(profile));
    if(v!==generation) return;
    period=next; banks=r.banks; notice=""; expanded=null; slotEditing=false; render(); box.scrollTop=0;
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
  box.addEventListener("toggle",ev=>{
    if(editing&&ev.target.matches(".pl-edit-row")&&ev.target.open) openEditRow(ev.target);
  },true);
  box.addEventListener("input", ev=>{
    if(editing&&ev.target.closest("#plForm")){
      const row=ev.target.closest(".pl-edit-row");
      if(row)row.querySelector(".pl-row-error").textContent="";
      box.querySelector("#plEditorError").textContent="";
      refreshEditor(row);
    }
    if(ev.target.id==="plQuickSlots"){
      const err=box.querySelector(".pl-slot-error");
      if(err) err.textContent="";
    }
  });
  box.addEventListener("change", ev=>{
    const t=ev.target;
    if(editing&&t.closest("#plForm")){refreshEditor(t.closest(".pl-edit-row"));return;}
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
      activeSlug=go.dataset.go; expanded=null; slotEditing=false; notice=""; render(); box.scrollTop=0;
      box.querySelector('[data-go][aria-pressed="true"]')?.focus({preventScroll:true}); return;
    }
    const wb=ev.target.closest("[data-wb-mode]");
    if(wb){
      const b=banks.find(x=>x.slug===wb.closest("[data-bank]").dataset.bank);
      const mode=wb.dataset.wbMode;
      if(b?.slug==="wildberries-bank"&&modeName[mode]&&wbDraftMode(b)?.mode!==mode) guarded(()=>setWbDraftMode(b,mode));
      return;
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
    if(op==="back"){leaveEditor();return;}
    if(op==="keep-editing"){
      box.querySelector("#plDiscard").hidden=true;if(editorReturnFocus?.isConnected)editorReturnFocus.focus({preventScroll:true});return;
    }
    if(op==="discard"){leaveEditor(true);return;}
    if(op==="add"){
      if(box.querySelectorAll(".pl-row").length>=40){editorError("Допустимо до 40 предложений.");return;}
      box.querySelector("#plRows").insertAdjacentHTML("beforeend",offerFields({},editing,true));
      const row=box.querySelector(".pl-row:last-child");openEditRow(row);refreshEditor(row);
      row.querySelector("[data-f=category]").focus();return;
    }
    if(op==="delete"){
      const row=t.closest(".pl-row");
      if(editing.selected.includes(row.dataset.original)){
        editorError("Эта категория отмечена в плане. Сначала снимите отметку в плане.",row);return;
      }
      row.remove();refreshEditor();return;
    }
    const b=banks.find(x=>x.slug===t.closest("[data-bank]")?.dataset.bank);
    if(op==="slots"||op==="cancel-slots"){
      if(!b||when()==="week") return;
      slotEditing=op==="slots"?!slotEditing:false; const scroll=box.scrollTop;
      render(); box.scrollTop=scroll;
      if(slotEditing) box.querySelector("#plQuickSlots").focus();
      else box.querySelector("[data-do=slots]").focus({preventScroll:true});
      return;
    }
    if(op==="edit") {slotEditing=false;edit(b);box.scrollTop=0;} if(op==="review") {slotEditing=false;review(b);box.scrollTop=0;}
  });
  box.addEventListener("submit", ev=>{
    ev.preventDefault();
    if(ev.target.id==="plSlotForm") {
      const b=banks.find(x=>x.slug===activeSlug);
      if(!b||when()==="week") return;
      const raw=box.querySelector("#plQuickSlots").value;
      const slots=raw===""?null:Number(raw);
      const err=box.querySelector(".pl-slot-error");
      if(slots!==null&&(!Number.isInteger(slots)||slots<0||slots>40)){err.textContent="Введите число от 0 до 40.";return;}
      if(slots!==null&&slots<b.selected.length){
        err.textContent="Выбрано "+b.selected.length+". Сначала снимите лишние категории. Ничего не удалено.";return;
      }
      guarded(()=>saveSlots(b,slots));return;
    }
    if(ev.target.id==="plForm") {
      const b=editing, draft=editorValues();
      const slots=draft.slots===""?null:Number(draft.slots), rows=[...box.querySelectorAll(".pl-row")], seen=new Set();
      for(const [i,o] of draft.offers.entries()){
        const k=key(o.category);
        if(!k){editorError("Введите название категории.",rows[i],"[data-f=category]");return;}
        if(seen.has(k)){editorError("Название категории уже используется.",rows[i],"[data-f=category]");return;}
        if(o.cashback&&(!/^[0-9]{1,3}(?:[.,][0-9]{1,2})?\s*%?$/.test(o.cashback)||Number(o.cashback.replace("%","").replace(",","."))>100)){
          editorError("Введите процент от 0 до 100 или оставьте поле пустым.",rows[i],"[data-f=cashback]");return;
        }
        seen.add(k);
      }
      const manual=new Set(draft.offers.filter(o=>!o.automatic).map(o=>key(o.category)));
      if(b.selected.some(k=>!manual.has(k))){
        editorError("Выбранные категории нельзя убрать, переименовать или сделать автоматическими. Сначала снимите соответствующие отметки в плане.");return;
      }
      if(slots!==null&&slots<b.selected.length){editorError("Лимит меньше числа выбранных категорий. Сначала снимите лишние отметки в плане.");return;}
      if(!editorDirty){leaveEditor(true);return;}
      guarded(()=>persist(b,"draft",{offers:draft.offers,selected:b.selected,slots,pool_complete:draft.pool_complete}));
    } else if(ev.target.id==="plConfirm"){
      const b=confirming;
      const actual=[...box.querySelectorAll("[data-actual]:checked")].map(i=>b.offers[Number(i.dataset.actual)].category);
      guarded(()=>persist(b,"confirm",{actual,manually_confirmed:box.querySelector("#plManual").checked}));
    }
  });
  box.addEventListener("cancel",ev=>{
    if(editing){ev.preventDefault();if(!busy)leaveEditor();}
  });
  box.addEventListener("close",()=>{ markEditorDirty(false);editorBaseline=editorReturnFocus=null; generation++; banks=[]; slotEditing=false; expanded=activeSlug=editing=confirming=null; box.replaceChildren(); });
  window.CashbackPlanner={async open(args){api=args.request; dashboard=args.reload; month=args.month; profile=args.person; zone=args.zone;
    await load(month); if(!box.open) box.showModal();
  }};
})();
