"use strict";

const $ = id => document.getElementById(id);
const paper = $("paper");
const desk = $("desk");
const compact = matchMedia("(max-width: 950px)");
let session = "";
let revision = 0;
let checking = false;
let saveTimer;
let savedRange;
let dirty = false;

function panel(open) {
  $("panel").hidden = !open;
  $("toggle").setAttribute("aria-expanded", String(open));
}
panel(!compact.matches);
compact.onchange = () => panel(!compact.matches);
$("toggle").onclick = () => panel($("panel").hidden);
$("close").onclick = () => panel(false);
document.addEventListener("keydown", event => {
  if (event.key === "Escape") {
    document.querySelector("details").open = false;
    if (compact.matches) panel(false);
  }
});
document.addEventListener("click", event => {
  if (!event.target.closest("details")) document.querySelector("details").open = false;
});

function notice(message = "") {
  $("notice").textContent = message;
  $("notice").hidden = !message;
  $("feedback").textContent = message;
  $("feedback").hidden = !message || !compact.matches;
}
function scale() {
  const available = desk.clientWidth - 2 * parseFloat(getComputedStyle(desk).paddingLeft);
  $("sheet").style.zoom = Number($("zoom").value) || Math.min(1, available / (210 * 96 / 25.4));
}
$("zoom").onchange = scale;
new ResizeObserver(scale).observe(desk);

// Columns keep one editable selection and one undo history across A4 sheets.
let paged = false;
function pageWidth() {
  return paper.clientWidth + parseFloat(getComputedStyle(paper).columnGap);
}
function pages(target) {
  if (!paged) return;
  const width = pageWidth();
  const total = 1 + Math.round((paper.scrollWidth - paper.clientWidth) / width);
  const index = Math.max(0, Math.min(total - 1, target ?? Math.round(paper.scrollLeft / width)));
  paper.scrollLeft = index * width;
  $("page").textContent = (index + 1) + " / " + total;
  $("prev").disabled = index === 0;
  $("next").disabled = index === total - 1;
}
function reveal(range) {
  if (!paged || !range.getClientRects().length) return;
  const left = range.getClientRects()[0].left - paper.getBoundingClientRect().left;
  const offset = paper.scrollLeft + left / Number($("sheet").style.zoom);
  pages(Math.floor((offset + 2) / pageWidth()));
}
$("mode").onclick = () => {
  paged = !paged;
  $("sheet").classList.toggle("paged", paged);
  $("mode").setAttribute("aria-pressed", String(paged));
  $("mode").textContent = paged ? "Лентой" : "По страницам";
  $("pager").hidden = !paged;
  desk.scrollTop = 0;
  pages(0);
};
function turn(direction) {
  pages(Math.round(paper.scrollLeft / pageWidth()) + direction);
  desk.scrollTop = 0;
}
$("prev").onclick = () => turn(-1);
$("next").onclick = () => turn(1);
new ResizeObserver(() => pages()).observe(paper);

