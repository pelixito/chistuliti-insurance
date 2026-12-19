"use strict";

const byId = (id) => document.getElementById(id);
const layout = byId("layout");
const scrim = byId("scrim");
const sidebarOpen = byId("open-sidebar");
const sidebarClose = byId("close-sidebar");
const masthead = document.querySelector(".masthead");
const smallScreen = matchMedia("(max-width: 740px)");
const folderList = byId("folders");
const nameDialog = byId("name-dialog");
const itemName = byId("item-name");
const renameChat = byId("rename-chat");
const storageNotice = byId("storage-notice");
const activeButton = byId("active-document");
const dropzone = byId("choose-file");
const input = byId("file-input");
const fileError = byId("file-error");
const categoryDialog = byId("category-dialog");
const policyCategory = byId("policy-category");
const accountButton = byId("account");
const accountMenu = byId("account-menu");
const accountControl = accountButton.parentElement;
const accountDialog = byId("account-dialog");
const documentDialog = byId("document-dialog");
const documentPreview = byId("document-preview");
const composer = byId("composer");
const question = byId("question");
const suggestions = byId("question-suggestions");
const analysisActions = byId("analysis-actions");
const attachRules = byId("attach-policy-rules");
const rulesInput = byId("policy-rules-input");
const rulesFileNotice = byId("rules-file-notice");
const retryAnalysis = byId("retry-analysis");
const newAnalysis = byId("new-analysis");
const sendButton = byId("send");
const privacyText = byId("privacy-text");
const localChatEntry = byId("local-chat-entry");
const chatScroll = byId("chat-scroll");
const messages = byId("messages");
const main = document.querySelector(".main");

const generalFolder = "general-insurance";
const generalGreeting = "Спросите, как работает страхование, чем отличаются ОСАГО и КАСКО или как выбрать полис.";
const folders = new Map([
  [generalFolder, { id: generalFolder, name: "Общие вопросы", icon: "folder" }],
  ["КАСКО", { id: "КАСКО", name: "КАСКО", icon: "car" }],
  ["ОСАГО", { id: "ОСАГО", name: "ОСАГО", icon: "shield" }],
  ["ДМС", { id: "ДМС", name: "ДМС", icon: "heart" }],
]);
const systemFolders = new Set(folders.keys());
const connectedMode = location.protocol !== "file:";
const activeRequests = new Map();
window.addEventListener("DOMContentLoaded", () => setupProfile());
byId("cancel-analysis").addEventListener("click", () => activeRequests.get(currentChat?.id)?.abort());
const rulesUploads = new Set();
const connectedPdfGreeting = "Полис добавлен. Задайте вопрос о договоре или опишите событие.";
const offlinePdfGreeting = "Полис добавлен. Нажмите на название файла вверху, чтобы открыть PDF.";
const previousGreetings = [
  connectedPdfGreeting,
  offlinePdfGreeting,
  "Полис добавлен. Нажмите на название файла вверху, чтобы открыть PDF. Разбор загруженных документов пока не подключён.",
  "Полис добавлен. Выберите событие и опишите, что произошло.",
  "Полис добавлен. Опишите, что произошло с автомобилем.",
];
const chats = new Map();
const loadedChats = new WeakSet();
const unreadableFiles = new WeakMap();
const savedAttachments = new WeakMap();
let openSequence = 0;
const openFolders = new Set([generalFolder, "КАСКО"]);
let currentChat = null;
let category = "КАСКО";
let saveName;
let pendingFile = null;
let previewUrl = null;
let workspaceReady;

function icon(name) {
  const svgNamespace = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(svgNamespace, "svg");
  const use = document.createElementNS(svgNamespace, "use");
  use.setAttribute("href", "#" + name);
  svg.setAttribute("aria-hidden", "true");
  svg.append(use);
  return svg;
}

function create(tag, content, className) {
  const element = document.createElement(tag);
  if (content) element.textContent = content;
  if (className) element.className = className;
  return element;
}

let workspaceContext = "";
const sessionSignal = "insurance-workspace-session";
window.addEventListener("storage", event => {
  if (event.key === sessionSignal) location.reload();
});

function notifySessionChange() {
  try { localStorage.setItem(sessionSignal, crypto.randomUUID()); } catch {}
}

async function api(path, body) {
  const headers = { "X-Workspace-Session": workspaceContext };
  const options = { headers };
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    options.method = "POST";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw Object.assign(new Error(data.message || "Ошибка сервера."), {status: response.status});
  return data;
}

async function serialize(value) {
  if (value instanceof Blob) return { __pdfBlob: await encodePdf(value), type: value.type, name: value.name || "document.pdf" };
  if (Array.isArray(value)) return Promise.all(value.map(serialize));
  if (value && typeof value === "object") {
    const entries = await Promise.all(Object.entries(value).map(async ([key, item]) => [key, await serialize(item)]));
    return Object.fromEntries(entries);
  }
  return value;
}

function deserialize(value) {
  if (value && typeof value === "object" && typeof value.__pdfBlob === "string") {
    const bytes = Uint8Array.from(atob(value.__pdfBlob), c => c.charCodeAt(0));
    if (value.type !== "application/pdf" || !new TextDecoder().decode(bytes.subarray(0, 1024)).includes("%PDF-")) {
      throw new Error("Некорректный PDF.");
    }
    return new File([bytes], value.name, { type: "application/pdf" });
  }
  if (Array.isArray(value)) return value.map(deserialize);
  if (value && typeof value === "object") return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, deserialize(v)]));
  return value;
}

function showStorageNotice(message = "Не удалось сохранить изменения на сервере. Проверьте подключение.") {
  storageNotice.textContent = message;
  storageNotice.hidden = false;
}

async function restoreWorkspace() {
  try {
    const session = await api("/api/session");
    if (!session.login) {
      if (new URLSearchParams(location.search).get("auth") === "register") byId("auth-switch").click();
      byId("auth-dialog").showModal();
      return;
    }
    workspaceContext = session.context;
    showProfile(session.login);
    const saved = await api("/api/workspace");
    for (const [entries, target] of [[saved.folders, folders], [saved.policies, chats]]) {
      for (const record of entries) {
        try {
          const entry = deserialize(record);
          if (target === folders && !entry.icon) entry.icon = "folder";
          if (target === chats && entry.fileName) applyPdfChatName(entry, entry.fileName);
          target.set(entry.id, entry);
        } catch { showStorageNotice("Не удалось открыть одну из сохранённых записей."); }
      }
    }
    renderFolders();
    updateChatHeader();
    renderChat();
    const previous = chats.get(tabState("active"));
    if (previous) await openChat(previous);
  } catch { showStorageNotice(); }
}

