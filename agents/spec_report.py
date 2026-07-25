"""Test-case design report writer (Workflow 3).

Writes a designed test-case suite (from :class:`agents.spec_test_designer`) to the
same report file naming the rest of the app expects (``report_<job_id>.<fmt>``),
so the existing download / history / share endpoints work unchanged.

Unlike the execution report (Agent 6), this is a *design document*: it has no
pass/fail — just the generated cases with their category, steps, data and
expected results. Formats: CSV, XLSX, JSON, and a self-contained HTML.
"""

from __future__ import annotations

import html as _html
import os
from datetime import datetime
from typing import Any, Dict, List, Optional

SUPPORTED_FORMATS = ("xlsx", "csv", "json", "html")

# Column order/names mirror a professional functional test-case suite so the
# export is drop-in familiar (and ready to fill in during execution).
COLUMNS = [
    "Test Case ID",
    "Module",
    "Test Scenario",
    "Pre-Conditions",
    "Test Steps",
    "Test Data",
    "Expected Result",
    "Priority",
    "Type",
    "Actual Result",
    "Status",
]

# Dropdown option lists (Excel data validation), matching the designed taxonomy.
TYPE_OPTIONS = [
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
PRIORITY_OPTIONS = ["High", "Medium", "Low"]
STATUS_OPTIONS = ["Not Executed", "Pass", "Fail", "Blocked", "In Progress"]

BRAND = "6366F1"
CATEGORY_HEX = {
    "Functional": "6366F1",
    "Positive": "16A34A",
    "Negative": "DC2626",
    "Boundary": "F59E0B",
    "Edge": "F59E0B",
    "UI": "0891B2",
    "Non-functional": "0EA5E9",
    "Security": "B91C1C",
    "Authorization": "7C3AED",
    "Smoke": "9333EA",
}


class SpecReportWriter:
    def __init__(self, out_dir: str = "outputs/reports") -> None:
        self.out_dir = out_dir
        os.makedirs(self.out_dir, exist_ok=True)

    def generate(
        self,
        rows: List[Dict[str, Any]],
        filename: str = "report.xlsx",
        formats: Optional[List[str]] = None,
        meta: Optional[Dict[str, Any]] = None,
    ) -> List[str]:
        """Write the design report in every requested format; return written paths."""
        import pandas as pd

        meta = meta or {}
        fmts = self._resolve_formats(formats)
        table = [self._row(r) for r in rows]
        df = pd.DataFrame(table, columns=COLUMNS)

        stem = os.path.splitext(os.path.join(self.out_dir, filename))[0]
        written: List[str] = []
        for fmt in fmts:
            try:
                written.append(self._write(df, rows, stem, fmt, meta))
            except Exception as exc:  # noqa: BLE001 - keep other formats alive
                print(f"[spec-report] {fmt} write failed ({exc})")
                if fmt == "xlsx":
                    try:
                        written.append(self._write(df, rows, stem, "csv", meta))
                    except Exception:  # noqa: BLE001
                        pass
        if not written:
            raise RuntimeError("Spec report generation produced no files")
        return written

    # ------------------------------------------------------------------ writers
    def _write(
        self, df, rows: List[Dict[str, Any]], stem: str, fmt: str, meta: Dict[str, Any]
    ) -> str:
        path = f"{stem}.{fmt}"
        if fmt == "xlsx":
            self._write_xlsx(df, rows, path, meta)
        elif fmt == "csv":
            df.to_csv(path, index=False)
        elif fmt == "json":
            df.to_json(path, orient="records", indent=2, force_ascii=False)
        elif fmt == "html":
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(self._html(df, rows, meta))
        else:
            raise ValueError(f"Unsupported format: {fmt}")
        return path

    def _write_xlsx(
        self, df, rows: List[Dict[str, Any]], path: str, meta: Dict[str, Any]
    ) -> None:
        import pandas as pd
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter

        with pd.ExcelWriter(path, engine="openpyxl") as writer:
            df.to_excel(writer, sheet_name="Test Cases", index=False)
            ws = writer.sheets["Test Cases"]
            header_fill = PatternFill("solid", fgColor=BRAND)
            header_font = Font(bold=True, color="FFFFFF", size=11)
            for c in range(1, len(COLUMNS) + 1):
                cell = ws.cell(row=1, column=c)
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = Alignment(vertical="center", horizontal="left")
            ws.row_dimensions[1].height = 22
            ws.freeze_panes = "A2"
            ws.auto_filter.ref = f"A1:{get_column_letter(len(COLUMNS))}1"
            widths = {
                "Test Case ID": 14,
                "Module": 24,
                "Test Scenario": 46,
                "Pre-Conditions": 30,
                "Test Steps": 52,
                "Test Data": 28,
                "Expected Result": 44,
                "Priority": 11,
                "Type": 15,
                "Actual Result": 26,
                "Status": 14,
            }
            wrap_cols = (
                "Test Scenario",
                "Pre-Conditions",
                "Test Steps",
                "Test Data",
                "Expected Result",
                "Actual Result",
            )
            for i, name in enumerate(COLUMNS, start=1):
                ws.column_dimensions[get_column_letter(i)].width = widths.get(name, 20)
            for row in range(2, ws.max_row + 1):
                for i, name in enumerate(COLUMNS, start=1):
                    ws.cell(row=row, column=i).alignment = Alignment(
                        vertical="top", wrap_text=name in wrap_cols
                    )
            self._add_dropdowns(ws, get_column_letter)
            # Summary sheet.
            self._summary_sheet(writer, rows, meta)

    def _add_dropdowns(self, ws, get_column_letter) -> None:
        """Attach Excel data-validation dropdowns to Type / Priority / Status."""
        try:
            from openpyxl.worksheet.datavalidation import DataValidation
        except Exception:  # noqa: BLE001
            return
        last = ws.max_row if ws.max_row and ws.max_row > 1 else 2
        specs = {
            "Type": TYPE_OPTIONS,
            "Priority": PRIORITY_OPTIONS,
            "Status": STATUS_OPTIONS,
        }
        for name, options in specs.items():
            if name not in COLUMNS:
                continue
            col = get_column_letter(COLUMNS.index(name) + 1)
            dv = DataValidation(
                type="list", formula1='"%s"' % ",".join(options), allow_blank=True
            )
            dv.add(f"{col}2:{col}{last}")
            ws.add_data_validation(dv)

    def _summary_sheet(
        self, writer, rows: List[Dict[str, Any]], meta: Dict[str, Any]
    ) -> None:
        from openpyxl.styles import Font

        wb = writer.book
        ws = wb.create_sheet("Summary")
        wb.move_sheet("Summary", -(len(wb.sheetnames) - 1))
        ws.column_dimensions["A"].width = 26
        ws.column_dimensions["B"].width = 16
        ws.cell(row=1, column=1, value="QA Copilot — Test-Case Design").font = Font(
            bold=True, size=15
        )
        ws.cell(
            row=2,
            column=1,
            value=f"Generated {self._fmt_date(meta.get('generated_at'))}",
        ).font = Font(color="64748B")
        r = 4
        ws.cell(row=r, column=1, value="Source").font = Font(bold=True, color="64748B")
        ws.cell(
            row=r,
            column=2,
            value=str(meta.get("source") or "Specification (BRD/FSD/TSD)"),
        )
        r += 1
        ws.cell(row=r, column=1, value="Total test cases").font = Font(
            bold=True, color="64748B"
        )
        ws.cell(row=r, column=2, value=len(rows))
        r += 2
        ws.cell(row=r, column=1, value="Category").font = Font(bold=True)
        ws.cell(row=r, column=2, value="Count").font = Font(bold=True)
        r += 1
        by_cat: Dict[str, int] = {}
        for row in rows:
            cat = row.get("category") or "Functional"
            by_cat[cat] = by_cat.get(cat, 0) + 1
        for cat, n in sorted(by_cat.items(), key=lambda kv: -kv[1]):
            hexc = CATEGORY_HEX.get(cat, "6366F1")
            cell = ws.cell(row=r, column=1, value=cat)
            cell.font = Font(bold=True, color=hexc)
            ws.cell(row=r, column=2, value=n)
            r += 1
        if meta.get("jira"):
            r += 1
            ws.cell(row=r, column=1, value="JIRA").font = Font(
                bold=True, color="64748B"
            )
            ws.cell(row=r, column=2, value=str(meta.get("jira")))

    # ------------------------------------------------------------------- html
    def _html(self, df, rows: List[Dict[str, Any]], meta: Dict[str, Any]) -> str:
        by_cat: Dict[str, int] = {}
        for row in rows:
            cat = row.get("category") or "Functional"
            by_cat[cat] = by_cat.get(cat, 0) + 1
        chips = "".join(
            f"<span class='chip' style='background:#{CATEGORY_HEX.get(c, '6366F1')}'>{_html.escape(c)} · {n}</span>"
            for c, n in sorted(by_cat.items(), key=lambda kv: -kv[1])
        )
        head = "".join(f"<th>{_html.escape(c)}</th>" for c in COLUMNS)
        body = []
        for r in rows:
            cat = r.get("category") or "Functional"
            hexc = CATEGORY_HEX.get(cat, "6366F1")
            disp = self._row(r)
            tds = []
            for c in COLUMNS:
                if c == "Type":
                    tds.append(
                        f"<td><span class='cat' style='color:#{hexc}'>"
                        f"{_html.escape(disp.get(c, ''))}</span></td>"
                    )
                elif c == "Test Steps":
                    steps_html = "<br>".join(
                        _html.escape(s) for s in (r.get("steps") or [])
                    )
                    tds.append(f"<td>{steps_html}</td>")
                else:
                    tds.append(f"<td>{_html.escape(disp.get(c, ''))}</td>")
            body.append("<tr>" + "".join(tds) + "</tr>")
        jira_line = (
            f"<div class='jira'>{_html.escape(str(meta.get('jira')))}</div>"
            if meta.get("jira")
            else ""
        )
        return (
            "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            "<title>Test-Case Design — QA Copilot</title>"
            f"<style>{self._css()}</style></head><body>"
            "<header class='hero'><div class='brand'>QA Copilot</div>"
            "<h1>Test-Case Design</h1>"
            f"<div class='sub'>Generated {_html.escape(self._fmt_date(meta.get('generated_at')))} · "
            f"{len(rows)} test cases</div>"
            f"<div class='chips'>{chips}</div>{jira_line}</header>"
            "<div class='table-wrap'><table class='data'><thead><tr>"
            f"{head}</tr></thead><tbody>{''.join(body)}</tbody></table></div>"
            "<footer class='foot'>Generated by <b>QA Copilot</b> · Test-case design from a specification</footer>"
            "</body></html>"
        )

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _row(r: Dict[str, Any]) -> Dict[str, str]:
        steps = r.get("steps") or []
        steps_str = "\n".join(f"{i}. {s}" for i, s in enumerate(steps, start=1))
        return {
            "Test Case ID": str(r.get("id", "")),
            "Module": str(r.get("module", "")),
            "Test Scenario": str(r.get("title", "")),
            "Pre-Conditions": str(r.get("preconditions", "")),
            "Test Steps": steps_str,
            "Test Data": str(r.get("test_data", "")),
            "Expected Result": str(r.get("expected_result", "")),
            "Priority": str(r.get("priority", "")),
            "Type": str(r.get("category", "")),
            "Actual Result": str(r.get("actual_result", "")),
            "Status": str(r.get("status", "") or "Not Executed"),
        }

    def _resolve_formats(self, formats: Optional[List[str]]) -> List[str]:
        chosen = [f.lower().lstrip(".") for f in (formats or [])]
        seen: List[str] = []
        for f in chosen:
            if f in SUPPORTED_FORMATS and f not in seen:
                seen.append(f)
        return seen or ["xlsx", "csv"]

    @staticmethod
    def _fmt_date(ts: Any) -> str:
        try:
            if ts:
                return datetime.fromtimestamp(float(ts)).strftime("%b %d, %Y · %H:%M")
        except Exception:  # noqa: BLE001
            pass
        return datetime.now().strftime("%b %d, %Y · %H:%M")

    @staticmethod
    def _css() -> str:
        return (
            "*{box-sizing:border-box}"
            "body{font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;margin:0;"
            "color:#0F172A;background:#F1F5F9;font-size:13px;line-height:1.5}"
            ".hero{background:linear-gradient(120deg,#6366F1,#7C3AED);color:#fff;padding:30px 40px}"
            ".brand{font-weight:700;font-size:15px;opacity:.95}"
            ".hero h1{margin:12px 0 4px;font-size:28px;letter-spacing:-.5px}"
            ".sub{opacity:.9}"
            ".chips{margin-top:14px;display:flex;flex-wrap:wrap;gap:8px}"
            ".chip{color:#fff;padding:4px 11px;border-radius:999px;font-size:12px;font-weight:700}"
            ".jira{margin-top:12px;background:rgba(255,255,255,.15);display:inline-block;"
            "padding:8px 14px;border-radius:10px}"
            ".table-wrap{padding:18px 40px 24px;overflow-x:auto}"
            "table.data{border-collapse:collapse;width:100%;font-size:12px;background:#fff;"
            "border:1px solid #E2E8F0;border-radius:12px;overflow:hidden}"
            "table.data th{background:#6366F1;color:#fff;padding:9px 10px;text-align:left;font-size:11px;"
            "text-transform:uppercase;letter-spacing:.4px}"
            "table.data td{border-top:1px solid #EEF2F7;padding:8px 10px;vertical-align:top;"
            "white-space:pre-wrap;max-width:300px}"
            ".cat{font-weight:800}"
            ".foot{padding:20px 40px 34px;color:#94A3B8;font-size:12px}"
        )
