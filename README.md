# TrialLens

> **See your website through a real user's eyes.**
> A standalone, deployable SaaS that sends a realistic reviewer through a public
> page and returns a human-style trial report with screenshots, waits, friction
> points and the top three conversion fixes.

- Product: `TrialLens` (AI user trial / UX report SaaS)
- Target domain: `https://trial.008ai.online`
- Local port: `8095`
- Source: standalone repository, extracted from the git008 `apps/triallens`
  Tier 2 app (nothing is imported from the root QA suite at runtime)

---

## 1. What it does

A visitor pastes a public URL, picks one of five reviewer personas, and starts a
free trial. The service:

1. validates the URL against an SSRF guard (public hosts, ports 80/443 only);
2. launches an isolated Playwright engine that walks the page like a person;
3. captures real screenshots, page timings, layout facts and a plain-language
   timeline of waits and hesitations;
4. records dwell time, first-action delay, repeat clicks, backtracks and
   persona-threshold abandonment risks, plus repeated labels, tiny critical
   copy, competing CTAs and dry-wait paint times;
5. sends structured observations (never HTML, cookies or credentials) to a
   DeepSeek-compatible model that writes the report in the visitor's language;
6. renders a shareable report with score, first impression, walkthrough,
   where-I-almost-left, why-I-stayed, visual notes and exactly three
   prioritised recommendations;
7. supports a **joint audit** of 2–3 personas on one crawl, with a consensus
   and divergence overview, plus owner-only **follow-up questions** answered in
   the reviewer's voice.

Reviewer personas:

| id | EN | ZH | Focus |
|---|---|---|---|
| `impatient-newbie` | Impatient first-timer | 急性子新手 | first five seconds, obvious next step, patience |
| `visual-critic` | Visual perfectionist | 视觉挑剔党 | overflow, typography, broken images, template smell |
| `paid-buyer` | Value-checking buyer | 精算付费买家 | pricing clarity, trust signals, purchase path |
| `mobile-thumb` | One-thumb mobile user | 移动端拇指族 | 390×844 viewport, tap targets, overflow, fixed bars |
| `skeptical-veteran` | Skeptical veteran | 怀疑论老手 | trust proof, hidden limits, terms/refund consistency, concept-page smell |

---

## 2. Reused assets (non-destructive extraction)

The browser engine is a **copy** of the proven human-paced QA framework in
`tests/qa/lib`, adapted to plain ESM so the original Playwright suite keeps
running unchanged.

| Original | TrialLens copy | Role |
|---|---|---|
| `tests/qa/lib/human.ts` | `engine/lib/human.mjs` | Bezier pointer paths, hesitation pauses, human read/scroll |
| `tests/qa/lib/perception.ts` | `engine/lib/perception.mjs` | DOM/accessibility description, risk classification |
| `tests/qa/lib/semantic.ts` | `engine/lib/semantic.mjs` | role/testid/text/CSS fallback target resolution |
| `tests/qa/lib/explorer.ts` | `engine/lib/explorer.mjs` | bounded same-origin BFS, safe clicks, journey facts |
| `tests/qa/lib/runtime.ts` + `qa.ts` | `engine/lib/runtime.mjs` | diagnostics, LCP/CLS/long tasks, layout facts |
| `tests/qa/specs/09-autonomous-exploration.spec.ts` | `engine/run-trial.mjs` | orchestration and progress events |
| `tests/qa/specs/10-visual-runtime.spec.ts` | `engine/lib/runtime.mjs` | visual/runtime audit |

`tests/qa` was **not modified**. The original suite remains the internal QA
factory; TrialLens is the commercial package around the same capabilities.

---

## 3. Structure

