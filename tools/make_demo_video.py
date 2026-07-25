"""Produce a narrated product-demo MP4 of the QA Copilot app.

Pipeline:
  1. Generate a professional male voiceover per scene via the OpenAI-compatible
     gateway (TTS, voice=onyx) configured in .env — never prints secrets.
  2. Drive the LIVE app (http://127.0.0.1:8090) with Playwright, recording a
     1920x1080 video. Each scene is held for exactly its narration duration so
     audio and video stay in sync.
  3. Concatenate the scene audio and mux it over the recording with ffmpeg to
     produce the final MP4.

Run:  ~/qa-agent-venv/bin/python tools/make_demo_video.py
Env override: DEMO_EMAIL / DEMO_PASSWORD / QA_BASE_URL
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.request
import urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "outputs", "demo_video")
AUD = os.path.join(OUT, "audio")
RAW = os.path.join(OUT, "raw")
FINAL = os.path.join(OUT, "qa_copilot_demo.mp4")

APP_URL = os.environ.get("QA_BASE_URL", "http://127.0.0.1:8090/")
EMAIL = os.environ.get("DEMO_EMAIL", "guptasaksham0301@gmail.com")
PASSWORD = os.environ.get("DEMO_PASSWORD", "Saksham@12345")
VW, VH = 1920, 1080

VOICE = os.environ.get("DEMO_VOICE", "onyx")  # natural male voice
TTS_MODEL = os.environ.get("DEMO_TTS_MODEL", "gpt-4o-mini-tts")
TTS_INSTRUCTIONS = (
    "Speak as a confident, warm male product narrator for a polished software "
    "demo video. Clear American English, natural pacing, professional and "
    "engaging — not robotic. Slight enthusiasm on benefits."
)


# --------------------------------------------------------------------------- env
def load_env(path: str = None) -> dict:
    path = path or os.path.join(ROOT, ".env")
    env = {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                m = re.match(r"\s*([A-Za-z0-9_]+)\s*=\s*(.*)\s*$", line)
                if not m:
                    continue
                k, v = m.group(1), m.group(2).strip()
                if v and v[0] in "\"'" and v[-1] == v[0]:
                    v = v[1:-1]
                env[k] = v
    except FileNotFoundError:
        pass
    return env


_ENV = load_env()
BASE = (_ENV.get("openai_base_url") or _ENV.get("OPENAI_BASE_URL") or "").rstrip("/")
KEY = _ENV.get("openai_api_key") or _ENV.get("OPENAI_API_KEY") or ""


# --------------------------------------------------------------------------- tts
def tts(text: str, dest: str) -> None:
    body = json.dumps(
        {
            "model": TTS_MODEL,
            "voice": VOICE,
            "input": text,
            "instructions": TTS_INSTRUCTIONS,
            "response_format": "mp3",
        }
    ).encode()
    req = urllib.request.Request(
        f"{BASE}/audio/speech",
        data=body,
        method="POST",
        headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = resp.read()
    with open(dest, "wb") as fh:
        fh.write(data)


def duration_of(path: str) -> float:
    out = (
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                path,
            ]
        )
        .decode()
        .strip()
    )
    try:
        return float(out)
    except ValueError:
        return 0.0


# ------------------------------------------------------------------ visual helpers
def js_scroll(page, to_y: int, ms: int = 900):
    """Smoothly scroll the main content area (or window) to an absolute y."""
    page.evaluate(
        """([y, ms]) => {
            const el = document.scrollingElement || document.documentElement;
            const start = el.scrollTop, delta = y - start, t0 = performance.now();
            return new Promise(res => {
              function step(now){
                const p = Math.min(1, (now - t0) / ms);
                const e = 1 - Math.pow(1 - p, 3);
                el.scrollTop = start + delta * e;
                if (p < 1) requestAnimationFrame(step); else res();
              }
              requestAnimationFrame(step);
            });
        }""",
        [to_y, ms],
    )


def scroll_to(page, selector: str, block: str = "center"):
    """Smoothly bring an element into view — robust across layout changes."""
    page.evaluate(
        """([sel, block]) => {
            const el = document.querySelector(sel);
            if (el) el.scrollIntoView({behavior: 'smooth', block: block});
        }""",
        [selector, block],
    )


def scroll_by(page, dy: int):
    page.evaluate(
        "(dy) => { (document.scrollingElement||document.documentElement).scrollBy({top: dy, behavior:'smooth'}); }",
        dy,
    )


def scroll_top(page):
    page.evaluate(
        "() => { (document.scrollingElement||document.documentElement).scrollTo({top:0, behavior:'smooth'}); }"
    )


def ensure_step1_open(page):
    """The 'Choose a workflow' accordion collapses after a pick — re-open it."""
    page.evaluate("""() => {
            const s = document.querySelector('.step[data-step="1"]');
            if (s && s.classList.contains('collapsed')) {
                const h = s.querySelector('.step-head');
                if (h) h.click();
            }
        }""")


def ensure_section_open(page, selector: str):
    page.evaluate(
        """(sel) => {
            const s = document.querySelector(sel);
            if (s && s.classList.contains('collapsed')) {
                const h = s.querySelector('.ov-sect-head, .step-head, .panel-head');
                if (h) h.click();
            }
        }""",
        selector,
    )


def redact_openai_url(page):
    """Blur the firm-specific OpenAI gateway URL shown in Settings > Connections."""
    page.evaluate(r"""() => {
            document.querySelectorAll('#openaiHint code').forEach(c => {
                if (/https?:\/\//.test(c.textContent || '')) {
                    c.style.filter = 'blur(6px)';
                    c.style.padding = '0 6px';
                    c.style.borderRadius = '4px';
                    c.style.background = 'rgba(255,255,255,0.06)';
                    c.style.userSelect = 'none';
                }
            });
        }""")


def do_login(page):
    safe(lambda: page.fill("#loginEmail", EMAIL))
    page.wait_for_timeout(400)
    safe(lambda: page.fill("#loginPassword", PASSWORD))
    page.wait_for_timeout(400)
    safe(lambda: page.click("#loginBtn"))
    safe(lambda: page.wait_for_selector("#appView:not(.hidden)", timeout=25000))
    page.wait_for_timeout(1200)


def ensure_logged_in(page):
    """Return to the app origin and log in if the session was lost."""
    safe(lambda: page.goto(APP_URL, wait_until="domcontentloaded"))
    page.wait_for_timeout(1400)
    try:
        if page.is_visible("#loginEmail"):
            do_login(page)
    except Exception:  # noqa: BLE001
        pass


def safe(fn):
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 - a scene hiccup must not kill the film
        print(f"   (scene action warning: {type(exc).__name__}: {exc})")


# --------------------------------------------------------- report / jira assets
def pick_report():
    """Pick a rich spec test-case report (HTML) to walk through on screen."""
    import glob

    pref = os.path.join(ROOT, "outputs", "reports", "report_d498affc853e.html")
    if os.path.exists(pref):
        return pref
    cands = []
    for f in glob.glob(os.path.join(ROOT, "outputs", "reports", "*.html")):
        try:
            txt = open(f, encoding="utf-8", errors="ignore").read()
        except Exception:  # noqa: BLE001
            continue
        if "Test Case ID" in txt and "Module" in txt:
            cands.append((os.path.getsize(f), f))
    if cands:
        cands.sort(reverse=True)
        return cands[0][1]
    hs = glob.glob(os.path.join(ROOT, "outputs", "reports", "*.html"))
    return max(hs, key=os.path.getmtime) if hs else None


def _jira_badge(t: str) -> str:
    tl = (t or "").lower()
    if tl == "epic":
        return "#8b5cf6"
    if tl == "story":
        return "#22c55e"
    if tl in ("bug",):
        return "#ef4444"
    return "#3b82f6"


def _cat_of(summary: str) -> str:
    m = re.match(r"\s*\[([^\]]+)\]", summary or "")
    return m.group(1).strip() if m else ""


def _cat_color(cat: str) -> str:
    return {
        "smoke": "#f0b429",
        "security": "#ef4444",
        "ui": "#06b6d4",
        "authorization": "#a855f7",
        "non-functional": "#14b8a6",
        "functional": "#3b82f6",
        "positive": "#22c55e",
        "negative": "#f97316",
        "boundary": "#eab308",
    }.get((cat or "").lower(), "#64748b")


def render_jira_html(pk: str, base: str, rows, epics: int) -> str:
    total = len(rows)
    cats = {}
    for r in rows:
        c = _cat_of(r["summary"])
        if c:
            cats[c] = cats.get(c, 0) + 1
    chips = "".join(
        f'<span class="chip" style="border-color:{_cat_color(c)};color:{_cat_color(c)}">'
        f"{c} · {n}</span>"
        for c, n in sorted(cats.items(), key=lambda kv: -kv[1])
    )
    third = (
        f'<div class="stat"><b>{len(cats)}</b><span>categories covered</span></div>'
        if cats
        else f'<div class="stat"><b>{epics}</b><span>module epics</span></div>'
    )
    items = []
    for r in rows:
        cat = _cat_of(r["summary"])
        color = _cat_color(cat) if cat else _jira_badge(r["type"])
        label = cat or r["type"]
        clean = re.sub(r"^\s*\[[^\]]+\]\s*", "", r["summary"])
        pr = f'<span class="pri">{r["priority"]}</span>' if r["priority"] else ""
        st = f'<span class="st">{r["status"]}</span>' if r["status"] else ""
        items.append(
            f'<div class="row"><span class="key">{r["key"]}</span>'
            f'<span class="badge" style="background:{color}">{label}</span>'
            f'<span class="sum">{clean}</span>{pr}{st}</div>'
        )
    body = "\n".join(items)
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>Test cases created in JIRA · {pk}</title>
<style>
  :root {{ color-scheme: dark; }}
  * {{ box-sizing: border-box; }}
  body {{ margin:0; font-family: -apple-system, 'Segoe UI', Roboto, sans-serif;
    background: radial-gradient(1200px 600px at 20% -10%, #1b2a4a 0%, #0b1220 55%, #070b14 100%);
    color:#e6edf7; padding:48px 60px; }}
  .head {{ display:flex; align-items:center; gap:16px; margin-bottom:10px; }}
  .jlogo {{ width:44px; height:44px; border-radius:10px; background:#2684ff;
    display:flex; align-items:center; justify-content:center; font-weight:800; font-size:22px; color:#fff; }}
  h1 {{ font-size:30px; margin:0; letter-spacing:-.02em; }}
  .sub {{ color:#93a4bf; margin:6px 0 22px; font-size:16px; }}
  .stats {{ display:flex; gap:14px; margin-bottom:18px; flex-wrap:wrap; }}
  .stat {{ background:rgba(255,255,255,.05); border:1px solid rgba(255,255,255,.08);
    border-radius:14px; padding:16px 22px; min-width:150px; }}
  .stat b {{ display:block; font-size:30px; }}
  .stat span {{ color:#93a4bf; font-size:13px; }}
  .chips {{ display:flex; flex-wrap:wrap; gap:8px; margin-bottom:24px; }}
  .chip {{ font-size:12px; font-weight:700; padding:4px 12px; border-radius:20px;
    border:1px solid; background:rgba(255,255,255,.03); }}
  .list {{ display:flex; flex-direction:column; gap:8px; }}
  .row {{ display:flex; align-items:center; gap:14px; background:rgba(255,255,255,.04);
    border:1px solid rgba(255,255,255,.07); border-radius:12px; padding:13px 18px; }}
  .key {{ font-family: ui-monospace, monospace; color:#8fb7ff; font-weight:700; min-width:96px; }}
  .badge {{ color:#fff; font-size:12px; font-weight:700; padding:3px 10px; border-radius:20px; min-width:76px; text-align:center; }}
  .sum {{ flex:1; font-size:15px; }}
  .pri {{ color:#f0b429; font-size:12px; }}
  .st {{ color:#93a4bf; font-size:12px; border:1px solid rgba(255,255,255,.14); padding:2px 10px; border-radius:20px; }}
</style></head><body>
  <div class="head"><div class="jlogo">J</div>
    <div><h1>Test cases created in JIRA</h1></div></div>
  <div class="sub">Project <b>{pk}</b> — designed automatically by QA Copilot from a requirements document.</div>
  <div class="stats">
    <div class="stat"><b>{total}+</b><span>test cases created</span></div>
    {third}
    <div class="stat"><b>Live</b><span>ready to assign &amp; track</span></div>
  </div>
  <div class="chips">{chips}</div>
  <div class="list">
{body}
  </div>
</body></html>"""


