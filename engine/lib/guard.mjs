import dns from "node:dns/promises";
import https from "node:https";
import net from "node:net";

const BLOCKED_SUFFIXES = [".localhost", ".local", ".internal", ".home.arpa", ".lan", ".test", ".invalid", ".example"];
const BLOCKED_HOSTS = new Set(["localhost", "localhost.localdomain", "ip6-localhost", "metadata.google.internal"]);
const ALLOWED_PORTS = new Set([80, 443]);
const cache = new Map();

function ipv4ToInt(address) {
  const parts = address.split(".").map(Number);
  if (parts.length !== 4 || parts.some((part) => !Number.isInteger(part) || part < 0 || part > 255)) return null;
  return ((parts[0] << 24) >>> 0) + (parts[1] << 16) + (parts[2] << 8) + parts[3];
}

const BLOCKED_V4 = [
  ["0.0.0.0", 8],
  ["10.0.0.0", 8],
  ["100.64.0.0", 10],
  ["127.0.0.0", 8],
  ["169.254.0.0", 16],
  ["172.16.0.0", 12],
  ["192.0.0.0", 24],
  ["192.0.2.0", 24],
  ["192.168.0.0", 16],
  ["198.18.0.0", 15],
  ["198.51.100.0", 24],
  ["203.0.113.0", 24],
  ["224.0.0.0", 4],
  ["240.0.0.0", 4],
].map(([base, bits]) => ({ base: ipv4ToInt(base), mask: bits === 0 ? 0 : (0xffffffff << (32 - bits)) >>> 0 }));

const DOH_HOST = "cloudflare-dns.com";

function dohQuery(host, type) {
  return new Promise((resolve) => {
    const query = `name=${encodeURIComponent(host)}&type=${type}`;
    const request = https.request(
      {
        host: DOH_HOST,
        path: `/dns-query?${query}`,
        method: "GET",
        headers: { accept: "application/dns-json" },
        timeout: 4000,
      },
      (response) => {
        let body = "";
        response.setEncoding("utf8");
        response.on("data", (chunk) => {
          body += chunk;
        });
        response.on("end", () => {
          try {
            resolve(JSON.parse(body));
          } catch {
            resolve(null);
          }
        });
      },
    );
    request.on("timeout", () => request.destroy());
    request.on("error", () => resolve(null));
    request.end();
  });
}

/** Resolve A/AAAA over DNS-over-HTTPS when the system resolver cannot answer. */
async function dohLookup(host) {
  const addresses = [];
  for (const type of ["A", "AAAA"]) {
    const payload = await dohQuery(host, type);
    for (const answer of payload?.Answer || []) {
      if ((answer.type === 1 || answer.type === 28) && typeof answer.data === "string") {
        addresses.push(answer.data);
      }
    }
  }
  return addresses;
}

export function isPublicIp(address) {
  if (!address) return false;
  if (net.isIPv4(address)) {
    const value = ipv4ToInt(address);
    if (value === null) return false;
    return !BLOCKED_V4.some(({ base, mask }) => ((value & mask) >>> 0) === ((base & mask) >>> 0));
  }
  if (net.isIPv6(address)) {
    const lower = address.toLowerCase();
    if (lower === "::" || lower === "::1") return false;
    if (lower.startsWith("fc") || lower.startsWith("fd")) return false;
    if (/^fe[89ab]/.test(lower)) return false;
    if (lower.startsWith("ff")) return false;
    if (lower.startsWith("2001:db8")) return false;
    if (lower.startsWith("::ffff:")) return isPublicIp(lower.slice(7));
    return true;
  }
  return false;
}

function hostLooksNumeric(host) {
  if (/^[0-9]+$/.test(host)) return true;
  if (host.includes("0x")) return true;
  if (/^[0-9.]+$/.test(host) && !/^\d{1,3}(\.\d{1,3}){3}$/.test(host)) return true;
  return false;
}

export async function assertPublicUrl(raw, { resolve = true } = {}) {
  let url;
  try {
    url = new URL(raw);
  } catch {
    throw new Error("URL_INVALID");
  }
  if (!["http:", "https:"].includes(url.protocol)) throw new Error("URL_SCHEME_BLOCKED");
  if (url.username || url.password) throw new Error("URL_CREDENTIALS_BLOCKED");
  if (raw.length > 2048) throw new Error("URL_TOO_LONG");
  const host = url.hostname.replace(/^\[|\]$/g, "").replace(/\.$/, "").toLowerCase();
  if (!host) throw new Error("URL_HOST_REQUIRED");
  if (BLOCKED_HOSTS.has(host) || BLOCKED_SUFFIXES.some((suffix) => host.endsWith(suffix))) {
    throw new Error("URL_PRIVATE_HOST");
  }
  if (hostLooksNumeric(host)) throw new Error("URL_PRIVATE_HOST");
  const port = url.port ? Number(url.port) : url.protocol === "https:" ? 443 : 80;
  if (!ALLOWED_PORTS.has(port)) throw new Error("URL_PORT_BLOCKED");
  if (net.isIP(host)) {
    if (!isPublicIp(host)) throw new Error("URL_PRIVATE_HOST");
    return url;
  }
  if (resolve) {
    const cached = cache.get(host);
    if (cached && cached.expires > Date.now()) {
      if (!cached.addresses.every(isPublicIp)) throw new Error("URL_PRIVATE_HOST");
      return url;
    }
    let records;
    try {
      records = await dns.lookup(host, { all: true });
    } catch {
      const fallback = await dohLookup(host);
      if (!fallback.length) throw new Error("URL_DNS_FAILED");
      if (!fallback.every(isPublicIp)) throw new Error("URL_PRIVATE_HOST");
      cache.set(host, { addresses: fallback, expires: Date.now() + 60_000 });
      return url;
    }
    const addresses = records.map((record) => record.address);
    cache.set(host, { addresses, expires: Date.now() + 60_000 });
    if (!addresses.length) throw new Error("URL_DNS_FAILED");
    if (!addresses.every(isPublicIp)) throw new Error("URL_PRIVATE_HOST");
  }
  return url;
}

/** Per-request guard used by the browser route handler. */
export async function isRequestAllowed(rawUrl) {
  let url;
  try {
    url = new URL(rawUrl);
  } catch {
    return true;
  }
  if (["data:", "blob:", "about:"].includes(url.protocol)) return true;
  if (!["http:", "https:"].includes(url.protocol)) return false;
  try {
    await assertPublicUrl(rawUrl, { resolve: true });
    return true;
  } catch {
    return false;
  }
}
