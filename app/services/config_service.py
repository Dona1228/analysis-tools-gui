"""Structured parser, validator, serializer, and atomic backup writer for Counter configs."""

from __future__ import annotations

import math
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from app.paths import RepoPaths
from app.workflow_registry import CONFIG_SPECS

RF_FIT_SCALAR_KEYS: tuple[tuple[str, str, str], ...] = (
    ("peak_rank", "int", "Which TDC peak from the right edge to use (1 = rightmost)"),
    ("bin_width_counts", "float", "Histogram bin width [TDC counts]"),
    ("edge_margin_frac", "float", "Right-edge exclusion margin [bunch spacing]"),
    ("fit_half_win_frac", "float", "Gaussian fit half-window [bunch spacing]"),
    ("plot_half_win_frac", "float", "Left-pad display half-window [bunch spacing]"),
    ("tdc_counts_per_ns", "float", "TDC resolution [counts/ns]"),
)

RF_PHC_COLUMNS: tuple[str, ...] = (
    "mode",
    "bunch_interval",
    "de_lo",
    "de_hi",
    "nslice",
    "de_hist_max",
    "rf_ny",
    "rf_period",
    "rf_ylo",
    "rf_yhi",
)

T0_GROUPS: tuple[tuple[str, tuple[tuple[str, str, str], ...]], ...] = (
    (
        "ADC Pedestal [ADC counts]",
        (
            ("adc_ped_lo_up", "float", "Up lower"),
            ("adc_ped_hi_up", "float", "Up upper"),
            ("adc_ped_lo_dn", "float", "Down lower"),
            ("adc_ped_hi_dn", "float", "Down upper"),
        ),
    ),
    (
        "ADC MIP [ADC counts]",
        (
            ("adc_mip_lo_up", "float", "Up lower"),
            ("adc_mip_hi_up", "float", "Up upper"),
            ("adc_mip_lo_dn", "float", "Down lower"),
            ("adc_mip_hi_dn", "float", "Down upper"),
        ),
    ),
    (
        "TDC (0 = auto peak find)",
        (
            ("tdc_fit_lo_up", "float", "Up lower"),
            ("tdc_fit_hi_up", "float", "Up upper"),
            ("tdc_fit_lo_dn", "float", "Down lower"),
            ("tdc_fit_hi_dn", "float", "Down upper"),
            ("tdc_nsigma", "float", "Auto fit n-sigma"),
        ),
    ),
    (
        "Fallback values (used only if fit fails)",
        (
            ("tmpl_adc_ped_up", "float", "ADC pedestal Up"),
            ("tmpl_adc_ped_dn", "float", "ADC pedestal Down"),
            ("tmpl_adc_mip_up", "float", "ADC MIP Up"),
            ("tmpl_adc_mip_dn", "float", "ADC MIP Down"),
            ("tmpl_tdc_up", "float", "TDC peak Up"),
            ("tmpl_tdc_dn", "float", "TDC peak Down"),
        ),
    ),
)

_T0_KEY_TYPES: dict[str, str] = {
    key: dtype for _, entries in T0_GROUPS for key, dtype, _ in entries
}
_RF_FIT_KEY_TYPES: dict[str, str] = {
    key: dtype for key, dtype, _ in RF_FIT_SCALAR_KEYS
}
_RF_PHC_INT_COLS = {"nslice", "rf_ny"}

_CONFIG_KIND_BY_REL: dict[str, str] = {
    spec.rel_path: spec.config_id for spec in CONFIG_SPECS.values()
}

_TOF_TIME_LIMITS: dict[str, tuple[float, float]] = {
    "tof_stof_fit_range": (-5.0, 25.0),
    "tof_cstof_fit_range": (-5.0, 15.0),
}
_MODE_NAME_RE = re.compile(r"^[A-Za-z0-9_-]+$")


class ConfigValidationError(ValueError):
    """Raised when config content fails structural or numeric validation."""


def _validate_mode_name(raw: Any, label: str = "mode") -> str:
    mode = str(raw if raw is not None else "").strip()
    if not mode:
        raise ConfigValidationError(f"{label}: mode name must not be empty.")
    if mode == "mode" or not _MODE_NAME_RE.match(mode):
        raise ConfigValidationError(
            f"{label}: invalid mode name {mode!r} (use A-Z, a-z, 0-9, '_', '-')"
        )
    return mode