def build_jira_showcase():
    """Fetch real issues from the connected JIRA project and render a showcase
    page. Read-only. Returns the HTML path, or None if unavailable."""
    import urllib.parse

    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    # crypto/jira read config from the environment — mirror .env (e.g. the
    # QA_ENCRYPTION_KEY the server used to encrypt the stored connection) so we
    # can decrypt the same credentials the running app uses.
    for _k, _v in _ENV.items():
        os.environ.setdefault(_k, _v)
    try:
        from backend.services import jira_svc
    except Exception as exc:  # noqa: BLE001
        print(f"  (jira import failed: {exc})")
        return None
    try:
        jira_svc._load()
        conns = getattr(jira_svc, "_conns", {}) or {}
    except Exception as exc:  # noqa: BLE001
        print(f"  (jira load failed: {exc})")
        return None
    if not conns:
        print("  (no JIRA connection stored — skipping JIRA scene)")
        return None
    conn = next(iter(conns.values()))
    pk = (conn.get("project_key") or "").strip()
    if not pk:
        print("  (no JIRA project key — skipping JIRA scene)")
        return None
    jql = f"project = {pk} ORDER BY created DESC"
    fields = "summary,issuetype,status,priority,created,parent"
    q = urllib.parse.quote(jql)
    issues = None
    for path in (
        f"/rest/api/3/search/jql?jql={q}&maxResults=45&fields={fields}",
        f"/rest/api/3/search?jql={q}&maxResults=45&fields={fields}",
    ):
        try:
            data = jira_svc._request(conn, path, timeout=30)
            issues = data.get("issues")
            if issues is not None:
                break
        except Exception as exc:  # noqa: BLE001
            print(f"  (jira search {path.split('?')[0]} failed: {exc})")
    if not issues:
        print("  (no JIRA issues returned — skipping JIRA scene)")
        return None
    base = jira_svc._normalize_base(conn["base_url"])
    rows, epics = [], 0
    for it in issues:
        f = it.get("fields", {}) or {}
        typ = ((f.get("issuetype") or {}).get("name")) or "Task"
        if typ.lower() == "epic":
            epics += 1
        rows.append(
            {
                "key": it.get("key", ""),
                "type": typ,
                "summary": (f.get("summary") or "")[:118],
                "status": ((f.get("status") or {}).get("name")) or "",
                "priority": ((f.get("priority") or {}).get("name")) or "",
            }
        )
    dest = os.path.join(OUT, "jira_showcase.html")
    with open(dest, "w", encoding="utf-8") as fh:
        fh.write(render_jira_html(pk, base, rows, epics))
    print(f"  jira showcase: {len(rows)} issues ({epics} epics) in project {pk}")
    return dest


