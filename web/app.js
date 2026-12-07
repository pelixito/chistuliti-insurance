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
const chatFolder = byId("chat-folder");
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
const analysisActions = byId("analysis-actions");
const attachRules = byId("attach-policy-rules");
const riskReportButton = byId("run-risk-report");
const riskReportDialog = byId("risk-report-dialog");
const riskReportStatus = byId("risk-report-status");
const riskReportContent = byId("risk-report-content");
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

const folders = new Map([
  ["КАСКО", { id: "КАСКО", name: "КАСКО", icon: "car" }],
  ["ОСАГО", { id: "ОСАГО", name: "ОСАГО", icon: "shield" }],
  ["ДМС", { id: "ДМС", name: "ДМС", icon: "heart" }],
]);
const connectedMode = location.protocol !== "file:";
const activeRequests = new Set();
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
const openFolders = new Set(["КАСКО"]);
const pendingFolders = new Set();
const pendingChats = new Set();
let currentChat = null;
let category = "КАСКО";
let saveName;
let pendingFile = null;
let previewUrl = null;
let riskReportRequest;
let dbPromise;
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

function openDatabase() {
  if (!dbPromise) {
    dbPromise = new Promise((resolve, reject) => {
      const request = indexedDB.open("insurance-chat", 2);
      request.onupgradeneeded = ({ oldVersion }) => {
        if (oldVersion < 1) request.result.createObjectStore("policies", { keyPath: "id" });
        request.result.createObjectStore("folders", { keyPath: "id" });
      };
      request.onsuccess = () => {
        const db = request.result;
        db.onversionchange = () => db.close();
        resolve(db);
      };
      request.onerror = () => reject(request.error);
    });
  }
  return dbPromise;
}

function showStorageNotice() {
  storageNotice.textContent = "Браузер не смог сохранить изменения. Они доступны на этой странице до её закрытия.";
  storageNotice.hidden = false;
}

