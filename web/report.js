"use strict";

function reportAmount(value) {
  return Number.isSafeInteger(value) && value >= 0;
}

function reportEstimate({ outcome, loss, kind, deductible, limit }) {
  if (outcome !== "payout" || !reportAmount(loss) || !reportAmount(deductible)) return null;
  if (limit != null && !reportAmount(limit)) return null;
  if (deductible > 0 && kind !== "безусловная" && kind !== "условная") return null;
  const adjusted = kind === "условная" && loss > deductible ? loss : Math.max(0, loss - deductible);
  const high = limit == null ? adjusted : Math.min(limit, adjusted);
  const low = limit != null && kind === "безусловная"
    ? Math.max(0, Math.min(limit, loss) - deductible) : high;
  return { low, high };
}

function renderReportAmounts(bubble, report) {
  const estimate = reportEstimate(report);
  const values = create("dl", "", "report-amounts");
  const franchise = ["условная", "безусловная"].includes(report.kind)
    ? "Франшиза (" + report.kind + ")" : "Франшиза";
  for (const [label, value] of [
    ["Заявленный ущерб", report.loss],
    [franchise, report.deductible],
    ["Лимит выплаты", report.limit],
  ]) {
    if (reportAmount(value)) {
      values.append(create("dt", label), create("dd", value.toLocaleString("ru-RU") + " ₽"));
    }
  }
  if (estimate != null) {
    const { low, high } = estimate;
    const range = low === high ? high.toLocaleString("ru-RU") : low.toLocaleString("ru-RU") + "–" + high.toLocaleString("ru-RU");
    values.append(create("dt", "Ориентировочно"), create("dd", range + " ₽"));
  }
  if (values.children.length) bubble.append(values);
  if (estimate != null) {
    if (estimate.low !== estimate.high) {
      bubble.append(create("p", "Нижняя сумма получается при применении лимита до вычета франшизы, верхняя — после. Уточните порядок в договоре.", "report-note"));
      return;
    }
    let adjustment = report.deductible ? "Из ущерба вычтена франшиза." : "Франшиза равна нулю.";
    if (report.kind === "условная") {
      adjustment = report.loss > report.deductible
        ? "Ущерб выше порога, условная франшиза не вычитается."
        : "Ущерб не превышает порог условной франшизы, расчётная выплата равна нулю.";
    }
    const cap = report.limit == null ? "Лимит в расчёте не учтён." : "Расчёт учитывает лимит.";
    bubble.append(create("p", adjustment + " " + cap, "report-note"));
  }
}

function eventReportText(bubble, filename) {
  const lines = [filename];
  for (const node of bubble.querySelectorAll("p:not(.report-file), h3, dt, legend, label, h4, .citation-list li")) {
    if (node.matches("dt")) {
      lines.push(node.textContent + " — " + node.nextElementSibling.textContent);
    } else if (node.matches("label")) {
      lines.push((node.querySelector("input").checked ? "[x] " : "[ ] ") + node.textContent);
    } else if (node.matches("li")) {
      lines.push(node.querySelector(".citation-source").textContent, "«" + node.querySelector("blockquote").textContent + "»");
    } else {
      lines.push(node.textContent);
    }
  }
  return lines.filter(Boolean).join("\n");
}

function addReportCopy(actions, bubble, filename) {
  const button = create("button", "Скопировать отчёт");
  button.type = "button";
  const status = create("span", "", "report-note");
  status.setAttribute("role", "status");
  const fallback = create("textarea");
  fallback.setAttribute("aria-label", "Текст отчёта для копирования");
  fallback.readOnly = true;
  fallback.hidden = true;
  button.addEventListener("click", async () => {
    const text = eventReportText(bubble, filename);
    button.disabled = true;
    status.textContent = "";
    fallback.hidden = true;
    try {
      await navigator.clipboard.writeText(text);
      status.textContent = "Отчёт скопирован.";
    } catch {
      status.textContent = "Браузер не разрешил копирование. Скопируйте выделенный текст вручную.";
      fallback.value = text;
      fallback.hidden = false;
      fallback.focus();
      fallback.select();
    } finally {
      button.disabled = false;
    }
  });
  actions.append(button, status, fallback);
}

function printEventReport(bubble, filename) {
  const copy = bubble.cloneNode(true);
  copy.className = "report-print";
  if (!copy.querySelector(".report-file") && filename) copy.prepend(create("p", filename));
  copy.querySelector(".report-actions").remove();
  for (const checkbox of copy.querySelectorAll("input")) {
    checkbox.replaceWith(create("strong", checkbox.checked ? "Готово" : "Осталось"));
  }
  document.body.append(copy);
  try {
    window.print();
  } finally {
    copy.remove();
  }
}

