"use strict";

// Sign-in is required. The backend uses Supabase when configured, otherwise a
// local fallback, so this can stay true either way.
const AUTH_ENABLED = true;

const state = {
  workflow: "functional",       // functional | repo | spec
  specDocumentPath: null, jiraConnected: false,
  mode: "document", documentPath: null, pollTimer: null, rows: [],
  token: null, refreshToken: null, lastJob: null, pendingEmail: null, user: null,
  githubOk: false, githubChecking: false, githubConfigured: false,
  githubConnected: false, githubLogin: null, githubTimer: null, githubRepos: [],
  reportColumns: null,          // null = all columns; else ordered subset
  suites: [], openaiBaseUrl: "",
  copilot: { open: false, busy: false, history: [], pendingAction: null },
  voice: {
    listening: false, tts: false, rec: null, mediaRec: null, chunks: [],
    stream: null, autoSend: true, mode: null
  },
  trends: { data: null, range: "all", metric: "rate", chartType: "area", wired: false },
  runsView: "cards",            // Overview "Your runs": cards | matrix | table
  runsShowAll: false,           // Overview shows a preview until "Show all"
  reportsView: "table",         // Reports history: table | cards | matrix
  history: [],
  pipe: { raw: false, toggled: {}, startedAt: null, finishedAt: null, running: false, ticker: null },
  rerun: { cases: null },       // when set, the next run executes only these cases
};

// Report columns available server-side (must match report_generator.COLUMNS).
const ALL_COLUMNS = [
  "Test ID", "Module", "Priority", "Type", "Role", "Environment", "Test Scenario",
  "Description", "Preconditions", "Acceptance Criteria", "Test Data Used",
  "Steps Performed", "Step Details", "Expected Result", "Actual Result",
  "Status", "Severity", "Remarks", "Root Cause", "Suggested Fix", "Error", "Screenshot",
];
let appReady = false;

const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const esc = (s) =>
  String(s == null ? "" : s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

/* ---- brand logomarks (official GitHub & OpenAI marks), reused everywhere ---- */
const GH_LOGO = `<svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.01 8.01 0 0 0 16 8c0-4.42-3.58-8-8-8z"/></svg>`;
const OA_LOGO = `<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M22.28 9.82a5.98 5.98 0 0 0-.52-4.91 6.05 6.05 0 0 0-6.51-2.9A6.07 6.07 0 0 0 4.98 4.18a5.99 5.99 0 0 0-4 2.9 6.05 6.05 0 0 0 .74 7.1 5.98 5.98 0 0 0 .51 4.91 6.05 6.05 0 0 0 6.52 2.9A5.99 5.99 0 0 0 13.26 22a6.06 6.06 0 0 0 5.77-4.21 5.99 5.99 0 0 0 4-2.9 6.06 6.06 0 0 0-.75-7.07zm-9.02 12.6a4.48 4.48 0 0 1-2.88-1.04l.14-.08 4.78-2.76a.79.79 0 0 0 .39-.68v-6.74l2.02 1.17a.07.07 0 0 1 .04.05v5.58a4.5 4.5 0 0 1-4.49 4.49zM3.6 18.5a4.47 4.47 0 0 1-.54-3.01l.14.08 4.78 2.76a.77.77 0 0 0 .78 0l5.84-3.37v2.33a.08.08 0 0 1-.03.06L9.74 22.2a4.5 4.5 0 0 1-6.14-1.64zM2.34 7.9a4.48 4.48 0 0 1 2.34-1.97V11.6a.77.77 0 0 0 .39.68l5.81 3.35-2.02 1.17a.08.08 0 0 1-.07 0l-4.83-2.79A4.5 4.5 0 0 1 2.34 7.9zm16.6 3.86-5.84-3.39L15.12 7.2a.08.08 0 0 1 .07 0l4.83 2.79a4.49 4.49 0 0 1-.68 8.1v-5.66a.79.79 0 0 0-.39-.68zm2.01-3.03-.14-.08-4.77-2.78a.78.78 0 0 0-.79 0L9.42 9.24V6.9a.07.07 0 0 1 .03-.06l4.83-2.79a4.5 4.5 0 0 1 6.68 4.66zM8.32 12.86 6.3 11.7a.08.08 0 0 1-.04-.06V6.07a4.5 4.5 0 0 1 7.38-3.45l-.14.08L8.71 5.46a.79.79 0 0 0-.39.68l-.01 6.72zm1.1-2.36 2.6-1.5 2.6 1.5v3l-2.6 1.5-2.6-1.5v-3z"/></svg>`;

/* ---- per-user cache (instant Settings/Reports; no "not connected" flash) ----
   We persist last-known status/history in localStorage scoped to the user, then
   render it immediately on navigation and refresh from the server in the
   background. This removes the laggy empty-then-populate experience. */
function cacheKey(name) {
  const uid = (state.user && (state.user.email || state.user.id)) || "anon";
  return `qa-cache:${uid}:${name}`;
}
function cacheGet(name) {
  try { const v = localStorage.getItem(cacheKey(name)); return v ? JSON.parse(v) : null; }
  catch (e) { return null; }
}
function cacheSet(name, val) {
  try { localStorage.setItem(cacheKey(name), JSON.stringify(val)); } catch (e) { /* quota */ }
}

function githubPrincipal() {
  try {
    let id = localStorage.getItem("qa-github-principal");
    if (!id) {
      const webCrypto = globalThis.crypto;
      id = (webCrypto && webCrypto.randomUUID)
        ? webCrypto.randomUUID()
        : `guest-${Date.now()}-${Math.random().toString(16).slice(2)}`;
      localStorage.setItem("qa-github-principal", id);
    }
    return id;
  } catch (e) {
    return `guest-${Date.now()}`;
  }
}

/* ---- toasts ---- */
function toast(msg, kind = "info", ms = 3800) {
  const wrap = $("#toasts");
  if (!wrap) return;
  const el = document.createElement("div");
  el.className = "toast " + kind;
  el.textContent = msg;
  wrap.appendChild(el);
  setTimeout(() => { el.classList.add("out"); setTimeout(() => el.remove(), 300); }, ms);
}

/* ---- reusable button loading state (modern inline spinner) ----
   Puts a spinner + label into a button and disables it; returns a `done()`
   that restores the original content. Used for every connection action
   (GitHub, OpenAI key, Supabase auth, …) so loaders look consistent. */
function btnLoading(sel, label) {
  const btn = typeof sel === "string" ? $(sel) : sel;
  if (!btn) return () => { };
  const prevHtml = btn.innerHTML;
  const prevDisabled = btn.disabled;
  btn.disabled = true;
  btn.classList.add("is-loading");
  btn.innerHTML = `<span class="btn-spin" aria-hidden="true"></span><span class="btn-spin-label">${esc(label || "Working…")}</span>`;
  return () => {
    btn.disabled = prevDisabled;
    btn.classList.remove("is-loading");
    btn.innerHTML = prevHtml;
  };
}

/* Toggle a subtle "checking" spinner on a small status badge/pill. */
function setChecking(sel, on) {
  const el = typeof sel === "string" ? $(sel) : sel;
  if (el) el.classList.toggle("checking", !!on);
}

/* ---- authed fetch with automatic token refresh ---- */
async function api(path, opts = {}) {
  opts.headers = Object.assign({}, opts.headers || {});
  if (state.token) opts.headers["Authorization"] = "Bearer " + state.token;
  else if (path.startsWith("/api/github/")) opts.headers["X-QA-GitHub-Principal"] = githubPrincipal();
  let res = await fetch(path, opts);
  if (res.status === 401 && state.refreshToken && !opts._retried) {
    if (await tryRefresh()) {
      opts._retried = true;
      opts.headers["Authorization"] = "Bearer " + state.token;
      res = await fetch(path, opts);
    }
  }
  if (res.status === 401 && appReady) forceLogout("Your session expired. Please sign in again.");
  return res;
}

async function tryRefresh() {
  if (!state.refreshToken) return false;
  try {
    const res = await fetch("/api/auth/refresh", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: state.refreshToken }),
    });
    if (!res.ok) return false;
    setSession(await res.json());
    return true;
  } catch (e) { return false; }
}

function setSession(d) {
  if (d.token) { state.token = d.token; localStorage.setItem("qa-token", d.token); }
  if (d.refresh_token) { state.refreshToken = d.refresh_token; localStorage.setItem("qa-refresh", d.refresh_token); }
  if (d.name || d.email || d.id) {
    const user = { name: d.name, email: d.email, id: d.id || null };
    localStorage.setItem("qa-user", JSON.stringify(user));
  }
}
function clearSession() {
  state.token = null; state.refreshToken = null;
  localStorage.removeItem("qa-token");
  localStorage.removeItem("qa-refresh");
  localStorage.removeItem("qa-user");
}

/* ============================ THEME ============================ */
(function initTheme() {
  const saved = localStorage.getItem("qa-theme");
  setTheme(saved || "dark");
})();
function setTheme(t) {
  document.documentElement.setAttribute("data-theme", t);
  localStorage.setItem("qa-theme", t);
  // Swap SVG moon/sun icons in the sidebar theme button
  $$(".icon-moon").forEach(el => { el.style.display = t === "dark" ? "block" : "none"; });
  $$(".icon-sun").forEach(el => { el.style.display = t === "dark" ? "none" : "block"; });
  // Fallback for any legacy emoji-based theme icons
  $$(".theme-icon2").forEach((el) => (el.textContent = t === "dark" ? "☀️" : "🌙"));
}
function toggleTheme() {
  setTheme(document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark");
}
document.addEventListener("click", (e) => {
  if (e.target.closest("#themeToggle") || e.target.closest("#themeToggle2")) toggleTheme();
});

/* ============================ SIDEBAR COLLAPSE ============================ */
function applyNavCollapsed(on) {
  const app = document.getElementById("appView");
  if (app) app.classList.toggle("nav-collapsed", !!on);
  const btn = document.getElementById("navCollapse");
  if (btn) {
    btn.setAttribute("aria-expanded", on ? "false" : "true");
    btn.title = on ? "Expand sidebar" : "Collapse sidebar";
  }
}
function initNavCollapsed() {
  let saved = null;
  try { saved = localStorage.getItem("qa-nav-collapsed"); } catch (e) { /* private mode */ }
  // No saved preference → collapse automatically on smaller viewports.
  const on = saved === null ? (window.innerWidth < 1100) : saved === "1";
  applyNavCollapsed(on);
}
document.addEventListener("click", (e) => {
  if (!e.target.closest("#navCollapse")) return;
  const app = document.getElementById("appView");
  const on = !(app && app.classList.contains("nav-collapsed"));
  applyNavCollapsed(on);
  try { localStorage.setItem("qa-nav-collapsed", on ? "1" : "0"); } catch (e2) { /* quota */ }
});

/* ============================ AUTH ============================ */
$$(".auth-tab").forEach((t) => t.addEventListener("click", () => switchAuth(t.dataset.auth)));
function switchAuth(kind) {
  $$(".auth-tab").forEach((t) => t.classList.toggle("active", t.dataset.auth === kind));
  $("#loginForm").classList.toggle("hidden", kind !== "login");
  $("#signupForm").classList.toggle("hidden", kind !== "signup");
  $("#verifyForm").classList.add("hidden");
  const tabs = document.querySelector(".auth-tabs");
  if (tabs) tabs.classList.remove("hidden");
  $("#authTitle").textContent = kind === "login" ? "Welcome back" : "Create your account";
  $("#authSub").textContent = kind === "login"
    ? "Sign in to run autonomous QA on your apps."
    : "Set up an account to start testing.";
}

function showVerify(email) {
  state.pendingEmail = email;
  $$(".auth-tab").forEach((t) => t.classList.remove("active"));
  const tabs = document.querySelector(".auth-tabs");
  if (tabs) tabs.classList.add("hidden");
  $("#loginForm").classList.add("hidden");
  $("#signupForm").classList.add("hidden");
  $("#verifyForm").classList.remove("hidden");
  $("#authTitle").textContent = "Confirm your email";
  $("#authSub").textContent = "One more step to secure your account.";
  $("#verifyMsg").textContent = `We sent a confirmation email to ${email}. Open it and click the confirmation link, then come back and sign in.`;
  const err = $("#verifyError"); if (err) err.classList.add("hidden");
  const cb = $("#codeBox"); if (cb) cb.classList.add("hidden");
  const code = $("#verifyCode"); if (code) code.value = "";
}

$("#loginForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  await doAuth("/api/auth/login",
    { email: $("#loginEmail").value, password: $("#loginPassword").value },
    "#loginError", "#loginBtn");
});
$("#signupForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  await doAuth("/api/auth/signup",
    { name: $("#signupName").value, email: $("#signupEmail").value, password: $("#signupPassword").value },
    "#signupError", "#signupBtn");
});

/* password show/hide */
document.addEventListener("click", (e) => {
  const t = e.target.closest(".pw-toggle");
  if (!t) return;
  const inp = document.getElementById(t.dataset.target);
  if (!inp) return;
  const show = inp.type === "password";
  inp.type = show ? "text" : "password";
  t.textContent = show ? "hide" : "show";
});

async function doAuth(url, body, errSel, btnSel) {
  const err = $(errSel); err.classList.add("hidden");
  const isSignup = /signup/.test(url);
  const done = btnLoading(btnSel, isSignup ? "Creating your account…" : "Signing you in…");
  try {
    const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Authentication failed");
    if (data.verification_required) {
      toast("Check your email to confirm your account.", "info");
      showVerify(data.email || body.email);
      return;
    }
    toast("Welcome" + (data.name ? ", " + data.name : "") + "!", "success");
    onAuthed(data);
  } catch (e2) {
    err.textContent = e2.message; err.classList.remove("hidden");
    toast(e2.message, "error");
  } finally {
    done();
  }
}

/* email verification */
document.addEventListener("click", async (e) => {
  // Link flow: go back to sign in with the email prefilled.
  if (e.target.closest("#goSignInBtn")) {
    switchAuth("login");
    if (state.pendingEmail) $("#loginEmail").value = state.pendingEmail;
    $("#loginPassword").focus();
    return;
  }
  // Reveal the optional 6-digit code entry (for when SMTP + code template is set up).
  if (e.target.closest("#haveCodeBtn")) {
    $("#codeBox").classList.remove("hidden");
    $("#verifyCode").focus();
    return;
  }
  // Verify with a 6-digit code (only used when the email actually contains one).
  if (e.target.closest("#verifyBtn")) {
    const err = $("#verifyError"); err.classList.add("hidden");
    const btn = $("#verifyBtn"); const old = btn.textContent;
    btn.disabled = true; btn.textContent = "Verifying…";
    try {
      const res = await fetch("/api/auth/verify", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: state.pendingEmail, token: $("#verifyCode").value.trim() }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Verification failed");
      toast("Account verified — welcome!", "success");
      onAuthed(data);
    } catch (e2) {
      err.textContent = e2.message; err.classList.remove("hidden");
      toast(e2.message, "error");
    } finally {
      btn.disabled = false; btn.textContent = old;
    }
    return;
  }
  if (e.target.closest("#resendBtn")) {
    try {
      const res = await fetch("/api/auth/resend", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: state.pendingEmail }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not resend");
      toast("A new confirmation email is on its way.", "success");
    } catch (e2) { toast(e2.message, "error"); }
  }
  if (e.target.closest("#backToSignup")) switchAuth("signup");
});

function onAuthed(user) {
  setSession(user);
  showApp(user);
}

function showAuth() {
  $("#appView").classList.add("hidden");
  $("#authView").classList.remove("hidden");
  const cp = $("#copilot"); if (cp) cp.classList.add("hidden");
  document.body.style.overflow = "hidden"; // lock page scroll on auth
}

function showApp(user) {
  state.user = user || null;
  resetUserState();
  applyCaches();
  $("#authView").classList.add("hidden");
  $("#appView").classList.remove("hidden");
  document.body.style.overflow = ""; // unlock page scroll for app
  const name = user.name || "User";
  const initials = name.trim().split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase() || "U";
  $("#userName").textContent = name;
  $("#userEmail").textContent = user.email || "";
  $("#userAvatar").textContent = initials;
  const av = $("#profileAvatar"); if (av) av.textContent = initials;
  const pn = $("#profileName"); if (pn) pn.textContent = name;
  const pe = $("#profileEmail"); if (pe) pe.textContent = user.email || "";
  const pp = $("#profileProvider");
  if (pp) {
    const prov = (user.provider || "local").toLowerCase();
    pp.textContent = prov === "supabase" ? "Supabase account"
      : prov === "local" ? "Local account" : prov;
  }
  const pid = $("#profileUserId");
  if (pid) {
    const id = user.id ? String(user.id) : "";
    pid.textContent = id ? "ID " + id.slice(0, 8) : "";
    pid.classList.toggle("hidden", !id);
  }
  const cp = $("#copilot"); if (cp) cp.classList.remove("hidden");
  initApp();
}

// Populate the profile usage stats from trends data (fetch lazily if needed).
async function renderProfileStats() {
  let d = state.trends.data;
  if (!d) {
    try { const res = await api("/api/trends"); if (res.ok) d = await res.json(); state.trends.data = d; }
    catch (e) { /* offline — leave placeholders */ }
  }
  const series = (d && d.series) || [];
  const runsEl = $("#statRuns"), passEl = $("#statPass"), testsEl = $("#statTests"), lastEl = $("#statLast");
  if (!runsEl) return;
  if (!series.length) {
    runsEl.textContent = "0"; passEl.textContent = "—"; testsEl.textContent = "0"; lastEl.textContent = "—";
    return;
  }
  const runs = series.length;
  const tests = series.reduce((a, s) => a + (s.total || 0), 0);
  const avg = Math.round((series.reduce((a, s) => a + (s.rate || 0), 0) / runs) * 10) / 10;
  runsEl.textContent = runs;
  passEl.textContent = avg + "%";
  passEl.className = "pstat-v " + (avg >= 90 ? "good" : avg >= 70 ? "mid" : "bad");
  testsEl.textContent = fmtNum(tests);
  const lastAt = series[series.length - 1].at;
  lastEl.textContent = lastAt ? relTime(lastAt * 1000) : "—";
}

function relTime(ms) {
  const diff = Date.now() - ms;
  if (diff < 0 || isNaN(diff)) return "—";
  const s = Math.floor(diff / 1000);
  if (s < 60) return "just now";
  const m = Math.floor(s / 60); if (m < 60) return m + "m ago";
  const h = Math.floor(m / 60); if (h < 24) return h + "h ago";
  const d = Math.floor(h / 24); if (d < 30) return d + "d ago";
  return new Date(ms).toLocaleDateString();
}

function forceLogout(msg) {
  clearSession();
  showAuth();
  if (msg) toast(msg, "error");
}

function logout() {
  api("/api/auth/logout", { method: "POST" }).catch(() => { });
  clearSession();
  resetUserState();
  state.user = null;
  showAuth();
  toast("Signed out", "info");
}
document.addEventListener("click", (e) => {
  if (e.target.closest("#logoutBtn") || e.target.closest("#logoutBtn2")) logout();
  else if (e.target.closest("#userChipBtn")) navigate("settings");
});

/* boot: require a valid session, refreshing if needed */
(async function boot() {
  const token = localStorage.getItem("qa-token");
  state.token = token;
  state.refreshToken = localStorage.getItem("qa-refresh");
  if (!token) { showAuth(); return; }
  try {
    let res = await fetch("/api/auth/me", { headers: { Authorization: "Bearer " + token } });
    if (res.status === 401 && state.refreshToken && await tryRefresh()) {
      res = await fetch("/api/auth/me", { headers: { Authorization: "Bearer " + state.token } });
    }
    if (res.ok) {
      const user = await res.json();
      if (user && user.id) localStorage.setItem("qa-user", JSON.stringify(user));
      showApp(user);
    }
    else { clearSession(); showAuth(); }
  } catch (e) { showAuth(); }
})();

/* ============================ APP INIT ============================ */
function initApp() {
  // health
  fetch("/api/health").then((r) => r.json()).then(() => setHealth(true)).catch(() => setHealth(false));
  // One-time listener/wiring happens once; the signed-in user's DATA is loaded
  // on every login (see loadUserData) so switching accounts never shows the
  // previous user's data.
  if (appReady) { loadUserData(); return; }
  appReady = true;

  // nav
  initNavCollapsed();
  $$(".nav-item").forEach((n) => n.addEventListener("click", () => navigate(n.dataset.view)));
  $$("[data-jump]").forEach((b) => b.addEventListener("click", () => navigate(b.dataset.jump)));
  $("#goRunBtn").addEventListener("click", () => navigate("run"));

  // run form wiring
  wireWorkflows(); wireTabs(); wireEnvs(); wireUpload(); wireSpecUpload(); wireRun();
  wireFilter(); wireCreds(); wireGithub(); wireCrawl(); wireSuites();
  wirePipeline(); wireSteps();

  const rh = $("#refreshHistory");
  if (rh) rh.addEventListener("click", loadHistory);
  wireSchedules();
  wireRunsViews();
  wireOverviewCollapse();

  const ghSet = $("#ghSettingBtn");
  if (ghSet) ghSet.addEventListener("click", openGithubConnect);
  // LLM provider card is wired in initLLMProviderCard() called from loadUserData
  const jiraSet = $("#jiraSettingBtn");
  if (jiraSet) jiraSet.addEventListener("click", () => openJiraConnect());
  const specJiraBtn = $("#specJiraConnect");
  if (specJiraBtn) specJiraBtn.addEventListener("click", () => openJiraConnect());

  wireCopilot();
  const colsBtn = $("#reportColsBtn");
  if (colsBtn) colsBtn.addEventListener("click", openColumnsPicker);

  // Load the signed-in user's data (also runs on every subsequent login).
  loadUserData();

  // OAuth popup posts back here when GitHub is connected.
  window.addEventListener("message", (e) => {
    const d = e.data;
    if (d && d.source === "github-oauth") {
      if (d.ok) {
        toast("Connected to GitHub.", "success");
        state.githubConnected = true;
        refreshGithubConn();
        loadGithubSetting();
        if (state.mode === "github") checkGithub($("#githubUrl").value, true);
      } else {
        toast("GitHub sign-in didn't complete.", "error");
      }
    }
  });
}

// Fetch everything that is specific to the signed-in user. Runs on every login
// (not guarded by appReady) so the UI always reflects the current account.
function loadUserData() {
  fetchGithubStatus();
  fetchOpenAIKeyStatus();
  fetchJiraStatus();
  loadOverview();
  loadSuites();
  initLLMProviderCard();
}

// Wipe the previous account's in-memory state and rendered data. Called on both
// login and logout so nothing from one user ever leaks into another's session.
function resetUserState() {
  try { clearInterval(state.pollTimer); } catch (e) { /* noop */ }
  state.rows = [];
  state.lastJob = null; state.currentJobId = null;
  state.githubOk = false; state.githubChecking = false; state.githubConfigured = false;
  state.githubConnected = false; state.githubLogin = null; state.githubRepos = [];
  state.jiraConnected = false; state.jiraConn = null;
  state.history = [];
  if (state.trends) state.trends.data = null;
  if (state.copilot) { state.copilot.history = []; state.copilot.pendingAction = null; }
  state.specDocumentPath = null; state.documentPath = null;
  state.reportColumns = null;
  if (state.rerun) state.rerun.cases = null;

  // Rendered regions that would otherwise show the prior user's content.
  const ov = $("#overviewData"); if (ov) ov.classList.add("hidden");
  const ove = $("#overviewEmpty"); if (ove) ove.classList.remove("hidden");
  const ovL = $("#ovLatest"); if (ovL) ovL.classList.add("hidden");
  state.runsShowAll = false;
  const rc = $("#runsContainer"); if (rc) rc.innerHTML = "";
  const ra = $("#reportsAlt"); if (ra) { ra.innerHTML = ""; ra.classList.add("hidden"); }
  const repoSel = $("#githubRepoSelect");
  if (repoSel) repoSel.innerHTML = `<option value="">Select a repository…</option>`;
  const repoPick = $("#githubRepoPick"); if (repoPick) repoPick.classList.add("hidden");
  const msgs = $("#copilotMessages"); if (msgs) { msgs.innerHTML = ""; renderCopilotEmpty(); }
  const cpAction = $("#copilotAction"); if (cpAction) { cpAction.classList.add("hidden"); cpAction.innerHTML = ""; }
  const pipe = $("#pipeline");
  if (pipe) pipe.innerHTML = `<div class="pipe-empty">Configure the steps above, then press Run QA pipeline.</div>`;
  const pp = $("#pipelinePanel"); if (pp) pp.classList.add("hidden");
  const sec = document.querySelector('.view[data-page="run"]');
  if (sec) sec.classList.remove("run-finished");
}

