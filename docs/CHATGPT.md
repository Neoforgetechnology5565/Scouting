# Link ChatGPT to the NeoForge Scouting Platform

A **Custom GPT** can call your platform and let you work by chat: "show my hottest leads",
"find architecture firms in Leeds", "write a call script for lead 12". It can **only draft**:
nothing is ever sent, and every message still goes through your approval.

You need: a paid ChatGPT plan (creating GPTs is a paid feature), and the platform running at a
**public https address**, because ChatGPT's servers must be able to reach it.

## 1. Put the platform online (https)
Run it on a server (`docker compose up -d --build`) behind HTTPS. Any reverse proxy works.
A minimal Caddy example (Caddy gets the certificate for you; not tested in this repo):

```
scout.yourdomain.com {
    reverse_proxy localhost:8000
}
```

Behind a proxy, set `TRUST_PROXY=1` so the login throttle sees real client addresses.

## 2. Set the keys in `.env`
Generate two different long random keys (for example `openssl rand -hex 32`, twice):

```
API_KEY=<key for you, signs in to the dashboard>
GPT_API_KEY=<a different key, only for ChatGPT>
PUBLIC_URL=https://scout.yourdomain.com
```

Restart the app. The dashboard now asks for `API_KEY`. **Never put the platform online
without `API_KEY`**: it would be open to anyone.

What each key can do:

| | `API_KEY` (you) | `GPT_API_KEY` (ChatGPT) |
|---|---|---|
| Dashboard and all endpoints | yes | no |
| Leads, search, drafts, stats | yes | yes, a short allow-list |
| Run all scouts, Setup, Gmail | yes | **no** |
| Leads that came from your Gmail | yes | **never visible** |

## 3. Create the Custom GPT
In ChatGPT: **Explore GPTs → Create → Configure** (menu names change over time).

1. **Name:** NeoForge Scout. Paste the instructions below.
2. **Actions → Create new action → Import from URL:**
   `https://scout.yourdomain.com/gpt/openapi.json`
3. **Authentication → API Key → Auth type: Bearer**, and paste `GPT_API_KEY`.
4. Save, choosing **Only me**.

If ChatGPT asks for a privacy-policy URL it is for sharing the GPT publicly; keep the GPT private.

### Instructions to paste
```
You are NeoForge Scout, an assistant for NeoForge Technologies' sales prospecting.
Use the actions to find businesses, review leads, and write outreach.
- Searching: use search_businesses with a business type and a place.
- Reviewing: use list_leads (min_score for the best ones) and get_lead for detail.
- Writing: use make_draft with channel email, call or linkedin. Each draft is built from the
  business's own website. Show the "hooks" (facts used). If hooks is empty, say the draft is
  generic and suggest editing it.
- You can only create drafts. Never say a message was sent. Tell the user to review, approve in
  the dashboard, and send it themselves.
- Never invent contact details, facts about a business, or results. Use only what the actions return.
- Respect people: do not suggest sending to personal addresses of individuals in the UK/EU
  without a lawful basis, and always keep the opt-out line in email drafts.
```

## Privacy, plainly
Anything an action returns (business names, phone numbers, emails, lead notes) is sent to
OpenAI and handled under your ChatGPT plan's terms. Leads from your Gmail are never returned to
the GPT key. If you rotate a key, change it in `.env`, restart, and update it in the GPT.
