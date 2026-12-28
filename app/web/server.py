"""Zero-dependency loopback-only HTTP server and JSON API for Counter calibration GUI."""

from __future__ import annotations

import argparse
import errno
import hmac
import json
import mimetypes
import os
import secrets
import sys
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from app.paths import RepoPaths
from app.services.calib_map_service import CalibMapService
from app.services.config_service import ConfigService, ConfigValidationError
from app.services.job_monitor_service import JobMonitorService
from app.services.param_writer_service import ParamWriterService
from app.services.submitter_job_service import SubmitterJobService
from app.services.web_runner_service import WebRunnerService
from app.workflow_registry import (
    COUNTER_SUBMITTER_OPTIONS,
    WORKFLOW_SCRIPTS_BY_ID,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
ALLOWED_BIND_HOSTS = {"127.0.0.1", "localhost"}
ALLOWED_CLIENT_HOSTS = {"127.0.0.1", "localhost", "::1"}
SUBMITTER_KEY_SET = {opt.key for opt in COUNTER_SUBMITTER_OPTIONS}
DEFAULT_PORT_BASE = 18000
DEFAULT_PORT_SPAN = 10000
PORT_FALLBACK_ATTEMPTS = 20

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".txt": "text/plain; charset=utf-8",
    ".svg": "image/svg+xml",
}


def validate_loopback_host(host: str) -> str:
    """Reject any non-loopback address to comply with KEKCC security guidelines."""
    normalized = str(host).strip().lower()
    if normalized not in ALLOWED_BIND_HOSTS:
        raise ValueError(
            f"Refusing to bind non-loopback host {host!r}. "
            "KEKCC rules require 127.0.0.1 (access via ssh -L or VS Code port forwarding)."
        )
    return "127.0.0.1"


def _resolve_confined(path_str: str, allowed_roots: tuple[Path, ...]) -> Path:
    """Resolve path_str and verify it resides under one of allowed_roots."""
    candidate = Path(path_str).expanduser().resolve()
    for root in allowed_roots:
        resolved_root = root.resolve()
        if candidate.is_relative_to(resolved_root):
            return candidate
    raise PermissionError(f"Path is outside allowed directories: {path_str}")


