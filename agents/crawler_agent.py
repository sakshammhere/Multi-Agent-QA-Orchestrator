"""Crawler Agent - site discovery for the generate path.

Given an Environment (URL + credentials), inspect the site with a real browser
(Playwright) to discover links, forms and inputs, returning a CrawlResult that
Agent 1/2 use to generate a suite. Falls back to a deterministic mock site map
when simulate=True or the browser is unavailable, so the generate path always works.

Deep crawl: a bounded, same-origin BFS visits several pages (not just the home
page) to discover more of the app's surface. Bounds are env-configurable:
    QA_CRAWL_PAGES   max pages to visit (default 12)
    QA_CRAWL_DEPTH   max link depth from the start URL (default 2)
Discovered inputs carry a stable selector so the generator can emit
DOM-grounded steps instead of guessing.
"""

from __future__ import annotations

import os
from collections import deque
from typing import Any, List, Tuple
from urllib.parse import urljoin, urlparse, urldefrag

from utils.schemas import CrawlResult, Environment


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


class CrawlerAgent:
    def __init__(
        self,
        simulate: bool = False,
        timeout_ms: int = 15000,
        max_pages: int = None,
        max_depth: int = None,
    ) -> None:
        self.simulate = simulate
        self.timeout_ms = timeout_ms
        # Per-run overrides win; otherwise fall back to env defaults.
        self.max_pages = max(
            1, int(max_pages) if max_pages else _env_int("QA_CRAWL_PAGES", 12)
        )
        self.max_depth = max(
            0,
            int(max_depth) if max_depth is not None else _env_int("QA_CRAWL_DEPTH", 2),
        )

    def run(self, environment: Environment) -> CrawlResult:
        if self.simulate or not environment.base_url:
            return self._mock(environment)
        try:
            return self._crawl_real(environment)
        except Exception as exc:  # noqa: BLE001 - degrade gracefully
            print(f"[crawler] real crawl failed ({exc}); using mock site map")
            return self._mock(environment)

    # ------------------------------------------------------------- real browser
    @staticmethod
    def _same_origin(a: str, b: str) -> bool:
        pa, pb = urlparse(a), urlparse(b)
        return (pa.scheme, pa.netloc) == (pb.scheme, pb.netloc)

    @staticmethod
    def _norm(url: str) -> str:
        return urldefrag(url)[0].rstrip("/") or url

    def _crawl_real(self, environment: Environment) -> CrawlResult:
        from playwright.sync_api import sync_playwright  # lazy import

        base = environment.base_url
        visited: List[str] = []
        seen = {self._norm(base)}
        forms: List[dict] = []
        inputs: List[dict] = []
        all_links: List[str] = []
        queue: deque[Tuple[str, int]] = deque([(base, 0)])

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.set_default_timeout(self.timeout_ms)

            while queue and len(visited) < self.max_pages:
                url, depth = queue.popleft()
                try:
                    page.goto(
                        url, timeout=self.timeout_ms, wait_until="domcontentloaded"
                    )
                except Exception:  # noqa: BLE001 - skip unreachable pages
                    continue
                visited.append(url)
                page_links: List[str] = []

                for a in page.query_selector_all("a[href]"):
                    href = a.get_attribute("href") or ""
                    if not href or href.startswith(
                        ("#", "javascript:", "mailto:", "tel:")
                    ):
                        continue
                    absolute = self._norm(urljoin(url, href))
                    page_links.append(absolute)
                    all_links.append(absolute)
                    if (
                        depth < self.max_depth
                        and absolute not in seen
                        and self._same_origin(base, absolute)
                    ):
                        seen.add(absolute)
                        queue.append((absolute, depth + 1))

                for form in page.query_selector_all("form"):
                    action = urljoin(url, form.get_attribute("action") or url)
                    fields = form.query_selector_all("input, textarea, select")
                    field_types = [
                        (
                            inp.get_attribute("type")
                            or inp.evaluate("e => e.tagName.toLowerCase()")
                        )
                        for inp in fields
                    ]
                    kind = self._classify_form(field_types, form.inner_text())
                    forms.append(
                        {
                            "action": action,
                            "kind": kind,
                            "fields": field_types,
                            "page": url,
                            "selectors": [self._best_selector(inp) for inp in fields],
                        }
                    )

                for inp in page.query_selector_all("input, textarea, select"):
                    itype = inp.get_attribute("type") or "text"
                    if itype in ("hidden", "submit", "button", "reset"):
                        continue
                    inputs.append(
                        {
                            "type": itype,
                            "name": inp.get_attribute("name") or "",
                            "placeholder": inp.get_attribute("placeholder") or "",
                            "selector": self._best_selector(inp),
                            "page": url,
                        }
                    )
            browser.close()

        # De-dupe inputs by selector, keep a workable cap.
        uniq_inputs: List[dict] = []
        seen_sel = set()
        for i in inputs:
            key = i.get("selector")
            if key and key not in seen_sel:
                seen_sel.add(key)
                uniq_inputs.append(i)

        return CrawlResult(
            url=base,
            pages=visited or [base],
            forms=forms,
            links=sorted(set(all_links))[:80],
            inputs=uniq_inputs[:60],
        )

    @staticmethod
    def _classify_form(field_types: List[str], text: str) -> str:
        low = (text or "").lower()
        types = [str(t).lower() for t in field_types]
        if "password" in types or "login" in low or "sign in" in low:
            return "login"
        if "search" in low or "search" in types:
            return "search"
        return "generic"

    @staticmethod
    def _best_selector(handle: Any) -> str:
        for attr in ("id", "name"):
            val = handle.get_attribute(attr)
            if val:
                return f"[{attr}='{val}']" if attr == "name" else f"#{val}"
        return handle.get_attribute("type") or "input"

    # -------------------------------------------------------------------- mock
    @staticmethod
    def _mock(environment: Environment) -> CrawlResult:
        base = environment.base_url or "https://example.com"
        return CrawlResult(
            url=base,
            pages=[base, urljoin(base, "/login"), urljoin(base, "/search")],
            forms=[
                {
                    "action": urljoin(base, "/login"),
                    "kind": "login",
                    "fields": ["text", "password"],
                },
                {
                    "action": urljoin(base, "/search"),
                    "kind": "search",
                    "fields": ["search"],
                },
            ],
            links=[urljoin(base, p) for p in ("/", "/products", "/cart", "/account")],
            inputs=[
                {"type": "text", "name": "username", "selector": "#username"},
                {"type": "password", "name": "password", "selector": "#password"},
            ],
        )