let saveQueue = Promise.resolve();
async function save(storeName, entry, remove = false) {
  try {
    const isChat = storeName === "policies";
    const attachments = isChat && !remove ? {
      file: entry.file, rules: Object.entries(entry.rulesDocuments ?? {}),
    } : null;
    const metadata = remove ? { id: entry.id } : { ...entry };
    delete metadata._version;
    delete metadata.file;
    delete metadata.rulesDocuments;
    const snapshot = structuredClone(metadata);
    const request = saveQueue.then(async () => {
      const previous = savedAttachments.get(entry);
      const keep = Boolean(attachments && previous && attachments.file === previous.file &&
        attachments.rules.length === previous.rules.length &&
        attachments.rules.every(([id, value], i) => id === previous.rules[i][0] && value === previous.rules[i][1]));
      if (attachments && !keep) {
        if (attachments.file) snapshot.file = await serialize(attachments.file);
        if (attachments.rules.length) snapshot.rulesDocuments = await serialize(Object.fromEntries(attachments.rules));
      }
      const result = await api("/api/workspace", {
        kind: storeName, entry: snapshot, remove, version: entry._version ?? 0, keep_attachments: keep,
      });
      entry._version = result.version;
      if (attachments) savedAttachments.set(entry, attachments);
    });
    saveQueue = request.catch(() => {});
    await request;
    return true;
  } catch (error) { showStorageNotice(error.message); return false; }
}

let desktopSidebarOpen = true;

function setSidebar(open, moveFocus = false) {
  const mobile = smallScreen.matches;
  const host = mobile ? masthead : document.querySelector(".topbar-title");
  if (sidebarOpen.parentElement !== host) host.prepend(sidebarOpen);
  if (!mobile) desktopSidebarOpen = open;
  layout.classList.toggle("mobile-sidebar-open", mobile && open);
  layout.classList.toggle("sidebar-collapsed", !mobile && !open);
  scrim.hidden = !mobile || !open;
  main.inert = mobile && open;
  masthead.inert = mobile && open;
  sidebarOpen.setAttribute("aria-expanded", String(open));
  if (moveFocus) (open ? sidebarClose : sidebarOpen).focus();
}

sidebarOpen.addEventListener("click", () => setSidebar(true, true));
sidebarClose.addEventListener("click", () => setSidebar(false, true));
scrim.addEventListener("click", () => setSidebar(false, true));
smallScreen.addEventListener("change", () => {
  const sidebar = byId("sidebar");
  const open = !smallScreen.matches && desktopSidebarOpen;
  const restoreFocus = open ? document.activeElement === sidebarOpen : sidebar.contains(document.activeElement);
  setSidebar(open, restoreFocus);
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !document.querySelector("dialog[open]") && layout.classList.contains("mobile-sidebar-open")) {
    setSidebar(false, true);
  }
});
setSidebar(!smallScreen.matches);

function folderOptions(select, selected) {
  select.replaceChildren(...Array.from(folders.values(), (folder) => new Option(folder.name, folder.id)));
  select.value = selected;
}

function editName({ title, name = "", submit, action = "Сохранить" }) {
  byId("name-title").textContent = title;
  byId("save-name").textContent = action;
  itemName.value = name;
  itemName.setCustomValidity("");
  saveName = submit;
  nameDialog.showModal();
  itemName.select();
}

itemName.addEventListener("input", () => itemName.setCustomValidity(""));
byId("name-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const name = itemName.value.trim();
  if (!name) {
    itemName.setCustomValidity("Введите название.");
    itemName.reportValidity();
    return;
  }
  nameDialog.close();
  saveName(name);
});

function newChat(folderId) {
  const chat = { id: crypto.randomUUID(), name: "Новый чат", category: folderId, autoName: true };
  chats.set(chat.id, chat);
  loadedChats.add(chat);
  void save("policies", chat);
  openChat(chat);
}

function applyPdfChatName(chat, fileName) {
  if (chat.autoName ?? (chat.name === "Новый чат")) {
    chat.name = fileName;
    chat.autoName = true;
  }
}

byId("add-folder").addEventListener("click", () => {
  editName({
    title: "Новая папка",
    action: "Создать папку",
    submit(name) {
      const folder = { id: crypto.randomUUID(), name, icon: "folder" };
      folders.set(folder.id, folder);
      category = folder.id;
      openFolders.add(folder.id);
      void save("folders", folder);
      renderFolders();
      byId("folder-toggle-" + folder.id).focus();
    },
  });
});
renameChat.addEventListener("click", () => {
  const chat = currentChat;
  editName({
    title: "Переименовать чат",
    name: chat.name,
    submit(name) {
      chat.name = name;
      chat.autoName = false;
      void save("policies", chat);
      updateChatHeader();
      renderFolders();
    },
  });
});

const deletingChats = new Set();

byId("delete-chat").addEventListener("click", async () => {
  const chat = currentChat;
  if (!chat || activeRequests.has(chat.id) || rulesUploads.has(chat.id) || deletingChats.has(chat.id)) return;
  if (!window.confirm(`Удалить чат «${chat.name}» вместе с перепиской и приложенными PDF из аккаунта?`)) return;
  deletingChats.add(chat.id);
  renderChat();
  const removed = await save("policies", chat, true);
  deletingChats.delete(chat.id);
  if (!removed) {
    renderChat();
    return;
  }
  tabState("draft:" + chat.id, "");
  chats.delete(chat.id);
  if (currentChat?.id === chat.id) {
    activate(null);
    const sidebarVisible = !smallScreen.matches && !layout.classList.contains("sidebar-collapsed");
    (sidebarVisible ? byId("new-chat-" + chat.category) : sidebarOpen)?.focus();
  } else {
    renderFolders();
  }
});

