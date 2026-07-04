<div align="center">

# Multi‑Agent QA Orchestrator

**Point it at a URL, a test plan, or a GitHub repo — six AI agents write the tests, run them in a real browser, judge every result, tell you *why* things failed and *how* to fix them, and hand you a shareable report.**

Autonomous, end‑to‑end functional QA for web apps — powered by an LLM brain and Playwright.

`FastAPI` · `Playwright` · `OpenAI (any compatible gateway)` · `Supabase` · `Local fallback storage`

</div>

---

## See it in Action

**QA Copilot Demo** — Watch how the AI orchestrator automatically identifies issues, runs tests, and provides root cause analysis:

<video src="https://github.com/sakshammhere/QA-Agent-System/raw/main/outputs/demo_video/qa_copilot_demo.mp4" controls="controls" muted="muted" style="max-height:640px; width:100%;">
</video>

*(You can also find the raw video at [`outputs/demo_video/qa_copilot_demo.mp4`](outputs/demo_video/qa_copilot_demo.mp4))*

---

## Why it's different

Most "AI testing" tools stop at generating test *ideas*. This one closes the loop:

1. **Understands** what to test — from a document, a live site crawl, or a repo's source.
2. **Writes** concrete, DOM‑grounded test cases (steps target elements that actually exist).
3. **Runs** them in a **real Chromium browser** with self‑healing selectors, smart waits and retries.
4. **Judges** each result with an LLM‑as‑judge (PASS / FAIL / BLOCKED + severity).
5. **Explains** every failure in plain English — **root cause + a concrete suggested fix**.
6. **Delivers** a polished report (Excel / CSV / JSON / HTML / **PDF**), a share link, a status badge, trends, and a chat Copilot to dig deeper.

No mocks. If the model can't do it, the run fails loudly with an actionable message.

---

## Feature tour

### Test *anything*, four ways
| Mode | What you give it | What happens |
|------|------------------|--------------|
| **Test a site** | Just a URL | Crawls the site (Quick/Standard/Deep), writes a full suite, and runs it — one click. |
| **Upload** | `pdf · docx · csv · xlsx · txt · json` | Auto‑detects the format, extracts scenarios, generates & runs. |
| **Paste plan** | Free‑text scenarios | Turns prose into structured, executable cases. |
| **GitHub** | Public or private repo | **With a URL →** live browser tests. **Without →** a deep **AI code review** (bugs, security, missing tests). |

### Real, reliable execution
- **Real Chromium** via Playwright (or deterministic **simulate** mode for offline demos).
- **Self‑healing selectors**, **smart waits**, and configurable **retries**.
- **Parallel execution** across N browsers; optional **Firefox / WebKit**.
- **Multi‑role / multi‑environment** runs (Dev, Admin, Super Admin…) each with its own URL + login, with **session reuse** across cases.

### Understand every result
- **AI diagnosis** on failures: *why it failed* + *how to fix it*, grounded in the execution trace.
- **Step‑by‑step timeline** — each action rendered with pass/fail status and details.
- **Network & console viewer** — failed requests and browser errors captured live, in‑app.
- Downloadable **Playwright trace** (`.zip`) with a one‑click **"Open in Trace Viewer"**, plus **run video** (`.webm`).
- **Export a runnable Playwright script** (Python) for any test case.

### Extra automated checks (opt‑in per run)
- **Smoke sweep** — every discovered page loads cleanly.
- **Accessibility** — WCAG 2 A/AA via **axe‑core**.
- **Visual regression** — pixel diff vs a stored baseline.

### Reports & sharing
- One result set → **Excel, CSV, JSON, HTML, and PDF**.
- **Customizable reports**: pick & reorder columns, save named templates.
- **Public share links** (no sign‑in to view), **email delivery** (SMTP), and an embeddable **status badge** (`✓ 12/15 passing`) for your README.
- **Trends dashboard**: pass‑rate over time, run comparison, and overall KPIs.

### Productivity
- **Saved suites** — save a run's source, target, checks and report options; re‑run in one click.
- **Scheduled runs** — re‑run a saved configuration hourly → weekly.
- **In‑app AI Copilot** — ask about results, explain a failure, summarize a run, customize columns, toggle checks, or **write & run tests from a plain‑English description** ("test that login works and wrong passwords error on myapp.com"). It always confirms before changing anything.
- **Instant Settings & Reports** — status and history are cached per user and rendered instantly (optimistically), then refreshed in the background. No empty‑then‑populate flicker, no manual refresh.

### Accounts & security
- **Multi‑user** email/password auth with verification (Supabase); each user sees only their own runs, credentials, reports and suites via **Row‑Level Security**.
- **Bring your own OpenAI key** — set it in **Settings** (encrypted at rest); works with any OpenAI‑compatible gateway via a custom **Base URL**. You're prompted for a key if you try to run without one.
- **Saved credentials** with passwords **encrypted at rest**.
- Runs fail fast with clear messages on an expired key / exhausted quota (no silent hangs).

---

