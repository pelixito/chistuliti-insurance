"use strict";

const privacyLabels = {
  person: "ФИО", name: "ФИО", company: "Организация", address: "Адрес",
  phone: "Телефон", email: "Почта", birth: "Дата рождения", passport: "Паспорт",
  snils: "СНИЛС", pension: "СНИЛС", tax: "Реквизиты", plate: "Госномер", vin: "VIN",
  manual: "Скрыто вручную",
};

// Все позиции берём из одних и тех же JS-строк, включая символы вне BMP.
function privacyParts(parts, manual) {
  if (!manual.length) return parts;
  let text = "";
  const spans = [];
  for (const [value, kind] of parts) {
    if (kind) spans.push([text.length, text.length + value.length, kind]);
    text += value;
  }
  for (const value of manual) {
    const pattern = value.split(/\s+/).map(word => word.replace(/[.*+?^$()|[\]\\]/g, "\\$&")).join("\\s+");
    for (const match of text.matchAll(new RegExp("(?=(" + pattern + "))", "giu"))) {
      spans.push([match.index, match.index + match[1].length, "manual"]);
    }
  }
  const merged = [];
  for (const span of spans.sort((a, b) => a[0] - b[0])) {
    const last = merged.at(-1);
    if (!last || span[0] >= last[1]) merged.push(span);
    else last[1] = Math.max(last[1], span[1]);
  }
  const result = [];
  let pos = 0;
  for (const [start, end, kind] of merged) {
    if (pos < start) result.push([text.slice(pos, start), null]);
    result.push([text.slice(start, end), kind]);
    pos = end;
  }
  if (pos < text.length) result.push([text.slice(pos), null]);
  return result;
}

