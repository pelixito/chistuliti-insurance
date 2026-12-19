const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const readWeb = (name) => readFileSync(join(__dirname, "..", "web", name), "utf8");
const html = readWeb("workspace.html");
const source = readWeb("app.js");

test("policy actions are visible outside the collapsed extra actions", () => {
  const footer = html.match(/<footer class="chat-footer">[\s\S]*?<\/footer>/)[0];
  assert.match(footer, /id="check-gaps"[^>]*>Проверить пробелы/);
  assert.match(footer, /id="show-exclusions"[^>]*>Исключения/);
  assert.match(footer, /id="simulate-incidents"[\s\S]*?Происшествия ▾[\s\S]*?data-scenario-kind="excluded">Что не покрывается · 5[\s\S]*?data-scenario-kind="covered">Что покрывается · 5/);
  assert.match(footer, /Ещё ▾[\s\S]*?id="attach-policy-rules"[\s\S]*?id="question-suggestions"[\s\S]*?<\/details>/);
});

test("incident menu dispatches the selected scenario kind and closes", async () => {
  const handler = source.match(/byId\("simulate-incidents"\)\.addEventListener\("click", [\s\S]*?^\}\);/m)[0];
  let click;
  const menu = { open: true, addEventListener: (_, listener) => { click = listener; } };
  const calls = [];
  vm.runInNewContext(handler, { byId: () => menu, requestScenarios: (kind) => calls.push(kind) });
  for (const kind of ["excluded", "covered"]) {
    click({ target: { closest: () => ({ dataset: { scenarioKind: kind } }) } });
    assert.equal(menu.open, false);
  }
  assert.deepEqual(calls, ["excluded", "covered"]);
});

test("the clarification form submits its own answer through the existing context handler", () => {
  const render = source.match(/function renderClarification\([\s\S]*?^\}/m)[0];
  assert.match(render, /create\("form"/);
  assert.match(render, /create\("textarea"/);
  assert.match(render, /type = "submit"/);
  assert.match(render, /addEventListener\("submit",[\s\S]*?submitAnswer\(input\.value\)/);
  assert.match(render, /sendQuestion\(answer\)/);
});

test("the exclusions shortcut sends a policy question and keeps the pending event", () => {
  const handler = source.match(/byId\("show-exclusions"\)\.addEventListener\("click", [\s\S]*?^\}\);/m)[0];
  const pendingAnalysis = { input: { facts: "Случилось ДТП" }, question: "Сколько машин участвовало?" };
  const chat = { id: 1, file: {}, messages: [], pendingAnalysis };
  let click;
  const requests = [];
  const repeat = source.slice(source.indexOf("function repeatedQuestion"), source.indexOf("function requestScenarios"));
  vm.runInNewContext(repeat + handler, {
    messages: {},
    byId: () => ({ addEventListener: (_, listener) => { click = listener; } }),
    currentChat: chat,
    activeRequests: new Map(),
    rulesUploads: new Map(),
    deletingChats: new Set(),
    requestAnalysis: (target, input) => requests.push([target, input.facts]),
  });
  click();
  assert.deepEqual(requests, [[chat, "Какие есть исключения?"]]);
  assert.deepEqual(chat.messages.map(({ text }) => text), ["Какие есть исключения?"]);
  assert.equal(chat.pendingAnalysis, pendingAnalysis);
  chat.messages.push({role: "assistant", text: "Ответ"});
  for (let i = 0; i < 10; i++) click();
  assert.equal(requests.length, 1);
  chat.messages.push({role: "user", text: "Другой вопрос"}, {role: "assistant", text: "Ответ"});
  click();
  assert.equal(requests.length, 2);
});
