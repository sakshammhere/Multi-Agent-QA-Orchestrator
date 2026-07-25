"""Spec Test Designer — Workflow 3.

Turns a business/functional/technical specification (BRD / FSD / TSD) into a
COMPREHENSIVE, human-readable test-case suite spanning multiple test types
(functional, positive, negative, boundary, security, authorization, UI,
non-functional, smoke). Unlike the executable Test Generator (Agent 2), these
cases are *designed*, not run in a browser: the output is a test-case document
exported to CSV / XLSX (and optionally created as issues in JIRA).

To get the same breadth as a hand-written suite, design runs in TWO passes:

    1. Module discovery  — enumerate every module/feature area in the spec.
    2. Per-module design — for each batch of modules, generate cases across all
       requested test types, grounded in the spec.

Both passes ask the LLM (the user's own key) for structured JSON. The agent
returns a list of plain dict rows the report writer and JIRA service consume.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Callable, Dict, List, Optional

from core.llm import LLM
from utils.prompts import (
    SPEC_DESIGN_SYSTEM,
    SPEC_DESIGN_USER,
    SPEC_MODULE_SYSTEM,
    SPEC_MODULE_USER,
)

# The test types we know how to design for. Order is the display order.
ALL_CATEGORIES = [
    "Functional",
    "Positive",
    "Negative",
    "Boundary",
    "UI",
    "Non-functional",
    "Security",
    "Authorization",
    "Smoke",
]

# Synonyms → canonical type, so we accept whatever the model (or the caller) says.
_CATEGORY_SYNONYMS = {
    "functional": "Functional",
    "function": "Functional",
    "positive": "Positive",
    "happy path": "Positive",
    "happy-path": "Positive",
    "happy": "Positive",
    "negative": "Negative",
    "validation": "Negative",
    "error": "Negative",
    "error handling": "Negative",
    "boundary": "Boundary",
    "edge": "Boundary",
    "edge case": "Boundary",
    "limit": "Boundary",
    "limits": "Boundary",
    "ui": "UI",
    "ux": "UI",
    "usability": "UI",
    "layout": "UI",
    "non-functional": "Non-functional",
    "nonfunctional": "Non-functional",
    "nfr": "Non-functional",
    "performance": "Non-functional",
    "reliability": "Non-functional",
    "load": "Non-functional",
    "security": "Security",
    "sec": "Security",
    "authorization": "Authorization",
    "authz": "Authorization",
    "auth": "Authorization",
    "access control": "Authorization",
    "access-control": "Authorization",
    "permission": "Authorization",
    "permissions": "Authorization",
    "rbac": "Authorization",
    "role": "Authorization",
    "smoke": "Smoke",
    "sanity": "Smoke",
}

# Guardrails so one enormous spec can't blow up cost / latency.
MAX_SPEC_CHARS = int(os.environ.get("QA_SPEC_MAX_CHARS", "32000"))
MAX_CASES = int(os.environ.get("QA_SPEC_MAX_CASES", "400"))
MAX_MODULES = int(os.environ.get("QA_SPEC_MAX_MODULES", "24"))
MODULE_BATCH = int(os.environ.get("QA_SPEC_MODULE_BATCH", "5"))
# How many module batches to design concurrently (independent LLM calls).
SPEC_WORKERS = max(1, int(os.environ.get("QA_SPEC_WORKERS", "4")))


def _canon_category(value: str) -> Optional[str]:
    """Map a free-form category string to a canonical ALL_CATEGORIES value."""
    key = str(value or "").strip().lower()
    if not key:
        return None
    if key in _CATEGORY_SYNONYMS:
        return _CATEGORY_SYNONYMS[key]
    for cat in ALL_CATEGORIES:
        if cat.lower() == key:
            return cat
    # Loose contains match (e.g. "negative test" -> Negative).
    for syn, cat in _CATEGORY_SYNONYMS.items():
        if syn in key:
            return cat
    return None


def normalize_categories(categories: Optional[List[str]]) -> List[str]:
    """Return a clean, de-duplicated subset of ALL_CATEGORIES (defaults to all)."""
    if not categories:
        return list(ALL_CATEGORIES)
    wanted = []
    for c in categories:
        canon = _canon_category(c)
        if canon and canon not in wanted:
            wanted.append(canon)
    # Preserve ALL_CATEGORIES display order.
    picked = [c for c in ALL_CATEGORIES if c in wanted]
    return picked or list(ALL_CATEGORIES)


def _slug_prefix(module: str) -> str:
    """Derive a short uppercase id prefix from a module name."""
    words = re.findall(r"[A-Za-z0-9]+", module or "")
    if not words:
        return "TC"
    if len(words) >= 2:
        acronym = "".join(w[0] for w in words[:4]).upper()
        if len(acronym) >= 2:
            return acronym
    return re.sub(r"[^A-Za-z0-9]", "", module).upper()[:8] or "TC"


class SpecTestDesigner:
    def __init__(self, llm: LLM) -> None:
        self.llm = llm

    def design(
        self,
        spec_text: str,
        categories: Optional[List[str]] = None,
        progress: Optional[Callable[[str], None]] = None,
    ) -> List[Dict[str, Any]]:
        progress = progress or (lambda _m: None)
        cats = normalize_categories(categories)
        spec_text = (spec_text or "").strip()
        if not spec_text:
            return []
        truncated = spec_text[:MAX_SPEC_CHARS]
        if len(spec_text) > MAX_SPEC_CHARS:
            progress("[spec] Specification truncated for length")

        # -------- Pass 1: enumerate modules --------
        modules = self._discover_modules(truncated, progress)
        if not modules:
            # Fallback: let the model infer modules itself in a single design call.
            modules = [
                {"name": "General", "prefix": "TC", "summary": "", "key_points": []}
            ]
        progress(
            f"[spec] Found {len(modules)} module(s); designing test cases per module…"
        )

        # -------- Pass 2: design cases per module batch (in parallel) --------
        # Batches are independent LLM calls; fan them out so a many-module spec
        # doesn't wait on one slow call at a time. Results are recombined in
        # batch order to keep per-module id numbering stable.
        batches = [
            modules[i : i + MODULE_BATCH] for i in range(0, len(modules), MODULE_BATCH)
        ]
        progress(f"[spec] Designing cases across {len(batches)} batch(es) in parallel…")
        workers = min(SPEC_WORKERS, len(batches)) or 1

        def _one(batch: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
            names = ", ".join(m.get("name", "?") for m in batch)
            progress(f"[spec] Designing cases for modules: {names}")
            return self._design_batch(truncated, batch, cats, progress)

        raw_cases: List[Dict[str, Any]] = []
        if workers <= 1 or len(batches) <= 1:
            for batch in batches:
                raw_cases.extend(_one(batch))
        else:
            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=workers) as pool:
                for got in pool.map(_one, batches):
                    raw_cases.extend(got)

        rows = self._normalize_rows(raw_cases, cats, modules)
        by_type = summarize_by_category(rows)
        breakdown = ", ".join(
            f"{k}: {v}" for k, v in sorted(by_type.items(), key=lambda kv: -kv[1])
        )
        progress(
            f"[spec] Designed {len(rows)} test case(s) across {len(modules)} module(s) ({breakdown})"
        )
        return rows

    # ------------------------------------------------------------------ passes
    def _discover_modules(
        self, spec_text: str, progress: Callable[[str], None]
    ) -> List[Dict[str, Any]]:
        try:
            data = self.llm.complete(
                system=SPEC_MODULE_SYSTEM,
                user=SPEC_MODULE_USER.format(spec_text=spec_text),
                context={"task": "spec_module_map"},
                stage="Module discovery",
            )
        except Exception as exc:  # noqa: BLE001 - fall back to single-pass design
            progress(
                f"[spec] Module discovery failed ({exc}); designing in a single pass"
            )
            return []
        raw = data.get("modules", []) if isinstance(data, dict) else []
        modules: List[Dict[str, Any]] = []
        seen = set()
        for m in raw:
            if not isinstance(m, dict):
                continue
            name = str(m.get("name") or "").strip()
            if not name or name.lower() in seen:
                continue
            seen.add(name.lower())
            kp = m.get("key_points") or []
            if isinstance(kp, str):
                kp = [kp]
            modules.append(
                {
                    "name": name,
                    "prefix": (
                        str(m.get("prefix") or "").strip().upper() or _slug_prefix(name)
                    )[:8],
                    "summary": str(m.get("summary") or ""),
                    "key_points": [str(x) for x in kp if str(x).strip()][:12],
                }
            )
            if len(modules) >= MAX_MODULES:
                break
        return modules

    def _design_batch(
        self,
        spec_text: str,
        modules: List[Dict[str, Any]],
        cats: List[str],
        progress: Callable[[str], None],
    ) -> List[Dict[str, Any]]:
        modules_json = json.dumps(modules, ensure_ascii=False)
        try:
            data = self.llm.complete(
                system=SPEC_DESIGN_SYSTEM,
                user=SPEC_DESIGN_USER.format(
                    categories=", ".join(cats),
                    modules_json=modules_json,
                    spec_text=spec_text,
                ),
                context={
                    "task": "spec_test_design",
                    "modules": [m.get("name") for m in modules],
                    "categories": cats,
                },
                stage="Test-case design",
            )
        except Exception as exc:  # noqa: BLE001 - keep other batches alive
            progress(f"[spec] A module batch failed ({exc}); continuing")
            return []
        return data.get("test_cases", []) if isinstance(data, dict) else []

    # ------------------------------------------------------------------ helpers
    def _normalize_rows(
        self,
        raw_cases: List[Any],
        allowed: List[str],
        modules: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        # Map a module name → its preferred prefix (from pass 1).
        prefix_by_module = {
            m["name"].lower(): m.get("prefix") or _slug_prefix(m["name"])
            for m in modules
        }
        allowed_set = set(allowed)
        rows: List[Dict[str, Any]] = []
        for raw in raw_cases:
            if not isinstance(raw, dict):
                continue
            if len(rows) >= MAX_CASES:
                break
            title = str(raw.get("title") or raw.get("scenario") or "").strip()
            if not title:
                continue
            category = _canon_category(raw.get("category", "")) or "Functional"
            if category not in allowed_set:
                category = allowed[0]
            steps = raw.get("steps", [])
            if isinstance(steps, str):
                steps = [s for s in steps.splitlines()]
            steps = [
                re.sub(r"^\s*\d+[.)]\s*", "", str(s).strip("-* ").strip())
                for s in (steps or [])
                if str(s).strip()
            ]
            test_data = raw.get("test_data", "")
            if isinstance(test_data, dict):
                test_data = ", ".join(f"{k}={v}" for k, v in test_data.items())
            elif isinstance(test_data, list):
                test_data = ", ".join(str(x) for x in test_data)
            module = str(raw.get("module") or "General").strip()
            rows.append(
                {
                    "id": "",  # assigned below with a per-module prefix
                    "module": module,
                    "title": title,
                    "category": category,
                    "priority": str(raw.get("priority") or "Medium").strip().title(),
                    "description": str(raw.get("description") or ""),
                    "preconditions": str(raw.get("preconditions") or ""),
                    "test_data": str(test_data or ""),
                    "steps": steps,
                    "expected_result": str(raw.get("expected_result") or ""),
                }
            )
        # Assign module-prefixed, per-module sequential ids (AUTH_001, AUTH_002…).
        counters: Dict[str, int] = {}
        for row in rows:
            prefix = prefix_by_module.get(row["module"].lower()) or _slug_prefix(
                row["module"]
            )
            counters[prefix] = counters.get(prefix, 0) + 1
            row["id"] = f"{prefix}_{counters[prefix]:03d}"
        return rows


def summarize_by_category(rows: List[Dict[str, Any]]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for r in rows:
        cat = r.get("category") or "Functional"
        out[cat] = out.get(cat, 0) + 1
    return out