function renderFolders() {
  const buttons = new Map();
  folderList.replaceChildren();
  for (const folder of folders.values()) {
    const group = create("div", "", "folder");
    const header = create("div", "", "folder-header");
    const content = create("div");
    content.id = "folder-content-" + folder.id;
    content.hidden = !openFolders.has(folder.id);
    const toggle = create("button", "", "folder-toggle");
    toggle.id = "folder-toggle-" + folder.id;
    toggle.type = "button";
    toggle.title = folder.name;
    toggle.setAttribute("aria-controls", content.id);
    toggle.setAttribute("aria-expanded", String(!content.hidden));
    const chevron = icon("chevron");
    chevron.classList.add("chevron");
    toggle.append(icon(folder.icon), create("span", folder.name), chevron);
    toggle.addEventListener("click", () => {
      category = folder.id;
      content.hidden = !content.hidden;
      if (content.hidden) openFolders.delete(folder.id);
      else openFolders.add(folder.id);
      toggle.setAttribute("aria-expanded", String(!content.hidden));
    });

    const list = create("ul", "", "documents");
    list.setAttribute("aria-label", "Чаты в папке «" + folder.name + "»");
    for (const chat of chats.values()) {
      if (chat.category !== folder.id) continue;
      const row = create("li");
      const button = create("button");
      button.type = "button";
      button.title = chat.name;
      button.append(icon(chat.fileName ? "file" : "question-icon"), create("span", chat.name));
      if (currentChat?.id === chat.id) button.setAttribute("aria-current", "true");
      button.addEventListener("click", () => openChat(chat));
      buttons.set(chat.id, button);
      row.append(button);
      list.append(row);
    }
    const newChatRow = create("li");
    const addChat = create("button", "+ Новый чат", "folder-new-chat");
    addChat.id = "new-chat-" + folder.id;
    addChat.type = "button";
    addChat.addEventListener("click", () => newChat(folder.id));
    newChatRow.append(addChat);
    list.prepend(newChatRow);

    header.append(toggle);
    if (!systemFolders.has(folder.id)) {
      const menu = create("details", "", "folder-actions");
      const more = create("summary", "⋯", "icon-button folder-more");
      more.id = "folder-more-" + folder.id;
      more.setAttribute("aria-label", "Действия папки «" + folder.name + "»");
      const renameFolder = create("button", "Переименовать", "folder-rename");
      renameFolder.type = "button";
      renameFolder.setAttribute("aria-haspopup", "dialog");
      renameFolder.addEventListener("click", () => {
        menu.open = false;
        more.focus();
        editName({
          title: "Переименовать папку",
          name: folder.name,
          submit(name) {
            folder.name = name;
            void save("folders", folder);
            renderFolders();
            byId(more.id).focus();
          },
        });
      });

      menu.append(more, renameFolder);
      header.append(menu);
    }
    content.append(list);
    group.append(header, content);
    folderList.append(group);
  }
  return buttons;
}

function updateChatHeader() {
  byId("chat-title").textContent = currentChat?.name ?? "Новый чат";
  byId("chat-title").title = currentChat?.name ?? "";
  renameChat.hidden = !currentChat;
  byId("delete-chat").hidden = !currentChat;
  activeButton.hidden = !currentChat?.file;
  const fileName = currentChat?.fileName ?? currentChat?.name ?? "";
  byId("active-name").textContent = fileName;
  activeButton.title = fileName;
}

function greeting() {
  return connectedMode ? connectedPdfGreeting : offlinePdfGreeting;
}

function tabState(name, value) {
  const key = "workspace:" + workspaceContext + ":" + name;
  try {
    if (value === undefined) return sessionStorage.getItem(key);
    if (value) sessionStorage.setItem(key, value);
    else sessionStorage.removeItem(key);
  } catch { return null; }
}

function activate(chat) {
  tabState("active", chat?.id ?? "");
  currentChat = chat;
  if (chat) {
    category = chat.category;
    openFolders.add(category);
    if (!chat.messages) {
      chat.messages = [];
      if (chat.category === generalFolder && !chat.file) {
        chat.messages.push({ role: "assistant", text: generalGreeting });
      } else if (chat.file) {
        chat.messages.push({ role: "assistant", text: greeting() });
      }
    }
  }
  updateChatHeader();
  fileError.hidden = true;
  rulesFileNotice.textContent = "";
  rulesFileNotice.hidden = true;
  question.value = chat ? tabState("draft:" + chat.id) || "" : "";
  question.setCustomValidity("");
  renderChat();
  updateComposer();
  return renderFolders().get(chat?.id);
}

async function openChat(chat) {
  const sequence = ++openSequence;
  if (!loadedChats.has(chat)) {
    try {
      const loaded = deserialize(await api("/api/workspace?chat=" + encodeURIComponent(chat.id)));
      if (sequence !== openSequence) return;
      if (loaded.file && !loaded.policyProfile && !loaded.auditPreview) {
        try {
          await checkReadable(loaded.file, loaded.fileName);
        } catch (error) {
          if (error.status !== 400) throw error;
          unreadableFiles.set(loaded.file, error.message);
        }
        if (sequence !== openSequence) return;
      }
      Object.assign(chat, loaded);
      if (chat.fileName) applyPdfChatName(chat, chat.fileName);
      loadedChats.add(chat);
      savedAttachments.set(chat, { file: chat.file, rules: Object.entries(chat.rulesDocuments ?? {}) });
    } catch (error) {
      showStorageNotice(error.message);
      return;
    }
  }
  const row = activate(chat);
  if (!smallScreen.matches && !layout.classList.contains("sidebar-collapsed")) {
    row?.focus();
    return;
  }
  if (smallScreen.matches) setSidebar(false);
  const target = connectedMode && chat.category === generalFolder ? question : chat.file ? activeButton : dropzone;
  target.focus();
}

function renderScenarios(bubble, text) {
  const parts = text.split(/^(Страховые случаи|Нестраховые случаи)\r?\n/m);
  if (parts.length < 3) return;
  bubble.classList.add("scenario-bubble");
  bubble.replaceChildren();
  if (parts[0].trim()) bubble.append(create("p", parts[0].trim(), "scenario-summary"));
  for (let i = 1; i < parts.length; i += 2) {
    const title = parts[i];
    const style = title === "Страховые случаи" ? "covered" : "excluded";
    const [content, summary] = parts[i + 1].split(/\n\n(?=Удалось подтвердить)/);
    const section = create("section", "", "scenario-section scenario-" + style);
    section.append(create("h3", title));
    const examples = content.trim().split(/(?:^|\n)\d+\. +/).slice(1);
    if (examples.length) {
      const list = create("ol", "", "scenario-list");
      for (const example of examples) {
        const card = create("li", "", "scenario-card");
        const source = /\s*\[Источник (\d+)\]\s*$/.exec(example);
        card.append(create("p", source ? example.slice(0, source.index).trim() : example.trim()));
        if (source) card.append(create("span", "Источник " + source[1], "scenario-source-label"));
        list.append(card);
      }
      section.append(list);
    } else {
      section.append(create("p", content.trim(), "scenario-summary"));
    }
    bubble.append(section);
    if (summary) bubble.append(create("p", summary, "scenario-summary"));
  }
}

