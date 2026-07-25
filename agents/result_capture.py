"""Agent 4 - Result Capture.

Separation of concerns: execution *does*, capture *records*. Persists the
execution results (including step details, errors and screenshot paths) to a
JSON log, one file per role/environment. No LLM.
"""

from __future__ import annotations

import json
import os
from typing import List, Optional

from utils.schemas import ExecutionResult, to_dict


class ResultCaptureAgent:
    def __init__(self, log_dir: str = "outputs/logs") -> None:
        self.log_dir = log_dir
        os.makedirs(self.log_dir, exist_ok=True)

    def capture(
        self, results: List[ExecutionResult], role: Optional[str] = None
    ) -> str:
        safe_role = (role or "default").replace("/", "_").replace(" ", "_")
        path = os.path.join(self.log_dir, f"execution_log_{safe_role}.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(to_dict(results), fh, indent=2)
        return path
