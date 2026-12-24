# Instagram Login OAuth Setup Guide

This guide covers the external setup behind **Instagram Login** — the one flow a
workspace uses to connect an Instagram account: the Meta app, its redirect URI,
and the variables the API reads. It does **not** require a Facebook Page.

The flow is the target tier's (`src/services/target/ig_login_oauth.py`).

---

## What This Enables

A workspace admin, signed in on the web, opens **Settings › Connections** and
presses **Connect Instagram**. Review the requested permissions and the
past-posts choice when offered. **Continue to Instagram** starts the exchange.

1. The API mints a one-shot state row in `oauth_states` and answers with
   Instagram's authorization URL (`POST /api/v1/workspaces/{ws}/accounts/connect`,
   `src.api.routes.v1.connect_workspace_account`; a row's own **Connect Instagram** /
   **Reconnect Instagram** is `…/accounts/{account_id}/connect` (`connect_account`)). Both
   need a web session and the admin role; an API token is refused.
2. The person authorizes the app on Instagram's consent screen.
3. Instagram returns to `GET /auth/instagram-login/callback`
   (`src.api.routes.auth.instagram_login_callback`). The API consumes the state, checks the
   returning browser carries the session of the user who started and checks both
   permissions on the short-lived grant. Only then does it request a long-lived
   token and read the account's id and username
   (`exchange_code`, `ig_login_oauth.py`).
4. The account lands in `ig_accounts` — the row the state named, the row this
   account already has in the workspace, or a new scheduled one
   (`provisioning.connect_destination`, `src/services/target/provisioning.py`)
   — and the token is written to `oauth_credentials`, encrypted under the
   Fernet key ring (`store_credential`, `ig_login_oauth.py`).
5. The browser returns to Settings. Check the account and any connection
   result as described in Step 6.

The worker keeps the token alive: a `refresh_credential` job comes due 7 days
after the connect and every 7 days after (`FIRST_REFRESH_INTERVAL`,
`ig_login_oauth.py`; `WorkerConfig.refresh_cadence_seconds`,
`src/services/target/work_loop.py`). A refresh Meta definitively rejects
flips the credential to `expired` and the account to `reauth_required`
(`mark_dead`, `ig_login_oauth.py`); the row then reads **Reconnect needed**
on the web, and the clock mints a reconnect prompt to the workspace's bound
chats (`reauth_prompt`, `src/services/target/credential_lifecycle.py`).

**No Facebook Page required** — users only need an Instagram Business or Creator account.

---

## Step 1: Register a Meta Developer App

