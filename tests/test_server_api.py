"""End-to-end HTTP server API and static asset verification tests."""

from __future__ import annotations

import json
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path

from experiment_cpu.server import create_server


def _req(url: str, payload: dict | None = None) -> tuple[int, bytes, str]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status, resp.read(), resp.headers.get("Content-Type", "")


def _req_expect_status(url: str, payload: dict | None = None) -> tuple[int, bytes]:
    try:
        status, body, _ = _req(url, payload)
        return status, body
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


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

        # Verify all 32 jumpers, DR1H/DR2H scope probes, and POST /api/cm/import bulk burn
        _, body, _ = _req(base + "/api/state")
        full_st = json.loads(body)
        assert len(full_st["jumpers"]) == 32
        assert "TL" in full_st["registers"] and "OF" in full_st["registers"]

        status, body, _ = _req(base + "/api/scope?ch1=DR1H&ch2=DR2H&timebase=100")
        assert status == 200
        s_dr = json.loads(body)
        assert s_dr["ch1"] == "DR1H" and s_dr["ch2"] == "DR2H"

        status, body, _ = _req(base + "/api/cm/import", {
            "rows": [
                {"addr": 0x60, "hex": "00123456", "label": "IMPORTED_60"},
                {"addr": 0x61, "hex": "00ABCDEF", "label": "IMPORTED_61"},
            ],
            "replace_all": False,
        })
        assert status == 200
        imp = json.loads(body)
        assert imp["imported"] == 2
        _, body, _ = _req(base + "/api/cm")
        cm_imp = json.loads(body)
        assert cm_imp["rows"][0x60]["hex"] == "00123456"
        assert cm_imp["rows"][0x61]["label"] == "IMPORTED_61"

        # Verify /api/patch GET & POST endpoints
        status, body, _ = _req(base + "/api/patch")
        assert status == 200
        patch_meta = json.loads(body)
        assert "MAR6" in patch_meta["inputs"] and "CY" in patch_meta["sources"]
        status, body, _ = _req(base + "/api/patch", {"pin": "MAR6", "source": "/MS3"})
        assert status == 200
        assert json.loads(body)["patch_wires"]["MAR6"] == "/MS3"
        status, body, _ = _req(base + "/api/patch", {"pin": "MAR6", "source": None})
        assert status == 200
        assert "MAR6" not in json.loads(body)["patch_wires"]
        bad_status, _ = _req_expect_status(base + "/api/patch", {"pin": "NO_SUCH_PIN", "source": "GND"})
        assert bad_status == 400
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_cm_import_is_atomic_and_editor_roundtrips_all_encodings() -> None:
    """Acceptance tests for all 3 2816 EEPROM programmer data-safety & XSS issues."""
    httpd, port = create_server("127.0.0.1", 18775)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    try:
        # 1. Atomic ROM import: bad row 2, out-of-range address, and duplicate address
        #    MUST return 400 and leave ALL 128 words & labels byte-for-byte intact!
        _, body, _ = _req(base + "/api/cm")
        before = [(r["word"], r["label"]) for r in json.loads(body)["rows"]]
        assert sum(1 for w, _ in before if w != 0) >= 50

        bad_payloads = [
            {
                "replace_all": True,
                "rows": [
                    {"addr": 0x00, "hex": "12345678", "label": "VALID_FIRST"},
                    {"addr": 0x01, "hex": "ZZZZZZZZ", "label": "INVALID_SECOND"},
                ],
            },
            {
                "replace_all": True,
                "rows": [
                    {"addr": 0x00, "hex": "12345678"},
                    {"addr": 0x80, "hex": "00000001"},  # Out of 7-bit range!
                ],
            },
            {
                "replace_all": True,
                "rows": [
                    {"addr": 0x05, "hex": "00000001"},
                    {"addr": 0x05, "hex": "00000002"},  # Duplicate address!
                ],
            },
        ]
        for payload in bad_payloads:
            code, _ = _req_expect_status(base + "/api/cm/import", payload)
            assert code == 400
            _, body, _ = _req(base + "/api/cm")
            after = [(r["word"], r["label"]) for r in json.loads(body)["rows"]]
            assert after == before

        # 2. Full field-encoding round-trip: B=0..7 and P=0..15, change ONLY next_addr -> upper 25 bits preserved
        for b_val in range(8):
            for p_val in range(16):
                orig = (0xA << 28) | (b_val << 19) | (p_val << 8) | 0x5E
                _req(base + "/api/cm/write", {"addr": 0x70, "word": orig})
                _, body, _ = _req(base + "/api/cm")
                fields = dict(json.loads(body)["rows"][0x70]["fields"])
                assert fields["b"] == b_val and fields["p"] == p_val
                fields["next_addr"] = 0x5D
                _req(base + "/api/cm/write", {"addr": 0x70, "fields": fields})
                _, body, _ = _req(base + "/api/cm")
                got_word = json.loads(body)["rows"][0x70]["word"]
                assert got_word == ((orig & ~0x7F) | 0x5D)

        # Verify frontend CM_FIELDS covers every B(0..7) and P(0..15) and renderCmTable avoids innerHTML
        app_js = (Path(__file__).resolve().parents[1] / "src/experiment_cpu/web/app.js").read_text(encoding="utf-8")
        b_match = re.search(r'key:\s*"b".*?opts:\s*\[([^\n]+)\]', app_js)
        assert b_match is not None
        assert {int(n) for n in re.findall(r'\[(\d+),', b_match.group(1))} == set(range(8))
        p_match = re.search(r'key:\s*"p".*?opts:\s*\[(.*?)\]\s*\}', app_js, re.S)
        assert p_match is not None
        assert {int(n) for n in re.findall(r'\[(\d+),', p_match.group(1))} == set(range(16))
        render_fn = re.search(r'function renderCmTable\(\)\s*\{.*?\n\}', app_js, re.S)
        assert render_fn is not None
        assert "innerHTML" not in render_fn.group(0)
        assert "textContent" in render_fn.group(0)

        # 3. XSS label payload stored & returned verbatim as plain text
        xss = '<img src=x onerror="alert(1)">'
        status, _, _ = _req(base + "/api/cm/import", {
            "replace_all": False,
            "rows": [{"addr": 0x7E, "hex": "00000055", "label": xss}],
        })
        assert status == 200
        _, body, _ = _req(base + "/api/cm")
        assert json.loads(body)["rows"][0x7E]["label"] == xss
    finally:
        httpd.shutdown()
        httpd.server_close()
