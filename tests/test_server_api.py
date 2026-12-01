"""End-to-end HTTP server API and static asset verification tests."""

from __future__ import annotations

import json
import threading
import urllib.request

from experiment_cpu.server import create_server


def _req(url: str, payload: dict | None = None) -> tuple[int, bytes, str]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status, resp.read(), resp.headers.get("Content-Type", "")


def test_http_server_full_workflow() -> None:
    httpd, port = create_server("127.0.0.1", 18765)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    try:
        # Static assets (pure procedural hardware model, no raster board photo needed)
        for path, mime_part in [
            ("/", "text/html"),
            ("/styles.css", "text/css"),
            ("/app.js", "javascript"),
            ("/pcb_model.js", "javascript"),
        ]:
            status, body, ctype = _req(base + path)
            assert status == 200
            assert len(body) > 500
            assert mime_part in ctype

        # Metadata & CM ROM
        status, body, _ = _req(base + "/api/experiments")
        assert status == 200
        exp_data = json.loads(body)
        assert len(exp_data["experiments"]) == 6
        assert len(exp_data["table_3_1"]) == 16

        status, body, _ = _req(base + "/api/cm")
        assert status == 200
        cm_data = json.loads(body)
        assert len(cm_data["rows"]) == 128

        # End-to-end Experiment 6 via HTTP API!
        status, body, _ = _req(base + "/api/preset", {"exp": 6})
        st = json.loads(body)
        assert st["c_board_connected"] is True
        assert st["jumpers"]["A_TX8"] == "horizontal"

        prog = [0x40, 0xFE, 0x04, 0x0D, 0xB0, 0x00, 0x0D, 0xA0, 0x0C, 0x0C, 0x08, 0x07, 0x70]
        _req(base + "/api/ram/write", {"start_addr": 0, "values": prog})
        # Use console QD via HTTP buttons
        _req(base + "/api/button", {"button": "CLR"})
        _req(base + "/api/sw_byte", {"value": 0x00})
        _req(base + "/api/button", {"button": "KQD"})  # 00->01
        _req(base + "/api/button", {"button": "KQD"})  # 01->02
        _req(base + "/api/button", {"button": "KQD"})  # 02->03
        _req(base + "/api/button", {"button": "KQD"})  # 03->50
        _req(base + "/api/button", {"button": "KQD"})  # 50->58
        _req(base + "/api/button", {"button": "KQD"})  # 58->57
        _req(base + "/api/jumper", {"name": "A_TX3", "position": "horizontal"})
        _req(base + "/api/switch", {"name": "KDP", "value": 0})
        _, body, _ = _req(base + "/api/run", {"max_cycles": 300})
        final_st = json.loads(body)
        assert final_st["stop_reason"] == "TJ_HALT"
        assert final_st["registers"]["R0"] == 0x00
        assert final_st["registers"]["CY"] == 1
        assert final_st["ram"][0x0D] == 0xFE

        # Oscilloscope endpoint
        status, body, _ = _req(base + "/api/scope?ch1=T4&ch2=CN%2B8&timebase=50")
        assert status == 200
        scope = json.loads(body)
        assert len(scope["times_ns"]) == 400
        assert "model_note" in scope

        # Verify Exp 4 guide includes P64 requirement for 2 custom operations
        exp4 = next(e for e in exp_data["experiments"] if e["id"] == 4)
        all_exp4_text = " ".join(" ".join(t["steps"]) for t in exp4["tasks"])
        assert "自行设计两种操作" in all_exp4_text

        # Verify POST /api/reset preserves burned 2816 EEPROM microinstructions!
        _, _, _ = _req(base + "/api/cm/write", {"addr": 0x2D, "hex": "B91CC055", "label": "AND_TEST"})
        _, _, _ = _req(base + "/api/reset", {})
        _, body, _ = _req(base + "/api/cm")
        cm_after_reset = json.loads(body)
        assert cm_after_reset["rows"][0x2D]["hex"] == "B91CC055"
        assert cm_after_reset["rows"][0x2D]["label"] == "AND_TEST"

        # Explicit /api/cm/reset restores factory ROM
        _, _, _ = _req(base + "/api/cm/reset", {})
        _, body, _ = _req(base + "/api/cm")
        cm_restored = json.loads(body)
        assert cm_restored["rows"][0x2D]["hex"] != "B91CC055"
    finally:
        httpd.shutdown()
        httpd.server_close()
