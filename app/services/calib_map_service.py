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
          1. RF.toml FILLING / HDPRM filename_run -> mode_switch (モード切り替え)
          2. RF.toml HDPHC only filename_run -> rf_phc_update (RF PHC更新（要確認）)
          3. TOF.toml HDPHC filename_run -> every_100_runs (100 runに1回)
          4. TOF.toml HDPRM filename_run -> every_10_runs (10 runに1回)
          5. Otherwise -> invalid run number warning
        """
        run_int = int(target_run)
        rf_map = self._crm.load_map("RF", map_dir=self.paths.map_dir)
        tof_map = self._crm.load_map("TOF", map_dir=self.paths.map_dir)

        rf_hdprm_runs = {
            entry.filename_run
            for table in ("FILLING", "HDPRM")
            for entry in rf_map.get(table, [])
        }
        rf_hdphc_runs = {entry.filename_run for entry in rf_map.get("HDPHC", [])}
        tof_hdphc_runs = {entry.filename_run for entry in tof_map.get("HDPHC", [])}
        tof_hdprm_runs = {entry.filename_run for entry in tof_map.get("HDPRM", [])}

        all_valid_runs = sorted(
            rf_hdprm_runs | rf_hdphc_runs | tof_hdphc_runs | tof_hdprm_runs
        )
        prev_valid_run = max((r for r in all_valid_runs if r < run_int), default=None)
        next_valid_run = min((r for r in all_valid_runs if r > run_int), default=None)

        if run_int in rf_hdprm_runs:
            return {
                "valid": True,
                "mode": "mode_switch",
                "mode_label": "モード切り替え",
                "step_ids": ("step_1", "step_2", "step_3", "step_4", "step_5"),
                "reason": f"run {run_int} は RF.toml (FILLING/HDPRM) の filename_run に一致",
                "warnings": [],
                "error": "",
                "suggestions": [],
                "prev_valid_run": prev_valid_run,
                "next_valid_run": next_valid_run,
            }
        if run_int in rf_hdphc_runs:
            rf_hdprm_entry = self.find_entry("RF", "HDPRM", run_int)
            rf_hdprm_fn = (
                f"run {rf_hdprm_entry['filename_run']}"
                if rf_hdprm_entry["found"]
                else "未登録"
            )
            if run_int in tof_hdphc_runs:
                step_ids: tuple[str, ...] = ("step_2", "step_3", "step_4", "step_5")
                warning = (
                    f"run {run_int} は通常の手順表（モード切り替え / 100 runに1回 / 10 runに1回）に当てはまらない変則パターンです。"
                    f"RF のモード切り替えはありません（{rf_hdprm_fn} から継続）が、"
                    "RF の PHC と TOF（100 runに1回）のパラメータが切り替わっています。"
                    "① を除いた ②〜⑤ を表示しているため、解析内容に問題ないか確認してから実行してください。"
                )
            elif run_int in tof_hdprm_runs:
                step_ids = ("step_2", "step_3")
                warning = (
                    f"run {run_int} は通常の手順表（モード切り替え / 100 runに1回 / 10 runに1回）に当てはまらない変則パターンです。"
                    f"RF のモード切り替えはありません（{rf_hdprm_fn} から継続）が、"
                    "RF の PHC と TOF（10 runに1回）のパラメータが切り替わっています。"
                    "① を除いた ②・③ を表示しているため、解析内容に問題ないか確認してから実行してください。"
                )
            else:
                step_ids = ("step_2",)
                warning = (
                    f"run {run_int} は通常の手順表（モード切り替え / 100 runに1回 / 10 runに1回）に当てはまらない変則パターンです。"
                    f"RF のモード切り替えはありません（{rf_hdprm_fn} から継続）が、"
                    "RF の PHC パラメータのみ切り替わっています。"
                    "② のみ表示しているため、解析内容に問題ないか確認してから実行してください。"
                )
            return {
                "valid": True,
                "mode": "rf_phc_update",
                "mode_label": "変則パターン（要確認）",
                "step_ids": step_ids,
                "reason": f"run {run_int} は RF.toml (HDPHC) の filename_run に一致（FILLING/HDPRM には未登録）",
                "warnings": [warning],
                "error": "",
                "suggestions": [],
                "prev_valid_run": prev_valid_run,
                "next_valid_run": next_valid_run,
            }
        if run_int in tof_hdphc_runs:
            return {
                "valid": True,
                "mode": "every_100_runs",
                "mode_label": "100 runに1回",
                "step_ids": ("step_3", "step_4", "step_5"),
                "reason": f"run {run_int} は TOF.toml (HDPHC) の filename_run に一致",
                "warnings": [],
                "error": "",
                "suggestions": [],
                "prev_valid_run": prev_valid_run,
                "next_valid_run": next_valid_run,
            }
        if run_int in tof_hdprm_runs:
            return {
                "valid": True,
                "mode": "every_10_runs",
                "mode_label": "10 runに1回",
                "step_ids": ("step_3",),
                "reason": f"run {run_int} は TOF.toml (HDPRM) の filename_run に一致",
                "warnings": [],
                "error": "",
                "suggestions": [],
                "prev_valid_run": prev_valid_run,
                "next_valid_run": next_valid_run,
            }

        suggestions: list[dict[str, Any]] = []
        seen_runs: set[int] = set()
        for det, param in (
            ("RF", "HDPRM"),
            ("RF", "HDPHC"),
            ("TOF", "HDPHC"),
            ("TOF", "HDPRM"),
        ):
            info = self.find_entry(det, param, run_int)
            if not info["found"]:
                continue
            cand = int(info["filename_run"])
            if cand in seen_runs:
                continue
            seen_runs.add(cand)
            if cand in rf_hdprm_runs:
                cand_label = f"{cand} (モード切り替え)"
            elif cand in rf_hdphc_runs:
                cand_label = f"{cand} (変則パターン（要確認）)"
            elif cand in tof_hdphc_runs:
                cand_label = f"{cand} (100 runに1回)"
            else:
                cand_label = f"{cand} (10 runに1回)"
            suggestions.append({"run": cand, "label": cand_label})

        return {
            "valid": False,
            "mode": None,
            "mode_label": "無効な run 番号",
            "step_ids": (),
            "reason": "",
            "warnings": [],
            "error": (
                f"run {run_int} は RF.toml / TOF.toml (HDPHC, HDPRM) の "
                "filename_run に含まれていません。"
            ),
            "suggestions": suggestions,
            "prev_valid_run": prev_valid_run,
            "next_valid_run": next_valid_run,
        }

    def resolve_script_output_dirs(self, script_id: str, run_arg: int) -> list[Path]:
        """Return output directories expected to already exist before running script_id.

        tag_pl_01 / tag_sf_01 call check_directory() themselves, so [] is returned for them.
        """
        if script_id in ("tag_pl_01", "tag_sf_01"):
            return []

        run_int = int(run_arg)
        dirs: list[Path] = []
        if script_id in ("tof_04", "tof_05"):
            entry = self.find_entry("TOF", "HDPHC", run_int)
            if entry["found"]:
                fn_run = int(entry["filename_run"])
                in_first = (
                    int(entry["input_first"])
                    if entry.get("input_first") is not None
                    else fn_run
                )
                dirs = [
                    self.paths.output_txt_dir / f"run{fn_run:05d}",
                    self.paths.output_pdf_dir / f"run{in_first:05d}",
                ]
            else:
                dirs = [
                    self.paths.output_txt_dir / f"run{run_int:05d}",
                    self.paths.output_pdf_dir / f"run{run_int:05d}",
                ]
        elif script_id == "tof_03":
            pdf_run = run_int
            entry = self.find_entry("TOF", "HDPRM", run_int)
            if (
                entry["found"]
                and entry.get("input_first") is not None
                and entry.get("input_last") is not None
            ):
                try:
                    prod_runs = self._crm.return_production_run(
                        int(entry["input_first"]), int(entry["input_last"])
                    )
                    if prod_runs:
                        pdf_run = int(prod_runs[0])
                except Exception:
                    pass
            dirs = [
                self.paths.output_txt_dir / f"run{run_int:05d}",
                self.paths.output_pdf_dir / f"run{pdf_run:05d}",
            ]
        else:
            dirs = [
                self.paths.output_txt_dir / f"run{run_int:05d}",
                self.paths.output_pdf_dir / f"run{run_int:05d}",
            ]

        unique_dirs: list[Path] = []
        for path in dirs:
            if path not in unique_dirs:
                unique_dirs.append(path)
        return unique_dirs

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
                    "warnings": [],
                    "error": detection["error"],
                    "suggestions": detection["suggestions"],
                    "prev_valid_run": detection["prev_valid_run"],
                    "next_valid_run": detection["next_valid_run"],
                    "steps": [],
                    "all_plots": [],
                }
            mode_spec = WORKFLOW_MODES_BY_ID[detection["mode"]]
            step_ids = detection.get("step_ids") or mode_spec.step_ids
        else:
            mode_spec = WORKFLOW_MODES_BY_ID.get(mode) or COUNTER_WORKFLOW_MODES[0]
            step_ids = mode_spec.step_ids

        evaluated_steps: list[dict[str, Any]] = []
        all_plots: list[dict[str, Any]] = []
        seen_all_plots: set[str] = set()

        for step_id in step_ids:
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
                if (
                    entry.get("input_first") is not None
                    and entry.get("input_last") is not None
                ):
                    try:
                        prod_runs = self._crm.return_production_run(
                            int(entry["input_first"]), int(entry["input_last"])
                        )[:2]
                        for pr in prod_runs:
                            pr_int = int(pr)
                            if pr_int not in search_runs:
                                search_runs.append(pr_int)
                    except Exception:
                        pass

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
                    w_input_run: int | None = None
                    if (
                        w.param_type == "USER"
                        and w.detector == "RF"
                        and w_map_ok
                        and map_found
                        and w_run != fn_run
                    ):
                        w_input_run = fn_run
                        cmd_str = (
                            f"./param_writer.sh {w_run} {w.param_type} "
                            f"{w.detector} {fn_run}"
                        )
                    else:
                        cmd_str = f"./param_writer.sh {w_run} {w.param_type} {w.detector}"
                    writers_out.append(
                        {
                            "param_type": w.param_type,
                            "detector": w.detector,
                            "label": w.label,
                            "run_number": w_run,
                            "input_run": w_input_run,
                            "map_found": w_map_ok,
                            "run_mismatch": bool(w_map_ok and w_run != run_int),
                            "command": cmd_str,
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
                        "run_mismatch": bool(map_found and fn_run != run_int),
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
            "warnings": list(detection.get("warnings", [])) if mode is None else [],
            "error": "",
            "suggestions": [],
            "prev_valid_run": detection["prev_valid_run"],
            "next_valid_run": detection["next_valid_run"],
            "steps": evaluated_steps,
            "all_plots": all_plots,
        }
