"""Read-only diff preview and allowlisted command builder for script/param_writer.py."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from app.paths import RepoPaths, ensure_script_import_path
from app.workflow_registry import COUNTER_WRITER_ALLOWLIST


class ParamWriterService:
    """Safely previews and constructs Counter param_writer.py invocations."""

    def __init__(self, paths: RepoPaths) -> None:
        self.paths = paths
        ensure_script_import_path(paths.script_dir)
        from module import calib_run_map  # type: ignore[import-not-found]
        import param_writer  # type: ignore[import-not-found]

        self._crm = calib_run_map
        self._pw = param_writer

    def _check_allowed(self, param_type: str, detector: str) -> None:
        if (param_type, detector) not in COUNTER_WRITER_ALLOWLIST:
            raise ValueError(
                f"Unsupported or disallowed param_writer target: {param_type} {detector}"
            )

    def build_command(self, run_number: int, param_type: str, detector: str) -> list[str]:
        run_int = int(run_number)
        if run_int <= 0:
            raise ValueError(f"Invalid run number: {run_int}")
        self._check_allowed(param_type, detector)
        script = self.paths.script_dir / "param_writer.py"
        if not script.is_file():
            raise FileNotFoundError(f"param_writer.py not found: {script}")
        return [sys.executable, str(script), str(run_int), param_type, detector]

    def preview_write(
        self, run_number: int, param_type: str, detector: str, max_diff_lines: int = 40
    ) -> dict[str, Any]:
        """Compute exact source/target files and line replacements without modifying anything."""
        run_int = int(run_number)
        command = f"./script/param_writer.sh {run_int} {param_type} {detector}"
        try:
            self._check_allowed(param_type, detector)
            if run_int <= 0:
                raise ValueError(f"Invalid run number: {run_int}")
        except ValueError as exc:
            return {
                "ok": False,
                "can_execute": False,
                "command": command,
                "run_number": run_int,
                "param_type": param_type,
                "detector": detector,
                "source_files": [],
                "target_file": "",
                "target_exists": False,
                "n_replaced": 0,
                "n_unmatched": 0,
                "diff_lines": [],
                "warnings": [],
                "error": str(exc),
            }

        detectors = self._pw.SOURCES.get(param_type, {})
        raw_entry = detectors.get(detector)
        defaults = self._pw.TYPE_DEFAULTS.get(param_type)
        if raw_entry is None or defaults is None:
            return {
                "ok": False,
                "can_execute": False,
                "command": command,
                "run_number": run_int,
                "param_type": param_type,
                "detector": detector,
                "source_files": [],
                "target_file": "",
                "target_exists": False,
                "n_replaced": 0,
                "n_unmatched": 0,
                "diff_lines": [],
                "warnings": [],
                "error": f"{param_type}/{detector} is not defined in script/param_writer.py",
            }

        source = {
            "dir": self._pw.DEFAULT_DIR,
            "target": None,
            "key": None,
            **defaults,
            **raw_entry,
        }
        toml_detector = source["toml"]
        dir_template = source["dir"]
        filenames = source["files"]
        key_func = self._pw.KEY_FUNCS.get(source["key"])

        try:
            entry = self._crm.find_entry(
                toml_detector, param_type, run_int, map_dir=self.paths.map_dir
            )
        except self._crm.CalibRunMapError as exc:
            return {
                "ok": False,
                "can_execute": False,
                "command": command,
                "run_number": run_int,
                "param_type": param_type,
                "detector": detector,
                "source_files": [],
                "target_file": "",
                "target_exists": False,
                "n_replaced": 0,
                "n_unmatched": 0,
                "diff_lines": [],
                "warnings": [],
                "error": str(exc),
            }

        input_run = entry.input_first if entry.input_runs else entry.filename_run
        source_run = entry.filename_run if toml_detector == "CATCH" else input_run
        src_dir = self.paths.repo_root / dir_template.format(run=source_run)

        warnings: list[str] = []
        source_files: list[dict[str, Any]] = []
        merged_lines: dict[Any, str] = {}

        for tpl in filenames:
            src_path = src_dir / tpl.format(run=source_run)
            exists = src_path.is_file()
            source_files.append(
                {"name": src_path.name, "path": str(src_path), "exists": exists}
            )
            if not exists:
                warnings.append(f"ソースファイルが見つかりません: {src_path.name}")
                continue
            if source["method"] == "merge" and key_func is not None:
                try:
                    for raw_line in src_path.read_text(encoding="utf-8", errors="replace").splitlines():
                        key = key_func(raw_line)
                        if key is None:
                            continue
                        merged_lines[key] = "\t".join(raw_line.split("#", 1)[0].split())
                except OSError as exc:
                    warnings.append(f"読み込み失敗: {src_path.name} ({exc})")

        target_name = source["target"] or self._crm.param_filename(param_type, run_int)
        target_name = target_name.format(run=run_int)
        target_path = self.paths.param_dir / param_type / target_name
        target_exists = target_path.is_file()

        diff_lines: list[str] = []
        n_replaced = 0
        n_unmatched = 0

        if not target_exists:
            warnings.append(f"書き込み先が存在しません: {target_path}")
        elif source["method"] == "merge" and key_func is not None and merged_lines:
            remaining = dict(merged_lines)
            try:
                for raw_line in target_path.read_text(encoding="utf-8", errors="replace").splitlines():
                    key = key_func(raw_line)
                    if key is not None and key in remaining:
                        new_line = remaining.pop(key)
                        n_replaced += 1
                        if len(diff_lines) < max_diff_lines:
                            diff_lines.append(f"- {raw_line.rstrip()}")
                            diff_lines.append(f"+ {new_line}")
                n_unmatched = len(remaining)
                if n_unmatched:
                    warnings.append(
                        f"対象ファイルに一致行がないキーが {n_unmatched} 件あります（書き込まれません）"
                    )
            except OSError as exc:
                warnings.append(f"対象ファイル読み込み失敗: {exc}")

        any_source_ok = any(sf["exists"] for sf in source_files)
        can_execute = target_exists and any_source_ok and (
            source["method"] == "cp" or bool(merged_lines)
        )
        error = ""
        if not any_source_ok:
            error = "入力となる出力テキストファイルが見つかりません。先にスクリプトを実行してください。"
        elif not target_exists:
            error = f"書き込み先の param ファイルが存在しません: {target_name}"
        elif source["method"] == "merge" and not merged_lines:
            error = "ソースファイルに有効なパラメータ行がありません。"

        return {
            "ok": True,
            "can_execute": can_execute,
            "command": command,
            "run_number": run_int,
            "param_type": param_type,
            "detector": detector,
            "source_files": source_files,
            "target_file": str(target_path),
            "target_exists": target_exists,
            "n_replaced": n_replaced,
            "n_unmatched": n_unmatched,
            "diff_lines": diff_lines,
            "warnings": warnings,
            "error": error,
        }