async function reviewPrivacy(payload, session, signal) {
  if (payload.mode === "general") return undefined;
  const {chat_id, filename, pdf_base64, rules_document, edit_privacy, mode} = payload;
  const response = await fetch("/api/privacy", {
    method: "POST", signal,
    body: JSON.stringify({chat_id, filename, pdf_base64, rules_document, edit_privacy, mode}),
    headers: {"Content-Type": "application/json", "X-Workspace-Session": session},
  });
  const data = await response.json();
  if (response.ok && data.reused === true && payload.chat_id && !payload.edit_privacy) {
    return {ticket: data.ticket, manual: []};
  }
  if (!response.ok || !data.sections?.length) throw Error(data.message || "Не удалось проверить текст.");
  signal?.throwIfAborted();
  const dialog = document.createElement("dialog");
  dialog.className = "privacy-review";
  dialog.setAttribute("aria-label", "Проверка данных перед отправкой");
  dialog.innerHTML = `
    <div class="pr-top"><h2>Проверка данных</h2><button class="pr-cancel" aria-label="Закрыть">×</button></div>
    <p>PDF уже на сервере приложения. В GigaChat данные ещё не отправлены. Проверьте текст и выделите то, что ещё нужно скрыть.</p>
    <div class="pr-nav">
      <select aria-label="Источник и страница"></select>
      <button class="pr-prev" aria-label="Предыдущая страница">‹</button>
      <button class="pr-next" aria-label="Следующая страница">›</button>
      <button class="pr-toggle" aria-pressed="false">Показать оригинал</button>
    </div>
    <div class="pr-text" tabindex="0" role="region" aria-label="Текст для проверки"></div>
    <div class="pr-count" role="status"></div>
    <form><input type="text" aria-label="Фрагмент для скрытия" placeholder="Текст для скрытия" autocomplete="off" spellcheck="false">
      <button type="submit">Скрыть везде</button></form>
    <div class="pr-tags"></div>
    <div class="pr-note" role="alert"></div>
    <div class="pr-bottom"><button class="pr-cancel">Отмена</button>
      <button class="primary">Отправить в GigaChat</button></div>`;
  const find = selector => dialog.querySelector(selector);
  const page = find("select"), view = find(".pr-text"), input = find("input");
  const toggle = find(".pr-toggle"), tags = find(".pr-tags"), note = find(".pr-note");
  const send = find(".primary");
  if (payload.chat_id) {
    find("p").textContent = payload.edit_privacy
      ? "Изменения сохранятся для следующих вопросов по этому полису. В GigaChat ничего не отправится."
      : "Выделите данные, которые ещё нужно скрыть. Мы сохраним замены для PDF в вашем аккаунте. Следующие вопросы отправятся без повторного просмотра.";
    send.textContent = payload.edit_privacy ? "Сохранить замены" : "Сохранить и отправить в GigaChat";
  }
  let original = false;
  const sections = data.sections;
  const allText = sections.map(section => section.parts.map(part => part[0]).join("").replace(/\s+/g, " ").toLowerCase());
  const manual = (data.manual ?? []).filter(value =>
    allText.some(text => text.includes(value.toLowerCase())));
  sections.forEach(({title, parts}, i) => {
    const n = parts.filter(part => part[1]).length;
    page.add(new Option(title + (n ? " · скрыто " + n : ""), i));
  });
  find(".pr-prev").hidden = find(".pr-next").hidden = sections.length === 1;
  const total = sections.reduce((n, section) => n + section.parts.filter(part => part[1]).length, 0);

  function render() {
    const i = page.selectedIndex;
    find(".pr-prev").disabled = i === 0;
    find(".pr-next").disabled = i === sections.length - 1;
    toggle.textContent = original ? "Показать замены" : "Показать оригинал";
    toggle.setAttribute("aria-pressed", String(original));
    const scroll = view.scrollTop;
    view.replaceChildren();
    for (const [value, kind] of privacyParts(sections[i].parts, manual)) {
      if (!kind) view.append(value);
      else {
        const mark = document.createElement("mark");
        mark.textContent = original ? value : "[" + privacyLabels[kind] + "]";
        mark.className = kind === "manual" ? "pr-manual" : "";
        view.append(mark);
      }
    }
    if (!view.textContent) view.textContent = "На странице нет распознанного текста.";
    view.scrollTop = scroll;
    find(".pr-count").textContent = "Всего найдено автоматически — " + total + " · Добавлено вручную — " + manual.length;
    tags.replaceChildren();
    manual.forEach((value, index) => {
      const undo = document.createElement("button");
      undo.textContent = (original ? value : "Фрагмент " + (index + 1)) + " ×";
      undo.title = "Отменить скрытие";
      undo.onclick = () => { manual.splice(index, 1); render(); };
      tags.append(undo);
    });
  }
  function update() {
    note.textContent = "";
    send.disabled = Boolean(input.value.trim());
    find("form button").disabled = !send.disabled;
  }
  input.oninput = update;
  function selection() {
    const selected = getSelection();
    if (selected.isCollapsed || !view.contains(selected.anchorNode) || !view.contains(selected.focusNode)) return;
    if (!original && selected.getRangeAt(0).cloneContents().querySelector("mark")) {
      note.textContent = "Для выделения вместе со скрытыми данными откройте оригинал.";
      return;
    }
    input.value = selected.toString().trim().replace(/\s+/g, " ");
    update();
  }
  document.addEventListener("selectionchange", selection);
  find("form").onsubmit = event => {
    event.preventDefault();
    const value = input.value.trim().replace(/\s+/g, " ");
    if (!value) return;
    if (manual.length >= 100 || value.length > 1000 || manual.join("").length + value.length > 12000) {
      note.textContent = "Можно скрыть до 100 фрагментов по 1 000 знаков, всего до 12 000 знаков.";
      return;
    }
    if (!allText.some(text => text.includes(value.toLowerCase()))) {
      note.textContent = "Фрагмент не найден. Выделите текст на странице.";
      return;
    }
    if (!manual.some(item => item.toLowerCase() === value.toLowerCase())) manual.push(value);
    input.value = "";
    original = false;
    update();
    render();
  };
  toggle.onclick = () => { original = !original; render(); };
  page.onchange = () => { view.scrollTop = 0; render(); };
  find(".pr-prev").onclick = () => { page.selectedIndex--; page.onchange(); };
  find(".pr-next").onclick = () => { page.selectedIndex++; page.onchange(); };
  const cancel = () => dialog.close();
  dialog.querySelectorAll(".pr-cancel").forEach(button => button.onclick = cancel);
  send.onclick = () => dialog.close("send");
  document.body.append(dialog);
  render();
  update();
  const closed = new Promise(resolve => dialog.onclose = resolve);
  dialog.showModal();
  signal?.addEventListener("abort", cancel);
  await closed;
  document.removeEventListener("selectionchange", selection);
  signal?.removeEventListener("abort", cancel);
  dialog.remove();
  if (dialog.returnValue !== "send") throw Error("Отправка отменена. Данные не переданы в GigaChat.");
  return {ticket: data.ticket, manual};
}