function setRunHint(text) {
  const el = $("#runBarHint");
  if (el) el.textContent = text;
}

function setHealth(ok) {
  const el = $("#health");
  el.textContent = ok ? "API online" : "API offline";
  el.className = "pill " + (ok ? "ok" : "bad");
}

const PAGE_META = {
  overview: ["Overview", "Your runs at a glance — summaries, trends, and the latest results."],
  run: ["New Test Run", "Configure and execute QA pipelines."],
  environments: ["Environments", "Manage URLs, logins, and settings for targets."],
  analytics: ["Analytics", "Trends and historical test run data."],
  settings: ["Settings", "Appearance and account."],
};
function navigate(view) {
  $$(".nav-item").forEach((n) => n.classList.toggle("active", n.dataset.view === view));
  $$(".view").forEach((v) => v.classList.toggle("hidden", v.dataset.page !== view));
  const meta = PAGE_META[view] || ["", ""];
  $("#pageTitle").textContent = meta[0];
  $("#pageSub").textContent = meta[1];
  if (view === "environments") { renderEnvSummary(); loadCredentials(); }
  if (view === "overview") loadOverview();
  if (view === "reports") { loadHistory(); loadSchedules(); }
  if (view === "settings") { loadGithubSetting(); loadOpenAIKeySetting(); fetchJiraStatus(); renderProfileStats(); }
  if (view === "run") {
    if (!state.currentJobId) {
      const sec = document.querySelector('.view[data-page="run"]');
      if (sec && sec.classList.contains("run-finished")) exitResultsMode();
    }
    updateRunHintForMode(); loadSuites();
  }
}

/* ============================ RUN FORM ============================ */
function wireCrawl() {
  const url = $("#crawlUrl");
  if (url) url.addEventListener("input", updateRunHintForMode);
  $$("#crawlScope .scope-opt").forEach((btn) => btn.addEventListener("click", () => {
    $$("#crawlScope .scope-opt").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
  }));
}

const WORKFLOW_FIRST_MODE = { functional: "document", repo: "github", spec: "spec" };
const SOURCE_STEP_TITLE = {
  functional: "What to test", repo: "Repository", spec: "Specification document",
};

function wireWorkflows() {
  $$("#wfSelect .wf-card").forEach((card) => card.addEventListener("click", () => {
    applyWorkflow(card.dataset.wf);
    // Picking a workflow completes step 1 → move focus to "what to test".
    focusStep(2);
  }));
  applyWorkflow(state.workflow || "functional");
}

/* ---- Collapsible run steps: keep the whole flow on one screen ---- */
function basename(p) { return (p || "").split(/[\\/]/).pop() || ""; }
function stepSummaryText(stepNo) {
  if (stepNo === 1) {
    const b = document.querySelector('#wfSelect .wf-card.active b');
    return b ? b.textContent.trim() : "Not selected";
  }
  if (stepNo === 2) {
    switch (state.mode) {
      case "document": return state.documentName || basename(state.documentPath) || "No document selected";
      case "plan": {
        const lines = (($("#planText") && $("#planText").value) || "").split("\n").map((s) => s.trim()).filter(Boolean);
        return lines.length ? `Pasted plan · ${lines.length} scenario${lines.length === 1 ? "" : "s"}` : "No plan yet";
      }
      case "generate": {
        const u = (($("#crawlUrl") && $("#crawlUrl").value) || "").trim();
        return u ? `Site · ${u}` : "No URL yet";
      }
      case "github": {
        const u = (($("#githubUrl") && $("#githubUrl").value) || "").trim();
        return u ? `Repo · ${u.replace(/^https?:\/\/(www\.)?github\.com\//i, "")}` : "No repository yet";
      }
      case "spec": return state.specDocumentName || basename(state.specDocumentPath) || "No specification yet";
      default: return "";
    }
  }
  if (stepNo === 3) {
    const withUrl = collectEnvs().filter((e) => e.base_url);
    if (!withUrl.length) return "No environment URL — public site / code review";
    const names = withUrl.map((e) => e.name || e.role).filter(Boolean).slice(0, 3).join(", ");
    const login = withUrl.some((e) => e.username) ? " · login set" : "";
    return `${withUrl.length} environment${withUrl.length === 1 ? "" : "s"}${names ? ` · ${names}` : ""}${login}`;
  }
  return "";
}
function hasStepValue(stepNo) {
  if (stepNo === 1) return !!state.workflow;
  if (stepNo === 2) {
    if (state.mode === "document") return !!state.documentPath;
    if (state.mode === "plan") return !!(($("#planText") && $("#planText").value || "").trim());
    if (state.mode === "generate") return !!(($("#crawlUrl") && $("#crawlUrl").value || "").trim());
    if (state.mode === "github") return !!(($("#githubUrl") && $("#githubUrl").value || "").trim());
    if (state.mode === "spec") return !!state.specDocumentPath;
  }
  if (stepNo === 3) return collectEnvs().some((e) => e.base_url);
  return false;
}
function collapseStep(stepNo, on) {
  const el = document.querySelector(`.step[data-step="${stepNo}"]`);
  if (!el) return;
  if (on) {
    const s = el.querySelector(".step-summary");
    if (s) s.textContent = stepSummaryText(stepNo);
    el.classList.toggle("has-value", hasStepValue(stepNo));
  }
  el.classList.toggle("collapsed", on);
}
// Accordion: expand one step, collapse the others (with fresh summaries).
function focusStep(stepNo) {
  [1, 2, 3].forEach((n) => collapseStep(n, n !== stepNo));
}
function wireSteps() {
  $$(".step .panel-head.step-head").forEach((head) => {
    head.addEventListener("click", (e) => {
      // Don't toggle when interacting with buttons/links inside the header
      // (e.g. "Load saved"), only the caret or the bare header area.
      if (e.target.closest("a, input, select, textarea, .env-actions")) return;
      if (e.target.closest("button") && !e.target.closest(".step-caret")) return;
      const step = head.closest(".step");
      const no = +step.dataset.step;
      if (step.classList.contains("collapsed")) focusStep(no);
      else collapseStep(no, true);
    });
  });
  // Initial: choose-a-workflow open, the rest summarised.
  focusStep(1);
}

function applyWorkflow(wf) {
  if (!WORKFLOW_FIRST_MODE[wf]) wf = "functional";
  state.workflow = wf;
  state.rerun.cases = null;
  $$("#wfSelect .wf-card").forEach((c) => c.classList.toggle("active", c.dataset.wf === wf));
  // Show only the source tabs that belong to this workflow.
  let firstVisible = null;
  $$(".tabs .tab").forEach((tab) => {
    const belongs = tab.dataset.workflow === wf;
    tab.classList.toggle("hidden", !belongs);
    if (belongs && !firstVisible) firstVisible = tab;
  });
  // Environments only matter for functional (and optionally repo). Hidden for spec.
  const envPanel = $("#envPanel");
  if (envPanel) envPanel.classList.toggle("hidden", wf === "spec");
  const stepTitle = $("#sourceStepTitle");
  if (stepTitle) stepTitle.textContent = SOURCE_STEP_TITLE[wf] || "What to test";
  if (firstVisible) selectTab(firstVisible);
  if (wf === "spec") fetchJiraStatus();
  updateRunHintForMode();
}

function selectTab(tab) {
  $$(".tab").forEach((t) => t.classList.remove("active"));
  tab.classList.add("active");
  state.mode = tab.dataset.mode;
  state.rerun.cases = null;
  $$(".panel-body[data-panel]").forEach((p) => p.classList.add("hidden"));
  const body = $(`.panel-body[data-panel="${state.mode}"]`);
  if (body) body.classList.remove("hidden");
  if (state.mode === "github") { refreshGithubConn(); checkGithub($("#githubUrl").value); }
  updateRunHintForMode();
}

function wireTabs() {
  $$(".tab").forEach((tab) => tab.addEventListener("click", () => selectTab(tab)));
}

function updateRunHintForMode() {
  const hasEnvUrl = collectEnvs().some((e) => e.base_url);
  const crawlUrl = ($("#crawlUrl") && $("#crawlUrl").value || "").trim();
  const labels = {
    generate: crawlUrl || hasEnvUrl
      ? "Ready — we'll crawl the site, generate a suite, and run it."
      : "Paste a website URL above, then hit Run.",
    document: "Upload a document, add an environment, then run.",
    plan: "Paste a plan, add an environment, then run.",
    github: !state.githubOk ? "Enter a readable GitHub repo to continue."
      : hasEnvUrl ? "Repo ready — will run live browser tests against your environment."
        : "Repo ready — static analysis + unit tests, then a report.",
    spec: !state.specDocumentPath
      ? "Upload a BRD/FSD/TSD to generate test cases."
      : ($("#jiraPush") && $("#jiraPush").checked && state.jiraConnected)
        ? "Ready — we'll design test cases and create them in JIRA."
        : "Ready — we'll design test cases and give you CSV/Excel downloads.",
  };
  setRunHint(labels[state.mode] || "Ready when you are.");
}

function addEnvRow(env = {}) {
  const row = document.createElement("div");
  row.className = "env-row";
  row.innerHTML = `
    <input type="text" placeholder="Role (e.g. admin)" value="${esc(env.role || '')}" data-f="role" />
    <input type="url" placeholder="Environment URL (https://...)" value="${esc(env.base_url || '')}" data-f="base_url" />
    <input type="text" placeholder="Username" value="${esc(env.username || '')}" data-f="username" />
    <input type="password" placeholder="Password" value="${esc(env.password || '')}" data-f="password" />
    <button class="rm-env" type="button" title="Remove environment">✕</button>
  `;
  row.querySelector(".rm-env").addEventListener("click", () => row.remove());
  $("#envRows").appendChild(row);
}
function wireEnvs() {
  $("#addEnv").addEventListener("click", () => addEnvRow());
  addEnvRow({ name: "Dev", role: "user", base_url: "" });
}
function withScheme(url) {
  url = (url || "").trim();
  if (!url) return "";
  return /^https?:\/\//i.test(url) ? url : "https://" + url.replace(/^\/+/, "");
}
function collectEnvs() {
  return $$("#envRows .env-row").map((row) => {
    const env = {};
    row.querySelectorAll("input").forEach((i) => (env[i.dataset.f] = i.value.trim()));
    env.base_url = withScheme(env.base_url);
    return env;
  }).filter((e) => e.base_url || e.role);
}
function collectFormats() { return $$(".formats .chk input:checked").map((i) => i.value); }
function collectChecks() {
  return ["chkSmoke", "chkA11y", "chkVisual"]
    .map((id) => $("#" + id)).filter((el) => el && el.checked).map((el) => el.value);
}
function currentRunConfig() {
  const cfg = {
    workflow: state.workflow,
    mode: state.mode, environments: collectEnvs(),
    simulate: $("#simulate").checked, headless: $("#headless").checked,
    report_formats: collectFormats(), report_columns: state.reportColumns,
    checks: collectChecks(),
    trace: $("#optTrace") ? $("#optTrace").checked : false,
    video: $("#optVideo") ? $("#optVideo").checked : false,
    parallel: $("#optParallel") ? Math.max(1, Math.min(8, +$("#optParallel").value || 1)) : 1,
  };
  if (state.workflow === "spec") {
    cfg.document_path = state.specDocumentPath;
    cfg.spec_categories = collectSpecCategories();
    cfg.jira_push = !!($("#jiraPush") && $("#jiraPush").checked);
    return cfg;
  }
  if (state.mode === "plan") cfg.plan_text = $("#planText").value;
  if (state.mode === "document") cfg.document_path = state.documentPath;
  if (state.mode === "github") cfg.github_url = $("#githubUrl").value.trim();
  if (state.mode === "generate") {
    cfg.crawl_url = ($("#crawlUrl") && $("#crawlUrl").value || "").trim();
    const scope = document.querySelector("#crawlScope .scope-opt.active");
    if (scope) { cfg.crawl_pages = +scope.dataset.pages; cfg.crawl_depth = +scope.dataset.depth; }
  }
  return cfg;
}
function setFormats(formats) {
  const want = new Set(formats || []);
  $$(".formats .chk input").forEach((i) => { i.checked = want.has(i.value); });
}

/* ============================ SAVED SUITES ============================ */
function wireSuites() {
  const save = $("#suiteSave"); if (save) save.addEventListener("click", saveSuite);
  const load = $("#suiteLoad"); if (load) load.addEventListener("click", () => {
    const sid = $("#suiteSelect").value; if (sid) loadSuite(sid);
  });
  const del = $("#suiteDelete"); if (del) del.addEventListener("click", () => {
    const sid = $("#suiteSelect").value; if (sid) deleteSuite(sid);
  });
}
function renderSuites(suites) {
  state.suites = suites || [];
  const sel = $("#suiteSelect");
  if (!sel) return;
  const cur = sel.value;
  sel.innerHTML = `<option value="">— none —</option>` +
    state.suites.map((s) => `<option value="${esc(s.id)}">${esc(s.name)}</option>`).join("");
  if (cur) sel.value = cur;
}
async function loadSuites() {
  const cached = cacheGet("suites");
  if (cached) renderSuites(cached);
  try {
    const res = await api("/api/suites");
    if (res.ok) { const d = await res.json(); cacheSet("suites", d.suites || []); renderSuites(d.suites || []); }
  } catch (e) { /* offline: keep cached */ }
}
function saveSuite() {
  openModal("Save this run as a suite", `
    <p class="hint">Save the current test source, target, checks and report options so you can re-run them in one click. Passwords are never saved.</p>
    <label class="field-label">Suite name</label>
    <input type="text" id="suiteName" placeholder="e.g. Staging smoke + a11y" style="width:100%" autocomplete="off" />
    <div class="auth-error hidden" id="suiteErr" style="margin-top:10px"></div>`,
    `<button class="ghost" id="suiteCancel" type="button">Cancel</button><button class="primary" id="suiteConfirm" type="button">Save suite</button>`);
  $("#suiteCancel").onclick = closeModal;
  $("#suiteName").focus();
  $("#suiteConfirm").onclick = async () => {
    const name = ($("#suiteName").value || "").trim();
    const err = $("#suiteErr");
    if (!name) { err.textContent = "Name the suite first."; err.classList.remove("hidden"); return; }
    try {
      const res = await api("/api/suites", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, config: currentRunConfig() }),
      });
      const d = await res.json();
      if (!res.ok) throw new Error(d.detail || "Could not save suite");
      toast(`Saved suite “${name}”.`, "success");
      closeModal();
      loadSuites();
    } catch (e) { err.textContent = e.message; err.classList.remove("hidden"); }
  };
}
function loadSuite(sid) {
  const suite = (state.suites || []).find((s) => s.id === sid);
  if (!suite) { toast("Suite not found.", "error"); return; }
  const cfg = suite.config || {};
  navigate("run");
  applyRunConfig(cfg);
  if (Array.isArray(cfg.report_formats)) setFormats(cfg.report_formats);
  state.reportColumns = Array.isArray(cfg.report_columns) ? cfg.report_columns : null;
  if (cfg.mode === "generate") {
    if ($("#crawlUrl")) $("#crawlUrl").value = cfg.crawl_url || "";
    if (cfg.crawl_pages) {
      const btn = document.querySelector(`#crawlScope .scope-opt[data-pages="${cfg.crawl_pages}"]`);
      if (btn) { $$("#crawlScope .scope-opt").forEach((b) => b.classList.remove("active")); btn.classList.add("active"); }
    }
  }
  updateRunHintForMode();
  toast(`Loaded suite “${suite.name}”.`, "info");
}
async function deleteSuite(sid) {
  const suite = (state.suites || []).find((s) => s.id === sid);
  try {
    await api(`/api/suites/${encodeURIComponent(sid)}`, { method: "DELETE" });
    toast(`Deleted suite${suite ? ` “${suite.name}”` : ""}.`, "info");
    loadSuites();
  } catch (e) { toast("Could not delete suite.", "error"); }
}

function renderEnvSummary() {
  const wrap = $("#envSummary");
  const envs = collectEnvs();
  wrap.innerHTML = envs.length
    ? envs.map((e) => `<div class="env-item"><b>${esc(e.name || "—")}</b> · role <b>${esc(e.role || "user")}</b> · ${esc(e.base_url || "no url")} ${e.username ? "· user " + esc(e.username) : ""}</div>`).join("")
    : `<p class="hint">No environments configured yet.</p>`;
}

function wireUpload() {
  $("#fileInput").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    const info = $("#uploadInfo");
    info.classList.remove("hidden");
    info.textContent = "Uploading & parsing…";
    const fd = new FormData(); fd.append("file", file);
    try {
      const res = await api("/api/upload", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "upload failed");
      state.documentPath = data.document_path;
      state.documentName = file.name;
      info.innerHTML = `Detected <b>${esc(data.doc_type)}</b> ` +
        (data.test_case_count ? `(${data.test_case_count} cases)` : "") +
        `<br/><span style="opacity:.7">${esc((data.preview || "").slice(0, 300))}</span>`;
    } catch (err) { info.textContent = "Error: " + err.message; }
  });
}

function wireSpecUpload() {
  const input = $("#specFileInput");
  if (input) input.addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    const info = $("#specUploadInfo");
    info.classList.remove("hidden");
    info.textContent = "Uploading & parsing…";
    const fd = new FormData(); fd.append("file", file);
    try {
      const res = await api("/api/upload", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "upload failed");
      state.specDocumentPath = data.document_path;
      state.specDocumentName = file.name;
      info.innerHTML = `Loaded <b>${esc(file.name)}</b>` +
        `<br/><span style="opacity:.7">${esc((data.preview || "").slice(0, 300))}</span>`;
      updateRunHintForMode();
    } catch (err) { info.textContent = "Error: " + err.message; state.specDocumentPath = null; }
  });
  const push = $("#jiraPush");
  if (push) push.addEventListener("change", () => {
    if (push.checked && !state.jiraConnected) {
      toast("Connect JIRA first to create issues.", "info");
      openJiraConnect();
      push.checked = false;
    }
    updateJiraSwitchHint();
    updateRunHintForMode();
  });
  const cats = $("#specCategories");
  if (cats) cats.addEventListener("change", updateRunHintForMode);
}

function collectSpecCategories() {
  return $$("#specCategories input:checked").map((i) => i.value);
}

function validateRun(body) {
  const envs = body.environments;
  const hasEnvUrl = envs.some((e) => e.base_url);
  // Workflow 3 (spec): no environments needed — just a document + categories.
  if (body.workflow === "spec") {
    if (!body.document_path) return "Upload a specification (BRD/FSD/TSD) first.";
    if (!body.report_formats.length) return "Pick at least one report format.";
    if (!(body.spec_categories || []).length) return "Pick at least one test-case category.";
    return null;
  }
  if (body.mode === "generate" && !hasEnvUrl) {
    return "Enter a website URL to test.";
  }
  // GitHub is the one mode where an environment is OPTIONAL: with a URL we run
  // live browser tests; with none we do an AI code review of the repo.
  if (body.mode !== "github" && !hasEnvUrl) {
    return "Add at least one environment with a URL before running.";
  }
  if (!body.report_formats.length) return "Pick at least one report format.";
  if (body.mode === "plan" && !(body.plan_text || "").trim()) return "Paste a test plan first.";
  if (body.mode === "document" && !body.document_path) return "Upload a document first.";
  if (body.mode === "github") {
    if (!(body.github_url || "").trim()) return "Enter a GitHub repo URL first.";
    if (state.githubChecking) return "Still checking the repository — one moment.";
    if (!state.githubOk) {
      return state.githubConnected
        ? "This repo isn't readable with your connected account. Check the URL or your access."
        : "This repo isn't readable yet. If it's private (or you hit a rate limit), click “Connect GitHub” first.";
    }
  }
  return null;
}

function buildRunBody() {
  const body = {
    workflow: state.workflow,
    run_name: (($("#runNameInput") && $("#runNameInput").value) || "").trim() || null,
    mode: state.mode,
    environments: collectEnvs(),
    simulate: $("#simulate").checked,
    headless: $("#headless").checked,
    report_formats: collectFormats(),
    report_columns: state.reportColumns,
    checks: collectChecks(),
    trace: $("#optTrace") ? $("#optTrace").checked : false,
    video: $("#optVideo") ? $("#optVideo").checked : false,
    parallel: $("#optParallel") ? Math.max(1, Math.min(8, +$("#optParallel").value || 1)) : 1,
  };
  if (state.workflow === "spec") {
    body.document_path = state.specDocumentPath;
    body.spec_categories = collectSpecCategories();
    body.jira_push = !!($("#jiraPush") && $("#jiraPush").checked && state.jiraConnected);
    body.environments = [];
    return body;
  }
  if (state.mode === "plan") body.plan_text = $("#planText").value;
  if (state.mode === "document") body.document_path = state.documentPath;
  if (state.mode === "github") body.github_url = $("#githubUrl").value.trim();
  if (state.mode === "generate") {
    const url = ($("#crawlUrl").value || "").trim();
    const scope = document.querySelector("#crawlScope .scope-opt.active");
    if (scope) { body.crawl_pages = +scope.dataset.pages; body.crawl_depth = +scope.dataset.depth; }
    if (url) {
      if (!body.environments || !body.environments.length) {
        body.environments = [{ name: "site", role: "user", base_url: url, username: "", password: "" }];
      } else if (!body.environments[0].base_url) {
        body.environments[0].base_url = url;
      }
    }
  }
  // A pending "re-run failed" carries the specific cases to execute directly.
  if (state.rerun.cases && state.rerun.cases.length) body.cases = state.rerun.cases;
  return body;
}