function renderClarification(pending, disabled) {
  const panel = byId("clarification");
  const draft = panel.dataset.chatId === String(currentChat?.id)
    && panel.querySelector("#clarification-prompt")?.textContent === pending?.question
    ? panel.querySelector("#clarification-answer")?.value : "";
  panel.hidden = !pending;
  panel.replaceChildren();
  if (!pending) return;
  panel.dataset.chatId = currentChat.id;
  const title = create("h2", "Уточняющий вопрос");
  title.id = "clarification-title";
  const prompt = create("p", pending.question);
  prompt.id = "clarification-prompt";
  prompt.setAttribute("role", "status");
  const answers = create("div", "", "clarification-answers");
  const form = create("form", "", "clarification-form");
  const input = create("textarea");
  input.id = "clarification-answer";
  input.rows = 2;
  input.maxLength = 4000;
  input.required = true;
  input.disabled = disabled;
  input.value = draft || "";
  input.placeholder = "Ваш ответ";
  input.setAttribute("aria-label", "Ответ на уточняющий вопрос");
  input.setAttribute("aria-describedby", "clarification-prompt");
  const send = create("button", "Отправить ответ");
  send.type = "submit";
  send.disabled = disabled;
  function submitAnswer(answer) {
    if (!answer.trim()) return;
    input.setCustomValidity("");
    void sendQuestion(answer);

  }
  form.append(input, send);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    submitAnswer(input.value);
  });
  input.addEventListener("input", () => input.setCustomValidity(""));
  const isYesNo = /^\S+ ли\s/iu.test(pending.question) && !/[,;]|\s(?:или|и)\s/iu.test(pending.question);
  for (const answer of isYesNo ? ["Да", "Нет", "Не знаю"] : ["Не знаю"]) {
    const button = create("button", answer);
    button.type = "button";
    button.disabled = disabled;
    button.addEventListener("click", () => submitAnswer(answer));
    answers.append(button);
  }
  panel.append(title, prompt, answers, form);
}

function scenarioHistory(chat, kind) {
  return chat.messages.filter(message => message.scenarioKind === kind &&
    message.scenarioRules === (chat.activeRulesId ?? null)).flatMap(message => message.scenarioExamples);
}

function repeatedQuestion(chat, text) {
  const last = chat.messages.at(-1);
  const previous = chat.messages.at(-2);
  if (last?.role === "assistant" && last.text?.startsWith("Недостаточно данных") && (text === "Какие есть исключения?" || text.endsWith("Приведи пять примеров."))) return false;
  if (chat.retryAnalysis || last?.role !== "assistant" || previous?.role !== "user" ||
      previous.text.trim().toLowerCase() !== text.trim().toLowerCase() ||
      (previous.rulesId ?? null) !== (chat.activeRulesId ?? null)) return false;
  messages.lastElementChild?.scrollIntoView({block: "nearest"});
  return true;
}

function requestScenarios(kind, more = false) {
  const chat = currentChat;
  if (!chat?.file || activeRequests.has(chat.id) || rulesUploads.has(chat.id) || deletingChats.has(chat.id)) return;
  const previous = scenarioHistory(chat, kind);
  const facts = kind === "excluded" ? "Что не покрывается? Приведи пять примеров." : "Что покрывается? Приведи пять примеров.";
  if (!more && repeatedQuestion(chat, facts)) return;
  chat.messages.push({role: "user", text: facts, rulesId: chat.activeRulesId});
  return requestAnalysis(chat, {mode: "scenario_set", facts, scenario_kind: kind, previous_scenarios: previous.slice(-100)});
}

function renderAnswer(bubble, message, text, chat) {
  const lines = text.split(/\n+/).map(line => line.trim()).filter(Boolean);
  const marker = message.exclusionSources ? /^-\s+/ : /^(?:[-•*]|\d+[.)])\s+/;
  if (lines.some(line => marker.test(line))) {
    bubble.replaceChildren();
    let list;
    let itemIndex = 0;
    let container = bubble;
    for (const line of lines) {
      if (marker.test(line)) {
        if (message.exclusionSources?.length > 5 && itemIndex === 5) {
          container = create("details", "", "answer-details");
          container.append(create("summary", "Ещё исключения · " + (message.exclusionSources.length - 5)));
          bubble.append(container);
          list = null;
        }
        if (!list) {
          list = create("ol");
          if (message.exclusionSources) list.start = itemIndex + 1;
          container.append(list);
        }
        const item = create("li", line.replace(marker, ""));
        const indices = message.exclusionSources?.[itemIndex++];
        if (indices?.length) {
          const sources = create("details", "", "answer-details");
          sources.append(create("summary", "Основание в PDF"),
            citationList(chat, indices.map(index => message.citations[index])));
          item.append(sources);
        }
        list.append(item);
      } else {
        list = null;
        container.append(create("p", line));
      }
    }
  } else if (text.length > 550 && !message.retryable) {
    const split = text.search(/(?<=.{100})(?:\n|(?<=[.!?])\s)/s);
    if (split < 0 || split > 480) return;
    const details = create("details", "", "answer-details");
    details.append(create("summary", "Подробнее"), create("p", text.slice(split).trim()));
    bubble.replaceChildren(create("p", text.slice(0, split)), details);
  }
}

