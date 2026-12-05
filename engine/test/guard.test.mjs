import assert from "node:assert/strict";
import test from "node:test";
import { assertPublicUrl, isPublicIp } from "../lib/guard.mjs";

test("blocks private IPv4 and IPv6 ranges", () => {
  for (const address of [
    "127.0.0.1",
    "10.0.0.1",
    "172.16.0.1",
    "192.168.1.1",
    "169.254.169.254",
    "100.64.0.1",
    "0.0.0.0",
    "224.0.0.1",
    "::1",
    "::",
    "fc00::1",
    "fd12:3456::1",
    "fe80::1",
    "ff02::1",
  ]) {
    assert.equal(isPublicIp(address), false, `${address} must be blocked`);
  }
});

test("allows public addresses", () => {
  for (const address of ["8.8.8.8", "1.1.1.1", "93.184.216.34", "2606:4700:4700::1111"]) {
    assert.equal(isPublicIp(address), true, `${address} must be allowed`);
  }
});

test("rejects loopback, private and unsupported URLs", async () => {
  const cases = [
    "http://127.0.0.1/",
    "http://localhost:3000/",
    "http://10.0.0.1/",
    "http://192.168.1.1/",
    "http://169.254.169.254/latest/meta-data/",
    "http://[::1]/",
    "http://metadata.google.internal/",
    "http://foo.internal/",
    "ftp://example.com/",
    "file:///C:/Windows/win.ini",
    "https://example.com:22/",
    "https://user:pass@example.com/",
    "http://2130706433/",
  ];
  for (const value of cases) {
    await assert.rejects(() => assertPublicUrl(value, { resolve: false }), undefined, value);
  }
});

test("accepts public https URLs without resolving when asked", async () => {
  const url = await assertPublicUrl("https://example.com/path?q=1", { resolve: false });
  assert.equal(url.protocol, "https:");
  assert.equal(url.hostname, "example.com");
});
