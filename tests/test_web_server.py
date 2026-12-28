"""Unit and HTTP integration tests for the loopback-only local Web UI."""

from __future__ import annotations

import json
import shutil
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

from app.paths import RepoPaths
from app.web.server import create_server, validate_loopback_host


def test_validate_loopback_host() -> None:
    assert validate_loopback_host("127.0.0.1") == "127.0.0.1"
    assert validate_loopback_host("localhost") == "127.0.0.1"
    with pytest.raises(ValueError, match="non-loopback"):
        validate_loopback_host("0.0.0.0")
    with pytest.raises(ValueError, match="non-loopback"):
        validate_loopback_host("192.168.1.10")


def _make_temp_repo(tmp_path: Path) -> RepoPaths:
    real_paths = RepoPaths.from_repo_root(Path(__file__).resolve().parents[2])
    repo = tmp_path / "repo"
    paths = RepoPaths.from_repo_root(repo)

    (repo / "calib-run-map").mkdir(parents=True)
    for name in ("RF.toml", "T0.toml", "TOF.toml", "USER.toml"):
        shutil.copy2(real_paths.map_dir / name, repo / "calib-run-map" / name)
    (repo / "script").symlink_to(real_paths.script_dir)
    (repo / "production.lst").write_text("7000\n7029\n", encoding="utf-8")

    for rel in (
        "RF/rf_fit_conf.txt",
        "RF/RF_PHC_param.txt",
        "T0/t0_fit_conf.txt",
        "TOF/tof_mip_fit_range.txt",
    ):
        dst = paths.config_template_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(real_paths.config_template_dir / rel, dst)

    pdf_dir = paths.output_pdf_dir / "run07000"
    pdf_dir.mkdir(parents=True)
    (pdf_dir / "rf_full_run07000.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")

    pdf_7361 = paths.output_pdf_dir / "run07361"
    pdf_7361.mkdir(parents=True)
    (pdf_7361 / "tof_fit_stof_run07361.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")

    txt_dir = paths.output_txt_dir / "run07000"
    txt_dir.mkdir(parents=True)
    (txt_dir / "run07000_RF_HDPRM_TDC.txt").write_text("hello world\n", encoding="utf-8")

    return paths