def _guess_content_type(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in CONTENT_TYPES:
        return CONTENT_TYPES[ext]
    if ext == "":
        return "text/plain; charset=utf-8"
    guessed, _ = mimetypes.guess_type(str(path))
    return guessed or "application/octet-stream"


def default_user_port(uid: int | None = None) -> int:
    """Return a deterministic per-user default port in [18000, 27999]."""
    resolved_uid = os.getuid() if uid is None else int(uid)
    return DEFAULT_PORT_BASE + (resolved_uid % DEFAULT_PORT_SPAN)


def generate_auth_token() -> str:
    """Generate a 192-bit URL-safe startup token for local Web UI authentication."""
    return secrets.token_urlsafe(24)


def _cookie_name_for_port(port: int) -> str:
    return f"counter_gui_auth_{int(port)}"


def _tokens_match(provided: str, expected: str) -> bool:
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


class WebAppContext:
    """Shared backend service container attached to the HTTP server."""

    def __init__(self, paths: RepoPaths, auth_token: str | None = None) -> None:
        self.paths = paths
        self.auth_token: str | None = auth_token or None
        self.cookie_name: str = "counter_gui_auth"
        try:
            paths.cache_dir.mkdir(parents=True, exist_ok=True)
            os.chmod(paths.cache_dir, 0o700)
        except OSError:
            pass
        self.calib_map = CalibMapService(paths)
        self.config_service = ConfigService(paths)
        self.job_monitor = JobMonitorService(paths)
        self.param_writer = ParamWriterService(paths)
        self.runner = WebRunnerService(paths)
        self.submitter_jobs = SubmitterJobService(paths)

    def active_summary(self) -> dict[str, Any]:
        gui_jobs = self.submitter_jobs.list_jobs()
        gui_summary = self.submitter_jobs.summary_counts()
        snapshot = self.job_monitor.list_active_jobs(
            gui_submitter_jobs=gui_jobs, include_bjobs=False
        )
        return {
            "running": snapshot["active_count"],
            "gui_running": gui_summary["running"],
            "total": gui_summary["total"],
            "active_keys": gui_summary["active_keys"],
            "active_tmux_runs": snapshot["active_tmux_runs"],
        }


class _Handler(BaseHTTPRequestHandler):
    """HTTP request handler serving static assets and JSON API endpoints."""

    ctx: WebAppContext

    def log_message(self, format: str, *args: Any) -> None:
        # Keep terminal quiet except startup banner and errors.
        return

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            return

    def _send_error_json(self, status: int, message: str) -> None:
        self._send_json(status, {"ok": False, "error": message})

    def _read_json_body(self) -> dict[str, Any]:
        length_raw = self.headers.get("Content-Length", "0")
        try:
            length = int(length_raw)
        except ValueError as exc:
            raise ValueError("Invalid Content-Length") from exc
        if length < 0 or length > 5_000_000:
            raise ValueError("Request body size out of range")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def _check_host(self) -> bool:
        host_header = self.headers.get("Host")
        if not host_header:
            return True
        parsed = urlparse(f"http://{host_header}")
        host = (parsed.hostname or "").lower()
        return host in ALLOWED_CLIENT_HOSTS

    def _check_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        parsed = urlparse(origin)
        host = (parsed.hostname or "").lower()
        return host in ALLOWED_CLIENT_HOSTS

    def _is_authenticated(self) -> bool:
        expected = self.ctx.auth_token
        if not expected:
            return True

        raw_cookie = self.headers.get("Cookie", "")
        if raw_cookie:
            cookie = SimpleCookie()
            try:
                cookie.load(raw_cookie)
            except CookieError:
                pass
            else:
                morsel = cookie.get(self.ctx.cookie_name)
                if morsel is not None and _tokens_match(morsel.value, expected):
                    return True

        auth_header = self.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            bearer = auth_header[len("Bearer ") :].strip()
            if bearer and _tokens_match(bearer, expected):
                return True

        return False

    def _send_auth_required_html(self) -> None:
        body = (
            "<!DOCTYPE html><html lang='ja'><head><meta charset='utf-8'>"
            "<title>Authentication Required</title></head>"
            "<body style='font-family:sans-serif;padding:24px;'>"
            "<h2>認証が必要です (403 Forbidden)</h2>"
            "<p>サーバーを起動したターミナルに表示されているトークン付き URL"
            "（<code>?token=...</code>）を開いてください。</p>"
            "</body></html>"
        ).encode("utf-8")
        self.send_response(HTTPStatus.FORBIDDEN)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            return

    def _send_token_redirect(self, token: str) -> None:
        self.send_response(HTTPStatus.FOUND)
        self.send_header("Location", "/")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Set-Cookie",
            f"{self.ctx.cookie_name}={token}; Path=/; HttpOnly; SameSite=Strict",
        )
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _serve_file(self, path: Path, inline: bool = True) -> None:
        if not path.is_file():
            self._send_error_json(HTTPStatus.NOT_FOUND, f"File not found: {path.name}")
            return
        try:
            data = path.read_bytes()
        except OSError as exc:
            self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, str(exc))
            return
        content_type = _guess_content_type(path)
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if content_type.startswith("text/html"):
            self.send_header("Referrer-Policy", "no-referrer")
        if inline:
            self.send_header("Content-Disposition", f'inline; filename="{path.name}"')
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            return

    def do_GET(self) -> None:  # noqa: N802
        if not self._check_host():
            self._send_error_json(HTTPStatus.FORBIDDEN, "Invalid Host header")
            return
        parsed = urlparse(self.path)
        route = parsed.path
        qs = parse_qs(parsed.query)

        def q_str(key: str, default: str = "") -> str:
            vals = qs.get(key)
            return vals[0] if vals else default

        def q_int(key: str, default: int = 0) -> int:
            raw = q_str(key, "")
            if not raw:
                return default
            return int(raw)

        try:
            if route == "/" or route == "/index.html":
                if self.ctx.auth_token:
                    if "token" in qs:
                        q_token = q_str("token", "")
                        if _tokens_match(q_token, self.ctx.auth_token):
                            self._send_token_redirect(self.ctx.auth_token)
                        else:
                            self._send_auth_required_html()
                        return
                    if not self._is_authenticated():
                        self._send_auth_required_html()
                        return
                self._serve_file(STATIC_DIR / "index.html", inline=False)
                return

            if self.ctx.auth_token and not self._is_authenticated():
                self._send_error_json(
                    HTTPStatus.FORBIDDEN,
                    "Authentication required. Open the tokenized URL shown in the terminal.",
                )
                return

            if route.startswith("/static/"):
                rel = route[len("/static/") :]
                target = _resolve_confined(str(STATIC_DIR / rel), (STATIC_DIR,))
                self._serve_file(target, inline=False)
                return

            if route == "/api/workflow":
                run_no = q_int("run", 7000)
                mode = q_str("mode", "") or None
                since = q_int("since", 0)
                wf = self.ctx.calib_map.evaluate_counter_workflow(run_no, mode=mode)
                wf["runner"] = self.ctx.runner.status(since=since)
                wf["submitter_summary"] = self.ctx.active_summary()
                self._send_json(HTTPStatus.OK, wf)
                return

            if route == "/api/config":
                rel_path = q_str("rel_path")
                data = self.ctx.config_service.load_config(rel_path)
                self._send_json(HTTPStatus.OK, data)
                return

            if route == "/api/config/template":
                rel_path = q_str("rel_path")
                data = self.ctx.config_service.load_template(rel_path)
                self._send_json(HTTPStatus.OK, data)
                return

            if route == "/api/jobs":
                gui_jobs = self.ctx.submitter_jobs.list_jobs()
                gui_summary = self.ctx.submitter_jobs.summary_counts()
                snapshot = self.ctx.job_monitor.list_active_jobs(
                    gui_submitter_jobs=gui_jobs, include_bjobs=True
                )
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "jobs": snapshot["jobs"],
                        "tmux": snapshot["tmux"],
                        "active_jobs": snapshot["active_jobs"],
                        "active_count": snapshot["active_count"],
                        "lsf": snapshot["lsf"],
                        "submitter": gui_jobs,
                        "submitter_summary": {
                            "running": snapshot["active_count"],
                            "gui_running": gui_summary["running"],
                            "total": gui_summary["total"],
                            "active_keys": gui_summary["active_keys"],
                            "active_tmux_runs": snapshot["active_tmux_runs"],
                        },
                    },
                )
                return

            if route == "/api/submitter/jobs":
                gui_jobs = self.ctx.submitter_jobs.list_jobs()
                gui_summary = self.ctx.submitter_jobs.summary_counts()
                snapshot = self.ctx.job_monitor.list_active_jobs(
                    gui_submitter_jobs=gui_jobs, include_bjobs=False
                )
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "jobs": gui_jobs,
                        "active_jobs": snapshot["active_jobs"],
                        "summary": {
                            "running": snapshot["active_count"],
                            "gui_running": gui_summary["running"],
                            "total": gui_summary["total"],
                            "active_keys": gui_summary["active_keys"],
                            "active_tmux_runs": snapshot["active_tmux_runs"],
                        },
                    },
                )
                return

            if route == "/api/submitter/log":
                job_id = q_str("job_id", "").strip()
                if not job_id:
                    raise ValueError("Missing job_id")
                self._send_json(
                    HTTPStatus.OK, self.ctx.submitter_jobs.get_log(job_id)
                )
                return

            if route == "/api/runner/status":
                since = q_int("since", 0)
                self._send_json(HTTPStatus.OK, self.ctx.runner.status(since=since))
                return

            if route == "/api/artifact":
                path_str = q_str("path")
                target = _resolve_confined(
                    path_str,
                    (self.ctx.paths.output_pdf_dir, self.ctx.paths.output_txt_dir),
                )
                self._serve_file(target, inline=True)
                return

            self._send_error_json(HTTPStatus.NOT_FOUND, f"Unknown endpoint: {route}")
        except PermissionError as exc:
            self._send_error_json(HTTPStatus.FORBIDDEN, str(exc))
        except (ValueError, ConfigValidationError) as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
        except FileNotFoundError as exc:
            self._send_error_json(HTTPStatus.NOT_FOUND, str(exc))
        except Exception as exc:
            self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, str(exc))

    def do_POST(self) -> None:  # noqa: N802
        if not self._check_host():
            self._send_error_json(HTTPStatus.FORBIDDEN, "Invalid Host header")
            return
        if not self._check_origin():
            self._send_error_json(HTTPStatus.FORBIDDEN, "Cross-origin POST rejected")
            return
        if self.ctx.auth_token and not self._is_authenticated():
            self._send_error_json(
                HTTPStatus.FORBIDDEN,
                "Authentication required. Open the tokenized URL shown in the terminal.",
            )
            return

        route = urlparse(self.path).path
        try:
            body = self._read_json_body()

            if route == "/api/config/save":
                rel_path = str(body.get("rel_path", ""))
                mode = str(body.get("mode", "structured"))
                if mode == "raw":
                    res = self.ctx.config_service.save_raw(
                        rel_path, str(body.get("raw_text", ""))
                    )
                else:
                    structured = body.get("structured")
                    if not isinstance(structured, dict):
                        raise ConfigValidationError("structured payload must be an object")
                    base_raw = body.get("base_raw_text")
                    res = self.ctx.config_service.save_structured(
                        rel_path,
                        structured,
                        base_raw_text=str(base_raw) if base_raw is not None else None,
                    )
                updated = self.ctx.config_service.load_config(rel_path)
                backup = res.get("backup_path", "")
                msg = (
                    f"Saved {rel_path}" + (f" (backup: {Path(backup).name})" if backup else "")
                    if res.get("changed")
                    else f"No changes in {rel_path}"
                )
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "message": msg, "backup_path": backup, "config": updated},
                )
                return

            if route == "/api/config/convert":
                rel_path = str(body.get("rel_path", ""))
                direction = str(body.get("direction", ""))
                if direction == "to_raw":
                    structured = body.get("structured")
                    if not isinstance(structured, dict):
                        raise ConfigValidationError("structured payload must be an object")
                    base_raw = body.get("base_raw_text")
                    raw_text = self.ctx.config_service.serialize_structured(
                        rel_path,
                        structured,
                        base_raw_text=str(base_raw) if base_raw is not None else None,
                    )
                    self._send_json(HTTPStatus.OK, {"ok": True, "raw_text": raw_text})
                    return
                if direction == "to_form":
                    raw_text = str(body.get("raw_text", ""))
                    structured = self.ctx.config_service.parse_raw(rel_path, raw_text)
                    self.ctx.config_service.validate_structured(rel_path, structured)
                    self._send_json(
                        HTTPStatus.OK,
                        {"ok": True, "structured": structured, "raw_text": raw_text},
                    )
                    return
                raise ValueError(f"Unsupported convert direction: {direction!r}")

            if route == "/api/workflow/run-script":
                script_id = str(body.get("script_id", ""))
                run_arg = int(body.get("run_arg", 0))
                since = int(body.get("since", 0))
                spec = WORKFLOW_SCRIPTS_BY_ID.get(script_id)
                if spec is None:
                    raise ValueError(f"Unknown workflow script_id: {script_id}")
                if run_arg <= 0:
                    raise ValueError(f"Invalid run_arg: {run_arg}")
                script_path = self.ctx.paths.repo_root / spec.script_rel
                if not script_path.is_file():
                    self._send_error_json(
                        HTTPStatus.NOT_FOUND, f"Script not found: {script_path}"
                    )
                    return
                expected_dirs = self.ctx.calib_map.resolve_script_output_dirs(
                    script_id, run_arg
                )
                missing_dirs = [d for d in expected_dirs if not d.is_dir()]
                if missing_dirs:
                    missing_str = ", ".join(str(d) for d in missing_dirs)
                    self._send_error_json(
                        HTTPStatus.BAD_REQUEST,
                        f"出力先ディレクトリが存在しません: {missing_str}。"
                        "先に Submitter を実行してください（GUI からは共有 output/ へ自動作成しません）。",
                    )
                    return
                label = f"{spec.label} {run_arg}"
                ok, msg = self.ctx.runner.start(
                    [sys.executable, str(script_path), str(run_arg)], label
                )
                self._send_json(
                    HTTPStatus.OK if ok else HTTPStatus.CONFLICT,
                    {"ok": ok, "message": msg, "runner": self.ctx.runner.status(since=since)},
                )
                return

            if route == "/api/param-writer/run":
                if self.ctx.submitter_jobs.is_in_conf_phase():
                    self._send_json(
                        HTTPStatus.CONFLICT,
                        {
                            "ok": False,
                            "error": "別の Submitter が param/ 初期化（conf.sh）を実行中のため、数秒後に再試行してください。",
                        },
                    )
                    return
                run_no = int(body.get("run_number", 0))
                param_type = str(body.get("param_type", ""))
                detector = str(body.get("detector", ""))
                input_run_raw = body.get("input_run")
                input_run_int = (
                    int(input_run_raw)
                    if input_run_raw is not None and str(input_run_raw) != ""
                    else None
                )
                since = int(body.get("since", 0))
                cmd = self.ctx.param_writer.build_command(
                    run_no, param_type, detector, input_run=input_run_int
                )
                label = f"param_writer {run_no} {param_type} {detector}"
                ok, msg = self.ctx.runner.start(cmd, label, is_param_writer=True)
                self._send_json(
                    HTTPStatus.OK if ok else HTTPStatus.CONFLICT,
                    {"ok": ok, "message": msg, "runner": self.ctx.runner.status(since=since)},
                )
                return

            if route == "/api/submitter/launch":
                run_no = int(body.get("run_number", 0))
                key = str(body.get("key", ""))
                if key not in SUBMITTER_KEY_SET:
                    raise ValueError(f"Unsupported Submitter key: {key}")
                if (
                    self.ctx.submitter_jobs.is_in_conf_phase()
                    or self.ctx.runner.is_param_writer_running()
                ):
                    self._send_json(
                        HTTPStatus.CONFLICT,
                        {
                            "ok": False,
                            "error": "別の Submitter 初期化または param_writer が param/ を更新中のため、数秒後に再試行してください。",
                            "submitter_summary": self.ctx.active_summary(),
                        },
                    )
                    return
                ok, msg, job = self.ctx.submitter_jobs.launch(run_no, key)
                self._send_json(
                    HTTPStatus.OK if ok else HTTPStatus.CONFLICT,
                    {
                        "ok": ok,
                        "message": msg,
                        "job": job,
                        "submitter_jobs": self.ctx.submitter_jobs.list_jobs(),
                        "submitter_summary": self.ctx.active_summary(),
                    },
                )
                return

            if route == "/api/submitter/stop":
                job_id = str(body.get("job_id", "")).strip()
                if not job_id:
                    raise ValueError("Missing job_id")
                ok, msg = self.ctx.submitter_jobs.stop(job_id)
                self._send_json(
                    HTTPStatus.OK if ok else HTTPStatus.CONFLICT,
                    {
                        "ok": ok,
                        "message": msg,
                        "jobs": self.ctx.submitter_jobs.list_jobs(),
                        "summary": self.ctx.active_summary(),
                    },
                )
                return

            if route == "/api/runner/stop":
                ok, msg = self.ctx.runner.stop()
                self._send_json(HTTPStatus.OK, {"ok": ok, "message": msg})
                return

            if route == "/api/runner/clear":
                next_offset = self.ctx.runner.clear()
                self._send_json(HTTPStatus.OK, {"ok": True, "next_offset": next_offset})
                return

            self._send_error_json(HTTPStatus.NOT_FOUND, f"Unknown endpoint: {route}")
        except (ValueError, ConfigValidationError, json.JSONDecodeError) as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
        except FileNotFoundError as exc:
            self._send_error_json(HTTPStatus.NOT_FOUND, str(exc))
        except Exception as exc:
            self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, str(exc))