function rgb(value) {
  return "#" + value.match(/\d+/g).slice(0, 3).map(n => Number(n).toString(16).padStart(2, "0")).join("");
}
function formatting(element) {
  const style = getComputedStyle(element);
  let underline = false;
  for (let node = element; node && node !== paper; node = node.parentElement) {
    if (getComputedStyle(node).textDecorationLine.includes("underline")) underline = true;
  }
  const family = style.fontFamily.split(",")[0].replace(/["']/g, "");
  return {
    font: Array.from($("font").options).some(o => o.value === family) ? family : "Times New Roman",
    size: Math.max(8, Math.min(48, Math.round(parseFloat(style.fontSize) * .75))),
    color: rgb(style.color), bold: Number(style.fontWeight) >= 600,
    italic: style.fontStyle === "italic", underline
  };
}

// A single traversal supplies both file content and offsets in the reviewed text.
function snapshot() {
  const blocks = [];
  const spans = [];
  let block;
  let text = "";
  function start(element) {
    const align = getComputedStyle(element).textAlign;
    block = {align: ["center", "right", "justify"].includes(align) ? align : "left", runs: []};
    if (blocks.length) text += "\n";
    blocks.push(block);
  }
  function visit(node) {
    if (node.nodeType === Node.TEXT_NODE || node.nodeName === "BR") {
      if (!block) start(node.parentElement);
      if (node.nodeName === "BR" && !node.nextSibling) return;
      const value = node.nodeName === "BR" ? "\n" : node.data;
      if (node.nodeType === Node.TEXT_NODE) spans.push({node, offset: text.length});
      block.runs.push({...formatting(node.parentElement), text: value});
      text += value;
      return;
    }
    const paragraph = ["DIV", "P"].includes(node.nodeName);
    if (paragraph) start(node);
    node.childNodes.forEach(visit);
    if (paragraph) block = null;
  }
  paper.childNodes.forEach(visit);
  return {blocks, spans, text};
}

function render(blocks) {
  const fragment = document.createDocumentFragment();
  for (const block of blocks) {
    const line = document.createElement("div");
    line.style.textAlign = block.align;
    for (const r of block.runs) {
      const span = document.createElement("span");
      span.textContent = r.text;
      Object.assign(span.style, {
        fontFamily: r.font, fontSize: r.size + "pt", color: r.color,
        fontWeight: r.bold ? "bold" : "normal", fontStyle: r.italic ? "italic" : "normal",
        textDecoration: r.underline ? "underline" : "none"
      });
      line.append(span);
    }
    if (!line.textContent) line.append(document.createElement("br"));
    fragment.append(line);
  }
  paper.replaceChildren(fragment);
  savedRange = null;
  desk.scrollTop = 0;
}

function update() {
  pages();
  const length = paper.innerText.trim().length;
  $("count").textContent = length.toLocaleString("ru") + " зн.";
  $("review").disabled = checking || !length;
}
function save() {
  clearTimeout(saveTimer);
  try {
    sessionStorage.setItem("contract:" + session, JSON.stringify({name: $("name").value, blocks: snapshot().blocks}));
    $("saved").textContent = "Сохранено во вкладке";
  } catch {
    $("saved").textContent = "Скачайте копию";
  }
}
function changed() {
  revision++;
  dirty = true;
  CSS.highlights?.clear();
  paper.onclick = null;
  $("results").replaceChildren();
  $("intro").hidden = false;
  notice();
  update();
  clearTimeout(saveTimer);
  saveTimer = setTimeout(save, 400);
}
paper.oninput = changed;
$("name").oninput = save;
window.addEventListener("beforeunload", event => {
  if (!dirty) return;
  save();
  event.preventDefault();
  event.returnValue = true;
});

async function identify() {
  const response = await fetch("/api/session", {cache: "no-store"});
  const data = await response.json();
  $("login").hidden = Boolean(data.login);
  if (session && session !== data.context) throw Error("Аккаунт изменился. Откройте редактор заново.");
  if (!session && data.context && dirty) {
    sessionStorage.removeItem("contract:");
    session = data.context;
    save();
  }
  session = data.context || "";
}
async function initialize() {
  await identify();
  if (dirty) return;
  const draft = JSON.parse(sessionStorage.getItem("contract:" + session));
  if (draft) {
    render(draft.blocks);
    $("name").value = draft.name;
    update();
    $("saved").textContent = "Восстановлено";
  }
}
initialize().catch(() => notice("Не удалось восстановить вкладку. Проверьте подключение к серверу."));

async function request(payload) {
  await identify();
  if (!session) {
    panel(true);
    throw Error("Войдите в аккаунт в соседней вкладке и повторите действие.");
  }
  const response = await fetch("/api/contracts", {
    method: "POST",
    headers: {"Content-Type": "application/json", "X-Workspace-Session": session},
    body: JSON.stringify(payload)
  });
  const result = await response.json();
  if (!response.ok) throw Error(result.message || "Не удалось выполнить запрос.");
  return result;
}

for (const n of [8, 9, 10, 11, 12, 14, 16, 18, 20, 22, 24, 28, 32, 36, 48]) {
  $("size").add(new Option(n, n, false, n === 12));
}
document.addEventListener("selectionchange", () => {
  const selection = getSelection();
  if (!selection.rangeCount || !paper.contains(selection.anchorNode) || !paper.contains(selection.focusNode)) return;
  savedRange = selection.getRangeAt(0).cloneRange();
  if (selection.isCollapsed) reveal(savedRange);
  const node = selection.focusNode;
  const style = formatting(node.nodeType === Node.TEXT_NODE ? node.parentElement : node);
  $("font").value = style.font;
  $("size").value = style.size;
  $("color").value = style.color;
  document.querySelectorAll("[data-command]").forEach(button => {
    const command = button.dataset.command;
    if (!["undo", "redo", "removeFormat"].includes(command)) {
      button.setAttribute("aria-pressed", String(document.queryCommandState(command)));
    }
  });
});
function command(action, value) {
  const range = savedRange;
  paper.focus();
  if (range && paper.contains(range.commonAncestorContainer)) {
    const selection = getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
  }
  document.execCommand(action, false, value);
}
document.querySelectorAll("[data-command]").forEach(button => {
  button.onmousedown = e => e.preventDefault();
  button.onclick = () => command(button.dataset.command);
});
$("font").onchange = e => command("fontName", e.target.value);
$("color").onchange = e => command("foreColor", e.target.value);
$("size").onchange = e => {
  const size = e.target.value + "pt";
  command("fontSize", "7");
  function resize() {
    paper.querySelectorAll('font[size="7"]').forEach(font => {
      font.removeAttribute("size");
      font.style.fontSize = size;
    });
  }
  resize();
  if (getSelection().isCollapsed) paper.addEventListener("input", resize, {once: true});
};
paper.onpaste = event => {
  event.preventDefault();
  document.execCommand("insertText", false, event.clipboardData.getData("text/plain"));
};
paper.ondrop = event => event.preventDefault();

$("new").onclick = () => {
  if (paper.innerText.trim() && !confirm("Начать новый договор? Текущий текст будет удалён из вкладки.")) return;
  render([]);
  $("name").value = "Новый договор";
  changed();
  dirty = false;
  save();
  paper.focus();
};
$("upload").onclick = () => $("file").click();
$("file").onchange = async event => {
  const file = event.target.files[0];
  event.target.value = "";
  if (!file) return;
  if (file.size > 25 * 1024 * 1024) return notice("Выберите файл до 25 МБ.");
  const version = revision;
  $("upload").disabled = true;
  notice("Читаю документ…");
  try {
    const data = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result.split(",")[1]);
      reader.onerror = () => reject(Error("Не удалось прочитать файл."));
      reader.readAsDataURL(file);
    });
    const result = await request({action: "import", filename: file.name, data});
    if (version !== revision) return notice("Текст изменился. Загрузите файл ещё раз.");
    if (paper.innerText.trim() && !confirm("Заменить текущий текст содержимым файла?")) return notice();
    render(result.blocks);
    $("name").value = file.name.replace(/\.[^.]+$/, "");
    changed();
    save();
    notice("Текст загружен. Сверьте его с оригиналом, особенно таблицы и нумерацию.");
  } catch (error) {
    notice(error.message);
  } finally {
    $("upload").disabled = false;
  }
};

