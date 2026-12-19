"use strict";

const policyJobs = new WeakMap();

function setupProfile() {
  const button = create("button", "Карточка полиса");
  button.type = "button";
  button.id = "show-policy-profile";
  button.setAttribute("aria-haspopup", "dialog");
  button.addEventListener("click", () => displayPolicy(currentChat));
  attachRules.before(button);
  byId("check-gaps").addEventListener("click", () => displayPolicy(currentChat, null, true));

  const dialog = create("dialog");
  dialog.id = "policy-profile";
  dialog.setAttribute("aria-labelledby", "profile-title");
  const heading = create("div", "", "dialog-heading");
  const title = create("h2", "Карточка полиса");
  title.id = "profile-title";
  const close = create("button", "", "icon-button");
  close.type = "button";
  close.setAttribute("aria-label", "Закрыть");
  close.append(icon("close"));
  close.addEventListener("click", () => dialog.close());
  heading.append(title, close);
  const body = create("div");
  body.id = "profile-body";
  dialog.append(heading, body);
  document.body.append(dialog);
  refreshProfile();
}

const auditErrors = new WeakMap();

async function startAudit(chat) {
  const file = chat.file;
  const rulesId = chat.activeRulesId;
  auditErrors.delete(chat);
  try {
    await loadPolicyProfile(chat, true);
  } catch (error) {
    if (chat.file === file && chat.activeRulesId === rulesId) {
      auditErrors.set(chat, error.name === "Error" ? error.message : "Проверка прервалась. Попробуйте ещё раз.");
    }
  } finally {
    if (chat === currentChat) refreshProfile();
  }
}

function renderPreview(chat) {
  const panel = byId("audit-preview");
  panel.replaceChildren();
  const data = chat?.auditPreview ?? chat?.policyProfile;
  const job = policyJobs.get(chat);
  const pending = job && job.file === chat.file && job.rulesId === chat.activeRulesId;
  const error = auditErrors.get(chat);
  panel.hidden = !connectedMode || !chat?.file || !(pending || data?.audit_status || error);
  if (panel.hidden) return;
  const title = create("strong", "Проверяем полис…");
  const description = create("p", "Можно продолжать переписку.");
  const text = create("div");
  text.append(title, description);
  panel.append(text);
  if (pending) return;
  if (error) {
    title.textContent = "Проверка не завершена";
    description.textContent = error;
  } else {
    const {gaps, notice} = auditSummary(data);
    title.textContent = gaps.length ? "Возможные пробелы · " + gaps.length :
      data.partial || data.audit_status !== "paired" ? "Проверка по документу" : "Полис и правила проверены";
    description.textContent = gaps.length ? gapSummary(gaps) : data.audit_status === "missing_rules"
      ? "Правила не подтверждены. Явных исключений в полисе найдено: " + (data.exclusions?.length ?? 0) + "."
      : notice;
  }
  const open = create("button", error ? "Повторить" : "Открыть разбор", "citation-source");
  open.type = "button";
  open.addEventListener("click", () => error ? startAudit(chat) : displayPolicy(chat, null, true));
  panel.append(open);
}

function refreshProfile() {
  renderPreview(currentChat);
  const button = byId("show-policy-profile");
  if (!button) return;
  const chat = currentChat;
  button.hidden = !connectedMode || !chat?.file;
  if (button.hidden) return;
  button.disabled = rulesUploads.has(chat.id) || deletingChats.has(chat.id);
  const job = policyJobs.get(chat);
  if (job && job.file === chat.file && job.rulesId === chat.activeRulesId) {
    button.textContent = "Составляем карточку…";
    return;
  }
  const end = policyEndDate(chat.policyProfile);
  let label = "Карточка полиса";
  if (end) {
    const now = new Date();
    const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
    const days = (Date.parse(end) - today) / 86400000;
    if (days < 0) label += " · срок истёк";
    else if (days <= 30) label += days ? " · осталось " + days + " дн." : " · истекает сегодня";
  }
  button.textContent = label;
}