def _split_comment(line: str) -> tuple[str, str]:
    if "#" in line:
        idx = line.index("#")
        return line[:idx], line[idx:]
    return line, ""


def _parse_number(raw: Any, key: str, as_int: bool = False) -> int | float:
    if isinstance(raw, bool):
        raise ConfigValidationError(f"{key}: expected number, got boolean")
    try:
        val = float(str(raw).strip())
    except (ValueError, TypeError) as exc:
        raise ConfigValidationError(f"{key}: invalid number {raw!r}") from exc
    if not math.isfinite(val):
        raise ConfigValidationError(f"{key}: non-finite number {raw!r}")
    if as_int:
        if not val.is_integer():
            raise ConfigValidationError(f"{key}: expected integer, got {raw!r}")
        return int(val)
    return val


def _format_num(val: int | float, as_int: bool = False) -> str:
    if as_int:
        return str(int(round(float(val))))
    fval = float(val)
    if fval.is_integer() and abs(fval) < 1e9:
        return str(int(fval))
    return f"{fval:g}"


def _format_float_fixed(val: int | float) -> str:
    fval = float(val)
    return f"{fval:.1f}" if fval.is_integer() else f"{fval:g}"


class ConfigService:
    """Read, parse, validate, back up, and atomically save Counter config files."""

    def __init__(self, paths: RepoPaths) -> None:
        self.paths = paths

    def config_kind(self, rel_path: str) -> str:
        kind = _CONFIG_KIND_BY_REL.get(rel_path)
        if kind is None:
            raise ConfigValidationError(f"Unsupported config file: {rel_path}")
        return kind

    def _target_path(self, rel_path: str) -> Path:
        return self.paths.config_dir / rel_path

    def _template_path(self, rel_path: str) -> Path:
        return self.paths.config_template_dir / rel_path

    def load_config(self, rel_path: str) -> dict[str, Any]:
        kind = self.config_kind(rel_path)
        target = self._target_path(rel_path)
        template = self._template_path(rel_path)
        using_template = False

        if target.is_file():
            raw_text = target.read_text(encoding="utf-8")
        elif template.is_file():
            raw_text = template.read_text(encoding="utf-8")
            using_template = True
        else:
            raise FileNotFoundError(
                f"Neither config nor template exists for {rel_path}: {target}"
            )

        structured = self.parse_raw(rel_path, raw_text)
        return {
            "rel_path": rel_path,
            "kind": kind,
            "path": str(target),
            "template_path": str(template),
            "exists": target.is_file(),
            "using_template": using_template,
            "raw_text": raw_text,
            "structured": structured,
        }

    def load_template(self, rel_path: str) -> dict[str, Any]:
        kind = self.config_kind(rel_path)
        template = self._template_path(rel_path)
        if not template.is_file():
            raise FileNotFoundError(f"Template not found: {template}")
        raw_text = template.read_text(encoding="utf-8")
        return {
            "rel_path": rel_path,
            "kind": kind,
            "path": str(self._target_path(rel_path)),
            "template_path": str(template),
            "exists": self._target_path(rel_path).is_file(),
            "using_template": True,
            "raw_text": raw_text,
            "structured": self.parse_raw(rel_path, raw_text),
        }

    def parse_raw(self, rel_path: str, raw_text: str) -> dict[str, Any]:
        kind = self.config_kind(rel_path)
        if kind == "rf_fit_conf":
            return self._parse_rf_fit_conf(raw_text)
        if kind == "rf_phc_param":
            return self._parse_rf_phc_param(raw_text)
        if kind == "t0_fit_conf":
            return self._parse_t0_fit_conf(raw_text)
        if kind == "tof_mip_fit_range":
            return self._parse_tof_mip_fit_range(raw_text)
        if kind in _TOF_TIME_LIMITS:
            return self._parse_tof_time_fit_range(kind, raw_text)
        raise ConfigValidationError(f"Unhandled config kind: {kind}")

    def _parse_rf_fit_conf(self, raw_text: str) -> dict[str, Any]:
        modes: list[dict[str, Any]] = []
        scalars: dict[str, dict[str, Any]] = {}
        in_mode_table = False

        for lineno, line in enumerate(raw_text.splitlines(), start=1):
            code, comment = _split_comment(line)
            parts = code.split()
            if not parts:
                in_mode_table = False
                continue
            if parts[0] == "mode":
                in_mode_table = True
                continue
            if in_mode_table and parts[0] in _RF_FIT_KEY_TYPES:
                in_mode_table = False
            if in_mode_table:
                if len(parts) != 2:
                    raise ConfigValidationError(
                        f"Line {lineno}: expected 'mode bunch_interval', got {code.strip()!r}"
                    )
                mode_name = _validate_mode_name(parts[0], f"line {lineno} mode")
                val = float(_parse_number(parts[1], f"{mode_name}.bunch_interval"))
                modes.append({"mode": mode_name, "bunch_interval": val})
                continue
            if len(parts) != 2 or parts[0] not in _RF_FIT_KEY_TYPES:
                raise ConfigValidationError(
                    f"Line {lineno}: unexpected entry {code.strip()!r}"
                )
            key = parts[0]
            as_int = _RF_FIT_KEY_TYPES[key] == "int"
            val = _parse_number(parts[1], f"line {lineno} {key}", as_int=as_int)
            scalars[key] = {
                "value": val,
                "comment": comment.strip(),
            }

        missing = [k for k in _RF_FIT_KEY_TYPES if k not in scalars]
        if missing:
            raise ConfigValidationError(
                f"Missing required key(s) in rf_fit_conf.txt: {', '.join(missing)}"
            )

        scalar_list = []
        for key, dtype, desc in RF_FIT_SCALAR_KEYS:
            entry = scalars[key]
            scalar_list.append(
                {
                    "key": key,
                    "type": dtype,
                    "description": desc,
                    "value": entry["value"],
                }
            )
        return {"kind": "rf_fit_conf", "modes": modes, "scalars": scalar_list}

    def _parse_rf_phc_param(self, raw_text: str) -> dict[str, Any]:
        rows: list[dict[str, Any]] = []
        in_table = False
        for lineno, line in enumerate(raw_text.splitlines(), start=1):
            code, _ = _split_comment(line)
            parts = code.split()
            if not parts:
                in_table = False
                continue
            if parts[0] == "mode":
                in_table = True
                continue
            if in_table:
                if parts[0] == "root_file" and len(parts) == 2:
                    in_table = False
                    continue
                if len(parts) != len(RF_PHC_COLUMNS):
                    raise ConfigValidationError(
                        f"Line {lineno}: expected {len(RF_PHC_COLUMNS)} columns in RF PHC table, got {len(parts)} ({code.strip()!r})"
                    )
                mode_name = _validate_mode_name(parts[0], f"line {lineno} mode")
                row: dict[str, Any] = {"mode": mode_name}
                for col, token in zip(RF_PHC_COLUMNS[1:], parts[1:]):
                    row[col] = _parse_number(
                        token, f"{mode_name}.{col}", as_int=col in _RF_PHC_INT_COLS
                    )
                rows.append(row)
                continue
            if parts[0] == "root_file" and len(parts) == 2:
                continue
            raise ConfigValidationError(
                f"Line {lineno}: unexpected entry {code.strip()!r}"
            )
        return {
            "kind": "rf_phc_param",
            "columns": list(RF_PHC_COLUMNS),
            "rows": rows,
        }

    def _parse_t0_fit_conf(self, raw_text: str) -> dict[str, Any]:
        values: dict[str, float] = {}
        for lineno, line in enumerate(raw_text.splitlines(), start=1):
            code, _ = _split_comment(line)
            parts = code.split()
            if not parts:
                continue
            if len(parts) != 2 or parts[0] not in _T0_KEY_TYPES:
                raise ConfigValidationError(
                    f"Line {lineno}: unexpected entry {code.strip()!r}"
                )
            values[parts[0]] = float(_parse_number(parts[1], f"line {lineno} {parts[0]}"))

        missing = [k for k in _T0_KEY_TYPES if k not in values]
        if missing:
            raise ConfigValidationError(
                f"Missing required key(s) in t0_fit_conf.txt: {', '.join(missing)}"
            )

        groups = []
        for group_name, entries in T0_GROUPS:
            items = []
            for key, dtype, desc in entries:
                items.append(
                    {
                        "key": key,
                        "type": dtype,
                        "description": desc,
                        "value": values[key],
                    }
                )
            groups.append({"name": group_name, "items": items})
        return {"kind": "t0_fit_conf", "groups": groups}

    def _parse_tof_mip_fit_range(self, raw_text: str) -> dict[str, Any]:
        rows: list[dict[str, Any]] = []
        for lineno, line in enumerate(raw_text.splitlines(), start=1):
            code, _ = _split_comment(line)
            parts = code.split()
            if not parts:
                continue
            if len(parts) != 4:
                raise ConfigValidationError(
                    f"Line {lineno}: expected 'seg ud fit_min fit_max', got {code.strip()!r}"
                )
            seg = _parse_number(parts[0], f"line {lineno} seg", as_int=True)
            ud = _parse_number(parts[1], f"line {lineno} ud", as_int=True)
            fit_min = float(_parse_number(parts[2], f"line {lineno} fit_min"))
            fit_max = float(_parse_number(parts[3], f"line {lineno} fit_max"))
            rows.append(
                {"seg": int(seg), "ud": int(ud), "fit_min": fit_min, "fit_max": fit_max}
            )
        return {"kind": "tof_mip_fit_range", "rows": rows}

    def _parse_tof_time_fit_range(self, kind: str, raw_text: str) -> dict[str, Any]:
        hist_lo, hist_hi = _TOF_TIME_LIMITS[kind]
        rows: list[dict[str, Any]] = []
        for lineno, line in enumerate(raw_text.splitlines(), start=1):
            code, _ = _split_comment(line)
            parts = code.split()
            if not parts:
                continue
            if len(parts) != 3:
                raise ConfigValidationError(
                    f"Line {lineno}: expected 'seg flo fhi', got {code.strip()!r}"
                )
            seg = _parse_number(parts[0], f"line {lineno} seg", as_int=True)
            flo = float(_parse_number(parts[1], f"line {lineno} flo"))
            fhi = float(_parse_number(parts[2], f"line {lineno} fhi"))
            rows.append({"seg": int(seg), "flo": flo, "fhi": fhi})
        return {"kind": kind, "hist_lo": hist_lo, "hist_hi": hist_hi, "rows": rows}

    def validate_structured(self, rel_path: str, structured: dict[str, Any]) -> None:
        kind = self.config_kind(rel_path)
        if kind == "rf_fit_conf":
            modes = structured.get("modes", [])
            if not modes:
                raise ConfigValidationError("At least one filling mode row is required.")
            seen: set[str] = set()
            for row in modes:
                mode = _validate_mode_name(row.get("mode"))
                if mode in seen:
                    raise ConfigValidationError(f"Duplicate mode: {mode}")
                seen.add(mode)
                bi = float(_parse_number(row.get("bunch_interval"), f"{mode}.bunch_interval"))
                if bi <= 0:
                    raise ConfigValidationError(f"{mode}.bunch_interval must be > 0")
            for item in structured.get("scalars", []):
                key = str(item["key"])
                as_int = _RF_FIT_KEY_TYPES.get(key) == "int"
                val = _parse_number(item["value"], key, as_int=as_int)
                if key == "peak_rank" and int(val) < 1:
                    raise ConfigValidationError("peak_rank must be >= 1")
                if key in ("bin_width_counts", "tdc_counts_per_ns") and float(val) <= 0:
                    raise ConfigValidationError(f"{key} must be > 0")
            return

        if kind == "rf_phc_param":
            rows = structured.get("rows", [])
            if not rows:
                raise ConfigValidationError("At least one RF PHC mode row is required.")
            seen = set()
            for row in rows:
                mode = _validate_mode_name(row.get("mode"))
                if mode in seen:
                    raise ConfigValidationError(f"Duplicate mode: {mode}")
                seen.add(mode)
                for col in RF_PHC_COLUMNS[1:]:
                    _parse_number(
                        row.get(col), f"{mode}.{col}", as_int=col in _RF_PHC_INT_COLS
                    )
                if float(row["bunch_interval"]) <= 0:
                    raise ConfigValidationError(f"{mode}.bunch_interval must be > 0")
                if float(row["de_lo"]) >= float(row["de_hi"]):
                    raise ConfigValidationError(f"{mode}: de_lo must be < de_hi")
                if float(row["rf_ylo"]) >= float(row["rf_yhi"]):
                    raise ConfigValidationError(f"{mode}: rf_ylo must be < rf_yhi")
                if int(float(row["nslice"])) <= 0 or int(float(row["rf_ny"])) <= 0:
                    raise ConfigValidationError(f"{mode}: nslice and rf_ny must be > 0")
            return

        if kind == "t0_fit_conf":
            vals: dict[str, float] = {}
            for group in structured.get("groups", []):
                for item in group.get("items", []):
                    key = str(item["key"])
                    vals[key] = float(_parse_number(item["value"], key))
            for pair_name, lo_k, hi_k in (
                ("ADC pedestal Up", "adc_ped_lo_up", "adc_ped_hi_up"),
                ("ADC pedestal Down", "adc_ped_lo_dn", "adc_ped_hi_dn"),
                ("ADC MIP Up", "adc_mip_lo_up", "adc_mip_hi_up"),
                ("ADC MIP Down", "adc_mip_lo_dn", "adc_mip_hi_dn"),
            ):
                if lo_k in vals and hi_k in vals and vals[lo_k] >= vals[hi_k]:
                    raise ConfigValidationError(f"{pair_name}: lower must be < upper")
            if "tdc_nsigma" in vals and vals["tdc_nsigma"] <= 0:
                raise ConfigValidationError("tdc_nsigma must be > 0")
            tdc_keys = ("tdc_fit_lo_up", "tdc_fit_hi_up", "tdc_fit_lo_dn", "tdc_fit_hi_dn")
            if all(k in vals for k in tdc_keys):
                all_zero = all(vals[k] == 0.0 for k in tdc_keys)
                both_valid = (
                    vals["tdc_fit_lo_up"] < vals["tdc_fit_hi_up"]
                    and vals["tdc_fit_lo_dn"] < vals["tdc_fit_hi_dn"]
                )
                if not (all_zero or both_valid):
                    raise ConfigValidationError(
                        "TDC fit range: set all 4 values to 0 (auto peak-find) "
                        "or satisfy lo < hi on both Up and Down sides"
                    )
            return

        if kind == "tof_mip_fit_range":
            seen_pairs: set[tuple[int, int]] = set()
            for idx, row in enumerate(structured.get("rows", []), start=1):
                seg = int(_parse_number(row.get("seg"), f"row {idx} seg", as_int=True))
                ud = int(_parse_number(row.get("ud"), f"row {idx} ud", as_int=True))
                fit_min = float(_parse_number(row.get("fit_min"), f"row {idx} fit_min"))
                fit_max = float(_parse_number(row.get("fit_max"), f"row {idx} fit_max"))
                if not (0 <= seg <= 47):
                    raise ConfigValidationError(f"row {idx}: seg {seg} must be in 0..47")
                if ud not in (0, 1):
                    raise ConfigValidationError(f"row {idx}: ud {ud} must be 0 or 1")
                if fit_min <= 0 or fit_min >= fit_max:
                    raise ConfigValidationError(
                        f"row {idx} (seg={seg}, ud={ud}): require 0 < fit_min ({fit_min}) < fit_max ({fit_max})"
                    )
                if (seg, ud) in seen_pairs:
                    raise ConfigValidationError(
                        f"row {idx}: duplicate (seg={seg}, ud={ud})"
                    )
                seen_pairs.add((seg, ud))
            return

        if kind in _TOF_TIME_LIMITS:
            hist_lo, hist_hi = _TOF_TIME_LIMITS[kind]
            seen_segs: set[int] = set()
            for idx, row in enumerate(structured.get("rows", []), start=1):
                seg = int(_parse_number(row.get("seg"), f"row {idx} seg", as_int=True))
                flo = float(_parse_number(row.get("flo"), f"row {idx} flo"))
                fhi = float(_parse_number(row.get("fhi"), f"row {idx} fhi"))
                if not (0 <= seg <= 47):
                    raise ConfigValidationError(f"row {idx}: seg {seg} must be in 0..47")
                if seg in seen_segs:
                    raise ConfigValidationError(f"row {idx}: duplicate seg {seg}")
                if flo < hist_lo or fhi > hist_hi:
                    raise ConfigValidationError(
                        f"row {idx} (seg={seg}): range [{flo}, {fhi}] must be within [{hist_lo}, {hist_hi}]"
                    )
                if not (flo < fhi) or (fhi - flo) < 0.1:
                    raise ConfigValidationError(
                        f"row {idx} (seg={seg}): require flo < fhi and width >= 0.1 ns"
                    )
                seen_segs.add(seg)
            return

    def serialize_structured(
        self, rel_path: str, structured: dict[str, Any], base_raw_text: str | None = None
    ) -> str:
        """Serialize structured data back into config text, preserving header/comments."""
        self.validate_structured(rel_path, structured)
        kind = self.config_kind(rel_path)

        if base_raw_text is None:
            try:
                base_raw_text = self.load_config(rel_path)["raw_text"]
            except FileNotFoundError:
                base_raw_text = ""

        if kind == "rf_fit_conf":
            return self._serialize_rf_fit_conf(structured, base_raw_text)
        if kind == "rf_phc_param":
            return self._serialize_rf_phc_param(structured, base_raw_text)
        if kind == "t0_fit_conf":
            return self._serialize_t0_fit_conf(structured, base_raw_text)
        if kind == "tof_mip_fit_range":
            return self._serialize_tof_mip_fit_range(structured, base_raw_text)
        if kind in _TOF_TIME_LIMITS:
            return self._serialize_tof_time_fit_range(structured, base_raw_text)
        raise ConfigValidationError(f"Unhandled config kind: {kind}")

    def _serialize_rf_fit_conf(self, structured: dict[str, Any], base_text: str) -> str:
        scalar_map = {
            item["key"]: _parse_number(
                item["value"], item["key"], as_int=_RF_FIT_KEY_TYPES[item["key"]] == "int"
            )
            for item in structured.get("scalars", [])
        }
        mode_lines = [
            f"{str(r['mode']).strip():<5} {_format_num(float(r['bunch_interval']))}"
            for r in structured.get("modes", [])
        ]

        out: list[str] = []
        in_mode_table = False
        modes_written = False
        written_keys: set[str] = set()

        for line in base_text.splitlines():
            code, comment = _split_comment(line)
            parts = code.split()
            if parts and parts[0] == "mode":
                out.append(line)
                out.extend(mode_lines)
                in_mode_table = True
                modes_written = True
                continue
            if in_mode_table:
                if not parts:
                    in_mode_table = False
                    out.append(line)
                    continue
                if parts[0] in scalar_map:
                    in_mode_table = False
                elif len(parts) == 2:
                    continue
                else:
                    in_mode_table = False
            if parts and parts[0] in scalar_map:
                key = parts[0]
                as_int = _RF_FIT_KEY_TYPES[key] == "int"
                val_str = _format_num(scalar_map[key], as_int=as_int)
                suffix = f"  {comment}" if comment else ""
                out.append(f"{key:<19} {val_str:<18}{suffix}".rstrip())
                written_keys.add(key)
                continue
            out.append(line)

        if not modes_written:
            out.append("mode  bunch_interval")
            out.extend(mode_lines)
            out.append("")
        for key, dtype, _ in RF_FIT_SCALAR_KEYS:
            if key in scalar_map and key not in written_keys:
                out.append(f"{key:<19} {_format_num(scalar_map[key], as_int=dtype == 'int')}")
        return "\n".join(out) + "\n"

    def _serialize_rf_phc_param(self, structured: dict[str, Any], base_text: str) -> str:
        header_lines: list[str] = []
        footer_lines: list[str] = []
        state = "before"  # before | in_table | after
        for line in base_text.splitlines():
            code, _ = _split_comment(line)
            parts = code.split()
            if state == "before":
                if parts and parts[0] == "mode":
                    state = "in_table"
                    continue
                header_lines.append(line)
            elif state == "in_table":
                if not parts or (parts[0] == "root_file" and len(parts) == 2):
                    state = "after"
                    footer_lines.append(line)
                elif len(parts) == len(RF_PHC_COLUMNS):
                    continue
                else:
                    state = "after"
                    footer_lines.append(line)
            else:
                footer_lines.append(line)

        widths = (6, 16, 7, 7, 8, 13, 7, 11, 8, 8)
        header_row = "".join(f"{col:<{w}}" for col, w in zip(RF_PHC_COLUMNS, widths)).rstrip()
        data_lines: list[str] = []
        for row in structured.get("rows", []):
            cells = [str(row["mode"]).strip()]
            for col in RF_PHC_COLUMNS[1:]:
                val = _parse_number(row[col], col, as_int=col in _RF_PHC_INT_COLS)
                cells.append(_format_num(val, as_int=col in _RF_PHC_INT_COLS))
            data_lines.append("".join(f"{c:<{w}}" for c, w in zip(cells, widths)).rstrip())

        lines = header_lines + [header_row] + data_lines + footer_lines
        return "\n".join(lines) + "\n"

    def _serialize_t0_fit_conf(self, structured: dict[str, Any], base_text: str) -> str:
        values: dict[str, float] = {}
        for group in structured.get("groups", []):
            for item in group.get("items", []):
                values[str(item["key"])] = float(_parse_number(item["value"], item["key"]))

        out: list[str] = []
        written: set[str] = set()
        for line in base_text.splitlines():
            code, comment = _split_comment(line)
            parts = code.split()
            if parts and parts[0] in values:
                key = parts[0]
                val_str = _format_num(values[key])
                suffix = f"   {comment}" if comment else ""
                out.append(f"{key:<15} {val_str}{suffix}".rstrip())
                written.add(key)
            else:
                out.append(line)

        for key, val in values.items():
            if key not in written:
                out.append(f"{key:<15} {_format_num(val)}")
        return "\n".join(out) + "\n"

    def _serialize_tof_mip_fit_range(self, structured: dict[str, Any], base_text: str) -> str:
        header_lines: list[str] = []
        for line in base_text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                header_lines.append(line)
            else:
                break
        if not header_lines:
            header_lines = [
                "# Format: seg  ud(0=Up,1=Down)  fit_min  fit_max",
                "",
            ]
        data_lines = [
            f"{int(r['seg'])} {int(r['ud'])} {_format_float_fixed(r['fit_min'])} {_format_float_fixed(r['fit_max'])}"
            for r in structured.get("rows", [])
        ]
        return "\n".join(header_lines + data_lines) + "\n"

    def _serialize_tof_time_fit_range(self, structured: dict[str, Any], base_text: str) -> str:
        header_lines: list[str] = []
        for line in base_text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                header_lines.append(line)
            else:
                break
        if not header_lines:
            header_lines = ["# segment (0-47)  flo[ns]  fhi[ns]"]
        data_lines = [
            f"{int(r['seg'])}  {_format_float_fixed(r['flo'])}  {_format_float_fixed(r['fhi'])}"
            for r in structured.get("rows", [])
        ]
        return "\n".join(header_lines + data_lines) + "\n"

    def _create_backup(self, rel_path: str, target: Path) -> Path:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = self.paths.config_backup_dir / f"{rel_path}.bak.{timestamp}"
        suffix = 1
        while backup_path.exists():
            backup_path = (
                self.paths.config_backup_dir / f"{rel_path}.bak.{timestamp}_{suffix}"
            )
            suffix += 1
        backup_path.parent.mkdir(parents=True, exist_ok=True)
        backup_path.write_bytes(target.read_bytes())
        return backup_path

    def save_raw(self, rel_path: str, raw_text: str) -> dict[str, Any]:
        # Validate syntax and semantics before writing anything.
        structured = self.parse_raw(rel_path, raw_text)
        self.validate_structured(rel_path, structured)

        normalized = raw_text if raw_text.endswith("\n") else raw_text + "\n"
        target = self._target_path(rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)

        backup_path: Path | None = None
        if target.is_file():
            old_text = target.read_text(encoding="utf-8")
            if old_text == normalized:
                return {
                    "ok": True,
                    "changed": False,
                    "path": str(target),
                    "backup_path": "",
                    "raw_text": normalized,
                    "structured": structured,
                }
            backup_path = self._create_backup(rel_path, target)

        tmp_path = target.with_name(f".{target.name}.gui_tmp.{os.getpid()}")
        try:
            tmp_path.write_text(normalized, encoding="utf-8")
            os.replace(tmp_path, target)
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

        return {
            "ok": True,
            "changed": True,
            "path": str(target),
            "backup_path": str(backup_path) if backup_path else "",
            "raw_text": normalized,
            "structured": structured,
        }

    def save_structured(
        self, rel_path: str, structured: dict[str, Any], base_raw_text: str | None = None
    ) -> dict[str, Any]:
        raw_text = self.serialize_structured(rel_path, structured, base_raw_text=base_raw_text)
        return self.save_raw(rel_path, raw_text)
