const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { test } = require("node:test");
const vm = require("node:vm");

const app = readFileSync("web/app.js", "utf8");
const workspace = readFileSync("web/workspace.html", "utf8");
const home = readFileSync("web/index.html", "utf8");

test("the header opens folders and both pages omit contract editor links", () => {
  assert.match(workspace, /id="open-sidebar"[^\n]*<span>Папки<\/span>/);
  assert.doesNotMatch(workspace, /id="new-chat"|id="chat-folder"/);
  assert.doesNotMatch(workspace + home, /href="contracts\.html"/);
});

test("creating a chat uses the selected folder and opens it directly", () => {
  const chats = new Map();
  const calls = [];
  const context = {
    chats,
    loadedChats: new WeakSet(),
    crypto: { randomUUID: () => "chat-id" },
    save: (kind, chat) => calls.push([kind, chat]),
    openChat: (chat) => calls.push(["open", chat]),
  };
  vm.runInNewContext(app.slice(app.indexOf("function newChat("), app.indexOf('byId("add-folder").addEventListener')) + 'newChat("folder-id");', context);
  const chat = chats.get("chat-id");
  assert.equal(chat.name, "Новый чат");
  assert.equal(chat.category, "folder-id");
  assert.equal(context.loadedChats.has(chat), true);
  assert.deepEqual(calls, [["policies", chat], ["open", chat]]);
});

test("PDF upload updates automatic names and preserves manual names", () => {
  const context = {};
  const helper = app.match(/function applyPdfChatName\(chat, fileName\) \{[\s\S]*?\n\}/);
  assert.ok(helper);
  vm.runInNewContext(helper[0], context);
  const automatic = { name: "Новый чат" };
  context.applyPdfChatName(automatic, "Полис.pdf");
  assert.equal(automatic.name, "Полис.pdf");
  context.applyPdfChatName(automatic, "Другой.pdf");
  assert.equal(automatic.name, "Другой.pdf");
  for (const chat of [{ name: "Моя машина" }, { name: "Новый чат", autoName: false }]) {
    const original = chat.name;
    context.applyPdfChatName(chat, "Полис.pdf");
    assert.equal(chat.name, original);
  }
});