async function restoreWorkspace() {
  const slowStorage = setTimeout(() => {
    storageNotice.textContent = "Ждём доступа к локальному хранилищу. Папки и чаты уже можно открывать и создавать.";
    storageNotice.hidden = false;
  }, 4000);
  try {
    const db = await openDatabase();
    const transaction = db.transaction(["policies", "folders"]);
    const load = (storeName) => new Promise((resolve, reject) => {
      const request = transaction.objectStore(storeName).getAll();
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    const [savedFolders, savedChats] = await Promise.all([load("folders"), load("policies")]);
    storageNotice.hidden = true;
    for (const folder of savedFolders) {
      if (!pendingFolders.has(folder.id)) folders.set(folder.id, folder);
    }
    for (const chat of savedChats) {
      if (chat.id === "demo" || pendingChats.has(chat.id)) continue;
      if (chat.file) chat.fileName ??= chat.name;
      if (!chat.file && chat.practice) delete chat.messages;
      chats.set(chat.id, chat);
      if (currentChat?.id === chat.id) {
        chat.messages ??= currentChat.messages;
        currentChat = chat;
      }
    }
    if (savedFolders.length || savedChats.length) {
      const focusedId = document.activeElement?.id;
      const chatWasFocused = document.activeElement?.getAttribute("aria-current") === "true";
      const buttons = renderFolders();
      const focused = chatWasFocused ? buttons.get(currentChat?.id) : byId(focusedId);
      if (focused && document.activeElement === document.body) focused.focus();
      updateChatHeader();
      renderChat();
    }
  } catch {
    showStorageNotice();
  } finally {
    clearTimeout(slowStorage);
    pendingFolders.clear();
    pendingChats.clear();
  }
}

async function save(storeName, entry) {
  try {
    const pending = storeName === "folders" ? pendingFolders : pendingChats;
    pending.add(entry.id);
    await workspaceReady;
    pending.delete(entry.id);
    const db = await openDatabase();
    await new Promise((resolve, reject) => {
      const transaction = db.transaction(storeName, "readwrite");
      transaction.oncomplete = resolve;
      transaction.onabort = () => reject(transaction.error);
      transaction.objectStore(storeName).put(entry);
    });
  } catch {
    showStorageNotice();
  }
}

function setSidebar(open, moveFocus = false) {
  const mobile = smallScreen.matches;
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
smallScreen.addEventListener("change", () => setSidebar(!smallScreen.matches));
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

function editName({ title, name = "", folderId, submit, action = "Сохранить" }) {
  byId("name-title").textContent = title;
  byId("save-name").textContent = action;
  itemName.value = name;
  itemName.setCustomValidity("");
  byId("chat-folder-field").hidden = !folderId;
  if (folderId) folderOptions(chatFolder, folderId);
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
  saveName(name, chatFolder.value);
});

function newChat(folderId) {
  editName({
    title: "Новый чат",
    name: "Новый чат",
    folderId,
    action: "Создать чат",
    submit(name, selected) {
      const chat = { id: crypto.randomUUID(), name, category: selected };
      chats.set(chat.id, chat);
      void save("policies", chat);
      openChat(chat);
    },
  });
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
byId("new-chat").addEventListener("click", () => newChat(category));
renameChat.addEventListener("click", () => {
  const chat = currentChat;
  editName({
    title: "Переименовать чат",
    name: chat.name,
    submit(name) {
      chat.name = name;
      void save("policies", chat);
      updateChatHeader();
      renderFolders();
    },
  });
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
      button.append(icon(chat.file ? "file" : "question-icon"), create("span", chat.name));
      if (currentChat?.id === chat.id) button.setAttribute("aria-current", "true");
      button.addEventListener("click", () => openChat(chat));
      buttons.set(chat.id, button);
      row.append(button);
      list.append(row);
    }
    if (!list.children.length) list.append(create("li", "Пока нет чатов", "empty"));

    const renameFolder = create("button", "", "icon-button folder-rename");
    renameFolder.id = "folder-rename-" + folder.id;
    renameFolder.type = "button";
    renameFolder.title = "Переименовать папку";
    renameFolder.setAttribute("aria-label", "Переименовать папку «" + folder.name + "»");
    renameFolder.setAttribute("aria-haspopup", "dialog");
    renameFolder.append(icon("edit"));
    renameFolder.addEventListener("click", () => {
      editName({
        title: "Переименовать папку",
        name: folder.name,
        submit(name) {
          folder.name = name;
          void save("folders", folder);
          renderFolders();
          byId(renameFolder.id).focus();
        },
      });
    });

    header.append(toggle, renameFolder);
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
  activeButton.hidden = !currentChat?.file;
  const fileName = currentChat?.fileName ?? currentChat?.name ?? "";
  byId("active-name").textContent = fileName;
  activeButton.title = fileName;
}

function greeting() {
  return connectedMode ? connectedPdfGreeting : offlinePdfGreeting;
}

function activate(chat) {
  currentChat = chat;
  if (chat) {
    category = chat.category;
    openFolders.add(category);
    if (!chat.messages) {
      chat.messages = [];
      if (chat.file) {
        chat.messages.push({ role: "assistant", text: greeting() });
      }
    }
  }
  updateChatHeader();
  fileError.hidden = true;
  rulesFileNotice.textContent = "";
  rulesFileNotice.hidden = true;
  question.value = "";
  question.setCustomValidity("");
  renderChat();
  updateComposer();
  return renderFolders().get(chat?.id);
}

function openChat(chat) {
  const row = activate(chat);
  if (!smallScreen.matches && !layout.classList.contains("sidebar-collapsed")) {
    row?.focus();
    return;
  }
  if (smallScreen.matches) setSidebar(false);
  const target = chat.file ? activeButton : dropzone;
  target.focus();
}

function activeCase(chat) {
  return chat?.caseAnalysis ?? chat?.pendingAnalysis;
}

function renderChat() {
  const chat = currentChat;
  const history = chat?.messages ?? [];
  const busy = activeRequests.has(chat?.id);
  const displayed = busy ? [...history, { role: "assistant", text: "Проверяю условия полиса…" }] : history;
  const canSend = Boolean(connectedMode && chat?.file);
  const uploading = rulesUploads.has(chat?.id);
  byId("welcome").hidden = Boolean(chat?.file);
  byId("conversation").hidden = !displayed.length;
  messages.replaceChildren();
  for (const message of displayed) {
    const row = create("div", "", "message " + message.role);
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
    if (connectedMode && message.citations?.length) {
      bubble.append(citationList(chat, message.citations));
    }
    row.append(bubble);
    messages.append(row);
  }
  chatScroll.scrollTop = displayed.length ? chatScroll.scrollHeight : 0;
  composer.hidden = !canSend;
  analysisActions.hidden = !canSend;
  localChatEntry.hidden = connectedMode;
  attachRules.disabled = busy || uploading;
  riskReportButton.hidden = ["ОСАГО", "ДМС"].includes(chat?.category);
  riskReportButton.disabled = uploading;
  attachRules.textContent = chat?.activeRulesId ? "Заменить PDF правил" : "Приложить PDF правил";
  retryAnalysis.hidden = !chat?.retryAnalysis || chat.needsRules;
  retryAnalysis.disabled = busy || uploading;
  newAnalysis.hidden = !(activeCase(chat) || chat?.retryAnalysis);
  newAnalysis.disabled = busy || uploading;
  sendButton.disabled = busy || uploading;
  question.placeholder = activeCase(chat)?.question ? "Ответьте на уточнение или задайте другой вопрос…"
    : "Задайте вопрос о договоре или опишите событие…";
  question.setAttribute("aria-label", question.placeholder);
  privacyText.textContent = canSend
    ? "Описание события, уточнения и выбранные фрагменты PDF отправляются в GigaChat. Используйте учебные или обезличенные данные."
    : "Файлы хранятся в браузере.";
}

function encodePdf(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(",", 2)[1]);
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

function citationList(chat, citations) {
  const list = create("ul", "", "citation-list");
  for (const { source, quote } of citations) {
    const label = [source.source_file, "стр. " + source.page];
    if (source.clause_number) label.push("п. " + source.clause_number);
    const button = create("button", label.join(", "), "citation-source");
    button.type = "button";
    button.addEventListener("click", () => openDocument(chat, source));
    const item = create("li");
    item.append(button, create("blockquote", quote));
    list.append(item);
  }
  return list;
}

function renderRiskReport(chat, report) {
  const heading = report.document.filename + " · страниц: " + report.document.page_count;
  riskReportContent.append(create("p", heading));
  if (report.rules_origin) {
    const note = report.rules_origin === "registry" ? "Правила подобраны по ссылке из полиса."
      : "Приложенные правила совпадают со ссылкой из полиса.";
    riskReportContent.append(create("p", note));
  }
  if (report.missing_source) riskReportContent.append(create("p", report.missing_source));
  for (const { title, finding, clarification } of report.topics) {
    const section = create("section", "", "risk-report-topic");
    section.append(create("h3", title));
    if (finding) {
      const restriction = create("p");
      restriction.append(create("strong", "Подтверждённое ограничение. "), finding.restriction);
      const consequence = create("p");
      consequence.append(create("strong", "Практическое последствие. "), finding.consequence);
      section.append(restriction, consequence);
      const level = { high: "высокий", medium: "средний", low: "низкий" }[finding.severity];
      if (level) {
        const severity = create("p");
        severity.append(create("strong", "Уровень последствий. "), level);
        section.append(severity);
      }
      section.append(citationList(chat, finding.citations));
    } else {
      section.append(create("p", "Подтверждённое ограничение не найдено в проверенных фрагментах."));
    }
    if (clarification) {
      const question = create("p");
      question.append(create("strong", "Что уточнить. "), clarification);
      section.append(question);
    }
    riskReportContent.append(section);
  }
}

riskReportButton.addEventListener("click", async () => {
  const chat = currentChat;
  if (!connectedMode || !chat?.file || rulesUploads.has(chat.id)) return;
  riskReportRequest?.abort();
  const controller = new AbortController();
  riskReportRequest = controller;
  riskReportContent.replaceChildren();
  riskReportStatus.textContent = "Проверяю условия полиса…";
  riskReportDialog.showModal();

  try {
    const payload = { filename: chat.fileName, pdf_base64: await encodePdf(chat.file) };
    const rules = chat.rulesDocuments?.[chat.activeRulesId];
    if (rules) {
      payload.rules_document = { filename: rules.name, pdf_base64: await encodePdf(rules.file) };
    }
    const response = await fetch("/api/risk-report", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal: AbortSignal.any([controller.signal, AbortSignal.timeout(60000)]),
    });
    const report = await response.json();
    if (controller.signal.aborted || !riskReportDialog.open) return;
    if (response.ok && report.status === "completed") {
      const confirmed = report.topics.filter(topic => topic.finding).length;
      riskReportStatus.textContent = "Тем с подтверждёнными ограничениями: " + confirmed + " из " + report.topics.length;
      renderRiskReport(chat, report);
    } else {
      riskReportStatus.textContent = report.message || "Не удалось подготовить отчёт. Попробуйте ещё раз.";
    }
  } catch {
    if (!controller.signal.aborted && riskReportDialog.open) {
      riskReportStatus.textContent = "Не удалось получить отчёт. Проверьте соединение и попробуйте ещё раз.";
    }
  }
});

riskReportDialog.addEventListener("close", () => {
  if (!riskReportDialog.open) riskReportRequest?.abort();
});

function assistantReply(result) {
  const rulesNote = result.rules_origin === "registry" ? "\nПравила подобраны по ссылке из договора." : "";
  if (!result.verdict) {
    if (result.question) {
      return { role: "assistant", text: [result.message, result.question].filter(Boolean).join("\n") };
    }
    const heading = result.status === "insufficient_evidence" ? "Недостаточно данных\n" : "";
    return { role: "assistant", text: heading + result.message + rulesNote, citations: result.citations, retryable: result.retryable === true };
  }
  const verdict = result.verdict;
  const heading = verdict.outcome === "payout" ? "Выплата" : "Отказ";
  const lines = [heading, verdict.reason];
  if (verdict.limit_rub != null) lines.push("Лимит: " + verdict.limit_rub.toLocaleString("ru-RU") + " ₽");
  if (verdict.deductible_rub != null) lines.push("Франшиза: " + verdict.deductible_rub.toLocaleString("ru-RU") + " ₽");
  return { role: "assistant", text: lines.join("\n") + rulesNote, citations: verdict.citations };
}

async function sendQuestion(text) {
  const chat = currentChat;
  const cleaned = text.trim();
  if (!cleaned || activeRequests.has(chat?.id) || rulesUploads.has(chat?.id) || !connectedMode || !chat?.file) return;
  const currentCase = activeCase(chat);
  const input = currentCase ? { ...currentCase.input, message: cleaned, pending_question: currentCase.question }
    : { facts: cleaned };

  chat.messages.push({ role: "user", text: cleaned });
  question.value = "";
  updateComposer();
  await requestAnalysis(chat, input);
}

async function requestAnalysis(chat, input) {
  const file = chat.file;
  const history = chat.messages;
  activeRequests.add(chat.id);
  chat.retryAnalysis = input;
  delete chat.needsRules;
  void save("policies", chat);
  renderChat();
  let result;
  try {
    const payload = { ...input, filename: chat.fileName, pdf_base64: await encodePdf(file) };
    const rules = chat.rulesDocuments?.[chat.activeRulesId];
    if (rules) {
      payload.rules_document = { filename: rules.name, pdf_base64: await encodePdf(rules.file) };
    }
    const response = await fetch("/api/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal: AbortSignal.timeout(45000),
    });
    result = await response.json();
  } catch {
    result = { status: "error", retryable: true, message: "Связь прервалась или сервер не успел ответить. Повторите проверку." };
  }
  activeRequests.delete(chat.id);
  if (chat.file === file && chat.messages === history) {
    delete chat.retryAnalysis;
    if (Object.hasOwn(result, "case_state")) {
      delete chat.pendingAnalysis;
      if (result.case_state) chat.caseAnalysis = result.case_state;
      else delete chat.caseAnalysis;
    }
    if (result.retryable || result.requires_rules) chat.retryAnalysis = result.case_state?.input ?? input;
    if (result.requires_rules) chat.needsRules = true;
    history.push(assistantReply(result));
    void save("policies", chat);
  }
  if (currentChat?.id === chat.id) renderChat();
}

function updateComposer() {
  question.style.height = "";
  if (question.scrollHeight > 40) question.style.height = Math.min(question.scrollHeight, 120) + "px";
}

question.addEventListener("input", () => {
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
  delete chat.caseAnalysis;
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

async function prepareFile(file) {
  if (!file || categoryDialog.open) return;
  fileError.hidden = true;
  const error = await validatePdf(file);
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
  const chat = currentChat ?? { id: crypto.randomUUID(), category: policyCategory.value, name: pendingFile.name };
  chat.file = pendingFile.slice(0, pendingFile.size, "application/pdf");
  chat.fileName = pendingFile.name;
  delete chat.practice;
  delete chat.messages;
  delete chat.caseAnalysis;
  delete chat.pendingAnalysis;
  delete chat.retryAnalysis;
  chats.set(chat.id, chat);
  void save("policies", chat);
  categoryDialog.close();
  activate(chat);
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
      chat.rulesDocuments[id] = { name: file.name, file: file.slice(0, file.size, "application/pdf") };
      chat.activeRulesId = id;
      delete chat.needsRules;
      void save("policies", chat);
      notice = "Приложены правила: " + file.name;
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

function profileName() {
  try {
    return localStorage.getItem("insurance-chat-profile") || "Гость";
  } catch {
    return byId("account-name").textContent;
  }
}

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

byId("open-account").addEventListener("click", () => {
  const name = profileName();
  byId("profile-name").value = name === "Гость" ? "" : name;
  openAccountDialog(accountDialog);
});
byId("open-settings").addEventListener("click", () => openAccountDialog(byId("settings-dialog")));
byId("account-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const name = byId("profile-name").value.trim() || "Гость";
  try {
    localStorage.setItem("insurance-chat-profile", name);
  } catch {
    // The current session still reflects the name.
  }
  showProfile(name);
  accountDialog.close();
});

function openDocument(chat, source = {}) {
  const rules = source.document_kind === "rules" ? chat.rulesDocuments?.[source.document_id] : null;
  const file = source.document_kind === "rules" ? rules?.file : chat.file;
  if (!file) {
    if (source.document_kind === "rules" && source.pdf_url) {
      const url = new URL(source.pdf_url, location.href);
      if (url.protocol === "https:" || url.protocol === "http:") {
        if (Number.isInteger(source.page)) url.hash = "page=" + source.page;
        window.open(url.href, "_blank", "noopener,noreferrer");
      }
    }
    return;
  }
  const filename = source.source_file ?? rules?.name ?? chat.fileName ?? chat.name;
  previewUrl = URL.createObjectURL(file);
  const view = create("iframe");
  view.src = Number.isInteger(source.page) ? previewUrl + "#page=" + source.page : previewUrl;
  view.title = "Предпросмотр PDF";
  const download = create("a", "Скачать PDF");
  download.href = previewUrl;
  download.download = filename;
  byId("document-title").textContent = filename;
  documentPreview.replaceChildren(view, download);
  documentDialog.showModal();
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

showProfile(profileName());
activate(null);
workspaceReady = restoreWorkspace();
