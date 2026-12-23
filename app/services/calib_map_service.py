"""Calibration run map resolution, mode auto-detection, and Counter workflow evaluation."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from app.paths import RepoPaths, ensure_script_import_path
from app.workflow_registry import (
    COUNTER_WORKFLOW_MODES,
    COUNTER_WORKFLOW_STEPS,
    WORKFLOW_MODES_BY_ID,
)


def _format_file_info(path: Path, label: str, kind: str) -> dict[str, Any]:
    try:
        st = path.stat()
        exists = path.is_file()
        size = st.st_size if exists else 0
        mtime = (
            datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
            if exists
            else ""
        )
    except OSError:
        exists = False
        size = 0
        mtime = ""
    return {
        "label": label,
        "kind": kind,
        "name": path.name,
        "path": str(path),
        "exists": exists,
        "size": size,
        "mtime": mtime,
    }


class CalibMapService:
    """Thin wrapper over script/module/calib_run_map.py."""

    def __init__(self, paths: RepoPaths) -> None:
        self.paths = paths
        ensure_script_import_path(paths.script_dir)
        from module import calib_run_map  # type: ignore[import-not-found]

        self._crm = calib_run_map

    def _entry_to_dict(self, entry: Any, target_run: int | None = None) -> dict[str, Any]:
        return {
            "valid_from": entry.valid_from,
            "valid_to": entry.valid_to,
            "is_open_ended": bool(entry.is_open_ended),
            "valid_label": (
                f"[{entry.valid_from}, -1]"
                if entry.is_open_ended
                else f"[{entry.valid_from}, {entry.valid_to}]"
            ),
            "filename_run": entry.filename_run,
            "input_first": entry.input_first,
            "input_last": entry.input_last,
            "input_runs": list(entry.input_runs),
            "input_label": (
                f"[{entry.input_first}, {entry.input_last}]"
                if entry.input_first is not None
                else "-"
            ),
            "pedestal_run": entry.pedestal_run,
            "pattern": entry.pattern,
            "hyps_run": entry.hyps_run,
            "covers_target": bool(target_run is not None and entry.covers(target_run)),
        }

    def find_entry(self, detector: str, param: str, target_run: int) -> dict[str, Any]:
        """Resolve one (detector, param) entry for target_run without raising."""
        try:
            entry = self._crm.find_entry(
                detector, param, int(target_run), map_dir=self.paths.map_dir
            )
            data = self._entry_to_dict(entry, target_run=target_run)
            return {
                "key": f"{detector}.{param}",
                "detector": detector,
                "param": param,
                "found": True,
                "error": "",
                **data,
            }
        except self._crm.CalibRunMapError as exc:
            return {
                "key": f"{detector}.{param}",
                "detector": detector,
                "param": param,
                "found": False,
                "error": str(exc),
                "valid_from": None,
                "valid_to": None,
                "is_open_ended": False,
                "valid_label": "-",
                "filename_run": None,
                "input_first": None,
                "input_last": None,
                "input_runs": [],
                "input_label": "-",
                "pedestal_run": None,
                "pattern": None,
                "hyps_run": None,
                "covers_target": False,
            }

    def detect_workflow_mode(self, target_run: int) -> dict[str, Any]:
        """Auto-detect Counter workflow mode from filename_run in RF.toml / TOF.toml.

        Priority:
          1. RF.toml filename_run -> mode_switch (モード切り替えの時)
          2. TOF.toml HDPHC filename_run -> every_100_runs (100runに1回param)
          3. TOF.toml HDPRM filename_run -> every_10_runs (10runに1回param)
          4. Otherwise -> invalid run number warning
        """
        run_int = int(target_run)
        rf_map = self._crm.load_map("RF", map_dir=self.paths.map_dir)
        tof_map = self._crm.load_map("TOF", map_dir=self.paths.map_dir)

        rf_filename_runs = {
            entry.filename_run
            for entries in rf_map.values()
            for entry in entries
        }
        tof_hdphc_runs = {entry.filename_run for entry in tof_map.get("HDPHC", [])}
        tof_hdprm_runs = {entry.filename_run for entry in tof_map.get("HDPRM", [])}

        all_valid_runs = sorted(rf_filename_runs | tof_hdphc_runs | tof_hdprm_runs)
        prev_valid_run = max((r for r in all_valid_runs if r < run_int), default=None)
        next_valid_run = min((r for r in all_valid_runs if r > run_int), default=None)

        if run_int in rf_filename_runs:
            return {
                "valid": True,
                "mode": "mode_switch",
                "mode_label": "モード切り替えの時",
                "reason": f"run {run_int} は RF.toml の filename_run に一致",
                "error": "",
                "suggestions": [],
                "prev_valid_run": prev_valid_run,
                "next_valid_run": next_valid_run,
            }
        if run_int in tof_hdphc_runs:
            return {
                "valid": True,
                "mode": "every_100_runs",
                "mode_label": "100runに1回param",
                "reason": f"run {run_int} は TOF.toml (HDPHC) の filename_run に一致",
                "error": "",
                "suggestions": [],
                "prev_valid_run": prev_valid_run,
                "next_valid_run": next_valid_run,
            }
        if run_int in tof_hdprm_runs:
            return {
                "valid": True,
                "mode": "every_10_runs",
                "mode_label": "10runに1回param",
                "reason": f"run {run_int} は TOF.toml (HDPRM) の filename_run に一致",
                "error": "",
                "suggestions": [],
                "prev_valid_run": prev_valid_run,
                "next_valid_run": next_valid_run,
            }

        suggestions: list[dict[str, Any]] = []
        seen_runs: set[int] = set()
        for det, param in (("RF", "HDPRM"), ("TOF", "HDPHC"), ("TOF", "HDPRM")):
            info = self.find_entry(det, param, run_int)
            if not info["found"]:
                continue
            cand = int(info["filename_run"])
            if cand in seen_runs:
                continue
            seen_runs.add(cand)
            if cand in rf_filename_runs:
                cand_label = f"{cand} (モード切り替えの時)"
            elif cand in tof_hdphc_runs:
                cand_label = f"{cand} (100runに1回param)"
            else:
                cand_label = f"{cand} (10runに1回param)"
            suggestions.append({"run": cand, "label": cand_label})

        return {
            "valid": False,
            "mode": None,
            "mode_label": "無効な run 番号",
            "reason": "",
            "error": (
                f"run {run_int} は RF.toml / TOF.toml (HDPHC, HDPRM) の "
                "filename_run に含まれていません。"
            ),
            "suggestions": suggestions,
            "prev_valid_run": prev_valid_run,
            "next_valid_run": next_valid_run,
        }

    def evaluate_counter_workflow(
        self, target_run: int, mode: str | None = None
    ) -> dict[str, Any]:
        """Evaluate the unified Counter calibration workflow (ver 2.0 sheet)."""
        run_int = int(target_run)
        detection = self.detect_workflow_mode(run_int)

        if mode is None:
            if not detection["valid"]:
                return {
                    "target_run": run_int,
                    "valid": False,
                    "mode": None,
                    "mode_label": detection["mode_label"],
                    "reason": "",
                    "error": detection["error"],
                    "suggestions": detection["suggestions"],
                    "prev_valid_run": detection["prev_valid_run"],
                    "next_valid_run": detection["next_valid_run"],
                    "steps": [],
                    "all_plots": [],
                }
            mode_spec = WORKFLOW_MODES_BY_ID[detection["mode"]]
        else:
            mode_spec = WORKFLOW_MODES_BY_ID.get(mode) or COUNTER_WORKFLOW_MODES[0]

        evaluated_steps: list[dict[str, Any]] = []
        all_plots: list[dict[str, Any]] = []
        seen_all_plots: set[str] = set()

        for step_id in mode_spec.step_ids:
            step_spec = COUNTER_WORKFLOW_STEPS[step_id]
            items_out: list[dict[str, Any]] = []

            for item_spec in step_spec.items:
                entry = self.find_entry(
                    item_spec.map_detector, item_spec.map_param, run_int
                )
                map_found = bool(entry["found"])
                fn_run = int(entry["filename_run"]) if map_found else run_int

                scripts_out = []
                for sc in item_spec.scripts:
                    s_arg = fn_run if sc.run_arg_mode == "filename_run" else run_int
                    script_name = Path(sc.script_rel).name
                    scripts_out.append(
                        {
                            "script_id": sc.script_id,
                            "label": sc.label,
                            "script_rel": sc.script_rel,
                            "run_arg": s_arg,
                            "command": f"./{script_name} {s_arg}",
                        }
                    )

                search_runs = [fn_run]
                if entry.get("input_first") is not None:
                    first_in = int(entry["input_first"])
                    if first_in not in search_runs:
                        search_runs.append(first_in)

                plots: list[dict[str, Any]] = []
                seen_item_plots: set[Path] = set()
                for s_run in search_runs:
                    out_pdf_dir = self.paths.output_pdf_dir / f"run{s_run:05d}"
                    if not out_pdf_dir.is_dir():
                        continue
                    for pattern_tpl in item_spec.plot_globs:
                        pattern = pattern_tpl.format(dir_run=s_run)
                        for match in out_pdf_dir.glob(pattern):
                            if (
                                match.is_file()
                                and match.suffix.lower() in (".pdf", ".png", ".jpg", ".jpeg")
                                and match not in seen_item_plots
                            ):
                                seen_item_plots.add(match)
                                p_info = _format_file_info(match, match.name, "plot")
                                plots.append(p_info)
                                if p_info["path"] not in seen_all_plots:
                                    seen_all_plots.add(p_info["path"])
                                    all_plots.append(p_info)
                plots.sort(key=lambda p: p["mtime"], reverse=True)

                writers_out = []
                for w in item_spec.writers:
                    w_run = fn_run
                    w_map_ok = map_found
                    if w.map_detector and w.map_param:
                        w_entry = self.find_entry(w.map_detector, w.map_param, run_int)
                        w_map_ok = bool(w_entry["found"])
                        if w_map_ok:
                            w_run = int(w_entry["filename_run"])
                    writers_out.append(
                        {
                            "param_type": w.param_type,
                            "detector": w.detector,
                            "label": w.label,
                            "run_number": w_run,
                            "map_found": w_map_ok,
                            "command": f"./param_writer.sh {w_run} {w.param_type} {w.detector}",
                        }
                    )

                items_out.append(
                    {
                        "item_id": item_spec.item_id,
                        "label": item_spec.label,
                        "map_key": f"{item_spec.map_detector}.{item_spec.map_param}",
                        "map_found": map_found,
                        "map_error": entry["error"],
                        "filename_run": fn_run,
                        "scripts": scripts_out,
                        "plots": plots,
                        "config_rel_path": item_spec.config_rel_path,
                        "writers": writers_out,
                    }
                )

            evaluated_steps.append(
                {
                    "step_id": step_spec.step_id,
                    "order_label": step_spec.order_label,
                    "title": step_spec.title,
                    "submitter_key": step_spec.submitter_key,
                    "submitter_command": f"./Submitter.py {run_int} {step_spec.submitter_key}",
                    "items": items_out,
                }
            )

        all_plots.sort(key=lambda p: p["mtime"], reverse=True)
        return {
            "target_run": run_int,
            "valid": True,
            "mode": mode_spec.mode_id,
            "mode_label": mode_spec.label,
            "reason": detection["reason"] if mode is None else "",
            "error": "",
            "suggestions": [],
            "prev_valid_run": detection["prev_valid_run"],
            "next_valid_run": detection["next_valid_run"],
            "steps": evaluated_steps,
            "all_plots": all_plots,
        }