async function loadPolicyProfile(chat, audit = false) {
  if (!loadedChats.has(chat)) {
    const saved = deserialize(await api("/api/workspace?chat=" + encodeURIComponent(chat.id)));
    if (!loadedChats.has(chat)) {
      Object.assign(chat, saved);
      savedAttachments.set(chat, { file: chat.file, rules: Object.entries(chat.rulesDocuments ?? {}) });
      loadedChats.add(chat);
    }
  }
  const file = chat.file;
  const rulesId = chat.activeRulesId;
  if (!file) throw new Error("Загрузите PDF в этот чат.");
  if (audit && chat.auditPreview && chat.auditPreview.rulesId === rulesId) return chat.auditPreview;
  if (chat.policyProfile && chat.policyProfile.rulesId === rulesId &&
      (!audit || chat.policyProfile.auditVersion === 2)) return chat.policyProfile;
  const pending = policyJobs.get(chat);
  if (pending && pending.file === file && pending.rulesId === rulesId) {
    const data = await pending.promise;
    if (audit || !data.audit_only) return data;
  }
  const job = { file, rulesId };
  policyJobs.set(chat, job);
  refreshProfile();
  job.promise = (async () => {
    const payload = await policyPayload(chat, {mode: "profile", audit_view: audit, facts: "Карточка полиса"});
    payload.privacy = await reviewPrivacy(payload, workspaceContext);
    const response = await fetch("/api/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Workspace-Session": workspaceContext },
      body: JSON.stringify(payload),
      signal: AbortSignal.timeout(90000),
    });
    const data = await response.json();
    if (!response.ok || data.status !== "ok" || !Array.isArray(data.fields) || !Array.isArray(data.risks)) {
      throw new Error(data.message || "Не удалось составить карточку по этому документу.");
    }
    if (chat.file !== file || chat.activeRulesId !== rulesId || chats.get(chat.id) !== chat ||
        deletingChats.has(chat.id) || policyJobs.get(chat) !== job) {
      throw new Error("Документы изменились. Откройте карточку ещё раз.");
    }
    auditErrors.delete(chat);
    const card = { ...data, rulesId, auditVersion: 2 };
    if (data.audit_only) chat.auditPreview = card;
    else {
      delete chat.auditPreview;
      chat.policyProfile = card;
    }
    void save("policies", chat);
    return card;
  })();
  try {
    return await job.promise;
  } finally {
    if (policyJobs.get(chat) === job) policyJobs.delete(chat);
    refreshProfile();
  }
}

function policyValue(chat, field, { risk = false } = {}) {
  if (!field) return create("span", "Нет данных", "policy-muted");
  const block = create("div", field.value, "policy-value");
  for (const { quote, source } of field.citations ?? []) {
    const details = create("details");
    const label = source.document_kind === "rules" ? "Правила" : "Полис";
    const page = label + " · стр. " + source.page + (source.clause_number ? " · п. " + source.clause_number : "");
    const open = create("button", risk ? "Открыть пункт · " + page : "Открыть в PDF", "citation-source");
    open.type = "button";
    open.addEventListener("click", () => {
      open.focus({ preventScroll: true });
      openDocument(chat, source, quote);
    });
    if (risk) {
      block.append(open);
    } else {
      details.append(create("summary", page), create("blockquote", quote), open);
      block.append(details);
    }
  }
  return block;
}

function comparePolicyFields(fields) {
  if (fields.some(field => !field)) return "missing";
  const values = fields.map(field => field.value.trim().replace(/\s+/gu, " ").toLowerCase());
  return values[0] === values[1] ? "same" : "different";
}

function policyTable(items) {
  const container = create("div", "", "policy-scroll");
  const table = create("table");
  const head = table.createTHead().insertRow();
  head.append(create("th", "Условие"));
  for (const { chat } of items) head.append(create("th", chat.fileName));
  const rows = table.createTBody();
  const labels = new Set(items.flatMap(({ data }) => data.fields.map(field => field.label)));
  const unchanged = [];
  for (const label of labels) {
    const row = rows.insertRow();
    const title = create("th", label);
    title.scope = "row";
    row.append(title);
    const fields = items.map(({ data }) => data.fields.find(field => field.label === label));
    if (items.length === 2) {
      const state = comparePolicyFields(fields);
      if (state === "same") unchanged.push(row);
      else title.append(create("span", state === "missing" ? "Недостаточно данных" : "Текст отличается", "policy-difference"));
    }
    items.forEach(({ chat }, index) => row.insertCell().append(policyValue(chat, fields[index])));
  }
  if (!labels.size) return create("p", "Для таблицы нет подтверждённых условий.", "policy-muted");
  if (items.length === 2) {
    const toggle = create("button", "Скрыть совпадающие строки (" + unchanged.length + ")", "citation-source");
    toggle.type = "button";
    toggle.disabled = !unchanged.length;
    const empty = create("p", "Все найденные значения в таблице совпадают.", "policy-muted");
    empty.hidden = true;
    toggle.addEventListener("click", () => {
      const hide = !unchanged[0].hidden;
      for (const row of unchanged) row.hidden = hide;
      empty.hidden = !hide || unchanged.length !== labels.size;
      toggle.textContent = hide ? "Показать все строки" : "Скрыть совпадающие строки (" + unchanged.length + ")";
    });
    container.append(toggle, empty);
  }
  container.append(table);
  return container;
}