```
triallens/                  repository root
  app/
    main.py               FastAPI routes, cookies, quota, jobs, admin, machine API
    config.py             env-driven settings (no secrets committed)
    db.py                 SQLite/Postgres: visitors, reports, quota, waitlist, events
    storage.py            local or S3/R2 object storage for reports and uploads
    security.py           SSRF guard, signed cookies, rate limiter
    personas.py           shared persona definitions
    services/
      engine_runner.py    spawns Node engine, streams progress, timeout kill
      deepseek.py         JSON-mode report writer + schema validation
      vision.py           optional vision observations for uploads
      uploads.py          media validation + ffmpeg frame extraction
      reporting.py        report assembly, Markdown, HTML
    static/               three-step UI, legal pages, report CSS/JS
  engine/
    run-trial.mjs         Playwright CLI: facts + screenshots + timeline
    lib/*.mjs             adapted QA framework
  tests/                  pytest + node:test
  deploy/                 tunnel / reverse proxy examples
  scripts/                local start helpers
  Dockerfile              multi-stage Python + Node/Playwright runtime
  data/                   runtime only (gitignored)
```

---

## 4. Local run

```powershell
# from the repository root
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
cd engine
npm install
cd ..
copy .env.example .env
# fill DEEPSEEK_API_KEY (or TRIALLENS_LLM_API_KEY) locally; never commit .env
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8095
```

Open `http://127.0.0.1:8095`.

The OS already has Playwright Chromium installed from the QA suite; if not:

```powershell
cd engine
npx playwright install chromium
```

### Required environment keys

| Key | Purpose |
|---|---|
| `DEEPSEEK_API_KEY` (or `TRIALLENS_LLM_API_KEY`) | report writing |
| `DEEPSEEK_BASE_URL`, `DEEPSEEK_MODEL` | optional model override |
| `TRIALLENS_COOKIE_SECRET` | required in production; local auto-generated in `data/.cookie_secret` |
| `TRIALLENS_DATABASE_URL` | optional Postgres URL; SQLite (`TRIALLENS_DB_PATH`) is the local fallback |
| `TRIALLENS_STORAGE_DRIVER` | `local` (default), `s3`, or `r2` (R2 alias for the S3 driver) |
| `TRIALLENS_S3_BUCKET`, `TRIALLENS_S3_ENDPOINT` | object storage bucket and custom endpoint |
| `TRIALLENS_S3_ACCESS_KEY_ID`, `TRIALLENS_S3_SECRET_ACCESS_KEY` | object storage credentials (never committed) |
| `TRIALLENS_WORK_DIR` | writable per-job browser workspace, cleaned after every report |
| `TRIALLENS_ADMIN_USERNAME`, `TRIALLENS_ADMIN_PASSWORD` | admin login; disabled when empty |
| `TRIALLENS_VISION_API_KEY/BASE_URL/MODEL` | optional upload analysis |
| `TRIALLENS_STRIPE_PUBLISHABLE_KEY` | Stripe publishable key shown to the browser |
| `TRIALLENS_STRIPE_SECRET_KEY` | Stripe secret key for Checkout Sessions |
| `TRIALLENS_STRIPE_WEBHOOK_SECRET` | Stripe webhook signing secret |
| `TRIALLENS_PAYPAL_CLIENT_ID`, `TRIALLENS_PAYPAL_CLIENT_SECRET` | PayPal Orders v2 credentials |
| `TRIALLENS_PAYPAL_API_URL` | `https://api-m.paypal.com` or the sandbox URL |
| `TRIALLENS_X402_ADDRESS` | enables machine 402 requirement |
| `TRIALLENS_API_KEYS` | comma-separated Bearer keys for machine calls |
| `TRIALLENS_TRUST_PROXY=1` | read `CF-Connecting-IP` / `X-Forwarded-For` behind a tunnel |

Secrets are read from the process environment only. Nothing is logged or written
into reports.

---

## 4.1 Joint audits and follow-ups

- `POST /api/trials` accepts `personas: ["impatient-newbie", "paid-buyer", "skeptical-veteran"]`.
  Two or three personas share one browser crawl (mobile gets one additional
  viewport crawl only when selected).
- A joint report stores each audit plus a `comparison` block: shared friction,
  divergences and a cross-persona Top 3. The report page exposes tabs and a
  `?`-free public read-only version; Markdown export includes every audit.
- `GET/POST /api/trials/{id}/ask` lets the report owner (or an admin) ask the
  same reviewer follow-up questions. History and answers are owner-only; the
  public report never contains the ask panel or private messages.
