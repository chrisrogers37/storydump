# Landing Site — Vercel Deployment

The Next.js landing/dashboard app lives in `landing/` and deploys to Vercel.

## Required Environment Variables

Set these in **Vercel → Project Settings → Environment Variables**:

| Variable | Type | Description |
|----------|------|-------------|
| `TARGET_API_URL` (or `BACKEND_URL`) | Server | HTTPS base URL for authenticated reads, writes and the browser auth relay. Set `TARGET_API_URL` on Vercel. A local server can use HTTP on loopback and defaults to `http://localhost:8000`. Browser sign-in and claim forms begin on the web origin. |
| `AUTH_RELAY_TRUST_REAL_IP` | Server | Self-hosted deployments may set this to `1` only behind an ingress that strips and replaces `x-real-ip` on every request. Vercel supplies this guarantee automatically. |
| `AUTH_RELAY_SECRET` | Server | Required in production. Use the same value as the API for per-visitor sign-in limits. |
| `WAITLIST_SITE_SECRET` | Server | Required for production intake. The same value as the API's `WAITLIST_SITE_SECRET` (generate one with `openssl rand -hex 32`). Set, the waitlist route sends it with the visitor's address, and the API gives each visitor their own limit and refuses any other caller. Set it here first, then on the API before rollout. The redeploy that carries it must run with **Use project's Ignore Build Step** unchecked (the Ignored Build Step cancels a redeploy of unchanged code), and be Ready before the API's is set. The per-visitor key holds only while Vercel is the first hop |
| `NEXT_PUBLIC_TELEGRAM_BOT_NAME` | Client | The product bot's handle without `@`, for the site's `t.me` links (`landing/src/lib/telegram-bot.ts`); unset, the links are omitted rather than guessed |
| `NEXT_PUBLIC_POSTHOG_KEY` | Client | The PostHog project's API key (`phc_…`, a public key by design); unset, the site sends no analytics (`landing/src/lib/posthog.ts`). The project needs **Cookieless server hash mode** on (Project settings › Web analytics), or PostHog drops every event; turn on **Discard client IP data** too, so no event stores an address |

The API's `WEB_APP_URL` must match the browser's origin. Use a lowercase ASCII
host and omit the default HTTPS port (443). Register the exact callback URLs
under that origin with Google and Meta.

Sign-in is Google, through the API (`landing/src/app/login/page.tsx`), and no variable
signs a session here: nothing under `landing/src` reads `JWT_SECRET` or `NEXT_PUBLIC_SITE_URL`, and
`landing/.env.local.example` names neither (`tests/test_landing_env_example.py` keeps the example
file and the reads in agreement both ways).

The landing app holds no database credential. The waitlist form's server route
(`landing/src/app/api/waitlist/route.ts`) hands the address to the API's `POST /public/waitlist`
over `TARGET_API_URL`, and the API writes `waitlist_entries` (`waitlist_entries`). Nothing in
`landing/` reads `DATABASE_URL`.

### Client vs Server Variables

- **`NEXT_PUBLIC_*`** variables are inlined at build time and visible in the browser bundle. They must be set before the build runs.
- **Server** variables are only available in API routes, middleware, and server components. They can be changed without rebuilding.

### Common Issues

- **Dashboard API calls fail**: `TARGET_API_URL` / `BACKEND_URL` is missing or wrong, or the Railway API service is down. On Vercel it must be the API's public origin (`https://api.storydump.app` in production); the example file's `http://localhost:8000` is the laptop value.
- **The waitlist form reports an error or asks the visitor to try again.** The function log records the API status and reason. `not_configured` means the production API needs its waitlist site secret, and `not_site` means the supplied value is missing or mismatched. `target_router_unreachable` points to the API address, availability or eight-second timeout. `http_429` is the visitor's own limit. `full` means all visitors have spent the 600 accepted signups per minute or the verified site has spent the fallback limit of 300 calls per minute without a visitor address. The API logs shared-limit refusals and alerts linked operators at most once per limit per ten minutes per process. `busy` means a request waited two seconds for a slot. `http_429`, `full` and `busy` ask the visitor to try again in a minute.
- **A waitlist signup saves but no Telegram message arrives**: the message is the API's, not the site's (`src/channels/telegram_waitlist_ping.py`); the site holds no bot token. The API messages each person in its `OPS_USER_IDS` who has linked Telegram in the app (see **Cloud Deployment** › `OPS_USER_IDS`); the API's log says why one did not go, on a line starting `waitlist ping:`.
- **The site's Telegram links are missing**: `NEXT_PUBLIC_TELEGRAM_BOT_NAME` is unset (a client variable: set it, then rebuild).
  A rebuild is a dashboard **Redeploy** with **Use project's Ignore Build Step** unchecked (see **Ignored Build Step** below).

## Vercel Project Settings

- **Root Directory**: `landing`
- **Framework Preset**: Next.js
- **Build Command**: `npm run build` (= `next build`), pinned with the install command and the framework in `landing/vercel.json`
- **Node.js Version**: 22.x (`landing/package.json` `engines`, mirrored by CI's `node-version: '22'`)
- **Ignored Build Step**: `ignoreCommand` in `landing/vercel.json` (`landing/scripts/vercel-ignore-build.sh`), which overrides the dashboard setting. A push that leaves `landing/` unchanged since the branch's last successful deployment is cancelled before the install and the build (Vercel reports "Canceled by Ignored Build Step"; the GitHub `Vercel` status still reads success). A dashboard **Redeploy** runs the step too: to rebuild the same code, for example after changing a variable, uncheck **Use project's Ignore Build Step** in the Redeploy dialog.

Vercel builds every pull request as a preview deployment, which is why CI runs no `next build`
of its own.
