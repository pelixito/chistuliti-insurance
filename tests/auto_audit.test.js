const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const ctx = vm.createContext({});
vm.runInContext(fs.readFileSync("web/profile.js","utf8"),ctx);
test("partial table stays visible and is never counted as a gap", () => {
  const item = {label:"Сверка таблицы", value:"Стекло", citations:[{}]};
  const result = ctx.auditSummary({partial:true, risks:[item], audit_status:"paired"});
  assert.equal(result.gaps.length,0);
  assert.equal(result.checks[0],item);
  assert.match(result.notice,/частич/i);
});