let lastDisplayed;
function renderChat(fresh = false) {
  const chat = currentChat;
  const history = chat?.messages ?? [];
  const busy = activeRequests.has(chat?.id);
  const displayed = busy ? [...history, { role: "assistant", text: chat?.file ? "Проверяю условия полиса" : "Готовлю ответ" }] : history;
  const general = connectedMode && chat?.category === generalFolder && !chat.file;
  const fileProblem = unreadableFiles.get(chat?.file);
  const canSend = Boolean(connectedMode && !fileProblem && (chat?.file || general));
  const uploading = rulesUploads.has(chat?.id);
  const deleting = deletingChats.has(chat?.id);
  renameChat.disabled = deleting;
  byId("delete-chat").disabled = busy || uploading || deleting;
  activeButton.disabled = deleting;
  byId("welcome").hidden = Boolean(chat?.file || general);
  byId("conversation").hidden = !displayed.length;
  const scrollBefore = chatScroll.scrollTop;
  const changed = lastDisplayed !== displayed.at(-1);
  lastDisplayed = displayed.at(-1);
  messages.replaceChildren();
  for (const message of displayed) {
    const row = create("div", "", "message " + message.role);
    if (busy && message === displayed.at(-1)) row.classList.add("is-loading");
    if (message.role === "assistant") {
      const avatar = create("img", "", "assistant-avatar");
      avatar.src = "assets/brand.svg?v=3";
      avatar.alt = "Обломис";
      row.append(avatar);
    }
    const text = chat?.file && message === history[0] && message.role === "assistant" && previousGreetings.includes(message.text)
      ? greeting()
      : message.text;
    const bubble = create("div", text, "bubble");
    if (message.report) renderEventSummary(bubble, message, chat);
    else if (message.clarification) {
      const active = message === history.at(-1) && message.clarification === chat.pendingAnalysis?.question;
      if (!active) {
        bubble.classList.add("clarification-history");
        bubble.replaceChildren(create("strong", "Уточняющий вопрос"),
          ...[message.text, message.clarification].filter(Boolean).map(line => create("p", line)));
      }
    }
    else if (message.numberedSources) renderScenarios(bubble, text);
    else if (message.role === "assistant" && text) renderAnswer(bubble, message, text, chat);
    if (row.classList.contains("is-loading")) {
      bubble.setAttribute("role", "status");
      const dots = create("span", "", "thinking-dots");
      dots.setAttribute("aria-hidden", "true");
      for (let i = 0; i < 3; i++) dots.append(create("span"));
      bubble.append(dots);
    }
    if (!message.report && !message.exclusionSources?.length && connectedMode && message.citations?.length) {
      const sources = create("details", "", "answer-details");
      sources.append(create("summary", "Источники · " + message.citations.length),
        citationList(chat, message.citations, { numbered: message.numberedSources }));
      bubble.append(sources);
    }
    if (message.scenarioExamples?.length === 5 && message === history.at(-1) && !busy &&
        message.scenarioRules === (chat.activeRulesId ?? null)) {
      const more = create("button", "Показать ещё 5", "citation-source");
      more.type = "button";
      more.addEventListener("click", () => requestScenarios(message.scenarioKind, true));
      bubble.append(more);
    }
    if (fresh && message === history.at(-1)) bubble.classList.add("fresh-answer");
    row.append(bubble);
    messages.append(row);
  }

  byId("cancel-analysis").hidden = !busy;
  const pending = canSend ? chat.pendingAnalysis : null;
  const hasPolicy = Boolean(canSend && chat?.file);
  const actionsDisabled = busy || uploading || deleting;
  composer.hidden = !canSend || Boolean(pending);
  renderClarification(pending, actionsDisabled);
  suggestions.hidden = !hasPolicy || Boolean(pending) || actionsDisabled;
  analysisActions.hidden = !canSend;
  attachRules.hidden = general;
  byId("edit-privacy").hidden = !chat?.file;
  byId("edit-privacy").disabled = busy || uploading || deleting;
  localChatEntry.hidden = connectedMode;
  for (const id of ["check-gaps", "show-exclusions"]) {
    byId(id).hidden = !hasPolicy;
    byId(id).disabled = actionsDisabled;
  }
  const incidentsMenu = byId("simulate-incidents");
  const moreMenu = byId("composer-more");
  incidentsMenu.hidden = !hasPolicy;
  if (!hasPolicy || actionsDisabled) incidentsMenu.open = false;
  for (const button of incidentsMenu.querySelectorAll("button")) button.disabled = actionsDisabled;
  moreMenu.hidden = !hasPolicy && !chat?.pendingAnalysis && !chat?.retryAnalysis;
  if (moreMenu.hidden) moreMenu.open = false;
  attachRules.disabled = busy || uploading || deleting;
  attachRules.textContent = chat?.activeRulesId ? "Заменить PDF правил" : "Приложить PDF правил";
  retryAnalysis.hidden = !chat?.retryAnalysis || chat.needsRules;
  retryAnalysis.disabled = busy || uploading || deleting;
  newAnalysis.hidden = !(chat?.pendingAnalysis || chat?.retryAnalysis);
  newAnalysis.disabled = busy || uploading || deleting;
  sendButton.disabled = busy || uploading || deleting;
  const rulesList = byId("rules-documents");
  rulesList.replaceChildren();
  for (const [id, rules] of Object.entries(chat?.rulesDocuments ?? {})) {
    const button = create("button", "Правила: " + rules.name);
    button.type = "button";
    button.disabled = deleting;
    button.addEventListener("click", () => openDocument(chat, { document_kind: "rules", document_id: id }));
    rulesList.append(button);
  }
  rulesList.hidden = !rulesList.childElementCount;
  question.placeholder = general ? "Вопрос о страховании…" : "Вопрос или событие…";
  question.setAttribute("aria-label", question.placeholder);
  window.refreshProfile?.();
  const last = messages.lastElementChild;
  if (!last) chatScroll.scrollTop = 0;
  else if (!changed) chatScroll.scrollTop = scrollBefore;
  else {
    const top = last.getBoundingClientRect().top - chatScroll.getBoundingClientRect().top;
    chatScroll.scrollTop += top - 16;
  }
  privacyText.textContent = general ? "Сообщения отправляются в GigaChat. Не указывайте личные данные." : canSend
    ? "Для проверенных PDF замены применяются автоматически. Вопрос отправляется в GigaChat без повторного просмотра."
    : "Файлы сохраняются в вашем аккаунте на сервере.";
  if (fileProblem) privacyText.textContent = fileProblem + " Откройте файл в заголовке чата, чтобы удалить его и загрузить новый.";
  if (canSend) privacyText.textContent = "ИИ может ошибаться. Сверяйте ответы с документами. " + privacyText.textContent;
}

function encodePdf(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(",", 2)[1]);
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

function assistantReply(result, input) {
  if (!result.verdict) {
    if (result.question) {
      return { role: "assistant", text: result.message ?? "", clarification: result.question, citations: result.citations };
    }
    const heading = result.status === "insufficient_evidence" ? "Недостаточно данных\n" : "";
    return { role: "assistant", text: heading + result.message, citations: result.citations, numberedSources: result.numbered_sources, retryable: result.retryable === true };
  }
  const verdict = result.verdict;
  const heading = verdict.outcome === "payout" ? "Выплата" : "Отказ";
  const lines = [heading, verdict.reason];
  if (verdict.limit_rub != null) lines.push("Лимит: " + verdict.limit_rub.toLocaleString("ru-RU") + " ₽");
  if (verdict.deductible_rub != null) lines.push("Франшиза: " + verdict.deductible_rub.toLocaleString("ru-RU") + " ₽");
  return {
    role: "assistant", text: lines.join("\n"), citations: verdict.citations,
    report: {
      outcome: verdict.outcome, reason: verdict.reason, limit: verdict.limit_rub,
      deductible: verdict.deductible_rub, kind: verdict.deductible_kind,
      loss: verdict.loss_rub, incident: input.facts, clarifications: input.clarifications,
    },
  };
}

