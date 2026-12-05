# Cloudflare Worker Deployment

`warnetech-core` ships a minimal Worker that proxies requests to a self-hosted
`warnetech-core` FastAPI origin. The Worker is not a Python runtime; it is an
edge front door for an already-running service.

## Files

- `wrangler.toml` - Worker name, entrypoint, compatibility date.
- `cloudflare/worker/index.js` - health endpoint and upstream proxy.

## Configure

Set `UPSTREAM_URL` in `wrangler.toml`:

```toml
[vars]
UPSTREAM_URL = "https://core.example.com"
```

Set the bearer token as a Worker secret, never in the repository:

```bash
wrangler secret put UPSTREAM_TOKEN
```

The origin must have `WARNETECH_API_TOKEN` set to the same value, or use
`WARNETECH_ALLOW_ANONYMOUS=1` only on a trusted private origin.

## Deploy

```bash
wrangler deploy --dry-run
wrangler deploy
```

The Worker exposes:

- `/` and `/health` - edge health JSON.
- every other path - proxied to `UPSTREAM_URL`.

## Access

If `*.warnetech.workers.dev` is covered by Cloudflare Access, unauthenticated
requests return a `302` to the Access login page. Remove or scope that Access
application in the Cloudflare dashboard if the endpoint is meant to be public.
Wrangler does not manage Zero Trust Access applications.
