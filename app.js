(() => {
  const DATA_KEY = "cashback-promokodovich-data-v2";
  const LEGACY_DATA_KEY = "cashback-promokodovich-data-v1";
  const PROFILE_KEY = "cashback-promokodovich-profile-v1";
  const MONTH_CACHE_PREFIX = "cashback-promokodovich-month-v1-";
  const currentMonth = () => {
    const parts = new Intl.DateTimeFormat("en-US", { timeZone:"Asia/Yekaterinburg", year:"numeric",month:"2-digit" }).formatToParts(new Date());
    return `${parts.find(p => p.type === "year").value}-${parts.find(p => p.type === "month").value}`;
  };
  let selectedMonth = currentMonth(), entrySerial = 0;

  const BANK_META = {
    vtb: { color: "#1485ff", logo: "./assets/banks/vtb.png" },
    alfa: { color: "#ef3124", logo: "./assets/banks/alfa.png" },
    sber: { color: "#21a038", logo: "./assets/banks/sber.png" },
    ozon: { color: "#005bff", logo: "./assets/banks/ozon.png" },
    "ak-bars-bank": { color: "#008b67", logo: "./assets/banks/ak-bars-bank.png" },
    "yandeks-pey": { color: "#ffcc00", logo: "./assets/banks/yandeks-pey.png" },
    "wildberries-bank": { color: "#a100ff", logo: "./assets/banks/wildberries-bank.png" },
    "t-bank": { color: "#ffdd2d", logo: "./assets/banks/t-bank.png" },
    "apelsin-pay-alfa-bank": { color: "#ff8a2a", logo: "./assets/banks/apelsin-pay-alfa-bank.png" },
    "avito-koshelek": { color: "#00aaff", logo: "./assets/banks/avito-koshelek.png" }
  };

  const ICONS = {
    shopping: '<svg viewBox="0 0 24 24"><path d="M7 8h10l1 12H6L7 8Z"/><path d="M9 8a3 3 0 0 1 6 0"/></svg>',
    pharmacy: '<svg viewBox="0 0 24 24"><rect x="4" y="9" width="16" height="10" rx="2"/><path d="M9 9V6a3 3 0 0 1 6 0v3M12 12v4M10 14h4"/></svg>',
    medical: '<svg viewBox="0 0 24 24"><path d="M12 21s7-4.3 7-10a4 4 0 0 0-7-2.4A4 4 0 0 0 5 11c0 5.7 7 10 7 10Z"/><path d="M9 13h2l1-2 1 4 1-2h2"/></svg>',
    groceries: '<svg viewBox="0 0 24 24"><path d="M4 9h16l-2 10H6L4 9Z"/><path d="M8 9 10 5M16 9l-2-4"/><circle cx="9" cy="14" r="1"/><circle cx="15" cy="14" r="1"/></svg>',
    fuel: '<svg viewBox="0 0 24 24"><path d="M6 21V4h9v17M5 21h12M8 7h5v4H8z"/><path d="M15 8h2l2 3v5a2 2 0 0 0 2 2"/></svg>',
    cafe: '<svg viewBox="0 0 24 24"><path d="M5 9h11v4a5 5 0 0 1-5 5H9a4 4 0 0 1-4-4V9Z"/><path d="M16 10h2a2 2 0 0 1 0 4h-2M8 5c0 1 1 1 1 2M12 5c0 1 1 1 1 2"/></svg>',
    fastfood: '<svg viewBox="0 0 24 24"><path d="M5 11c.5-3 3-5 7-5s6.5 2 7 5H5Z"/><path d="M4 13h16M6 17h12M7 20h10"/></svg>',
    taxi: '<svg viewBox="0 0 24 24"><path d="m5 10 2-4h10l2 4 1 2v6h-2v2h-2v-2H8v2H6v-2H4v-6l1-2Z"/><path d="M8 6V4h8v2M7 13h.01M17 13h.01"/></svg>',
    sport: '<svg viewBox="0 0 24 24"><path d="M4 10v4M7 8v8M17 8v8M20 10v4M7 12h10"/></svg>',
    qr: '<svg viewBox="0 0 24 24"><path d="M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM15 14h2v2h-2zM19 14h1v3h-3v3h-3v-2M19 19h1v1h-1z"/></svg>',
    car: '<svg viewBox="0 0 24 24"><path d="m5 11 2-4h10l2 4 1 2v5H4v-5l1-2Z"/><path d="M7 15h.01M17 15h.01M8 18v2M16 18v2"/></svg>',
    entertainment: '<svg viewBox="0 0 24 24"><path d="M4 7h16v12H4z"/><path d="m9 11 6 3-6 3v-6ZM7 4l2 3M12 4l2 3M17 4l2 3"/></svg>',
    books: '<svg viewBox="0 0 24 24"><path d="M5 5h12a2 2 0 0 1 2 2v12H7a2 2 0 0 1-2-2V5Z"/><path d="M8 5v14M11 9h5M11 12h5"/></svg>',
    beauty: '<svg viewBox="0 0 24 24"><path d="M12 20c-5-2-7-6-6-10 3 0 5 1 6 4 1-3 3-4 6-4 1 4-1 8-6 10Z"/><path d="M12 14V6"/></svg>',
    clothing: '<svg viewBox="0 0 24 24"><path d="m8 5 4 2 4-2 4 4-3 2v9H7v-9L4 9l4-4Z"/></svg>',
    cosmetics: '<svg viewBox="0 0 24 24"><path d="M8 8h8v12H8zM10 4h4v4h-4z"/><path d="M10 13h4"/></svg>',
    repair: '<svg viewBox="0 0 24 24"><path d="M3 6h13v6H3zM16 9h3v4h-7v3M12 16v5"/></svg>'
  };

  const ICON_COLORS = {
    shopping: "#8b5cf6", pharmacy: "#20c67a", medical: "#36b6ff", groceries: "#f3b61f",
    fuel: "#ff655a", cafe: "#f5b95a", fastfood: "#ff9d2e", taxi: "#ffd02e", sport: "#a56cff",
    qr: "#64b5ff", car: "#56b4ff", entertainment: "#b56cff", books: "#4d92ff", beauty: "#f06fb7",
    clothing: "#d17eff", cosmetics: "#ff71b0", repair:"#35d995"
  };

  const els = {
    banks: document.getElementById("banks"),
    profiles: document.getElementById("profiles"),
    period: document.getElementById("period"),
    mode: document.getElementById("mode"),
    updated: document.getElementById("updated"),
    empty: document.getElementById("empty"),
    retry: document.getElementById("retry"),
    install: document.getElementById("install"), monthPick: document.getElementById("monthPick")
  };

  let installPrompt = null;
  let activeProfile = localStorage.getItem(PROFILE_KEY) || "primary";
  let lastData = null;
  let lastSource = "cache";
  let renderedCalendarDate = null;
  let editing = false;
  const editActions = document.getElementById("editActions");
  const editToggle = document.getElementById("toggleEdit");
  function updateEditing() {
    document.body.classList.toggle("is-editing", editing);
    editActions.classList.toggle("hidden", !editing);
    editToggle.classList.toggle("active", editing);
    editToggle.setAttribute("aria-pressed", String(editing));
    editToggle.setAttribute("aria-label", editing ? "Завершить редактирование" : "Включить редактирование");
    editToggle.querySelector("span").textContent = editing ? "Готово" : "Редактировать";
  }
  function setEditing(value) {
    editing = Boolean(value);
    updateEditing();
    if (lastData) render(lastData, lastSource);
  }

  function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>"']/g, ch => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#039;"})[ch]);
  }

  function niceDate(value) {
    if (!value) return "время обновления неизвестно";
    const d = new Date(value);
    if (Number.isNaN(d.getTime())) return value;
    return "Обновлено " + new Intl.DateTimeFormat("ru-RU", { day:"numeric", month:"long", hour:"2-digit", minute:"2-digit" }).format(d);
  }

  function categoryKey(name) {
    const value = String(name || "").toLowerCase().replaceAll("ё", "е");
    if (value.includes("qr")) return "qr";
    if (value.includes("аптек")) return "pharmacy";
    if (value.includes("медицин")) return "medical";
    if (value.includes("фастфуд")) return "fastfood";
    if (value.includes("кафе") || value.includes("ресторан") || value.includes("бар")) return "cafe";
    if (value.includes("супермар") || value.includes("продукт")) return "groceries";
    if (value.includes("топлив") || value.includes("заправ")) return "fuel";
    if (value.includes("такси")) return "taxi";
    if (value.includes("спорт") || value.includes("фитнес")) return "sport";
    if (value.includes("автоуслуг") || value.includes("автозапчаст")) return "car";
    if (value.includes("ремонт") || value.includes("строител")) return "repair";
    if (value.includes("развлеч")) return "entertainment";
    if (value.includes("книг")) return "books";
    if (value.includes("красот")) return "beauty";
    if (value.includes("одежд") || value.includes("обув")) return "clothing";
    if (value.includes("космет")) return "cosmetics";
    return "shopping";
  }

  function categoryIcon(name) {
    const key = categoryKey(name);
    return `<span class="entry-icon" aria-hidden="true" style="--icon:${ICON_COLORS[key] || ICON_COLORS.shopping}">${ICONS[key] || ICONS.shopping}</span>`;
  }

  function bankLogo(bank) {
    const meta = BANK_META[bank.slug] || { color: "#77839b" };
    if (meta.logo) {
      return `<span class="bank-logo" style="--bank:${meta.color}"><img src="${meta.logo}" alt="" loading="lazy"></span>`;
    }
    return `<span class="bank-logo bank-logo-fallback" style="--bank:${meta.color}">${escapeHtml((bank.name || "?").slice(0, 2).toUpperCase())}</span>`;
  }

  function calendarDate(timeZone) {
    try { return new Intl.DateTimeFormat("sv-SE", { timeZone: timeZone || "UTC" }).format(new Date()); }
    catch (_) { return new Date().toISOString().slice(0, 10); }
  }

  function weeklyHtml(bank, timeZone) {
    if (bank.slug !== "alfa") return "";
    const today = calendarDate(timeZone);
    const weekly = Array.isArray(bank.weekly_entries) ? bank.weekly_entries : [];
    const active = weekly.filter(entry => entry.week_start <= today && today <= entry.week_end);
    const past = weekly.filter(entry => entry.week_end < today);
    return (active.length ? '<div class="entries" aria-label="Недельный кэшбэк">' + active.map(entry => entryHtml(entry,bank)).join("") + '</div>' : "")
         + (past.length ? '<details class="weekly-history"><summary>История недельных категорий</summary><div class="entries">' + past.map(entry => entryHtml(entry,bank)).join("") + '</div></details>' : "");
  }

  function bankUnit(bank) {
    return bank.reward_type==="points"?"баллами":bank.reward_type==="rubles"?"рублями":"тип не указан";
  }
  function entryUnit(entry,bank) {
    // The existing public snapshot stores row-specific units in the explicit
    // "Начисление:" note prefix. It takes precedence over the bank's default.
    const exact=String(entry.note||"").match(/^Начисление:\s*(баллами|рублями)\./i)?.[1];
    if(entry.reward_type==="points"||entry.reward_type==="rubles")return entry.reward_type==="points"?"баллами":"рублями";
    if(exact)return exact.toLowerCase();
    if(Object.hasOwn(entry,"reward_type"))return "тип не указан";
    return bankUnit(bank);
  }
  function entryHtml(entry,bank) {
    const unit=entryUnit(entry,bank);
    const defaultUnit=bankUnit(bank);
    const showUnit=defaultUnit==="тип не указан"||unit!==defaultUnit||
      [...(bank.entries||[]),...(bank.weekly_entries||[])].some(item=>entryUnit(item,bank)!==defaultUnit);
    const bits=[
      ["",entry.week?"Недельная категория Альфы · к обычному кэшбэку":""],
      ["Период",entry.week_label],["Лимит",entry.limit_text],
      ["Условия",entry.conditions],["Примечание",entry.note]
    ].filter(([,v])=>v!==null&&v!==undefined&&String(v).trim());
    const id="cashback-detail-"+(++entrySerial);
    const line=`
      ${categoryIcon(entry.category)}
      <span class="rate"><strong>${escapeHtml(entry.cashback || "—")}</strong>${showUnit?`<small>${escapeHtml(unit)}</small>`:""}</span>
      <span class="category"><span class="category-name">${escapeHtml(entry.category)}</span>${entry.week?'<small class="entry-week">Недельная категория</small>':''}</span>
      ${bits.length?'<span class="entry-chevron" aria-hidden="true"></span>':''}`;
    if(!bits.length)return `<div class="entry"><div class="entry-line entry-static">${line}</div></div>`;
    return `<div class="entry"><button type="button" class="entry-line entry-trigger" data-entry-toggle aria-expanded="false" aria-controls="${id}" aria-label="${escapeHtml(entry.category+', '+(entry.cashback||'ставка не указана')+', '+unit+', условия')}">${line}</button>
      <div class="meta entry-details" id="${id}" hidden>${bits.map(([label,value])=>`<p>${label?'<b>'+escapeHtml(label)+': </b>':''}${escapeHtml(value)}</p>`).join("")}</div></div>`;
  }
  function setEntryOpen(trigger,open) {
    trigger.setAttribute("aria-expanded",String(open));
    const details=document.getElementById(trigger.getAttribute("aria-controls"));
    if(details)details.hidden=!open;
  }
  els.banks.addEventListener("click",event=>{
    const trigger=event.target.closest("[data-entry-toggle]");
    if(!trigger||!els.banks.contains(trigger))return;
    const wasOpen=trigger.getAttribute("aria-expanded")==="true";
    for(const old of els.banks.querySelectorAll('[data-entry-toggle][aria-expanded="true"]'))setEntryOpen(old,false);
    if(!wasOpen)setEntryOpen(trigger,true);
  });
  els.banks.addEventListener("toggle",event=>{
    const section=event.target;
    if(section.matches("details.weekly-history")&&!section.open){
      for(const old of section.querySelectorAll('[data-entry-toggle][aria-expanded="true"]'))setEntryOpen(old,false);
    }
  },true);

  function normalizedProfiles(data) {
    if (Array.isArray(data.profiles) && data.profiles.length) return data.profiles;
    return [{ key:data.default_profile || "primary", name:"Профиль", hermes_key:data.default_profile || "primary", banks:data.banks || [] }];
  }

  function bindProfileButtons() {
    els.profiles.querySelectorAll("button[data-profile]").forEach(button => {
      button.addEventListener("click", () => {
        if (activeProfile !== button.dataset.profile) {
          editing = false;
          updateEditing();
        }
        activeProfile = button.dataset.profile;
        localStorage.setItem(PROFILE_KEY, activeProfile);
        if (lastData) render(lastData, lastSource);
      });
    });
  }

  function render(data, source) {
    entrySerial=0;
    lastData = data;
    lastSource = source;
    renderedCalendarDate = calendarDate(data.calendar_timezone);
    els.empty.classList.add("hidden");
    els.banks.classList.remove("hidden");
    els.period.textContent = data.period_label || data.period || "Текущий месяц";
    els.monthPick.value = selectedMonth;
    els.mode.textContent = source === "network" ? "актуально" : "офлайн-копия";
    els.mode.className = "mode " + (source === "network" ? "online" : "offline");
    els.updated.textContent = niceDate(data.updated_at || data.generated_at);

    const profiles = normalizedProfiles(data);
    if (!profiles.some(profile => profile.key === activeProfile)) {
      activeProfile = data.default_profile || profiles[0]?.key || "primary";
      localStorage.setItem(PROFILE_KEY, activeProfile);
    }
    const profile = profiles.find(item => item.key === activeProfile) || profiles[0];

    els.profiles.classList.toggle("hidden", profiles.length < 2);
    els.profiles.innerHTML = profiles.map(item => `
      <button type="button" data-profile="${escapeHtml(item.key)}" class="profile-chip${item.key === profile?.key ? " active" : ""}">
        <span class="profile-avatar">${escapeHtml((item.name || "?").slice(0, 1))}</span>
        <span>${escapeHtml(item.name || item.key)}</span>
      </button>`).join("");
    bindProfileButtons();

    const bankHtml = bank => {
      const entries = bank.entries || [];
      const meta = BANK_META[bank.slug] || { color: "#77839b" };
      return `<article class="bank" style="--bank:${meta.color}">
        <div class="bank-head">
          <div class="bank-title">
            ${bankLogo(bank)}
            <div class="bank-copy">
              <div class="bank-name">${escapeHtml(bank.name)}</div>
              <div class="bank-subtitle">${bank.reward_type === "points" ? "начисление баллами" : bank.reward_type === "rubles" ? "кэшбэк рублями" : "тип начисления не указан"}</div>
            </div>
          </div>
          ${editing ? `<div class="bank-actions">
            <button type="button" class="bank-edit" data-bank-edit="${escapeHtml(bank.slug)}" aria-label="Изменить категории банка ${escapeHtml(bank.name)}"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m4 16 11-11a2.2 2.2 0 0 1 3.1 0l.9.9a2.2 2.2 0 0 1 0 3.1L8 20l-5 1zM13 7l4 4"/></svg></button>
            <button type="button" class="bank-delete" data-bank-delete="${escapeHtml(bank.slug)}" aria-label="Удалить банк ${escapeHtml(bank.name)} из профиля"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M9 7V4h6v3M7 7l1 13h8l1-13M10 11v6M14 11v6"/></svg></button>
          </div>` : ""}
        </div>
        ${entries.length ? `<div class="entries">${entries.map(entry => entryHtml(entry,bank)).join("")}</div>` : '<div class="unfilled">Кэшбэки на этот месяц ещё не внесены</div>'}
        ${weeklyHtml(bank, data.calendar_timezone)}
      </article>`;
    };

    const allBanks = profile?.banks || [];
    if (!allBanks.length) {
      els.banks.innerHTML = `<div class="profile-empty"><div class="profile-empty-icon">＋</div><strong>Для ${escapeHtml(profile?.name || "пользователя")} банки пока не добавлены</strong><span>Когда появится первый кэшбэк, банк автоматически появится в этом профиле.</span></div>`;
      return;
    }

    const groups = [
      { type:"rubles", title:"Рублёвые", badge:"₽", banks:allBanks.filter(bank => bank.reward_type === "rubles") },
      { type:"points", title:"Балловые", badge:"★", banks:allBanks.filter(bank => bank.reward_type === "points") },
      { type:"unknown", title:"Тип начисления не указан", badge:"?", banks:allBanks.filter(bank => !["rubles","points"].includes(bank.reward_type)) }
    ].filter(group => group.banks.length);

    els.banks.innerHTML = groups.map(group => `<section class="reward-group reward-${group.type}">
      <div class="reward-group-head"><div class="reward-title"><span>${group.badge}</span><h2>${group.title}</h2></div><small>${group.banks.length}</small></div>
      <div class="reward-group-list">${group.banks.map(bankHtml).join("")}</div>
    </section>`).join("");
  }

  function showEmpty() {
    els.banks.classList.add("hidden");
    els.profiles.classList.add("hidden");
    els.empty.classList.remove("hidden");
    els.period.textContent = "—";
    els.mode.textContent = navigator.onLine ? "нет данных" : "нет сети";
    els.mode.className = "mode offline";
    els.updated.textContent = "Нет сохранённой копии";
  }

  function readCachedData() {
    try {
      const key = selectedMonth === currentMonth() ? DATA_KEY : MONTH_CACHE_PREFIX + selectedMonth;
      const raw = localStorage.getItem(key) || (selectedMonth === currentMonth() ? localStorage.getItem(LEGACY_DATA_KEY) : null);
      return JSON.parse(raw || "null");
    } catch (_) {
      return null;
    }
  }

  function renderCachedFirst() {
    const cached = readCachedData();
    if (cached) {
      render(cached, "cache");
      return true;
    }
    showEmpty();
    return false;
  }

  async function refreshFromNetwork() {
    try {
      const month = selectedMonth;
      const url = month === currentMonth() ? "./data.json?fresh=" + Date.now() : "./api/month?month=" + month;
      const response = await fetch(url, { cache:"no-store" });
      if (!response.ok) throw new Error("HTTP " + response.status);
      const data = await response.json();
      if (month !== selectedMonth) return false;
      localStorage.setItem(month === currentMonth() ? DATA_KEY : MONTH_CACHE_PREFIX + month, JSON.stringify(data));
      const fromWorkerCache = response.headers.get("X-Cashback-Cache") === "1";
      render(data, fromWorkerCache ? "cache" : "network");
      return !fromWorkerCache;
    } catch (_) {
      const cached = readCachedData();
      if (cached) {
        render(cached, "cache");
        return false;
      }
      showEmpty();
      return false;
    }
  }

  function loadData() {
    renderCachedFirst();
    if (navigator.onLine) refreshFromNetwork();
  }

  window.CashbackApp = {
    getContext: () => ({data:lastData,person:activeProfile,month:selectedMonth,editing}),
    setEditing,
    reload: () => refreshFromNetwork(),
    changeMonth: month => { if (!/^20[2-9][0-9]-(0[1-9]|1[0-2])$/.test(month)) return; selectedMonth=month; els.monthPick.value=month; renderCachedFirst(); refreshFromNetwork(); }
  };
  els.monthPick.value = selectedMonth;
  els.monthPick.addEventListener("change", () => window.CashbackApp.changeMonth(els.monthPick.value));
  window.addEventListener("beforeinstallprompt", event => {
    event.preventDefault();
    installPrompt = event;
    els.install.classList.remove("hidden");
  });
  els.install.addEventListener("click", async () => {
    if (!installPrompt) return;
    await installPrompt.prompt();
    installPrompt = null;
    els.install.classList.add("hidden");
  });
  els.retry.addEventListener("click", refreshFromNetwork);
  window.addEventListener("online", refreshFromNetwork);
  window.addEventListener("offline", () => {
    const cached = readCachedData();
    if (cached) render(cached, "cache");
  });
  function refreshWeeklyDateIfNeeded() {
    if (lastData && !els.banks.classList.contains("hidden") && calendarDate(lastData.calendar_timezone) !== renderedCalendarDate) {
      render(lastData, lastSource);
    }
  }
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "visible") return;
    refreshWeeklyDateIfNeeded();
    if (navigator.onLine) refreshFromNetwork();
  });
  window.addEventListener("pageshow", refreshWeeklyDateIfNeeded);
  window.addEventListener("focus", refreshWeeklyDateIfNeeded);
  // A foreground app can span midnight too. Repaint only when the calendar day
  // changes, including while offline; do not make a network request on this timer.
  setInterval(refreshWeeklyDateIfNeeded, 30000);
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => navigator.serviceWorker.register("./sw.js", { updateViaCache:"none" }).catch(() => {}));
  }
  if (navigator.storage && navigator.storage.persist) navigator.storage.persist().catch(() => {});
  loadData();
})();