async function sendQuestion(text) {
  const chat = currentChat;
  const cleaned = text.trim();
  if (!cleaned || unreadableFiles.has(chat?.file) || activeRequests.has(chat?.id) || rulesUploads.has(chat?.id) || deletingChats.has(chat?.id) || !connectedMode || !chat || (!chat.file && chat.category !== generalFolder)) return;
  const pending = chat.pendingAnalysis;
  if (!pending && repeatedQuestion(chat, cleaned)) return;
  const input = pending ? {
    ...pending.input,
    clarifications: [...(pending.input.clarifications || []), { question: pending.question, answer: cleaned }],
  } : { facts: cleaned };
  const length = (input.clarifications || []).reduce(
    (total, turn) => total + Array.from(turn.question).length + Array.from(turn.answer).length,
    Array.from(input.facts).length,
  );
  if (length > 4000) {
    const field = byId("clarification-answer") ?? question;
    field.setCustomValidity("Описание и уточнения слишком длинные. Сократите ответ или начните новый случай.");
    field.reportValidity();
    return;
  }

  chat.messages.push({ role: "user", text: cleaned, rulesId: chat.activeRulesId });
  tabState("draft:" + chat.id, "");
  question.value = "";
  updateComposer();
  delete chat.pendingAnalysis;
  await requestAnalysis(chat, input);
}

const actionMenus = document.querySelectorAll(".composer-menu");
for (const menu of actionMenus) {
  menu.addEventListener("toggle", () => {
    if (menu.open) for (const other of actionMenus) if (other !== menu) other.open = false;
  });
}
document.addEventListener("click", event => {
  for (const menu of actionMenus) {
    if (!menu.contains(event.target) || event.target.closest("button")) menu.open = false;
  }
});
document.addEventListener("keydown", event => {
  if (event.key !== "Escape") return;
  for (const menu of actionMenus) {
    if (menu.open) {
      menu.open = false;
      menu.querySelector("summary").focus();
    }
  }
});

byId("simulate-incidents").addEventListener("click", (event) => {
  const button = event.target.closest("[data-scenario-kind]");
  if (!button || button.disabled) return;
  byId("simulate-incidents").open = false;
  void requestScenarios(button.dataset.scenarioKind);
});

async function policyPayload(chat, input) {
  const file = chat.file;
  const rules = chat.rulesDocuments?.[chat.activeRulesId];
  const payload = { ...input, mode: input.mode ?? "policy", chat_id: chat.id,
    filename: chat.fileName, pdf_base64: await encodePdf(file) };
  if (rules) payload.rules_document = { filename: rules.name, pdf_base64: await encodePdf(rules.file) };
  await saveQueue;
  if (chat.file !== file || rules !== chat.rulesDocuments?.[chat.activeRulesId] || chats.get(chat.id) !== chat) {
    throw Error("Документы изменились. Откройте полис заново.");
  }
  return payload;
}

byId("edit-privacy").addEventListener("click", async () => {
  const chat = currentChat;
  if (!chat?.file) return;
  const button = byId("edit-privacy");
  button.disabled = true;
  let message;
  try {
    const payload = await policyPayload(chat, {mode: "profile", edit_privacy: true});
    payload.privacy = await reviewPrivacy(payload, workspaceContext);
    await api("/api/privacy/save", payload);
    message = "Замены сохранены. Они применятся при следующем запросе.";
  } catch (error) {
    message = error.message;
  } finally {
    if (chat === currentChat) {
      rulesFileNotice.textContent = message;
      rulesFileNotice.hidden = false;
      renderChat();
    }
  }
});

async function requestAnalysis(chat, input) {
  const file = chat.file;
  const general = chat.category === generalFolder && !file;
  const history = chat.messages;
  const controller = new AbortController();
  activeRequests.set(chat.id, controller);
  chat.retryAnalysis = input;
  delete chat.needsRules;
  void save("policies", chat);
  renderChat();
  let result;
  try {
    let payload;
    if (general) {
      payload = {mode: "general", facts: input.facts, clarifications: input.clarifications};
    } else {
      payload = await policyPayload(chat, input);
    }
    const analyze = () => fetch("/api/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Workspace-Session": workspaceContext },
      body: JSON.stringify(payload),
      signal: AbortSignal.any([controller.signal, AbortSignal.timeout(input.mode === "scenario_set" ? 110000 : 80000)]),
    });
    const response = await analyze();
    result = await response.json();
    if (!general && response.status === 409 && result.review_required) {
      payload.privacy = await reviewPrivacy(payload, workspaceContext, controller.signal);
      result = await (await analyze()).json();
    }
    if (general && response.status === 400 && result.message?.startsWith("Выберите PDF")) {
      result = {
        status: "error",
        retryable: true,
        message: "Запущена старая версия сервера. Перезапустите сервер и нажмите «Повторить проверку». Для этого чата PDF не нужен.",
      };
    }
  } catch (error) {
    result = { status: "error", retryable: true, message: error.name === "Error" ? error.message : "Связь прервалась или сервер не успел ответить. Повторите проверку." };
  }
  if (controller.signal.aborted) {
    result = { status: "error", retryable: true, message: "Ожидание остановлено. Сервер может завершить обработку запроса." };
  }
  activeRequests.delete(chat.id);
  if (chat.file === file && chat.messages === history) {
    const eventInput = result.event_id ? { ...input, event_id: result.event_id } : input;
    delete chat.retryAnalysis;
    if (result.question) chat.pendingAnalysis = { input: eventInput, question: result.question };
    if (result.retryable || result.requires_rules) chat.retryAnalysis = eventInput;
    if (result.requires_rules) chat.needsRules = true;
    const reply = assistantReply(result, input);
    if (result.exclusion_sources?.length) reply.exclusionSources = result.exclusion_sources;
    if (input.scenario_kind && result.scenario_examples?.length) {
      reply.scenarioKind = input.scenario_kind;
      reply.scenarioRules = chat.activeRulesId ?? null;
      reply.scenarioExamples = result.scenario_examples;
    }
    history.push(reply);
    void save("policies", chat);
  }
  if (currentChat?.id === chat.id) renderChat(true);
}

function updateComposer() {
  question.style.height = "";
  if (question.scrollHeight > 40) question.style.height = Math.min(question.scrollHeight, 120) + "px";
}

suggestions.addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  byId("composer-more").open = false;
  question.value = button.textContent;
  question.setCustomValidity("");
  updateComposer();
  question.focus();
});

byId("show-exclusions").addEventListener("click", () => {
  const chat = currentChat;
  if (!chat?.file || activeRequests.has(chat.id) || rulesUploads.has(chat.id) || deletingChats.has(chat.id)) return;
  const facts = "Какие есть исключения?";
  if (repeatedQuestion(chat, facts)) return;
  chat.messages.push({ role: "user", text: facts, rulesId: chat.activeRulesId });
  void requestAnalysis(chat, { facts });
});