// Shared submit path used by the Run button and by Re-Run. `opts.skipValidate`
// is used when re-running only-failed cases (source inputs may be absent).
async function submitRun(body, opts = {}) {
  if (!opts.skipValidate) {
    const problem = validateRun(body);
    if (problem) { toast(problem, "error"); navigate("run"); return; }
  }

  const btn = $("#runBtn");
  const originalText = btn ? btn.textContent : "▶ Run QA pipeline";
  if (btn) { btn.disabled = true; btn.textContent = "Checking…"; }

  try {
    const res = await api("/api/run", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    const data = await res.json();
    if (!res.ok) {
      if ((data.detail || "").startsWith("NO_OPENAI_KEY")) {
        if (btn) { btn.disabled = false; btn.textContent = originalText; }
        openOpenAIKeyModal(() => $("#runBtn").click());
        return;
      }
      throw new Error(data.detail || "run failed");
    }

    // Success: now update the UI to show the pipeline is running
    navigate("run");
    resetRun();
    if (btn) btn.textContent = "Running…";
    setStatus("running", "Starting…");
    setRunHint(opts.hint || "Starting the pipeline…");
    toast(opts.startToast || "Pipeline started", "info");

    state.rerun.cases = null;   // consumed
    state.currentJobId = data.job_id;
    showCancel(true);
    poll(data.job_id);
  } catch (err) {
    toast(err.message, "error");
    if (btn) { btn.disabled = false; btn.textContent = originalText; }
    showRunError(err.message);
  }
}

function showCancel(on) {
  const c = $("#cancelRunBtn");
  if (!c) return;
  c.classList.toggle("hidden", !on);
  if (on) { c.disabled = false; c.innerHTML = "■ Cancel run"; }
}

async function cancelRun() {
  const jobId = state.currentJobId;
  if (!jobId) return;
  const done = btnLoading("#cancelRunBtn", "Cancelling…");
  setStatus("cancelling", "Cancelling…");
  setRunHint("Stopping the pipeline…");
  try {
    const res = await api(`/api/jobs/${jobId}/cancel`, { method: "POST" });
    if (!res.ok) {
      const d = await res.json().catch(() => ({}));
      throw new Error(d.detail || "Could not cancel the run.");
    }
    toast("Cancelling the run…", "info");
    // The poll loop will flip the UI to the final "cancelled" state.
  } catch (err) {
    done();
    toast(err.message, "error");
  }
}

function wireRun() {
  $("#runBtn").addEventListener("click", () => submitRun(buildRunBody()));
  const cancel = $("#cancelRunBtn");
  if (cancel && !cancel.dataset.wired) {
    cancel.dataset.wired = "1";
    cancel.addEventListener("click", cancelRun);
  }
  const newBtn = $("#newRunBtn");
  if (newBtn && !newBtn.dataset.wired) {
    newBtn.dataset.wired = "1";
    newBtn.addEventListener("click", exitResultsMode);
  }
}

/* ============================ RE-RUN ============================ */
// Build a POST body straight from a saved run spec (passwords never persisted).
function bodyFromSpec(cfg, cases) {
  const body = {
    workflow: cfg.workflow || "functional",
    run_name: cfg.run_name ? `Re-run · ${cfg.run_name}` : null,
    mode: cfg.mode,
    environments: (cfg.environments || []).map((e) => ({
      name: e.name || "default", role: e.role || "user",
      base_url: e.base_url || "", username: e.username || "", password: "",
    })),
    simulate: !!cfg.simulate,
    headless: cfg.headless !== false,
    report_formats: cfg.report_formats || ["xlsx", "csv", "json", "html"],
    report_columns: cfg.report_columns || null,
    checks: cfg.checks || [],
    trace: !!cfg.trace, video: !!cfg.video,
    parallel: cfg.parallel || 1,
  };
  if ((cfg.workflow || "") === "spec") {
    body.document_path = cfg.document_path || null;
    body.spec_categories = cfg.spec_categories || null;
    body.environments = [];
    return body;
  }
  if (cfg.mode === "plan") body.plan_text = cfg.plan_text || "";
  if (cfg.mode === "document") body.document_path = cfg.document_path || null;
  if (cfg.mode === "github") body.github_url = cfg.github_url || "";
  if (cfg.crawl_pages != null) body.crawl_pages = cfg.crawl_pages;
  if (cfg.crawl_depth != null) body.crawl_depth = cfg.crawl_depth;
  if (cases && cases.length) body.cases = cases;
  return body;
}

function specNeedsPassword(cfg) {
  return (cfg.environments || []).some((e) => (e.username || "").trim());
}

// Fetch a run's saved spec and re-run it — either everything or only failed cases.
async function rerunJob(jobId, onlyFailed) {
  let spec;
  try {
    const res = await api(`/api/runs/${jobId}/spec`);
    if (!res.ok) {
      toast(res.status === 404
        ? "Re-run details aren't saved for this run (it may predate this feature or have failed)."
        : "Couldn't load this run's details.", "error");
      return;
    }
    spec = await res.json();
  } catch (e) {
    toast("Couldn't reach the server to re-run.", "error");
    return;
  }

  const cfg = spec.config || {};
  let cases = null;
  if (onlyFailed) {
    const failed = new Set(spec.failed_ids || []);
    cases = (spec.cases || []).filter((c) => failed.has(c.id) && (c.steps || []).length);
    if (!cases.length) {
      toast("No re-runnable failed cases (failures may be code-review/unit-test items). Try Re-run all.", "info");
      return;
    }
  }

  const needsPw = specNeedsPassword(cfg);
  if (needsPw) {
    // Reflect the config into the form and let the user supply passwords.
    applyRunConfig(cfg);
    state.rerun.cases = cases;   // included on the next manual Run (if any)
    navigate("run");
    toast(onlyFailed
      ? `Loaded ${cases.length} failed case(s). Re-enter password(s), then press Run.`
      : "Loaded the run. Re-enter password(s), then press Run.", "info");
    const firstPw = $('#envRows .env-row [data-f="password"]');
    if (firstPw) firstPw.focus();
    return;
  }

  // No credentials needed → run immediately.
  const body = bodyFromSpec(cfg, cases);
  applyRunConfig(cfg);          // keep the form in sync for visibility
  submitRun(body, {
    skipValidate: !!onlyFailed,
    hint: onlyFailed ? `Re-running ${cases.length} failed case(s)…` : "Re-running the full pipeline…",
    startToast: onlyFailed ? `Re-running ${cases.length} failed case(s)` : "Re-running the pipeline",
  });
}
function setStatus(kind, text) {
  const chip = $("#statusChip");
  chip.className = "status-chip " + kind;
  chip.textContent = text || kind;
}
function resetRun() {
  setResultsMode(false);
  // The Pipeline run panel only appears once a run starts (hidden during config).
  const pp = $("#pipelinePanel"); if (pp) pp.classList.remove("hidden");
  // Collapse every config step to its summary so the running view shows only
  // "what you selected" + the live execution below it.
  [1, 2, 3].forEach((n) => collapseStep(n, true));
  $("#progress").textContent = "";
  const el = $("#pipeline");
  if (el) el.innerHTML = `<div class="pipe-empty"><span class="pipe-ico running"></span> Starting the pipeline…</div>`;
  const elapsed = $("#pipeElapsed");
  if (elapsed) elapsed.classList.add("hidden");
  state.pipe.toggled = {};
  renderTokenUsage([], "#runTokenUsage");
  state.rows = [];
}

function renderTokenUsage(events, target) {
  const el = $(target);
  if (!el) return;
  const groups = new Map();
  (events || []).forEach((event) => {
    const stage = event.stage || "Uncategorized";
    const model = event.model || "Unknown model";
    const key = `${stage}\u0000${model}`;
    const row = groups.get(key) || { stage, model, input: 0, output: 0, total: 0 };
    row.input += Number(event.input_tokens || 0);
    row.output += Number(event.output_tokens || 0);
    row.total += Number(event.total_tokens || 0);
    groups.set(key, row);
  });
  if (!groups.size) { el.classList.add("hidden"); el.innerHTML = ""; return; }
  const rows = [...groups.values()];
  const total = rows.reduce((sum, row) => sum + row.total, 0);
  const fmt = (n) => Number(n || 0).toLocaleString();
  el.innerHTML = `<div class="panel-head"><h3>Token usage</h3><span class="token-total">${fmt(total)} total tokens</span></div>
    <div class="table-wrap"><table><thead><tr><th>Stage</th><th>Model</th><th>Input</th><th>Output</th><th>Total</th></tr></thead><tbody>${rows.map((row) =>
    `<tr><td>${esc(row.stage)}</td><td>${esc(row.model)}</td><td class="num">${fmt(row.input)}</td><td class="num">${fmt(row.output)}</td><td class="num">${fmt(row.total)}</td></tr>`
  ).join("")}</tbody></table></div>`;
  el.classList.remove("hidden");
}

/* ---------------------- GitHub Actions–style pipeline view ---------------------- */
// Map a raw progress line to a top-level stage (key + friendly title + glyph).
function pipeStageOf(line) {
  const l = line || "";
  if (/^\[cancelled\]/i.test(l)) return { key: "cancelled", title: "Run cancelled", glyph: "■" };
  if (/^\[error\]/i.test(l)) return { key: "error", title: "Run failed", glyph: "✕" };
  if (/^\[brain\]/i.test(l)) return { key: "setup", title: "Set up run", glyph: "⚙" };
  if (/^\[storage\]/i.test(l)) return { key: "artifacts", title: "Upload artifacts", glyph: "☁" };
  if (/^\[unit-tests\]/i.test(l)) return { key: "unit", title: "Unit tests", glyph: "🧪" };
  if (/^\[\+\]/.test(l)) return { key: "checks", title: "Extra checks", glyph: "✚" };
  const m = l.match(/^\[(\d+)\/(\d+)\]/);
  if (m) {
    const k = +m[1], n = +m[2];
    if (n === 3) return { key: "review", title: "Code review", glyph: "🔍" };
    if (k === 1) return { key: "intake", title: "Intake & understanding", glyph: "📥" };
    if (k === 2) return { key: "generate", title: "Generate test cases", glyph: "🧩" };
    if (k >= 3 && k <= 5) return { key: "execute", title: "Execute tests", glyph: "▶" };
    if (k === 6) return { key: "report", title: "Report", glyph: "📄" };
  }
  return { key: "other", title: "Pipeline", glyph: "•" };
}

function pipeLineSeverity(msg) {
  const l = msg || "";
  if (/^\[error\]/i.test(l)) return "error";
  if (/(execution skipped|execution failed|keeping generated tests|batch failed|reached batch cap|not installed|not available|could not|failed to upload|skipped upload|skipped:)/i.test(l)) return "warn";
  const mf = l.match(/(\d+)\s+failed/i); if (mf && +mf[1] > 0) return "warn";
  const mb = l.match(/(\d+)\s+blocked/i); if (mb && +mb[1] > 0) return "warn";
  return "info";
}

function pipeFmtDur(ms) {
  if (ms == null || isNaN(ms) || ms < 0) return "";
  const s = ms / 1000;
  if (s < 60) return (s < 10 ? s.toFixed(1) : Math.round(s)) + "s";
  const m = Math.floor(s / 60), r = Math.round(s % 60);
  return `${m}m ${String(r).padStart(2, "0")}s`;
}
function pipeFmtRel(ms) {
  if (ms == null || isNaN(ms) || ms < 0) return "";
  const s = Math.floor(ms / 1000);
  if (s < 60) return `+${s}s`;
  const m = Math.floor(s / 60), r = s % 60;
  return `+${m}:${String(r).padStart(2, "0")}`;
}
const SEV_RANK = { info: 0, warn: 1, error: 2 };

function renderPipeline(job) {
  const el = $("#pipeline");
  if (!el) return;
  const lines = job.progress || [];
  const ts = job.progress_ts || [];
  const running = job.status === "running" || job.status === "pending";
  const runStart = job.started_at ? job.started_at * 1000 : (ts.length ? ts[0] * 1000 : null);
  const runEnd = job.finished_at ? job.finished_at * 1000 : (running ? Date.now() : (ts.length ? ts[ts.length - 1] * 1000 : null));

  // Elapsed chip.
  const elapsedEl = $("#pipeElapsed");
  if (elapsedEl) {
    if (runStart != null) {
      elapsedEl.textContent = pipeFmtDur((runEnd ?? Date.now()) - runStart);
      elapsedEl.classList.remove("hidden");
    } else {
      elapsedEl.classList.add("hidden");
    }
  }

  if (!lines.length) {
    el.innerHTML = running
      ? `<div class="pipe-empty"><span class="pipe-ico running"></span> Starting the pipeline…</div>`
      : `<div class="pipe-empty">Configure steps 1 &amp; 2, then press Run QA pipeline.</div>`;
    return;
  }

  // Group consecutive lines into stages (the pipeline runs sequentially).
  const stages = [];
  lines.forEach((msg, i) => {
    const meta = pipeStageOf(msg);
    const t = ts[i] != null ? ts[i] * 1000 : null;
    const sev = pipeLineSeverity(msg);
    let stage = stages[stages.length - 1];
    if (!stage || stage.key !== meta.key) {
      stage = { key: meta.key, title: meta.title, glyph: meta.glyph, lines: [], start: t, end: t, sev: "info" };
      stages.push(stage);
    }
    stage.lines.push({ msg, t, sev });
    if (t != null) stage.end = t;
    if (SEV_RANK[sev] > SEV_RANK[stage.sev]) stage.sev = sev;
  });

  // Resolve per-stage status + duration once; both the flow tracker and the
  // detailed timeline consume this.
  const st = stages.map((stage, idx) => {
    const isLast = idx === stages.length - 1;
    let status;
    if (stage.key === "cancelled") status = "cancelled";
    else if (running && isLast) status = "running";
    else if (stage.sev === "error") status = "error";
    else if (stage.sev === "warn") status = "warn";
    else status = "done";

    // Duration: from this stage's start to the next stage's start (contiguous),
    // or to run end for the final stage.
    let dur = "";
    if (stage.start != null) {
      const endTs = isLast ? (runEnd ?? Date.now()) : (stages[idx + 1].start ?? stage.end);
      dur = pipeFmtDur(endTs - stage.start);
    }
    return { stage, idx, isLast, status, dur };
  });

  const symbolFor = (status) =>
    status === "running" ? "" : status === "error" ? "✕" : status === "warn" ? "!"
      : status === "cancelled" ? "■" : "✓";

  // ---- 1) Horizontal flow tracker (the "pipeline" at a glance) ----
  const cancelled = job.status === "cancelled" || st.some((s) => s.status === "cancelled");
  const overall = cancelled ? "cancelled"
    : running ? "running"
      : st.some((s) => s.status === "error") ? "error"
        : st.some((s) => s.status === "warn") ? "warn" : "done";
  const overallLabel = {
    running: "In progress", error: "Failed", warn: "Completed with warnings",
    done: "Succeeded", cancelled: "Cancelled"
  }[overall];

  const flow = st.map((s, i) => {
    const dotIco = s.status === "running"
      ? `<span class="pipe-spin"></span>`
      : `<span class="pn-sym">${symbolFor(s.status) || s.stage.glyph}</span>`;
    const node = `<div class="pnode ${s.status}" data-jump="${esc(s.stage.key)}" title="${esc(s.stage.title)}">
        <div class="pnode-dot">${dotIco}</div>
        <div class="pnode-meta">
          <div class="pnode-title">${esc(s.stage.title)}</div>
          <div class="pnode-dur">${s.dur || (s.status === "running" ? "running…" : "")}</div>
        </div>
      </div>`;
    const conn = i < st.length - 1
      ? `<div class="pconn ${s.status === "running" ? "running" : "done"}"></div>` : "";
    return node + conn;
  }).join("");

  const flowHtml = `<div class="pipe-flowbar">
      <div class="pipe-flow-head">
        <span class="pipe-status-pill ${overall}"><span class="psp-dot"></span>${overallLabel}</span>
        <span class="pipe-flow-sub">${st.length} stage${st.length === 1 ? "" : "s"}</span>
      </div>
      <div class="pipe-flow" role="list">${flow}</div>
    </div>`;

  // ---- 2) Detailed, drill-down timeline ----
  const detail = st.map((s) => {
    const { stage, status, dur } = s;
    const defOpen = status === "running" || status === "error" || status === "warn" || status === "cancelled";
    const userT = state.pipe.toggled[stage.key];
    const open = userT === undefined ? defOpen : userT;

    const ico = status === "running"
      ? `<span class="pipe-ico running"></span>`
      : `<span class="pipe-ico ${status}">${symbolFor(status)}</span>`;

    const logs = stage.lines.map((ln) => {
      const rel = runStart != null && ln.t != null ? pipeFmtRel(ln.t - runStart) : "";
      const text = String(ln.msg).replace(/^\[[^\]]+\]\s*/, "");
      return `<div class="pipe-log ${ln.sev}"><span class="pipe-lts">${rel}</span><span class="pipe-lmsg">${esc(text)}</span></div>`;
    }).join("");

    return `<div class="pipe-stage ${status} ${open ? "open" : ""}" data-key="${esc(stage.key)}">
      <button class="pipe-stage-head" type="button" aria-expanded="${open}">
        <span class="pipe-spine"></span>
        <span class="pipe-chev">▸</span>
        ${ico}
        <span class="pipe-glyph">${stage.glyph}</span>
        <span class="pipe-title">${esc(stage.title)}</span>
        <span class="pipe-count">${stage.lines.length} step${stage.lines.length === 1 ? "" : "s"}</span>
        <span class="pipe-dur">${dur}</span>
      </button>
      <div class="pipe-logs">${logs}</div>
    </div>`;
  }).join("");

  el.innerHTML = flowHtml + `<div class="pipe-detail-head">Run details</div>` +
    `<div class="pipe-timeline">${detail}</div>`;
}

function wirePipeline() {
  const el = $("#pipeline");
  if (el && !el.dataset.wired) {
    el.dataset.wired = "1";
    el.addEventListener("click", (ev) => {
      // Clicking a flow-tracker node jumps to + expands its detail stage.
      const node = ev.target.closest(".pnode");
      if (node) {
        const key = node.dataset.jump;
        const target = el.querySelector(`.pipe-stage[data-key="${CSS.escape(key)}"]`);
        if (target) {
          state.pipe.toggled[key] = true;
          target.classList.add("open");
          const h = target.querySelector(".pipe-stage-head");
          if (h) h.setAttribute("aria-expanded", "true");
          target.scrollIntoView({ behavior: "smooth", block: "nearest" });
        }
        return;
      }
      const head = ev.target.closest(".pipe-stage-head");
      if (!head) return;
      const stage = head.closest(".pipe-stage");
      const key = stage && stage.dataset.key;
      if (!key) return;
      const nowOpen = !stage.classList.contains("open");
      state.pipe.toggled[key] = nowOpen;
      stage.classList.toggle("open", nowOpen);
      head.setAttribute("aria-expanded", String(nowOpen));
    });
  }
  const raw = $("#rawLogsToggle");
  if (raw && !raw.dataset.wired) {
    raw.dataset.wired = "1";
    raw.addEventListener("click", () => {
      state.pipe.raw = !state.pipe.raw;
      raw.classList.toggle("on", state.pipe.raw);
      $("#pipeline").classList.toggle("hidden", state.pipe.raw);
      $("#progress").classList.toggle("hidden", !state.pipe.raw);
    });
  }
}

function poll(jobId) {
  clearInterval(state.pollTimer);
  let misses = 0;
  state.pollTimer = setInterval(async () => {
    let res;
    try { res = await api(`/api/jobs/${jobId}`); }
    catch (e) { return; }  // transient network hiccup, retry next tick
    if (res.status === 404) {
      // The job no longer exists — server was restarted mid-run.
      if (++misses >= 3) {
        clearInterval(state.pollTimer);
        resetRunBtn();
        state.currentJobId = null;
        const msg = "The server restarted while this run was in progress, so the job was lost. " +
          "This usually happens when the server is started with --reload. Start it without --reload, then run again.";
        $("#progress").textContent = msg;
        showRunError(msg);
        toast("Server restarted mid-run — please run again", "error");
      }
      return;
    }
    misses = 0;
    const job = await res.json();
    const pre = $("#progress");
    const atBottom = pre.scrollHeight - pre.scrollTop - pre.clientHeight < 40;
    pre.textContent = (job.progress || []).join("\n");
    if (atBottom) pre.scrollTop = pre.scrollHeight;
    renderPipeline(job);
    renderTokenUsage(job.token_usage || [], "#runTokenUsage");
    if (job.status === "running") { setStatus("running", "Running"); setRunHint("Pipeline is running…"); }
    if (job.status === "done" || job.status === "error" || job.status === "cancelled") {
      clearInterval(state.pollTimer);
      resetRunBtn();
      state.currentJobId = null;
      if (job.status === "done") {
        setStatus("done", "Completed");
        const s = job.summary || {};
        if (s.workflow === "spec") {
          const n = s.total || (s.spec_rows || []).length;
          const jira = s.jira_summary ? ` · ${s.jira_summary}` : "";
          setRunHint(`Designed ${n} test case(s).${jira}`);
          toast(`Designed ${n} test case(s).${jira}`, "success");
          onDoneSpec(job, jobId);
        } else {
          setRunHint(`Run complete — ${s.passed || 0}/${s.total || 0} passed.`);
          toast(`Run complete — ${s.passed || 0}/${s.total || 0} passed`, "success");
          onDone(job, jobId);
        }
      } else if (job.status === "cancelled") {
        toast("Run cancelled", "info");
        showRunCancelled();
      } else {
        toast(job.error || "Run failed", "error");
        showRunError(job.error);
      }
    }
  }, 1000);
}
function resetRunBtn() {
  const btn = $("#runBtn");
  if (btn) { btn.disabled = false; btn.textContent = "▶ Run QA pipeline"; }
  showCancel(false);
}

/* ---- Results mode: after a run ends, hide the config form and show only the
   outcome (or the failure), with a clean way to start over. ---- */
function setResultsMode(on) {
  const sec = document.querySelector('.view[data-page="run"]');
  if (sec) sec.classList.toggle("run-finished", on);
  const runBtn = $("#runBtn");
  const newBtn = $("#newRunBtn");
  if (runBtn) runBtn.classList.toggle("hidden", on);
  if (newBtn) newBtn.classList.toggle("hidden", !on);
}
function exitResultsMode() {
  setResultsMode(false);
  // Back to configuration → tuck the Pipeline run panel away until the next run.
  const pp = $("#pipelinePanel"); if (pp) pp.classList.add("hidden");
  const el = $("#pipeline");
  if (el) el.innerHTML = `<div class="pipe-empty">Configure the steps above, then press Run QA pipeline.</div>`;
  const elapsed = $("#pipeElapsed"); if (elapsed) elapsed.classList.add("hidden");
  renderTokenUsage([], "#runTokenUsage");
  setStatus("idle", "Idle");
  updateRunHintForMode();
  // Reopen the "what to test" step so a new run can be reconfigured quickly.
  focusStep(2);
}
// Render a clean result/fail card into the pipeline panel, tucking the raw run
// log into a collapsible <details> below it.
function renderRunResult(kind, iconText, title, bodyHtml) {
  const el = $("#pipeline");
  if (!el) return;
  const prior = el.innerHTML || "";
  const hasLog = prior && !prior.includes("pipe-empty");
  const logBlock = hasLog
    ? `<details class="run-log-details"><summary>Show run log</summary>${prior}</details>`
    : "";
  el.innerHTML =
    `<div class="run-result ${kind}">
       <div class="rr-icon">${iconText}</div>
       <div class="rr-body"><h3>${esc(title)}</h3>${bodyHtml}</div>
     </div>${logBlock}`;
  const nw = el.querySelector("#rrNew");
  if (nw) nw.addEventListener("click", exitResultsMode);
  const retry = el.querySelector("#rrRetry");
  if (retry) retry.addEventListener("click", () => submitRun(buildRunBody()));
}
function friendlyError(message) {
  const m = (message || "").trim();
  if (!m) return "The run failed before it could finish. Please try again.";
  return m;
}
function showRunError(message) {
  setStatus("error", "Failed");
  setRunHint("Run failed.");
  renderRunResult("error", "✕", "Run failed",
    `<p class="rr-msg">${esc(friendlyError(message))}</p>
     <div class="rr-actions">
       <button class="primary" id="rrRetry" type="button">↻ Try again</button>
       <button class="ghost" id="rrNew" type="button">＋ New run</button>
     </div>`);
  setResultsMode(true);
}
function showRunCancelled() {
  setStatus("cancelled", "Cancelled");
  setRunHint("Run cancelled.");
  renderRunResult("cancel", "■", "Run cancelled",
    `<p>You stopped this run before it finished, so no report was generated.</p>
     <div class="rr-actions">
       <button class="primary" id="rrRetry" type="button">▶ Run again</button>
       <button class="ghost" id="rrNew" type="button">＋ New run</button>
     </div>`);
  setResultsMode(true);
}

/* ============================ RESULTS / DASHBOARD ============================ */
function onDone(job, jobId) {
  const s = job.summary || {};
  const cases = s.cases || [];
  const verdicts = indexBy(s.verdicts || [], "test_id");
  const results = indexBy(s.results || [], "test_id");
  state.rows = cases.map((c) => ({ c, v: verdicts[c.id] || {}, r: results[c.id] || {} }));
  state.lastJob = jobId;

  renderDashboard(s, state.rows);
  renderTable(state.rows);
  if (job.has_report) loadDownloads(jobId);
  const nm = s.run_name || job.name || formatRunId(jobId);
  const nmEl = $("#ovLatestName");
  if (nmEl) nmEl.textContent = nm ? `· ${nm}` : "";

  navigate("overview");   // loads aggregate KPIs + runs, and reveals the latest-run detail
}
// Spec workflow finishes with a designed test-case document (no pass/fail), so
// we show the downloads + a category summary on the run page and refresh Reports.
function onDoneSpec(job, jobId) {
  const s = job.summary || {};
  const rows = s.spec_rows || [];
  const byCat = {};
  rows.forEach((r) => { const c = r.category || "Functional"; byCat[c] = (byCat[c] || 0) + 1; });
  const chips = Object.entries(byCat)
    .map(([c, n]) => `<span class="chip">${esc(c)} · ${n}</span>`).join(" ");
  const jira = s.jira_summary ? `<div class="callout" style="margin-top:12px">${esc(s.jira_summary)}</div>` : "";
  const lead = s.jira_summary
    ? "Your specification was analyzed and the suite was created in JIRA. Download the same cases below in Excel or CSV."
    : "Your specification was analyzed and a comprehensive suite was designed. Download it below in Excel or CSV.";
  renderRunResult("success", "✓", `Designed ${rows.length} test case(s)`,
    `<p>${lead}</p>
     <div class="chips">${chips}</div>
     <div id="specDownloads" class="downloads"></div>
     ${jira}
     <div class="rr-actions"><button class="ghost" id="rrNew" type="button">＋ New run</button></div>`);
  setResultsMode(true);
  state.lastJob = jobId;
  loadHistory();
  if (job.has_report) loadDownloadsInto(jobId, "#specDownloads");
}
function indexBy(arr, key) { const o = {}; arr.forEach((x) => (o[x[key]] = x)); return o; }

