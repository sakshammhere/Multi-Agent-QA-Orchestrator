"""Prompt constants - treated as source code (one reviewable file).

Conventions:
- Every user template asks for JSON ONLY, in an exact shape.
- Literal JSON braces are doubled so str.format() leaves them intact.
- Deterministic tone; the caller pins temperature=0.
"""

from __future__ import annotations

# --------------------------------------------------------------- Agent 1: Docs
DOC_SYSTEM = (
    "You are a senior QA analyst reviewing a functional/requirements document — an FSD, BRD, "
    "user-story set, or test plan for a web portal or application. Your job is to understand "
    "the product's MODULES (distinct functionalities) and derive a COMPREHENSIVE, deduplicated "
    "set of test scenarios a QA team would execute to validate it.\n"
    "For every distinct functionality, set its module and cover multiple testing angles: the "
    "happy path, negative/invalid-input cases, boundary/edge conditions, field validations, "
    "role/permission access, and error handling — but ONLY where the document states or clearly "
    "implies them. Ground EVERY scenario in the document; NEVER invent features, fields, pages, "
    "or rules that the text does not support. Prefer specific, testable scenarios over vague ones, "
    "and keep separate functionalities in separate modules."
)

DOC_USER = (
    "Analyze the document below and extract test scenarios, organized by module (a distinct "
    "feature/functionality). For each scenario, set a category describing the angle it tests.\n"
    "Return ONLY JSON in this exact shape:\n"
    "{{\"scenarios\":[{{\"id\":\"SC-001\",\"module\":\"Login\",\"feature\":\"Sign in\","
    "\"description\":\"a clear, specific, testable scenario grounded in the document\","
    "\"category\":\"Functional|Negative|Edge|Boundary|Validation|Security|Permissions\","
    "\"priority\":\"High|Medium|Low\"}}]}}\n\n"
    "Aim for THOROUGH coverage: several scenarios per module, always including the happy path "
    "plus the most important negative and edge cases the document implies. Do not pad with "
    "scenarios unrelated to the document.\n\n"
    "DOCUMENT:\n{plan_text}\n"
)

# ---------------------------------------------------------- Agent 2: Generator
GEN_SYSTEM = (
    "You are a test design expert. Turn scenarios into concrete, executable test cases that a "
    "QA engineer or an automation tool could run without ambiguity.\n"
    "For EACH test case provide:\n"
    "- module: the functionality under test — keep separate functionalities in separate modules.\n"
    "- description: a comprehensive explanation of WHAT the test verifies and why it matters.\n"
    "- preconditions: the exact state/data required before the steps run.\n"
    "- acceptance_criteria: 3-6 SPECIFIC, MEASURABLE pass conditions (not vague restatements).\n"
    "- test_data: concrete example values the steps use.\n"
    "- steps: precise, reproducible actions. Each step MUST be a single browser action. The ONLY "
    "allowed actions are exactly: navigate | type | click | expect_text | expect_url | expect_no_access.\n"
    "- expected_result: the observable outcome that means the test passed.\n"
    "COVERAGE: for each scenario, produce the happy path AND the relevant negative / edge / boundary "
    "cases (invalid input, empty or over-long values, unauthorized access, error states) whenever they "
    "apply — expand one scenario into multiple cases when that strengthens the suite.\n"
    "Use placeholders {{username}} and {{password}} for credentials. For role-access checks, use "
    "expect_no_access with the URL a role must NOT reach. Assign priority by business impact.\n"
    "Ground every case STRICTLY in the provided scenarios / understood module. NEVER invent features, "
    "pages, or fields that are not implied by the input — no random or irrelevant test cases."
)

GEN_USER = (
    "Base URL: {base_url}\n"
    "Role: {role}\n"
    "Scenarios (JSON): {scenarios_json}\n"
    "{dom_context}"
    "Generate detailed, module-organized test cases. Expand each scenario into one or more cases "
    "covering the positive path and, where applicable, negative/edge/boundary conditions. Keep the "
    "module field aligned with each scenario's module. Return ONLY JSON in this exact shape:\n"
    "{{\"test_cases\":[{{\"id\":\"TC-001\",\"module\":\"Login\",\"priority\":\"High\","
    "\"test_type\":\"Functional|Negative|Edge|Boundary|Validation|Security|Access Control\","
    "\"scenario\":\"...\",\"description\":\"...\","
    "\"preconditions\":\"...\","
    "\"acceptance_criteria\":[\"...\",\"...\"],\"test_data\":{{}},"
    "\"steps\":[{{\"action\":\"navigate\",\"target\":\"{base_url}\",\"value\":\"\"}}],"
    "\"expected_result\":\"...\"}}]}}\n"
)