question.addEventListener("input", () => {
  if (currentChat) tabState("draft:" + currentChat.id, question.value);
  question.setCustomValidity("");
  updateComposer();
});
question.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    if (question.value.trim()) composer.requestSubmit();
  }
});
composer.addEventListener("submit", (event) => {
  event.preventDefault();
  void sendQuestion(question.value);
});
retryAnalysis.addEventListener("click", () => {
  const chat = currentChat;
  if (!chat?.retryAnalysis || chat.needsRules || activeRequests.has(chat.id) || rulesUploads.has(chat.id)) return;
  if (chat.messages.at(-1)?.retryable) chat.messages.pop();
  void requestAnalysis(chat, chat.retryAnalysis);
});
newAnalysis.addEventListener("click", () => {
  const chat = currentChat;
  if (!chat || activeRequests.has(chat.id) || rulesUploads.has(chat.id)) return;
  delete chat.pendingAnalysis;
  delete chat.retryAnalysis;
  delete chat.needsRules;
  question.setCustomValidity("");
  void save("policies", chat);
  renderChat();
  question.focus();
});

async function validatePdf(file) {
  if (!/\.pdf$/i.test(file.name)) return "Выберите файл в формате PDF.";
  if (file.size > 25 * 1024 * 1024) return "Файл больше 25 МБ. Выберите PDF меньшего размера.";
  try {
    const header = await file.slice(0, 1024).text();
    if (!header.includes("%PDF-")) return "Файл не похож на PDF. Выберите другой файл.";
  } catch {
    return "Не удалось прочитать файл. Попробуйте выбрать его снова.";
  }
  return "";
}

async function checkReadable(file, filename) {
  return api("/api/validate-pdf", {filename, pdf_base64: await encodePdf(file)});
}

async function prepareFile(file) {
  if (!file || categoryDialog.open) return;
  fileError.hidden = true;
  const target = currentChat;
  let error = await validatePdf(file);
  if (!error && connectedMode) {
    try {
      await checkReadable(file, file.name);
    } catch (reason) {
      error = reason.name === "Error" ? reason.message : "Не удалось проверить PDF. Попробуйте ещё раз.";
    }
  }
  if (target !== currentChat) return;
  if (error) {
    fileError.textContent = error;
    fileError.hidden = false;
    return;
  }
  if (categoryDialog.open) return;
  pendingFile = file;
  byId("pending-file").textContent = file.name;
  byId("policy-folder-field").hidden = Boolean(currentChat);
  folderOptions(policyCategory, currentChat?.category ?? category);
  categoryDialog.showModal();
}

dropzone.addEventListener("click", () => input.click());
input.addEventListener("change", () => {
  const [file] = input.files;
  input.value = "";
  void prepareFile(file);
});
for (const eventName of ["dragenter", "dragover"]) {
  dropzone.addEventListener(eventName, (event) => {
    event.preventDefault();
    dropzone.classList.add("dragging");
    event.dataTransfer.dropEffect = "copy";
  });
}
dropzone.addEventListener("dragleave", (event) => {
  if (!dropzone.contains(event.relatedTarget)) dropzone.classList.remove("dragging");
});
dropzone.addEventListener("drop", (event) => {
  event.preventDefault();
  dropzone.classList.remove("dragging");
  const files = event.dataTransfer.files;
  if (files.length > 1) {
    fileError.textContent = "Добавляйте по одному PDF.";
    fileError.hidden = false;
    return;
  }
  void prepareFile(files[0]);
});
for (const eventName of ["dragover", "drop"]) {
  window.addEventListener(eventName, (event) => {
    if (Array.from(event.dataTransfer.types).includes("Files")) event.preventDefault();
  });
}

byId("category-form").addEventListener("submit", (event) => {
  event.preventDefault();
  if (!pendingFile || !categoryDialog.open) return;
  if (deletingChats.has(currentChat?.id)) return;
  const chat = currentChat ?? { id: crypto.randomUUID(), category: policyCategory.value, autoName: true };
  applyPdfChatName(chat, pendingFile.name);
  const keepHistory = !chat.file && chat.messages?.length;
  chat.file = pendingFile.slice(0, pendingFile.size, "application/pdf");
  chat.fileName = pendingFile.name;
  delete chat.policyProfile;
  delete chat.auditPreview;
  delete chat.practice;
  delete chat.activeRulesId;
  delete chat.needsRules;
  if (!keepHistory) delete chat.messages;
  delete chat.pendingAnalysis;
  delete chat.retryAnalysis;
  chats.set(chat.id, chat);
  loadedChats.add(chat);
  ++openSequence;
  void save("policies", chat);
  categoryDialog.close();
  activate(chat);
  if (connectedMode) void startAudit(chat);
  (connectedMode ? question : activeButton).focus();
});
categoryDialog.addEventListener("close", () => { pendingFile = null; });

attachRules.addEventListener("click", () => rulesInput.click());
rulesInput.addEventListener("change", async () => {
  const [file] = rulesInput.files;
  rulesInput.value = "";
  const chat = currentChat;
  if (!file || !chat?.file || activeRequests.has(chat.id) || rulesUploads.has(chat.id)) return;
  rulesUploads.add(chat.id);
  renderChat();
  let notice = "";
  try {
    notice = await validatePdf(file);
    if (!notice) {
      const digest = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
      const id = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("");
      chat.rulesDocuments ??= {};
      if (!chat.rulesDocuments[id] && Object.keys(chat.rulesDocuments).length >= 3) {
        notice = "Удалите один из сохранённых файлов правил перед загрузкой.";
        return;
      }
      chat.rulesDocuments[id] = { name: file.name, file: file.slice(0, file.size, "application/pdf") };
      delete chat.policyProfile;
      delete chat.auditPreview;
      chat.activeRulesId = id;
      delete chat.needsRules;
      void save("policies", chat);
      notice = "Приложены правила: " + file.name;
      void startAudit(chat);
    }
  } catch {
    notice = "Не удалось приложить файл правил. Выберите PDF снова.";
  } finally {
    rulesUploads.delete(chat.id);
    if (currentChat?.id === chat.id) {
      rulesFileNotice.textContent = notice;
      rulesFileNotice.hidden = !notice;
      renderChat();
    }
  }
});

function showProfile(name) {
  byId("account-name").textContent = name;
  byId("avatar").textContent = Array.from(name)[0].toLocaleUpperCase("ru");
  accountButton.setAttribute("aria-label", name + " — меню аккаунта");
}

function setAccountMenu(open) {
  if (accountMenu.hidden === !open) return;
  accountMenu.hidden = !open;
  accountButton.setAttribute("aria-expanded", String(open));
}

function openAccountDialog(dialog) {
  accountButton.focus();
  setAccountMenu(false);
  dialog.showModal();
}