function renderDashboard(s, rows) {
  const total = s.total || rows.length;
  const pass = rows.filter((x) => x.v.status === "PASS").length;
  const fail = rows.filter((x) => x.v.status === "FAIL").length;
  const blocked = rows.filter((x) => x.v.status === "BLOCKED").length;
  const rate = total ? Math.round((pass / total) * 100) : 0;
  $("#kpiTotal").textContent = total;
  $("#kpiPass").textContent = pass;
  $("#kpiFail").textContent = fail;
  $("#kpiBlocked").textContent = blocked;
  $("#kpiRate").textContent = rate + "%";
  renderTokenUsage(s.token_usage || [], "#overviewTokenUsage");

  drawDonut([
    { label: "Passed", value: pass, color: "var(--ok)" },
    { label: "Failed", value: fail, color: "var(--fail)" },
    { label: "Blocked", value: blocked, color: "var(--blocked)" },
  ], rate);

  renderIssues(rows);
}

function drawDonut(segments, ratePct) {
  const svg = $("#donut");
  const total = segments.reduce((a, b) => a + b.value, 0) || 1;
  const R = 15.915; let offset = 25;
  svg.innerHTML = `<circle cx="21" cy="21" r="${R}" stroke="var(--surface-3)"></circle>`;
  segments.forEach((seg) => {
    if (seg.value <= 0) return;
    const len = (seg.value / total) * 100;
    const c = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    c.setAttribute("cx", "21"); c.setAttribute("cy", "21"); c.setAttribute("r", R);
    c.setAttribute("stroke", seg.color);
    c.setAttribute("stroke-dasharray", `${len} ${100 - len}`);
    c.setAttribute("stroke-dashoffset", `${offset}`);
    svg.appendChild(c);
    offset = (offset - len + 100) % 100;
  });
  $("#donutPct").textContent = ratePct + "%";
  $("#donutLegend").innerHTML = segments
    .map((s) => `<span><span class="dot" style="background:${s.color}"></span>${s.label} · <b>${s.value}</b></span>`).join("");
}

function renderIssues(rows) {
  const issues = rows.filter((x) => x.v.status === "FAIL" || x.v.status === "BLOCKED");
  $("#issuesCount").textContent = issues.length ? `${issues.length} to review` : "";
  const wrap = $("#issuesList");
  if (!issues.length) {
    wrap.innerHTML = `<div class="issue-ok"><span class="big">✓</span>All tests passed. No issues found.</div>`;
    return;
  }
  wrap.innerHTML = issues.map(({ c, v, r }) => `
    <div class="issue">
      <span class="issue-dot ${esc(v.status)}"></span>
      <div class="issue-main">
        <div class="issue-title">${esc(c.id)} · ${esc(c.module)} — ${esc(c.scenario)}</div>
        <div class="issue-sub">${esc(v.remarks || v.reasoning || r.actual_result || "")}</div>
      </div>
      <span class="issue-badge badge ${esc(v.status)}">${esc(v.status)}</span>
    </div>`).join("");
}

function renderTable(rows) {
  const tbody = $("#results tbody");
  tbody.innerHTML = "";
  rows.forEach((row, i) => {
    const { c, v } = row;
    const tr = document.createElement("tr");
    tr.className = "row-main";
    tr.dataset.search = `${c.id} ${c.module} ${c.test_type} ${c.role} ${v.status}`.toLowerCase();
    tr.innerHTML =
      `<td class="col-exp"><span class="exp-caret">▶</span></td>` +
      `<td class="mono-id">${esc(c.id)}</td>` +
      `<td>${esc(c.module)}</td>` +
      `<td><span class="tag">${esc(c.test_type || "Functional")}</span></td>` +
      `<td>${esc(c.role || "default")}</td>` +
      `<td>${esc(c.priority || "")}</td>` +
      `<td><span class="badge ${esc(v.status || "BLOCKED")}">${esc(v.status || "BLOCKED")}</span></td>` +
      `<td><span class="sev ${esc(v.severity || "None")}">${esc(v.severity || "None")}</span></td>`;
    tbody.appendChild(tr);

    const detail = document.createElement("tr");
    detail.className = "detail-row hidden";
    detail.innerHTML = `<td colspan="8">${detailHtml(row)}</td>`;
    tbody.appendChild(detail);
    tr.addEventListener("click", () => { tr.classList.toggle("open"); detail.classList.toggle("hidden"); });
  });
}

const STEP_ICON = {
  navigate: "🧭", type: "⌨", click: "🖱", expect_text: "🔎",
  expect_url: "🔗", expect_no_access: "🚫", error: "⚠",
};

function detailHtml(row) {
  const { c, v, r } = row;
  const ac = (c.acceptance_criteria || []).map((a) => `<li>${esc(a)}</li>`).join("") || "<li>—</li>";
  const steps = (c.steps || []).map((s) => `<li>${esc(s.action)} ${esc(s.target || "")} ${esc(s.value || "")}</li>`).join("");
  // Rich step-by-step timeline from the execution trace.
  const trace = r.step_results || [];
  const timeline = trace.map((s, i) => `
    <li class="tl-item ${s.ok ? "tl-ok" : "tl-bad"}">
      <span class="tl-dot">${s.ok ? "✓" : "✗"}</span>
      <div class="tl-body">
        <div class="tl-head"><span class="tl-num">${i + 1}</span>
          <span class="tl-icon">${STEP_ICON[s.action] || "•"}</span>
          <b>${esc(s.action)}</b> <span class="tl-target">${esc(s.target || "")}</span></div>
        <div class="tl-detail">${esc(s.detail || "")}</div>
      </div>
    </li>`).join("");
  const td = c.test_data && Object.keys(c.test_data).length
    ? Object.entries(c.test_data).map(([k, val]) => `${esc(k)}=${esc(val)}`).join(", ") : "—";
  let shot = "";
  if (r.screenshot_b64) {
    const url = "data:image/png;base64," + r.screenshot_b64;
    shot = `<div class="shot"><a href="${url}" target="_blank">Open screenshot ↗</a><br/><img src="${url}" alt="screenshot" loading="lazy"/></div>`;
  }
  const err = r.error ? `<div class="detail-block"><h4>Error</h4><p class="step-bad">${esc(r.error)}</p></div>` : "";
  // Network + console viewer (evidence captured live in the browser).
  const con = r.console_logs || [], net = r.network_logs || [];
  let logs = "";
  if (con.length || net.length) {
    const conRows = con.length
      ? `<div class="log-group"><span class="log-title">Console errors (${con.length})</span><ul class="log-list console">${con.map((l) => `<li>${esc(l)}</li>`).join("")}</ul></div>` : "";
    const netRows = net.length
      ? `<div class="log-group"><span class="log-title">Network issues (${net.length})</span><ul class="log-list network">${net.map((l) => `<li>${esc(l)}</li>`).join("")}</ul></div>` : "";
    logs = `<div class="detail-block"><h4>Network &amp; console</h4><div class="logs">${conRows}${netRows}</div></div>`;
  }
  // AI "why it failed & how to fix" — only for failing/blocked tests.
  let aifix = "";
  const isFail = (v.status === "FAIL" || v.status === "BLOCKED");
  if (isFail && (v.root_cause || v.suggested_fix)) {
    aifix = `<div class="aifix">
      <div class="aifix-head">✦ AI diagnosis</div>
      ${v.root_cause ? `<div class="aifix-row"><span class="aifix-label">Why it failed</span><p>${esc(v.root_cause)}</p></div>` : ""}
      ${v.suggested_fix ? `<div class="aifix-row"><span class="aifix-label">How to fix</span><p>${esc(v.suggested_fix)}</p></div>` : ""}
    </div>`;
  }
  return `<div class="detail-inner">
    <div>
      ${aifix}
      <div class="detail-block"><h4>Scenario</h4><p>${esc(c.scenario)}</p></div>
      <div class="detail-block"><h4>Description</h4><p>${esc(c.description || "—")}</p></div>
      <div class="detail-block"><h4>Preconditions</h4><p>${esc(c.preconditions || "—")}</p></div>
      <div class="detail-block"><h4>Acceptance criteria</h4><ul>${ac}</ul></div>
      <div class="detail-block"><h4>Steps performed</h4><ol class="steps-list">${steps || "<li>—</li>"}</ol></div>
      <div class="detail-block"><button class="ghost sm export-pw" data-tid="${esc(c.id)}">⤓ Export Playwright script</button></div>
    </div>
    <div>
      <div class="detail-block"><h4>Test data used</h4><p>${td}</p></div>
      <div class="detail-block"><h4>Expected result</h4><p>${esc(c.expected_result || "—")}</p></div>
      <div class="detail-block"><h4>Actual result</h4><div class="actual">${esc(r.actual_result || "Not run")}</div></div>
      ${timeline ? `<div class="detail-block"><h4>Step-by-step timeline</h4><ul class="timeline">${timeline}</ul></div>` : ""}
      <div class="detail-block"><h4>Verdict</h4><p><span class="badge ${esc(v.status || "BLOCKED")}">${esc(v.status || "BLOCKED")}</span> — ${esc(v.remarks || v.reasoning || "")}</p></div>
      ${logs}${err}${shot}
    </div>
  </div>`;
}

function pyStr(s) { return '"' + String(s || "").replace(/\\/g, "\\\\").replace(/"/g, '\\"') + '"'; }
function pyValue(value) {
  const v = String(value == null ? "" : value);
  if (v === "{username}") return "USERNAME";
  if (v === "{password}") return "PASSWORD";
  if (/\{username\}|\{password\}/.test(v)) {
    return "f" + pyStr(v.replace(/\{username\}/g, "{USERNAME}").replace(/\{password\}/g, "{PASSWORD}"));
  }
  return pyStr(v);
}
function buildPlaywrightScript(row) {
  const { c } = row;
  const base = (collectEnvs().find((e) => e.base_url) || {}).base_url || "https://example.com";
  const lines = [];
  (c.steps || []).forEach((s) => {
    const t = s.target || "", val = s.value || "";
    switch (s.action) {
      case "navigate": lines.push(`    page.goto(urljoin(BASE_URL, ${pyStr(t)}))`); break;
      case "type": lines.push(`    page.fill(${pyStr(t)}, ${pyValue(val)})`); break;
      case "click": lines.push(`    page.click(${pyStr(t)})`); break;
      case "expect_text": lines.push(`    assert ${pyStr((val || "").toLowerCase())} in page.inner_text("body").lower(), "text not found: ${esc(val)}"`); break;
      case "expect_url": lines.push(`    assert ${pyStr((val || "").toLowerCase())} in page.url.lower(), "unexpected URL"`); break;
      case "expect_no_access":
        lines.push(`    page.goto(urljoin(BASE_URL, ${pyStr(t)}))`);
        lines.push(`    assert any(k in page.url.lower() for k in ("login", "signin", "auth")), "access should be denied"`);
        break;
      default: lines.push(`    # unsupported step: ${s.action} ${t}`);
    }
  });
  return `"""Playwright test generated by QA Agent for ${c.id} — ${(c.scenario || "").replace(/"/g, "'")}
Run:  pip install playwright && playwright install chromium && python ${c.id}_test.py
"""
from urllib.parse import urljoin
from playwright.sync_api import sync_playwright

BASE_URL = ${pyStr(base)}
USERNAME = "your-username"   # fill in if the flow needs login
PASSWORD = "your-password"

def run(page):
${lines.join("\n") || "    pass"}
    print("PASS: ${c.id}")

if __name__ == "__main__":
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        page = browser.new_context().new_page()
        try:
            run(page)
        finally:
            browser.close()
`;
}
function exportPlaywright(tid) {
  const row = (state.rows || []).find((x) => x.c.id === tid);
  if (!row) { toast("Test not found.", "error"); return; }
  const script = buildPlaywrightScript(row);
  const blob = new Blob([script], { type: "text/x-python" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `${tid}_test.py`;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  toast(`Exported ${tid}_test.py`, "success");
}

function wireFilter() {
  const resultsEl = $("#results");
  if (resultsEl) resultsEl.addEventListener("click", (e) => {
    const b = e.target.closest(".export-pw");
    if (b) { e.stopPropagation(); exportPlaywright(b.dataset.tid); }
  });
  $("#filterInput").addEventListener("input", (e) => {
    const q = e.target.value.trim().toLowerCase();
    let visible = 0;
    $$("#results tbody tr.row-main").forEach((tr) => {
      const match = !q || tr.dataset.search.includes(q);
      tr.classList.toggle("hidden", !match);
      const d = tr.nextElementSibling;
      if (!match) { tr.classList.remove("open"); if (d) d.classList.add("hidden"); }
      if (match) visible++;
    });
    $("#emptyFilter").classList.toggle("hidden", visible > 0);
  });
}

/* ============================ GITHUB ============================ */
function wireGithub() {
  const input = $("#githubUrl");
  if (input) {
    input.addEventListener("input", () => {
      state.githubOk = false;
      clearTimeout(state.githubTimer);
      state.githubTimer = setTimeout(() => checkGithub(input.value), 600);
    });
  }
  const connect = $("#githubConnect");
  if (connect) connect.addEventListener("click", openGithubConnect);
  const disc = $("#githubDisconnect");
  if (disc) disc.addEventListener("click", disconnectGithub);
  const sel = $("#githubRepoSelect");
  if (sel) sel.addEventListener("change", () => {
    const url = sel.value;
    if (url && $("#githubUrl")) { $("#githubUrl").value = url; checkGithub(url, true); }
  });
}

/* Connect via a Personal Access Token — works for everyone, no server setup. */
function openGithubConnect() {
  openModal("Connect GitHub", `
    <div class="modal-brand gh"><span class="modal-brand-logo">${GH_LOGO}</span><b>GitHub</b></div>
    <p class="hint">Paste a GitHub <b>Personal Access Token</b>. This lets the app read your
    private repos, list your repositories, and avoid public API rate limits.</p>
    <ol class="gh-steps">
      <li>Open <a href="https://github.com/settings/tokens/new?scopes=repo&description=QA%20Copilot" target="_blank" rel="noopener">github.com → Settings → Developer settings → Personal access tokens ↗</a></li>
      <li>Give it <b>repo</b> scope (classic token) or <b>Contents: read-only</b> (fine-grained), then Generate.</li>
      <li>Copy it and paste below.</li>
    </ol>
    <label class="field-label">Personal Access Token</label>
    <input type="password" id="ghToken" placeholder="ghp_… or github_pat_…" style="width:100%" autocomplete="off" />
    <div class="auth-error hidden" id="ghConnErr" style="margin-top:10px"></div>`,
    `<button class="ghost" id="ghConnCancel" type="button">Cancel</button><button class="primary" id="ghConnSave" type="button">Connect</button>`);
  $("#ghConnCancel").onclick = closeModal;
  $("#ghToken").focus();
  $("#ghToken").addEventListener("keydown", (e) => { if (e.key === "Enter") $("#ghConnSave").click(); });
  $("#ghConnSave").onclick = async () => {
    const token = ($("#ghToken").value || "").trim();
    const err = $("#ghConnErr");
    if (!token) { err.textContent = "Paste a token first."; err.classList.remove("hidden"); return; }
    err.classList.add("hidden");
    const done = btnLoading("#ghConnSave", "Connecting to GitHub…");
    try {
      const res = await api("/api/github/connect", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token }),
      });
      const d = await res.json();
      if (!res.ok) throw new Error(d.detail || "Could not connect");
      state.githubConnected = true; state.githubLogin = d.login;
      toast(`Connected to GitHub as ${d.login}.`, "success");
      closeModal();
      renderGithubConn();
      loadGithubRepos();
      loadGithubSetting();
      if (state.mode === "github" && $("#githubUrl").value) checkGithub($("#githubUrl").value, true);
    } catch (e) {
      err.textContent = e.message; err.classList.remove("hidden");
      done();
    }
  };
}

async function disconnectGithub() {
  const done = btnLoading("#githubDisconnect", "Disconnecting…");
  try {
    await api("/api/github/disconnect", { method: "POST" });
    state.githubConnected = false; state.githubLogin = null;
    toast("Disconnected from GitHub.", "info");
    renderGithubConn(); loadGithubSetting();
    const sel = $("#githubRepoSelect");
    if (sel) sel.innerHTML = `<option value="">Select a repository…</option>`;
    $("#githubRepoPick") && $("#githubRepoPick").classList.add("hidden");
  } catch (e) { toast("Could not disconnect.", "error"); done(); }
}

// Warm state from cache so the first render (Settings/GitHub tab) is instant.
function applyCaches() {
  const g = cacheGet("github");
  if (g) {
    state.githubConfigured = !!g.configured;
    state.githubConnected = !!g.connected;
    state.githubLogin = g.login || null;
  }
  const o = cacheGet("openai");
  if (o) state.openaiBaseUrl = o.base_url || "";
}

async function fetchGithubStatus() {
  setChecking("#ghStatus", true);
  try {
    const res = await api("/api/github/status");
    const d = await res.json();
    state.githubConfigured = !!d.configured;
    state.githubConnected = !!d.connected;
    state.githubLogin = d.login || null;
    cacheSet("github", { configured: state.githubConfigured, connected: state.githubConnected, login: state.githubLogin });
  } catch (e) { setChecking("#ghStatus", false); return; /* offline: keep cached */ }
  renderGithubConn();
  renderGithubSettingHint();
  if (state.githubConnected) loadGithubRepos();
}

function refreshGithubConn() {
  renderGithubConn();      // instant from cache-warmed state
  fetchGithubStatus();     // background refresh
}

function renderGithubConn() {
  const status = $("#ghConnStatus");
  const connectBtn = $("#githubConnect");
  const disc = $("#githubDisconnect");
  if (!status) return;
  if (state.githubConnected) {
    status.innerHTML = `Connected as <b>${esc(state.githubLogin || "GitHub user")}</b>`;
    status.className = "gh-conn-status ok";
    if (connectBtn) connectBtn.classList.add("hidden");
    if (disc) disc.classList.remove("hidden");
  } else {
    status.textContent = "Not connected — public repos still work; connect for private repos & your repo list.";
    status.className = "gh-conn-status";
    if (connectBtn) connectBtn.classList.remove("hidden");
    if (disc) disc.classList.add("hidden");
  }
}

async function loadGithubRepos() {
  const pick = $("#githubRepoPick");
  const sel = $("#githubRepoSelect");
  if (!pick || !sel) return;
  try {
    const res = await api("/api/github/repos");
    const d = await res.json();
    state.githubRepos = (d.repos || []).map((r) => ({
      full_name: r.full_name, name: (r.full_name || "").split("/").pop(),
      html_url: r.html_url, private: !!r.private, language: r.language || "",
    }));
    if (!d.connected || !state.githubRepos.length) { pick.classList.add("hidden"); return; }
    sel.innerHTML = `<option value="">Select a repository…</option>` +
      d.repos.map((r) => `<option value="${esc(r.html_url)}">${esc(r.full_name)}${r.private ? " (private)" : ""}${r.language ? " · " + esc(r.language) : ""}</option>`).join("");
    pick.classList.remove("hidden");
  } catch (e) { pick.classList.add("hidden"); }
}

/* ========================= LLM PROVIDER CARD (inline settings) ========================= */
const LLM_PROVIDERS = {
  openai: {
    label: "OpenAI",
    keyUrl: "https://platform.openai.com/api-keys",
    keyUrlLabel: "Get a free key at platform.openai.com/api-keys →",
    placeholder: "sk-proj-…",
    models: [
      { id: "gpt-4o-mini", label: "GPT-4o Mini (fast, cheap)" },
      { id: "gpt-4o", label: "GPT-4o" },
      { id: "gpt-4-turbo", label: "GPT-4 Turbo" },
      { id: "gpt-3.5-turbo", label: "GPT-3.5 Turbo" },
    ],
  },
  groq: {
    label: "Groq",
    keyUrl: "https://console.groq.com/keys",
    keyUrlLabel: "Get a free key at console.groq.com/keys →",
    placeholder: "gsk_…",
    models: [
      { id: "llama-3.3-70b-versatile", label: "Llama 3.3 70B (recommended)" },
      { id: "llama-3.1-70b-versatile", label: "Llama 3.1 70B" },
      { id: "mixtral-8x7b-32768", label: "Mixtral 8x7B" },
      { id: "gemma2-9b-it", label: "Gemma 2 9B" },
    ],
  },
  gemini: {
    label: "Google Gemini",
    keyUrl: "https://aistudio.google.com/app/apikey",
    keyUrlLabel: "Get a free key at aistudio.google.com →",
    placeholder: "AIza…",
    models: [
      { id: "gemini-2.0-flash", label: "Gemini 2.0 Flash (recommended)" },
      { id: "gemini-1.5-flash", label: "Gemini 1.5 Flash" },
      { id: "gemini-1.5-pro", label: "Gemini 1.5 Pro" },
    ],
  },
};

let _llmCurrentProvider = "openai";
let _llmSavedData = null;  // last fetched settings data

function initLLMProviderCard() {
  const tabs = $$("#llmProviderTabs .llm-tab");
  const modelSel = $("#llmModelSelect");
  const apiKeyInp = $("#llmApiKeyInput");
  const saveBtn = $("#llmSaveBtn");
  const removeBtn = $("#llmRemoveBtn");
  const keyLink = $("#llmKeyLink");
  if (!tabs || !modelSel || !apiKeyInp || !saveBtn) return;

  function setProvider(prov) {
    _llmCurrentProvider = prov;
    const cfg = LLM_PROVIDERS[prov] || LLM_PROVIDERS.openai;
    // Update tab active state
    tabs.forEach(t => t.classList.toggle("active", t.dataset.provider === prov));
    // Populate model dropdown
    modelSel.innerHTML = cfg.models.map(m =>
      `<option value="${esc(m.id)}">${esc(m.label)}</option>`
    ).join("");
    // Restore saved model for this provider
    if (_llmSavedData && _llmSavedData.provider === prov && _llmSavedData.model) {
      modelSel.value = _llmSavedData.model;
    }
    // Update placeholder & key link
    apiKeyInp.placeholder = cfg.placeholder || "Paste your API key…";
    if (keyLink) { keyLink.href = cfg.keyUrl; keyLink.textContent = cfg.keyUrlLabel; }
  }

  tabs.forEach(tab => {
    tab.addEventListener("click", () => setProvider(tab.dataset.provider));
  });

  saveBtn.addEventListener("click", async () => {
    const key = (apiKeyInp.value || "").trim();
    if (!key) { toast("Paste your API key first.", "error"); return; }
    const model = modelSel.value || "";
    const done = btnLoading("#llmSaveBtn", "Verifying…");
    try {
      const res = await api("/api/settings/openai", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ api_key: key, provider: _llmCurrentProvider, model }),
      });
      const d = await res.json();
      if (!res.ok) throw new Error(d.detail || "Could not save key");
      const provLabel = LLM_PROVIDERS[_llmCurrentProvider]?.label || _llmCurrentProvider;
      toast(`${provLabel} key saved.`, "success");
      apiKeyInp.value = "";
      done();
      loadOpenAIKeySetting();
    } catch (e) {
      toast(e.message, "error");
      done();
    }
  });

  if (removeBtn) {
    removeBtn.addEventListener("click", async () => {
      if (!confirm("Remove your saved API key?")) return;
      const done = btnLoading("#llmRemoveBtn", "Removing…");
      try {
        await api("/api/settings/openai", { method: "DELETE" });
        toast("API key removed.", "info");
        loadOpenAIKeySetting();
      } catch (e) { toast("Could not remove key.", "error"); done(); }
    });
  }

  // Initialize default provider
  setProvider("openai");
}

