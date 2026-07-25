"""Agent 6 - Report Generator.

Compiles cases + execution results + verdicts into a polished, executive-ready QA
report. Supports MULTIPLE output formats from the same run:

- **Excel (.xlsx)** - color-coded results (per-status/severity fills), a branded
  header row, an "Executive Summary" sheet with KPIs + breakdowns + a native
  chart, optional per-role sheets, and embedded failure screenshots.
- **HTML** - a CEO-styled, self-contained document: branded header, KPI cards,
  inline-SVG analytics (status donut + per-module / severity / priority bars),
  a color-coded results table, and screenshots. This same HTML is what the API
  renders to **PDF** via headless Chromium, so the PDF inherits all styling.
- **CSV / JSON** - the raw tabular data for downstream tooling.

Everything is built with the existing dependency set (pandas + openpyxl) - no
new libraries, and charts are hand-rolled SVG so they render in HTML and PDF.
No LLM.
"""

from __future__ import annotations

import base64
import html as _html
import math
import os
from datetime import datetime
from io import BytesIO
from typing import Any, Dict, List, Optional

from utils.schemas import ExecutionResult, TestCase, Verdict

# Required headers (per spec) + additional relevant headers.
COLUMNS = [
    "Test ID",
    "Module",
    "Priority",
    "Type",
    "Role",
    "Environment",
    "Test Scenario",
    "Description",
    "Preconditions",
    "Acceptance Criteria",
    "Test Data Used",
    "Steps Performed",
    "Step Details",
    "Expected Result",
    "Actual Result",
    "Status",
    "Severity",
    "Remarks",
    "Root Cause",
    "Suggested Fix",
    "Error",
    "Screenshot",
]

SUPPORTED_FORMATS = ("xlsx", "csv", "json", "html")

# ---- brand + status palette (mirrors the app's design tokens) --------------
BRAND = "6366F1"
BRAND_2 = "7C3AED"
INK = "0F172A"
MUTED = "64748B"
STATUS_HEX = {"PASS": "16A34A", "FAIL": "DC2626", "BLOCKED": "64748B"}
STATUS_SOFT = {"PASS": "DCFCE7", "FAIL": "FEE2E2", "BLOCKED": "E2E8F0"}
SEVERITY_HEX = {
    "Critical": "B91C1C",
    "High": "EF4444",
    "Medium": "F59E0B",
    "Low": "0891B2",
    "None": "94A3B8",
}


def _pct(part: int, whole: int) -> float:
    return round(100.0 * part / whole, 1) if whole else 0.0