# ---------------------------------------------------------------------- the script
def build_scenes(report_html=None, jira_html=None):
    """Granular scenes — each shows exactly what the narration is describing, so
    voice and screen stay in sync. Actions reach their target quickly, then hold."""

    # ---- intro / auth ----
    def s_problem(page):
        safe(lambda: page.goto(APP_URL, wait_until="networkidle"))
        page.wait_for_timeout(600)
        safe(lambda: js_scroll(page, 240, 2600))

    def s_what(page):
        safe(lambda: js_scroll(page, 560, 2600))
        page.wait_for_timeout(500)
        safe(lambda: js_scroll(page, 60, 1800))

    def s_login(page):
        do_login(page)

    # ---- dashboard: KPIs → run views → trends (one topic per scene) ----
    def s_dashboard(page):
        safe(lambda: page.click('.nav-item[data-view="overview"]'))
        page.wait_for_timeout(2400)
        scroll_top(page)
        page.wait_for_timeout(1600)

    def s_runviews(page):
        scroll_to(page, "#runsPanel")
        page.wait_for_timeout(3400)  # hold on Cards
        safe(lambda: page.click('#runsView [data-rv="matrix"]'))
        page.wait_for_timeout(3200)  # Matrix heatmap
        safe(lambda: page.click('#runsView [data-rv="table"]'))
        page.wait_for_timeout(3200)  # Table
        safe(lambda: page.click('#runsView [data-rv="cards"]'))
        page.wait_for_timeout(1400)

    def s_trends(page):
        ensure_section_open(page, "#ovTrendsSect")
        page.wait_for_timeout(400)
        scroll_to(page, "#ovTrendsSect", block="start")
        page.wait_for_timeout(2600)
        scroll_by(page, 420)
        page.wait_for_timeout(2600)

    # ---- new test run: walk the three workflows one by one ----
    def s_run_intro(page):
        scroll_top(page)
        safe(lambda: page.click('.nav-item[data-view="run"]'))
        page.wait_for_timeout(1600)
        ensure_step1_open(page)
        scroll_to(page, '.step[data-step="1"]', block="start")
        page.wait_for_timeout(2000)

    def s_wf_functional(page):
        ensure_step1_open(page)
        page.wait_for_timeout(500)
        safe(lambda: page.hover('.wf-card[data-wf="functional"]'))
        page.wait_for_timeout(700)
        safe(lambda: page.click('.wf-card[data-wf="functional"]'))
        page.wait_for_timeout(1100)
        scroll_to(page, '.step[data-step="2"]', block="start")
        page.wait_for_timeout(1400)
        for m in ("document", "plan", "generate"):  # Upload / Paste / Test a site
            safe(lambda m=m: page.hover(f'.tab[data-mode="{m}"]'))
            page.wait_for_timeout(1500)

    def s_wf_repo(page):
        ensure_step1_open(page)
        page.wait_for_timeout(600)
        safe(lambda: page.hover('.wf-card[data-wf="repo"]'))
        page.wait_for_timeout(700)
        safe(lambda: page.click('.wf-card[data-wf="repo"]'))
        page.wait_for_timeout(1100)
        scroll_to(page, '.step[data-step="2"]', block="start")
        page.wait_for_timeout(2600)

    def s_wf_spec(page):
        ensure_step1_open(page)
        page.wait_for_timeout(600)
        safe(lambda: page.hover('.wf-card[data-wf="spec"]'))
        page.wait_for_timeout(700)
        safe(lambda: page.click('.wf-card[data-wf="spec"]'))
        page.wait_for_timeout(1100)
        scroll_to(page, '.step[data-step="2"]', block="start")
        page.wait_for_timeout(2200)

    def s_ai_categories(page):
        scroll_to(page, "#specCategories", block="center")
        page.wait_for_timeout(4200)

    def s_jira_toggle(page):
        scroll_to(page, "#specJiraBlock", block="center")
        page.wait_for_timeout(1600)
        # The real <input> is visually hidden behind a styled track — click the
        # label so the switch animates ON on camera.
        safe(lambda: page.click("#specJiraBlock label.switch", force=True))
        page.wait_for_timeout(2600)

    # ---- voice + copilot ----
    def s_voice(page):
        scroll_top(page)
        page.wait_for_timeout(600)
        safe(lambda: page.hover("#voiceStartBtn"))
        page.wait_for_timeout(2000)
        safe(lambda: page.click("#copilotFab"))
        page.wait_for_timeout(1600)
        safe(lambda: page.click("#copilotInfo"))
        page.wait_for_timeout(1600)
        safe(lambda: page.fill("#copilotText", "Show me my latest reports"))
        page.wait_for_timeout(2200)
        safe(lambda: page.click("#copilotClose"))
        page.wait_for_timeout(300)

    # ---- reports + settings (blur the firm gateway URL) ----
    def s_reports(page):
        safe(lambda: page.click('.nav-item[data-view="reports"]'))
        page.wait_for_timeout(2200)
        scroll_by(page, 380)
        page.wait_for_timeout(2600)

    def s_settings(page):
        scroll_top(page)
        safe(lambda: page.click('.nav-item[data-view="settings"]'))
        page.wait_for_timeout(2000)
        redact_openai_url(page)
        page.wait_for_timeout(300)
        redact_openai_url(page)
        scroll_to(page, "#openaiHint", block="center")
        page.wait_for_timeout(300)
        redact_openai_url(page)
        page.wait_for_timeout(2800)

    # ---- report walkthrough (opens a real generated report) ----
    def s_report(page):
        safe(lambda: page.goto(f"file://{report_html}", wait_until="load"))
        page.wait_for_timeout(2600)
        scroll_by(page, 520)
        page.wait_for_timeout(3800)
        scroll_by(page, 640)
        page.wait_for_timeout(4200)
        scroll_by(page, 640)
        page.wait_for_timeout(3200)

    # ---- jira showcase (real created issues) ----
    def s_jira(page):
        safe(lambda: page.goto(f"file://{jira_html}", wait_until="load"))
        page.wait_for_timeout(2600)
        scroll_by(page, 520)
        page.wait_for_timeout(3600)
        scroll_by(page, 620)
        page.wait_for_timeout(3200)

    def s_impact(page):
        ensure_logged_in(page)
        safe(lambda: page.click('.nav-item[data-view="overview"]'))
        page.wait_for_timeout(2000)
        scroll_top(page)
        page.wait_for_timeout(1800)
        scroll_by(page, 300)
        page.wait_for_timeout(2000)

    scenes = [
        {
            "id": "01_problem",
            "action": s_problem,
            "text": "Software teams ship faster than ever, yet quality can't keep pace. Manual "
            "testing is slow, inconsistent, and expensive, and regressions slip into "
            "production. The goal is clear and measurable: comprehensive, reliable "
            "coverage on every release, in minutes, not weeks.",
        },
        {
            "id": "02_what",
            "action": s_what,
            "text": "Meet QA Copilot, an autonomous quality platform. Give it a test plan, a live "
            "URL, a GitHub repository, or a requirements document, and it designs and runs "
            "thorough tests for you, then hands your team clear, actionable reports.",
        },
        {
            "id": "03_login",
            "action": s_login,
            "text": "Getting started takes seconds. Sign in securely. Every account is fully "
            "isolated, and your credentials are encrypted at rest.",
        },
        {
            "id": "04_dashboard",
            "action": s_dashboard,
            "text": "This is your quality dashboard. At a glance, you see pass rate, tests "
            "executed, and failures across every run. The health of your product, always "
            "up to date.",
        },
        {
            "id": "05_runviews",
            "action": s_runviews,
            "text": "Each run gets a unique run I-D and an optional name, so nothing is ever lost. "
            "Visualize your history your way: as cards, as a matrix heatmap, or as a "
            "detailed table. Clear indicators show which runs came from GitHub, and which "
            "created their test cases in JIRA.",
        },
        {
            "id": "06_trends",
            "action": s_trends,
            "text": "Trends over time reveal the bigger picture: pass rate across releases, "
            "results for every run, and exactly where your tests are coming from. Quality "
            "you can track, not guess at.",
        },
        {
            "id": "07_run_intro",
            "action": s_run_intro,
            "text": "Starting a new run is guided and simple. You choose from three powerful "
            "workflows. Let's walk through each one.",
        },
        {
            "id": "08_wf_functional",
            "action": s_wf_functional,
            "text": "First, the functional test run. Upload or paste a test plan, or simply point "
            "QA Copilot at a live URL. It drives a real browser end to end and reports "
            "pass or fail, with screenshots and evidence for every step.",
        },
        {
            "id": "09_wf_repo",
            "action": s_wf_repo,
            "text": "Second, GitHub repository Q-A. Pick a repository, and QA Copilot performs "
            "static code analysis, then runs the project's existing unit tests, or "
            "generates and runs them automatically when none exist.",
        },
        {
            "id": "10_wf_spec",
            "action": s_wf_spec,
            "text": "Third, spec to test cases. Upload a business or functional requirements "
            "document, and the A-I turns it into a complete, structured test suite, with "
            "no manual writing required.",
        },
        {
            "id": "11_ai_categories",
            "action": s_ai_categories,
            "text": "And it's genuinely comprehensive. A team of specialized A-I agents works in "
            "parallel across functional, positive, negative, boundary, security, "
            "authorization, U-I, non-functional, and smoke tests, covering every module. "
            "Because they run concurrently, you get deep, high-quality coverage in a "
            "fraction of the time.",
        },
        {
            "id": "12_jira_toggle",
            "action": s_jira_toggle,
            "text": "When JIRA is connected, flip a single switch, and every designed test case is "
            "created right in your project as a fully detailed, tracked issue, complete "
            "with steps, expected results, and priority. Prefer files? Download the whole "
            "suite as Excel or C-S-V.",
        },
        {
            "id": "13_voice",
            "action": s_voice,
            "text": "Prefer to work hands-free? Launch a run entirely by voice. And the built-in "
            "A-I Copilot is always one click away. Ask it to navigate, start a run, or "
            "explain your results in plain English.",
        },
        {
            "id": "14_reports",
            "action": s_reports,
            "text": "Every run produces professional, shareable reports, in Excel, C-S-V, JSON, "
            "and H-T-M-L, with your full history neatly organized by run and by user.",
        },
        {
            "id": "15_settings",
            "action": s_settings,
            "text": "In settings, connect the tools you already use: GitHub, JIRA, and your own "
            "A-I provider, so QA Copilot fits neatly into your existing workflow, with "
            "every secret encrypted.",
        },
    ]

    if report_html:
        scenes.append(
            {
                "id": "16_report",
                "action": s_report,
                "text": "Let's open a generated report. Every test case is fully documented: a unique "
                "I-D, the module it belongs to, the scenario, preconditions, step-by-step "
                "instructions, test data, and the expected result, along with its priority and "
                "type. This single suite spans hundreds of cases across every category, giving "
                "you traceable, audit-ready coverage of the entire application.",
            }
        )

    if jira_html:
        scenes.append(
            {
                "id": "17_jira",
                "action": s_jira,
                "text": "And here are those very test cases, created automatically in JIRA. Each one "
                "is tagged by category, from smoke and security to U-I and authorization, and "
                "ready for your team to plan, assign, and track. From a document to a live, "
                "structured backlog in minutes.",
            }
        )

    scenes.append(
        {
            "id": "18_impact",
            "action": s_impact,
            "text": "The impact is real, and measurable: comprehensive coverage in minutes instead of "
            "weeks, fewer regressions in production, faster releases, and dramatically lower "
            "Q-A costs. From a plan, a repository, or a single document, to a complete, "
            "tested, documented quality suite. That's QA Copilot: autonomous quality, "
            "delivered.",
        }
    )

    return scenes