function renderOpenAIKey(d) {
  if (!d) return;
  _llmSavedData = d;
  state.openaiBaseUrl = d.base_url || "";
  const badge = $("#openaiStatus");
  const hint = $("#openaiHint");
  const removeBtn = $("#llmRemoveBtn");
  const setBadge = (text, cls) => {
    if (badge) { badge.textContent = text; badge.className = "conn-badge " + cls; }
  };
  if (d.user_key_set) {
    const provLabel = LLM_PROVIDERS[d.provider]?.label || (d.provider || "OpenAI");
    const modelLabel = d.model || "default model";
    if (hint) hint.innerHTML = `<b>${esc(provLabel)}</b> · <code>${esc(modelLabel)}</code> · Key: <code>${esc(d.masked)}</code> — encrypted and stored to your account.`;
    setBadge(`${provLabel} connected`, "ok");
    if (removeBtn) removeBtn.style.display = "";
    // Set the active tab to saved provider
    const savedProv = d.provider || "openai";
    _llmCurrentProvider = savedProv;
    const tabs = $$("#llmProviderTabs .llm-tab");
    if (tabs) tabs.forEach(t => t.classList.toggle("active", t.dataset.provider === savedProv));
    // Set saved model in dropdown
    const modelSel = $("#llmModelSelect");
    if (modelSel && d.model) {
      // Rebuild dropdown for this provider then select
      const cfg = LLM_PROVIDERS[savedProv] || LLM_PROVIDERS.openai;
      modelSel.innerHTML = cfg.models.map(m =>
        `<option value="${esc(m.id)}">${esc(m.label)}</option>`).join("");
      modelSel.value = d.model;
    }
  } else {
    if (hint) hint.textContent = "Choose an AI provider and add your API key to run tests.";
    setBadge("Not configured", "warn");
    if (removeBtn) removeBtn.style.display = "none";
  }
}

async function fetchOpenAIKeyStatus() {
  setChecking("#openaiStatus", true);
  try {
    const res = await api("/api/settings/openai");
    const d = await res.json();
    cacheSet("openai", d);
    renderOpenAIKey(d);
  } catch (e) { setChecking("#openaiStatus", false); }
}

function loadOpenAIKeySetting() {
  const c = cacheGet("openai");
  if (c) renderOpenAIKey(c);
  fetchOpenAIKeyStatus();
}

// Keep backward-compat alias for any callers that still use the old modal
function openOpenAIKeyModal(onSaved) {
  navigate("settings");
  if (typeof onSaved === "function") {
    // After navigating to settings, let the user save and then call onSaved
    const orig = loadOpenAIKeySetting;
    loadOpenAIKeySetting = function (...args) {
      orig(...args);
      loadOpenAIKeySetting = orig;
      if (typeof onSaved === "function") onSaved();
    };
  }
}

async function checkGithub(url, force) {
  const box = $("#githubStatus");
  url = (url || "").trim();
  if (!box) return;
  if (!url) {
    box.classList.add("hidden");
    state.githubOk = false;
    updateRunHintForMode();
    return;
  }
  state.githubChecking = true;
  box.classList.remove("hidden");
  box.className = "repo-status checking";
  box.textContent = "Checking repository…";
  try {
    const res = await api(`/api/github/check?url=${encodeURIComponent(url)}`);
    const d = await res.json();
    state.githubChecking = false;
    state.githubConfigured = !!d.oauth_configured;
    state.githubConnected = !!d.connected;
    renderGithubStatus(d);
  } catch (e) {
    state.githubChecking = false;
    state.githubOk = false;
    box.className = "repo-status bad";
    box.textContent = "Could not check the repository. Try again.";
  }
  updateRunHintForMode();
}

function renderGithubStatus(d) {
  const box = $("#githubStatus");
  box.classList.remove("hidden");
  if (!d.valid_url) {
    box.className = "repo-status bad";
    box.textContent = d.reason || "Not a valid GitHub repo URL.";
    state.githubOk = false;
    return;
  }
  if (d.accessible) {
    box.className = "repo-status ok";
    box.textContent = d.reason || "Repository is readable.";
    state.githubOk = true;
    return;
  }
  // Not accessible → guide the user to connect (the Connect button lives in the bar above).
  state.githubOk = false;
  box.className = "repo-status warn";
  box.textContent = d.reason || "This repo isn't readable yet — connect GitHub above.";
}

function renderGithubSettingHint() {
  const hint = $("#ghSettingHint");
  const btn = $("#ghSettingBtn");
  if (!hint || !btn) return;
  btn.disabled = false;
  const badge = $("#ghStatus");
  const setBadge = (text, cls) => { if (badge) { badge.textContent = text; badge.className = "conn-badge " + cls; } };
  if (state.githubConnected) {
    hint.innerHTML = `Connected as <b>${esc(state.githubLogin || "GitHub user")}</b> — you can test private repos and pick from your repo list.`;
    btn.textContent = "Reconnect / change token";
    setBadge(state.githubLogin ? "@" + state.githubLogin : "Connected", "ok");
  } else {
    hint.textContent = "Connect with a GitHub token to test private repos and browse your repositories. Public repos work without connecting.";
    btn.textContent = "Connect GitHub";
    setBadge("Not connected", "warn");
  }
}

function loadGithubSetting() {
  renderGithubSettingHint();   // instant from cache-warmed state
  fetchGithubStatus();         // background refresh
}

/* ============================ JIRA ============================ */
async function fetchJiraStatus() {
  const cached = cacheGet("jira");
  if (cached) { state.jiraConnected = !!cached.connected; state.jiraConn = cached; renderJiraStatus(cached); }
  try {
    const res = await api("/api/jira/status");
    if (!res.ok) return;
    const d = await res.json();
    state.jiraConnected = !!d.connected;
    state.jiraConn = d;
    cacheSet("jira", d);
    renderJiraStatus(d);
  } catch (e) { /* offline: keep cached */ }
}

function renderJiraStatus(d) {
  d = d || {};
  // Settings badge + hint.
  const badge = $("#jiraStatus");
  const hint = $("#jiraSettingHint");
  const setBtn = $("#jiraSettingBtn");
  if (badge) {
    badge.textContent = d.connected ? (d.project_key || "Connected") : "Not connected";
    badge.className = "conn-badge " + (d.connected ? "ok" : "warn");
  }
  if (hint) {
    hint.innerHTML = d.connected
      ? `Connected to <b>${esc(d.base_url || "JIRA")}</b>${d.project_key ? ` · project <b>${esc(d.project_key)}</b>` : ""}. Designed test cases can be created as issues.`
      : "Connect a JIRA project to create designed test cases as issues (Spec → test cases workflow).";
  }
  if (setBtn) setBtn.textContent = d.connected ? "Reconnect / change" : "Connect JIRA";
  // Spec-panel status line + connect button.
  const box = $("#specJiraStatus");
  const conn = $("#specJiraConnect");
  if (box) {
    box.classList.remove("hidden");
    if (d.connected) {
      box.className = "repo-status ok";
      box.innerHTML = `JIRA connected${d.project_key ? ` · project <b>${esc(d.project_key)}</b>` : ""}.`;
    } else {
      box.className = "repo-status warn";
      box.textContent = "JIRA not connected — you'll get CSV/Excel downloads. Connect to create issues.";
    }
  }
  if (conn) conn.textContent = d.connected ? "Reconnect JIRA" : "Connect JIRA";
  updateJiraSwitchHint();
}

function updateJiraSwitchHint() {
  const hint = $("#jiraSwitchHint");
  const push = $("#jiraPush");
  if (!hint) return;
  if (!state.jiraConnected) hint.textContent = "Connect JIRA first (below) to enable.";
  else if (push && push.checked) hint.textContent = "On — each designed case becomes a JIRA issue.";
  else hint.textContent = "Off — you'll get CSV/Excel downloads instead.";
}

function openJiraConnect() {
  openModal("Connect JIRA", `
    <p class="hint">Connect your <b>JIRA Cloud</b> site so designed test cases can be created as issues.
    Your API token is encrypted and stored to your account.</p>
    <ol class="gh-steps">
      <li>Create an API token at <a href="https://id.atlassian.com/manage-profile/security/api-tokens" target="_blank" rel="noopener">id.atlassian.com → API tokens ↗</a></li>
      <li>Use the email of your Atlassian account and your site URL (e.g. https://your-team.atlassian.net).</li>
      <li>Set the project key where issues should be created (e.g. QA).</li>
    </ol>
    <label class="field-label">JIRA site URL</label>
    <input type="url" id="jiraUrl" placeholder="https://your-team.atlassian.net" style="width:100%" autocomplete="off" value="${esc((state.jiraConn && state.jiraConn.base_url) || "")}" />
    <label class="field-label" style="margin-top:10px">Account email</label>
    <input type="email" id="jiraEmail" placeholder="you@company.com" style="width:100%" autocomplete="off" value="${esc((state.jiraConn && state.jiraConn.email) || "")}" />
    <label class="field-label" style="margin-top:10px">API token</label>
    <input type="password" id="jiraToken" placeholder="Atlassian API token" style="width:100%" autocomplete="off" />
    <label class="field-label" style="margin-top:10px">Project key</label>
    <input type="text" id="jiraProject" placeholder="e.g. QA" style="width:100%" autocomplete="off" value="${esc((state.jiraConn && state.jiraConn.project_key) || "")}" />
    <div class="auth-error hidden" id="jiraConnErr" style="margin-top:10px"></div>`,
    `<button class="ghost" id="jiraConnCancel" type="button">Cancel</button><button class="primary" id="jiraConnSave" type="button">Connect</button>`);
  $("#jiraConnCancel").onclick = closeModal;
  $("#jiraUrl").focus();
  $("#jiraConnSave").onclick = async () => {
    const base_url = ($("#jiraUrl").value || "").trim();
    const email = ($("#jiraEmail").value || "").trim();
    const token = ($("#jiraToken").value || "").trim();
    const project_key = ($("#jiraProject").value || "").trim();
    const err = $("#jiraConnErr");
    if (!base_url || !email || !token) {
      err.textContent = "Site URL, email, and API token are all required.";
      err.classList.remove("hidden"); return;
    }
    err.classList.add("hidden");
    const done = btnLoading("#jiraConnSave", "Connecting to JIRA…");
    try {
      const res = await api("/api/jira/connect", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ base_url, email, token, project_key }),
      });
      const d = await res.json();
      if (!res.ok) throw new Error(d.detail || "Could not connect");
      toast(`Connected to JIRA${d.display_name ? " as " + d.display_name : ""}.`, "success");
      closeModal();
      cacheSet("jira", null);
      await fetchJiraStatus();
    } catch (e) {
      err.textContent = e.message; err.classList.remove("hidden");
      done();
    }
  };
}

/* ============================ DOWNLOADS ============================ */
const DL_LABELS = { xlsx: "Excel", csv: "CSV", json: "JSON", html: "HTML" };
// Downloads are plain <a> navigations (no fetch headers), so carry the auth
// token as a query param — the backend needs it to proxy files that live in
// per-user Supabase Storage rather than on local disk.
function authQS() {
  return state.token ? "&t=" + encodeURIComponent(state.token) : "";
}
const ARTIFACT_LABELS = { trace: "Trace (ZIP)", video: "Video" };
function dlLinks(jobId, formats) {
  let links = formats.map((f) =>
    `<a class="dl" href="/api/report/${jobId}?fmt=${f}${authQS()}">${DL_LABELS[f] || f.toUpperCase()}</a>`).join("");
  // PDF is rendered on demand from the HTML report, so offer it whenever HTML exists.
  if (formats.includes("html")) {
    links += `<a class="dl" href="/api/report/${jobId}?fmt=pdf${authQS()}">PDF</a>`;
  }
  return links;
}
function artifactLinks(jobId, artifacts) {
  return (artifacts || []).map((k) => {
    const dl = `<a class="dl" href="/api/artifact/${jobId}/${k}?t=${encodeURIComponent(state.token || "")}">${ARTIFACT_LABELS[k] || k}</a>`;
    if (k === "trace") return dl + `<button class="dl trace-view" data-job="${jobId}" type="button">Open in Trace Viewer ↗</button>`;
    return dl;
  }).join("");
}
async function loadDownloads(jobId) {
  let formats = ["xlsx", "csv", "json", "html"];
  let hasShots = false, artifacts = [];
  try {
    const res = await api(`/api/reports/${jobId}`);
    if (res.ok) {
      const d = await res.json();
      if (Array.isArray(d.formats) && d.formats.length) formats = d.formats;
      hasShots = !!d.has_screenshots;
      artifacts = d.artifacts || [];
    }
  } catch (e) { /* default */ }
  const bar = $("#ovDownloads");
  if (bar) bar.innerHTML = `<span class="downloads-label">Download:</span>` +
    dlLinks(jobId, formats) + shotsLink(jobId, hasShots) + artifactLinks(jobId, artifacts) +
    `<button class="dl share-btn" data-share="${jobId}">Share ↗</button>` +
    rerunButtons(jobId, rerunnableFailedCount(state.rows));
}

// Render the download links for a job into an arbitrary container (used by the
// spec workflow, which has no pass/fail dashboard).
async function loadDownloadsInto(jobId, selector) {
  let formats = ["xlsx", "csv", "json", "html"];
  try {
    const res = await api(`/api/reports/${jobId}`);
    if (res.ok) {
      const d = await res.json();
      if (Array.isArray(d.formats) && d.formats.length) formats = d.formats;
    }
  } catch (e) { /* default */ }
  const bar = $(selector);
  if (bar) bar.innerHTML = `<span class="downloads-label">Download:</span>` +
    dlLinks(jobId, formats) +
    `<button class="dl share-btn" data-share="${jobId}">Share ↗</button>`;
}

// Count failed/blocked cases that are actually browser-executable (have steps).
function rerunnableFailedCount(rows) {
  return (rows || []).filter((row) => {
    const st = (row.v && row.v.status) || "";
    return (st === "FAIL" || st === "BLOCKED") && ((row.c && row.c.steps) || []).length;
  }).length;
}
function rerunButtons(jobId, failedCount) {
  let html = `<button class="dl rerun-btn" data-rerun="${jobId}" title="Re-run the full pipeline">↻ Re-run all</button>`;
  if (failedCount > 0) {
    html += `<button class="dl rerun-btn rerun-failed" data-rerun="${jobId}" data-failed="1" title="Re-run only the failed & blocked cases">↻ Re-run failed (${failedCount})</button>`;
  }
  return html;
}
function shotsLink(jobId, has) {
  return has ? `<a class="dl" href="/api/screenshots/${jobId}?t=${encodeURIComponent(state.token || "")}">Screenshots (ZIP)</a>` : "";
}
function fmtWhen(v) {
  if (v == null) return "—";
  const d = typeof v === "number" ? new Date(v * 1000) : new Date(v);
  return isNaN(d.getTime()) ? String(v) : d.toLocaleString();
}

/* ============================ REPORTS OVERVIEW (KPIs) ============================ */
function renderReportsKpis(runs) {
  const box = $("#reportsKpis");
  const overview = $("#reportsOverview");
  const countEl = $("#reportsRunCount");
  if (!box || !overview) return;
  runs = runs || [];
  if (!runs.length) { overview.classList.add("hidden"); return; }
  overview.classList.remove("hidden");

  const ok = (r) => !r.error;
  const okRuns = runs.filter(ok);
  const num = (v) => Number(v || 0);

  const totalRuns = runs.length;
  const realRuns = runs.filter((r) => !r.simulate).length;
  const simRuns = totalRuns - realRuns;
  const errored = runs.length - okRuns.length;

  const testsExec = okRuns.reduce((a, r) => a + num(r.total), 0);
  const passed = okRuns.reduce((a, r) => a + num(r.passed), 0);
  const failedBlocked = okRuns.reduce((a, r) => a + Math.max(0, num(r.total) - num(r.passed)), 0);
  const rate = testsExec ? Math.round((passed / testsExec) * 1000) / 10 : 0;

  // A "clean" run is one that executed tests and passed them all.
  const cleanRuns = okRuns.filter((r) => num(r.total) > 0 && num(r.passed) === num(r.total)).length;
  const runsWithTests = okRuns.filter((r) => num(r.total) > 0).length;
  const cleanPct = runsWithTests ? Math.round((cleanRuns / runsWithTests) * 100) : 0;

  const tokens = runs.reduce((a, r) => {
    const usage = r.token_usage || [];
    return a + num(r.token_total || usage.reduce((s, e) => s + num(e.total_tokens), 0));
  }, 0);
  const avgTokens = totalRuns ? Math.round(tokens / totalRuns) : 0;

  const lastAt = runs.map((r) => num(r.created_at)).filter(Boolean).sort((a, b) => b - a)[0];
  const rateClass = rate >= 90 ? "ok" : rate >= 70 ? "warn" : "fail";

  const card = (cls, label, value, sub) =>
    `<div class="kpi-card ${cls}"><div class="kpi-label">${label}</div>` +
    `<div class="kpi-value">${value}</div>` +
    (sub ? `<div class="kpi-sub">${sub}</div>` : "") + `</div>`;

  const rateCard =
    `<div class="kpi-card acc-${rateClass}"><div class="kpi-label">Overall pass rate</div>` +
    `<div class="kpi-value ${rateClass === "ok" ? "ok" : rateClass === "fail" ? "fail" : ""}">${rate}%</div>` +
    `<div class="kpi-bar"><span class="kpi-bar-fill ${rateClass}" style="width:${Math.min(100, rate)}%"></span></div></div>`;

  box.innerHTML =
    card("acc-brand", "Total runs",
      fmtNum(totalRuns),
      `${realRuns} real · ${simRuns} simulated${errored ? ` · ${errored} errored` : ""}`) +
    card("acc-brand", "Tests executed",
      fmtNum(testsExec),
      `across ${runsWithTests} run${runsWithTests === 1 ? "" : "s"}`) +
    rateCard +
    card("acc-ok", "Tests passed", fmtNum(passed), `${fmtNum(failedBlocked)} failed / blocked`) +
    card("acc-warn", "Clean runs", `${cleanPct}%`, `${cleanRuns}/${runsWithTests} all-green`) +
    card("acc-accent", "Tokens used", fmtNum(tokens), `~${fmtNum(avgTokens)} per run`);

  if (countEl) {
    const rel = lastAt ? fmtWhen(lastAt) : "—";
    countEl.textContent = `${totalRuns} run${totalRuns === 1 ? "" : "s"} · last ${rel}`;
  }
}

/* ============================ RUN HISTORY (Reports page) ============================ */
async function loadHistory() {
  const cached = cacheGet("history");
  if (cached) renderHistory(cached);            // instant, no refresh needed
  try {
    const res = await api("/api/history");
    if (res.ok) {
      const d = await res.json();
      const runs = d.runs || [];
      cacheSet("history", runs);
      renderHistory(runs);
    }
  } catch (e) { /* offline: keep showing cached */ }
}

async function openRunComparison(jobId) {
  const runs = (state.history || []).slice();
  const target = runs.find((run) => run.job_id === jobId);
  const anchor = runs.find((run) => run.job_id && run.job_id !== jobId);
  if (!target || !anchor) {
    toast("Need at least two runs to compare.", "info");
    return;
  }
  try {
    const res = await api(`/api/runs/${jobId}/compare/${anchor.job_id}`);
    const d = await res.json();
    if (!res.ok) throw new Error(d.detail || "Comparison unavailable");
    const leftLabel = `${fmtWhen(target.created_at)} · ${target.mode || "run"}`;
    const rightLabel = `${fmtWhen(anchor.created_at)} · ${anchor.mode || "run"}`;
    openModal("Run comparison", `
      <div class="comparison-card">
        <div class="comparison-pane">
          <h4>${esc(leftLabel)}</h4>
          <div class="kpi-card acc-brand"><div class="kpi-label">Pass rate</div><div class="kpi-value">${d.left.pass_rate.toFixed(1)}%</div></div>
          <div class="kpi-card"><div class="kpi-label">Passed / failed / blocked</div><div class="kpi-value">${d.left.passed}/${d.left.failed}/${d.left.blocked}</div></div>
          <div class="kpi-card"><div class="kpi-label">Tokens</div><div class="kpi-value">${fmtNum(d.left.tokens)}</div></div>
        </div>
        <div class="comparison-pane">
          <h4>${esc(rightLabel)}</h4>
          <div class="kpi-card acc-brand"><div class="kpi-label">Pass rate</div><div class="kpi-value">${d.right.pass_rate.toFixed(1)}%</div></div>
          <div class="kpi-card"><div class="kpi-label">Passed / failed / blocked</div><div class="kpi-value">${d.right.passed}/${d.right.failed}/${d.right.blocked}</div></div>
          <div class="kpi-card"><div class="kpi-label">Tokens</div><div class="kpi-value">${fmtNum(d.right.tokens)}</div></div>
        </div>
      </div>
      <div class="comparison-summary">
        <p><b>Delta:</b> pass rate ${d.delta.pass_rate >= 0 ? "+" : ""}${d.delta.pass_rate.toFixed(1)} pts, passed ${d.delta.passed >= 0 ? "+" : ""}${d.delta.passed}, failed ${d.delta.failed >= 0 ? "+" : ""}${d.delta.failed}, blocked ${d.delta.blocked >= 0 ? "+" : ""}${d.delta.blocked}, tokens ${d.delta.tokens >= 0 ? "+" : ""}${fmtNum(d.delta.tokens)}.</p>
        <p class="hint">Trend: <b>${esc(d.trend)}</b>.</p>
      </div>`, `<button class="primary" id="compareOk" type="button">Close</button>`);
    $("#compareOk").onclick = closeModal;
  } catch (e) {
    toast(e.message, "error");
  }
}

function renderHistory(runs) {
  const wrap = $("#historyWrap");
  const empty = $("#reportsEmpty");
  const tbody = $("#historyTable tbody");
  if (!wrap || !empty || !tbody) return;
  state.history = runs || [];
  renderReportsKpis(runs);
  if (!runs.length) {
    wrap.classList.add("hidden");
    empty.classList.remove("hidden");
    return;
  }
  empty.classList.add("hidden");
  wrap.classList.remove("hidden");
  tbody.innerHTML = runs.map((r) => {
    const when = fmtWhen(r.created_at);
    const modeRun = r.simulate ? "Simulated" : "Real browser";
    const envs = (r.environments || []).map((e) =>
      `<div class="hist-env"><b>${esc(e.name || "—")}</b> · ${esc(e.role || "user")} · ${esc(e.base_url || "—")}${e.username ? " · user " + esc(e.username) : ""} · pwd ••••</div>`
    ).join("") || "<span class='hint'>—</span>";
    // Only offer formats the server confirmed are actually downloadable
    // (present on disk or in the user's Supabase Storage). Never fall back to
    // the recorded formats, or we'd render dead links that 404.
    const fmts = r.available_formats || [];
    const failCount = (r.verdicts_min || []).filter((v) => v.status === "FAIL" || v.status === "BLOCKED").length;
    const rerun = r.error ? "" : rerunButtons(r.job_id, failCount);
    const dl = (fmts.length ? dlLinks(r.job_id, fmts) : "<span class='hint'>no longer available</span>") +
      shotsLink(r.job_id, r.has_screenshots) + artifactLinks(r.job_id, r.artifacts) + rerun;
    const result = r.error
      ? `<span class="badge BLOCKED">error</span>`
      : `<b>${r.passed || 0}</b>/<b>${r.total || 0}</b> passed`;
    const usage = r.token_usage || [];
    const tokens = Number(r.token_total || usage.reduce((sum, event) => sum + Number(event.total_tokens || 0), 0));
    const usageDetail = usage.map((event) =>
      `${event.stage || "Uncategorized"} · ${event.model || "Unknown model"}: ${Number(event.total_tokens || 0).toLocaleString()}`
    ).join("\n");
    const tokenCell = tokens
      ? `<details class="token-history"><summary>${tokens.toLocaleString()} tokens</summary><pre>${esc(usageDetail)}</pre></details>`
      : "<span class='hint'>—</span>";
    const share = fmts.length
      ? `<div class="downloads"><button class="dl share-btn" data-share="${r.job_id}">Link</button><button class="dl share-btn" data-email="${r.job_id}">Email</button></div>`
      : "—";
    const compare = runs.length > 1
      ? `<button class="dl share-btn" data-compare="${r.job_id}">Compare</button>`
      : "—";
    return `<tr>
      <td><div class="run-cell"><b class="run-cell-name">${esc(runLabelOf(r))}</b><span class="run-cell-id mono">${esc(formatRunId(r.job_id))}</span></div></td>
      <td>${esc(when)}</td>
      <td>${esc(r.mode || "—")}</td>
      <td>${esc(modeRun)}</td>
      <td>${envs}</td>
      <td>${result}</td>
      <td>${tokenCell}</td>
      <td><div class="downloads">${dl}</div></td>
      <td>${share}${compare ? `<div class="downloads">${compare}</div>` : ""}</td>
    </tr>`;
  }).join("");
  renderRuns();
  applyReportsView();
}

