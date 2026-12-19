const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const read = name => fs.readFileSync(require.resolve("../web/" + name + ".js"), "utf8");
const ctx = vm.createContext({});
vm.runInContext(read("profile"), ctx);
test("audit separates cited gaps from unrelated exclusions and incomplete checks", () => {
  const gap = {label:"Пробел покрытия", value:"Стекло", citations:[{source:{document_kind:"policy"}}]};
  const data = {audit_status:"paired", risks:[gap, {...gap, label:"Исключения"}, {...gap, citations:[]}]};
  assert.deepEqual([...ctx.auditSummary(data).gaps], [gap]);
  assert.match(ctx.auditSummary({...data, partial:true}).notice, /частич/i);
  assert.match(ctx.auditSummary({risks:[],audit_status:"missing_rules"}).notice, /правил/);
  assert.match(ctx.auditSummary({risks:[],audit_status:"paired"}).notice, /не подтвержден/);
  assert.match(ctx.auditSummary({risks:[],audit_status:"non_personal"}).notice, /индивидуальн/);
});
test("next batch only uses examples for the same kind and rules", () => {
  const source = read("app");
  vm.runInContext(source.slice(source.indexOf("function scenarioHistory("), source.indexOf("function requestScenarios(")), ctx);
  const batch = {scenarioKind:"excluded", scenarioRules:"a", scenarioExamples:["Град"]};
  const chat = {activeRulesId:"a", messages:[batch, {...batch,scenarioKind:"covered"}, {...batch,scenarioRules:"b"}]};
  assert.deepEqual([...ctx.scenarioHistory(chat,"excluded")],["Град"]);
});

test("long lists keep individual PDF links in the collapsed continuation", () => {
  const create = (tag, text) => ({tag, text, children: [],
    append(...items) {this.children.push(...items);},
    replaceChildren(...items) {this.children = items;}});
  const app = read("app");
  const render = app.slice(app.indexOf("function renderAnswer("), app.indexOf("let lastDisplayed"));
  const context = {create, citationList: (_, rows) => rows};
  vm.runInNewContext(render, context);
  const bubble = create("div");
  const citations = [1,2,3,4,5,6];
  context.renderAnswer(bubble, {citations, exclusionSources: citations.map(n => [n-1])},
    citations.map(n => "- Исключение " + n).join("\n"), {});
  assert.equal(bubble.children[0].children.length, 5);
  const more = bubble.children[1];
  assert.equal(more.tag, "details");
  const rest = more.children[1];
  assert.equal(rest.start, 6);
  assert.equal(rest.children[0].children[0].children[1][0], 6);
});