# ---------------------------------------------------------------------------- main
def main() -> int:
    if not BASE or not KEY:
        print("Missing OpenAI gateway credentials in .env")
        return 2
    os.makedirs(AUD, exist_ok=True)
    os.makedirs(RAW, exist_ok=True)

    # Assets to walk through on screen.
    report_html = pick_report()
    print(
        f"Report walkthrough: {os.path.basename(report_html) if report_html else 'NONE'}"
    )
    print("Building JIRA showcase from the connected project…")
    jira_html = build_jira_showcase()

    scenes = build_scenes(report_html=report_html, jira_html=jira_html)

    # 1) Voiceover per scene + durations.
    print("Generating voiceover…")
    durs = []
    for sc in scenes:
        dest = os.path.join(AUD, f"{sc['id']}.mp3")
        tts(sc["text"], dest)
        d = duration_of(dest)
        durs.append(d)
        print(f"  {sc['id']}: {d:5.1f}s")
    total = sum(durs)
    print(f"Total narration: {total:.1f}s ({total/60:.1f} min)")

    # 2) Concatenate narration into one track.
    concat_list = os.path.join(AUD, "list.txt")
    with open(concat_list, "w") as fh:
        for sc in scenes:
            fh.write(f"file '{os.path.join(AUD, sc['id'] + '.mp3')}'\n")
    narration = os.path.join(OUT, "narration.m4a")
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            concat_list,
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            narration,
        ],
        check=True,
        capture_output=True,
    )

    # 3) Record the app, holding each scene for its narration duration.
    print("Recording walkthrough…")
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--force-color-profile=srgb"])
        context = browser.new_context(
            viewport={"width": VW, "height": VH},
            device_scale_factor=1,
            record_video_dir=RAW,
            record_video_size={"width": VW, "height": VH},
        )
        page = context.new_page()
        # Never let a single missed selector hang 30s and desync the film.
        page.set_default_timeout(4000)
        for sc, d in zip(scenes, durs):
            print(f"  scene {sc['id']} ({d:.1f}s)")
            t0 = time.time()
            sc["action"](page)
            remaining = d - (time.time() - t0)
            if remaining > 0:
                page.wait_for_timeout(int(remaining * 1000))
        page.wait_for_timeout(300)
        video_path = page.video.path()
        context.close()
        browser.close()
    print(f"  raw video: {video_path}")

    # 4) Mux narration over the recording -> final MP4 (trim to audio length).
    print("Compositing final MP4…")
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            video_path,
            "-i",
            narration,
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-vf",
            f"scale={VW}:{VH}:force_original_aspect_ratio=decrease,pad={VW}:{VH}:(ow-iw)/2:(oh-ih)/2,fps=30",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-shortest",
            "-movflags",
            "+faststart",
            FINAL,
        ],
        check=True,
        capture_output=True,
    )

    print(f"\nDONE -> {FINAL}")
    print(f"Length ~ {duration_of(FINAL):.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
