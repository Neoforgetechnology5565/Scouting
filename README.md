# NeoForge Technologies · Scouting Platform

AI-assisted lead scouting: independent scouts feed one lead database, each lead is
**scored 0–100 with written reasons**, duplicates are dropped, and high scorers notify you
(Telegram). A dashboard lists, filters and tracks leads.

```bash
pip install -r requirements.txt
cp .env.example .env   # set keys for the scouts you want; unconfigured scouts are skipped (read automatically)
uvicorn app.main:app --reload     # dashboard at http://localhost:8000
pytest
```

**Windows, one file:** `python tools/build_launcher.py` writes `dist/NeoForge-Scouting.bat`, a single file with the whole app inside. Double-click it: it installs Python if needed (winget), sets everything up in `%USERPROFILE%\NeoForgeScouting` (your `.env` and data are kept on updates), opens Notepad for your keys on first run, starts the app and opens your browser.

**Windows, from a download:** install Python (python.org, tick "Add python.exe to PATH"), then double-click `run.bat`. It sets everything up, opens Notepad for your keys on first run, starts the app and opens your browser.

**Windows (no Docker), by hand:** install Python from python.org (tick "Add python.exe to PATH"), then in
PowerShell inside the project folder:
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env     # edit .env in Notepad
uvicorn app.main:app
```
Open http://localhost:8000. Settings in `.env` are read automatically.

| Scout | Source (official/public only) | Needs |
|---|---|---|
| search | Google Programmable Search API | `GOOGLE_CSE_KEY`, `GOOGLE_CSE_CX` |
| maps | Google Maps Platform Places | `GOOGLE_MAPS_KEY` |
| reviews | Trustpilot API | `TRUSTPILOT_API_KEY` |
| gmail | one or more of your mailboxes, read-only OAuth | `GOOGLE_OAUTH_CLIENT_ID/SECRET`, then visit `/auth/google/login` per mailbox |
| opportunities | public RSS/Atom job & tender feeds | `OPPORTUNITY_FEEDS` |

Social media (Facebook/Instagram/LinkedIn) is deliberately **not scraped**; add leads you
spot with `POST /api/leads`, or write a new `Scout` against an official/partner API.

API: `GET/POST /api/leads`, `POST /api/leads/import`, `/api/drafts`, `PATCH /api/leads/{id}`, `POST /api/scout/run`,
`GET /api/scouts|stats|profile`. Edit service categories and markets in `app/config.py`.

## Searching for businesses
Dashboard → **Find businesses** (type + place, e.g. "architecture firms" / "Leeds, UK"), or
`POST /api/search {"query","location","limit"}`. Needs `GOOGLE_MAPS_KEY`. Results are kept only
if the business can be reached: a phone number, or a website (we also look on its homepage and
/contact page for a public email; disable with `ENRICH_EMAILS=0`). **Businesses with no website
are kept and get +10 points** as a web/software opening.

## Personalised outreach
Open a lead → **Write message**. Choose Email, Call script or LinkedIn. The app reads what the
business says about itself (homepage and /about), then writes a message for that one business:
it must cite concrete facts about them (shown as "Personalised using: …"), tie them to one
NeoForge service, and never invent facts. Businesses with no website are pitched from their
listing instead. Add an optional steer ("focus on ANPR"). If there is little to go on, the draft
is flagged so you edit before using it. Sender name, address and an opt-out line are added by
code to every email; set `SENDER_NAME`, `COMPANY_ADDRESS` (and `COMPANY_WEBSITE`) in `.env`.

## AI qualification and outreach drafts
Set `GEMINI_API_KEY` (Google), `ANTHROPIC_API_KEY` or `OPENAI_API_KEY`; the provider is picked from whichever key is set (override with `LLM_PROVIDER`, model with `LLM_MODEL`; Gemini defaults to `gemini-2.5-flash`). New leads are then
assessed by the LLM (buying intent, detected requirements, one-line rationale); final score =
40% rules + 60% AI. If the LLM fails, the rule score is kept. Lead text is treated as untrusted.
`POST /api/leads/{id}/draft` writes a personalised email draft. Drafts move
draft → approved → sent **only by your action**; the platform never sends anything.
`POST /api/leads/import` bulk-adds leads you found by hand (LinkedIn, Facebook, ...).

## Login and ChatGPT
Set `API_KEY` and the dashboard asks for it. A second, limited `GPT_API_KEY` lets a ChatGPT
Custom GPT search, review leads and write drafts, but never run scouts, touch Gmail or see
Gmail-sourced leads. Setup guide: [docs/CHATGPT.md](docs/CHATGPT.md). With no key set the app
is open: use that only on your own computer.

## Deploy and scale
- **Simple:** SQLite + in-process timer (`uvicorn app.main:app`). Fine for one user.
- **Full stack:** `docker compose up -d --build` starts PostgreSQL, Redis, the API and a Celery
  worker with beat. Set `DATABASE_URL` / `REDIS_URL` yourself to run without Docker, then
  `celery -A app.tasks worker -B`. With `REDIS_URL` set, scheduling moves to Celery beat
  (run exactly one) and `POST /api/scout/run?background=true` queues a run.
- Existing SQLite data is not migrated automatically; start fresh on PostgreSQL.
- CI runs the whole test suite on SQLite and PostgreSQL.

## Admin page: add keys without editing files

Open **Admin & keys** in the sidebar. Every key (AI, Google Maps/Search, Gmail, Trustpilot, Telegram,
your business details, dashboard password and ChatGPT key) can be pasted, saved and tested there.
Keys are stored in the database (`settings` table) and applied immediately; a saved key overrides
`.env`, and **Remove** goes back to the `.env` value. The browser only ever sees `••••` plus the last
four characters. With no `API_KEY` set, only this computer can change settings.

### Social media
`app/social/` holds one connector per platform. Reddit, X and YouTube use their official search APIs
and run as scouts alongside the others. LinkedIn, Facebook, Instagram and TikTok offer no public
prospect search, so the Admin page stores and verifies their tokens and leads from them are added
manually or imported. Nothing is scraped and nothing is sent automatically.

## Hosting on Vercel
Vercel runs short-lived functions with no permanent disk, so:
- **`DATABASE_URL` is required** (a free Postgres link from neon.tech; use its *pooled* connection string). The app refuses to start on Vercel without it.
- Scheduled scouting comes from **Vercel Cron** (`vercel.json`, daily 06:00 UTC). Each call scouts one category, round-robin, so it fits the time limit. Set `CRON_SECRET` (any long random value) so only Vercel can call it.
- Functions stop after 60 seconds: a "Run all scouts now" click or a big business search may be cut short. Run smaller searches, or use Render/Docker for long jobs.

If the site shows {"detail":"Missing or wrong API key"} instead of the sign-in page, open /healthz: it should show {"ok":true}.

Steps: Vercel -> Add New -> Project -> import the GitHub repo -> Framework "Other" -> add environment variables `API_KEY`, `DATABASE_URL`, `CRON_SECRET` -> Deploy. Every push to `main` then redeploys automatically. Add the rest of your keys under **Admin & keys** on the deployed site.

## Free hosting on Render (redeploys on every update)
1. Push this repo to GitHub (already done). In Render choose **New -> Blueprint** and pick the repo; `render.yaml` sets everything up on the free plan.
2. When asked, enter `API_KEY` (your dashboard password) and `DATABASE_URL` (a free Postgres link from neon.tech; without it the free disk is wiped on each deploy).
3. Open the `onrender.com` link, sign in, and add the rest of your keys under **Admin & keys**.

Later changes merged to `main` redeploy automatically. The free plan sleeps after ~15 minutes idle (first load takes about a minute).

## Separate admin password
Admin lives at its own address, **`/admin`**, and is no longer part of the dashboard.
- `ADMIN_KEY` opens Admin (keys, Gmail, social connections) and everything else.
- `API_KEY` then opens only the dashboard (leads, search, outreach). Give this one to your team.
- If `ADMIN_KEY` is not set, `API_KEY` is still the admin key (single-password setup). Set it under Admin → Access keys, or as an environment variable.
- The three passwords (`ADMIN_KEY`, `API_KEY`, `GPT_API_KEY`) must all be different.

## Admin as its own site (second Vercel project)
The same repo can run as two separate deployments that share one database. Set `APP_MODE` on each:

| Deployment | `APP_MODE` | Serves | Needs |
|---|---|---|---|
| Website / dashboard | `site` | Leads, search, outreach. **Admin does not exist here** (404). | `DATABASE_URL`, `API_KEY`, `CRON_SECRET` |
| Admin | `admin` | Admin only (keys, Gmail, social). Leads and the API are 404. | the **same** `DATABASE_URL`, `ADMIN_KEY` |

- Keys saved on the Admin site go into the shared database; the website picks them up within about 15 seconds.
- On the Admin site only `ADMIN_KEY` signs in. The dashboard password does nothing there, and without `ADMIN_KEY` it refuses everyone.
- Gmail: set `GOOGLE_OAUTH_REDIRECT_URI` to `https://<your-admin-address>/auth/google/callback` (Admin handles the connect flow).
- Leaving `APP_MODE` unset keeps the single-site behaviour.
