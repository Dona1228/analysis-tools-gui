"""Unit tests for ConfigService across all 4 Counter config formats."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from app.paths import RepoPaths
from app.services.config_service import ConfigService, ConfigValidationError

CONFIG_FILES = (
    "RF/rf_fit_conf.txt",
    "RF/RF_PHC_param.txt",
    "T0/t0_fit_conf.txt",
    "TOF/tof_mip_fit_range.txt",
    "TOF/tof_stof_fit_range.txt",
    "TOF/tof_cstof_fit_range.txt",
)


def _make_temp_config_service(tmp_path: Path) -> tuple[ConfigService, RepoPaths]:
    real_paths = RepoPaths.from_repo_root(Path(__file__).resolve().parents[2])
    temp_repo = tmp_path / "repo"
    temp_paths = RepoPaths.from_repo_root(temp_repo)
    for rel in CONFIG_FILES:
        src = real_paths.config_template_dir / rel
        dst_tpl = temp_paths.config_template_dir / rel
        dst_tpl.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst_tpl)
    return ConfigService(temp_paths), temp_paths


@pytest.mark.parametrize("rel_path", CONFIG_FILES)
def test_load_template_fallback_and_roundtrip_save(tmp_path: Path, rel_path: str) -> None:
    svc, paths = _make_temp_config_service(tmp_path)

    loaded = svc.load_config(rel_path)
    assert loaded["using_template"] is True
    assert loaded["exists"] is False

    # First save creates local config (no backup needed)
    res1 = svc.save_structured(rel_path, loaded["structured"], base_raw_text=loaded["raw_text"])
    assert res1["ok"] is True
    assert res1["changed"] is True
    assert res1["backup_path"] == ""
    assert (paths.config_dir / rel_path).is_file()

    # Modify one field depending on config type and save again to trigger backup
    data = svc.load_config(rel_path)
    assert data["using_template"] is False
    structured = data["structured"]
    if structured["kind"] == "rf_fit_conf":
        structured["scalars"][0]["value"] = 3
    elif structured["kind"] == "rf_phc_param":
        structured["rows"][0]["nslice"] = 180
    elif structured["kind"] == "t0_fit_conf":
        structured["groups"][0]["items"][0]["value"] = 155
    elif structured["kind"] == "tof_mip_fit_range":
        structured["rows"].append({"seg": 4, "ud": 0, "fit_min": 650.0, "fit_max": 1950.0})
    elif structured["kind"] in ("tof_stof_fit_range", "tof_cstof_fit_range"):
        structured["rows"].append({"seg": 20, "flo": -2.0, "fhi": 1.0})

    res2 = svc.save_structured(rel_path, structured, base_raw_text=data["raw_text"])
    assert res2["ok"] is True
    assert res2["changed"] is True
    assert res2["backup_path"] != ""
    assert Path(res2["backup_path"]).is_file()

    reloaded = svc.load_config(rel_path)
    if structured["kind"] == "rf_fit_conf":
        assert reloaded["structured"]["scalars"][0]["value"] == 3
    elif structured["kind"] == "rf_phc_param":
        assert reloaded["structured"]["rows"][0]["nslice"] == 180
    elif structured["kind"] == "t0_fit_conf":
        assert reloaded["structured"]["groups"][0]["items"][0]["value"] == 155.0
    elif structured["kind"] == "tof_mip_fit_range":
        assert any(
            r["seg"] == 4 and r["ud"] == 0 and r["fit_min"] == 650.0
            for r in reloaded["structured"]["rows"]
        )
    elif structured["kind"] in ("tof_stof_fit_range", "tof_cstof_fit_range"):
        assert any(
            r["seg"] == 20 and r["flo"] == -2.0 and r["fhi"] == 1.0
            for r in reloaded["structured"]["rows"]
        )


def test_tof_stof_validation_rejects_bad_range(tmp_path: Path) -> None:
    svc, _ = _make_temp_config_service(tmp_path)
    data = svc.load_config("TOF/tof_stof_fit_range.txt")
    data["structured"]["rows"].append({"seg": 20, "flo": 2.0, "fhi": 1.0})
    with pytest.raises(ConfigValidationError, match="flo < fhi"):
        svc.save_structured("TOF/tof_stof_fit_range.txt", data["structured"])


def test_tof_mip_validation_rejects_bad_range(tmp_path: Path) -> None:
    svc, _ = _make_temp_config_service(tmp_path)
    data = svc.load_config("TOF/tof_mip_fit_range.txt")
    data["structured"]["rows"][0]["fit_min"] = 2000.0
    data["structured"]["rows"][0]["fit_max"] = 1000.0
    with pytest.raises(ConfigValidationError, match="fit_min"):
        svc.save_structured("TOF/tof_mip_fit_range.txt", data["structured"])


def test_t0_validation_rejects_inverted_pedestal_range(tmp_path: Path) -> None:
    svc, _ = _make_temp_config_service(tmp_path)
    data = svc.load_config("T0/t0_fit_conf.txt")
    # adc_ped_lo_up > adc_ped_hi_up
    data["structured"]["groups"][0]["items"][0]["value"] = 400
    data["structured"]["groups"][0]["items"][1]["value"] = 200
    with pytest.raises(ConfigValidationError, match="ADC pedestal Up"):
        svc.save_structured("T0/t0_fit_conf.txt", data["structured"])


def test_config_rejects_non_finite_and_invalid_ranges(tmp_path: Path) -> None:
    svc, _ = _make_temp_config_service(tmp_path)

    # NaN rejected
    rf = svc.load_config("RF/rf_fit_conf.txt")
    rf["structured"]["scalars"][1]["value"] = "nan"
    with pytest.raises(ConfigValidationError, match="non-finite"):
        svc.validate_structured("RF/rf_fit_conf.txt", rf["structured"])

    # Invalid mode name rejected
    rf_bad_mode = svc.load_config("RF/rf_fit_conf.txt")
    rf_bad_mode["structured"]["modes"][0]["mode"] = "bad mode"
    with pytest.raises(ConfigValidationError, match="invalid mode name"):
        svc.validate_structured("RF/rf_fit_conf.txt", rf_bad_mode["structured"])

    # TOF MIP fit_min == 0 rejected
    mip = svc.load_config("TOF/tof_mip_fit_range.txt")
    mip["structured"]["rows"][0]["fit_min"] = 0.0
    with pytest.raises(ConfigValidationError, match="0 < fit_min"):
        svc.validate_structured("TOF/tof_mip_fit_range.txt", mip["structured"])

    # T0 TDC range: partial setting rejected, negative lo < hi allowed
    t0 = svc.load_config("T0/t0_fit_conf.txt")
    tdc_items = {it["key"]: it for it in t0["structured"]["groups"][2]["items"]}
    tdc_items["tdc_fit_lo_up"]["value"] = 100
    with pytest.raises(ConfigValidationError, match="TDC fit range"):
        svc.validate_structured("T0/t0_fit_conf.txt", t0["structured"])
    tdc_items["tdc_fit_lo_up"]["value"] = -200
    tdc_items["tdc_fit_hi_up"]["value"] = -100
    tdc_items["tdc_fit_lo_dn"]["value"] = -250
    tdc_items["tdc_fit_hi_dn"]["value"] = -150
    svc.validate_structured("T0/t0_fit_conf.txt", t0["structured"])


def test_rf_fit_no_blank_line_and_rf_phc_footer_preserved(tmp_path: Path) -> None:
    svc, _ = _make_temp_config_service(tmp_path)
    rf = svc.load_config("RF/rf_fit_conf.txt")
    compact = (
        "mode bunch_interval\n"
        "A 23.6\n"
        "peak_rank 2\n"
        "bin_width_counts 10\n"
        "edge_margin_frac 0.1\n"
        "fit_half_win_frac 0.2\n"
        "plot_half_win_frac 0.3\n"
        "tdc_counts_per_ns 1000\n"
    )
    parsed = svc.parse_raw("RF/rf_fit_conf.txt", compact)
    assert len(parsed["modes"]) == 1
    assert parsed["scalars"][0]["value"] == 2
    serialized = svc.serialize_structured("RF/rf_fit_conf.txt", parsed, base_raw_text=compact)
    assert "peak_rank" in serialized

    phc = svc.load_config("RF/RF_PHC_param.txt")
    with_footer = phc["raw_text"].rstrip() + "\n\n# trailing note\nroot_file run07000_Hodoscope.root\n"
    parsed_phc = svc.parse_raw("RF/RF_PHC_param.txt", with_footer)
    ser_phc = svc.serialize_structured("RF/RF_PHC_param.txt", parsed_phc, base_raw_text=with_footer)
    assert "root_file run07000_Hodoscope.root" in ser_phc
    assert "# trailing note" in ser_phc

    bad_phc = phc["raw_text"].rstrip() + "\nX 1 2 3\n"
    with pytest.raises(ConfigValidationError, match="expected 10 columns"):
        svc.parse_raw("RF/RF_PHC_param.txt", bad_phc)
