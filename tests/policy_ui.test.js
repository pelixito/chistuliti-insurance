const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const context = vm.createContext({});
for (const name of ["profile", "citation", "report"]) {
  vm.runInContext(fs.readFileSync(require.resolve("../web/" + name + ".js"), "utf8"), context);
}

test("comparison preserves missing values and numeric differences", () => {
  const field = { value: "10 000 РУБ." };
  assert.equal(context.comparePolicyFields([field, { value: "10\u00a0000 руб." }]), "same");
  assert.equal(context.comparePolicyFields([field, { value: "100 000 руб." }]), "different");
  assert.equal(context.comparePolicyFields([undefined, field]), "missing");
});

test("full page retains context on both sides of a normalized quote", () => {
  const page = "А".repeat(220) + "страхо\u00adвая\nсумма" + "Б".repeat(220);
  const quote = "страховая сумма";
  const excerpt = context.citationContext(page, quote);
  assert.equal(excerpt.before.length, 161);
  assert.equal(excerpt.after.length, 161);
  const full = context.citationContext(page, quote, Infinity);
  assert.equal(full.before, "А".repeat(220));
  assert.equal(full.after, "Б".repeat(220));
  assert.equal(full.match, quote);
  assert.equal(context.citationContext(page, "франшиза"), null);
});

test("report copy includes the current checklist state and the source", () => {
  const checkbox = { checked: true };
  const label = { matches: name => name === "label", querySelector: () => checkbox, textContent: "Сверить" };
  const source = {
    matches: name => name === "li",
    querySelector: selector => ({ textContent: selector === "blockquote" ? "Условие" : "стр. 2" }),
  };
  const bubble = { querySelectorAll: () => [label, source] };
  assert.equal(context.eventReportText(bubble, "a.pdf"), "a.pdf\n[x] Сверить\nстр. 2\n«Условие»");
  checkbox.checked = false;
  assert.match(context.eventReportText(bubble, "a.pdf"), /\[ \] Сверить/);
});

vm.runInContext(fs.readFileSync(require.resolve("../web/privacy.js"), "utf8"), context);

test("privacy preview hides repeated literal text and merges overlapping spans", () => {
  const parts = [["📄 Код [42]\nСевер, код [42] Север, ", null], ["ООО", "company"], [" Дом", null]];
  const masked = context.privacyParts(parts, ["код [42]", "[42] север", "ООО Дом"]);
  assert.equal(masked.map(([value]) => value).join(""), parts.map(([value]) => value).join(""));
  assert.equal(masked.filter(([, kind]) => !kind).map(([v]) => v).join(""), "📄 , , ");
  assert.equal(context.privacyParts(parts, []), parts);
});

test("only a reviewed policy accepts a reused ticket, editing always requires a preview", async () => {
  const ui = vm.createContext({
    fetch: async () => ({ok: true, json: async () => ({ticket: "current", reused: true})}),
  });
  vm.runInContext(fs.readFileSync(require.resolve("../web/privacy.js"), "utf8"), ui);
  const review = await ui.reviewPrivacy({chat_id: "policy"}, "session");
  assert.equal(review.ticket, "current");
  assert.equal(review.manual.length, 0);
  await assert.rejects(ui.reviewPrivacy({chat_id: "policy", edit_privacy: true}, "session"));
});

test("general chat sends consecutive questions directly to analyze", async () => {
  const calls = [];
  const ui = vm.createContext({
    generalFolder: "general-insurance", workspaceContext: "session", currentChat: null,
    activeRequests: new Map(), AbortController, AbortSignal,
    save() {}, renderChat() {}, assistantReply: result => result,
    fetch: async (url, options) => {
      calls.push([url, JSON.parse(options.body)]);
      return {json: async () => ({message: "ok"})};
    },
  });
  const app = fs.readFileSync(require.resolve("../web/app.js"), "utf8");
  vm.runInContext(app.slice(app.indexOf("async function requestAnalysis("), app.indexOf("function updateComposer(")), ui);
  vm.runInContext(fs.readFileSync(require.resolve("../web/privacy.js"), "utf8"), ui);
  const chat = {id: "chat", category: ui.generalFolder, messages: []};
  const questions = ["Что такое КАСКО?", "Что такое ОСАГО?"];
  for (const facts of questions) await ui.requestAnalysis(chat, {facts, privacy: {}});
  assert.deepEqual(calls, questions.map(facts => ["/api/analyze", {mode: "general", facts}]));
  assert.deepEqual(chat.messages.map(reply => reply.message), ["ok", "ok"]);
});

test("policy chats review only PDF attachments when the server requests it", async () => {
  const calls = [];
  const ui = vm.createContext({
    generalFolder: "general-insurance", workspaceContext: "session", currentChat: null,
    activeRequests: new Map(), AbortController, AbortSignal,
    save() {}, renderChat() {}, assistantReply: result => result,
    policyPayload: async (chat, input) => ({...input, chat_id: chat.id, mode: "policy", pdf_base64: "pdf"}),
    fetch: async (url, options) => {
      const body = JSON.parse(options.body);
      calls.push(url);
      if (url === "/api/privacy") {
        assert.deepEqual(body, {chat_id: "chat", mode: "policy", pdf_base64: "pdf"});
        return {ok: true, json: async () => ({reused: true, ticket: "current"})};
      }
      if (calls.length === 1) return {status: 409, json: async () => ({review_required: true})};
      return {status: 200, json: async () => ({message: "ok"})};
    },
  });
  const app = fs.readFileSync(require.resolve("../web/app.js"), "utf8");
  vm.runInContext(app.slice(app.indexOf("async function requestAnalysis("), app.indexOf("function updateComposer(")), ui);
  vm.runInContext(fs.readFileSync(require.resolve("../web/privacy.js"), "utf8"), ui);
  for (const category of ["КАСКО", "ОСАГО", "ДМС"]) {
    calls.length = 0;
    const chat = {id: "chat", category, file: {}, messages: []};
    await ui.requestAnalysis(chat, {facts: "Что покрывается?", clarifications: []});
    await ui.requestAnalysis(chat, {facts: "Какие исключения?"});
    assert.deepEqual(calls, ["/api/analyze", "/api/privacy", "/api/analyze", "/api/analyze"]);
    assert.deepEqual(chat.messages.map(reply => reply.message), ["ok", "ok"]);
  }
});