def test_web_server_endpoints_and_security(tmp_path: Path) -> None:
    paths = _make_temp_repo(tmp_path)
    server = create_server(paths, host="127.0.0.1", port=0)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        # GET /
        with urllib.request.urlopen(f"{base}/") as resp:
            assert resp.status == 200
            html = resp.read().decode("utf-8")
            assert "Counter Calibration GUI" in html

        # GET /api/config + POST /api/config/save (round-trip + backup)
        with urllib.request.urlopen(
            f"{base}/api/config?rel_path=RF/rf_fit_conf.txt"
        ) as resp:
            cfg = json.loads(resp.read().decode("utf-8"))
            assert cfg["using_template"] is True

        req1 = urllib.request.Request(
            f"{base}/api/config/save",
            data=json.dumps(
                {
                    "rel_path": "RF/rf_fit_conf.txt",
                    "mode": "structured",
                    "structured": cfg["structured"],
                    "base_raw_text": cfg["raw_text"],
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req1) as resp:
            res1 = json.loads(resp.read().decode("utf-8"))
            assert res1["ok"] is True

        cfg2 = res1["config"]
        cfg2["structured"]["scalars"][0]["value"] = 3
        req2 = urllib.request.Request(
            f"{base}/api/config/save",
            data=json.dumps(
                {
                    "rel_path": "RF/rf_fit_conf.txt",
                    "mode": "structured",
                    "structured": cfg2["structured"],
                    "base_raw_text": cfg2["raw_text"],
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req2) as resp:
            res2 = json.loads(resp.read().decode("utf-8"))
            assert res2["ok"] is True
            assert res2["backup_path"] != ""
            assert Path(res2["backup_path"]).is_file()

        # GET /api/artifact allowed PDF
        pdf_path = paths.output_pdf_dir / "run07000" / "rf_full_run07000.pdf"
        qs = urllib.parse.urlencode({"path": str(pdf_path)})
        with urllib.request.urlopen(f"{base}/api/artifact?{qs}") as resp:
            assert resp.status == 200
            assert resp.headers.get("Content-Type") == "application/pdf"
            assert resp.read().startswith(b"%PDF-1.4")

        # GET /api/artifact rejects path traversal / outside roots
        bad_qs = urllib.parse.urlencode({"path": "/etc/passwd"})
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(f"{base}/api/artifact?{bad_qs}")
        assert exc_info.value.code == 403

        # GET /api/jobs
        with urllib.request.urlopen(f"{base}/api/jobs") as resp:
            assert resp.status == 200
            jobs_payload = json.loads(resp.read().decode("utf-8"))
            assert "jobs" in jobs_payload and "tmux" in jobs_payload
            assert "active_jobs" in jobs_payload and "active_count" in jobs_payload
            assert "lsf" in jobs_payload
            assert "submitter" in jobs_payload and "submitter_summary" in jobs_payload

        # GET /api/submitter/jobs, /api/submitter/log, POST /api/submitter/stop
        import sys
        import time

        ok_sub, _, sub_job = server.ctx.submitter_jobs.launch(
            7000,
            "Counter_hodo",
            cmd=[sys.executable, "-c", "print('sub-ok', flush=True)"],
        )
        assert ok_sub is True and sub_job is not None
        for _ in range(40):
            with urllib.request.urlopen(f"{base}/api/submitter/jobs") as resp:
                sub_payload = json.loads(resp.read().decode("utf-8"))
            if sub_payload["summary"]["running"] == 0:
                break
            time.sleep(0.05)
        assert any(j["job_id"] == sub_job["job_id"] and j["status"] == "SUCCESS" for j in sub_payload["jobs"])

        sub_log_qs = urllib.parse.urlencode({"job_id": sub_job["job_id"]})
        with urllib.request.urlopen(f"{base}/api/submitter/log?{sub_log_qs}") as resp:
            assert resp.status == 200
            sub_log = json.loads(resp.read().decode("utf-8"))
            assert "sub-ok" in sub_log["log_text"]

        with pytest.raises(urllib.error.HTTPError) as exc_missing_log:
            urllib.request.urlopen(f"{base}/api/submitter/log?job_id=missing")
        assert exc_missing_log.value.code == 404

        stop_missing_req = urllib.request.Request(
            f"{base}/api/submitter/stop",
            data=json.dumps({"job_id": "missing"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_missing_stop:
            urllib.request.urlopen(stop_missing_req)
        assert exc_missing_stop.value.code == 409

        # GET /api/workflow auto-detection from RF.toml / TOF.toml filename_run
        with urllib.request.urlopen(f"{base}/api/workflow?run=7000") as resp:
            wf = json.loads(resp.read().decode("utf-8"))
            assert wf["valid"] is True
            assert wf["mode"] == "mode_switch"
            assert "submitter_summary" in wf
            assert [s["order_label"] for s in wf["steps"]] == ["①", "②", "③", "④", "⑤"]
            assert wf["steps"][0]["submitter_key"] == "Counter_hodo"
            assert [i["item_id"] for i in wf["steps"][0]["items"]] == [
                "rf_hdprm",
                "tof_raw",
                "t0_hdprm",
                "tag_hdprm",
            ]
            assert wf["steps"][4]["submitter_key"] == "TOF_hyps_2run"

        with urllib.request.urlopen(f"{base}/api/workflow?run=7029") as resp:
            wf100 = json.loads(resp.read().decode("utf-8"))
            assert wf100["valid"] is True
            assert wf100["mode"] == "every_100_runs"
            assert [s["order_label"] for s in wf100["steps"]] == ["③", "④", "⑤"]

        with urllib.request.urlopen(f"{base}/api/workflow?run=7018") as resp:
            wf10 = json.loads(resp.read().decode("utf-8"))
            assert wf10["valid"] is True
            assert wf10["mode"] == "every_10_runs"
            assert [s["order_label"] for s in wf10["steps"]] == ["③"]
            assert wf10["prev_valid_run"] == 7000
            assert wf10["next_valid_run"] == 7029

        with urllib.request.urlopen(f"{base}/api/workflow?run=7361") as resp:
            wf7361 = json.loads(resp.read().decode("utf-8"))
            assert wf7361["valid"] is True
            assert wf7361["mode"] == "every_10_runs"
            step3 = wf7361["steps"][0]
            assert step3["submitter_command"] == "./Submitter.py 7361 TOF_hyps_2run"
            assert step3["items"][0]["scripts"][0]["command"] == "./tof_03_ttof_stof_param.py 7361"
            assert step3["items"][0]["writers"][0]["command"] == "./param_writer.sh 7361 HDPRM TOF_col"
            assert any(p["name"] == "tof_fit_stof_run07361.pdf" for p in step3["items"][0]["plots"])
            assert any(p["name"] == "tof_fit_stof_run07361.pdf" for p in wf7361["all_plots"])

        with urllib.request.urlopen(f"{base}/api/workflow?run=7035") as resp:
            wf_mid = json.loads(resp.read().decode("utf-8"))
            assert wf_mid["valid"] is False
            assert wf_mid["mode"] is None
            assert wf_mid["steps"] == []
            assert wf_mid["error"] != ""
            assert any(s["run"] == 7029 for s in wf_mid["suggestions"])
            assert wf_mid["prev_valid_run"] == 7029
            assert wf_mid["next_valid_run"] == 7041

        with urllib.request.urlopen(f"{base}/api/workflow?run=100") as resp:
            wf_bad = json.loads(resp.read().decode("utf-8"))
            assert wf_bad["valid"] is False
            assert wf_bad["mode"] is None
            assert wf_bad["steps"] == []
            assert wf_bad["error"] != ""

        # ParamWriterService allowlist & command construction (including 4th arg input_run)
        pw_cmd = server.ctx.param_writer.build_command(7000, "HDPRM", "RF")
        assert pw_cmd[-3:] == ["7000", "HDPRM", "RF"]
        assert Path(pw_cmd[1]).name == "param_writer.py"
        pw_cmd4 = server.ctx.param_writer.build_command(7937, "USER", "RF", input_run=7677)
        assert pw_cmd4[-4:] == ["7937", "USER", "RF", "7677"]

        # POST /api/config/convert (Form <-> Raw round-trip, zero side effect)
        conv_raw_req = urllib.request.Request(
            f"{base}/api/config/convert",
            data=json.dumps(
                {
                    "rel_path": "RF/rf_fit_conf.txt",
                    "direction": "to_raw",
                    "structured": cfg["structured"],
                    "base_raw_text": cfg["raw_text"],
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(conv_raw_req) as resp:
            conv_raw = json.loads(resp.read().decode("utf-8"))
            assert conv_raw["ok"] is True
            assert "peak_rank" in conv_raw["raw_text"]

        # POST /api/workflow/run-script rejects missing output dir (no auto-mkdir)
        miss_script_req = urllib.request.Request(
            f"{base}/api/workflow/run-script",
            data=json.dumps({"script_id": "rf_01", "run_arg": 7029, "since": 0}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_missing_dir:
            urllib.request.urlopen(miss_script_req)
        assert exc_missing_dir.value.code == 400
        assert not (paths.output_pdf_dir / "run07029").exists()

        # POST /api/runner/clear returns monotonic next_offset
        clear_req = urllib.request.Request(
            f"{base}/api/runner/clear",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(clear_req) as resp:
            cleared = json.loads(resp.read().decode("utf-8"))
            assert cleared["ok"] is True
            assert isinstance(cleared["next_offset"], int)

        bad_pw_req = urllib.request.Request(
            f"{base}/api/param-writer/run",
            data=json.dumps(
                {"run_number": 7000, "param_type": "HDPRM", "detector": "INVALID"}
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_bad_pw:
            urllib.request.urlopen(bad_pw_req)
        assert exc_bad_pw.value.code == 400

        # GET /api/workflow supports `since` offset to avoid duplicating log chunks
        with urllib.request.urlopen(f"{base}/api/workflow?run=7000&since=0") as resp:
            wf_log1 = json.loads(resp.read().decode("utf-8"))
            offset = wf_log1["runner"]["next_offset"]
        with urllib.request.urlopen(f"{base}/api/workflow?run=7000&since={offset}") as resp:
            wf_log2 = json.loads(resp.read().decode("utf-8"))
            assert wf_log2["runner"]["log_chunk"] == ""

        # Cross-origin POST rejected; IPv6 loopback Host/Origin accepted; bad Host rejected
        bad_origin_req = urllib.request.Request(
            f"{base}/api/runner/clear",
            data=b"{}",
            headers={
                "Content-Type": "application/json",
                "Origin": "https://evil.example.com",
            },
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info2:
            urllib.request.urlopen(bad_origin_req)
        assert exc_info2.value.code == 403

        ipv6_req = urllib.request.Request(
            f"{base}/api/runner/clear",
            data=b"{}",
            headers={
                "Content-Type": "application/json",
                "Host": f"[::1]:{port}",
                "Origin": f"http://[::1]:{port}",
            },
            method="POST",
        )
        with urllib.request.urlopen(ipv6_req) as resp:
            assert resp.status == 200

        bad_host_req = urllib.request.Request(
            f"{base}/api/jobs",
            headers={"Host": "evil.example.com"},
        )
        with pytest.raises(urllib.error.HTTPError) as exc_bad_host:
            urllib.request.urlopen(bad_host_req)
        assert exc_bad_host.value.code == 403
    finally:
        server.shutdown()
        server.server_close()


def test_web_runner_writes_log_file(tmp_path: Path) -> None:
    import sys
    import time
    from app.services.web_runner_service import WebRunnerService

    paths = RepoPaths.from_repo_root(tmp_path)
    runner = WebRunnerService(paths)
    ok, _ = runner.start([sys.executable, "-c", "print('log-check-ok')"], "test")
    assert ok is True
    for _ in range(40):
        st = runner.status(since=0)
        if not st["running"]:
            break
        time.sleep(0.05)
    st = runner.status(since=0)
    assert st["exit_code"] == 0
    assert "log-check-ok" in st["log_chunk"]
    log_path = Path(st["log_file"])
    assert log_path.is_file()
    assert "log-check-ok" in log_path.read_text(encoding="utf-8")


def test_repo_paths_custom_gui_dir(tmp_path: Path) -> None:
    repo = tmp_path / "analysis-tools"
    custom_gui = repo / "analysis-tools-gui"
    paths = RepoPaths.from_repo_root(repo, gui_dir=custom_gui)
    assert paths.repo_root == repo.resolve()
    assert paths.gui_dir == custom_gui.resolve()
    assert paths.cache_dir == custom_gui.resolve() / ".cache"
    assert paths.tmp_dir == custom_gui.resolve() / ".cache" / "tmp"


def test_default_user_port_and_auto_port_fallback(tmp_path: Path) -> None:
    from app.web.server import create_server_auto_port, default_user_port

    p_a = default_user_port(1000)
    p_b = default_user_port(1001)
    assert p_a != p_b
    assert 18000 <= p_a <= 27999
    assert 18000 <= p_b <= 27999

    paths = _make_temp_repo(tmp_path)
    srv1 = create_server(paths, host="127.0.0.1", port=0)
    occupied = int(srv1.server_address[1])
    srv2 = None
    try:
        srv2, fallback_from = create_server_auto_port(
            paths, host="127.0.0.1", preferred_port=occupied
        )
        assert int(srv2.server_address[1]) != occupied
        assert fallback_from == occupied
    finally:
        if srv2 is not None:
            srv2.server_close()
        srv1.server_close()


def test_token_authentication_flow(tmp_path: Path) -> None:
    import http.cookiejar

    class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    paths = _make_temp_repo(tmp_path)
    token = "test-secret-token"
    server = create_server(paths, host="127.0.0.1", port=0, auth_token=token)
    port = int(server.server_address[1])
    base = f"http://127.0.0.1:{port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        for path in ("/", "/api/workflow?run=7000", "/static/styles.css"):
            with pytest.raises(urllib.error.HTTPError) as exc:
                urllib.request.urlopen(f"{base}{path}")
            assert exc.value.code == 403

        unauth_post = urllib.request.Request(
            f"{base}/api/runner/clear",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_post:
            urllib.request.urlopen(unauth_post)
        assert exc_post.value.code == 403

        with pytest.raises(urllib.error.HTTPError) as exc_bad:
            urllib.request.urlopen(f"{base}/?token=wrong-token")
        assert exc_bad.value.code == 403

        no_redir_opener = urllib.request.build_opener(_NoRedirectHandler())
        with pytest.raises(urllib.error.HTTPError) as exc_redir:
            no_redir_opener.open(f"{base}/?token={token}")
        assert exc_redir.value.code == 302
        assert exc_redir.value.headers.get("Location") == "/"
        set_cookie = exc_redir.value.headers.get("Set-Cookie", "")
        assert f"counter_gui_auth_{port}={token}" in set_cookie
        assert "HttpOnly" in set_cookie
        assert "SameSite=Strict" in set_cookie

        cj = http.cookiejar.CookieJar()
        cookie_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
        with cookie_opener.open(f"{base}/?token={token}") as resp:
            assert resp.status == 200
            assert "Counter Calibration GUI" in resp.read().decode("utf-8")

        with cookie_opener.open(f"{base}/api/workflow?run=7000") as resp:
            assert resp.status == 200

        pdf_path = paths.output_pdf_dir / "run07000" / "rf_full_run07000.pdf"
        qs = urllib.parse.urlencode({"path": str(pdf_path)})
        with cookie_opener.open(f"{base}/api/artifact?{qs}") as resp:
            assert resp.status == 200
            assert resp.headers.get("Content-Type") == "application/pdf"

        authed_post = urllib.request.Request(
            f"{base}/api/runner/clear",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with cookie_opener.open(authed_post) as resp:
            assert resp.status == 200
    finally:
        server.shutdown()
        server.server_close()
