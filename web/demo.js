"use strict";
const $ = id => document.getElementById(id);
const labels = ["Срок", "Страховая сумма", "Франшиза", "Риски", "Исключения", "Уведомление", "Территория"];
const documents = [
  ["С 01.01.2026 по 31.12.2026.", "1 200 000 ₽.", "15 000 ₽ по каждому случаю ущерба.", "ДТП, град, угон и пожар.", "Износ и поломка без внешнего воздействия.", "Сообщить страховщику в течение 3 дней. Приложить фото и заявление.", "Россия."],
  ["С 01.06.2026 по 31.05.2027.", "900 000 ₽.", "Без франшизы.", "ДТП и пожар.", "Град, угон, износ и поломка.", "Сообщить страховщику в течение 24 часов. Приложить заявление и фото.", "Россия."]
];
const topics = [/срок|действ|дат|когда заканч/, /сумм|лимит|сколько|выплат/, /франш|удерж/, /риск|покры|вход|застрах/, /исключ|отказ|не покры/, /уведом|сообщ|документ|обращ|заяви|делать|срок подач/, /территор|росси|границ|где/];
const events = [["Град", /град/], ["Угон", /угон|укра|похит/], ["Пожар", /пожар|сгор|возгор/], ["ДТП", /дтп|авари|столк/], ["Износ", /износ/], ["Поломка", /полом|слом/]];
const tabs = ["Чат", "Карточка", "Сравнить", "События", "Правила", "Редактор"];
const histories = [[], []], drafts = [], reports = [];
let index = 0, active = 0;
const view = $("view");
const nameOf = i => $("policy").options[i].text;
const clause = (i, n) => "§ " + (n+1) + ". " + labels[n] + ". " + documents[i][n];
const original = i => nameOf(i) + "\nУчебный полис КАСКО. Вымышленные условия.\n\n" + labels.map((_, n) => clause(i,n)).join("\n\n");
function add(tag, text, parent = view) {
  const node = document.createElement(tag);
  node.textContent = text;
  parent.append(node);
  return node;
}
function button(text, fn, parent) {
  const b = add("button", text, parent);
  b.onclick = fn;
  return b;
}
function answer(query, i) {
  const q = query.toLowerCase();
  const matches = events.filter(([,pattern]) => pattern.test(q));
  if (matches.length) return matches.map(([event]) => {
    const covered = documents[i][3].toLowerCase().includes(event.toLowerCase());
    return event + (covered ? " указан в покрытии. Решение зависит от обстоятельств." : " входит в исключения.") +
      "\n" + [covered ? 3 : 4, 2, 5].map(n => clause(i,n)).join("\n");
  }).join("\n\n");
  const refs = topics.flatMap((pattern,n) => pattern.test(q) ? [clause(i,n)] : []);
  return refs.join("\n") || "В примере не нашлось ответа. Спросите о граде, сроке, франшизе или исключениях.";
}
function render(tab) {
  active = tab;
  view.replaceChildren();
  document.querySelectorAll("nav button").forEach((b,n) => b.setAttribute("aria-pressed", String(n===tab)));
  const i = index;
  if (tab===0) {
    add("h3","Что хотите узнать о полисе?");
    const actions = add("div","");
    actions.className = "actions";
    const log = add("div","");
    log.id = "log";
    log.setAttribute("role","log");
    function show([q,a]) {
      add("p",q,log);
      add("blockquote",a,log);
      log.scrollTop = log.scrollHeight;
    }
    histories[i].forEach(show);
    function ask(q) {
      if (!q.trim()) return;
      const pair = [q,answer(q,i)];
      histories[i].push(pair);
      show(pair);
    }
    ["А если град?", "Какая франшиза?", "Что исключено?"].forEach(q => button(q,()=>ask(q),actions));
    const form = add("form","");
    const input = add("input","",form);
    input.placeholder = "Вопрос о договоре";
    input.setAttribute("aria-label",input.placeholder);
    input.maxLength = 500;
    add("button","Спросить",form).className = "primary";
    form.onsubmit = e => { e.preventDefault(); ask(input.value); input.value = ""; };
  } else if (tab===1) {
    add("h3",nameOf(i));
    labels.forEach((_,n) => add("p",clause(i,n)));
    button("Печать / PDF",()=>window.print());
  } else if (tab===2) {
    add("h3","Сравнение полисов");
    ["Договор",...labels].forEach((label,n) => {
      const row = add("div","");
      row.className = "row";
      add("b",label,row);
      documents.forEach((doc,j)=>add("span",n ? doc[n-1] : nameOf(j),row));
    });
  } else if (tab===3) {
    add("h3","Что случилось?");
    const actions = add("div","");
    actions.className = "actions";
    events.forEach(([event])=>button(event,()=>{ reports[i]=event; render(3); },actions));
    const report = nameOf(i)+"\n"+answer(reports[i] || "Град",i);
    add("blockquote",report);
    button("Скопировать отчёт",async e=>{
      const b = e.currentTarget;
      try { await navigator.clipboard.writeText(report); b.textContent = "Скопировано"; }
      catch { b.textContent = "Выделите текст выше вручную"; }
    });
  } else if (tab===4) {
    add("h3","Поиск по условиям обоих примеров");
    const input = add("input","");
    input.placeholder = "Например, угон";
    input.setAttribute("aria-label","Поиск по условиям");
    const result = add("div","");
    input.oninput = () => {
      result.replaceChildren();
      documents.forEach((_,j)=>labels.forEach((_,n)=>{
        const line = clause(j,n);
        if (line.toLowerCase().includes(input.value.trim().toLowerCase())) add("p",nameOf(j)+" · "+line,result);
      }));
      if (!result.childElementCount) add("p","Совпадений нет",result);
    };
    input.oninput();
  } else {
    add("h3","Черновик договора");
    add("p","Изменения не влияют на ответы по исходному полису. Проверка ищет пропущенные разделы.");
    const area = add("textarea","");
    area.setAttribute("aria-label","Текст договора");
    area.value = drafts[i] ?? original(i);
    const actions = add("div","");
    actions.className = "actions";
    const status = add("p","");
    status.setAttribute("role","status");
    area.oninput = () => { drafts[i] = area.value; status.textContent = ""; };
    button("Проверить",()=>{
      const missing = labels.filter(label => !area.value.includes(label+"."));
      status.textContent = missing.length ? "Нет разделов — "+missing.join(", ") : "Все семь заголовков на месте.";
    },actions);
    button("Скачать TXT",()=>{
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([area.value],{type:"text/plain"}));
      a.download = "kasko-demo.txt";
      a.click();
      setTimeout(()=>URL.revokeObjectURL(a.href),1000);
    },actions);
    button("Вернуть оригинал",()=>{ drafts[i]=original(i); render(5); },actions);
  }
}
tabs.forEach((label,n)=>button(label,()=>render(n),document.querySelector("nav")));
$("policy").onchange = () => { index = $("policy").selectedIndex; render(active); };
$("start").onclick = () => {
  $("intro").hidden = true;
  $("desk").hidden = false;
  $("policy").selectedIndex = 0;
  render(0);
  window.scrollTo(0,0);
};
$("reset").onclick = () => location.reload();
if (location.hash === "#trial") $("start").click();
