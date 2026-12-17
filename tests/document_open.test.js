const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const code = fs.readFileSync(require.resolve("../web/app.js"), "utf8");
const body = code.slice(code.indexOf("function openDocument("), code.indexOf('activeButton.addEventListener("click"', code.indexOf("function openDocument(")));
const origin = "http://127.0.0.1:8765";
const local = "/api/verified-rules/" + "a".repeat(64) + ".pdf";

function inspect(url) {
  const elements = [];
  const ctx = vm.createContext({
    URL, location: { origin }, byId: () => ({}),
    create(tag) { const el = { tag, append() {} }; elements.push(el); return el; },
    documentPreview: { replaceChildren() {} }, documentDialog: { showModal() {} },
    showCitationText(actions, view, file, name, source, quote) { elements.push({quote}); }
  });
  vm.runInContext(body, ctx);
  ctx.openDocument({}, {pdf_url: url, page: 7}, "цитата");
  return elements;
}

test("trusted sources have a page link and excerpt outside the iframe", () => {
  for (const url of [local, "https://raw.githubusercontent.com/a/b/test.pdf"]) {
    const els = inspect(url);
    assert.equal(els.find(x => x.tag === "a").href, new URL(url, origin).href + "#page=7");
    assert.ok(els.some(x => x.quote === "цитата"));
    assert.ok(!els.some(x => x.tag === "iframe"));
  }
});
test("reject unrelated PDF origins and non-document routes", () => {
  for (const url of ["https://example.com/a.pdf", "/api/session", "/api/verified-rules/bad.pdf", "https://["]) {
    assert.equal(inspect(url).length, 0);
  }
});
