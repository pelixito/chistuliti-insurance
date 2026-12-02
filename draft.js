"use strict";

const notificationPattern = /уведом[а-яё]+|сообщ[а-яё]+|известить/iu;
const sections = [
  {
    title: "Покрытие",
    pattern: /(?<!не\s)покрыва(?:ет|ются)|^покрытие\s*[.—:]|застрахован[а-яё]*\s+от|страхов[а-яё]+ риск|(?<!не\s)призна[её]тся страховым случаем/iu,
    question: "Какие события покрывает договор?",
    template: "Покрытие. Страховым случаем признаётся [перечень событий].",
  },
  {
    title: "Исключения",
    pattern: /исключени[еяй]|не покрыва(?:ет|ются)|не призна[её]тся страховым случаем/iu,
    question: "При каких событиях или обстоятельствах покрытие отсутствует?",
    template: "Исключения. Покрытие не действует при [перечень обстоятельств].",
  },
  {
    title: "Период действия",
    pattern: /срок\s+действия|период\s+действия|вступа[её]т в силу|действует\s+(?:с|до|в течение)\s/iu,
    detail: /\[|\d{1,2}[./-]\d{1,2}|\d+\s*(?:дн|сут|месяц|лет|год)/iu,
    question: "Когда начинается и заканчивается действие покрытия?",
    template: "Срок действия. Покрытие действует с [дата и время начала] до [дата и время окончания].",
  },
  {
    title: "Срок уведомления",
    pattern: notificationPattern,
    detail: /\d+\s*(?:рабочих\s+|календарных\s+)?(?:час|дн|день|сут|минут).*?(?:с\s+(?:момента|даты|дня)|после)|\[|незамедлительно|как можно скорее|без промедления/iu,
    question: "За какое время нужно уведомить страховщика и с какого момента отсчитывается срок?",
    template: "Срок уведомления. Страхователь сообщает о событии в течение [число и единица времени] с момента [событие, с которого отсчитывается срок].",
  },
  {
    title: "Способ уведомления",
    pattern: notificationPattern,
    detail: /по телефону|на электронн|по электронн|в личном кабинете|через приложени[ея]|письменн|способ уведомления/iu,
    separateClause: true,
    question: "Каким способом и по каким контактам нужно сообщить о событии?",
    template: "Способ уведомления. Страхователь уведомляет страховщика через [канал и контакты].",
  },
  {
    title: "Документы для обращения",
    pattern: /перечень документов|документы для обращени[яй]|(?:прилага[а-яё]+|предоставл[а-яё]+|представл[а-яё]+|пода[её]т)[^.]*документ/iu,
    question: "Какие документы нужно приложить к обращению?",
    template: "Документы для обращения. К заявлению прилагаются [перечень документов].",
  },
  {
    title: "Условия выплаты",
    pattern: /страхов[а-яё]+ сумм|лимит|франшиз|размер выплат|возмещение рассчитывается/iu,
    question: "Как рассчитывается выплата, каков её предел и применяется ли франшиза?",
    template: "Условия выплаты. Возмещение рассчитывается [правило расчёта] в пределах [лимит]. Условия франшизы — [размер и порядок применения, если предусмотрена].",
  },
];

const vagueWording = /как можно скорее|в разумный срок|в кратчайшие сроки|незамедлительно|без промедления|при необходимости|по усмотрению(?:\s+[а-яё]+)?|и другие(?:\s+[а-яё]+)?/iu;
const example = "Покрытие. Полис покрывает угон и повреждения при ДТП.\nОб угоне необходимо сообщить страховщику как можно скорее.\nПри необходимости к заявлению прилагаются документы.";
const form = document.getElementById("draft-form");
const editor = document.getElementById("draft-text");
const templateButton = document.getElementById("draft-template");
const exampleButton = document.getElementById("draft-example");
const status = document.getElementById("review-status");
const list = document.getElementById("review-list");

function reviewDraft(text) {
  const clauses = text.split(/\r?\n+|(?<=[.!?;])\s+/u).map(clause => clause.trim()).filter(Boolean);
  const findings = [];

  for (const section of sections) {
    const related = clauses.filter(clause => section.pattern.test(clause));
    if (related.some(clause => !section.detail || section.detail.test(clause))) continue;
    findings.push({
      title: section.title,
      quote: related[0],
      question: section.question,
      template: section.template,
      insert: !related.length || section.separateClause,
    });
  }

  for (const clause of clauses) {
    const vague = clause.match(vagueWording);
    if (vague) {
      const section = sections.find(item => item.pattern.test(clause));
      findings.push({
        title: "Расплывчатая формулировка «" + vague[0] + "»",
        quote: clause,
        question: section?.question ?? "Какое точное условие, срок или перечень можно указать в этом пункте?",
        template: section?.template,
      });
    }
    for (const placeholder of clause.matchAll(/\[[^\]\n]+\]/gu)) {
      findings.push({
        title: "Незаполненное поле " + placeholder[0],
        quote: clause,
        question: "Замените поле на согласованное условие.",
      });
    }
  }

  return findings;
}

function updateEditor() {
  const empty = !editor.value.trim();
  templateButton.disabled = !empty;
  exampleButton.disabled = !empty;
  editor.setCustomValidity(!empty || !editor.value ? "" : "Введите текст черновика.");
  if (!form.dataset.reviewed) return;
  list.replaceChildren();
  delete form.dataset.reviewed;
  status.textContent = "Текст изменился. Запустите проверку снова.";
}

function addTemplate(text) {
  const prefix = editor.value.trimEnd();
  const separator = prefix ? "\n\n" : "";
  editor.value = prefix + separator + text;
  updateEditor();
  editor.focus();
  const field = text.match(/\[[^\]]+\]/u);
  const start = prefix.length + separator.length + (field?.index ?? 0);
  editor.setSelectionRange(start, start + (field?.[0].length ?? 0));
}

function renderFinding(finding) {
  const item = document.createElement("li");
  const heading = document.createElement("h3");
  heading.textContent = finding.title;
  item.append(heading);
  if (finding.quote) {
    const quote = document.createElement("blockquote");
    quote.textContent = finding.quote;
    item.append(quote);
  }
  const question = document.createElement("p");
  question.textContent = finding.question;
  item.append(question);
  if (finding.template) {
    const suggestion = document.createElement("p");
    suggestion.className = "suggested-clause";
    suggestion.textContent = finding.template;
    item.append(suggestion);
  }
  if (finding.insert) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "home-button quiet";
    button.textContent = "Добавить пункт";
    button.setAttribute("aria-label", "Добавить пункт «" + finding.title + "»");
    button.addEventListener("click", () => addTemplate(finding.template));
    item.append(button);
  }
  return item;
}

editor.addEventListener("input", updateEditor);
templateButton.addEventListener("click", () => {
  addTemplate(sections.map(section => section.template).join("\n\n"));
});
exampleButton.addEventListener("click", () => addTemplate(example));
form.addEventListener("submit", event => {
  event.preventDefault();
  const findings = reviewDraft(editor.value.trim());
  list.replaceChildren(...findings.map(renderFinding));
  form.dataset.reviewed = "true";
  status.textContent = findings.length
    ? "Замечаний по чек-листу: " + findings.length + "."
    : "По чек-листу замечаний нет.";
});
updateEditor();
