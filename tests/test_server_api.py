"""End-to-end HTTP server API and static asset verification tests."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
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


def test_continuous_ram_read_on_panel_and_scope(tmp_path: Path) -> None:
    server, port = create_server("127.0.0.1", 0, eeprom_path=tmp_path / "scope.json")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}/api"
    try:
        _req(base + "/preset", {"exp": 1})
        for jumper in ("A_TX1", "A_TX2", "A_TX8"):
            _req(base + "/jumper", {"name": jumper, "position": "horizontal"})
        _req(base + "/ram/write", {"addr": 0, "value": 0x5A})
        _req(base + "/external", {"action": "set_gate", "id": "sel", "op": "NOT", "inputs": ["T4"]})
        _req(base + "/patch", {"pin": "CS", "source": "EXT:sel"})
        _req(base + "/switch", {"name": "KDP", "value": 0})
        _req(base + "/button", {"button": "KQD"})
        _, state, _ = _req(base + "/state")
        assert json.loads(state)["bus"]["bit_states"] == "ZZZZZZZZ"
        status, body, _ = _req(base + "/scope?ch1=T1&ch2=BUS1&timebase=100")
        scope = json.loads(body)
        assert status == 200 and scope["triggered"]
        rising = [
            next(t for t, level in zip(scope["times_ns"], scope[channel]) if level == "1")
            for channel in ("y1_states", "y2_states")
        ]
        assert 122 <= rising[1] - rising[0] <= 128
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_http_server_full_workflow(tmp_path: Path) -> None:
    httpd, port = create_server("127.0.0.1", 0, eeprom_path=tmp_path / "eeprom1.json")
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    try:
        # Static assets (pure procedural hardware model, no raster board photo needed)
        for path, mime_part in [
            ("/", "text/html"),
            ("/styles.css", "text/css"),
            ("/app.js", "javascript"),
            ("/camera.js", "javascript"),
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


def test_cm_import_is_atomic_and_editor_roundtrips_all_encodings(tmp_path: Path) -> None:
    """Acceptance tests for all 3 2816 EEPROM programmer data-safety & XSS issues."""
    httpd, port = create_server("127.0.0.1", 0, eeprom_path=tmp_path / "eeprom2.json")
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


def test_api_hardening_legacy_hex_import_scope_400_and_frontend_guards(tmp_path: Path) -> None:
    """Regression tests for Issues 6B, 8, 9, 10, 11, and 12."""
    httpd, port = create_server("127.0.0.1", 0, eeprom_path=tmp_path / "eeprom3.json")
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    try:
        # Issue 6B: /api/scope/probes exposes full board probes; unknown probe returns 400
        status, body, _ = _req(base + "/api/scope/probes")
        assert status == 200
        probes_data = json.loads(body)
        for expected_probe in ("T1", "BUS7", "R0-SR", "TL-R", "INTR", "OF", "P12", "/P7", "MAR6", "/SW-BUS"):
            assert expected_probe in probes_data["probes"]
        code, _ = _req_expect_status(base + "/api/scope?ch1=NO_SUCH_PIN&ch2=T4")
        assert code == 400
        code, _ = _req_expect_status(base + "/api/scope?ch1=T4&ch2=BAD_PIN")
        assert code == 400
        code, _ = _req_expect_status(base + "/api/scope?ch1=T4&ch2=CN%2B8&timebase=not_a_number")
        assert code == 400

        # Issue 8: Legacy {"words": ..., "labels": {"10": ..., "20": ..., "55": ...}} parses hex keys!
        status, body, _ = _req(base + "/api/cm/import", {
            "replace_all": True,
            "words": [0] * 128,
            "labels": {"10": "X=00直接", "20": "LAD", "55": "公操作"},
        })
        assert status == 200
        imp_res = json.loads(body)
        assert "state" in imp_res
        _, body, _ = _req(base + "/api/cm")
        rows = json.loads(body)["rows"]
        assert rows[0x10]["label"] == "X=00直接"
        assert rows[0x20]["label"] == "LAD"
        assert rows[0x55]["label"] == "公操作"
        assert rows[10]["label"] == "" and rows[20]["label"] == "" and rows[55]["label"] == ""

        # Explicit decimal keys covering >= 80 still supported unambiguously
        status, _, _ = _req(base + "/api/cm/import", {
            "replace_all": True,
            "words": [0] * 128,
            "labels": {"0": "KT", "85": "公操作DEC", "96": "MUL"},
        })
        assert status == 200
        _, body, _ = _req(base + "/api/cm")
        rows = json.loads(body)["rows"]
        assert rows[0]["label"] == "KT"
        assert rows[85]["label"] == "公操作DEC"
        assert rows[96]["label"] == "MUL"

        # Restore factory ROM (and verify response includes synced state)
        status, body, _ = _req(base + "/api/cm/reset", {})
        assert status == 200
        assert "state" in json.loads(body)

        # Issue 12②: POST /api/board must reject non-boolean string "false" with 400
        code, _ = _req_expect_status(base + "/api/board", {"c_board_connected": "false"})
        assert code == 400
        code, _ = _req_expect_status(base + "/api/board", {"c_board_connected": 0})
        assert code == 400
        status, body, _ = _req(base + "/api/board", {"c_board_connected": True})
        assert status == 200 and json.loads(body)["c_board_connected"] is True

        # Issue 12①: Oversized Content-Length (> 1 MiB) rejected with HTTP 413
        req = urllib.request.Request(
            base + "/api/switch",
            data=b"{}",
            headers={"Content-Type": "application/json", "Content-Length": str(2 * 1024 * 1024)},
            method="POST",
        )
        try:
            urllib.request.urlopen(req, timeout=5)
            raise AssertionError("Expected HTTP 413 for oversized Content-Length")
        except urllib.error.HTTPError as exc:
            assert exc.code == 413

        # Issue 12③: Online 2816 EEPROM writes/imports/resets blocked with 409 while CPU clock is running
        _req(base + "/api/preset", {"exp": 1})
        _req(base + "/api/switch", {"name": "KDP", "value": 0})
        _, body, _ = _req(base + "/api/button", {"button": "KQD"})
        running_st = json.loads(body)
        assert running_st["running"] is True
        seq_before = running_st["state_seq"]

        for endpoint, payload in (
            ("/api/cm/write", {"addr": 0x70, "hex": "00000055"}),
            ("/api/cm/import", {"replace_all": False, "rows": [{"addr": 0x70, "hex": "00000055"}]}),
            ("/api/cm/reset", {}),
        ):
            code, _ = _req_expect_status(base + endpoint, payload)
            assert code == 409

        # Stop via CLR -> state_seq monotonically increases -> CM write now succeeds & returns synced state
        _, body, _ = _req(base + "/api/button", {"button": "CLR"})
        clr_st = json.loads(body)
        assert clr_st["running"] is False
        assert clr_st["state_seq"] > seq_before

        status, body, _ = _req(base + "/api/cm/write", {"addr": 0x70, "hex": "00000055", "label": "SYNCED"})
        assert status == 200
        write_res = json.loads(body)
        assert write_res["state"]["state_seq"] > clr_st["state_seq"]

        # Issue 9: Monotonic state_seq survives /api/reset
        _, body, _ = _req(base + "/api/reset", {})
        reset_st = json.loads(body)
        assert reset_st["state_seq"] > write_res["state"]["state_seq"]

        # Verify frontend invariants for Issues 9, 10, 11, 12 in app.js & index.html
        web_dir = Path(__file__).resolve().parents[1] / "src/experiment_cpu/web"
        app_js = (web_dir / "app.js").read_text(encoding="utf-8")
        index_html = (web_dir / "index.html").read_text(encoding="utf-8")
        assert "setInterval" not in app_js
        assert "pollInFlight" in app_js and "actionEpoch" in app_js and "lastAppliedSeq" in app_js
        assert "/api/tick" not in app_js
        assert "state.t1_pulse_id > lastT1PulseId" in app_js
        assert "clampScopeToViewport" in app_js
        assert "scopeUnit.getBoundingClientRect()" in app_js
        assert "if (res.state) applyState(res.state)" in app_js
        assert '<svg class="cable-overlay" id="cableOverlay"></svg>' in index_html
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_camera_zoom_and_shortcut_behavior(tmp_path: Path) -> None:
    """Verify proportional wheel/pinch zoom, clamping, resize preservation, and keyboard shortcuts."""
    web_dir = Path(__file__).resolve().parents[1] / "src/experiment_cpu/web"
    app_js = (web_dir / "app.js").read_text(encoding="utf-8")
    styles_css = (web_dir / "styles.css").read_text(encoding="utf-8")

    assert "wheelZoomFactor" in app_js and "classifyShortcut" in app_js
    assert "gesturechange" in app_js and "resizeCamera" in app_js
    assert "overscroll-behavior: none;" in styles_css
    assert "touch-action: none;" in styles_css

    jsc = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc")
    node = shutil.which("node")
    if not jsc.is_file() and not node:
        return

    camera_url = (web_dir / "camera.js").resolve().as_uri()
    script = tmp_path / "check_camera.mjs"
    script.write_text(
        f"""
