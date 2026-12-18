const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

function create(tag, text = "") {
  return {
    tag, text, children: [],
    append(...children) { this.children.push(...children); },
    addEventListener(name, handler) { this[name] = handler; },
    focus() {},
  };
}
function nodes(node) {
  return [node, ...node.children.flatMap(nodes)];
}
const context = vm.createContext({ create });
for (const name of ["profile", "citation", "report"]) {
  vm.runInContext(fs.readFileSync(require.resolve("../web/" + name + ".js"), "utf8"), context);
}

test("exclusions retain source type and each original citation in the correct chat", () => {
  const chat = { id: "example" };
  const clauses = ["policy", "rules"].map((kind, i) => ({
    text: "Условие " + i,
    citations: [{ quote: "Фрагмент " + i, source: { document_kind: kind, page: i + 2 } }],
  }));
  const items = nodes(context.policyRisks({ chat, data: { risks: [], exclusions: clauses } }));
  assert.equal(items.filter(item => item.tag === "details").length, 2);
  assert.ok(!items.some(item => item.text.includes("недостаточно")));
  const clicks = [];
  context.openDocument = (...args) => clicks.push(args);
  for (const button of items.filter(item => item.tag === "button")) button.click();
  assert.deepEqual(clicks, clauses.map(({ citations: [c] }) => [chat, c.source, c.quote]));
});

test("old cards and entries without sources do not claim exclusions", () => {
  for (const exclusions of [undefined, [{ text: "Нет ссылки", citations: [] }]]) {
    const items = nodes(context.policyRisks({ chat: {}, data: { risks: [], exclusions } }));
    assert.ok(items.some(item => item.text.includes("недостаточно")));
  }
});

test("action plan carries incident, questions and replies while respecting the API limit", () => {
  const clarifications = [{ question: "Причина?", answer: "Град" }, { question: "Было ДТП?", answer: "Нет" }];
  assert.match(context.reportPlanFacts({ incident: "Вмятина", clarifications }), /Вмятина.*Причина.*Град.*Было ДТП.*Нет/s);
  assert.match(context.reportPlanFacts({ incident: "Парковка" }), /Парковка/);
  const long = context.reportPlanFacts({ incident: "а".repeat(3960), clarifications });
  assert.ok(Array.from(long).length <= 4000);
  assert.match(long, /….*Было ДТП.*Нет/s);
});