- Defaults: 5 follow-up rounds per reviewer, 500-character questions, 3
  personas per joint audit, 700 output tokens per answer. Failed answers do not
  consume a round. Reports and messages both follow the 30-day retention and
  cascade-delete with the report.
- Billing: a joint audit consumes one trial credit. If one persona fails while
  at least two succeed, the report is marked partial and that trial credit is
  refunded; admin and machine-created reports are not charged. This single-credit
  model is the accounting seam for future per-persona point deductions.

## 4.2 Stateless operation (object storage + external database)

The web/API process keeps no durable report files on local disk:

- **Database** — SQLite is the zero-config local fallback. Set
  `TRIALLENS_DATABASE_URL=postgresql://…` to use Postgres; the app creates the
  schema and uses the same queries on both dialects.
- **Report artefacts** — screenshots, `report.json`, `report.md`, upload source
  files and extracted frames live under logical keys such as
  `reports/<id>/screenshots/…` and `uploads/<id>/…`. With
  `TRIALLENS_STORAGE_DRIVER=s3`, they are written to S3-compatible storage
  (AWS S3 or Cloudflare R2) with optional `TRIALLENS_S3_PREFIX`. Without S3
  credentials the local driver writes them under `TRIALLENS_STORAGE_ROOT`.
- **Worker workspace** — each job gets a unique temporary directory beneath
  `TRIALLENS_WORK_DIR`; it is removed on success, failure and shutdown. The
  browser engine process is registered so `SIGTERM` kills it cleanly.
- **Retention** — deleting a report or the 30-day purge removes the DB row,
  cascades `report_messages`, and deletes the report and upload storage prefixes.
  A background loop repeats the purge every `TRIALLENS_CLEANUP_INTERVAL_SECONDS`
  (default 6 hours); startup cleanup also fails interrupted jobs and refunds
  their trial credit.

Container build:

```powershell
# from the repository root
docker build -t triallens:local .
```

The image is multi-stage: Python dependencies are built in a slim builder, Node
dependencies in a Node builder, and the runtime is the official
`mcr.microsoft.com/playwright:v1.65.0-jammy` image with ffmpeg. It runs as the
non-root `triallens` user, listens on `8095`, and has a `/health` healthcheck.
For a cloud deployment set `TRIALLENS_ENV=production`,
`TRIALLENS_DATABASE_URL`, `TRIALLENS_STORAGE_DRIVER=s3` plus S3/R2 values,
`TRIALLENS_COOKIE_SECRET`, and `TRIALLENS_PUBLIC_BASE_URL`. Production startup
fails closed when Postgres, S3/R2, HTTPS or `TRIALLENS_IP_HASH_SALT` is missing.
Do not mount persistent local report storage; keep the container stateless.

---

## 5. Commercial and compliance behaviour

- **Free trial**: 1 per visitor (signed cookie), 3 per hashed IP per day, and a
  global daily cap (default 40). Failed jobs refund the free trial and IP count.
- **Admin**: env-configured username/password, HttpOnly 12-hour session, and an
  operator console at `/admin` (noindex) with activity stats and all reports.
  Admins bypass free/network limits but are still bounded by the engine process
  and concurrency setting.
- **Payments**: `TRIALLENS_PAYMENTS_READY=false` by default; checkout requests
  are refused with `503 PAYMENTS_NOT_READY` until it is enabled. Two one-time
  packs are purchasable: `single` (1 report) and `creator` (10 reports) in
  USD/EUR/SEK through Stripe Checkout or PayPal Orders. `studio` (monthly) is
  marked `coming_soon` and has no checkout. Stripe uses a signed webhook;
  PayPal confirms through `POST /api/billing/confirm` after the return URL.
  `GET /api/billing/me` returns the free remaining and paid credit balance.
  No Alipay or WeChat Pay.
- **Credit order**: a trial consumes the free quota first, then one paid credit.
  A failed or interrupted report refunds the same credit idempotently.
- **Ownership**: uploaded media is bound to the visitor that uploaded it, and a
  machine Bearer key can only read reports it created. Orphan uploads expire
  with the 30-day purge.
