(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  if (root) root.TrialLensBilling = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  const ORDER_ID = /^[0-9a-f]{32}$/;
  const CURRENCIES = new Set(["USD", "EUR", "SEK"]);

  function parseBillingReturn(search) {
    const params = new URLSearchParams(typeof search === "string" ? search : "");
    const rawStatus = (params.get("billing") || "").trim().toLowerCase();
    const rawOrder = (params.get("order") || "").trim().toLowerCase();
    const kind = ["success", "paypal", "cancel"].includes(rawStatus) ? rawStatus : "none";
    return {
      kind,
      orderId: ORDER_ID.test(rawOrder) ? rawOrder : null,
      invalidOrder: Boolean(rawOrder) && !ORDER_ID.test(rawOrder)
    };
  }

  function formatMoney(amountMinor, currency) {
    const code = String(currency || "").trim().toUpperCase();
    if (!Number.isSafeInteger(amountMinor) || amountMinor < 0) {
      throw new RangeError("amountMinor must be a non-negative integer");
    }
    if (!CURRENCIES.has(code)) throw new RangeError("Unsupported currency");
    return new Intl.NumberFormat("en-US", {
      style: "currency",
      currency: code,
      currencyDisplay: "narrowSymbol",
      minimumFractionDigits: code === "SEK" ? 0 : 2,
      maximumFractionDigits: code === "SEK" ? 0 : 2
    }).format(amountMinor / 100);
  }

  return { parseBillingReturn, formatMoney };
});