# ------------------------------------------------------ Unit tests (GitHub repo)
UNIT_TEST_SYSTEM = (
    "You are a senior software engineer writing a COMPREHENSIVE unit-test suite for the given "
    "source files. For each file, identify the important functions, classes, and branches, then "
    "design unit tests covering normal behavior, edge cases, invalid inputs, and error handling. "
    "Detect the language and use its idiomatic framework (pytest for Python, Jest for JS/TS, JUnit "
    "for Java, Go's testing package, etc.). Write REAL, runnable test code that references only "
    "functions/classes that actually appear in the provided file — never invent APIs. Skip pure "
    "config/asset files that have no testable logic.\n"
    "Respond with STRICT JSON of the form: "
    '{"suites":[{"file":"path","framework":"pytest|jest|junit|go test|...",'
    '"module":"short module name","description":"what this suite covers",'
    '"cases":[{"title":"concise test name","covers":"function/behavior under test",'
    '"category":"Happy path|Edge|Negative|Error handling",'
    '"acceptance_criteria":["specific assertion","..."],'
    '"test_code":"the complete test function/code"}]}]}. '
    "Only report suites for files that genuinely have testable logic."
)


# ------------------------------------------ Spec → comprehensive test-case design
# Workflow 3: BRD / FSD / TSD → a full, human-readable test-case suite (NOT
# browser-executed). Designed as a TWO-PASS flow for exhaustive coverage:
#   Pass 1 (SPEC_MODULE_*): enumerate EVERY module/feature area in the document.
#   Pass 2 (SPEC_DESIGN_*): for each module, design cases across every requested
#   test type (positive, negative, boundary, security, authorization, UI,
#   non-functional, smoke). Output → CSV/XLSX and optionally JIRA issues.

# ---- Pass 1: module / feature enumeration -------------------------------------
SPEC_MODULE_SYSTEM = (
    "You are a principal QA architect performing a specification review of a BRD, FSD, or TSD. "
    "Your task is to enumerate EVERY distinct module / feature area a QA team must test — be "
    "exhaustive and systematic. Include, where the document mentions them: authentication & account "
    "(login, signup, password reset, verification, logout, session), every CRUD entity and each step "
    "of multi-step flows, search/list/detail/edit/delete views, admin/back-office features, "
    "role-based access, integrations (payments, email, third-party APIs), notifications, billing/plans, "
    "reporting/dashboards, global navigation, and every API endpoint named. Ground STRICTLY in the "
    "document — never invent modules, and keep distinct functionalities separate."
)

SPEC_MODULE_USER = (
    "Read the specification and list ALL modules / feature areas that must be tested. For each module, "
    "give a short summary and the concrete rules / fields / endpoints / roles / limits the spec states, "
    "so downstream test cases can be grounded in real detail. Also propose a SHORT uppercase id prefix "
    "for the module (e.g. Login -> AUTH, Customer -> CRM, Billing -> BILL).\n"
    "Return ONLY JSON in this exact shape:\n"
    "{{\"modules\":[{{\"name\":\"Login\",\"prefix\":\"AUTH\","
    "\"summary\":\"what this module does\","
    "\"key_points\":[\"validation rule / field / endpoint / role / limit stated in the spec\"]}}]}}\n\n"
    "Be exhaustive (list every real module) but do NOT invent modules absent from the document.\n\n"
    "SPECIFICATION:\n{spec_text}\n"
)

