# TrialLens deployment notes

Target: `https://trial.008ai.online` → local FastAPI on **8095** (avoids the
existing `8090` / `18090` services).

Nothing here has been applied. DNS, tunnel creation and production deployment
require the owner's explicit confirmation.

## 1. Run the service

```powershell
cd D:\git008\apps\triallens
.\scripts\start-local.ps1
```

The script creates `.venv`, installs Python deps, installs the Node engine,
loads `.env` without echoing values, and starts uvicorn on `127.0.0.1:8095`.

Production environment (minimum):

```
TRIALLENS_ENV=production
TRIALLENS_HOST=127.0.0.1
TRIALLENS_PORT=8095
TRIALLENS_PUBLIC_BASE_URL=https://trial.008ai.online
TRIALLENS_COOKIE_SECRET=<long random value>
TRIALLENS_TRUST_PROXY=1
TRIALLENS_ADMIN_USERNAME=<operator username>
TRIALLENS_ADMIN_PASSWORD=<long random password>
DEEPSEEK_API_KEY=<local secret>
TRIALLENS_PAYMENTS_READY=false
```

Set these in the service shell / process manager, never in Git.

## 2. Cloudflare Tunnel (recommended for the Windows/RTX node)

1. Install `cloudflared` and authenticate **once** as the domain owner:
   `cloudflared tunnel login` (owner-only action; do not automate).
2. Create the tunnel (owner-only):
   `cloudflared tunnel create triallens`
3. Copy `deploy/cloudflared.example.yml` to
   `%USERPROFILE%\.cloudflared\config.yml` and replace `<tunnel-id>` and the
   credentials path. The credentials file stays outside the repository.
4. Route DNS:
   `cloudflared tunnel route dns triallens trial.008ai.online`
   This creates a `CNAME trial → <tunnel-id>.cfargotunnel.com` in the
   `008ai.online` zone. If you prefer the dashboard: DNS → Add record →
   `CNAME`, name `trial`, target `<tunnel-id>.cfargotunnel.com`, proxied ON.
5. Start the tunnel:
   `cloudflared tunnel run triallens`
6. Verify:
   `curl -sS https://trial.008ai.online/health`
   Operator console: `https://trial.008ai.online/admin` (uses
   `TRIALLENS_ADMIN_USERNAME` / `TRIALLENS_ADMIN_PASSWORD`; noindex, not linked).

If TLS is terminated on the host instead, use `deploy/Caddyfile` or
`deploy/nginx.conf`; keep `TRIALLENS_TRUST_PROXY=0` unless the proxy is the only
path to the app.

## 3. Process supervision (Windows)

Run the server and tunnel as scheduled tasks or with a supervisor such as NSSM:

```
uvicorn app.main:app --host 127.0.0.1 --port 8095
cloudflared tunnel run triallens
```

The engine spawns `node engine/run-trial.mjs`, which launches Chromium. The host
needs Node 20+, Playwright Chromium, and ffmpeg for upload frame extraction.
The local default uses SQLite in `data/` and report files under
`TRIALLENS_STORAGE_ROOT`; back up `data/triallens.sqlite3` and that directory if
you need report history.

## 3.1 Container / stateless cloud deployment

Build the multi-stage image from `apps/triallens`:

```powershell
docker build -t triallens:local .
```

For production, set an external database and S3-compatible storage so the
container holds no durable report state:

```
TRIALLENS_ENV=production
TRIALLENS_PUBLIC_BASE_URL=https://trial.008ai.online
TRIALLENS_COOKIE_SECRET=<long random value>
TRIALLENS_DATABASE_URL=postgresql://<user>:<password>@<host>:5432/triallens
TRIALLENS_STORAGE_DRIVER=s3
TRIALLENS_S3_BUCKET=<bucket>
TRIALLENS_S3_ENDPOINT=https://<account-id>.r2.cloudflarestorage.com
TRIALLENS_S3_REGION=auto
TRIALLENS_S3_ACCESS_KEY_ID=<key id>
TRIALLENS_S3_SECRET_ACCESS_KEY=<secret>
TRIALLENS_S3_PREFIX=triallens
TRIALLENS_S3_FORCE_PATH_STYLE=1
TRIALLENS_WORK_DIR=/tmp/triallens-work
```

Do not use a local volume for report files. The image runs as non-root, exposes
`8095`, and uses `GET /health` as its healthcheck. Send `SIGTERM` for graceful
shutdown; the app stops active browser engine processes.


## 4. Post-deploy smoke checklist

- `GET /health` → `ok: true`, `llmReady: true`, `paymentsReady: false`
- `GET /` → 200, three-step form, consent banner
- `POST /api/trials` with a public URL → 202
- Poll `GET /api/trials/{id}` → stages 1→4 → completed
- `GET /r/{id}` as owner → report with real screenshots
- Public link disabled: another browser/session gets 404
- `POST /api/reports/{id}/share` → public link works read-only
- `DELETE /api/reports/{id}` → report and screenshots removed
- `POST /api/v1/trials` without a key → 503 `PAYMENTS_NOT_CONFIGURED`
- `GET /llms.txt`, `GET /openapi.yaml` → 200
- `POST /api/trials` with `http://127.0.0.1:8095` → 422 `URL_PRIVATE_HOST`

## 5. What is still not production-ready

- Real Stripe/PayPal checkout and the shared 008AI entitlement ledger.
- x402 verification and settlement.
- A cloud environment with Node + Chromium if you move off the local node.
- A shared rate-limit store if you run more than one instance; quota grants and
  refunds are serialised in Postgres, but short-window HTTP rate limits remain
  per process.
