const test = require("node:test");
const assert = require("node:assert/strict");

const billing = require("../app/static/billing-client.js");

test("parseBillingReturn reads a valid Stripe success return", () => {
  const order = "0123456789abcdef0123456789abcdef";
  assert.deepEqual(billing.parseBillingReturn(`?billing=success&order=${order}`), {
    kind: "success",
    orderId: order,
    invalidOrder: false
  });
});

test("parseBillingReturn reads PayPal and cancel returns", () => {
  const order = "fedcba9876543210fedcba9876543210";
  assert.equal(billing.parseBillingReturn(`?billing=paypal&order=${order}`).kind, "paypal");
  assert.equal(billing.parseBillingReturn(`?billing=cancel&order=${order}`).kind, "cancel");
});

test("parseBillingReturn rejects malformed order ids", () => {
  assert.deepEqual(billing.parseBillingReturn("?billing=success&order=not-an-order"), {
    kind: "success",
    orderId: null,
    invalidOrder: true
  });
  assert.deepEqual(billing.parseBillingReturn("?billing=unknown"), {
    kind: "none",
    orderId: null,
    invalidOrder: false
  });
});

test("formatMoney accepts the three contract currencies and rejects the rest", () => {
  assert.match(billing.formatMoney(490, "USD"), /4[.,]90/);
  assert.match(billing.formatMoney(450, "EUR"), /4[.,]50/);
  assert.match(billing.formatMoney(4900, "SEK"), /49/);
  assert.throws(() => billing.formatMoney(490, "GBP"), /Unsupported currency/);
});