- **GDPR**: private-by-default reports, 30-day retention, self-service deletion,
  equal Accept/Reject consent, first-party anonymous events only after consent,
  no ads and no third-party analytics. Privacy/Terms/Refund are real routes.
- `/api/config` exposes the five personas, server-owned pricing, free-trial
  quotas, joint-review defaults, follow-up limits, 30-day retention and the
  active storage driver (`local`/`s3`/`r2`); it never exposes credentials.
- **Dual-track**: human UI + `/llms.txt` + `/openapi.yaml` + `/api/v1/trials`
  (Bearer or HTTP 402/x402). Machine billing fails closed with
  `PAYMENTS_NOT_CONFIGURED` until an address/key is configured.

### 5.1 Pricing

Prices are server-owned and identical in `/api/config`, the UI and checkout:

| Plan | Price | Reports | Billing |
|---|---|---|---|
| `single` | $4.90 / €4.50 / 49 SEK | 1 | one-time |
| `creator` | $9.90 / €8.90 / 99 SEK | 10 | one-time |
| `studio` | $19.90 / €17.90 / 199 SEK | 30 | monthly, coming soon |

They are defined once in `PRICING` in `app/main.py`; the browser never submits
an amount. Only USD, EUR and SEK are supported.

---

## 6. Security boundaries

- SSRF guard in Python rejects non-http(s), credentials in URLs, private /
  loopback / link-local / reserved IPv4 and IPv6, numeric-encoded hosts, blocked
  suffixes and ports other than 80/443. DNS is resolved and **all** addresses
  must be public.
- The browser engine repeats the check on every request, so redirects and
  subresources cannot reach a private host (`TL` guard aborts them).
- The reviewer never clicks payment, auth, upload, destructive or data-write
  controls, and only follows safe same-origin links.
- Cookies are signed and HttpOnly; the visitor may only read and delete its own
  reports. Public share links are opt-in and read-only.
- Security headers: CSP, nosniff, DENY framing, strict referrer, Permissions
  Policy, COOP. Mutating requests with a foreign `Origin` are rejected.
- Uploads are magic-byte checked, size-capped, and video frames are extracted
  with a bounded ffmpeg call. Without a vision provider the upload path returns
  `503 VISION_NOT_CONFIGURED` instead of pretending to analyse media.
- Report HTML escapes all model/user content; media paths are basename-checked.

---

## 7. Tests

```powershell
# from the repository root
.\.venv\Scripts\python.exe -m pytest tests -q
cd engine
node --test test/*.test.mjs
```

Covered: SSRF rejection matrix, free-quota grant/refund, daily caps, report
schema/escaping, owner vs public access, share toggle, deletion, machine
fail-closed 503/402, upload type rejection, local/S3 storage key handling,
30-day storage cleanup, Postgres SQL translation, and config loading.

---

## 8. Deployment

See `deploy/README.md` for Cloudflare Tunnel, DNS CNAME and reverse-proxy
examples. The app listens on `8095`; production should set
`TRIALLENS_ENV=production`, `TRIALLENS_PUBLIC_BASE_URL=https://trial.008ai.online`,
`TRIALLENS_TRUST_PROXY=1`, a long `TRIALLENS_COOKIE_SECRET`, and admin
credentials from the process environment. `payments_ready` stays false until
the operator has configured Stripe or PayPal and explicitly opens checkout.

For the container path, use `Dockerfile` and set the same values plus an
external `TRIALLENS_DATABASE_URL` and `TRIALLENS_STORAGE_DRIVER=s3` with S3/R2
credentials. The container deliberately keeps no persistent local report data.

---

## 9. Known limits

- The report writer needs a live DeepSeek-compatible endpoint; there is no mock
  fallback, so a model outage fails the job and refunds the trial.
- Uploaded video/screenshot analysis requires a separate vision endpoint; it is
  unavailable until configured.
- Human checkout is implemented for the `single` and `creator` one-time packs;
  the `studio` monthly subscription and x402 settlement are intentionally not
  implemented. `payments_ready` stays false until provider keys are configured
  and the operator opens checkout.
- Cloudflare Tunnel and DNS are documented but not applied here.

---

## 10. License

MIT — see [LICENSE](LICENSE).
