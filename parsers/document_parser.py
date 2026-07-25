"""Multi-format document parser + auto-detection.

Reads pdf / docx / csv / xlsx / txt / json and classifies the content as either:
- TEST_CASES: already-structured, runnable cases (steps have action/target/value)
- TEST_PLAN : prose/requirements -> feed to the generator to produce runnable steps

Human-authored "test case" documents (a Steps text column, numbered prose, etc.)
usually lack machine selectors, so they are treated as a TEST_PLAN and routed
through the generator; only structured steps are taken as directly runnable.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List

from utils.schemas import ALLOWED_ACTIONS, DocumentType

_TESTCASE_COLUMN_HINTS = ("action", "target", "selector", "value")
_TEXT_TESTCASE_HINTS = ("test id", "testcase", "test case", "steps", "expected")


@dataclass
class ParsedDocument:
    doc_type: DocumentType
    text: str = ""  # plan text (TEST_PLAN)
    test_cases: List[Dict[str, Any]] = field(default_factory=list)  # TEST_CASES
    source: str = ""


# --------------------------------------------------------------------- public
def parse_document(path: str) -> ParsedDocument:
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    readers = {
        "txt": _read_txt,
        "md": _read_txt,
        "json": _read_json,
        "csv": _read_table,
        "xlsx": _read_table,
        "xls": _read_table,
        "pdf": _read_pdf,
        "docx": _read_docx,
    }
    if ext not in readers:
        raise ValueError(f"Unsupported file type: .{ext}")
    parsed = readers[ext](path)
    parsed.source = os.path.basename(path)
    return parsed


def detect_type_from_text(text: str) -> DocumentType:
    low = text.lower()
    hits = sum(1 for h in _TEXT_TESTCASE_HINTS if h in low)
    # Prose plans rarely contain 'test id' + 'expected' together.
    return (
        DocumentType.TEST_CASES
        if hits >= 2 and "expected" in low
        else DocumentType.TEST_PLAN
    )


# ------------------------------------------------------------------- readers
def _read_txt(path: str) -> ParsedDocument:
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    return ParsedDocument(doc_type=DocumentType.TEST_PLAN, text=text)


def _read_json(path: str) -> ParsedDocument:
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        data = json.load(fh)

    cases: List[Dict[str, Any]] = []
    if isinstance(data, dict) and isinstance(data.get("test_cases"), list):
        cases = data["test_cases"]
    elif (
        isinstance(data, list)
        and data
        and isinstance(data[0], dict)
        and "steps" in data[0]
    ):
        cases = data

    if cases and _has_structured_steps(cases):
        return ParsedDocument(
            doc_type=DocumentType.TEST_CASES, test_cases=_normalize_cases(cases)
        )
    # Otherwise flatten to plan text
    return ParsedDocument(
        doc_type=DocumentType.TEST_PLAN, text=json.dumps(data, indent=2)
    )


def _read_table(path: str) -> ParsedDocument:
    import pandas as pd  # core dependency

    if path.lower().endswith(".csv"):
        df = pd.read_csv(path)
    else:
        df = pd.read_excel(path)
    cols = {str(c).strip().lower(): c for c in df.columns}

    # Structured, runnable cases: explicit action/target columns.
    if "action" in cols:
        cases = _cases_from_action_rows(df, cols)
        if _has_structured_steps(cases):
            return ParsedDocument(
                doc_type=DocumentType.TEST_CASES, test_cases=_normalize_cases(cases)
            )

    # Otherwise, turn the table into plan-like text for the generator.
    lines: List[str] = []
    for _, row in df.iterrows():
        parts = [
            f"{c}: {row[c]}"
            for c in df.columns
            if str(row[c]).strip() and str(row[c]) != "nan"
        ]
        if parts:
            lines.append(" | ".join(parts))
    return ParsedDocument(doc_type=DocumentType.TEST_PLAN, text="\n".join(lines))


def _read_pdf(path: str) -> ParsedDocument:
    try:
        import pdfplumber  # optional dependency
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(
            "pdfplumber is required to read PDF files (pip install pdfplumber)"
        ) from exc

    chunks: List[str] = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            chunks.append(page.extract_text() or "")
    return ParsedDocument(doc_type=DocumentType.TEST_PLAN, text="\n".join(chunks))


def _read_docx(path: str) -> ParsedDocument:
    try:
        import docx  # python-docx, optional dependency
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(
            "python-docx is required to read .docx files (pip install python-docx)"
        ) from exc

    document = docx.Document(path)
    lines = [p.text for p in document.paragraphs if p.text.strip()]
    for table in document.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                lines.append(" | ".join(cells))
    return ParsedDocument(doc_type=DocumentType.TEST_PLAN, text="\n".join(lines))


# ------------------------------------------------------------------- helpers
def _has_structured_steps(cases: List[Dict[str, Any]]) -> bool:
    for case in cases:
        for step in case.get("steps", []) or []:
            if isinstance(step, dict) and step.get("action") in ALLOWED_ACTIONS:
                return True
    return False


def _cases_from_action_rows(df, cols) -> List[Dict[str, Any]]:
    """Group flat action rows (optionally keyed by a test id column) into cases."""

    id_col = cols.get("test id") or cols.get("id") or cols.get("test case id")
    action_col, target_col = cols.get("action"), cols.get("target") or cols.get(
        "selector"
    )
    value_col = cols.get("value")
    module_col, expected_col = cols.get("module"), cols.get(
        "expected result"
    ) or cols.get("expected")
    priority_col = cols.get("priority")

    grouped: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for idx, row in df.iterrows():
        tid = str(row[id_col]).strip() if id_col else f"TC-{idx + 1:03d}"
        if tid not in grouped:
            grouped[tid] = {
                "id": tid,
                "module": str(row[module_col]).strip() if module_col else "General",
                "priority": (
                    str(row[priority_col]).strip() if priority_col else "Medium"
                ),
                "scenario": "",
                "steps": [],
                "expected_result": (
                    str(row[expected_col]).strip() if expected_col else ""
                ),
            }
            order.append(tid)
        action = str(row[action_col]).strip().lower()
        grouped[tid]["steps"].append(
            {
                "action": action,
                "target": str(row[target_col]).strip() if target_col else "",
                "value": str(row[value_col]).strip() if value_col else "",
            }
        )
    return [grouped[t] for t in order]


def _normalize_cases(cases: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for i, case in enumerate(cases, start=1):
        steps = []
        for step in case.get("steps", []) or []:
            if not isinstance(step, dict):
                continue
            steps.append(
                {
                    "action": str(step.get("action", "")).strip().lower(),
                    "target": str(step.get("target", step.get("selector", ""))).strip(),
                    "value": str(step.get("value", "")).strip(),
                }
            )
        ac = case.get("acceptance_criteria", []) or []
        if isinstance(ac, str):
            ac = [line.strip("-* ") for line in ac.splitlines() if line.strip()]
        out.append(
            {
                "id": str(case.get("id", f"TC-{i:03d}")),
                "module": str(case.get("module", "General")),
                "priority": str(case.get("priority", "Medium")),
                "scenario": str(case.get("scenario", case.get("description", ""))),
                "description": str(case.get("description", "")),
                "preconditions": str(case.get("preconditions", "")),
                "acceptance_criteria": [str(x) for x in ac],
                "test_type": str(case.get("test_type", "Functional")),
                "test_data": case.get("test_data", {}) or {},
                "steps": steps,
                "expected_result": str(
                    case.get("expected_result", case.get("expected", ""))
                ),
            }
        )
    return out