import {{
  MAX_WHEEL_STEP,
  clampCamera,
  classifyShortcut,
  computeScaleBounds,
  fitCamera,
  resizeCamera,
  wheelZoomFactor,
  zoomAroundPoint,
}} from {json.dumps(camera_url)};

function assert(cond, msg) {{
  if (!cond) throw new Error(msg);
}}
function approx(a, b, eps = 1e-6) {{
  if (Math.abs(a - b) > eps) throw new Error(`expected ${{a}} ~= ${{b}}`);
}}

// 1. Trackpad small deltas must zoom gently (never 11% jump per tick)
const tiny = wheelZoomFactor({{ deltaY: -2, deltaX: 0, deltaMode: 0, ctrlKey: false }});
assert(tiny > 1.0 && tiny < 1.01, `tiny wheel delta too sensitive: ${{tiny}}`);

// 2. Horizontal-only / horizontal-dominant non-pinch swipes must not zoom
assert(wheelZoomFactor({{ deltaY: 0, deltaX: 25, deltaMode: 0, ctrlKey: false }}) === 1, "deltaY=0 zoomed");
assert(wheelZoomFactor({{ deltaY: 1, deltaX: 20, deltaMode: 0, ctrlKey: false }}) === 1, "horizontal swipe zoomed");

// 3. Mouse wheel zoom in & out are symmetric inverses and comfortable per notch
const wheelIn = wheelZoomFactor({{ deltaY: -100, deltaX: 0, deltaMode: 0, ctrlKey: false }});
const wheelOut = wheelZoomFactor({{ deltaY: 100, deltaX: 0, deltaMode: 0, ctrlKey: false }});
assert(wheelIn > 1.12 && wheelIn < 1.22, `mouse wheel step out of range: ${{wheelIn}}`);
approx(wheelIn * wheelOut, 1.0);