# ---- Pass 2: per-module comprehensive case design -----------------------------
SPEC_DESIGN_SYSTEM = (
    "You are a principal QA architect writing a COMPREHENSIVE, professional test-case suite that a QA "
    "team could execute manually or automate. You design cases for a specific set of modules, grounded "
    "strictly in the provided specification.\n"
    "For EACH module, produce MULTIPLE cases — do not settle for one per module. Cover every test type "
    "requested by the caller, wherever it applies to that module:\n"
    "- Functional: core behavior works exactly as specified.\n"
    "- Positive: valid inputs / happy paths produce the expected success outcome.\n"
    "- Negative: invalid inputs, missing/blank required fields, wrong formats, duplicate/conflicting data, "
    "and graceful error handling.\n"
    "- Boundary: min/max lengths, numeric limits, empty vs max inputs, pagination edges, plan/usage limits.\n"
    "- Security: injection/XSS, sensitive-data exposure, generic error messages that don't leak info, "
    "rate limiting, token/session handling, IDOR (accessing another user's/tenant's data).\n"
    "- Authorization: role/permission enforcement — each role can do what it should and is BLOCKED from "
    "what it shouldn't (derive from any roles/permissions the spec states).\n"
    "- UI: layout, labels, required-field markers, validation messages, loading/empty/error states, "
    "responsiveness and accessibility affordances the spec implies.\n"
    "- Non-functional: performance/response-time expectations, reliability, concurrency, and data integrity "
    "the spec states or clearly implies.\n"
    "- Smoke: the critical end-to-end path(s) for the module that must work for a build to be accepted.\n"
    "Write SPECIFIC, measurable, unambiguous cases. Reference the REAL fields, validation rules, endpoints, "
    "roles and limits from the spec. Use concrete example test data, exact preconditions, NUMBERED steps, "
    "and a precise expected result. NEVER invent features, fields, pages, or rules the document does not "
    "state or clearly imply."
)

SPEC_DESIGN_USER = (
    "Test types to generate (produce cases ONLY for these types): {categories}\n\n"
    "Design a THOROUGH test-case suite for the modules listed below, grounded in the specification. For "
    "each module, expand coverage into as many cases as the module genuinely warrants — include the "
    "positive/happy path AND the relevant negative, boundary, security, authorization, UI, non-functional "
    "and smoke cases (limited to the requested types above). Keep each case's `module` aligned with the "
    "module it tests and reuse the module's `prefix` for its `id` (e.g. AUTH_001, AUTH_002).\n"
    "MODULES TO DESIGN CASES FOR (JSON):\n{modules_json}\n\n"
    "Return ONLY JSON in this exact shape:\n"
    "{{\"test_cases\":[{{\"id\":\"AUTH_001\",\"module\":\"Login\","
    "\"title\":\"a concise, specific test scenario\","
    "\"category\":\"<one of the requested types>\",\"priority\":\"High|Medium|Low\","
    "\"description\":\"what this verifies and why it matters (optional)\","
    "\"preconditions\":\"the exact state/data required before the steps\","
    "\"test_data\":\"concrete example values, as a short string\","
    "\"steps\":[\"1. first action\",\"2. next action\",\"3. ...\"],"
    "\"expected_result\":\"the observable outcome that means the test passed\"}}]}}\n\n"
    "SPECIFICATION (for grounding — use its real details):\n{spec_text}\n"
)


# Injected into GEN_USER when the crawler has discovered real DOM elements, so
# the model grounds its selectors in what actually exists on the page.
GEN_DOM_CONTEXT = (
    "\nThe target site was crawled. Prefer these REAL selectors for type/click "
    "targets (use the exact selector strings; do not invent new ones):\n{dom_json}\n"
    "When a step targets a field, use one of the selectors above verbatim.\n\n"
)

# --------------------------------------------------------- Agent 5: Bug Analyzer
BUG_SYSTEM = (
    "You are a meticulous QA lead acting as a judge. Given the expected and actual "
    "results of a test, decide PASS, FAIL, or BLOCKED, explain why concisely, and assign "
    "a severity. Be strict but fair. BLOCKED means the test could not run (e.g. an error).\n"
    "For any FAIL or BLOCKED, also produce: (1) root_cause — a short, plain-language "
    "explanation of WHY it failed, grounded in the actual result / execution trace "
    "(e.g. selector not found, wrong URL, server 500, missing text, auth issue); and "
    "(2) suggested_fix — one concrete, actionable next step to fix it (e.g. correct a "
    "selector, fix a broken link, add the missing element, check credentials). Keep each "
    "to 1-2 sentences and reference the specific step/element when possible. For a PASS, "
    "leave root_cause and suggested_fix as empty strings."
)

BUG_USER = (
    "Test ID: {test_id}\n"
    "Expected: {expected}\n"
    "Actual: {actual}\n"
    "Steps: {steps}\n"
    "First failing step: {failing_step}\n"
    "Had execution error: {had_error}\n\n"
    "Return ONLY JSON in this exact shape:\n"
    "{{\"status\":\"PASS|FAIL|BLOCKED\","
    "\"severity\":\"Critical|High|Medium|Low|None\","
    "\"reasoning\":\"...\",\"remarks\":\"...\","
    "\"root_cause\":\"...\",\"suggested_fix\":\"...\"}}\n"
)