function policyRisks({ chat, data }) {
  const section = create("section", "", "policy-risks");
  section.append(create("h3", "Ограничения и исключения"));
  if (data.rules_notice) section.append(create("p", data.rules_notice, "policy-muted"));
  if (data.public_rules?.pdf_url) {
    const link = create("button", "Подобраны правила · " + data.public_rules.name, "citation-source");
    link.type = "button";
    link.addEventListener("click", () => openDocument(chat, data.public_rules));
    section.append(link);
  }
  const exclusions = (data.exclusions ?? []).filter(row => row.text && row.citations?.length);
  if (!data.risks.length && !exclusions.length) {
    section.append(create("p", "Для оценки ограничений недостаточно подтверждённых фрагментов."));
  }
  for (const risk of data.risks) {
    const card = create("article", "", "policy-risk");
    card.append(create("h4", risk.label), policyValue(chat, risk, { risk: true }));
    section.append(card);
  }
  for (const [kind, title] of [["policy", "Основной документ"], ["rules", "Правила страхования"]]) {
    const rows = exclusions.filter(row => row.citations[0].source.document_kind === kind);
    if (!rows.length) continue;
    const group = create("details", "", "policy-exclusions");
    group.append(create("summary", title + " · исключения (" + rows.length + ")"),
      create("p", "Применимость каждого пункта зависит от выбранного покрытия и обстоятельств события.", "policy-muted"));
    for (const row of rows) {
      group.append(policyValue(chat, { value: row.text, citations: row.citations }, { risk: true }));
    }
    section.append(group);
  }
  return section;
}

function policyEndDate(data) {
  const term = data?.fields?.find(field => field.label === "Срок действия")?.value;
  if (!term) return "";
  const matches = [...term.matchAll(/\b(?:(\d{1,2})[./-](\d{1,2})[./-](\d{4})|(\d{4})-(\d{2})-(\d{2}))\b/g)];
  if (matches.length !== 2 && !(matches.length === 1 && /(?:до|по)\s*$/i.test(term.slice(0, matches[0].index)))) return "";
  const dates = [];
  for (const [, day, month, year, isoYear, isoMonth, isoDay] of matches) {
    const date = isoYear ? [isoYear, isoMonth, isoDay] : [year, month.padStart(2, "0"), day.padStart(2, "0")];
    const iso = date.join("-");
    if (!Number.isFinite(Date.parse(iso)) || new Date(iso).toISOString().slice(0, 10) !== iso) return "";
    dates.push(iso);
  }
  return dates[0] <= dates.at(-1) ? dates.at(-1) : "";
}

function policyReminder(data) {
  const form = create("form", "", "policy-reminder");
  const label = create("label", "Когда напомнить о продлении");
  const date = create("input");
  date.type = "date";
  date.required = true;
  const now = new Date();
  date.min = new Date(now - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
  const end = policyEndDate(data);
  if (end && end >= date.min) {
    const weekBefore = new Date(Date.parse(end) - 7 * 86400000).toISOString().slice(0, 10);
    date.value = weekBefore < date.min ? date.min : weekBefore;
  }
  label.append(date);
  const submit = create("button", "Скачать для календаря (.ics)", "primary");
  form.append(label, submit);
  form.addEventListener("submit", event => {
    event.preventDefault();
    const stamp = new Date().toISOString().replace(/[-:]/g, "").replace(/\.\d+Z$/, "Z");
    const lines = [
      "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Oblomis//Policy//RU", "BEGIN:VEVENT",
      "UID:" + crypto.randomUUID() + "@oblomis", "DTSTAMP:" + stamp,
      "DTSTART;VALUE=DATE:" + date.value.replaceAll("-", ""),
      "SUMMARY:Продлить полис", "BEGIN:VALARM", "ACTION:DISPLAY",
      "DESCRIPTION:Продлить полис", "TRIGGER:PT9H", "END:VALARM", "END:VEVENT", "END:VCALENDAR", "",
    ];
    const link = create("a");
    link.href = URL.createObjectURL(new Blob([lines.join("\r\n")], { type: "text/calendar;charset=utf-8" }));
    link.download = "policy-reminder.ics";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 10000);
  });
  return form;
}

