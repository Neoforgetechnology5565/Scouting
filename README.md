# NeoForge Scouting Platform

AI-assisted lead scouting: independent scouts feed one lead database, each lead is
**scored 0–100 with written reasons**, duplicates are dropped, and high scorers notify you
(Telegram). A dashboard lists, filters and tracks leads.

```bash
pip install -r requirements.txt
cp .env.example .env   # set keys for the scouts you want; unconfigured scouts are skipped
set -a; . ./.env; set +a
uvicorn app.main:app --reload     # dashboard at http://localhost:8000
pytest
```

| Scout | Source (official/public only) | Needs |
|---|---|---|
| search | Google Programmable Search API | `GOOGLE_CSE_KEY`, `GOOGLE_CSE_CX` |
| maps | Google Maps Platform Places | `GOOGLE_MAPS_KEY` |
| reviews | Trustpilot API | `TRUSTPILOT_API_KEY` |
| gmail | one or more of your mailboxes, read-only OAuth | `GOOGLE_OAUTH_CLIENT_ID/SECRET`, then visit `/auth/google/login` per mailbox |
| opportunities | public RSS/Atom job & tender feeds | `OPPORTUNITY_FEEDS` |

Social media (Facebook/Instagram/LinkedIn) is deliberately **not scraped**; add leads you
spot with `POST /api/leads`, or write a new `Scout` against an official/partner API.

API: `GET/POST /api/leads`, `PATCH /api/leads/{id}`, `POST /api/scout/run`,
`GET /api/scouts|stats|profile`. Edit service categories and markets in `app/config.py`.
Outreach is never sent automatically. Roadmap: LLM qualification, PostgreSQL/Celery, outreach drafts with approval.