accountButton.addEventListener("click", () => setAccountMenu(accountMenu.hidden));
accountControl.addEventListener("keydown", event => {
  if (event.key !== "Escape" || accountMenu.hidden) return;
  event.stopPropagation();
  accountButton.focus();
  setAccountMenu(false);
});
accountControl.addEventListener("focusout", event => {
  if (event.relatedTarget && !accountControl.contains(event.relatedTarget)) setAccountMenu(false);
});
document.addEventListener("pointerdown", event => {
  if (!accountControl.contains(event.target)) setAccountMenu(false);
});

byId("open-account").addEventListener("click", () => openAccountDialog(accountDialog));
byId("logout").addEventListener("click", async () => {
  await saveQueue;
  try {
    await api("/api/logout", {});
    for (const id of chats.keys()) tabState("draft:" + id, "");
    tabState("active", "");
    notifySessionChange();
    location.reload();
  } catch (error) { showStorageNotice(error.message); }
});
byId("auth-dialog").addEventListener("cancel", event => event.preventDefault());
let registering = false;
byId("auth-switch").addEventListener("click", () => {
  registering = !registering;
  byId("auth-title").textContent = registering ? "Регистрация" : "Вход";
  byId("auth-submit").textContent = registering ? "Создать аккаунт" : "Войти";
  byId("auth-switch").textContent = registering ? "Уже есть аккаунт? Войти" : "Нет аккаунта? Зарегистрироваться";
  byId("auth-password").autocomplete = registering ? "new-password" : "current-password";
  byId("auth-error").textContent = "";
});
byId("auth-form").addEventListener("submit", async event => {
  event.preventDefault();
  const button = byId("auth-submit");
  button.disabled = true;
  try {
    await api(registering ? "/api/register" : "/api/login", { login: byId("auth-login").value, password: byId("auth-password").value });
    notifySessionChange();
    location.reload();
  } catch (error) { byId("auth-error").textContent = error.message; }
  finally { button.disabled = false; }
});

function openDocument(chat, source = {}, quote = "") {
  let remote;
  if (source.pdf_url) {
    try {
      remote = new URL(source.pdf_url, location.origin);
    } catch {
      return;
    }
    const localRules = remote.origin === location.origin && /^\/api\/verified-rules\/[a-f0-9]{64}\.pdf$/.test(remote.pathname);
    const publicRules = remote.pathname.endsWith(".pdf") && (remote.origin === "https://raw.githubusercontent.com" ||
      (remote.origin === "https://aslife.ru" && remote.pathname.startsWith("/api/media/disclosure/documents/")));
    if ((!localRules && !publicRules) || remote.username || remote.password) return;
  }
  const rules = source.document_kind === "rules" ? chat.rulesDocuments?.[source.document_id] : null;
  const file = source.document_kind === "rules" ? rules?.file : chat.file;
  if (!remote && (!file || file.type !== "application/pdf")) return;
  const filename = source.source_file ?? source.name ?? rules?.name ?? chat.fileName ?? chat.name;
  const hasPage = Number.isInteger(source.page) && source.page > 0;
  if (!remote) previewUrl = URL.createObjectURL(file);
  const target = new URL(remote?.href ?? previewUrl);
  if (hasPage) target.hash = "page=" + source.page;
  // CSP allows only local blob previews. Other sources still have a page link and excerpt.
  const view = remote ? null : create("iframe");
  if (view) {
    view.src = target.href;
    view.title = "Предпросмотр PDF";
    view.referrerPolicy = "no-referrer";
  }
  const actions = create("div", "", "document-actions");
  const open = create("a", hasPage ? "Открыть страницу в новой вкладке" : "Открыть PDF в новой вкладке");
  open.href = target.href;
  open.target = "_blank";
  open.rel = "noopener noreferrer";
  actions.append(open);
  if (!remote) {
    const download = create("a", "Скачать PDF");
    download.href = previewUrl;
    download.download = filename;
    actions.append(download);
  }
  byId("document-title").textContent = filename;
  documentPreview.replaceChildren(actions);
  if (view) documentPreview.append(view);
  documentDialog.showModal();
  documentDialog.scrollTop = 0;
  if (quote) showCitationText(actions, view, remote ? null : file, filename, source, quote);
  if (remote || quote) return;
  const remove = create("button", "Удалить PDF из чата", "dialog-submit");
  remove.type = "button";
  remove.disabled = activeRequests.has(chat.id) || rulesUploads.has(chat.id);
  remove.addEventListener("click", () => {
    if (activeRequests.has(chat.id) || rulesUploads.has(chat.id)) return;
    if (!window.confirm(`Удалить «${filename}» из чата? Переписка сохранится.`)) return;
    if (byId("policy-profile")?.open) byId("policy-profile").close();
    delete chat.policyProfile;
    delete chat.auditPreview;
    if (rules) {
      delete chat.rulesDocuments[source.document_id];
      if (chat.activeRulesId === source.document_id) delete chat.activeRulesId;
    } else {
      delete chat.file;
      delete chat.fileName;
    }
    for (const message of chat.messages ?? []) {
      if (!message.citations) continue;
      delete message.exclusionSources;
      message.citations = message.citations.filter(({ source: citation }) => rules
        ? citation.document_kind !== "rules" || citation.document_id !== source.document_id
        : citation.document_kind === "rules");
    }
    delete chat.pendingAnalysis;
    delete chat.retryAnalysis;
    delete chat.needsRules;
    void save("policies", chat);
    documentDialog.close();
    if (chat.file && connectedMode) void startAudit(chat);
    if (currentChat?.id === chat.id) {
      rulesFileNotice.hidden = true;
      updateChatHeader();
      renderChat();
      renderFolders();
      (chat.file ? activeButton : chat.category === generalFolder && connectedMode ? question : dropzone).focus();
    }
  });
  actions.append(remove);
}

activeButton.addEventListener("click", () => {
  if (currentChat) openDocument(currentChat);
});
documentDialog.addEventListener("close", () => {
  documentPreview.replaceChildren();
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  previewUrl = null;
});
for (const button of document.querySelectorAll(".dialog-close")) {
  button.addEventListener("click", () => {
    const dialog = button.closest("dialog");
    dialog.close();
  });
}

showProfile("Гость");
activate(null);
workspaceReady = restoreWorkspace();

// Safari can resize only the visual viewport when the on-screen keyboard opens.
if (window.visualViewport) {
  const updateChatViewport = () => {
    const viewport = window.visualViewport;
    const keyboardOpen = document.activeElement === question && viewport.scale === 1
      && window.innerHeight - viewport.height > 100;
    layout.classList.toggle("keyboard-open", keyboardOpen);
    layout.style.setProperty("--chat-viewport-height", keyboardOpen ? viewport.height + "px" : "");
  };
  window.visualViewport.addEventListener("resize", updateChatViewport);
  question.addEventListener("focus", updateChatViewport);
  question.addEventListener("blur", updateChatViewport);
}