class ReportGeneratorAgent:
    def __init__(self, out_dir: str = "outputs/reports") -> None:
        self.out_dir = out_dir
        os.makedirs(self.out_dir, exist_ok=True)

    def generate(
        self,
        cases: List[TestCase],
        results: List[ExecutionResult],
        verdicts: List[Verdict],
        filename: str = "report.xlsx",
        formats: Optional[List[str]] = None,
        columns: Optional[List[str]] = None,
        meta: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Write the report in every requested format; return the primary path.

        `formats` may be a list like ["xlsx", "csv", "json", "html"]. When None,
        it defaults to xlsx + csv. The primary path returned prefers .xlsx.
        `columns` optionally restricts/reorders the visible report columns (a
        subset of COLUMNS); internal logic still uses the full data.
        `meta` carries run context (date, mode, environments, engine) for the
        executive summary.
        """

        import pandas as pd

        fmts = self._resolve_formats(filename, formats)
        meta = meta or {}

        res_by_id: Dict[str, ExecutionResult] = {r.test_id: r for r in results}
        ver_by_id: Dict[str, Verdict] = {v.test_id: v for v in verdicts}

        rows = [self._row(c, res_by_id.get(c.id), ver_by_id.get(c.id)) for c in cases]
        df = pd.DataFrame(rows, columns=COLUMNS)
        display_df = df[self._display_cols(columns)]
        stats = self._analytics(df)

        # Screenshots as base64, keyed by test id (evidence embedded in the report).
        shots: Dict[str, str] = {
            r.test_id: r.screenshot_b64
            for r in results
            if getattr(r, "screenshot_b64", None)
        }

        stem = os.path.splitext(os.path.join(self.out_dir, filename))[0]
        written: List[str] = []
        for fmt in fmts:
            try:
                written.append(
                    self._write(df, display_df, cases, stem, fmt, shots, stats, meta)
                )
            except Exception as exc:  # noqa: BLE001 - keep other formats alive
                print(f"[report] {fmt} write failed ({exc})")
                if fmt == "xlsx":  # guarantee at least a CSV if Excel breaks
                    try:
                        written.append(
                            self._write(
                                df, display_df, cases, stem, "csv", shots, stats, meta
                            )
                        )
                    except Exception:  # noqa: BLE001
                        pass

        if not written:
            raise RuntimeError("Report generation produced no files")

        # Primary path preference: xlsx > csv > first written.
        for pref in ("xlsx", "csv"):
            for p in written:
                if p.endswith("." + pref):
                    return p
        return written[0]

    # ------------------------------------------------------------------ writers
    def _write(
        self,
        df,
        display_df,
        cases: List[TestCase],
        stem: str,
        fmt: str,
        shots: Optional[Dict[str, str]],
        stats: Dict[str, Any],
        meta: Dict[str, Any],
    ) -> str:
        import pandas as pd

        shots = shots or {}
        path = f"{stem}.{fmt}"
        if fmt == "xlsx":
            with pd.ExcelWriter(path, engine="openpyxl") as writer:
                display_df.to_excel(writer, sheet_name="QA Report", index=False)
                self._style_sheet(writer.sheets["QA Report"], display_df)
                roles = sorted({(c.role or "default") for c in cases})
                if len(roles) > 1:
                    role_series = df["Role"].fillna("default")
                    for role in roles:
                        sub = display_df[role_series == role]
                        if not sub.empty:
                            name = self._sheet(role)
                            sub.to_excel(writer, sheet_name=name, index=False)
                            self._style_sheet(writer.sheets[name], sub)
                self._summary_sheet(writer, stats, meta)  # exec summary uses full data
                if shots:
                    self._screenshots_sheet(writer, shots)
        elif fmt == "csv":
            display_df.to_csv(path, index=False)
        elif fmt == "json":
            display_df.to_json(path, orient="records", indent=2, force_ascii=False)
        elif fmt == "html":
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(
                    self._html_report(display_df, stats, meta, self._html_shots(shots))
                )
        else:
            raise ValueError(f"Unsupported report format: {fmt}")
        return path

    @staticmethod
    def _display_cols(columns: Optional[List[str]]) -> List[str]:
        """Resolve the visible columns: a subset of COLUMNS in the given order."""
        if not columns:
            return list(COLUMNS)
        picked = [c for c in columns if c in COLUMNS]
        return picked or list(COLUMNS)

    # =============================================================== analytics
    def _analytics(self, df) -> Dict[str, Any]:
        """Aggregate the run into the numbers an executive summary needs."""
        total = int(len(df))
        counts = df["Status"].value_counts()
        passed = int(counts.get("PASS", 0))
        failed = int(counts.get("FAIL", 0))
        blocked = int(counts.get("BLOCKED", 0))

        def _breakdown(col: str) -> Dict[str, Dict[str, int]]:
            out: Dict[str, Dict[str, int]] = {}
            if col not in df.columns:
                return out
            for key, sub in df.groupby(df[col].fillna("—")):
                sc = sub["Status"].value_counts()
                out[str(key)] = {
                    "PASS": int(sc.get("PASS", 0)),
                    "FAIL": int(sc.get("FAIL", 0)),
                    "BLOCKED": int(sc.get("BLOCKED", 0)),
                    "total": int(len(sub)),
                }
            return out

        # Severity distribution across failing/blocked tests only.
        fails = df[df["Status"].isin(["FAIL", "BLOCKED"])]
        severity: Dict[str, int] = {}
        for sev in fails["Severity"].fillna("None"):
            sev = str(sev) or "None"
            if sev not in SEVERITY_HEX:
                sev = "None"
            severity[sev] = severity.get(sev, 0) + 1

        crit_high = int(
            sum(
                1
                for s in fails["Severity"].fillna("None")
                if str(s) in ("Critical", "High")
            )
        )

        # Top issues (executive attention list), worst severity first.
        sev_rank = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3, "None": 4}
        top_issues = []
        for _, r in fails.iterrows():
            top_issues.append(
                {
                    "id": r.get("Test ID", ""),
                    "module": r.get("Module", ""),
                    "scenario": r.get("Test Scenario", ""),
                    "status": r.get("Status", ""),
                    "severity": str(r.get("Severity", "None") or "None"),
                    "root_cause": r.get("Root Cause", "") or r.get("Remarks", ""),
                    "fix": r.get("Suggested Fix", ""),
                }
            )
        top_issues.sort(key=lambda x: sev_rank.get(x["severity"], 4))

        return {
            "total": total,
            "passed": passed,
            "failed": failed,
            "blocked": blocked,
            "pass_rate": _pct(passed, total),
            "crit_high": crit_high,
            "by_module": _breakdown("Module"),
            "by_priority": _breakdown("Priority"),
            "by_type": _breakdown("Type"),
            "severity": severity,
            "top_issues": top_issues,
            "modules": int(df["Module"].nunique()) if "Module" in df.columns else 0,
        }

    # ================================================================= excel
    def _style_sheet(self, ws, display_df) -> None:
        """Color-code a results worksheet: branded header + status/severity fills."""
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter

        cols = list(display_df.columns)
        ncols = len(cols)
        header_fill = PatternFill("solid", fgColor=BRAND)
        header_font = Font(bold=True, color="FFFFFF", size=11)
        for c in range(1, ncols + 1):
            cell = ws.cell(row=1, column=c)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(vertical="center", horizontal="left")
        ws.row_dimensions[1].height = 22
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{get_column_letter(ncols)}1"

        # Reasonable, capped column widths.
        widths = {
            "Test ID": 12,
            "Module": 22,
            "Priority": 10,
            "Type": 14,
            "Role": 12,
            "Environment": 14,
            "Test Scenario": 40,
            "Description": 44,
            "Preconditions": 30,
            "Acceptance Criteria": 34,
            "Test Data Used": 22,
            "Steps Performed": 38,
            "Step Details": 40,
            "Expected Result": 34,
            "Actual Result": 34,
            "Status": 11,
            "Severity": 11,
            "Remarks": 34,
            "Root Cause": 34,
            "Suggested Fix": 34,
            "Error": 30,
            "Screenshot": 16,
        }
        for i, name in enumerate(cols, start=1):
            ws.column_dimensions[get_column_letter(i)].width = widths.get(name, 20)

        status_idx = cols.index("Status") + 1 if "Status" in cols else None
        sev_idx = cols.index("Severity") + 1 if "Severity" in cols else None
        for row in range(2, ws.max_row + 1):
            if status_idx:
                cell = ws.cell(row=row, column=status_idx)
                val = str(cell.value or "")
                if val in STATUS_HEX:
                    cell.fill = PatternFill("solid", fgColor=STATUS_SOFT[val])
                    cell.font = Font(bold=True, color=STATUS_HEX[val])
                    cell.alignment = Alignment(horizontal="center")
            if sev_idx:
                cell = ws.cell(row=row, column=sev_idx)
                val = str(cell.value or "None") or "None"
                hexc = SEVERITY_HEX.get(val)
                if hexc and val != "None":
                    cell.font = Font(bold=True, color=hexc)
                    cell.alignment = Alignment(horizontal="center")

    def _summary_sheet(
        self, writer, stats: Dict[str, Any], meta: Dict[str, Any]
    ) -> None:
        """An executive-summary sheet: KPIs, run context, breakdowns + a chart."""
        from openpyxl.chart import BarChart, Reference
        from openpyxl.styles import Alignment, Font, PatternFill

        wb = writer.book
        ws = wb.create_sheet("Executive Summary")
        # Move it to the front so it's the first thing opened.
        wb.move_sheet("Executive Summary", -(len(wb.sheetnames) - 1))

        ws.column_dimensions["A"].width = 26
        for col in ("B", "C", "D", "E"):
            ws.column_dimensions[col].width = 16

        title = ws.cell(row=1, column=1, value="QA Copilot — Executive Summary")
        title.font = Font(bold=True, size=16, color=INK)
        ws.cell(
            row=2,
            column=1,
            value=f"Generated {self._fmt_date(meta.get('generated_at'))}",
        ).font = Font(color=MUTED)

        # Run context.
        r = 4
        ctx = [
            ("Source", str(meta.get("mode", "—")).title()),
            ("Execution", "Simulated" if meta.get("simulate") else "Real browser"),
            ("Engine", meta.get("llm_mode", "—")),
            ("Environments", ", ".join(meta.get("environments", [])) or "—"),
            ("Modules covered", stats.get("modules", 0)),
        ]
        for label, value in ctx:
            ws.cell(row=r, column=1, value=label).font = Font(bold=True, color=MUTED)
            ws.cell(row=r, column=2, value=value)
            r += 1

        # KPI band.
        r += 1
        kpi_head = ws.cell(row=r, column=1, value="Key results")
        kpi_head.font = Font(bold=True, size=13, color=INK)
        r += 1
        kpis = [
            ("Pass rate", f"{stats['pass_rate']}%", BRAND),
            ("Total tests", stats["total"], INK),
            ("Passed", stats["passed"], STATUS_HEX["PASS"]),
            ("Failed", stats["failed"], STATUS_HEX["FAIL"]),
            ("Blocked", stats["blocked"], STATUS_HEX["BLOCKED"]),
            ("Critical/High", stats["crit_high"], SEVERITY_HEX["High"]),
        ]
        for i, (label, value, hexc) in enumerate(kpis):
            col = 1 + i
            lc = ws.cell(row=r, column=col, value=label)
            lc.font = Font(bold=True, color="FFFFFF", size=10)
            lc.fill = PatternFill("solid", fgColor=BRAND_2)
            lc.alignment = Alignment(horizontal="center")
            vc = ws.cell(row=r + 1, column=col, value=value)
            vc.font = Font(bold=True, size=15, color=hexc)
            vc.alignment = Alignment(horizontal="center")
        r += 3

        # Status table (feeds the chart).
        r += 1
        ws.cell(row=r, column=1, value="Status").font = Font(bold=True)
        ws.cell(row=r, column=2, value="Count").font = Font(bold=True)
        status_start = r + 1
        status_map = {"PASS": "passed", "FAIL": "failed", "BLOCKED": "blocked"}
        for i, key in enumerate(("PASS", "FAIL", "BLOCKED")):
            ws.cell(row=status_start + i, column=1, value=key)
            ws.cell(row=status_start + i, column=2, value=stats[status_map[key]])
        status_end = status_start + 2

        chart = BarChart()
        chart.type = "col"
        chart.title = "Results by status"
        chart.legend = None
        chart.height = 7
        chart.width = 12
        data = Reference(ws, min_col=2, min_row=r, max_row=status_end)
        cats = Reference(ws, min_col=1, min_row=status_start, max_row=status_end)
        chart.add_data(data, titles_from_data=True)
        chart.set_categories(cats)
        ws.add_chart(chart, f"D{r}")

        # Per-module breakdown table.
        r = status_end + 3
        ws.cell(row=r, column=1, value="Module").font = Font(bold=True)
        for i, h in enumerate(("Passed", "Failed", "Blocked", "Pass rate")):
            ws.cell(row=r, column=2 + i, value=h).font = Font(bold=True)
        r += 1
        for mod, d in sorted(
            stats["by_module"].items(), key=lambda kv: -kv[1]["total"]
        ):
            ws.cell(row=r, column=1, value=mod)
            ws.cell(row=r, column=2, value=d["PASS"])
            ws.cell(row=r, column=3, value=d["FAIL"])
            ws.cell(row=r, column=4, value=d["BLOCKED"])
            ws.cell(row=r, column=5, value=f"{_pct(d['PASS'], d['total'])}%")
            r += 1

    def _screenshots_sheet(self, writer, shots: Dict[str, str]) -> None:
        """Embed screenshots directly into a dedicated Excel sheet."""

        from openpyxl.drawing.image import Image as XLImage

        ws = writer.book.create_sheet("Screenshots")
        ws.column_dimensions["A"].width = 18
        ws.column_dimensions["B"].width = 90
        ws["A1"] = "Test ID"
        ws["B1"] = "Screenshot (captured on failure)"
        row = 2
        for test_id, b64 in shots.items():
            ws.cell(row=row, column=1, value=test_id)
            try:
                img = XLImage(BytesIO(base64.b64decode(b64)))
                max_w = 560
                if img.width and img.width > max_w:
                    scale = max_w / img.width
                    img.width = max_w
                    img.height = int(img.height * scale)
                ws.add_image(img, f"B{row}")
                ws.row_dimensions[row].height = max(90, (img.height or 120) * 0.75)
            except Exception:  # noqa: BLE001 - never let one image break the report
                ws.cell(row=row, column=2, value="(screenshot could not be embedded)")
            row += 1

    # ================================================================== html
    @staticmethod
    def _html_shots(shots: Dict[str, str]) -> str:
        if not shots:
            return ""
        parts = ["<h2 class='sec'>Failure screenshots</h2><div class='shots'>"]
        for test_id, b64 in shots.items():
            parts.append(
                f"<div class='shot'><h3>{_html.escape(str(test_id))}</h3>"
                f"<img alt='{_html.escape(str(test_id))}' src='data:image/png;base64,{b64}'/></div>"
            )
        parts.append("</div>")
        return "".join(parts)

    def _html_report(
        self, display_df, stats: Dict[str, Any], meta: Dict[str, Any], shots_html: str
    ) -> str:
        table_html = self._html_table(display_df)
        exec_html = self._html_exec(stats, meta)
        return (
            "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            "<title>QA Report — QA Copilot</title>"
            f"<style>{self._css()}</style></head><body>"
            f"{exec_html}"
            "<h2 class='sec'>Detailed results</h2>"
            f"<div class='table-wrap'>{table_html}</div>"
            f"{shots_html}"
            "<footer class='foot'>Generated by <b>QA Copilot</b> · Multi-agent QA Orchestrator</footer>"
            "</body></html>"
        )

    def _html_exec(self, stats: Dict[str, Any], meta: Dict[str, Any]) -> str:
        rate = stats["pass_rate"]
        health = "Healthy" if rate >= 90 else "At risk" if rate >= 70 else "Critical"
        health_cls = "ok" if rate >= 90 else "warn" if rate >= 70 else "fail"
        chips = []
        chips.append(
            f"<span class='chip'>{_html.escape(str(meta.get('mode', '—')).title())}</span>"
        )
        chips.append(
            f"<span class='chip'>{'Simulated' if meta.get('simulate') else 'Real browser'}</span>"
        )
        if meta.get("llm_mode"):
            chips.append(
                f"<span class='chip'>{_html.escape(str(meta['llm_mode']))}</span>"
            )
        for env in (meta.get("environments") or [])[:4]:
            chips.append(f"<span class='chip'>{_html.escape(str(env))}</span>")

        kpi = self._html_kpis(stats)
        donut = self._svg_donut(stats["passed"], stats["failed"], stats["blocked"])
        modbars = self._svg_module_bars(stats["by_module"])
        sevbars = self._svg_sev_bars(stats["severity"])
        pribars = self._svg_module_bars(stats["by_priority"], title="By priority")
        issues = self._html_top_issues(stats["top_issues"])

        return (
            "<header class='hero'>"
            "<div class='hero-brand'><span class='logo'></span><span>QA Copilot</span></div>"
            "<h1>QA Test Report</h1>"
            f"<div class='hero-sub'>Executive summary · Generated {_html.escape(self._fmt_date(meta.get('generated_at')))}</div>"
            f"<div class='chips'>{''.join(chips)}</div>"
            f"<div class='verdict {health_cls}'>Overall quality: <b>{health}</b> · {rate}% pass rate</div>"
            "</header>"
            f"<section class='kpis'>{kpi}</section>"
            "<section class='charts'>"
            f"<div class='card'><h3>Test outcomes</h3><div class='donut-wrap'>{donut}{self._donut_legend(stats)}</div></div>"
            f"<div class='card'><h3>Pass rate by module</h3>{modbars}</div>"
            f"<div class='card'><h3>Failures by severity</h3>{sevbars}</div>"
            f"<div class='card'><h3>Coverage {('&amp; result ')}by priority</h3>{pribars}</div>"
            "</section>"
            f"{issues}"
        )

    def _html_kpis(self, s: Dict[str, Any]) -> str:
        cards = [
            ("Pass rate", f"{s['pass_rate']}%", "brand"),
            ("Total tests", s["total"], "ink"),
            ("Passed", s["passed"], "ok"),
            ("Failed", s["failed"], "fail"),
            ("Blocked", s["blocked"], "muted"),
            ("Critical / High", s["crit_high"], "sev"),
        ]
        return "".join(
            f"<div class='kpi {cls}'><div class='kpi-v'>{_html.escape(str(v))}</div>"
            f"<div class='kpi-l'>{_html.escape(l)}</div></div>"
            for l, v, cls in cards
        )

    def _html_top_issues(self, issues: List[Dict[str, Any]]) -> str:
        if not issues:
            return (
                "<section class='card issues'><h3>Top issues</h3>"
                "<p class='clean'>✓ No failures or blocked tests — all clear.</p></section>"
            )
        rows = []
        for it in issues[:12]:
            sev = it["severity"]
            rows.append(
                "<tr>"
                f"<td class='mono'>{_html.escape(str(it['id']))}</td>"
                f"<td>{_html.escape(str(it['module']))}</td>"
                f"<td>{_html.escape(str(it['scenario']))}</td>"
                f"<td><span class='badge b-{_html.escape(it['status'])}'>{_html.escape(it['status'])}</span></td>"
                f"<td><span class='sev sev-{_html.escape(sev)}'>{_html.escape(sev)}</span></td>"
                f"<td>{_html.escape(str(it['fix'] or it['root_cause'] or '—'))}</td>"
                "</tr>"
            )
        return (
            "<section class='card issues'><h3>Top issues to address</h3>"
            "<table class='mini'><thead><tr><th>ID</th><th>Module</th><th>Scenario</th>"
            "<th>Status</th><th>Severity</th><th>Suggested fix</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table></section>"
        )

    def _html_table(self, display_df) -> str:
        cols = list(display_df.columns)
        head = "".join(f"<th>{_html.escape(c)}</th>" for c in cols)
        body_rows = []
        for _, row in display_df.iterrows():
            status = str(row.get("Status", "")) if "Status" in cols else ""
            tr_cls = (
                f" class='row-{_html.escape(status)}'" if status in STATUS_HEX else ""
            )
            tds = []
            for c in cols:
                val = "" if row[c] is None else str(row[c])
                if c == "Status" and val in STATUS_HEX:
                    tds.append(
                        f"<td><span class='badge b-{_html.escape(val)}'>{_html.escape(val)}</span></td>"
                    )
                elif c == "Severity" and val:
                    sev = val if val in SEVERITY_HEX else "None"
                    tds.append(
                        f"<td><span class='sev sev-{_html.escape(sev)}'>{_html.escape(val)}</span></td>"
                    )
                else:
                    tds.append(f"<td>{_html.escape(val)}</td>")
            body_rows.append(f"<tr{tr_cls}>{''.join(tds)}</tr>")
        return (
            f"<table class='data'><thead><tr>{head}</tr></thead>"
            f"<tbody>{''.join(body_rows)}</tbody></table>"
        )

    # ------------------------------------------------------------- svg charts
    @staticmethod
    def _svg_donut(passed: int, failed: int, blocked: int) -> str:
        total = passed + failed + blocked
        cx = cy = 90
        r = 66
        c = 2 * math.pi * r
        segs = [("#16A34A", passed), ("#DC2626", failed), ("#64748B", blocked)]
        circles = f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="#EEF2F7" stroke-width="26"/>'
        offset = 0.0
        if total:
            for color, val in segs:
                if val <= 0:
                    continue
                frac = val / total
                dash = frac * c
                circles += (
                    f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{color}" '
                    f'stroke-width="26" stroke-dasharray="{dash:.2f} {c - dash:.2f}" '
                    f'stroke-dashoffset="{-offset:.2f}" transform="rotate(-90 {cx} {cy})"/>'
                )
                offset += dash
        rate = _pct(passed, total)
        return (
            f"<svg viewBox='0 0 180 180' width='180' height='180' role='img'>{circles}"
            f"<text x='{cx}' y='{cy - 2}' text-anchor='middle' font-size='30' font-weight='800' fill='#0F172A'>{rate:g}%</text>"
            f"<text x='{cx}' y='{cy + 20}' text-anchor='middle' font-size='12' fill='#64748B'>pass rate</text></svg>"
        )

    @staticmethod
    def _donut_legend(s: Dict[str, Any]) -> str:
        items = [
            ("Passed", s["passed"], "#16A34A"),
            ("Failed", s["failed"], "#DC2626"),
            ("Blocked", s["blocked"], "#64748B"),
        ]
        li = "".join(
            f"<div class='lg'><span class='dot' style='background:{c}'></span>"
            f"{l} <b>{v}</b></div>"
            for l, v, c in items
        )
        return f"<div class='legend'>{li}</div>"

    @staticmethod
    def _svg_module_bars(by_module: Dict[str, Dict[str, int]], title: str = "") -> str:
        if not by_module:
            return "<p class='clean'>No data.</p>"
        rows = sorted(by_module.items(), key=lambda kv: -kv[1]["total"])[:8]
        bar_h, gap, top = 22, 16, 6
        label_w, track_w = 120, 300
        height = top + len(rows) * (bar_h + gap)
        width = label_w + track_w + 60
        out = [f"<svg viewBox='0 0 {width} {height}' width='100%' height='{height}'>"]
        y = top
        for name, d in rows:
            total = d["total"] or 1
            segs = [
                ("#16A34A", d["PASS"]),
                ("#DC2626", d["FAIL"]),
                ("#64748B", d["BLOCKED"]),
            ]
            label = (name[:18] + "…") if len(name) > 19 else name
            out.append(
                f"<text x='0' y='{y + bar_h - 6}' font-size='12' fill='#334155'>{_html.escape(label)}</text>"
            )
            out.append(
                f"<rect x='{label_w}' y='{y}' width='{track_w}' height='{bar_h}' rx='5' fill='#EEF2F7'/>"
            )
            x = label_w
            for color, val in segs:
                if val <= 0:
                    continue
                w = track_w * val / total
                out.append(
                    f"<rect x='{x:.1f}' y='{y}' width='{w:.1f}' height='{bar_h}' rx='5' fill='{color}'/>"
                )
                x += w
            out.append(
                f"<text x='{label_w + track_w + 8}' y='{y + bar_h - 6}' font-size='11' font-weight='700' "
                f"fill='#16A34A'>{_pct(d['PASS'], d['total']):g}%</text>"
            )
            y += bar_h + gap
        out.append("</svg>")
        return "".join(out)

    @staticmethod
    def _svg_sev_bars(severity: Dict[str, int]) -> str:
        order = ["Critical", "High", "Medium", "Low", "None"]
        data = [(k, severity.get(k, 0)) for k in order if severity.get(k, 0) > 0]
        if not data:
            return "<p class='clean'>✓ No failures recorded.</p>"
        mx = max(v for _, v in data) or 1
        bar_h, gap, top = 22, 16, 6
        label_w, track_w = 90, 300
        height = top + len(data) * (bar_h + gap)
        width = label_w + track_w + 50
        out = [f"<svg viewBox='0 0 {width} {height}' width='100%' height='{height}'>"]
        y = top
        for name, val in data:
            color = "#" + SEVERITY_HEX.get(name, "94A3B8")
            w = track_w * val / mx
            out.append(
                f"<text x='0' y='{y + bar_h - 6}' font-size='12' fill='#334155'>{_html.escape(name)}</text>"
            )
            out.append(
                f"<rect x='{label_w}' y='{y}' width='{track_w}' height='{bar_h}' rx='5' fill='#EEF2F7'/>"
            )
            out.append(
                f"<rect x='{label_w}' y='{y}' width='{w:.1f}' height='{bar_h}' rx='5' fill='{color}'/>"
            )
            out.append(
                f"<text x='{label_w + w + 8:.1f}' y='{y + bar_h - 6}' font-size='11' font-weight='700' fill='#334155'>{val}</text>"
            )
            y += bar_h + gap
        out.append("</svg>")
        return "".join(out)

    # ------------------------------------------------------------------ helpers
    def _resolve_formats(
        self, filename: str, formats: Optional[List[str]]
    ) -> List[str]:
        if formats:
            chosen = [f.lower().lstrip(".") for f in formats]
        else:
            # Infer from the filename extension, always pairing xlsx+csv.
            ext = os.path.splitext(filename)[1].lower().lstrip(".")
            chosen = [ext] if ext in SUPPORTED_FORMATS else ["xlsx"]
            if "csv" not in chosen:
                chosen.append("csv")
        # De-dupe while preserving order, keep only supported.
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

    def _row(
        self,
        case: TestCase,
        result: Optional[ExecutionResult],
        verdict: Optional[Verdict],
    ) -> Dict[str, str]:
        steps = "\n".join(
            f"{i}. {s.action} {s.target} {s.value}".strip()
            for i, s in enumerate(case.steps, start=1)
        )
        step_details = ""
        if result and result.step_results:
            step_details = "\n".join(
                f"{i}. [{'OK' if s.ok else 'X'}] {s.action} {s.target} - {s.detail}".strip()
                for i, s in enumerate(result.step_results, start=1)
            )
        test_data = ", ".join(f"{k}={v}" for k, v in (case.test_data or {}).items())
        acceptance = "\n".join(
            f"{i}. {c}" for i, c in enumerate(case.acceptance_criteria or [], start=1)
        )
        return {
            "Test ID": case.id,
            "Module": case.module,
            "Priority": case.priority,
            "Type": case.test_type,
            "Role": case.role or "default",
            "Environment": (
                result.role if result and result.role else (case.role or "default")
            ),
            "Test Scenario": case.scenario,
            "Description": case.description,
            "Preconditions": case.preconditions,
            "Acceptance Criteria": acceptance,
            "Test Data Used": test_data,
            "Steps Performed": steps,
            "Step Details": step_details,
            "Expected Result": case.expected_result,
            "Actual Result": result.actual_result if result else "Not run",
            "Status": verdict.status if verdict else "BLOCKED",
            "Severity": verdict.severity if verdict else "High",
            "Remarks": (verdict.remarks or verdict.reasoning) if verdict else "Not run",
            "Root Cause": (verdict.root_cause if verdict else ""),
            "Suggested Fix": (verdict.suggested_fix if verdict else ""),
            "Error": (result.error if result and result.error else ""),
            "Screenshot": (result.screenshot if result and result.screenshot else ""),
        }

    @staticmethod
    def _sheet(role: str) -> str:
        return (role or "default")[:28] or "role"

    # --------------------------------------------------------------------- css
    @staticmethod
    def _css() -> str:
        return (
            "*{box-sizing:border-box}"
            "body{font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;margin:0;"
            "color:#0F172A;background:#F1F5F9;font-size:13px;line-height:1.5}"
            ".hero{background:linear-gradient(120deg,#6366F1,#7C3AED);color:#fff;padding:34px 40px 30px}"
            ".hero-brand{display:flex;align-items:center;gap:9px;font-weight:700;font-size:15px;opacity:.95}"
            ".logo{width:22px;height:22px;border-radius:6px;background:#fff;display:inline-block;"
            "box-shadow:0 0 0 3px rgba(255,255,255,.25)}"
            ".hero h1{margin:14px 0 4px;font-size:30px;letter-spacing:-.5px}"
            ".hero-sub{opacity:.9;font-size:13px}"
            ".chips{margin:16px 0 6px;display:flex;flex-wrap:wrap;gap:8px}"
            ".chip{background:rgba(255,255,255,.18);border:1px solid rgba(255,255,255,.25);"
            "padding:4px 11px;border-radius:999px;font-size:12px;font-weight:600}"
            ".verdict{margin-top:14px;display:inline-block;background:rgba(255,255,255,.15);"
            "padding:8px 15px;border-radius:10px;font-size:14px}"
            ".verdict.ok b{color:#bbf7d0}.verdict.warn b{color:#fde68a}.verdict.fail b{color:#fecaca}"
            "main,section{padding:0}"
            ".kpis{display:grid;grid-template-columns:repeat(6,1fr);gap:14px;padding:24px 40px 4px}"
            ".kpi{background:#fff;border:1px solid #E2E8F0;border-radius:14px;padding:16px 14px;"
            "box-shadow:0 1px 2px rgba(15,23,42,.04);border-top:3px solid #6366F1}"
            ".kpi .kpi-v{font-size:26px;font-weight:800}.kpi .kpi-l{color:#64748B;font-size:12px;font-weight:600;margin-top:2px}"
            ".kpi.ok{border-top-color:#16A34A}.kpi.ok .kpi-v{color:#16A34A}"
            ".kpi.fail{border-top-color:#DC2626}.kpi.fail .kpi-v{color:#DC2626}"
            ".kpi.muted{border-top-color:#64748B}.kpi.muted .kpi-v{color:#64748B}"
            ".kpi.brand{border-top-color:#6366F1}.kpi.brand .kpi-v{color:#6366F1}"
            ".kpi.sev{border-top-color:#EF4444}.kpi.sev .kpi-v{color:#EF4444}"
            ".charts{display:grid;grid-template-columns:1fr 1fr;gap:16px;padding:18px 40px}"
            ".card{background:#fff;border:1px solid #E2E8F0;border-radius:14px;padding:18px 20px;"
            "box-shadow:0 1px 2px rgba(15,23,42,.04)}"
            ".card h3{margin:0 0 14px;font-size:14px;color:#0F172A}"
            ".donut-wrap{display:flex;align-items:center;gap:18px;flex-wrap:wrap}"
            ".legend{display:flex;flex-direction:column;gap:8px}.lg{font-size:13px;color:#334155}"
            ".dot{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:7px;vertical-align:middle}"
            ".issues{margin:6px 40px 8px}"
            ".sec{padding:8px 40px 0;font-size:18px;margin:18px 0 6px}"
            ".table-wrap{padding:6px 40px 20px;overflow-x:auto}"
            "table.data{border-collapse:collapse;width:100%;font-size:12px;background:#fff;"
            "border:1px solid #E2E8F0;border-radius:12px;overflow:hidden}"
            "table.data th{background:#6366F1;color:#fff;padding:9px 10px;text-align:left;font-size:11px;"
            "text-transform:uppercase;letter-spacing:.4px;position:sticky;top:0}"
            "table.data td{border-top:1px solid #EEF2F7;padding:8px 10px;text-align:left;vertical-align:top;"
            "white-space:pre-wrap;max-width:320px}"
            "table.data tr.row-FAIL{background:#FEF2F2}table.data tr.row-BLOCKED{background:#F8FAFC}"
            "table.mini{border-collapse:collapse;width:100%;font-size:12.5px}"
            "table.mini th{text-align:left;color:#64748B;font-size:11px;text-transform:uppercase;"
            "letter-spacing:.4px;padding:6px 10px;border-bottom:2px solid #E2E8F0}"
            "table.mini td{padding:8px 10px;border-bottom:1px solid #EEF2F7;vertical-align:top}"
            ".mono{font-family:ui-monospace,Menlo,Consolas,monospace}"
            ".badge{font-weight:800;font-size:11px;padding:3px 9px;border-radius:999px;color:#fff}"
            ".badge.b-PASS{background:#16A34A}.badge.b-FAIL{background:#DC2626}.badge.b-BLOCKED{background:#64748B}"
            ".sev{font-weight:700;font-size:12px}"
            ".sev-Critical{color:#B91C1C}.sev-High{color:#EF4444}.sev-Medium{color:#F59E0B}"
            ".sev-Low{color:#0891B2}.sev-None{color:#94A3B8}"
            ".clean{color:#16A34A;font-weight:600}"
            ".shots{padding:0 40px}.shot{margin:10px 0 26px}.shot h3{font-size:13px;margin:0 0 6px}"
            ".shot img{max-width:900px;width:100%;border:1px solid #E2E8F0;border-radius:10px}"
            ".foot{padding:20px 40px 34px;color:#94A3B8;font-size:12px}"
            "@media(max-width:820px){.kpis{grid-template-columns:repeat(3,1fr)}.charts{grid-template-columns:1fr}}"
            "@media print{body{background:#fff}.hero{-webkit-print-color-adjust:exact;print-color-adjust:exact}"
            ".card,.kpi{break-inside:avoid}}"
        )