/* ============================ OVERVIEW (merged dashboard) ============================ */
// Orchestrates the merged Overview: history-derived run summaries + aggregate
// trends, and shows/hides the empty state and latest-run deep-dive.
async function loadOverview() {
  const loader = $("#overviewLoading");
  const empty = $("#overviewEmpty");
  const data = $("#overviewData");
  // Show the skeleton unless we already have REAL rendered runs to show (an
  // empty cached array must NOT count, or we'd flash "No runs yet" during load).
  const cached = cacheGet("history");
  const hasRealData = (state.history && state.history.length) || state.lastJob
    || (Array.isArray(cached) && cached.length);
  if (loader) {
    if (hasRealData) {
      loader.classList.add("hidden");
    } else {
      loader.classList.remove("hidden");
      if (empty) empty.classList.add("hidden");
      if (data) data.classList.add("hidden");
    }
  }
  // Fetch history + trends in parallel so the dashboard paints faster.
  try {
    await Promise.all([loadHistory(), loadTrends()]);
  } finally {
    if (loader) loader.classList.add("hidden");
    refreshOverviewVisibility();
  }
}

function refreshOverviewVisibility() {
  const hasRuns = (state.history && state.history.length) || !!state.lastJob;
  const empty = $("#overviewEmpty"), data = $("#overviewData");
  if (empty) empty.classList.toggle("hidden", !!hasRuns);
  if (data) data.classList.toggle("hidden", !hasRuns);
  const latest = $("#ovLatest");
  if (latest) latest.classList.toggle("hidden", !state.lastJob);
}

/* ---- Run summaries (run-id-wise), rendered as cards / matrix / table ---- */
// Render any run id as a readable, JIRA-style code (QA-RUN-0007). New runs are
// already generated in this format; legacy hex ids are formatted for display.
function formatRunId(id) {
  id = String(id || "");
  if (!id) return "QA-RUN-????";
  if (/^QA-RUN-/i.test(id)) return id.toUpperCase();
  return "QA-RUN-" + id.replace(/[^a-z0-9]/gi, "").slice(0, 8).toUpperCase();
}
function runLabelOf(r) {
  return (r && (r.run_name || "").trim()) || formatRunId(r && r.job_id);
}
function runRateOf(r) {
  const total = Number(r.total || 0);
  return total ? Math.round((Number(r.passed || 0) / total) * 100) : null;
}
function rateClass(rate) {
  if (rate == null) return "na";
  return rate >= 90 ? "ok" : rate >= 70 ? "warn" : "fail";
}
function runStatusOf(r) {
  if (r.error) return { kind: "error", label: "Error" };
  if (r.cancelled) return { kind: "cancelled", label: "Cancelled" };
  const rate = runRateOf(r);
  if (rate == null) return { kind: "na", label: "No tests" };
  return { kind: rateClass(rate), label: `${rate}% pass` };
}

const RUNS_PREVIEW = 8;
function renderRuns() {
  const box = $("#runsContainer");
  if (!box) return;
  let all = [...(state.history || [])];

  const sortOpt = $("#runsSortSelect")?.value || "date_desc";
  all.sort((a, b) => {
    if (sortOpt === "date_desc") return (b.created_at || 0) - (a.created_at || 0);
    if (sortOpt === "date_asc") return (a.created_at || 0) - (b.created_at || 0);
    if (sortOpt === "status") {
      const s1 = a.error ? 3 : a.cancelled ? 2 : a.passed === a.total ? 0 : 1;
      const s2 = b.error ? 3 : b.cancelled ? 2 : b.passed === b.total ? 0 : 1;
      return s1 - s2 || (b.created_at || 0) - (a.created_at || 0);
    }
    if (sortOpt === "mode") return (a.mode || "").localeCompare(b.mode || "");
    return 0;
  });

  const count = $("#runsCount");
  if (count) count.textContent = all.length ? `${all.length} run${all.length === 1 ? "" : "s"}` : "";
  // Only render a preview by default — keeps the Overview short + fast to paint.
  const showAll = state.runsShowAll || all.length <= RUNS_PREVIEW;
  const runs = showAll ? all : all.slice(0, RUNS_PREVIEW);
  renderRunsView(box, runs, state.runsView);
  if (all.length > RUNS_PREVIEW) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "ghost sm runs-showall";
    btn.textContent = showAll ? "Show less" : `Show all ${all.length} runs`;
    btn.addEventListener("click", () => { state.runsShowAll = !showAll; renderRuns(); });
    box.appendChild(btn);
  }
}

function applyReportsView() {
  const alt = $("#reportsAlt");
  const table = $("#historyWrap");
  const runs = state.history || [];
  const view = state.reportsView;
  if (!alt || !table) return;
  if (!runs.length) { alt.classList.add("hidden"); return; }
  if (view === "table") {
    alt.classList.add("hidden");
    table.classList.remove("hidden");
  } else {
    table.classList.add("hidden");
    alt.classList.remove("hidden");
    renderRunsView(alt, runs, view);
  }
}

// Shared renderer for the Overview + Reports run summaries.
function renderRunsView(container, runs, view) {
  container.className = "runs-container";
  if (!runs || !runs.length) { container.innerHTML = `<p class="hint">No runs yet.</p>`; return; }
  if (view === "matrix") container.innerHTML = `<div class="runs-matrix">${runsMatrixHtml(runs)}</div>`;
  else if (view === "table") container.innerHTML = runsTableHtml(runs);
  else container.innerHTML = `<div class="runs-cards">${runsCardsHtml(runs)}</div>`;
}

// GitHub mark (inline) + source label with an icon so "github" runs are obvious.
const GH_MARK = `<svg class="src-ico" viewBox="0 0 16 16" width="13" height="13" fill="currentColor" aria-hidden="true"><path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.01 8.01 0 0 0 16 8c0-4.42-3.58-8-8-8z"/></svg>`;
function sourceLabelHtml(r) {
  const m = (r.mode || "").toLowerCase();
  const wf = (r.workflow || "").toLowerCase();
  if (m === "github" || wf === "repo") return `${GH_MARK}GitHub`;
  if (m === "spec" || wf === "spec") return `📄 Spec`;
  return esc(r.mode || "run");
}
// Blue JIRA chip shown only when a run actually created cases in JIRA.
function jiraBadgeHtml(r) {
  return r.jira ? `<span class="src-badge jira" title="Test cases were created in JIRA for this run">
    <svg viewBox="0 0 24 24" width="10" height="10" aria-hidden="true"><path fill="currentColor" d="M12 2 22 12 12 22 2 12z"/></svg>JIRA</span>` : "";
}

function runDownloadsHtml(r) {
  const fmts = r.available_formats || [];
  if (!fmts.length && !r.has_screenshots && !(r.artifacts && r.artifacts.length)) return "";
  return `
    <div class="downloads" style="display:flex; flex-wrap:wrap; gap:12px; margin-top:12px; align-items:center;">
      ${dlLinks(r.job_id, fmts)}
      ${shotsLink(r.job_id, r.has_screenshots)}
      ${artifactLinks(r.job_id, r.artifacts)}
    </div>
  `;
}

function runsCardsHtml(runs) {
  return runs.map((r) => {
    const st = runStatusOf(r);
    const rate = runRateOf(r);
    const bar = rate == null ? "" :
      `<div class="run-rate-bar"><span class="${rateClass(rate)}" style="width:${Math.min(100, rate)}%"></span></div>`;
    const res = r.error ? esc(r.error).slice(0, 120)
      : (rate == null ? "No tests executed" : `<b>${r.passed || 0}</b>/<b>${r.total || 0}</b> passed`);
    return `<div class="run-card" onclick="openRunDetails('${esc(r.job_id)}')">
      <div class="run-card-top">
        <span class="run-card-name" title="${esc(runLabelOf(r))}">${esc(runLabelOf(r))}</span>
        <span class="run-card-tags">${jiraBadgeHtml(r)}<span class="run-chip ${st.kind}">${esc(st.label)}</span></span>
      </div>
      <div class="run-card-meta">${esc(fmtWhen(r.created_at))} · <span class="src-label">${sourceLabelHtml(r)}</span> · ${r.simulate ? "simulated" : "real browser"}</div>
      ${bar}
      <div class="run-card-foot" style="display:flex; justify-content:space-between; align-items:center;">
        <div><span>${res}</span><span class="run-cell-id mono">${esc(formatRunId(r.job_id))}</span></div>
        <span style="font-size: 16px; color: var(--muted); transform: translateX(-2px); transition: transform 0.2s;">→</span>
      </div>
    </div>`;
  }).join("");
}

window.openRunDetails = function (jobId) {
  const r = (state.history || []).find((x) => x.job_id === jobId) ||
    (state.trends.data && state.trends.data.series && state.trends.data.series.find((x) => x.job_id === jobId));
  if (!r) return;

  const st = runStatusOf(r);
  const rate = runRateOf(r);
  const res = r.error ? esc(r.error) : (rate == null ? "No tests executed" : `<b>${r.passed || 0}</b> / <b>${r.total || 0}</b> passed`);

  let extendedDetails = "";
  if (r.mode === "github") {
    extendedDetails = `<div style="grid-column: 1 / -1; margin-top: 8px;"><b>Repository:</b> ${esc(r.github_url || "Local/Private")}</div>`;
  } else if (r.mode === "generate") {
    extendedDetails = `<div style="grid-column: 1 / -1; margin-top: 8px;"><b>Target URL:</b> ${esc(r.crawl_url || (r.environments && r.environments[0] ? r.environments[0].base_url : ""))}</div>`;
  } else if (r.mode === "plan") {
    extendedDetails = `<div style="grid-column: 1 / -1; margin-top: 8px;"><b>Test Plan:</b> <pre style="max-height: 150px; overflow-y: auto; background: var(--surface-2); padding: 8px; border-radius: var(--radius-sm); margin-top: 4px; font-size: 13px; white-space: pre-wrap; font-family: inherit;">${esc(r.plan_text || "N/A")}</pre></div>`;
  } else if (r.mode === "document" || r.mode === "spec") {
    const docName = (r.document_path || r.spec_document_path || "").split(/[\\/]/).pop() || "Uploaded Document";
    extendedDetails = `<div style="grid-column: 1 / -1; margin-top: 8px;"><b>Document:</b> ${esc(docName)}</div>`;
  }

  let envDetails = "";
  if (r.environments && r.environments.length > 0) {
    envDetails = `<div style="grid-column: 1 / -1; margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--border);"><b>Environments Configured:</b><br/>` +
      r.environments.map(e => `<div class="hist-env" style="margin-top: 6px; font-size: 13px;"><b>${esc(e.role || "user")}</b> · ${esc(e.base_url || "—")} ${e.username ? "· " + esc(e.username) : ""}</div>`).join("") +
      `</div>`;
  }

  const rdTitle = document.getElementById("rdTitle");
  if (rdTitle) rdTitle.textContent = "Run: " + formatRunId(jobId) + (r.run_name ? ` (${esc(r.run_name)})` : "");

  const rdTags = document.getElementById("rdTags");
  if (rdTags) rdTags.innerHTML = `<span class="run-chip ${st.kind}">${esc(st.label)}</span>`;

  const rdResults = document.getElementById("rdResults");
  if (rdResults) {
    rdResults.innerHTML = `
      <div style="display:grid; grid-template-columns: 1fr 1fr; gap: 12px; font-size: 14px; margin-top: 12px;">
        <div><b>Results:</b> ${res}</div>
        <div><b>Duration:</b> ${fmtDuration(r.duration)}</div>
        <div><b>Source:</b> ${esc(r.mode || "run")}</div>
        <div><b>Environment:</b> ${r.simulate ? "Simulated" : "Real Browser"}</div>
        ${extendedDetails}
        ${envDetails}
      </div>
    `;
  }

  const rdDownloads = document.getElementById("rdDownloads");
  if (rdDownloads) {
    rdDownloads.innerHTML = runDownloadsHtml(r) || "<p class='muted-sm'>No downloads available for this run.</p>";
  }

  navigate("run-detail");
};

function runsMatrixHtml(runs) {
  return runs.map((r) => {
    const st = runStatusOf(r);
    const rate = runRateOf(r);
    const big = r.error ? "!" : r.cancelled ? "×" : (rate == null ? "–" : `${rate}%`);
    const title = `${runLabelOf(r)} · ${formatRunId(r.job_id)} · ${fmtWhen(r.created_at)} · ${st.label}`;
    const tags = `<span class="rm-tags"><span class="src-label">${sourceLabelHtml(r)}</span>${jiraBadgeHtml(r)}</span>`;
    return `<div class="rm-cell ${st.kind}" title="${esc(title)}" onclick="openRunDetails('${esc(r.job_id)}')">
      <span class="rm-rate">${esc(big)}</span>
      <span class="rm-name">${esc(runLabelOf(r))}</span>
      ${tags}
      <span class="rm-when">${esc(fmtDay(r.created_at))}</span>
    </div>`;
  }).join("");
}

function runsTableHtml(runs) {
  const rows = runs.map((r) => {
    const st = runStatusOf(r);
    const res = r.error ? `<span class="badge BLOCKED">error</span>`
      : `<b>${r.passed || 0}</b>/<b>${r.total || 0}</b>`;
    return `<tr onclick="openRunDetails('${esc(r.job_id)}')">
      <td><div class="run-cell"><b class="run-cell-name">${esc(runLabelOf(r))} ${jiraBadgeHtml(r)}</b><span class="run-cell-id mono">${esc(formatRunId(r.job_id))}</span></div></td>
      <td>${esc(fmtWhen(r.created_at))}</td>
      <td><span class="src-label">${sourceLabelHtml(r)}</span></td>
      <td><span class="run-chip ${st.kind}">${esc(st.label)}</span></td>
      <td>${res}</td>
      <td><div class="downloads">${runDownloadsHtml(r) || "<span class='hint'>—</span>"}</div></td>
    </tr>`;
  }).join("");
  return `<div class="table-wrap"><table class="results runs-lite">
    <thead><tr><th>Run</th><th>When</th><th>Source</th><th>Status</th><th>Result</th><th>Downloads</th></tr></thead>
    <tbody>${rows}</tbody></table></div>`;
}

// Click a section header (or its caret) to collapse/expand it — keeps the
// Overview compact so the whole dashboard fits without heavy scrolling.
function wireOverviewCollapse() {
  $$(".ov-sect-head[data-collapse]").forEach((head) => {
    if (head.dataset.wired) return;
    head.dataset.wired = "1";
    head.addEventListener("click", (e) => {
      // Don't toggle when interacting with view switches / links inside the head.
      if (e.target.closest(".seg, a, input, select") && !e.target.closest(".ov-caret")) return;
      const target = document.getElementById(head.dataset.collapse);
      if (target) target.classList.toggle("collapsed");
    });
  });
}

function wireRunsViews() {
  const ov = $("#runsView");
  if (ov && !ov.dataset.wired) {
    ov.dataset.wired = "1";
    ov.addEventListener("click", (e) => {
      const b = e.target.closest(".seg-opt"); if (!b) return;
      state.runsView = b.dataset.rv;
      $$("#runsView .seg-opt").forEach((x) => x.classList.toggle("active", x === b));
      renderRuns();
    });
  }
  const rp = $("#reportsView");
  if (rp && !rp.dataset.wired) {
    rp.dataset.wired = "1";
    rp.addEventListener("click", (e) => {
      const b = e.target.closest(".seg-opt"); if (!b) return;
      state.reportsView = b.dataset.rv;
      $$("#reportsView .seg-opt").forEach((x) => x.classList.toggle("active", x === b));
      applyReportsView();
    });
  }
}

/* ============================ SHARE / EMAIL ============================ */
document.addEventListener("click", async (e) => {
  const shareBtn = e.target.closest("[data-share]");
  if (shareBtn) { await createShareLink(shareBtn.dataset.share); return; }
  const emailBtn = e.target.closest("[data-email]");
  if (emailBtn) { openEmailModal(emailBtn.dataset.email); return; }
  const traceBtn = e.target.closest(".trace-view");
  if (traceBtn) { e.preventDefault(); openTraceViewer(traceBtn.dataset.job); return; }
  const rerunBtn = e.target.closest("[data-rerun]");
  if (rerunBtn) {
    e.preventDefault();
    rerunJob(rerunBtn.dataset.rerun, rerunBtn.dataset.failed === "1");
    return;
  }
  const compareBtn = e.target.closest("[data-compare]");
  if (compareBtn) {
    e.preventDefault();
    openRunComparison(compareBtn.dataset.compare);
    return;
  }
});

// Playwright traces open in Playwright's own viewer. We can't upload the local
// zip for the user (it's a client-side drag-drop), so we download the trace and
// open the viewer with clear instructions.
function openTraceViewer(jobId) {
  const url = `/api/artifact/${jobId}/trace?t=${encodeURIComponent(state.token || "")}`;
  const a = document.createElement("a");
  a.href = url; a.download = ""; document.body.appendChild(a); a.click(); a.remove();
  window.open("https://trace.playwright.dev/", "_blank", "noopener");
  openModal("Open the Playwright Trace Viewer", `
    <p class="hint">Your trace <code>.zip</code> is downloading and the official
    <b>Playwright Trace Viewer</b> just opened in a new tab.</p>
    <ol class="gh-steps">
      <li>Switch to the <a href="https://trace.playwright.dev/" target="_blank" rel="noopener">trace.playwright.dev ↗</a> tab.</li>
      <li>Drag the downloaded <code>report_${esc(jobId)}_trace.zip</code> onto the page (or click <b>Select file</b>).</li>
      <li>Step through every action with DOM snapshots, network, console & screenshots.</li>
    </ol>
    <p class="hint">Prefer the CLI? Run <code>playwright show-trace &lt;file&gt;.zip</code>.</p>`,
    `<button class="primary" id="traceOk" type="button">Got it</button>`);
  const ok = $("#traceOk"); if (ok) ok.onclick = closeModal;
}

async function createShareLink(jobId) {
  try {
    const res = await api("/api/share", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ job_id: jobId }),
    });
    const d = await res.json();
    if (!res.ok) throw new Error(d.detail || "Could not create link");
    const url = location.origin + "/shared.html?t=" + d.token;
    const badge = location.origin + "/api/shared/" + d.token + "/badge.svg";
    const md = `[![QA tests](${badge})](${url})`;
    try { await navigator.clipboard.writeText(url); toast("Share link copied to clipboard.", "success"); }
    catch (_) { /* clipboard blocked */ }
    openModal("Shareable link", `
      <p class="hint">Anyone with this link can view &amp; download this report — no sign-in needed.</p>
      <input type="text" id="shareUrl" readonly value="${esc(url)}" style="width:100%" />
      <label class="field-label" style="margin-top:14px">Status badge (paste into a README)</label>
      <div class="badge-preview"><img src="${esc(badge)}" alt="QA tests badge" /></div>
      <input type="text" id="shareBadge" readonly value="${esc(md)}" style="width:100%; margin-top:8px" />`,
      `<button class="ghost" id="shareBadgeCopy" type="button">Copy badge</button><button class="ghost" id="shareOpen" type="button">Open ↗</button><button class="primary" id="shareCopy" type="button">Copy link</button>`);
    $("#shareCopy").onclick = async () => { try { await navigator.clipboard.writeText(url); toast("Copied.", "success"); } catch (_) { } };
    $("#shareBadgeCopy").onclick = async () => { try { await navigator.clipboard.writeText(md); toast("Badge markdown copied.", "success"); } catch (_) { } };
    $("#shareOpen").onclick = () => window.open(url, "_blank");
    $("#shareUrl").focus(); $("#shareUrl").select();
  } catch (e2) { toast(e2.message, "error"); }
}

function openEmailModal(jobId) {
  openModal("Email this report", `
    <label class="field-label">Recipient email</label>
    <input type="email" id="emailTo" placeholder="teammate@company.com" style="width:100%" />
    <label class="field-label" style="margin-top:10px">Message (optional)</label>
    <textarea id="emailMsg" rows="3" placeholder="Here's the latest QA report…" style="width:100%"></textarea>
    <div class="hint" id="emailNote" style="margin-top:8px"></div>`,
    `<button class="ghost" id="emailCancel" type="button">Cancel</button><button class="primary" id="emailSend" type="button">Send</button>`);
  api("/api/email/status").then((r) => r.json()).then((d) => {
    if (!d.configured) $("#emailNote").textContent = "Note: email isn't configured on the server (SMTP_* env vars). This will fail until it's set up.";
  }).catch(() => { });
  $("#emailCancel").onclick = closeModal;
  $("#emailSend").onclick = async () => {
    const to = ($("#emailTo").value || "").trim();
    if (!to) { toast("Enter a recipient email.", "error"); return; }
    try {
      const res = await api("/api/email", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ job_id: jobId, to, message: ($("#emailMsg").value || "").trim() }),
      });
      const d = await res.json();
      if (!res.ok) throw new Error(d.detail || "Could not send");
      toast("Report emailed to " + to + ".", "success"); closeModal();
    } catch (e2) { toast(e2.message, "error"); }
  };
}

/* ============================ TRENDS ============================ */
function wireTrends() {
  if (state.trends.wired) return;
  state.trends.wired = true;
  const range = $("#trRange");
  if (range) range.addEventListener("click", (e) => {
    const b = e.target.closest(".seg-opt"); if (!b) return;
    state.trends.range = b.dataset.range;
    $$("#trRange .seg-opt").forEach((x) => x.classList.toggle("active", x === b));
    renderTrends();
  });
  const ctype = $("#trChartType");
  if (ctype) ctype.addEventListener("click", (e) => {
    const b = e.target.closest(".seg-opt"); if (!b) return;
    state.trends.chartType = b.dataset.type;
    $$("#trChartType .seg-opt").forEach((x) => x.classList.toggle("active", x === b));
    renderMainChart();
  });
  const metric = $("#trMetric");
  if (metric) metric.addEventListener("change", () => { state.trends.metric = metric.value; renderMainChart(); });
  const refresh = $("#refreshTrends");
  if (refresh) refresh.addEventListener("click", () => loadTrends(true));
  const exp = $("#trExport");
  if (exp) exp.addEventListener("click", exportTrendsCsv);
}

async function loadTrends(force) {
  wireTrends();
  let d = state.trends.data;
  if (force || !d) {
    try { const res = await api("/api/trends"); if (res.ok) d = await res.json(); } catch (e) { /* offline */ }
  }
  const sect = $("#ovTrendsSect");
  if (!d || !d.series || !d.series.length) {
    if (sect) sect.classList.add("hidden");
    return;
  }
  state.trends.data = d;
  if (sect) sect.classList.remove("hidden");
  renderTrends();
}