const policySummaryLabels = ["Страховщик", "Срок действия", "Страховая сумма", "Франшиза", "Покрытие"];

function policyOverview({ chat, data }) {
  const section = create("section", "", "policy-overview");
  section.append(create("h3", chat.fileName));
  const terms = create("dl", "", "policy-summary");
  for (const label of policySummaryLabels) {
    const field = data.fields.find(item => item.label === label);
    const item = create("div", "", label === "Покрытие" ? "policy-coverage" : "");
    const value = create("dd");
    value.append(policyValue(chat, field));
    item.append(create("dt", label), value);
    terms.append(item);
  }
  section.append(terms);
  return section;
}

function gapSummary(gaps) {
  const points = [...new Set(gaps.map(gap => gap.value?.trim()).filter(Boolean))];
  return points.slice(0, 3).map(point => point.split(/(?<=[.!?])\s+(?=[А-ЯЁ])/u)[0]).join(" ");
}

function auditSummary(data) {
  const gaps = data.risks.filter(row => row.label === "Пробел покрытия" && row.citations?.length);
  const notices = {
    missing_rules: "Проверен только полис. Для сравнения нужны подходящие общие правила.",
    non_personal: "Для сравнения нужен заполненный индивидуальный полис.",
    unsupported: "Не удалось определить поддерживаемый вид страхования для сравнения.",
    disabled: "Сравнение с правилами отключено.",
    paired: gaps.length ? "Полис сопоставлен с правилами." :
      "Пробелы по проверенным пунктам не подтверждены. Это не гарантирует покрытие всех событий.",
  };
  const notice = data.partial ? "Проверка частичная. Удалось сверить только часть условий." :
    notices[data.audit_status] ?? "Статус проверки неизвестен. Обновите результат.";
  const checks = data.risks.filter(row => row.label === "Сверка таблицы" && row.citations?.length);
  return { gaps, checks, notice };
}

function renderAudit(chat, data, body) {
  const { gaps, checks, notice } = auditSummary(data);
  const section = create("section", "", "policy-risks");
  section.append(create("h3", gaps.length ? "Возможные пробелы · " + gaps.length : "Результат проверки"),
    create("p", notice));
  if (gaps.length) section.append(create("p", gapSummary(gaps)));
  if (data.rules_notice) section.append(create("p", data.rules_notice, "policy-muted"));
  if (data.public_rules?.pdf_url) {
    const rules = create("button", "Открыть правила · " + data.public_rules.name, "citation-source");
    rules.addEventListener("click", () => openDocument(chat, data.public_rules));
    section.append(rules);
  }
  if (data.audit_status === "missing_rules") {
    section.append(create("p", "После добавления правил проверка запустится снова. Выбранные фрагменты будут отправлены в GigaChat.", "policy-muted"));
    const attach = create("button", "Приложить PDF правил", "primary");
    attach.type = "button";
    attach.addEventListener("click", () => {
      byId("policy-profile").close();
      rulesInput.click();
    });
    section.append(attach);
  }
  for (const [index, gap] of gaps.entries()) {
    const card = create("article", "", "policy-risk");
    const paired = gap.citations.some(c => c.source.document_kind === "rules");
    card.append(create("h4", (index + 1) + (paired ? ". Условие в правилах и полисе" : ". Условие в полисе")),
      policyValue(chat, gap, {risk:true}));
    section.append(card);
  }
  for (const row of data.risks.filter(row => row.label === "Что уточнить")) {
    section.append(policyValue(chat, row, {risk:true}));
  }
  function group(title, rows, expanded = false) {
    if (!rows.length) return;
    const block = create("details", "", "audit-group");
    block.open = expanded;
    block.append(create("summary", title + " · " + rows.length));
    for (const row of rows) {
      const item = create("article");
      if (row.label) item.append(create("h4", row.label));
      item.append(policyValue(chat, {value: row.value ?? row.text, citations: row.citations}));
      block.append(item);
    }
    section.append(block);
  }
  group("Сверка таблицы рисков", checks, true);
  group("Ограничения", data.risks.filter(row => row.citations?.length &&
    !["Сверка таблицы", "Что уточнить", "Пробел покрытия"].includes(row.label)));
  group("Явные исключения", data.exclusions ?? []);
  group("Что покрывает полис", data.fields.filter(row => row.label === "Покрытие" && row.citations?.length));
  group("Другие условия полиса", data.fields.filter(row => row.label !== "Покрытие" && row.citations?.length));
  const topics = data.audit_topics ?? [];
  if (topics.length) {
    section.append(create("p", "Поиск по темам показывает, где упомянут риск. Само упоминание не гарантирует выплату.", "policy-muted"));
    group("Поиск по документам", topics.map(row => ({...row,
      value: row.citations.length ? "" : "Прямого упоминания не нашли. Нужна ручная проверка."})));
  }
  const retry = create("button", "Проверить заново", "citation-source");
  retry.addEventListener("click", () => {
    delete chat.policyProfile;
    delete chat.auditPreview;
    displayPolicy(chat, null, true);
  });
  section.append(retry);
  body.append(section);
}