// 4. Firefox line mode (deltaMode=1) matches typical notch feel
const ffIn = wheelZoomFactor({{ deltaY: -3, deltaX: 0, deltaMode: 1, ctrlKey: false }});
assert(ffIn > 1.10 && ffIn < 1.22, `firefox line step out of range: ${{ffIn}}`);

// 5. Trackpad pinch (ctrlKey=true) is smooth and Ctrl+notched-mousewheel is capped
const pinch = wheelZoomFactor({{ deltaY: -2, deltaX: 8, deltaMode: 0, ctrlKey: true }});
assert(pinch > 1.01 && pinch < 1.03, `pinch step unexpected: ${{pinch}}`);
const ctrlWheel = wheelZoomFactor({{ deltaY: -120, deltaX: 0, deltaMode: 0, ctrlKey: true }});
approx(ctrlWheel, Math.exp(MAX_WHEEL_STEP));

// 6. Dynamic scale bounds stay below fit on small viewports
const smallBounds = computeScaleBounds(500, 420, 1040, 1380);
assert(smallBounds.min < smallBounds.fit, "min scale must allow zooming out past fit");

// 7. zoomAroundPoint pins the point under cursor and clamps off-screen drift
const start = fitCamera(1440, 820, 1040, 1380);
const ax = 680, ay = 390;
const worldX = (ax - start.tx) / start.scale;
const worldY = (ay - start.ty) / start.scale;
const zoomed = zoomAroundPoint(start, start.scale * 1.5, ax, ay, 1440, 820, 1040, 1380);
approx((ax - zoomed.tx) / zoomed.scale, worldX, 1e-4);
approx((ay - zoomed.ty) / zoomed.scale, worldY, 1e-4);
const lost = clampCamera({{ scale: 1.0, tx: 99999, ty: -99999 }}, 1440, 820, 1040, 1380);
assert(lost.tx < 1440 && lost.ty + 1380 > 0, "suitcase drifted off-screen");

