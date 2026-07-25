"""Visual regression agent.

Captures a full-page screenshot of each crawled page and compares it to a stored
baseline. First run for a page establishes the baseline (PASS, "baseline
captured"). Later runs compare pixel-for-pixel: a diff ratio above QA_VISUAL_THRESHOLD
(default 1%) FAILS the check and the current screenshot is attached as evidence.

Baselines live under QA_OUTPUT_DIR/baselines/<host>/<path>.png so they persist
across runs on the same machine. Requires Pillow; degrades gracefully if absent.
Bounded by QA_VISUAL_PAGES.
"""

from __future__ import annotations

import base64
import hashlib
import os
from typing import Any, List, Optional, Tuple
from urllib.parse import urlparse

from utils.schemas import (
    Environment,
    ExecutionResult,
    StepResult,
    TestCase,
    TestStep,
    Verdict,
)

OUT_DIR = os.environ.get("QA_OUTPUT_DIR", "outputs")
BASELINE_DIR = os.path.join(OUT_DIR, "baselines")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except ValueError:
        return default


class VisualAgent:
    def __init__(self, headless: bool = True, timeout_ms: int = 15000) -> None:
        self.headless = headless
        self.timeout_ms = timeout_ms
        self.max_pages = max(1, _env_int("QA_VISUAL_PAGES", 8))
        self.threshold = max(0.0, _env_float("QA_VISUAL_THRESHOLD", 0.01))

    def run(
        self,
        crawl: Any,
        environment: Optional[Environment],
        start_index: int = 600,
    ) -> Tuple[List[TestCase], List[ExecutionResult], List[Verdict]]:
        pages = list(dict.fromkeys(getattr(crawl, "pages", []) or []))[: self.max_pages]
        if not pages:
            return [], [], []
        role = getattr(environment, "role", None)
        try:
            return self._compare(pages, role, start_index)
        except Exception as exc:  # noqa: BLE001
            print(f"[visual] regression skipped ({exc})")
            return [], [], []

    @staticmethod
    def _baseline_path(url: str) -> str:
        p = urlparse(url)
        host = p.netloc or "site"
        slug = (p.path or "/").strip("/").replace("/", "_") or "home"
        digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:8]
        return os.path.join(BASELINE_DIR, host, f"{slug}_{digest}.png")

    def _compare(self, pages: List[str], role: Optional[str], start_index: int):
        from playwright.sync_api import sync_playwright  # lazy import

        cases: List[TestCase] = []
        results: List[ExecutionResult] = []
        verdicts: List[Verdict] = []

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=self.headless)
            ctx = browser.new_context()
            page = ctx.new_page()
            page.set_default_timeout(self.timeout_ms)

            for n, url in enumerate(pages, start=start_index + 1):
                tid = f"TC-{n:03d}"
                steps: List[StepResult] = []
                error: Optional[str] = None
                status = "PASS"
                severity = "None"
                remark = ""
                shot_b64 = None
                shot_name = None
                try:
                    page.goto(url, wait_until="networkidle")
                    current = page.screenshot(full_page=True)
                    steps.append(
                        StepResult("navigate", url, True, "captured screenshot")
                    )
                    baseline = self._baseline_path(url)
                    if not os.path.exists(baseline):
                        os.makedirs(os.path.dirname(baseline), exist_ok=True)
                        with open(baseline, "wb") as fh:
                            fh.write(current)
                        remark = "Baseline captured (first run for this page)."
                        steps.append(
                            StepResult("baseline", url, True, "stored new baseline")
                        )
                    else:
                        ratio, note = self._diff_ratio(baseline, current)
                        steps.append(
                            StepResult(
                                "compare",
                                url,
                                ratio <= self.threshold,
                                f"{ratio * 100:.2f}% pixels changed ({note})",
                            )
                        )
                        if ratio > self.threshold:
                            status = "FAIL"
                            severity = "Medium"
                            remark = f"Visual diff {ratio * 100:.2f}% exceeds {self.threshold * 100:.2f}% threshold."
                            shot_b64 = base64.b64encode(current).decode("ascii")
                            shot_name = f"{tid}.png"
                        else:
                            remark = f"Matches baseline ({ratio * 100:.2f}% diff)."
                except Exception as exc:  # noqa: BLE001
                    error = f"{type(exc).__name__}: {exc}"
                    status, severity, remark = (
                        "BLOCKED",
                        "None",
                        "Could not capture/compare.",
                    )
                    steps.append(StepResult("navigate", url, False, error))

                cases.append(
                    TestCase(
                        id=tid,
                        module="Visual",
                        priority="Low",
                        scenario=f"Visual regression: {url}",
                        role=role,
                        description=f"Compare {url} against its stored visual baseline.",
                        preconditions="",
                        acceptance_criteria=[
                            f"Pixel diff <= {self.threshold * 100:.2f}%"
                        ],
                        test_type="Visual",
                        test_data={},
                        steps=[TestStep("navigate", url, "")],
                        expected_result="Page matches its visual baseline.",
                    )
                )
                results.append(
                    ExecutionResult(
                        test_id=tid,
                        role=role,
                        actual_result=remark or "compared",
                        step_results=steps,
                        screenshot=shot_name,
                        screenshot_b64=shot_b64,
                        error=error,
                    )
                )
                verdicts.append(
                    Verdict(
                        test_id=tid,
                        status=status,
                        role=role,
                        reasoning=remark,
                        severity=severity,
                        remarks=remark,
                    )
                )
            ctx.close()
            browser.close()
        return cases, results, verdicts

    @staticmethod
    def _diff_ratio(baseline_path: str, current_png: bytes) -> Tuple[float, str]:
        """Return (fraction of differing pixels, note). Uses Pillow if available."""
        try:
            from io import BytesIO

            from PIL import Image, ImageChops
        except Exception:  # noqa: BLE001 - Pillow not installed
            with open(baseline_path, "rb") as fh:
                same = fh.read() == current_png
            return (
                0.0 if same else 1.0
            ), "byte-compare (install Pillow for pixel diff)"

        base = Image.open(baseline_path).convert("RGB")
        cur = Image.open(BytesIO(current_png)).convert("RGB")
        if base.size != cur.size:
            cur = cur.resize(base.size)
        diff = ImageChops.difference(base, cur)
        bbox = diff.getbbox()
        if not bbox:
            return 0.0, "pixel diff"
        # Count non-zero pixels in the difference.
        hist = diff.convert("L").point(lambda p: 255 if p > 20 else 0).histogram()
        changed = hist[-1] if len(hist) == 256 else sum(hist[1:])
        total = base.size[0] * base.size[1]
        return (changed / total if total else 0.0), "pixel diff"