function eventOutcome(outcome) {
  return outcome === "payout" ? "Случай может покрываться полисом" : "Возможен отказ";
}

function renderEventSummary(bubble, message, chat) {
  const { report } = message;
  if (!["payout", "denied"].includes(report.outcome)) return;
  const open = create("button", "Открыть отчёт", "primary");
  open.type = "button";
  open.addEventListener("click", () => {
    const dialog = byId("report-dialog");
    const content = create("article", "", "event-report");
    renderEventReport(content, message, chat);
    byId("report-body").replaceChildren(content);
    open.focus({ preventScroll: true });
    dialog.showModal();
    dialog.scrollTop = 0;
  });
  bubble.classList.add("event-summary");
  bubble.replaceChildren(create("p", "Предварительная оценка", "report-note"),
    create("h3", eventOutcome(report.outcome)), create("p", report.reason), open);
}

function reportPlanFacts(report) {
  const prompt = "Какие пункты договора определяют порядок обращения, сроки и способ уведомления страховщика, "
    + "а также перечень документов? Составь план действий по пунктам с цитатами.";
  const context = [report.incident, ...(report.clarifications ?? []).map(
    ({ question, answer }) => question + " — " + answer,
  )].filter(Boolean).join("\n");
  if (!context) return prompt;
  const prefix = prompt + "\nСитуация — ";
  const budget = 4000 - Array.from(prefix).length;
  const chars = Array.from(context);
  if (chars.length <= budget) return prefix + context;
  const head = Math.floor(budget / 2);
  return prefix + chars.slice(0, head).join("") + "…" + chars.slice(head + 1 - budget).join("");
}

function renderEventReport(bubble, message, chat) {
  const { report, citations = [] } = message;
  if (!["payout", "denied"].includes(report.outcome)) return;
  bubble.classList.add("event-report");
  const title = eventOutcome(report.outcome);
  bubble.replaceChildren(create("p", "Предварительная оценка", "report-note"), create("h3", title));
  if (chat.fileName) bubble.prepend(create("p", chat.fileName, "report-note report-file"));
  if (report.incident) {
    bubble.append(create("h4", "Обстоятельства"), create("p", report.incident, "report-incident"));
  }
  for (const { question, answer } of report.clarifications ?? []) {
    const turn = create("div", "", "report-incident");
    turn.append(create("p", question), create("p", answer));
    bubble.append(turn);
  }
  bubble.append(create("h4", report.outcome === "denied" ? "Основание возможного отказа" : "Основание вывода"),
    create("p", report.reason));
  if (citations.length) bubble.append(citationList(chat, citations, { report: true }));
  renderReportAmounts(bubble, report);

  const steps = [
    ["basis", "Сверить обстоятельства с указанными пунктами договора"],
    ["notice", "Проверить срок и способ уведомления страховщика"],
    ["documents", "Уточнить перечень документов для обращения"],
  ];
  if (report.outcome === "denied") steps.push(["exception", "Проверить, есть ли оговорки к основанию отказа"]);
  const checklist = create("fieldset", "", "report-checklist");
  checklist.append(create("legend", "Что проверить дальше"));
  const checked = new Set(Array.isArray(report.checked) ? report.checked : []);
  for (const [key, label] of steps) {
    const row = create("label");
    const box = create("input");
    box.type = "checkbox";
    box.checked = checked.has(key);
    box.disabled = deletingChats.has(chat.id);
    box.addEventListener("change", () => {
      if (box.checked) checked.add(key);
      else checked.delete(key);
      report.checked = [...checked];
      void save("policies", chat);
    });
    row.append(box, create("span", label));
    checklist.append(row);
  }
  bubble.append(checklist);

  const actions = create("div", "", "report-actions");
  const plan = create("button", "Найти порядок действий в полисе");
  plan.type = "button";
  plan.disabled = !chat.file || !connectedMode || !!chat.pendingAnalysis || activeRequests.has(chat.id)
    || rulesUploads.has(chat.id) || deletingChats.has(chat.id);
  plan.addEventListener("click", () => {
    if (chat !== currentChat || !chat.file || chat.pendingAnalysis || activeRequests.has(chat.id)
      || rulesUploads.has(chat.id) || deletingChats.has(chat.id)) return;
    byId("report-dialog").close();
    const facts = reportPlanFacts(report);
    if (repeatedQuestion(chat, facts)) return;
    chat.messages.push({ role: "user", text: facts, rulesId: chat.activeRulesId });
    void requestAnalysis(chat, { facts });
  });
  const print = create("button", "Печать / PDF");
  print.type = "button";
  print.addEventListener("click", () => printEventReport(bubble, chat.fileName));
  actions.append(plan, print);
  addReportCopy(actions, bubble, chat.fileName);
  bubble.append(actions);
}