// 8. resizeCamera preserves zoom & center when zoomed in, re-fits when in fit view
const resizedFit = resizeCamera(start, 1440, 820, 1000, 700, 1040, 1380, true);
const expectedFit = fitCamera(1000, 700, 1040, 1380);
approx(resizedFit.scale, expectedFit.scale);
const oldCenterX = (720 - zoomed.tx) / zoomed.scale;
const resizedZoom = resizeCamera(zoomed, 1440, 820, 1200, 760, 1040, 1380, false);
approx(resizedZoom.scale, zoomed.scale);
approx((600 - resizedZoom.tx) / resizedZoom.scale, oldCenterX, 1e-4);

// 9. Keyboard shortcuts: Cmd/Ctrl +/-/0, plain +/-/0, Chinese IME code, Cmd+R not CLR, modal guard
assert(classifyShortcut({{ metaKey: true, code: "Equal", key: "=" }}) === "zoom_in", "Cmd+=");
assert(classifyShortcut({{ metaKey: true, shiftKey: true, code: "Equal", key: "+" }}) === "zoom_in", "Cmd+Shift+=");
assert(classifyShortcut({{ ctrlKey: true, code: "NumpadAdd", key: "+" }}) === "zoom_in", "Ctrl+NumpadAdd");
assert(classifyShortcut({{ metaKey: true, code: "Minus", key: "-" }}) === "zoom_out", "Cmd+-");
assert(classifyShortcut({{ ctrlKey: true, code: "Digit0", key: "0" }}) === "zoom_reset", "Ctrl+0");
assert(classifyShortcut({{ code: "Equal", key: "Process" }}) === "zoom_in", "IME Equal");
assert(classifyShortcut({{ code: "Minus", key: "-" }}) === "zoom_out", "plain -");
assert(classifyShortcut({{ code: "Digit0", key: "0" }}) === "zoom_reset", "plain 0");
assert(classifyShortcut({{ shiftKey: true, code: "Digit0", key: ")" }}) === null, "Shift+0 must not reset");
assert(classifyShortcut({{ metaKey: true, key: "r", code: "KeyR" }}) === null, "Cmd+R must not fire CLR");
assert(classifyShortcut({{ ctrlKey: true, key: "r", code: "KeyR" }}) === null, "Ctrl+R must not fire CLR");
assert(classifyShortcut({{ key: "r", code: "KeyR" }}) === "clr", "plain R fires CLR");
assert(classifyShortcut({{ key: " ", code: "Space" }}) === "kqd", "plain Space fires KQD");
assert(classifyShortcut({{ metaKey: true, code: "Equal", key: "=" }}, {{ isFormControl: true }}) === "zoom_in", "Cmd+= works with scope select focused");
assert(classifyShortcut({{ code: "Equal", key: "=" }}, {{ isFormControl: true }}) === null, "plain = ignored in form control");
assert(classifyShortcut({{ metaKey: true, code: "Equal", key: "=" }}, {{ modalOpen: true }}) === null, "zoom ignored in modal");
assert(classifyShortcut({{ key: "Escape", code: "Escape" }}, {{ modalOpen: true }}) === "escape", "Escape closes modal");
""",
        encoding="utf-8",
    )

    cmd = [str(jsc), "-m", str(script)] if jsc.is_file() else [node, str(script)]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"JS camera checks failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"


def test_auxiliary_monitor_hud_markup_and_safety() -> None:
    """Verify board-external monitor HUD exists, avoids innerHTML, and covers all key registers."""
    web_dir = Path(__file__).resolve().parents[1] / "src/experiment_cpu/web"
    index_html = (web_dir / "index.html").read_text(encoding="utf-8")
    app_js = (web_dir / "app.js").read_text(encoding="utf-8")

    for dom_id in ("monitorUnit", "btnToggleMonitor", "monBusList", "monRegGrid", "monFlags", "monRamCur", "monRamList"):
        assert f'id="{dom_id}"' in index_html

    hud_fn = re.search(r"function renderMonitorHud\(\)\s*\{.*?\n\}", app_js, re.S)
    assert hud_fn is not None
    body = hud_fn.group(0)
    assert "innerHTML" not in body
    for reg in ("DR1", "DR2", "R0", "R1", "R2", "R3", "AR", "PC", "uAR", "IR"):
        assert f'"{reg}"' in body
    assert "renderMonitorHud();" in app_js