// Runs in the selected range (last N runs; "all" = everything).
function trendsWindow() {
  const all = (state.trends.data && state.trends.data.series) || [];
  const r = state.trends.range;
  if (r === "all") return all;
  const n = parseInt(r, 10);
  return Number.isFinite(n) ? all.slice(-n) : all;
}

function renderTrends() {
  const series = trendsWindow();
  const sum = (k) => series.reduce((a, s) => a + (s[k] || 0), 0);
  const runs = series.length;
  const rates = series.map((s) => s.rate);
  const totalExec = sum("total");
  const failedBlocked = sum("failed") + sum("blocked");
  const avg = totalExec ? Math.round(((totalExec - failedBlocked) / totalExec) * 1000) / 10 : 0;
  const last = runs ? rates[runs - 1] : 0;
  const prev = runs > 1 ? rates[runs - 2] : last;
  const delta = Math.round((last - prev) * 10) / 10;
  const best = runs ? Math.max(...rates) : 0;
  // Parse duration if it's a string (e.g. "2m 14s", "45s", "1h 2m")
  const parseDurToSec = (d) => {
    if (typeof d === "number") return d;
    if (!d || typeof d !== "string") return 0;
    let sec = 0;
    const hrs = d.match(/(\d+)h/);
    const mins = d.match(/(\d+)m/);
    const secs = d.match(/(\d+)s/);
    if (hrs) sec += parseInt(hrs[1], 10) * 3600;
    if (mins) sec += parseInt(mins[1], 10) * 60;
    if (secs) sec += parseInt(secs[1], 10);
    return sec || Number(d) || 0;
  };
  const durs = series.map((s) => parseDurToSec(s.duration)).filter((x) => !isNaN(x));
  const avgDur = state.trends.data.avg_duration || (durs.length ? durs.reduce((a, b) => a + b, 0) / durs.length : 0);

  if ($("#trRuns")) $("#trRuns").textContent = runs;
  if ($("#trAvg")) $("#trAvg").textContent = avg + "%";
  if ($("#trLast")) $("#trLast").textContent = last + "%";
  if ($("#trBest")) $("#trBest").textContent = best + "%";
  if ($("#trTests")) $("#trTests").textContent = fmtNum(sum("total"));
  if ($("#trFailed")) $("#trFailed").textContent = fmtNum(failedBlocked);
  if ($("#trFlaky")) $("#trFlaky").textContent = (state.trends.data.flaky_count || 0);
  if ($("#trDuration")) $("#trDuration").textContent = fmtDuration(avgDur);
  if ($("#trTokens")) $("#trTokens").textContent = fmtNum(sum("tokens"));

  const dEl = $("#trDelta");
  if (dEl) {
    if (runs > 1 && delta !== 0) {
      dEl.textContent = (delta > 0 ? "▲ " : "▼ ") + Math.abs(delta) + "% vs prev";
      dEl.className = "kpi-delta " + (delta > 0 ? "up" : "down");
    } else { dEl.textContent = ""; dEl.className = "kpi-delta"; }
  }
  $("#trendCount").textContent = `${runs} run${runs === 1 ? "" : "s"}`;

  renderMainChart();
  renderStatusDonut(series);
  renderStackChart(series);
  renderModeChart(series);
  renderSeverityChart();
  renderTopFailing();
  renderFlaky();
}

const METRIC_META = {
  rate: { title: "Pass rate over time", label: "Pass rate", unit: "%", max: 100, fmt: (v) => v + "%" },
  passed: { title: "Passed tests over time", label: "Passed", unit: "", fmt: (v) => v },
  failed: { title: "Failed tests over time", label: "Failed", unit: "", color: "var(--fail)", fmt: (v) => v },
  total: { title: "Total tests over time", label: "Total tests", unit: "", fmt: (v) => v },
  tokens: { title: "Token usage over time", label: "Tokens", unit: "", fmt: (v) => fmtNum(v) },
  duration: { title: "Run duration over time", label: "Duration", unit: "s", fmt: (v) => fmtDuration(v) },
};

function renderMainChart() {
  const svg = $("#trendChart"); if (!svg) return;
  const series = trendsWindow();
  const m = state.trends.metric;
  const meta = METRIC_META[m] || METRIC_META.rate;
  $("#trMainTitle").textContent = meta.title;
  const vals = series.map((s) => (m === "duration" ? (s.duration || 0) : (s[m] || 0)));
  const W = 640, H = 260, padL = 46, padR = 16, padT = 16, padB = 34;
  const maxV = meta.max || Math.max(1, Math.ceil(Math.max(...vals, 1) * 1.15));
  const color = meta.color || "var(--brand)";
  const xFor = (i) => series.length === 1 ? (padL + (W - padL - padR) / 2)
    : padL + (i * (W - padL - padR)) / (series.length - 1);
  const yFor = (v) => H - padB - (Math.min(v, maxV) / maxV) * (H - padT - padB);

  const ticks = 4;
  let grid = "";
  for (let t = 0; t <= ticks; t++) {
    const v = (maxV / ticks) * t;
    const y = yFor(v);
    grid += `<line x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" stroke="var(--surface-3)" stroke-width="1"/>`
      + `<text x="${padL - 8}" y="${(y + 4).toFixed(1)}" font-size="10" fill="var(--muted)" text-anchor="end">${esc(meta.fmt(Math.round(v)))}</text>`;
  }

  const pts = series.map((s, i) => ({ x: xFor(i), y: yFor(vals[i]), s, v: vals[i] }));
  const type = state.trends.chartType;
  const defs = `
    <defs>
      <linearGradient id="trendGrad" x1="0" y1="0" x2="0" y2="260" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stop-color="${color}" stop-opacity="0.35" />
        <stop offset="100%" stop-color="${color}" stop-opacity="0.0" />
      </linearGradient>
    </defs>
  `;

  let body = "";

  if (type === "bar") {
    const bw = Math.max(6, Math.min(52, (W - padL - padR) / Math.max(series.length, 1) * 0.7));
    body = pts.map((p) => {
      const h = (H - padB) - p.y;
      return `<rect x="${(p.x - bw / 2).toFixed(1)}" y="${p.y.toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(h, 0).toFixed(1)}" rx="3" fill="${color}"><title>${trendTip(p.s, meta, p.v)}</title></rect>`;
    }).join("");
  } else {
    const path = pts.map((p, i) => `${i ? "L" : "M"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
    if (type === "area" && pts.length > 1) {
      body += `<path d="${path} L${pts[pts.length - 1].x.toFixed(1)},${H - padB} L${pts[0].x.toFixed(1)},${H - padB} Z" fill="url(#trendGrad)" opacity="1"/>`;
    }
    if (pts.length > 1) body += `<path d="${path}" fill="none" stroke="${color}" stroke-width="3" stroke-linejoin="round"/>`;
    body += pts.map((p) => `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="4.5" fill="${color}" stroke="var(--surface-1)" stroke-width="2.5"><title>${trendTip(p.s, meta, p.v)}</title></circle>`).join("");
  }

  // Sparse x-axis labels (dates), avoid clutter.
  const step = Math.ceil(series.length / 6) || 1;
  const xlab = pts.map((p, i) => (i % step === 0 || i === pts.length - 1)
    ? `<text x="${p.x.toFixed(1)}" y="${H - 10}" font-size="9.5" fill="var(--muted)" text-anchor="middle">${esc(fmtDay(p.s.at))}</text>` : "").join("");

  svg.innerHTML = defs + grid + body + xlab;
}

function trendTip(s, meta, v) {
  return esc(`${fmtDay(s.at)} · ${s.mode} · ${meta.label}: ${meta.fmt(v)} · ${s.passed}/${s.total} passed`);
}

function renderStatusDonut(series) {
  const p = series.reduce((a, s) => a + s.passed, 0);
  const f = series.reduce((a, s) => a + s.failed, 0);
  const b = series.reduce((a, s) => a + s.blocked, 0);
  const total = p + f + b;
  const svg = $("#statusDonut");
  const segs = [
    { v: p, color: "var(--ok)", label: "Passed" },
    { v: f, color: "var(--fail)", label: "Failed" },
    { v: b, color: "var(--warn)", label: "Blocked" },
  ];
  let acc = 0;
  const circles = total ? segs.filter((x) => x.v > 0).map((x) => {
    const frac = (x.v / total) * 100;
    const c = `<circle cx="21" cy="21" r="15.915" fill="none" stroke="${x.color}" stroke-width="6"
      stroke-dasharray="${frac.toFixed(2)} ${(100 - frac).toFixed(2)}" stroke-dashoffset="${(25 - acc).toFixed(2)}"/>`;
    acc += frac; return c;
  }).join("") : `<circle cx="21" cy="21" r="15.915" fill="none" stroke="var(--surface-3)" stroke-width="6"/>`;
  svg.innerHTML = `<circle cx="21" cy="21" r="15.915" fill="none" stroke="var(--surface-3)" stroke-width="6"/>${circles}`;
  $("#statusDonutPct").textContent = total ? Math.round((p / total) * 100) + "%" : "0%";
  $("#statusLegend").innerHTML = segs.map((x) =>
    `<span><span class="dot" style="background:${x.color}"></span>${x.label} <b>${fmtNum(x.v)}</b></span>`).join("");
}

function renderStackChart(series) {
  const svg = $("#stackChart"); if (!svg) return;
  const W = 640, H = 260, padL = 40, padR = 16, padT = 16, padB = 34;
  const maxV = Math.max(1, ...series.map((s) => s.total));
  const yFor = (v) => H - padB - (v / maxV) * (H - padT - padB);
  const n = series.length;
  const slot = (W - padL - padR) / Math.max(n, 1);
  const bw = Math.max(6, Math.min(52, slot * 0.8));

  const ticks = 4; let grid = "";
  for (let t = 0; t <= ticks; t++) {
    const v = Math.round((maxV / ticks) * t); const y = yFor(v);
    grid += `<line x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" stroke="var(--surface-3)" stroke-width="1"/>`
      + `<text x="${padL - 8}" y="${(y + 4).toFixed(1)}" font-size="10" fill="var(--muted)" text-anchor="end">${v}</text>`;
  }
  const bars = series.map((s, i) => {
    const x = padL + slot * i + slot / 2 - bw / 2;
    let yb = H - padB; let out = "";
    [["passed", "var(--ok)"], ["failed", "var(--fail)"], ["blocked", "var(--warn)"]].forEach(([k, c]) => {
      const h = (s[k] / maxV) * (H - padT - padB);
      if (h > 0) { yb -= h; out += `<rect x="${x.toFixed(1)}" y="${yb.toFixed(1)}" width="${bw.toFixed(1)}" height="${h.toFixed(1)}" fill="${c}"><title>${esc(`${fmtDay(s.at)} · ${s.passed}P / ${s.failed}F / ${s.blocked}B`)}</title></rect>`; }
    });
    return out;
  }).join("");
  const step = Math.ceil(n / 6) || 1;
  const xlab = series.map((s, i) => (i % step === 0 || i === n - 1)
    ? `<text x="${(padL + slot * i + slot / 2).toFixed(1)}" y="${H - 10}" font-size="9.5" fill="var(--muted)" text-anchor="middle">${esc(fmtDay(s.at))}</text>` : "").join("");
  svg.innerHTML = grid + bars + xlab;
}

function renderModeChart(series) {
  const svg = $("#modeChart"); if (!svg) return;
  const labels = { document: "Upload", plan: "Paste plan", github: "GitHub", generate: "Test a site", run: "Run" };
  const counts = {};
  series.forEach((s) => { counts[s.mode] = (counts[s.mode] || 0) + 1; });
  const entries = Object.entries(counts).sort((a, b) => b[1] - a[1]);
  drawHBars(svg, entries.map(([k, v]) => ({ label: labels[k] || k, value: v, color: "var(--brand)" })), (v) => v);
}

function renderSeverityChart() {
  const svg = $("#severityChart"); if (!svg) return;
  const sev = (state.trends.data && state.trends.data.severity) || {};
  const order = ["Critical", "High", "Medium", "Low"];
  const colors = { Critical: "#b91c1c", High: "var(--fail)", Medium: "var(--warn)", Low: "#eab308" };
  const entries = order.filter((k) => sev[k]).map((k) => ({ label: k, value: sev[k], color: colors[k] }));
  // include any unexpected severities
  Object.keys(sev).forEach((k) => { if (!order.includes(k)) entries.push({ label: k, value: sev[k], color: "var(--muted)" }); });
  // No per-test severity detail available (e.g. Supabase runs) → hide the card
  // entirely rather than show a confusing empty panel.
  const panel = $("#sevPanel");
  if (!entries.length) { if (panel) panel.classList.add("hidden"); return; }
  if (panel) panel.classList.remove("hidden");
  drawHBars(svg, entries, (v) => v);
}

// Generic horizontal bar chart into an SVG (viewBox 0 0 400 200).
function drawHBars(svg, items, fmt) {
  const W = 400, H = 200, padL = 92, padR = 40, padT = 12, padB = 12;
  if (!items.length) { svg.innerHTML = `<text x="12" y="24" font-size="11" fill="var(--muted)">No data.</text>`; return; }
  const maxV = Math.max(1, ...items.map((i) => i.value));
  const rowH = (H - padT - padB) / items.length;
  const bh = Math.min(22, rowH * 0.62);
  svg.innerHTML = items.map((it, i) => {
    const y = padT + rowH * i + (rowH - bh) / 2;
    const w = (it.value / maxV) * (W - padL - padR);
    return `<text x="${padL - 8}" y="${(y + bh / 2 + 4).toFixed(1)}" font-size="11" fill="var(--muted)" text-anchor="end">${esc(it.label)}</text>`
      + `<rect x="${padL}" y="${y.toFixed(1)}" width="${Math.max(w, 2).toFixed(1)}" height="${bh.toFixed(1)}" rx="4" fill="${it.color}"/>`
      + `<text x="${(padL + Math.max(w, 2) + 6).toFixed(1)}" y="${(y + bh / 2 + 4).toFixed(1)}" font-size="11" font-weight="700" fill="var(--text)">${esc(fmt(it.value))}</text>`;
  }).join("");
}

function renderTopFailing() {
  const box = $("#topFailing"); if (!box) return;
  const top = (state.trends.data && state.trends.data.top_failing) || [];
  const panel = $("#topFailPanel");
  if (!top.length) { if (panel) panel.classList.add("hidden"); return; }
  if (panel) panel.classList.remove("hidden");
  const max = Math.max(...top.map((t) => t.fails), 1);
  box.innerHTML = top.map((t) => `
    <div class="topfail-row">
      <span class="topfail-id" title="${esc(t.id)}">${esc(t.id)}</span>
      <span class="topfail-bar"><span style="width:${((t.fails / max) * 100).toFixed(0)}%"></span></span>
      <span class="topfail-n">${t.fails}×</span>
    </div>`).join("");
}

function renderFlaky() {
  const fl = $("#flakyList"); if (!fl) return;
  const flaky = (state.trends.data && state.trends.data.flaky) || [];
  const panel = $("#flakyPanel");
  if (!flaky.length) { if (panel) panel.classList.add("hidden"); return; }
  if (panel) panel.classList.remove("hidden");
  fl.innerHTML = flaky.map((t) => `<span class="flaky-chip">${esc(t)}</span>`).join("");
}

function exportTrendsCsv() {
  const series = trendsWindow();
  if (!series.length) { toast("No trend data to export.", "error"); return; }
  const head = ["run", "date", "mode", "passed", "failed", "blocked", "total", "pass_rate_%", "duration_s", "tokens"];
  const rows = series.map((s, i) => {
    const d = toDate(s.at);
    return [
      i + 1, d ? d.toISOString() : "", s.mode, s.passed, s.failed, s.blocked,
      s.total, s.rate, s.duration == null ? "" : s.duration, s.tokens,
    ];
  });
  const csv = [head, ...rows].map((r) => r.map((c) => {
    const v = String(c == null ? "" : c);
    return /[",\n]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v;
  }).join(",")).join("\n");
  const blob = new Blob([csv], { type: "text/csv" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `qa-trends-${new Date().toISOString().slice(0, 10)}.csv`;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  toast("Trends exported to CSV.", "success");
}

/* ---- trends formatting helpers ---- */
function fmtNum(n) {
  n = Number(n) || 0;
  if (n >= 1e6) return (n / 1e6).toFixed(n % 1e6 ? 1 : 0) + "M";
  if (n >= 1e3) return (n / 1e3).toFixed(n % 1e3 ? 1 : 0) + "k";
  return String(n);
}
function fmtDuration(sec) {
  sec = Number(sec) || 0;
  if (sec < 60) return Math.round(sec) + "s";
  const m = Math.floor(sec / 60), s = Math.round(sec % 60);
  if (m < 60) return `${m}m ${s}s`;
  const h = Math.floor(m / 60);
  return `${h}h ${m % 60}m`;
}
// Runs may carry either epoch seconds (local history) or an ISO string
// (Supabase-generated created_at). Handle both so we never show "Invalid Date".
function toDate(ts) {
  if (ts == null || ts === "") return null;
  const d = typeof ts === "number" ? new Date(ts * 1000) : new Date(ts);
  return isNaN(d.getTime()) ? null : d;
}
function fmtDay(ts) {
  const d = toDate(ts);
  return d ? d.toLocaleDateString(undefined, { month: "short", day: "numeric" }) : "";
}

/* ============================ SCHEDULES ============================ */
function wireSchedules() {
  const c = $("#schedCreate"); if (c) c.addEventListener("click", createSchedule);
  const r = $("#refreshSchedules"); if (r) r.addEventListener("click", loadSchedules);
}
async function createSchedule() {
  const cfg = currentRunConfig();
  const problem = validateRun({ ...cfg, environments: cfg.environments });
  if (problem) { toast(problem, "error"); navigate("run"); return; }
  const name = ($("#schedName").value || "Scheduled run").trim();
  const interval = +$("#schedInterval").value || 1440;
  try {
    const res = await api("/api/schedules", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, interval_minutes: interval, request: cfg }),
    });
    const d = await res.json();
    if (!res.ok) throw new Error(d.detail || "Could not schedule");
    toast("Schedule created.", "success");
    $("#schedName").value = "";
    loadSchedules();
  } catch (e) { toast(e.message, "error"); }
}
async function loadSchedules() {
  const empty = $("#schedEmpty"), list = $("#schedList"), stateEl = $("#schedState");
  if (!empty || !list) return;
  let schedules = [], enabled = true;
  try {
    const res = await api("/api/schedules");
    if (res.ok) { const d = await res.json(); schedules = d.schedules || []; enabled = d.enabled !== false; }
  } catch (e) { /* offline */ }
  if (stateEl) stateEl.textContent = enabled ? "" : "(scheduler is disabled on the server)";
  if (!schedules.length) {
    list.classList.add("hidden"); empty.classList.remove("hidden");
    return;
  }
  empty.classList.add("hidden"); list.classList.remove("hidden");
  list.innerHTML = schedules.map((s) => {
    const every = s.interval_minutes >= 1440 ? `${Math.round(s.interval_minutes / 1440)}d`
      : s.interval_minutes >= 60 ? `${Math.round(s.interval_minutes / 60)}h` : `${s.interval_minutes}m`;
    return `<div class="cred-item">
      <div class="cred-main"><b>${esc(s.name)}</b> <span class="tag">every ${every}</span>
        <div class="cred-sub">Next: ${esc(fmtWhen(s.next_run))}${s.last_run ? " · Last: " + esc(fmtWhen(s.last_run)) : ""}</div>
      </div>
      <div class="cred-actions"><button class="ghost sm danger" data-sched-del="${esc(s.id)}">Delete</button></div>
    </div>`;
  }).join("");
}
document.addEventListener("click", async (e) => {
  const del = e.target.closest("[data-sched-del]");
  if (!del) return;
  if (!confirm("Delete this schedule?")) return;
  try {
    const res = await api(`/api/schedules/${del.dataset.schedDel}`, { method: "DELETE" });
    if (!res.ok) throw new Error("Could not delete");
    toast("Schedule deleted.", "info"); loadSchedules();
  } catch (e2) { toast(e2.message, "error"); }
});

/* ============================ SAVED CREDENTIALS ============================ */
function wireCreds() {
  const save = $("#saveCreds");
  if (save) save.addEventListener("click", saveCurrentCreds);
  const load = $("#loadCreds");
  if (load) load.addEventListener("click", () => { navigate("environments"); });
  const refresh = $("#refreshCreds");
  if (refresh) refresh.addEventListener("click", loadCredentials);
}

async function saveCurrentCreds() {
  const envs = collectEnvs();
  if (!envs.length) { toast("Add an environment (with a URL) first.", "error"); return; }
  try {
    const res = await api("/api/credentials", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ environments: envs }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Could not save credentials");
    toast(`Saved ${data.saved} credential${data.saved === 1 ? "" : "s"} to your account.`, "success");
  } catch (e) { toast(e.message, "error"); }
}

async function loadCredentials() {
  const empty = $("#credsEmpty");
  const list = $("#credList");
  if (!list || !empty) return;
  let creds = [], supported = true;
  try {
    const res = await api("/api/credentials");
    if (res.ok) { const d = await res.json(); creds = d.credentials || []; supported = d.supported !== false; }
  } catch (e) { /* offline */ }
  if (!supported) {
    list.classList.add("hidden"); empty.classList.remove("hidden");
    empty.textContent = "Saving credentials needs Supabase configured on the server.";
    return;
  }
  if (!creds.length) {
    list.classList.add("hidden"); empty.classList.remove("hidden");
    empty.textContent = "No saved credentials yet — add one with “Save these” on the New Run page.";
    return;
  }
  state.creds = creds;
  empty.classList.add("hidden"); list.classList.remove("hidden");
  list.innerHTML = creds.map((c, i) => `
    <div class="cred-item">
      <div class="cred-main">
        <b>${esc(c.name || "—")}</b> <span class="tag">${esc(c.role || "user")}</span>
        <div class="cred-sub">${esc(c.base_url || "—")}${c.username ? " · " + esc(c.username) : ""} · pwd ••••</div>
      </div>
      <div class="cred-actions">
        <button class="ghost sm" data-cred-load="${i}">Load into run</button>
        <button class="ghost sm danger" data-cred-del="${esc(c.id)}">Delete</button>
      </div>
    </div>`).join("");
}

document.addEventListener("click", async (e) => {
  const loadBtn = e.target.closest("[data-cred-load]");
  if (loadBtn) {
    const c = (state.creds || [])[+loadBtn.dataset.credLoad];
    if (c) {
      $$("#envRows .env-row").forEach((row) => {
        const vals = Array.from(row.querySelectorAll("input")).map((i) => i.value.trim());
        if (vals.every((v) => !v)) row.remove();
      });
      addEnvRow({ role: c.role, base_url: c.base_url, username: c.username, password: c.password });
      toast("Loaded into New Run.", "success");
      navigate("run");
    }
    return;
  }
  const delBtn = e.target.closest("[data-cred-del]");
  if (delBtn) {
    if (!confirm("Delete this saved credential?")) return;
    try {
      const res = await api(`/api/credentials/${delBtn.dataset.credDel}`, { method: "DELETE" });
      if (!res.ok) throw new Error("Could not delete");
      toast("Deleted.", "info");
      loadCredentials();
    } catch (e2) { toast(e2.message, "error"); }
  }
});

/* ============================ MODAL ============================ */
function openModal(title, bodyHtml, footHtml) {
  $("#modalTitle").textContent = title;
  $("#modalBody").innerHTML = bodyHtml;
  $("#modalFoot").innerHTML = footHtml || "";
  $("#modalRoot").classList.remove("hidden");
}
function closeModal() { $("#modalRoot").classList.add("hidden"); }
document.addEventListener("click", (e) => {
  if (e.target.closest("#modalClose") || e.target.id === "modalBackdrop") closeModal();
});

/* ============================ REPORT COLUMNS ============================ */
function currentColumns() {
  return state.reportColumns && state.reportColumns.length ? state.reportColumns : ALL_COLUMNS.slice();
}
function colTemplates() {
  try { return JSON.parse(localStorage.getItem("qa-col-templates") || "{}"); } catch (e) { return {}; }
}
function saveColTemplates(t) { localStorage.setItem("qa-col-templates", JSON.stringify(t)); }

function openColumnsPicker() {
  const chosen = currentColumns();
  const chosenSet = new Set(chosen);
  const ordered = chosen.concat(ALL_COLUMNS.filter((c) => !chosenSet.has(c)));
  const tpls = colTemplates();
  const body = `
    <div class="tpl-row">
      <select id="tplSelect"><option value="">Saved templates…</option>${Object.keys(tpls).map((n) => `<option>${esc(n)}</option>`).join("")}</select>
      <button class="ghost sm" id="tplApply" type="button">Load</button>
      <button class="ghost sm danger" id="tplDelete" type="button">Delete</button>
    </div>
    <div id="colList">${ordered.map((c) => `<label class="col-item"><input type="checkbox" value="${esc(c)}" ${chosenSet.has(c) ? "checked" : ""}/> <span class="col-name">${esc(c)}</span></label>`).join("")}</div>
    <div class="tpl-row" style="margin-top:12px">
      <input type="text" id="tplName" placeholder="Save current selection as… (template name)" />
      <button class="ghost sm" id="tplSave" type="button">Save</button>
    </div>`;
  const foot = `<button class="ghost" id="colReset" type="button">Use all columns</button><button class="primary" id="colApply" type="button">Apply</button>`;
  openModal("Report columns", body, foot);
  const picked = () => $$("#colList input:checked").map((i) => i.value);
  $("#colApply").onclick = () => {
    const p = picked();
    if (!p.length) { toast("Pick at least one column.", "error"); return; }
    state.reportColumns = p.length === ALL_COLUMNS.length ? null : p;
    toast(`Report will use ${p.length} column${p.length === 1 ? "" : "s"}.`, "success");
    closeModal();
  };
  $("#colReset").onclick = () => { state.reportColumns = null; toast("Report will use all columns.", "info"); closeModal(); };
  $("#tplSave").onclick = () => {
    const name = ($("#tplName").value || "").trim();
    if (!name) { toast("Name the template first.", "error"); return; }
    const t = colTemplates(); t[name] = picked(); saveColTemplates(t);
    toast(`Saved template “${name}”.`, "success"); openColumnsPicker();
  };
  $("#tplApply").onclick = () => {
    const n = $("#tplSelect").value; if (!n) return;
    const t = colTemplates(); if (t[n]) { state.reportColumns = t[n]; toast(`Loaded “${n}”.`, "info"); openColumnsPicker(); }
  };
  $("#tplDelete").onclick = () => {
    const n = $("#tplSelect").value; if (!n) return;
    const t = colTemplates(); delete t[n]; saveColTemplates(t); toast(`Deleted “${n}”.`, "info"); openColumnsPicker();
  };
}

/* ============================ COPILOT ============================ */
function wireCopilot() {
  const fab = $("#copilotFab"); if (fab) fab.addEventListener("click", toggleCopilot);
  const close = $("#copilotClose"); if (close) close.addEventListener("click", () => setCopilot(false));
  const info = $("#copilotInfo"); if (info) info.addEventListener("click", () => $("#copilotInfoBox").classList.toggle("hidden"));
  const form = $("#copilotForm"); if (form) form.addEventListener("submit", (e) => { e.preventDefault(); sendCopilot(); });
  wireVoice();
  renderCopilotEmpty();
}

/* =============================== VOICE-OVER ===============================
   Speak your requirements → transcribed → routed through the Copilot, which
   decodes the values, restates what it heard, and asks you to confirm before
   the QA pipeline runs. Web Speech API is used when available (instant, live);
   otherwise we record audio and transcribe it server-side with your key. */
function speechRecognitionCtor() {
  return window.SpeechRecognition || window.webkitSpeechRecognition || null;
}
function ttsSupported() { return typeof window.speechSynthesis !== "undefined"; }

function wireVoice() {
  const mic = $("#copilotMic"); if (mic) mic.addEventListener("click", toggleListening);
  const start = $("#voiceStartBtn"); if (start) start.addEventListener("click", startVoiceSession);
  const spk = $("#copilotSpeak");
  if (spk) {
    if (!ttsSupported()) spk.classList.add("hidden");
    spk.addEventListener("click", () => {
      state.voice.tts = !state.voice.tts;
      spk.setAttribute("aria-pressed", String(state.voice.tts));
      spk.classList.toggle("on", state.voice.tts);
      spk.textContent = state.voice.tts ? "🔊" : "🔈";
      spk.title = state.voice.tts ? "Replies read aloud (on)" : "Read replies aloud";
      if (!state.voice.tts && ttsSupported()) window.speechSynthesis.cancel();
      else speak("Voice replies are on.");
    });
  }
}

// Open the Copilot and immediately start listening (header "Speak" button).
function startVoiceSession() {
  setCopilot(true);
  // Turn on spoken replies for a hands-free feel when starting from "Speak".
  if (ttsSupported() && !state.voice.tts) {
    const spk = $("#copilotSpeak");
    if (spk) { state.voice.tts = true; spk.setAttribute("aria-pressed", "true"); spk.classList.add("on"); spk.textContent = "🔊"; }
  }
  setTimeout(() => startListening(), 250);
}

function toggleListening() {
  if (state.voice.listening) stopListening(); else startListening();
}

function setVoiceUI(on, label) {
  state.voice.listening = on;
  const bar = $("#copilotVoice"); if (bar) bar.classList.toggle("hidden", !on);
  const txt = $("#copilotVoiceText"); if (txt && label) txt.textContent = label;
  const mic = $("#copilotMic"); if (mic) mic.classList.toggle("listening", on);
  const start = $("#voiceStartBtn"); if (start) start.classList.toggle("listening", on);
}

async function startListening() {
  if (state.voice.listening) return;
  if (state.copilot.busy) return;
  if (ttsSupported()) window.speechSynthesis.cancel();  // don't record our own voice

  const Ctor = speechRecognitionCtor();
  if (Ctor) { startWebSpeech(Ctor); return; }
  // Fallback: record + server-side transcription (e.g. Firefox).
  startRecording();
}

function startWebSpeech(Ctor) {
  let rec;
  try { rec = new Ctor(); } catch (_e) { startRecording(); return; }
  rec.lang = navigator.language || "en-US";
  rec.interimResults = true;
  rec.continuous = false;
  rec.maxAlternatives = 1;
  state.voice.rec = rec;
  state.voice.mode = "webspeech";
  let finalText = "";

  rec.onstart = () => setVoiceUI(true, "Listening… speak now");
  rec.onresult = (ev) => {
    let interim = "";
    for (let i = ev.resultIndex; i < ev.results.length; i++) {
      const r = ev.results[i];
      if (r.isFinal) finalText += r[0].transcript;
      else interim += r[0].transcript;
    }
    const input = $("#copilotText");
    if (input) input.value = (finalText + interim).trim();
    const txt = $("#copilotVoiceText");
    if (txt) txt.textContent = (finalText + interim).trim() ? "Heard: " + (finalText + interim).trim() : "Listening… speak now";
  };
  rec.onerror = (ev) => {
    setVoiceUI(false);
    state.voice.rec = null;
    if (ev && (ev.error === "not-allowed" || ev.error === "service-not-allowed")) {
      addCopilotMsg("bot", "⚠ I couldn't access the microphone. Allow mic access in your browser and try again.");
    } else if (ev && ev.error === "no-speech") {
      addCopilotMsg("bot", "I didn't catch that — press 🎤 and try again.");
    }
  };
  rec.onend = () => {
    setVoiceUI(false);
    state.voice.rec = null;
    const text = (finalText || ($("#copilotText") ? $("#copilotText").value : "")).trim();
    if (text && state.voice.autoSend) sendCopilot();
  };

  try { rec.start(); }
  catch (_e) { setVoiceUI(false); state.voice.rec = null; startRecording(); }
}

function stopListening() {
  if (state.voice.mode === "webspeech" && state.voice.rec) {
    try { state.voice.rec.stop(); } catch (_e) { }
    return;
  }
  if (state.voice.mode === "record" && state.voice.mediaRec) {
    try { state.voice.mediaRec.stop(); } catch (_e) { }
    return;
  }
  setVoiceUI(false);
}

// ---- MediaRecorder fallback → /api/transcribe (server-side, uses your key) ----
async function startRecording() {
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined") {
    addCopilotMsg("bot", "⚠ Voice input isn't supported in this browser. Try Chrome, Edge or Safari, or type your request.");
    return;
  }
  let stream;
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
  catch (_e) { addCopilotMsg("bot", "⚠ I couldn't access the microphone. Allow mic access and try again."); return; }

  state.voice.stream = stream;
  state.voice.mode = "record";
  state.voice.chunks = [];
  let mr;
  try { mr = new MediaRecorder(stream); } catch (_e) {
    stream.getTracks().forEach((t) => t.stop());
    addCopilotMsg("bot", "⚠ Recording isn't supported here. Please type your request."); return;
  }
  state.voice.mediaRec = mr;
  mr.ondataavailable = (e) => { if (e.data && e.data.size) state.voice.chunks.push(e.data); };
  mr.onstop = () => {
    setVoiceUI(false);
    (state.voice.stream ? state.voice.stream.getTracks() : []).forEach((t) => t.stop());
    state.voice.stream = null;
    const blob = new Blob(state.voice.chunks, { type: mr.mimeType || "audio/webm" });
    state.voice.mediaRec = null;
    if (blob.size > 800) transcribeBlob(blob);
    else addCopilotMsg("bot", "I didn't catch that — press 🎤 and try again.");
  };
  mr.start();
  setVoiceUI(true, "Recording… press 🎤 again to stop");
}

