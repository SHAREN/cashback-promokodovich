(() => {
  const dialog = document.getElementById("editorDialog");
  const app = () => window.CashbackApp;
  const ctx = () => app().getContext();
  const esc = value => String(value ?? "").replace(/[&<>"']/g, s =>
    ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#039;"}[s]));
  const request = async (path, method="GET", body=null) => {
    const response = await fetch("./api/" + path, {
      method,
      credentials: "same-origin",
      cache: "no-store",
      headers: body === null ? {} : {"Content-Type":"application/json","X-Cashback-Editor":"1"},
      body: body === null ? undefined : JSON.stringify(body),
    });
    let payload;
    try { payload = await response.json(); } catch { payload = {}; }
    if (!response.ok) throw new Error(payload.error || "HTTP " + response.status);
    return payload;
  };
  const show = html => {
    dialog.innerHTML = '<div class="editor-surface">' + html + '</div>';
    if (!dialog.open) dialog.showModal();
    dialog.querySelectorAll("[data-close]").forEach(btn => btn.onclick = () => dialog.close());
    const close = dialog.querySelector("[data-close]");
    if (close) close.focus({preventScroll:true});
  };
  const head = title => '<div class="editor-head"><strong>' + esc(title) +
    '</strong><button type="button" class="editor-close" data-close aria-label="Закрыть">✕</button></div>';
  const note = text => {
    const box = dialog.querySelector(".editor-error");
    if (box) { box.textContent = text; box.hidden = !text; }
  };
  const fail = err => note(err instanceof Error ? err.message : String(err));
  const profileName = person => ctx().data?.profiles?.find(profile => profile.key === person)?.name || person;

  async function requireLogin(person, action) {
    if (!navigator.onLine) throw new Error("Для сохранения нужен интернет");
    const session = await request("session");
    if (session.authenticated && session.person === person) {
      return action();
    }
    show(head("Доступ к редактированию — " + profileName(person)) +
      '<p class="editor-hint">Введите свой код или получите одноразовый код через Hermes в личном Telegram.</p>' +
      '<form id="unlockForm"><label>Код доступа<input id="editCode" type="password" required autocomplete="one-time-code" placeholder="Код из Telegram или постоянный код"></label>' +
      '<div class="editor-error" role="alert" hidden></div>' +
      '<button class="editor-primary" type="submit">Открыть редактор</button></form>' +
      '<button type="button" class="editor-outline telegram-code-request" id="requestTelegramCode">Отправить код в Telegram</button>' +
      '<p id="telegramCodeStatus" class="editor-hint" role="status" aria-live="polite"></p>');
    dialog.querySelector("#requestTelegramCode").onclick = async () => {
      const button = dialog.querySelector("#requestTelegramCode");
      const status = dialog.querySelector("#telegramCodeStatus");
      button.disabled = true;
      note("");
      status.textContent = "Отправляем код…";
      try {
        const result = await request("request-code", "POST", {person});
        status.textContent = result.message + ". Он действует 10 минут.";
      } catch (err) {
        status.textContent = "";
        fail(err);
        button.disabled = false;
      }
    };
    dialog.querySelector("#unlockForm").onsubmit = async event => {
      event.preventDefault();
      const code = dialog.querySelector("#editCode").value.trim();
      try {
        await request("login", "POST", {person, code});
        await action();
      } catch (err) { fail(err); }
    };
  }

  function rowHtml(entry={}) {
    const cashback = String(entry.cashback || "").trim().replace(/%/g, "").trim().replace(".", ",");
    const limit = entry.limit ?? entry.limit_text ?? "";
    const hasDetails = Boolean(limit || entry.conditions || entry.note);
    return '<div class="category-edit-row" data-reward="'+esc(entry.reward_type || "")+'">' +
      '<div class="category-edit-main"><label>Категория<input data-field="category" maxlength="100" required placeholder="Аптеки" value="'+esc(entry.category)+'"></label>' +
      '<label>Кэшбэк, %<span class="editor-rate-wrap"><input data-field="cashback" inputmode="decimal" maxlength="6" pattern="[0-9]{1,3}([.,][0-9]{1,2})?" required placeholder="3" value="'+esc(cashback)+'"><span aria-hidden="true">%</span></span></label>' +
      '<button type="button" class="remove-row" aria-label="Удалить категорию">✕</button></div>' +
      '<details class="category-extra"><summary>Дополнительно'+(hasDetails ? ' · заполнено' : '')+'</summary>' +
      '<div class="category-edit-details"><label>Лимит<input data-field="limit" maxlength="160" placeholder="До 5000 ₽" value="'+esc(limit)+'"></label>' +
      '<label>Условия<input data-field="conditions" maxlength="250" placeholder="Например, от 1000 ₽" value="'+esc(entry.conditions)+'"></label></div>' +
      '<label>Примечание<input data-field="note" maxlength="250" value="'+esc(entry.note)+'"></label></details></div>';
  }

  function attachRows() {
    dialog.querySelectorAll(".remove-row").forEach(btn => btn.onclick = () => btn.closest(".category-edit-row").remove());
  }

  async function editBank(bank=null) {
    const {person,month,data} = ctx();
    await requireLogin(person, async () => {
      const catalog = await request("catalog");
      const fresh = await request("editor-state?month=" + encodeURIComponent(month));
      const existing = fresh.banks;
      if (bank) {
        bank = existing.find(b => b.slug === bank.slug);
        if (!bank) throw new Error("Список банков изменился. Обновите страницу");
      }
      const isEdit = !!bank;
      const options = catalog.banks.map(item => '<option value="'+esc(item.slug)+'"'+(bank?.slug === item.slug ? " selected" : "")+'>'+esc(item.name)+'</option>').join("");
      const title = isEdit ? "Изменить категории" : "Добавить банк и категории";
      show(head(title) +
        '<p class="editor-hint">Профиль: <b>'+esc(profileName(person))+'</b> · месяц: <b>'+esc(month)+'</b>. Изменения сохраняются в общую базу.</p>' +
        '<form id="cashbackEditForm">'+
        (isEdit ? '<div class="editor-readonly">'+esc(bank.name)+'</div>' :
          '<label>Банк или платёжный сервис<select id="existingBank"><option value="">＋ Новый банк</option>'+options+'</select></label>'+
          '<label>Название нового банка<input id="bankName" required maxlength="100" placeholder="Название банка"></label>') +
        '<label>Начисление<select id="rewardType">'+
          '<option value="rubles">Рублёвый кэшбэк</option><option value="points">Баллы / бонусы</option></select></label>'+
        '<h3>Категории</h3><div id="categoryRows">'+(bank?.entries?.length ? bank.entries.map(rowHtml).join("") : rowHtml())+'</div>'+
        '<button type="button" class="editor-outline" id="addCategory">+ Ещё категория</button>'+
        '<label class="editor-checkbox"><input id="completeSet" type="checkbox"'+(bank?.complete ? " checked" : "")+'> Это полный набор на месяц</label>'+
        '<p class="editor-hint">Если категории ещё выбираются — оставь галочку выключенной. Полный набор закроет напоминание по банку.</p>'+
        '<div class="editor-error" role="alert" hidden></div>'+
        '<button class="editor-primary" type="submit">Сохранить в базу</button></form>');
      const reward = dialog.querySelector("#rewardType");
      reward.value = bank?.reward_type || "rubles";
      attachRows();
      dialog.querySelector("#addCategory").onclick = () => {
        dialog.querySelector("#categoryRows").insertAdjacentHTML("beforeend",rowHtml());
        attachRows();
      };
      if (!isEdit) {
        const selector = dialog.querySelector("#existingBank");
        const name = dialog.querySelector("#bankName");
        selector.onchange = () => {
          const match = catalog.banks.find(item => item.slug === selector.value);
          name.hidden = !!match;
          name.required = !match;
          name.value = match?.name || "";
          const prior = existing.find(x => x.slug === selector.value);
          if (prior?.entries.length) { editBank(prior).catch(fail); return; }
          if (match) reward.value = match.reward_type;
          reward.disabled = false;
        };
      }
      dialog.querySelector("#cashbackEditForm").onsubmit = async event => {
        event.preventDefault();
        note("");
        const bankSlug = isEdit ? bank.slug : dialog.querySelector("#existingBank").value;
        const bankName = isEdit ? bank.name : dialog.querySelector("#bankName").value.trim();
        if (!isEdit && bankSlug && existing.some(item => item.slug === bankSlug && item.entries?.length)) {
          note("У этого банка уже есть категории в выбранном месяце. Закрой редактор и нажми «Изменить» на его карточке.");
          return;
        }
        const entries = Array.from(dialog.querySelectorAll(".category-edit-row")).map(row => {
          const fields = row.dataset.reward ? {reward_type:row.dataset.reward} : {};
          row.querySelectorAll("[data-field]").forEach(input => { fields[input.dataset.field] = input.value.trim(); });
          return fields;
        }).filter(entry => Object.values(entry).some(Boolean));
        if (!entries.length) { note("Добавьте хотя бы одну категорию"); return; }
        const payload = {month,bank_slug:bankSlug,bank_name:bankName,actual_revision:bank?.actual_revision || "new",
          reward_type:reward.value,complete:dialog.querySelector("#completeSet").checked,entries};
        try {
          await request("save","POST",payload);
          dialog.close();
          await app().reload();
        } catch (err) { fail(err); }
      };
    });
  }

  function previous(month) {
    const [y,m] = month.split("-").map(Number);
    const d = new Date(Date.UTC(y,m-2,1));
    return d.toISOString().slice(0,7);
  }

  async function carry() {
    const {person,month} = ctx();
    await requireLogin(person, async () => {
      show(head("Продлить категории на " + month) +
        '<p class="editor-hint">Перенос создаст черновик в выбранном месяце. Проценты и условия обязательно перепроверь в банке.</p>'+
        '<label>С какого месяца<input id="copyFrom" type="month" min="2020-01" max="2099-12" value="'+previous(month)+'"></label>'+
        '<label>Какой банк перенести<select id="copyBank"></select></label>'+
        '<div class="editor-error" role="alert" hidden></div>'+
        '<button class="editor-primary" id="submitCopy" type="button">Перенести как черновик</button>');
      const from = dialog.querySelector("#copyFrom");
      const bankPicker = dialog.querySelector("#copyBank");
      async function populate() {
        bankPicker.innerHTML = "";
        note("");
        try {
          const info = await request("month?month="+encodeURIComponent(from.value));
          const banks = (info.profiles || []).find(x => x.key === person)?.banks || [];
          const nonempty = banks.filter(b => b.entries?.length);
          if (!nonempty.length) { note("За этот месяц нет сохранённых категорий"); return; }
          bankPicker.innerHTML = nonempty.map(b => '<option value="'+esc(b.slug)+'">'+esc(b.name)+' ('+b.entries.length+')</option>').join("");
        } catch (err) { fail(err); }
      }
      await populate();
      from.onchange = populate;
      dialog.querySelector("#submitCopy").onclick = async () => {
        if (!bankPicker.value) { note("Сначала выберите банк"); return; }
        try {
          await request("copy","POST",{source_month:from.value,target_month:month,bank_slug:bankPicker.value});
          dialog.close();
          await app().reload();
        } catch (err) { fail(err); }
      };
    });
  }

  function showError(err) {
    show(head("Редактор")+'<div class="editor-error" role="alert">'+esc(err.message || String(err))+'</div>');
  }

  document.getElementById("openPlanner").addEventListener("click", () => {
    const {person, month} = ctx();
    requireLogin(person, () => {
      if (dialog.open) dialog.close();
      return window.CashbackPlanner.open({request, month, person, zone:ctx().data?.calendar_timezone, reload: () => app().reload()});
    }).catch(showError);
  });
  document.getElementById("toggleEdit").addEventListener("click", () => {
    if (ctx().editing) {
      app().setEditing(false);
      return;
    }
    const person = ctx().person;
    requireLogin(person, () => {
      if (dialog.open) dialog.close();
      // Don't enable edit for another profile while the login dialog was open.
      if (ctx().person === person) app().setEditing(true);
    }).catch(showError);
  });

  document.getElementById("addEntry").addEventListener("click", () => {
    if (!ctx().editing) return;
    show(head("Добавить или продлить") +
      '<p class="editor-hint">Выберите действие для '+esc(profileName(ctx().person))+' · '+esc(ctx().month)+'.</p>' +
      '<div class="editor-choice"><button id="newBankChoice" class="editor-outline" type="button">＋ Добавить банк / категорию</button>' +
      '<button id="carryBankChoice" class="editor-outline" type="button">↻ Перенести из прошлого месяца</button></div>');
    dialog.querySelector("#newBankChoice").onclick = () => editBank().catch(showError);
    dialog.querySelector("#carryBankChoice").onclick = () => carry().catch(showError);
  });

  function confirmRemove(bank) {
    const {person,month} = ctx();
    return requireLogin(person, () => {
      show(head("Удалить банк?") +
        '<p class="editor-hint"><b>'+esc(bank.name)+'</b> исчезнет из профиля '+esc(profileName(person))+
        '. Категории и история в базе останутся, банк можно будет добавить обратно через плюс.</p>' +
        '<p class="editor-hint">Профиль другого человека не изменится.</p>' +
        '<div class="editor-error" role="alert" hidden></div>' +
        '<div class="editor-confirm-actions"><button class="editor-outline" type="button" data-close>Отмена</button>' +
        '<button class="editor-danger" type="button" id="confirmRemove">Удалить банк</button></div>');
      dialog.querySelector("[data-close]").onclick = () => dialog.close();
      dialog.querySelector("#confirmRemove").onclick = async () => {
        const button = dialog.querySelector("#confirmRemove");
        button.disabled = true;
        try {
          await request("remove-bank","POST",{bank_slug:bank.slug,confirm:true});
          dialog.close();
          if (ctx().person === person) await app().reload();
        } catch (err) {
          fail(err);
          button.disabled = false;
        }
      };
    });
  }

  document.getElementById("banks").addEventListener("click", event => {
    if (!ctx().editing) return;
    const change = event.target.closest("[data-bank-edit]");
    const remove = event.target.closest("[data-bank-delete]");
    if (!change && !remove) return;
    const {person,data} = ctx();
    const slug = change?.dataset.bankEdit || remove?.dataset.bankDelete;
    const bank = (data?.profiles || []).find(p => p.key === person)?.banks?.find(b => b.slug === slug);
    if (!bank) return;
    if (change) editBank(bank).catch(showError);
    else confirmRemove(bank).catch(showError);
  });
  dialog.addEventListener("click", event => {
    if (event.target === dialog) dialog.close();
  });
})();