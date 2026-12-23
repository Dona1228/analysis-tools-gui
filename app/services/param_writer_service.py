"""Allowlisted command builder for script/param_writer.py."""

from __future__ import annotations

import sys

from app.paths import RepoPaths
from app.workflow_registry import COUNTER_WRITER_ALLOWLIST


class ParamWriterService:
    """Validates allowlisted Counter targets and constructs param_writer.py invocations."""

    def __init__(self, paths: RepoPaths) -> None:
        self.paths = paths

    def _check_allowed(self, param_type: str, detector: str) -> None:
        if (param_type, detector) not in COUNTER_WRITER_ALLOWLIST:
            raise ValueError(
                f"Unsupported or disallowed param_writer target: {param_type} {detector}"
            )

    def build_command(
        self,
        run_number: int,
        param_type: str,
        detector: str,
        input_run: int | None = None,
    ) -> list[str]:
        run_int = int(run_number)
        if run_int <= 0:
            raise ValueError(f"Invalid run number: {run_int}")
        self._check_allowed(param_type, detector)
        script = self.paths.script_dir / "param_writer.py"
        if not script.is_file():
            raise FileNotFoundError(f"param_writer.py not found: {script}")
        cmd = [sys.executable, str(script), str(run_int), param_type, detector]
        if input_run is not None:
            in_int = int(input_run)
            if in_int <= 0:
                raise ValueError(f"Invalid input_run: {in_int}")
            cmd.append(str(in_int))
        return cmd
