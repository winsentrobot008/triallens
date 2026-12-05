# TrialLens Stage 2 Cloud Cutover

Target: `https://trial.008ai.online` served by cloud `web` + `worker` containers,
with managed Postgres and S3-compatible (R2) storage. No Redis is used today.

## 1. Environment contract

Both containers receive the same environment; only the image target differs.

### Required in production

| Key | Purpose |
|---|---|
| `TRIALLENS_ENV=production` | Enables production validation and secure cookies |
| `TRIALLENS_QUEUE_MODE=worker` | Web enqueues; worker claims jobs from Postgres |
| `TRIALLENS_DATABASE_URL` | Managed Postgres URL (`postgresql://...`) |
| `TRIALLENS_COOKIE_SECRET` | Long random session secret |
| `TRIALLENS_IP_HASH_SALT` | Salt for hashed client IPs |
| `TRIALLENS_PUBLIC_BASE_URL` | `https://trial.008ai.online` |
| `TRIALLENS_TRUST_PROXY=1` | Trust `CF-Connecting-IP` / `X-Forwarded-For` |
| `TRIALLENS_STORAGE_DRIVER` | `s3` or `r2` |
| `TRIALLENS_S3_BUCKET` | Report/upload bucket |
| `TRIALLENS_S3_ENDPOINT` | R2/S3 endpoint |
| `TRIALLENS_S3_REGION` | `auto` for R2 |
| `TRIALLENS_S3_ACCESS_KEY_ID` | Object-storage key id |
| `TRIALLENS_S3_SECRET_ACCESS_KEY` | Object-storage secret |
| `TRIALLENS_S3_PREFIX` | Key prefix, e.g. `triallens` |
| `TRIALLENS_S3_FORCE_PATH_STYLE=1` | Required by most R2/S3 gateways |
| `TRIALLENS_WORK_DIR=/tmp/triallens-work` | Per-job browser workspace |
| `TRIALLENS_SHUTDOWN_GRACE_SECONDS` | Must be <= container stop timeout |
| `TRIALLENS_LLM_API_KEY` | Report writer key |
| `TRIALLENS_LLM_BASE_URL` | DeepSeek-compatible endpoint |
| `TRIALLENS_LLM_MODEL` | Model id |
| `TRIALLENS_ADMIN_USERNAME` | Operator console login |
| `TRIALLENS_ADMIN_PASSWORD` | Operator console password |

### Payments (keep `TRIALLENS_PAYMENTS_READY=false` until live keys exist)

| Key | Purpose |
|---|---|
| `TRIALLENS_STRIPE_PUBLISHABLE_KEY` | Browser checkout |
| `TRIALLENS_STRIPE_SECRET_KEY` | Checkout sessions |
| `TRIALLENS_STRIPE_WEBHOOK_SECRET` | Webhook verification |
| `TRIALLENS_PAYPAL_CLIENT_ID` | PayPal Orders v2 |
| `TRIALLENS_PAYPAL_CLIENT_SECRET` | PayPal Orders v2 |
| `TRIALLENS_PAYPAL_API_URL` | Live or sandbox PayPal API |

Only Stripe / PayPal and `USD` / `EUR` / `SEK` are permitted
(`single` $4.90 / `creator` $9.90). Alipay, WeChat Pay and `CNY` must stay off.

### Runtime tuning (optional)

`TRIALLENS_ENGINE_TIMEOUT_SECONDS`, `TRIALLENS_QUEUE_MAX_WAIT_SECONDS`,
`TRIALLENS_MAX_CONCURRENT_JOBS`, `TRIALLENS_DAILY_TRIAL_CAP`,
`TRIALLENS_FREE_TRIALS_PER_VISITOR`, `TRIALLENS_FREE_TRIALS_PER_IP_DAY`,
`TRIALLENS_REPORT_RETENTION_DAYS`, `TRIALLENS_MAX_UPLOAD_MB`,
`TRIALLENS_VISION_API_KEY/BASE_URL/MODEL`,
`TRIALLENS_X402_ADDRESS`, `TRIALLENS_X402_PRICE_USDT`, `TRIALLENS_API_KEYS`.

`TRIALLENS_DATA_DIR` / `TRIALLENS_DB_PATH` are SQLite fallbacks only; do not use
them as durable cloud storage.

### Redis

TrialLens has **no Redis client or Redis environment key**. Rate limiting is
per-process (`app/security.py`). Stage 2 therefore runs one web replica and one
worker replica. A shared limiter/queue store is a later change.

## 2. Build and push

```powershell
docker build --target web    -t <registry>/triallens-web:<tag>    apps/triallens
docker build --target worker -t <registry>/triallens-worker:<tag> apps/triallens
docker push <registry>/triallens-web:<tag>
docker push <registry>/triallens-worker:<tag>
```

`web` is the default target; `worker` disables the HTTP healthcheck.

## 3. Postgres and R2 integration

1. Create the Postgres database and a least-privilege user; require TLS.
2. Start one web container with `TRIALLENS_DATABASE_URL`; `Store` creates the
   schema on first connection.
3. Create the R2 bucket and API token; set the seven `TRIALLENS_S3_*` keys.
4. Start one worker container with the same database and storage settings.
5. Health check: `/health` must report `databaseReady: true`; payments remain
   `false` until Stripe/PayPal live keys are configured.
6. Run one real report and confirm screenshots and `report.json` exist under the
   bucket prefix, not on the container filesystem.

## 4. Cutover

1. Lower the `trial.008ai.online` DNS TTL at least 24 hours before the switch.
2. Deploy web + worker; keep the local 8095 service and tunnel running.
3. Run the post-deploy smoke checklist in `deploy/README.md` section 4.
4. Switch the `trial` CNAME to the cloud ingress / load balancer.
5. Verify public `/` and `/health` return 200 and a real job completes with R2
   screenshots.
6. Local shutdown drill: stop tab c2 (and the local tunnel if it is the old
   path), then re-check public `/` and `/health` still return 200.
7. Rollback: revert the CNAME to the old tunnel and restart local 8095
   (`TRIALLENS_ENV=development` is the current stopgap until Postgres/S3 exist).
8. Observe 24 hours before removing the local path.

## 5. Cutover gates

- Container stop timeout must be >= `TRIALLENS_SHUTDOWN_GRACE_SECONDS`.
- Exactly one worker per database until a shared claim/limiter store exists.
- `TRIALLENS_PAYMENTS_READY=true` only with Stripe or PayPal credentials.
- Public page must never offer Alipay / WeChat Pay / CNY.
- No secrets in images, logs, reports or Git.
