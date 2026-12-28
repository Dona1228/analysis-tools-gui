"""Repository path helpers and safe import helper for script modules."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class RepoPaths:
    """Centralized path layout for analysis-tools and its GUI."""

    repo_root: Path
    gui_root: Path | None = None

    @classmethod
    def from_repo_root(
        cls,
        repo_root: Path | str | None = None,
        gui_dir: Path | str | None = None,
    ) -> "RepoPaths":
        if repo_root is None:
            root = Path(__file__).resolve().parents[2]
        else:
            root = Path(repo_root).expanduser().resolve()

        if gui_dir is not None:
            resolved_gui: Path | None = Path(gui_dir).expanduser().resolve()
        elif repo_root is None:
            resolved_gui = Path(__file__).resolve().parents[1]
        else:
            resolved_gui = None

        return cls(repo_root=root, gui_root=resolved_gui)

    @property
    def gui_dir(self) -> Path:
        if self.gui_root is not None:
            return self.gui_root
        return self.repo_root / "gui"

    @property
    def script_dir(self) -> Path:
        return self.repo_root / "script"

    @property
    def map_dir(self) -> Path:
        return self.repo_root / "calib-run-map"

    @property
    def config_dir(self) -> Path:
        return self.repo_root / "param-maker" / "config"

    @property
    def config_template_dir(self) -> Path:
        return self.config_dir / "template"

    @property
    def config_backup_dir(self) -> Path:
        return self.config_dir / "backup"

    @property
    def output_txt_dir(self) -> Path:
        return self.repo_root / "output" / "txt"

    @property
    def output_pdf_dir(self) -> Path:
        return self.repo_root / "output" / "pdf"

    @property
    def param_dir(self) -> Path:
        return self.repo_root / "param"

    @property
    def hyps_analyzer_dir(self) -> Path:
        return self.repo_root / "hyps-analyzer"

    @property
    def runmanager_stat_dir(self) -> Path:
        return self.hyps_analyzer_dir / "runmanager" / "stat"

    @property
    def cache_dir(self) -> Path:
        return self.gui_dir / ".cache"

    @property
    def tmp_dir(self) -> Path:
        return self.cache_dir / "tmp"


def ensure_script_import_path(script_dir: Path) -> None:
    """Prepend script_dir to sys.path so module.calib_run_map can be imported."""
    script_str = str(script_dir.resolve())
    if script_str not in sys.path:
        sys.path.insert(0, script_str)