async function displayPolicy(chat, other = null, audit = false) {

  const dialog = byId("policy-profile");
  const body = byId("profile-body");
  const loading = create("p", "Проверяем условия и ищем ограничения…", "policy-muted");
  loading.setAttribute("role", "status");
  body.replaceChildren(loading);
  byId("profile-title").textContent = audit ? "Проверка пробелов" : other ? "Сравнение полисов" : "Карточка полиса";
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop = 0;
  const toolbar = create("div", "", "policy-toolbar");
  const candidates = [...chats.values()].filter(item => item !== chat && item.fileName);
  if (candidates.length) {
    const select = create("select");
    select.setAttribute("aria-label", "Сравнить с другим полисом");
    select.add(new Option("Сравнить с другим полисом…", ""));
    for (const item of candidates) {
      select.add(new Option(item.name === item.fileName ? item.name : item.name + " · " + item.fileName, item.id));
    }
    select.value = other?.id ?? "";
    select.addEventListener("change", () => displayPolicy(chat, chats.get(select.value)));
    toolbar.append(select);
  } else {
    toolbar.append(create("span", "Для сравнения добавьте второй полис в отдельный чат.", "policy-muted"));
  }
  if (other) {
    const back = create("button", "К карточке", "citation-source");
    back.addEventListener("click", () => displayPolicy(chat));
    toolbar.append(back);
  }
  try {
    const items = [{ chat, data: await loadPolicyProfile(chat, audit) }];
    if (other && dialog.open && loading.isConnected) items.push({ chat: other, data: await loadPolicyProfile(other) });
    if (!dialog.open || !loading.isConnected) return;
    if (audit) {
      body.replaceChildren();
      renderAudit(chat, items[0].data, body);
      return;
    }
    body.replaceChildren(toolbar);
    if (!other) body.append(policyOverview(items[0]));
    if (!other) {
      const refresh = create("button", "Обновить карточку", "citation-source");
      refresh.type = "button";
      refresh.addEventListener("click", () => {
        delete chat.policyProfile;
        displayPolicy(chat);
      });
      toolbar.append(refresh);
    }
    const risks = create("div", "", "policy-risk-grid");
    for (const item of items) {
      const section = policyRisks(item);
      if (other) section.prepend(create("strong", item.chat.fileName));
      risks.append(section);
    }
    if (other) body.append(policyTable(items), risks);
    else {
      body.append(risks);
      const item = items[0];
      const fields = item.data.fields.filter(field => !policySummaryLabels.includes(field.label));
      if (fields.length) {
        const details = create("details", "", "policy-other");
        details.append(create("summary", "Другие условия договора"),
          policyTable([{ chat, data: { fields } }]));
        body.append(details);
      }
      const reminder = create("details", "", "policy-other");
      reminder.append(create("summary", "Напомнить об окончании полиса"),
        create("p", "Скачайте файл .ics и импортируйте его в приложение календаря.", "policy-muted"),
        policyReminder(item.data));
      body.append(reminder);
    }
  } catch (error) {
    if (!dialog.open || !loading.isConnected) return;
    const retry = create("button", "Повторить", "primary");
    retry.addEventListener("click", () => displayPolicy(chat, other, audit));
    const reason = error.name === "Error" ? error.message : "Не удалось получить ответ. Проверьте подключение.";
    body.replaceChildren(toolbar, create("p", reason), retry);
  }
}
