"""Declarative workflow registry for Counter-series calibration (ver 2.0 flow sheet)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

RunArgMode = Literal["filename_run", "target_run"]


@dataclass(frozen=True)
class SubmitterOption:
    key: str
    label: str
    description: str
    map_detector: str
    map_param: str


@dataclass(frozen=True)
class ConfigSpec:
    config_id: str
    rel_path: str
    label: str
    description: str


COUNTER_SUBMITTER_OPTIONS: tuple[SubmitterOption, ...] = (
    SubmitterOption(
        key="Counter_hodo",
        label="Counter_hodo",
        description="Hodoscope (physics) + Hodoscope_pedrun (pedestal) using T0.HDPRM",
        map_detector="T0",
        map_param="HDPRM",
    ),
    SubmitterOption(
        key="RF_phc",
        label="RF_phc",
        description="Hodoscope (re-run after RF/T0 HDPRM) using RF.HDPHC",
        map_detector="RF",
        map_param="HDPHC",
    ),
    SubmitterOption(
        key="TOF_hodo_1run",
        label="TOF_hodo_1run",
        description="Hodoscope (1st input run) using TOF.HDPRM",
        map_detector="TOF",
        map_param="HDPRM",
    ),
    SubmitterOption(
        key="TOF_hyps_1run",
        label="TOF_hyps_1run",
        description="HypsTracking (1st input run) using TOF.HDPRM",
        map_detector="TOF",
        map_param="HDPRM",
    ),
    SubmitterOption(
        key="TOF_hyps_2run",
        label="TOF_hyps_2run",
        description="HypsTracking (input_runs range) using TOF.HDPRM",
        map_detector="TOF",
        map_param="HDPRM",
    ),
    SubmitterOption(
        key="TOF_phc",
        label="TOF_phc",
        description="HypsTracking (input_runs range) using TOF.HDPHC",
        map_detector="TOF",
        map_param="HDPHC",
    ),
)

CONFIG_SPECS: dict[str, ConfigSpec] = {
    "rf_fit_conf": ConfigSpec(
        config_id="rf_fit_conf",
        rel_path="RF/rf_fit_conf.txt",
        label="rf_fit_conf.txt",
        description="RF TDC peak fitting & bunch_interval per filling mode",
    ),
    "rf_phc_param": ConfigSpec(
        config_id="rf_phc_param",
        rel_path="RF/RF_PHC_param.txt",
        label="RF_PHC_param.txt",
        description="RF slewing (PHC) fit table per filling mode",
    ),
    "t0_fit_conf": ConfigSpec(
        config_id="t0_fit_conf",
        rel_path="T0/t0_fit_conf.txt",
        label="t0_fit_conf.txt",
        description="T0 ADC pedestal/MIP, TDC fit range, and fallback values",
    ),
    "tof_mip_fit_range": ConfigSpec(
        config_id="tof_mip_fit_range",
        rel_path="TOF/tof_mip_fit_range.txt",
        label="tof_mip_fit_range.txt",
        description="TOF per-segment/Up-Down MIP Landau fit range",
    ),
    "tof_stof_fit_range": ConfigSpec(
        config_id="tof_stof_fit_range",
        rel_path="TOF/tof_stof_fit_range.txt",
        label="tof_stof_fit_range.txt",
        description="TOF per-segment tTofCalc - stof fit range [ns]",
    ),
    "tof_cstof_fit_range": ConfigSpec(
        config_id="tof_cstof_fit_range",
        rel_path="TOF/tof_cstof_fit_range.txt",
        label="tof_cstof_fit_range.txt",
        description="TOF per-segment cstof - tTofCalc fit range [ns]",
    ),
}


@dataclass(frozen=True)
class WorkflowScriptSpec:
    script_id: str
    label: str
    script_rel: str
    run_arg_mode: RunArgMode


@dataclass(frozen=True)
class WorkflowWriterSpec:
    param_type: str
    detector: str
    label: str
    map_detector: str | None = None
    map_param: str | None = None


@dataclass(frozen=True)
class WorkflowItemSpec:
    item_id: str
    label: str
    map_detector: str
    map_param: str
    scripts: tuple[WorkflowScriptSpec, ...]
    plot_globs: tuple[str, ...]
    config_rel_path: str | None
    writers: tuple[WorkflowWriterSpec, ...]


@dataclass(frozen=True)
class WorkflowStepSpec:
    step_id: str
    order_label: str
    title: str
    submitter_key: str
    items: tuple[WorkflowItemSpec, ...]


@dataclass(frozen=True)
class WorkflowModeSpec:
    mode_id: str
    label: str
    step_ids: tuple[str, ...]


COUNTER_WORKFLOW_STEPS: dict[str, WorkflowStepSpec] = {
    "step_1": WorkflowStepSpec(
        step_id="step_1",
        order_label="①",
        title="Hodoscope (RF / TOF raw / T0 / TAG)",
        submitter_key="Counter_hodo",
        items=(
            WorkflowItemSpec(
                item_id="rf_hdprm",
                label="RF",
                map_detector="RF",
                map_param="HDPRM",
                scripts=(
                    WorkflowScriptSpec(
                        script_id="rf_01",
                        label="rf_01_rf_param.py",
                        script_rel="script/rf_01_rf_param.py",
                        run_arg_mode="filename_run",
                    ),
                ),
                plot_globs=("rf_full_run{dir_run:05d}.*",),
                config_rel_path="RF/rf_fit_conf.txt",
                writers=(
                    WorkflowWriterSpec(
                        param_type="HDPRM",
                        detector="RF",
                        label="HDPRM RF",
                    ),
                    WorkflowWriterSpec(
                        param_type="USER",
                        detector="RF",
                        label="USER RF",
                        map_detector="USER",
                        map_param="USER",
                    ),
                ),
            ),
            WorkflowItemSpec(
                item_id="tof_raw",
                label="TOF raw",
                map_detector="TOF",
                map_param="HDPRM",
                scripts=(
                    WorkflowScriptSpec(
                        script_id="tof_01",
                        label="tof_01_tdc_param.py",
                        script_rel="script/tof_01_tdc_param.py",
                        run_arg_mode="filename_run",
                    ),
                    WorkflowScriptSpec(
                        script_id="tof_02",
                        label="tof_02_adc_param.py",
                        script_rel="script/tof_02_adc_param.py",
                        run_arg_mode="filename_run",
                    ),
                ),
                plot_globs=(
                    "tof_ud_calib_*_run{dir_run:05d}.*",
                    "make_TOF_ADC_param_{dir_run:05d}.*",
                ),
                config_rel_path="TOF/tof_mip_fit_range.txt",
                writers=(
                    WorkflowWriterSpec(
                        param_type="HDPRM",
                        detector="TOF_raw",
                        label="HDPRM TOF_raw",
                    ),
                ),
            ),
            WorkflowItemSpec(
                item_id="t0_hdprm",
                label="T0",
                map_detector="T0",
                map_param="HDPRM",
                scripts=(
                    WorkflowScriptSpec(
                        script_id="t0_01",
                        label="t0_01_update_param.py",
                        script_rel="script/t0_01_update_param.py",
                        run_arg_mode="filename_run",
                    ),
                ),
                plot_globs=("update_T0_param_{dir_run:05d}.*",),
                config_rel_path="T0/t0_fit_conf.txt",
                writers=(
                    WorkflowWriterSpec(
                        param_type="HDPRM",
                        detector="T0",
                        label="HDPRM T0",
                    ),
                ),
            ),
            WorkflowItemSpec(
                item_id="tag_hdprm",
                label="TAG",
                map_detector="T0",
                map_param="HDPRM",
                scripts=(
                    WorkflowScriptSpec(
                        script_id="tag_pl_01",
                        label="tag_pl_01_hdprm_tdc.py",
                        script_rel="script/tag_pl_01_hdprm_tdc.py",
                        run_arg_mode="target_run",
                    ),
                    WorkflowScriptSpec(
                        script_id="tag_sf_01",
                        label="tag_sf_01_hdprm_tdc.py",
                        script_rel="script/tag_sf_01_hdprm_tdc.py",
                        run_arg_mode="target_run",
                    ),
                ),
                plot_globs=(
                    "run{dir_run:05d}_TAG_PL_HDPRM_TDC.*",
                    "run{dir_run:05d}_TAG_SF_HDPRM_TDC.*",
                ),
                config_rel_path=None,
                writers=(
                    WorkflowWriterSpec(
                        param_type="HDPRM",
                        detector="TAG_PL",
                        label="HDPRM TAG_PL",
                    ),
                    WorkflowWriterSpec(
                        param_type="HDPRM",
                        detector="TAG_SF",
                        label="HDPRM TAG_SF",
                    ),
                ),
            ),
        ),
    ),
    "step_2": WorkflowStepSpec(
        step_id="step_2",
        order_label="②",
        title="RF PHC",
        submitter_key="RF_phc",
        items=(
            WorkflowItemSpec(
                item_id="rf_phc",
                label="RF PHC",
                map_detector="RF",
                map_param="HDPHC",
                scripts=(
                    WorkflowScriptSpec(
                        script_id="rf_02",
                        label="rf_02_rf_phc_param.py",
                        script_rel="script/rf_02_rf_phc_param.py",
                        run_arg_mode="filename_run",
                    ),
                ),
                plot_globs=(
                    "rf_phc_run{dir_run:05d}.*",
                    "rf_phc_run{dir_run:05d}_p*.png",
                ),
                config_rel_path="RF/RF_PHC_param.txt",
                writers=(
                    WorkflowWriterSpec(
                        param_type="HDPHC",
                        detector="RF_PHC",
                        label="HDPHC RF_PHC",
                    ),
                ),
            ),
        ),
    ),
    "step_3": WorkflowStepSpec(
        step_id="step_3",
        order_label="③",
        title="TOF ttof-stof",
        submitter_key="TOF_hyps_2run",
        items=(
            WorkflowItemSpec(
                item_id="tof_col",
                label="TOF ttof-stof",
                map_detector="TOF",
                map_param="HDPRM",
                scripts=(
                    WorkflowScriptSpec(
                        script_id="tof_03",
                        label="tof_03_ttof_stof_param.py",
                        script_rel="script/tof_03_ttof_stof_param.py",
                        run_arg_mode="filename_run",
                    ),
                ),
                plot_globs=(
                    "tof_fit_stof_run{dir_run:05d}.*",
                    "tof_abs_fit_stof_run{dir_run:05d}.*",
                ),
                config_rel_path="TOF/tof_stof_fit_range.txt",
                writers=(
                    WorkflowWriterSpec(
                        param_type="HDPRM",
                        detector="TOF_col",
                        label="HDPRM TOF_col",
                    ),
                ),
            ),
        ),
    ),
    "step_4": WorkflowStepSpec(
        step_id="step_4",
        order_label="④",
        title="TOF PHC",
        submitter_key="TOF_phc",
        items=(
            WorkflowItemSpec(
                item_id="tof_phc",
                label="TOF PHC",
                map_detector="TOF",
                map_param="HDPHC",
                scripts=(
                    WorkflowScriptSpec(
                        script_id="tof_04",
                        label="tof_04_phc_param.py",
                        script_rel="script/tof_04_phc_param.py",
                        run_arg_mode="target_run",
                    ),
                ),
                plot_globs=("update_PHC_TOF_{dir_run:05d}.*",),
                config_rel_path=None,
                writers=(
                    WorkflowWriterSpec(
                        param_type="HDPHC",
                        detector="TOF_PHC",
                        label="HDPHC TOF_PHC",
                    ),
                ),
            ),
        ),
    ),
    "step_5": WorkflowStepSpec(
        step_id="step_5",
        order_label="⑤",
        title="TOF ttof-cstof",
        submitter_key="TOF_hyps_2run",
        items=(
            WorkflowItemSpec(
                item_id="tof_phc_col",
                label="TOF ttof-cstof",
                map_detector="TOF",
                map_param="HDPHC",
                scripts=(
                    WorkflowScriptSpec(
                        script_id="tof_05",
                        label="tof_05_ttof_cstof_param.py",
                        script_rel="script/tof_05_ttof_cstof_param.py",
                        run_arg_mode="target_run",
                    ),
                ),
                plot_globs=(
                    "tof_fit_cstof_run{dir_run:05d}.*",
                    "tof_abs_fit_cstof_run{dir_run:05d}.*",
                ),
                config_rel_path="TOF/tof_cstof_fit_range.txt",
                writers=(
                    WorkflowWriterSpec(
                        param_type="HDPHC",
                        detector="TOF_PHC_col",
                        label="HDPHC TOF_PHC_col",
                    ),
                ),
            ),
        ),
    ),
}

COUNTER_WORKFLOW_MODES: tuple[WorkflowModeSpec, ...] = (
    WorkflowModeSpec(
        mode_id="mode_switch",
        label="モード切り替えの時",
        step_ids=("step_1", "step_2", "step_3", "step_4", "step_5"),
    ),
    WorkflowModeSpec(
        mode_id="rf_phc_update",
        label="変則パターン（要確認）",
        step_ids=("step_2", "step_3", "step_4", "step_5"),
    ),
    WorkflowModeSpec(
        mode_id="every_10_runs",
        label="10runに1回param",
        step_ids=("step_3",),
    ),
    WorkflowModeSpec(
        mode_id="every_100_runs",
        label="100runに1回param",
        step_ids=("step_3", "step_4", "step_5"),
    ),
)

WORKFLOW_MODES_BY_ID: dict[str, WorkflowModeSpec] = {
    m.mode_id: m for m in COUNTER_WORKFLOW_MODES
}

WORKFLOW_SCRIPTS_BY_ID: dict[str, WorkflowScriptSpec] = {
    script.script_id: script
    for step in COUNTER_WORKFLOW_STEPS.values()
    for item in step.items
    for script in item.scripts
}

COUNTER_WRITER_ALLOWLIST: frozenset[tuple[str, str]] = frozenset(
    (writer.param_type, writer.detector)
    for step in COUNTER_WORKFLOW_STEPS.values()
    for item in step.items
    for writer in item.writers
)