## Architecture — six agents + a crawler

| # | Agent | File | Job | LLM? |
|---|-------|------|-----|:---:|
| 1 | Document Understanding | `agents/document_agent.py` | plan/text → scenarios (dual‑mode intake) | ✅ |
| — | Crawler | `agents/crawler_agent.py` | bounded, same‑origin BFS site discovery | — |
| 2 | Test Case Generator | `agents/test_generator.py` | scenarios → cases (allow‑list gated) | ✅ |
| 3 | Execution | `agents/executor.py` | real Playwright / simulate, per‑role login | — |
| 4 | Result Capture | `agents/result_capture.py` | logs, screenshots, console & network errors | — |
| 5 | Bug Analyzer | `agents/bug_analyzer.py` | LLM‑as‑judge + root cause & suggested fix | ✅ |
| 6 | Report Generator | `agents/report_generator.py` | pandas → Excel/CSV/JSON/HTML (+PDF on demand) | — |
| + | Smoke sweep | `agents/smoke_agent.py` | every crawled page loads cleanly | — |
| + | Accessibility | `agents/a11y_agent.py` | WCAG 2 A/AA via axe‑core | — |
| + | Visual regression | `agents/visual_agent.py` | pixel diff vs baseline | — |
| + | Code review | `agents/code_reviewer.py` | AI review of a GitHub repo's source | ✅ |

Orchestrated by `core/pipeline.py`; shared data contracts live in `utils/schemas.py`. Backend services add sharing (`share.py`), email (`email_svc.py`), scheduled runs (`scheduler.py`), saved suites (`suites.py`), per‑user settings (`user_settings.py`) and encryption (`crypto.py`).

```
  ┌──────────┐   ┌──────────┐   ┌───────────┐   ┌───────────┐   ┌────────────┐   ┌───────────┐
  │ Intake   │──▶│ Generate │──▶│ Execute   │──▶│ Capture   │──▶│ Judge      │──▶│ Report    │
  │ doc/url/ │   │ DOM‑     │   │ real      │   │ logs/net/ │   │ PASS/FAIL  │   │ xlsx/csv/ │
  │ repo     │   │ grounded │   │ browser   │   │ console   │   │ + AI fix   │   │ json/html │
  └──────────┘   └──────────┘   └───────────┘   └───────────┘   └────────────┘   │ /pdf +    │
                                                                                   │ share     │
                                                                                   └───────────┘
```

---

## Quick start

### Windows (PowerShell)

```powershell
# 1. Create and activate the virtual environment
python -m venv .venv
.venv\Scripts\Activate.ps1

# 2. Install dependencies
pip install -r requirements.txt

# 3. Install Playwright browser (for real browser execution)
python -m playwright install chromium

# 4. Copy the env template and fill in your values (LLM key can also be set in the UI)
Copy-Item .env.example .env

# 5. Start the server
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8090
```

### macOS / Linux (bash)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium

cp .env.example .env

python -m uvicorn backend.main:app --host 127.0.0.1 --port 8090
```

Then open:
- **Landing page** → http://127.0.0.1:8090/landing
- **App (sign in / sign up)** → http://127.0.0.1:8090

Sign in (or create an account) → **Settings → add your OpenAI key** → pick a mode (Test a site / Upload / Paste plan / GitHub) → add environments if needed → **Run QA**.

> **Note (Windows):** If you see `Unable to copy venvlauncher.exe` during `python -m venv .venv`, it is a cosmetic Python 3.14 bug — the venv is created correctly and works fine.  
> **Note:** Don't use `--reload` for real runs — the file watcher can restart the server mid-run and drop in-flight jobs.



---

## Configuration (`.env`)

The LLM brain is **required**. Every signed-in user supplies their own key in **Settings**; it is encrypted at rest and is never read from `.env`.

```ini
# --- LLM model selection (users set their own key and optional Base URL in Settings) ---
OPENAI_MODEL=gpt-5.5                           # QA pipeline model
OPENAI_COPILOT_MODEL=gpt-5.5                   # Copilot model
# OPENAI_FALLBACK_MODELS=                       # optional comma-separated fallback chain
# OPENAI_TEMPERATURE=0
# GITHUB_REVIEW_MAX_FILES=40                   # code-review depth

# --- GitHub OAuth (only to test PRIVATE repos) ---
# GITHUB_OAUTH_CLIENT_ID=...
# GITHUB_OAUTH_CLIENT_SECRET=...
# GITHUB_OAUTH_CALLBACK=http://127.0.0.1:8090/api/auth/github/callback

# --- Supabase (multi-user accounts, history, credentials, suites) ---
# Set these to enable Supabase. Without it, the app falls back to local storage.
# SUPABASE_URL=...
# SUPABASE_ANON_KEY=...
# QA_SECRET_KEY=...                            # server key used to encrypt secrets at rest

# --- Optional: keep artifacts out of a synced folder (OneDrive/Dropbox can strip write perms) ---
# QA_OUTPUT_DIR=/absolute/path/outside/onedrive

