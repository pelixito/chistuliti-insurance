const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

function setup(fetch) {
  function element() {
    return {
      value: "", children: [],
      addEventListener(event, handler) { this[event] = handler; },
      setAttribute(name, value) { this[name] = value; },
      append(...nodes) { this.children.push(...nodes); },
      replaceChildren(...nodes) { this.children = nodes; },
      querySelector() { return submit; },
    };
  }
  const submit = element();
  const elements = {};
  const get = id => elements[id] ??= element();
  const document = { getElementById: get, createElement: element };
  vm.runInNewContext(fs.readFileSync(require.resolve("../web/rules.js"), "utf8"),
    { document, fetch, URL, URLSearchParams });
  return get;
}

const response = data => ({ok: true, json: async () => data});
const counts = { documents: 10, sources: 4, fragments: 200, results: [] };
const submit = get => get("rules-form").submit({ preventDefault() {} });

test("examples are opt-in, filterable, source-linked and text only", async () => {
  const calls = [];
  const hit = { key: "DMS-001", kind: "Форма", product: "dms", page: 2,
    url: "https://example.org/a.pdf", pages: "42–43", text: "<em>Лечение</em>" };
  const get = setup(async url => {
    calls.push(url);
    return response(calls.length === 1 ? counts : { ...counts,
      results: [hit, { ...hit, url: "javascript:alert(1)" }] });
  });
  assert.equal(calls.length, 0);
  await get("examples-mode").click();
  assert.equal(calls[0], "/api/search-examples");
  assert.match(get("examples-counts").textContent, /10.*4.*200/);
  get("rules-query").value = "лечение & зубы";
  get("rules-type").value = "dms";
  await submit(get);
  const params = new URL(calls[1], "https://site.test").searchParams;
  assert.equal(params.get("q"), "лечение & зубы");
  assert.equal(params.get("insurance_type"), "dms");
  const [first, second] = get("rules-results").children;
  assert.equal(first.children[1].textContent, hit.text);
  assert.equal(first.children[2].href, hit.url);
  assert.match(first.children[2].textContent, /42–43/);
  assert.equal(second.children.length, 2);
});

test("late examples cannot replace the rules search", async () => {
  let resolve;
  const get = setup(url => url === "/api/search-rules" ? response({matches: []})
    : new Promise(done => { resolve = done; }));
  const pending = get("examples-mode").click();
  await get("rules-mode").click();
  get("rules-query").value = "угон";
  await submit(get);
  resolve(response({...counts, documents: 0}));
  await pending;
  assert.match(get("rules-status").textContent, /не найдено/);
  assert.equal(get("examples-info").hidden, true);
});

test("verified local PDF opens at its cited page", async () => {
  const digest = "a".repeat(64);
  const get = setup(() => response({matches: [{text: "Текст", source: {
    document_id: digest, kind: "rules", page: 25, insurer: "МАКС",
  }}]}));
  get("rules-query").value = "угон";
  await submit(get);
  const [first] = get("rules-results").children;
  assert.equal(first.children[2].href, "/api/verified-rules/" + digest + ".pdf#page=25");
});