document.querySelectorAll("[data-export]").forEach(button => {
  button.onclick = async () => {
    document.querySelector("details").open = false;
    const version = revision;
    const format = button.dataset.export;
    const {blocks, text} = snapshot();
    if (!text.trim()) return notice("Добавьте текст договора.");
    notice("Готовлю файл…");
    try {
      const {data} = await request({action: format, blocks});
      const blob = new Blob([Uint8Array.from(atob(data), c => c.charCodeAt(0))]);
      const link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = ($("name").value.trim() || "Договор") + "." + format;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 30000);
      if (version === revision) dirty = false;
      notice();
    } catch (error) {
      notice(error.message);
    }
  };
});

function locate({text, spans}, quote) {
  const from = text.indexOf(quote);
  if (!quote || from < 0 || from !== text.lastIndexOf(quote)) return null;
  const to = from + quote.length;
  const first = spans.find(s => s.offset <= from && s.offset + s.node.length > from);
  const last = spans.find(s => s.offset < to && s.offset + s.node.length >= to);
  if (!first || !last) return null;
  const range = new Range();
  range.setStart(first.node, from - first.offset);
  range.setEnd(last.node, to - last.offset);
  return range;
}
function showReview(issues, draft) {
  $("intro").hidden = true;
  const results = $("results");
  results.replaceChildren();
  const heading = document.createElement("h2");
  heading.textContent = issues.length ? "Замечания · " + issues.length : "Замечаний не найдено";
  results.append(heading);
  const highlights = [];
  const links = new Map();
  for (const issue of issues) {
    const quotes = [issue.quote, ...(issue.related || [])];
    const ranges = quotes.map(quote => locate(draft, quote));
    const range = ranges.find(Boolean);
    const card = document.createElement("button");
    for (const [tag, value] of [["b", issue.title], ...quotes.map((q, i) => [ranges[i] ? "mark" : "small", q || "По договору в целом"]), ["span", issue.risk], ["span", issue.advice]]) {
      const part = document.createElement(tag);
      part.textContent = value;
      card.append(part);
    }
    for (const match of ranges.filter(Boolean)) {
      highlights.push(match);
      links.set(match, card);
    }
    card.onclick = () => {
      results.querySelectorAll("button").forEach(b => b.setAttribute("aria-pressed", String(b === card)));
      CSS.highlights?.delete("active");
      if (!range) return;
      if (compact.matches) panel(false);
      if (CSS.highlights) CSS.highlights.set("active", new Highlight(...ranges.filter(Boolean)));
      else getSelection().setBaseAndExtent(range.startContainer, range.startOffset, range.endContainer, range.endOffset);
      reveal(range);
      const rect = range.getBoundingClientRect();
      const bounds = desk.getBoundingClientRect();
      desk.scrollBy({top: rect.top - bounds.top - bounds.height / 3, left: rect.left - bounds.left - bounds.width / 3});
    };
    results.append(card);
  }
  if (CSS.highlights) CSS.highlights.set("issues", new Highlight(...highlights));
  paper.onclick = event => {
    if (!getSelection().isCollapsed) return;
    for (const [range, card] of links) {
      if (!Array.from(range.getClientRects()).some(r => event.clientX >= r.left && event.clientX <= r.right &&
          event.clientY >= r.top && event.clientY <= r.bottom)) continue;
      panel(true);
      results.querySelectorAll("button").forEach(b => b.setAttribute("aria-pressed", String(b === card)));
      CSS.highlights?.set("active", new Highlight(range));
      card.scrollIntoView({block: "nearest"});
      break;
    }
  };
  $("feed").scrollTop = 0;
}
$("review").onclick = async () => {
  const version = revision;
  const draft = snapshot();
  checking = true;
  $("review").textContent = "Проверяю условия…";
  update();
  notice();
  try {
    const {issues, partial} = await request({action: "review", text: draft.text});
    if (revision !== version) return notice("Текст изменился. Запустите проверку заново.");
    CSS.highlights?.clear();
    showReview(issues, draft);
    if (partial) notice("Часть замечаний не прошла проверку формата или цитат. Показаны только проверенные фрагменты.");
  } catch (error) {
    notice(error.message);
  } finally {
    checking = false;
    $("review").textContent = "Проверить договор";
    update();
  }
};