# --- Optional: email report links (Share → Email) ---
# SMTP_HOST= SMTP_PORT= SMTP_USER= SMTP_PASSWORD= SMTP_FROM=
# APP_BASE_URL=http://127.0.0.1:8090           # used to build share links in emails

# --- Optional: execution & generation tuning (also per-run in the UI) ---
# QA_CRAWL_PAGES=12   QA_CRAWL_DEPTH=2          # deep-crawl bounds
# QA_SMOKE_PAGES=15   QA_A11Y_PAGES=8   QA_VISUAL_PAGES=8   QA_VISUAL_THRESHOLD=0.01
# QA_BROWSER=chromium QA_PARALLEL=1             # firefox|webkit ; N parallel browsers
# QA_TRACE=false      QA_VIDEO=false            # capture trace / video by default
# QA_RETRIES=2        QA_SELF_HEAL=true         # reliability knobs
# QA_SCHEDULER=true                             # background scheduler for scheduled runs
```

The fallback chain tries `OPENAI_MODEL` first, then each model in `OPENAI_FALLBACK_MODELS`; if all fail, the run stops with a clear error.

### Sign in with GitHub (private repos)
Create an OAuth App at **GitHub → Settings → Developer settings → OAuth Apps → New**:
- **Homepage URL**: `http://127.0.0.1:8090`
- **Authorization callback URL**: `http://127.0.0.1:8090/api/auth/github/callback`

Put the Client ID/Secret in `.env`. In the app's **GitHub** tab, public repos run instantly; private repos prompt **Sign in with GitHub**, and Run unlocks once access is granted. Connected users also get a **dropdown of their repositories**.

---

## Accounts & per‑user data (Supabase)

With Supabase configured the app is a multi‑user product:
- Email/password signup with **verification** (link, or a 6‑digit code with custom SMTP).
- A **`profiles`** table, plus per‑user **`qa_runs`** (history), **`qa_credentials`** (encrypted logins), **`qa_settings`** (encrypted OpenAI key + base URL) and **`qa_suites`** (saved run configs).
- **Row‑Level Security** so each user only ever sees their own rows.

If Supabase isn't configured, everything **falls back to local files** so it still runs out of the box. Never commit `.env`.

---

---

## Selected API

| Method & path | Purpose |
|---|---|
| `POST /api/run` | Start a run (mode, environments, checks, crawl scope, report options). |
| `GET  /api/status/{job_id}` | Live progress + summary. |
| `GET  /api/report/{job_id}?fmt=xlsx\|csv\|json\|html\|pdf` | Download a report (PDF rendered on demand). |
| `GET  /api/history` | The signed‑in user's run history. |
| `GET/POST/DELETE /api/suites` | List / save / delete saved suites. |
| `GET/POST/DELETE /api/credentials` | Saved environment logins (encrypted). |
| `GET/POST/DELETE /api/settings/openai` | Manage the per‑user OpenAI key + base URL. |
| `POST /api/share` · `GET /api/shared/{token}/report` | Public share links. |
| `GET  /api/shared/{token}/badge.svg` | Embeddable status badge. |
| `POST /api/copilot` | Chat Copilot (answers + confirmable actions). |
| `GET  /api/artifact/{job_id}/{trace\|video}` | Download Playwright trace / run video. |

---

## Report columns
`Test ID · Module · Priority · Type · Role · Environment · Test Scenario · Description · Preconditions · Acceptance Criteria · Test Data Used · Steps Performed · Step Details · Expected Result · Actual Result · Status · Severity · Remarks · Root Cause · Suggested Fix · Error · Screenshot`

Excel gets a `QA Report` sheet, one sheet per role, and a `Summary` sheet. Screenshots are embedded into Excel/HTML and offered as a per‑run ZIP (no loose files on disk). Outputs land in `outputs/`.

---

## How reliability is engineered
- Temperature‑0, **JSON‑only** model output.
- A validation gate (`ALLOWED_ACTIONS`) that drops hallucinated steps.
- A **multi‑model fallback chain**, with fast, classified failures (expired key / quota / rate limit) instead of silent hangs.
- Deterministic fallbacks at the browser boundary (simulate mode; CSV report if Excel libs are missing).
- Self‑healing selectors, smart waits, and retries in the executor.

---

## Project layout
```
qa-agent-system/
  backend/            FastAPI app, routes, job manager, services
    services/         auth, supabase, storage, share, email, scheduler,
                      suites, user_settings, crypto, copilot, github_auth
  core/               llm brain (fallback chain), pipeline orchestrator
  agents/             six agents + crawler + smoke/a11y/visual/code-review
  parsers/            multi-format document parser + auto-detect
  utils/              schemas (data contracts) + prompts
  frontend/           web UI (HTML/CSS/JS) + public shared report page
  outputs/            reports, logs, screenshots, local fallbacks
  tests/              fixtures + smoke test
```

---

<div align="center">

**Built to make QA effortless.** Point it at your app and let the agents do the rest.

</div>