class _WebServer(ThreadingHTTPServer):
    """ThreadingHTTPServer subclass exposing the shared WebAppContext."""

    ctx: WebAppContext


def create_server(
    paths: RepoPaths,
    host: str = "127.0.0.1",
    port: int = 8765,
    auth_token: str | None = None,
) -> _WebServer:
    """Create a loopback-only ThreadingHTTPServer bound to 127.0.0.1."""
    safe_host = validate_loopback_host(host)
    ctx = WebAppContext(paths, auth_token=auth_token)

    class BoundHandler(_Handler):
        pass

    BoundHandler.ctx = ctx
    server = _WebServer((safe_host, int(port)), BoundHandler)
    bound_port = int(server.server_address[1])
    ctx.cookie_name = _cookie_name_for_port(bound_port)
    server.ctx = ctx
    return server


def create_server_auto_port(
    paths: RepoPaths,
    host: str = "127.0.0.1",
    preferred_port: int | None = None,
    auth_token: str | None = None,
    max_attempts: int = PORT_FALLBACK_ATTEMPTS,
) -> tuple[_WebServer, int | None]:
    """Bind to preferred_port (or UID-based default), falling back to a free port on conflict."""
    base_port = default_user_port() if preferred_port is None else int(preferred_port)
    attempts = max(1, int(max_attempts))
    for offset in range(attempts):
        candidate = base_port + offset
        if candidate > 65535:
            break
        try:
            server = create_server(
                paths, host=host, port=candidate, auth_token=auth_token
            )
            bound_port = int(server.server_address[1])
            fallback_from = base_port if bound_port != base_port else None
            return server, fallback_from
        except OSError as exc:
            if exc.errno == errno.EADDRINUSE:
                continue
            raise

    server = create_server(paths, host=host, port=0, auth_token=auth_token)
    return server, base_port


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Local Web UI for analysis-tools Counter calibration (127.0.0.1 only)"
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Loopback bind host (only 127.0.0.1 or localhost allowed)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="TCP port to listen on (defaults to UID-based port with automatic fallback)",
    )
    parser.add_argument(
        "--repo-root",
        default=None,
        help="Path to analysis-tools repository root (auto-detected if omitted)",
    )
    parser.add_argument(
        "--gui-dir",
        default=None,
        help="Path to GUI directory (auto-detected if omitted)",
    )
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="Validate services, static files, and loopback policy without starting server",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    safe_host = validate_loopback_host(args.host)
    gui_dir = args.gui_dir if args.gui_dir is not None else Path(__file__).resolve().parents[2]
    paths = RepoPaths.from_repo_root(args.repo_root, gui_dir=gui_dir)

    if not (STATIC_DIR / "index.html").is_file():
        print(f"error: static frontend missing at {STATIC_DIR}", file=sys.stderr)
        return 1

    if args.check_only:
        ctx = WebAppContext(paths)
        wf = ctx.calib_map.evaluate_counter_workflow(7000)
        planned_port = args.port if args.port is not None else default_user_port()
        print("UI:          Local Web UI (127.0.0.1 only, zero external deps)")
        print(f"Host:        {safe_host}")
        print(f"Default port:{planned_port}")
        print(f"Repo root:   {paths.repo_root}")
        print(f"GUI dir:     {paths.gui_dir}")
        print(f"Static dir:  {STATIC_DIR}")
        print(f"run 7000:    valid={wf['valid']} mode={wf['mode']} steps={len(wf['steps'])}")
        return 0

    auth_token = generate_auth_token()
    fallback_from: int | None = None
    if args.port is not None:
        server = create_server(
            paths, host=safe_host, port=args.port, auth_token=auth_token
        )
    else:
        server, fallback_from = create_server_auto_port(
            paths, host=safe_host, auth_token=auth_token
        )
    bound_host, bound_port = server.server_address[:2]
    auth_url = f"http://{bound_host}:{bound_port}/?token={auth_token}"

    print("=" * 64)
    print(" analysis-tools Counter Calibration Web UI")
    print(f" Bound strictly to : http://{bound_host}:{bound_port}/")
    if fallback_from is not None:
        print(
            f" Note              : default port {fallback_from} was in use; "
            f"using {bound_port} instead."
        )
    print(f" Auth URL          : {auth_url}")
    print("")
    print(" Access options:")
    print(f"  - VS Code Remote-SSH: open forwarded port {bound_port} with the Auth URL above:")
    print(f"      {auth_url}")
    print("  - Plain SSH terminal: run on your local PC:")
    print(f"      ssh -L {bound_port}:127.0.0.1:{bound_port} <work-server-host>")
    print(f"    then open {auth_url}")
    print("")
    print(" Keep this token URL private. Press Ctrl-C to stop.")
    print("=" * 64, flush=True)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Web UI...")
    finally:
        server.ctx.runner.stop()
        server.ctx.submitter_jobs.stop_all()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
