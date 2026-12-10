const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const vm = require("node:vm");
const src = fs.readFileSync(__dirname + "/../paycycle/static/budget.js", "utf8");
const ctx = { window: {}, document: { getElementById: () => null }, matchMedia: () => ({ matches: false }) };
vm.createContext(ctx); vm.runInContext(src, ctx);
const t = ctx.window.budgetTab._t;

test("fmtEur", () => {
  assert.strictEqual(t.fmtEur(-2350), "-€23.50");
  assert.strictEqual(t.fmtEur(65000, { sign: true }), "+€650");
});
test("niceMax", () => {
  assert.strictEqual(t.niceMax(0), 100);
  assert.strictEqual(t.niceMax(4120), 5000);
  assert.strictEqual(t.niceMax(152340), 200000);
});
test("cumulative", () => assert.deepStrictEqual(Array.from(t.cumulative([1, 2, 3])), [1, 3, 6]));
