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
