# Quick Start

Storydump is a **hosted service**. We operate one deployment and provision
tenants on it — there is no instance for you to install, and this guide will
not ask you to create a bot, a database, or a Meta app.

Pick the path that matches why you are here.

---

## I want to use Storydump

Setup and Story review are available on the web. Start in **Queue** when a
Story is waiting for your decision. Telegram review cards are optional.

Join the waitlist at [storydump.app](https://storydump.app) if you need
access. Open your invitation or the link to claim your spot, sign in with
Google, and verify your email if asked.

If you joined as a member, choose the workspace you joined and go straight
to **Queue** to review waiting Stories. Ask a workspace owner or admin to
connect Instagram or change the posting schedule.

If you're setting up a workspace, choose it or create a new one, then
follow these steps.

1. In **Settings › Connections**, choose **Connect Instagram** for a supported
   professional account. If Storydump offers **Use my past posts as a content
   source**, it starts On for a new connection. Choose whether to reuse
   eligible media from your own past feed posts, then select **Continue to
   Instagram**. On Instagram's screen, review the account access and content
   publishing permissions. Reconnecting keeps your saved past-posts setting.
2. If past posts are off or unavailable, connect Google Drive read-only
   under **Settings › Connections** and choose **Add folder** for a folder
   with eligible photos or videos. Check **Posting mix** and your schedule
   and time zone under **Settings › Publishing**. On **Overview**, check your
   sources and how much content is available. A scheduled check may find
   no eligible media.
3. Check **Queue** for Stories awaiting a decision. If the **All** view is
   empty, it shows the next scheduled check when available.
   With **Post to Instagram for me** off, post it in Instagram yourself
   and choose **Posted myself** afterward. With direct publishing on,
   **Approve** requests publication when offered. Approval rules can also
   decide without a tap. **Dry Run Mode** simulates API publishing.
   **Pause Posting** holds new scheduled checks.

| To … | Where |
|------|-------|
| Approve, skip or reject a story | The card in your Telegram group, or **Queue** on the web |
| See what is scheduled and what posted | **Queue** and **Calendar** on the web |
| See imported media | **Library** |
| Pause or resume posting | Settings › Publishing → **Pause Posting** |
| Change frequency, hours, time zone | Settings › Publishing → the Posting Schedule card |
| Add, reconnect or remove an Instagram account | Settings › Connections |
| Invite or remove people | Settings › Team → Members |

The bot answers `/start` links the web hands you (linking your Telegram,
adding a group). It does not serve typed commands.

---

## I want to work on Storydump

You need a development environment, not a deployment:

- **[dev-environment-setup.md](dev-environment-setup.md)** — local setup:
  virtualenv, dependencies, a local database, the environment files.
- **[testing-guide.md](testing-guide.md)** — how the suite is organized, what
  needs a PostgreSQL, and how to run it.

The worker (`python -m src.main`) posts to Instagram for whatever database it
is pointed at, and several `storydump` verbs write, so never point a local
process at production.

The developer's console is the `storydump` CLI — a client of the API under
your own token (Settings › API tokens), not a database connection:

```bash
pip install -e '.[cli]'
storydump login                 # paste the token; scripts and CI set STORYDUMP_TOKEN instead
storydump whoami
storydump floating --watch      # approved stories waiting to post
storydump story <intent_id>     # one story's whole timeline
storydump health
storydump doctor
```

`storydump --help` lists every verb by section.

A local environment is for development and tests. It is not a second production
system, and nothing about it is a supported way to run the product.

---

## I operate Storydump

Operator runbooks are separate from both paths above:

- **[cloud-deployment.md](cloud-deployment.md)** — the hosted deployment
  (Railway services, Neon database, environment).
- **[deployment.md](deployment.md)** — the deployment checklist.
- **[deployment-options.md](deployment-options.md)** — how deploys reach
  production, and the multitenancy model.
- **[instagram-login-setup.md](instagram-login-setup.md)** — the Instagram
  Login path for the app we operate.

---

## Troubleshooting

**A `/start` link did nothing** — the links are one-shot and last 15 minutes,
and the bot stays silent when it refuses one. Mint a fresh link from Settings ›
Connections. To add a group, your own Telegram must be linked first.

**No review appears** — check **Overview** for the account and sources, and
**Library** for imported media. An item there may still be ineligible
for a particular check: choose an account in the Library to see what it can use
now, and tick the box under it to list only that. If you use Telegram, confirm
that the group is listed under Settings › Connections and check the web Queue
for any waiting Story.

**An Instagram account reads "Reconnect needed"** — Instagram stopped accepting
the stored token. Press **Reconnect Instagram** on that row under Settings ›
Connections.

**Google Drive reads "Access expired — reconnect"** — reconnect it under
Settings › Connections; the folders stay.

**Something looks wrong in the product itself** — open an issue in this
repository with what you did, what you expected, and what happened.