1. Go to [developers.facebook.com](https://developers.facebook.com)
2. Click **My Apps** → **Create App**
3. Select **Other** as use case
4. Select **Business** as app type
5. Enter app name (e.g., "Storydump") and contact email
6. Click **Create App**

Use the Instagram product's credentials for Instagram Login. See Step 4.

---

## Step 2: Add Instagram Product

1. In your app dashboard, click **Add Product** in the left sidebar
2. Find **Instagram** and click **Set Up**
3. This adds Instagram API capabilities to your app

---

## Step 3: Configure OAuth Redirect URI

1. In the left sidebar go to **Products → Instagram → API setup with Instagram business login**
   (Basic Display no longer exists; the direct page is
   `https://developers.facebook.com/apps/<APP_ID>/instagram-business/API-Setup/`)
2. Under step 3, **Set up Instagram business login → Business login settings → OAuth redirect URIs**, add:
   ```
   https://storydump.app/auth/instagram-login/callback
   ```
   The value is `WEB_APP_URL` + `/auth/instagram-login/callback` on the canonical web host (`src/api/instagram_client.py`, joined in `src/api/oauth_client.py`). A list
   that holds only another host produces Meta's *"Invalid redirect_uri"*.
3. Click **Save Changes** — no redeploy is needed; Meta checks the list on every authorize request

> **Important:** The redirect URI must match EXACTLY — including the trailing path, no trailing slash, and the correct protocol (https).

---

## Step 4: Set Railway Environment Variables

Set these on the **API** service, `storydump`. The
code exchange and Meta's callbacks both run on the API, and the worker's refresh
sends the token alone (`refresh_params`, `ig_login_oauth.py`).

| Variable | Value | Where to find it |
|----------|-------|-------------------|
| `INSTAGRAM_APP_ID` | Instagram App ID | Instagram → API setup with Instagram login → Business login settings |
| `INSTAGRAM_APP_SECRET` | Instagram App Secret | The same Instagram product's API setup |
| `WEB_APP_URL` | `https://storydump.app` | the canonical web origin |

Use the Instagram values from [Meta's Instagram Login setup](https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/business-login/).
The parent app's identifiers can differ.

Those three are everything the connect route reads
(`src.api.instagram_client.configured`). With any of them unset it answers
`503 instagram oauth not configured: set <the missing names>`
(`src.api.oauth_client.configured`) — the flow never half-works.

The stored credential also requires encryption:

- `ENCRYPTION_KEY` (or `ENCRYPTION_KEYS`, newest first) — the Fernet key the
  token is encrypted with (`ring`, `ig_login_oauth.py`). Set it on the
  worker too: the refresh and the publish decrypt with it
  (`credential_lifecycle.ig_refresh`, `ig_credentials.token_for_account`).
`FACEBOOK_APP_SECRET` is **not** part of this flow. It survives as one setting
because Meta's signed policy callbacks (`POST /webhooks/meta/deauthorize`,
`POST /webhooks/meta/data-deletion`) verify against `INSTAGRAM_APP_SECRET`
first and then against it (`app_secrets`,
`src/services/target/meta_callbacks.py`): set it only if those callback
URLs are registered under a Meta app whose secret differs. See
[`meta-callback-endpoints.md`](../operations/meta-callback-endpoints.md).

Before testing imports and durable deletion, check
[past-posts activation on both services](../operations/instagram-past-posts-review.md#3-turning-it-on).
Instagram Login can succeed without those features.

### How to set on Railway:

1. Go to [railway.app](https://railway.app) → your project
2. Click on the **storydump** service → Variables tab
3. Add the variables above
4. The service redeploys automatically

---

## Step 5: Add an Instagram tester

Check the access level of each permission, even if the app is published.
For a professional account you own or manage under Standard Access, use the
Instagram tester invitation in the correct app.

1. Open **App roles → Roles → Add People** and choose **Instagram Tester**.
2. Search for the exact Instagram username. Check the account before inviting it.
3. While signed into that account on Instagram, open **Apps and websites →
   Tester Invites** and accept the invitation for the intended app.
4. Verify the role is no longer pending before testing. A Facebook tester
   role alone does not establish that this Instagram account accepted.

The tester role does not create a Storydump login or workspace membership.
For accounts belonging to other businesses, see Step 7.

---

## Step 6: Verify the Setup

After setting the variables and the redeploy:

1. Sign in on the web as an admin of the workspace
2. Open **Settings › Connections › Instagram accounts** and press **Connect Instagram**.
3. When offered, review the past-posts choice and use **Continue to Instagram**.
   Confirm the correct professional account on Instagram's consent screen.
4. Authorize the app only for an approved test account and workspace.
5. Verify the account in Settings. If offered a choice, confirm the actual
   setting in **Settings › Publishing › Posting mix**. A successful connection
   can leave history off. If past posts are unavailable, a new account can
   connect without a history source, saved choice or result banner.
6. From a terminal, `storydump account <handle>` shows the account's cap, zone
   and next slot

### Troubleshooting

A failed callback lands on the web's `/auth/error?reason=<reason>&flow=instagram`
(`_fail`, `src/api/routes/auth.py`). The reasons are a closed set.

| Problem | Cause | Fix |
|---------|-------|-----|
| Connect fails, and the API answers `503 instagram oauth not configured: set …` | One of `INSTAGRAM_APP_ID`, `INSTAGRAM_APP_SECRET`, `WEB_APP_URL` is unset on the API | Set the variables the message names (Step 4) |
| "Invalid redirect_uri" from Meta | The URI the API sends is not in the app's OAuth redirect URI list | Add the exact value `https://storydump.app/auth/instagram-login/callback` (Step 3); the host must match the web login page |
| `reason=denied` | The person, or Instagram, declined on the consent screen | Start again |
| `reason=missing_params` | Instagram returned without a `state` or a `code` — a hand-edited or truncated return URL (`src/api/routes/auth.py`) | Press Connect again |
| `reason=state_refused` | The attempt expired or was already used, or a browser or role change, a newer connection or erasure invalidated it. | Check the saved account in Settings › Connections first. Instagram may already have granted access. Only restart if a fresh connection is intended. Finish in the same signed-in admin browser within 15 minutes (`STATE_TTL_SECONDS`, `oauth_states.py`). |
| `reason=permissions_unconfirmed` | Instagram did not confirm both required permissions on the short-lived grant | Check the saved connection in Settings › Connections. The API log says in which form the permissions came or which one is missing. Review both permissions on Instagram before reconnecting. Contact support if this persists. |
| `reason=exchange_failed` | The provider response, exchange or identity check failed | Check the saved connection and the API’s refusal reason before retrying. Keep provider responses private. |
| `reason=history_setup_failed` | The history setup transaction rolled back | Verify the source setup before retrying. This callback saved no new connection |
| `reason=wrong_account` | A row's connect or reconnect was authorized while signed in to a different Instagram account than the row names (`attach_connected_identity`, `src/services/target/provisioning.py`) | Sign in to the right Instagram account and try again, or use the header's **Connect Instagram** to add the other account as its own destination |
| `reason=already_connected` | The account is already another destination in this workspace | Check the existing destination. To renew or restore it, use **Connect Instagram** at the top of the section |
| `reason=destination_gone` / `workspace_closing` | The row was removed, or the workspace is being offboarded | — |
| Consent is unavailable | Incorrect login, pending invitation or wrong app | Check the exact account, app and accepted Instagram Tester role in Step 5 |
| Instagram refuses the account as *ineligible* | Account type, account restrictions or access level may prevent authorization | Verify professional status and eligibility with Meta. Review the dashboard and Step 7 before promising access |
| A connected account reads **Reconnect needed** | A refresh was definitively rejected, or the stored token decrypts under no key in the ring (`load_credential`, `ig_login_oauth.py`) | Press **Reconnect Instagram** on the row |

---

## Step 7: Going Live (App Review)

For service to other businesses, prepare Advanced Access for the two scopes
requested by `REQUIRED_SCOPES` in `ig_login_oauth.py`.

- `instagram_business_basic`
- `instagram_business_content_publish`

Use the [App Review checklist](../operations/instagram-app-review.md) for
reviewer access, permission demonstrations, deletion evidence and separate
business and access verification. Publishing the app alone does not grant
Advanced Access.

---

## Architecture Reference

| Aspect | Instagram Login |
|--------|-----------------|
| Authorize URL | `https://api.instagram.com/oauth/authorize/` (the trailing slash keeps the login in the browser on an iPhone with the Instagram app installed) |
| Code exchange | `POST https://api.instagram.com/oauth/access_token`, then `GET https://graph.instagram.com/access_token` (long-lived, 60 days), then `GET https://graph.instagram.com/me` |
| Refresh | `GET https://graph.instagram.com/refresh_access_token` — the token alone, no app secret |
| Scopes | `instagram_business_basic`, `instagram_business_content_publish` |
| Facebook Page required | **No** |
| Account discovery | The profile supplies the account’s `user_id` and `username` and the app-scoped `id` used to match callbacks |
| Variables | `INSTAGRAM_APP_ID`, `INSTAGRAM_APP_SECRET`, `WEB_APP_URL` |
| Start routes | `POST /api/v1/workspaces/{ws}/accounts/connect`, `POST /api/v1/workspaces/{ws}/accounts/{account_id}/connect` |
| Callback route | `GET /auth/instagram-login/callback` |
| State | a row in `oauth_states`, one-shot, 15 minutes; a newer state for the same account retires the older one |
| Where the account lives | `ig_accounts` (`provider_account_ref` is the real Meta id; `state` is `active`, `reauth_required`, `disabled` or `moved`) |
| Where the token lives | `oauth_credentials`, provider `ig_login`, one row per account, replaced in place on a reconnect |

`ig_login_oauth` defines `AUTHORIZE_URL`, `TOKEN_URL`, `LONG_LIVED_URL`,
`REFRESH_URL` and `PROFILE_URL`. Every provider call goes through the
egress floor (`src/services/target/egress.py`) and none runs inside a database
transaction: the state is consumed and committed before Instagram is contacted,
so a failed attempt cannot be replayed. If permissions cannot be confirmed,
Storydump discards the response and leaves the saved connection untouched.
Instagram may still have issued access. Verify that separately before any
recovery decision. The saved status cannot establish that an earlier
connection still works at Instagram.

There is one flow, so there is no routing between flows: a deployment without
`INSTAGRAM_APP_ID` cannot connect an account at all.

---

## Related Documentation

- [`meta-callback-endpoints.md`](../operations/meta-callback-endpoints.md) — Meta's deauthorize and data-deletion callbacks
- [Meta Developer Docs: Instagram Login](https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/) — Official reference