async function transcribeBlob(blob) {
  const input = $("#copilotText");
  const thinking = addCopilotMsg("bot", "Transcribing…"); thinking.classList.add("thinking");
  try {
    const fd = new FormData();
    const ext = (blob.type.includes("ogg") ? "ogg" : blob.type.includes("mp4") ? "mp4" : "webm");
    fd.append("audio", blob, "speech." + ext);
    const res = await api("/api/transcribe", { method: "POST", body: fd });
    const d = await res.json();
    thinking.remove();
    if (!res.ok) {
      if ((d.detail || "").startsWith("NO_OPENAI_KEY")) {
        addCopilotMsg("bot", "⚠ Add your OpenAI API key in Settings first — opening that now.");
        openOpenAIKeyModal(); return;
      }
      throw new Error(d.detail || "Transcription error");
    }
    const text = (d.text || "").trim();
    if (!text) { addCopilotMsg("bot", "I couldn't make out any speech — please try again."); return; }
    if (input) input.value = text;
    if (state.voice.autoSend) sendCopilot();
  } catch (e) {
    thinking.remove();
    addCopilotMsg("bot", "⚠ " + e.message);
  }
}

// ---- Text-to-speech: read a Copilot reply aloud when readback is enabled ----
function speak(text) {
  if (!state.voice.tts || !ttsSupported()) return;
  const clean = String(text || "").replace(/[*_`#>]/g, "").trim();
  if (!clean) return;
  try {
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(clean);
    u.lang = navigator.language || "en-US";
    u.rate = 1.02; u.pitch = 1.0;
    window.speechSynthesis.speak(u);
  } catch (_e) { }
}
function toggleCopilot() { setCopilot(!state.copilot.open); }
function setCopilot(open) {
  state.copilot.open = open;
  $("#copilotPanel").classList.toggle("hidden", !open);
  $("#copilotFab").textContent = open ? "×" : "✦";
  if (open) setTimeout(() => { const t = $("#copilotText"); if (t) t.focus(); }, 60);
  else { stopListening(); if (ttsSupported()) window.speechSynthesis.cancel(); }
}
function renderCopilotEmpty() {
  const box = $("#copilotMessages");
  if (box && !state.copilot.history.length) {
    box.innerHTML = `<div class="cp-empty">Hi! Ask about your results, or tell me what to do.<br/>Tap the <b>i</b> above for examples.</div>`;
  }
}
function addCopilotMsg(role, text) {
  const box = $("#copilotMessages");
  if (!state.copilot.history.length && box.querySelector(".cp-empty")) box.innerHTML = "";
  const el = document.createElement("div");
  el.className = "cp-msg " + (role === "user" ? "user" : "bot");
  el.textContent = text;
  box.appendChild(el); box.scrollTop = box.scrollHeight;
  return el;
}
function copilotContext() {
  const rows = state.rows || [];
  const summary = rows.length ? {
    total: rows.length,
    passed: rows.filter((x) => x.v.status === "PASS").length,
    failed: rows.filter((x) => x.v.status === "FAIL").length,
    blocked: rows.filter((x) => x.v.status === "BLOCKED").length,
  } : null;
  const failures = rows.filter((x) => x.v.status === "FAIL" || x.v.status === "BLOCKED")
    .slice(0, 20).map((x) => ({
      id: x.c.id, module: x.c.module, scenario: x.c.scenario, status: x.v.status,
      severity: x.v.severity, remarks: x.v.remarks || x.v.reasoning, actual: x.r.actual_result,
    }));
  const activeNav = $(".nav-item.active");
  return {
    view: activeNav ? activeNav.dataset.view : "overview",
    workflow: state.workflow,
    mode: state.mode,
    jira_connected: state.jiraConnected,
    spec_document_loaded: !!state.specDocumentPath,
    environments: collectEnvs().map((e) => ({ name: e.name, role: e.role, base_url: e.base_url, username: e.username })),
    github_connected: state.githubConnected,
    github_login: state.githubLogin || null,
    github_repos: (state.githubRepos || []).slice(0, 100).map((r) => ({ full_name: r.full_name, html_url: r.html_url, private: r.private, language: r.language })),
    github_url: $("#githubUrl") ? $("#githubUrl").value : "",
    simulate: $("#simulate") ? $("#simulate").checked : false,
    headless: $("#headless") ? $("#headless").checked : true,
    checks: collectChecks(),
    all_columns: ALL_COLUMNS,
    current_columns: currentColumns(),
    summary, failures,
  };
}
async function sendCopilot() {
  if (state.copilot.busy) return;
  const input = $("#copilotText");
  const text = (input.value || "").trim();
  if (!text) return;
  input.value = "";
  addCopilotMsg("user", text);
  state.copilot.history.push({ role: "user", content: text });
  state.copilot.busy = true;
  const thinking = addCopilotMsg("bot", "…"); thinking.classList.add("thinking");
  try {
    const res = await api("/api/copilot", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text, history: state.copilot.history.slice(-10), context: copilotContext() }),
    });
    const d = await res.json();
    thinking.remove();
    if (!res.ok) {
      if ((d.detail || "").startsWith("NO_OPENAI_KEY")) {
        addCopilotMsg("bot", "⚠ Add your OpenAI API key in Settings first — opening that now.");
        state.copilot.busy = false;
        openOpenAIKeyModal();
        return;
      }
      throw new Error(d.detail || "Copilot error");
    }
    const reply = d.reply || "(no response)";
    addCopilotMsg("bot", reply);
    state.copilot.history.push({ role: "assistant", content: reply });
    if (d.action) {
      proposeAction(d.action);
      speak(reply + ". " + actionDescription(d.action) + " Confirm to proceed, or cancel.");
    } else {
      speak(reply);
    }
  } catch (e) {
    thinking.remove();
    addCopilotMsg("bot", "⚠ " + e.message);
  } finally {
    state.copilot.busy = false;
  }
}
function proposeAction(action) {
  state.copilot.pendingAction = action;
  const box = $("#copilotAction");
  box.classList.remove("hidden");
  box.innerHTML = `<div class="cp-action-title">${esc(actionLabel(action))}</div>
    <div class="cp-action-desc">${esc(actionDescription(action))}</div>
    <div class="cp-action-btns"><button class="primary sm" id="cpConfirm">Confirm</button>
    <button class="ghost sm" id="cpCancel">Cancel</button></div>`;
  $("#cpConfirm").onclick = () => { const a = state.copilot.pendingAction; clearAction(); dispatchAction(a); };
  $("#cpCancel").onclick = () => { clearAction(); addCopilotMsg("bot", "Okay, cancelled."); };
}
function clearAction() { state.copilot.pendingAction = null; const b = $("#copilotAction"); b.classList.add("hidden"); b.innerHTML = ""; }
function actionLabel(a) {
  return ({
    navigate: "Open a page", set_mode: "Switch test source", set_columns: "Change report columns",
    set_options: "Update run options", set_environments: "Set environments", start_run: "Start a test run",
    add_test: "Add a test", test_flow: "Write & run tests",
  })[a.type] || "Proposed action";
}
function actionDescription(a) {
  const p = a.params || {};
  switch (a.type) {
    case "navigate": return `Go to the ${p.view} page.`;
    case "set_mode": return `Switch the “What to test” source to ${p.mode}.`;
    case "set_columns": return `Report columns → ${(p.columns || []).join(", ")}.`;
    case "set_options": return `Set ${Object.entries(p).map(([k, v]) => `${k}=${v}`).join(", ")}.`;
    case "set_environments": return `Configure ${(p.environments || []).length} environment(s).`;
    case "start_run": return `Run now${p.mode ? ` in ${p.mode} mode` : ""}${p.simulate ? " (simulate)" : ""}.`;
    case "add_test": return `Add to the plan: “${p.text || ""}”.`;
    case "test_flow": {
      const n = (p.plan_text || "").split("\n").filter((l) => l.trim()).length;
      return `Write ${n || "a few"} test${n === 1 ? "" : "s"}${p.base_url ? ` for ${p.base_url}` : ""} and run them now.`;
    }
    default: return "";
  }
}
function applyEnvironments(envs) {
  $("#envRows").innerHTML = "";
  (envs || []).forEach((e) => addEnvRow({
    role: e.role || "user", base_url: e.base_url || e.url || "",
    username: e.username || "", password: e.password || "",
  }));
  if (!$$("#envRows .env-row").length) addEnvRow({ role: "user" });
}
function applyChecks(p) {
  if (Array.isArray(p.checks)) {
    const set = new Set(p.checks);
    if ($("#chkSmoke")) $("#chkSmoke").checked = set.has("smoke");
    if ($("#chkA11y")) $("#chkA11y").checked = set.has("a11y");
    if ($("#chkVisual")) $("#chkVisual").checked = set.has("visual");
  }
  if (typeof p.trace === "boolean" && $("#optTrace")) $("#optTrace").checked = p.trace;
  if (typeof p.video === "boolean" && $("#optVideo")) $("#optVideo").checked = p.video;
  if (typeof p.parallel === "number" && $("#optParallel")) $("#optParallel").value = Math.max(1, Math.min(8, p.parallel));
}
// Every source "mode" belongs to exactly one workflow; the copilot may only
// send a mode, so derive the workflow to reveal the right tab.
const MODE_WORKFLOW = { document: "functional", plan: "functional", generate: "functional", github: "repo", spec: "spec" };
function workflowForMode(mode) { return MODE_WORKFLOW[mode] || "functional"; }

function applyRunConfig(p) {
  if (p.workflow) applyWorkflow(p.workflow);
  else if (p.mode) applyWorkflow(workflowForMode(p.mode));
  if (p.mode) { const tab = $(`.tab[data-mode="${p.mode}"]`); if (tab) tab.click(); }
  if (p.workflow === "spec") {
    if (p.document_path) state.specDocumentPath = p.document_path;
    if (Array.isArray(p.spec_categories)) {
      $$("#specCategories input").forEach((i) => { i.checked = p.spec_categories.includes(i.value); });
    }
    if (typeof p.jira_push === "boolean" && $("#jiraPush")) $("#jiraPush").checked = p.jira_push && state.jiraConnected;
    if (Array.isArray(p.report_formats) && p.report_formats.length) setFormats(p.report_formats);
    updateRunHintForMode();
    return;
  }
  if (Array.isArray(p.environments)) applyEnvironments(p.environments);
  if (typeof p.simulate === "boolean") $("#simulate").checked = p.simulate;
  if (typeof p.headless === "boolean") $("#headless").checked = p.headless;
  if (p.plan_text && $("#planText")) $("#planText").value = p.plan_text;
  if (p.github_url && $("#githubUrl")) { $("#githubUrl").value = p.github_url; checkGithub(p.github_url); }
  if (p.document_path) state.documentPath = p.document_path;
  // Crawl target (generate mode): the URL lives on the first environment.
  if (p.mode === "generate" && $("#crawlUrl")) {
    const url = p.crawl_url || (p.environments && p.environments[0] && p.environments[0].base_url) || "";
    if (url) $("#crawlUrl").value = url;
    const scope = document.querySelector(`#crawlScope .scope-opt[data-pages="${p.crawl_pages}"]`);
    if (scope) { $$("#crawlScope .scope-opt").forEach((o) => o.classList.remove("active")); scope.classList.add("active"); }
  }
  if (Array.isArray(p.report_formats) && p.report_formats.length) setFormats(p.report_formats);
  applyChecks(p);
  const cols = p.report_columns || p.columns;
  if (Array.isArray(cols) && cols.length) {
    const valid = cols.filter((c) => ALL_COLUMNS.includes(c));
    state.reportColumns = valid.length ? valid : null;
  }
}
function dispatchAction(a) {
  if (!a || !a.type) return;
  const p = a.params || {};
  switch (a.type) {
    case "navigate": if (p.view) navigate(p.view); addCopilotMsg("bot", `Opened ${p.view}.`); break;
    case "set_mode": {
      navigate("run");
      const wf = workflowForMode(p.mode);
      if (state.workflow !== wf) applyWorkflow(wf);
      const tab = $(`.tab[data-mode="${p.mode}"]`); if (tab) tab.click();
      addCopilotMsg("bot", `Switched to ${p.mode} mode.`); break;
    }
    case "set_columns": {
      const valid = (p.columns || []).filter((c) => ALL_COLUMNS.includes(c));
      if (valid.length) { state.reportColumns = valid.length === ALL_COLUMNS.length ? null : valid; addCopilotMsg("bot", `Report columns set to: ${valid.join(", ")}.`); }
      else addCopilotMsg("bot", "Those column names weren't recognized.");
      break;
    }
    case "set_options":
      if (typeof p.simulate === "boolean") $("#simulate").checked = p.simulate;
      if (typeof p.headless === "boolean") $("#headless").checked = p.headless;
      applyChecks(p);
      navigate("run"); addCopilotMsg("bot", "Updated run options."); break;
    case "set_environments": applyEnvironments(p.environments); navigate("run"); addCopilotMsg("bot", `Set ${(p.environments || []).length} environment(s).`); break;
    case "start_run": applyRunConfig(p); navigate("run"); setTimeout(() => $("#runBtn").click(), 150); break;
    case "add_test": {
      const line = (p.text || "").trim();
      if (line) { navigate("run"); const tab = $(`.tab[data-mode="plan"]`); if (tab) tab.click(); const t = $("#planText"); t.value = (t.value ? t.value + "\n" : "") + "- " + line; addCopilotMsg("bot", "Added it to the Paste-plan tab."); }
      break;
    }
    case "test_flow": {
      const plan = (p.plan_text || "").trim();
      if (!plan) { addCopilotMsg("bot", "I need a description of what to test."); break; }
      navigate("run");
      const tab = $(`.tab[data-mode="plan"]`); if (tab) tab.click();
      const t = $("#planText"); if (t) t.value = plan;
      if (typeof p.headless === "boolean" && $("#headless")) $("#headless").checked = p.headless;
      const url = (p.base_url || "").trim();
      if (url) {
        if (!$$("#envRows .env-row").length) addEnvRow({ role: "user" });
        const inp = $$("#envRows .env-row")[0].querySelector('[data-f="base_url"]');
        if (inp) inp.value = withScheme(url);
      }
      if (!collectEnvs().some((e) => e.base_url)) {
        addCopilotMsg("bot", "I've written the plan for you. Add the website URL in Step 2 (or just tell me the URL) and I'll run it.");
        break;
      }
      addCopilotMsg("bot", "Writing and running your tests now…");
      setTimeout(() => $("#runBtn").click(), 150);
      break;
    }
    default: addCopilotMsg("bot", "I couldn't perform that action.");
  }
}


document.addEventListener('DOMContentLoaded', () => {
  const sortSel = document.getElementById('runsSortSelect');
  if (sortSel) {
    sortSel.addEventListener('change', () => {
      renderRuns();
    });
  }
});

