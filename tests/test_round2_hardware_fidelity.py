"""Round 2 hardware-fidelity regression tests covering every physical & API requirement."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from experiment_cpu.hardware import TrainerMachine, encode_microinstruction, sample_oscilloscope
from experiment_cpu.server import create_server


def _req(url: str, payload: dict | None = None) -> tuple[int, bytes]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status, resp.read()


def _req_status(url: str, payload: dict | None = None) -> tuple[int, bytes]:
    try:
        return _req(url, payload)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


# ----------------------------------------------------------------------
# Priority 1: CLR sets CY = 1 (U25 74LS74 pin 6 = 1/Q) -> P(3) branches to 08H
# ----------------------------------------------------------------------

def test_clr_sets_cy_high_and_immediate_p3_branches_to_08h() -> None:
    m = TrainerMachine()
    m.apply_experiment_preset(6)
    m.cy = 0
    m.press_clr()
    assert m.cy == 1 and m.cy_x == 0
    assert m.get_state()["leds"]["CY"] == 1

    # First microinstruction after CLR executes P(3) with next_addr=00H -> must branch to 08H!
    m.set_cm_word(0x00, encode_microinstruction(p=3, next_addr=0x00), "TEST_P3_AFTER_CLR")
    m.press_kqd()
    assert m.uar == 0x08


# ----------------------------------------------------------------------
# Priority 2: Chained patch wire propagation & combinational oscillation detection
# ----------------------------------------------------------------------

def test_chained_patch_wires_propagate_to_fixed_point_and_detect_oscillation() -> None:
    # Exact repro: C unplugged, A_TX8 horizontal, SW=01H, /SW-BUS<-GND, LDAR<-BUS0 -> AR latches 01H
    m = TrainerMachine()
    m.set_c_board_connected(False)
    m.set_jumper("A_TX8", "horizontal")
    m.set_sw_byte(0x01)
    m.set_patch("/SW-BUS", "GND")
    m.set_patch("LDAR", "BUS0")

    ctrl = m.get_active_controls()
    bus = m.compute_bus()
    assert bus.value == 0x01 and bus.drivers == ["SW"]
    assert ctrl.ldar == 1
    assert ctrl.patch_oscillation is False

    m.press_kqd()
    assert m.ar == 0x01 and m.ar_x == 0

    # Feedback oscillation: G1 = NOT(EXT:G1) must converge cleanly with patch_oscillation=True
    m.set_external_gate("OSC", "NOT", ["EXT:OSC"])
    osc_ctrl = m.get_active_controls()
    assert osc_ctrl.patch_oscillation is True


# ----------------------------------------------------------------------
# Priority 3: 4-value logic (0/1/Z/X) across bus, ALU, registers, RAM & scope
# ----------------------------------------------------------------------

def test_four_value_logic_bus_contention_floating_and_r3_read() -> None:
    # 1. Contention: SW=F0H + RAM=0FH -> every bit contends -> X on all 8 bits, DR1 retains X!
    m = TrainerMachine()
    m.apply_experiment_preset(3)
    m.ram.write(0x00, 0x0F)
    m.ar = 0x00
    m.set_sw_byte(0xF0)
    m.set_switch("L4", 1)   # SW->BUS
    m.set_switch("CS", 1)   # RAM->BUS
    m.set_switch("WE", 0)
    m.set_switch("L0", 1)   # LDDR1

    bus = m.compute_bus()
    assert bus.contention is True
    assert bus.x_mask == 0xFF and bus.conflict_bits == 0xFF
    assert bus.bit_states == "XXXXXXXX"

    m.press_kqd()
    assert m.dr1_x == 0xFF
    assert m.get_state()["registers_bits"]["DR1"] == "XXXXXXXX"

    # ALU propagates X from DR1 into F and (when DR2 != 0) into carry!
    m.set_switch("S3", 1)
    m.set_switch("S0", 1)  # A + B
    alu_zero_b = m.compute_alu()
    assert alu_zero_b.f_x == 0xFF and alu_zero_b.cn8_bar_x == 0  # X + 0 never overflows!
    m.dr2 = 0x01
    alu = m.compute_alu()
    assert alu.f_x == 0xFF and alu.cn8_bar_x == 1  # X + 1 may or may not overflow -> carry is X!

    # Scope preserves X state on contended BUS0
    s_x = sample_oscilloscope(m, ch1="T4", ch2="BUS0", timebase_ns_per_div=100.0)
    assert "X" in s_x["y2_states"]

    # 2. Floating bus (no drivers) -> Z on bus, latched into register as unknown X (not silent 00H)
    m2 = TrainerMachine()
    m2.apply_experiment_preset(1)
    m2.set_switch("L0", 1)  # LDDR1 with no bus driver!
    bus2 = m2.compute_bus()
    assert bus2.floating is True and bus2.z_mask == 0xFF and bus2.bit_states == "ZZZZZZZZ"
    m2.press_kqd()
    assert m2.dr1_x == 0xFF

    # 3. MOV R3, R0 (opcode 0x9C: IR3..2=11=R3, IR1..0=00=R0) reads floating bus (R3 has no bus driver)
    m3 = TrainerMachine()
    m3.apply_experiment_preset(6)
    m3.r0 = 0x55
    m3.r3 = 0xAA
    m3.ram.load_bytes(0x00, [0x9C, 0x70])
    m3.pc = 0x00
    m3.uar = 0x57
    m3.set_jumper("A_TX3", "horizontal")
    m3.set_switch("KDP", 0)
    m3.run_until_stop(max_cycles=50)
    assert m3.stop_reason == "TJ_HALT"
    assert m3.r0_x == 0xFF  # R3 cannot drive BUS -> DR2 & R0 preserve unknown X!


# ----------------------------------------------------------------------
# Priority 4: Causal CY vs /CN+8 timing shared between execution & oscilloscope
# ----------------------------------------------------------------------

def test_causal_cy_never_samples_future_cn8_on_t4_edge() -> None:
    m = TrainerMachine()
    m.apply_experiment_preset(1)
    m.set_jumper("A_TX1", "horizontal")
    m.set_jumper("A_TX2", "horizontal")
    m.dr1, m.dr2 = 0x00, 0xFF
    m.set_switch("S3", 1)
    m.set_switch("S0", 1)
    m.set_switch("M", 0)
    m.set_switch("LDCY", 1)
    m.set_jumper("B_TX2", "vertical")  # CN driven by T4!
    m.cy = 0

    m.press_kqd()
    # T4·LDCY clocks U25 at T4+10ns while /CN+8 only falls at T4+38ns -> CY samples pre-edge /CN+8=1 -> CY=0!
    assert m.cy == 0 and m.cy_x == 0

    s_cy = sample_oscilloscope(m, ch1="T4", ch2="CY", timebase_ns_per_div=10.0)
    s_cn = sample_oscilloscope(m, ch1="T4", ch2="CN+8", timebase_ns_per_div=10.0)
    assert set(s_cy["y2_states"]) == {"0"}  # CY never flips at 15ns before CN+8!
    t_t4 = next(t for t, st in zip(s_cn["times_ns"], s_cn["y1_states"]) if st == "1")
    t_cn8 = next(t for t, st in zip(s_cn["times_ns"], s_cn["y2_states"]) if st == "0")
    assert 35.0 <= (t_cn8 - t_t4) <= 41.0

    # Contrast: when CN=1 is already stable BEFORE T4 (B_TX2=horizontal), /CN+8=0 before T4 -> CY latches 1!
    m.set_jumper("B_TX2", "horizontal")
    m.set_switch("CN", 1)
    m.press_kqd()
    assert m.cy == 1 and m.cy_x == 0


# ----------------------------------------------------------------------
# Priority 5 & 6: Autonomous backend clock, 409 non-stall, power_reset & EEPROM persistence
# ----------------------------------------------------------------------

def test_backend_autonomous_clock_and_409_does_not_stall_cpu(tmp_path: Path) -> None:
    httpd, port = create_server("127.0.0.1", 0, eeprom_path=tmp_path / "clock_eeprom.json")
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    try:
        # Configure continuous PC increment (no browser tab open!)
        _req(base + "/api/preset", {"exp": 3})
        _req(base + "/api/jumper", {"name": "A_TX1", "position": "horizontal"})  # med freq
        _req(base + "/api/switch", {"name": "LDPC", "value": 1})
        _req(base + "/api/switch", {"name": "LD1", "value": 0})
        _req(base + "/api/switch", {"name": "KDP", "value": 0})

        _, body = _req(base + "/api/button", {"button": "KQD"})
        st0 = json.loads(body)
        assert st0["running"] is True
        c0, pc0 = st0["cycle_count"], st0["registers"]["PC"]

        # Wait headlessly without calling /api/tick: backend clock thread advances cycles & PC!
        time.sleep(0.35)
        _, body = _req(base + "/api/state")
        st1 = json.loads(body)
        assert st1["running"] is True
        assert st1["cycle_count"] > c0
        assert st1["registers"]["PC"] != pc0

        # Rejected 409 EEPROM write while running must NOT stall the backend clock!
        code, _ = _req_status(base + "/api/cm/write", {"addr": 0x70, "hex": "12345678"})
        assert code == 409
        c_at_reject = st1["cycle_count"]
        time.sleep(0.35)
        _, body = _req(base + "/api/state")
        st2 = json.loads(body)
        assert st2["running"] is True
        assert st2["cycle_count"] > c_at_reject
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_power_reset_preserves_mechanical_setup_and_eeprom_survives_restart(tmp_path: Path) -> None:
    eeprom_file = tmp_path / "persisted_2816.json"
    httpd, port = create_server("127.0.0.1", 0, eeprom_path=eeprom_file)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    try:
        _req(base + "/api/board", {"c_board_connected": True})
        _req(base + "/api/jumper", {"name": "A_TX8", "position": "horizontal"})
        _req(base + "/api/sw_byte", {"value": 0xA5})
        _req(base + "/api/switch", {"name": "KDP", "value": 0})
        _req(base + "/api/patch", {"pin": "MAR6", "source": "/P10"})
        _req(base + "/api/external", {"action": "set_gate", "id": "G1", "op": "NAND", "inputs": ["P9", "T4"]})
        _req(base + "/api/ram/write", {"addr": 0x10, "value": 0x77})
        _req(base + "/api/cm/write", {"addr": 0x65, "hex": "12345678", "label": "SURVIVES_RESTART"})

        # Power cycle via /api/reset: clears volatile RAM/regs, keeps ALL mechanical state + EEPROM!
        _, body = _req(base + "/api/reset", {})
        st = json.loads(body)
        assert st["ram"][0x10] == 0x00
        assert st["c_board_connected"] is True
        assert st["b_board_connected"] is True
        assert st["jumpers"]["A_TX8"] == "horizontal"
        assert st["sw_byte"] == 0xA5
        assert st["kdp"] == 0
        assert st["patch_wires"] == {"MAR6": "/P10"}
        assert "G1" in st["external"]["gates"]
    finally:
        httpd.shutdown()
        httpd.server_close()

    # Restart a brand-new server pointing to the same EEPROM file -> 12345678 MUST persist!
    assert eeprom_file.is_file()
    httpd2, port2 = create_server("127.0.0.1", 0, eeprom_path=eeprom_file)
    t2 = threading.Thread(target=httpd2.serve_forever, daemon=True)
    t2.start()
    base2 = f"http://127.0.0.1:{port2}"
    try:
        _, body = _req(base2 + "/api/cm")
        rows = json.loads(body)["rows"]
        assert rows[0x65]["hex"] == "12345678"
        assert rows[0x65]["label"] == "SURVIVES_RESTART"
    finally:
        httpd2.shutdown()
        httpd2.server_close()


# ----------------------------------------------------------------------
# Section 2: All 6 debugging & instrumentation accuracy fixes
# ----------------------------------------------------------------------

def test_frozen_single_shot_immune_to_later_jumper_and_freq_changes() -> None:
    m = TrainerMachine()
    m.apply_experiment_preset(1)
    assert m.kdp == 1 and m.freq_mode == "low"
    m.press_kqd()

    before = sample_oscilloscope(m, ch1="T4", ch2="CN+8", timebase_ns_per_div=100_000_000.0)
    assert before["single_shot"] is True and before["triggered"] is True
    assert "0" in before["y1_states"] and "1" in before["y1_states"]

    # Mutate A_TX5 (pull-up T4) and A_TX1/A_TX2 (high freq) WITHOUT pressing KQD
    m.set_jumper("A_TX5", "horizontal")
    m.set_jumper("A_TX1", "horizontal")
    m.set_jumper("A_TX2", "horizontal")

    after = sample_oscilloscope(m, ch1="T4", ch2="CN+8", timebase_ns_per_div=100_000_000.0)
    assert after["y1_states"] == before["y1_states"]
    assert after["freq_label"] == before["freq_label"]


def test_real_ch1_edge_trigger_for_patched_ldar_and_waiting_for_trigger() -> None:
    m = TrainerMachine()
    m.apply_experiment_preset(1)
    m.set_jumper("A_TX1", "horizontal")
    m.set_jumper("A_TX2", "horizontal")
    m.set_patch("LDAR", "T1")
    m.press_kqd()

    # Both (CH1=T1, CH2=LDAR) and swapped (CH1=LDAR, CH2=T1) must trigger identically!
    s1 = sample_oscilloscope(m, ch1="T1", ch2="LDAR", timebase_ns_per_div=100.0)
    s2 = sample_oscilloscope(m, ch1="LDAR", ch2="T1", timebase_ns_per_div=100.0)
    assert s1["triggered"] is True and s2["triggered"] is True
    assert "1" in s1["y1_states"] and "1" in s1["y2_states"]
    assert "1" in s2["y1_states"] and "1" in s2["y2_states"]
    assert s2["y1_states"] == s1["y2_states"]

    # Flat DC signal on CH1 -> triggered=False & waiting-for-trigger hint
    s_wait = sample_oscilloscope(m, ch1="LDPC", ch2="T1", timebase_ns_per_div=100.0)
    assert s_wait["triggered"] is False
    assert "等待触发" in s_wait["hint"]


def test_unpowered_c_board_pin_consistent_between_probe_and_patch_receiver() -> None:
    m = TrainerMachine()
    m.apply_experiment_preset(2)
    m.set_c_board_connected(False)
    m.set_jumper("B_TX3", "horizontal")
    m.set_patch("R0-SR", "/IR0")
    m.r0 = 0x00

    # Probe reads 'Z' (unpowered output released) rather than contradicting receiver
    s = sample_oscilloscope(m, ch1="T4", ch2="/IR0", timebase_ns_per_div=100.0)
    assert set(s["y2_states"]) == {"Z"}

    # Right-shifting R0 receives 0 from Z-biased serial input (NEVER 0x80!)
    m.set_switch("YS0", 1)  # YS=01 right shift
    m.set_switch("L2", 1)   # LDR0
    m.press_kqd()
    assert m.r0 == 0x00 and m.r0_x == 0


def test_trace_reports_t1_only_contention_and_true_mir_source_uar() -> None:
    # 1. Contention ONLY during T1 must appear in BOTH trace and single-shot scope!
    m = TrainerMachine()
    m.apply_experiment_preset(3)
    m.set_jumper("A_TX1", "horizontal")
    m.set_jumper("A_TX2", "horizontal")
    m.ram.write(0x00, 0x0F)
    m.ar = 0x00
    m.set_sw_byte(0xF0)
    m.set_switch("CS", 1)
    m.set_switch("WE", 0)
    m.set_patch("/SW-BUS", "T1")  # wait: /SW-BUS active-low -> use NOT(T1) so SW drives ONLY during T1!
    m.set_external_gate("T1_BAR", "NOT", ["T1"])
    m.set_patch("/SW-BUS", "EXT:T1_BAR")

    entry = m.press_kqd()
    assert entry["contention"] is True
    assert set(entry["drivers"]) == {"RAM", "SW"}
    shot = sample_oscilloscope(m, ch1="T1", ch2="BUS0", timebase_ns_per_div=100.0)
    assert shot["bus_contention"] is True
    assert "X" in shot["y2_states"]

    # 2. A_TX7 horizontal pulls T2 from 0->1 (latching CM[00H] into MIR and holding T2 high);
    #    K40 then changes uAR to 40H, but subsequent KQD has no T2 rising edge so MIR still
    #    executes 00H's word -> trace exec_uar MUST be 0x00, NOT 0x40!
    m2 = TrainerMachine()
    m2.apply_experiment_preset(6)
    m2.press_clr()
    assert m2.uar == 0x00
    m2.set_jumper("A_TX7", "horizontal")  # 0->1 edge clocks CM[00H] into MIR and holds T2 high
    assert m2.mir_source_uar == 0x00
    m2.press_k40()
    assert m2.uar == 0x40
    tr = m2.press_kqd()
    assert tr["exec_uar"] == 0x00  # NOT 0x40!


def test_invalid_preset_does_not_mutate_machine_and_ram_last_read_addr(tmp_path: Path) -> None:
    m = TrainerMachine()
    m.apply_experiment_preset(1)
    m.set_sw_byte(0x5A)
    m.set_jumper("B_TX3", "horizontal")
    m.set_patch("R0-SR", "CY")
    before_sw = dict(m.switches)
    before_jmp = dict(m.jumpers)
    before_pw = dict(m.patch_wires)

    with pytest.raises(ValueError):
        m.apply_experiment_preset(99)
    assert m.switches == before_sw
    assert m.jumpers == before_jmp
    assert m.patch_wires == before_pw

    # Also verify HTTP /api/preset returns 400 and does NOT bump state_seq
    httpd, port = create_server("127.0.0.1", 0, eeprom_path=tmp_path / "preset_eeprom.json")
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    try:
        _, b0 = _req(base + "/api/state")
        seq0 = json.loads(b0)["state_seq"]
        code, _ = _req_status(base + "/api/preset", {"exp": 99})
        assert code == 400
        _, b1 = _req(base + "/api/state")
        assert json.loads(b1)["state_seq"] == seq0
    finally:
        httpd.shutdown()
        httpd.server_close()

    # ram.last_read_addr updates on actual RAM read cycle, while get_state & scope stay read-only!
    m2 = TrainerMachine()
    m2.apply_experiment_preset(3)
    m2.ram.write(0x05, 0xAB)
    m2.ar = 0x05
    m2.set_switch("CS", 1)
    m2.set_switch("WE", 0)
    assert m2.ram.last_read_addr is None
    _ = m2.get_state()
    _ = sample_oscilloscope(m2, ch1="AR0", ch2="BUS0", timebase_ns_per_div=100.0)
    assert m2.ram.last_read_addr is None  # Strictly read-only!
    m2.press_kqd()
    assert m2.ram.last_read_addr == 0x05


# ----------------------------------------------------------------------
# Section 3: A_TX9 3rd position, external breadboard circuits & independent A<->B connector
# ----------------------------------------------------------------------

def test_a_tx9_third_position_and_external_gates_and_bus_port(tmp_path: Path) -> None:
    # 1. A_TX9 cycles left -> right -> vertical -> left; vertical disables SW->BUS unless /SW-OE=0
    m = TrainerMachine()
    m.apply_experiment_preset(1)
    assert m.jumpers["A_TX9"] == "left"
    assert m.toggle_jumper("A_TX9") == "right"
    assert m.toggle_jumper("A_TX9") == "vertical"
    assert m.toggle_jumper("A_TX9") == "left"

    m.set_jumper("A_TX9", "vertical")
    m.set_sw_byte(0xC3)
    m.set_switch("L4", 1)  # Normal /SW-BUS ignored when TX9 is on top /SW-BUS# pin (default off)
    assert m.compute_bus().floating is True
    m.set_patch("/SW-OE", "GND")  # External active-low enable activates U3!
    bus = m.compute_bus()
    assert bus.drivers == ["SW"] and bus.value == 0xC3

    # 2. External combinational NAND(P9, IR7, T4) -> MAR6 branching & 8-bit tri-state bus port via /P10
    m2 = TrainerMachine()
    m2.apply_experiment_preset(6)
    m2.set_jumper("C_TX1", "horizontal")
    m2.set_external_gate("BR", "NAND", ["P9", "IR7", "T4"])
    m2.set_patch("MAR6", "EXT:BR")
    m2.set_cm_word(0x50, encode_microinstruction(p=9, next_addr=0x02), "BRANCH_ON_IR7")

    # IR7=0 -> NAND=1 -> no branch (uAR=0x02)
    m2.ir = 0x00
    m2.uar = 0x50
    m2.press_kqd()
    assert m2.uar == 0x02

    # IR7=1 -> NAND=0 during T4 -> MAR6 preset -> uAR=0x42!
    m2.ir = 0x80
    m2.uar = 0x50
    m2.press_kqd()
    assert m2.uar == 0x42

    # External 8-bit tri-state bus port gated by /P10 loads 0x5A into DR1!
    m2.set_external_bus_port("IO1", 0x5A, "/P10", active_low=True)
    m2.set_cm_word(0x51, encode_microinstruction(a=1, p=10, next_addr=0x52), "EXT_IO_TO_DR1")
    m2.uar = 0x51
    m2.press_kqd()
    assert m2.dr1 == 0x5A and m2.dr1_x == 0

    # External gate is directly probeable on oscilloscope & HTTP /api/scope/probes!
    shot = sample_oscilloscope(m2, ch1="T4", ch2="EXT:BR", timebase_ns_per_div=100.0)
    assert shot["ch2"] == "EXT:BR"

    httpd, port = create_server("127.0.0.1", 0, eeprom_path=tmp_path / "ext_eeprom.json")
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    try:
        _, b = _req(base + "/api/external", {
            "action": "set_gate", "id": "UEXT", "op": "XOR", "inputs": ["EXT_IN0", "EXT_IN1"],
        })
        assert json.loads(b)["external"]["gate_outputs"]["UEXT"] == "0"
        _, b = _req(base + "/api/external", {"action": "set_input", "name": "EXT_IN0", "value": 1})
        assert json.loads(b)["external"]["gate_outputs"]["UEXT"] == "1"
        _, bp = _req(base + "/api/scope/probes")
        assert "EXT:UEXT" in json.loads(bp)["probes"]
        code, _ = _req_status(base + "/api/scope?ch1=T4&ch2=EXT:UEXT&timebase=100")
        assert code == 200
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_unplugging_b_board_cuts_power_to_b_and_c_while_a_board_stays_live() -> None:
    m = TrainerMachine()
    m.apply_experiment_preset(6)
    m.set_cm_word(0x70, 0x12345678, "EEPROM_SAFE")
    m.r0 = 0x55
    m.ar = 0x12
    m.ir = 0x40
    m.uar = 0x14

    # Unplug A<->B connector -> B & C both lose power, volatile regs clear, EEPROM kept!
    m.set_b_board_connected(False)
    st = m.get_state()
    assert st["b_board_connected"] is False
    assert st["c_board_connected"] is True  # Physical B<->C plug still attached, just unpowered!
    assert st["c_board_powered"] is False
    assert st["leds"]["PWR_A"] == 1
    assert st["leds"]["PWR_B"] == 0
    assert st["leds"]["PWR_C"] == 0
    assert (m.r0, m.ar, m.ir, m.uar, m.mir_word) == (0, 0, 0, 0, 0)
    assert m.cm[0x70] == 0x12345678

    # Unpowered B & C pins read 'Z'
    s = sample_oscilloscope(m, ch1="T4", ch2="CN+8", timebase_ns_per_div=100.0)
    assert set(s["y2_states"]) == {"Z"}

    # A-board still runs standalone: timing pulses & SW->BUS work!
    m.set_jumper("A_TX8", "vertical")
    m.set_sw_byte(0xAA)
    m.set_switch("L4", 1)
    assert m.compute_bus().value == 0xAA and m.compute_bus().drivers == ["SW"]
    tr = m.press_kqd()
    assert tr["source"] == "A_BOARD"
    assert m.cycle_count == 1


# ----------------------------------------------------------------------
# Round 3 Acceptance Regressions (All 8 Independent-Audit Findings)
# ----------------------------------------------------------------------

def test_item1_m2114_cs_assert_respects_200ns_access_time() -> None:
    """Item 1: M2114 must NOT output data before its 200 ns RAM_OUT event after CS asserts."""
    # Case A: CS <- T3, LDAR <- BUS0, AR clocks on T3 (B_TX14=left), RAM[0x00]=0xA5 (BUS0=1)
    m = TrainerMachine()
    m.apply_experiment_preset(3)
    m.set_jumper("A_TX1", "horizontal")
    m.set_jumper("A_TX2", "horizontal")  # high freq: phase_ns=500, T3=1000..1425ns
    m.set_jumper("B_TX14", "left")       # AR clocks on T3
    m.ram.write(0x00, 0xA5)
    m.ar = 0x00
    m.set_patch("CS", "T3")
    m.set_patch("LDAR", "BUS0")
    m.press_kqd()

    rec = m.last_cycle_record
    assert rec is not None
    # Before 1200 ns (T3 + 200 ns), RAM MUST NOT have driven BUS0 high or latched AR!
    for t_ns, snap in rec.events:
        if t_ns < 1200.0:
            assert "RAM" not in snap.bus.drivers, f"RAM drove bus early at {t_ns} ns"
            assert snap.ar == 0x00, f"AR latched early at {t_ns} ns"
    first_bus0_hi = next(t for t, snap in rec.events if snap.bus.bit_states[-1] == "1")
    first_ar_a5 = next(t for t, snap in rec.events if snap.ar == 0xA5)
    assert first_bus0_hi == pytest.approx(1200.0)
    assert first_ar_a5 >= 1225.0
    assert m.ar == 0xA5 and m.ar_x == 0

    # Case B: Downstream register sampling simultaneously at T3+10ns (LDAR already 1) sees Z -> X!
    m2 = TrainerMachine()
    m2.apply_experiment_preset(3)
    m2.set_jumper("A_TX1", "horizontal")
    m2.set_jumper("A_TX2", "horizontal")
    m2.set_jumper("B_TX14", "left")
    m2.ram.write(0x00, 0xA5)
    m2.ar = 0x00
    m2.set_patch("CS", "T3")
    m2.set_switch("LDAR", 1)
    m2.press_kqd()
    assert m2.ar_x == 0xFF  # Sampled floating bus at 1010 ns BEFORE 1200 ns RAM_OUT!


def test_item2_long_acyclic_gate_chain_never_false_oscillates() -> None:
    """Item 2: 18-stage acyclic BUF chain settles completely with patch_oscillation=False."""
    m = TrainerMachine()
    m.apply_experiment_preset(1)
    # Build 18-gate acyclic chain (including rewiring in reverse order to exercise topological sort)
    for idx in range(1, 19):
        src = "+5V" if idx == 1 else f"EXT:B{idx - 1}"
        m.set_external_gate(f"B{idx}", "BUF", [src])
    # Also create an out-of-order downstream chain (C1 depends on C2, created by rewiring C1 after C2)
    m.set_external_gate("C1", "BUF", ["GND"])
    m.set_external_gate("C2", "BUF", ["EXT:B18"])
    m.set_external_gate("C1", "BUF", ["EXT:C2"])
    m.set_patch("LDAR", "EXT:C1")

    st = m.get_state()
    assert st["external"]["gate_outputs"]["B17"] == "1"
    assert st["external"]["gate_outputs"]["B18"] == "1"
    assert st["external"]["gate_outputs"]["C1"] == "1"
    assert st["controls"]["LDAR"] == 1
    assert st["controls"]["patch_oscillation"] is False

    # True combinational feedback loop still flags oscillation
    m.set_external_gate("RING", "NOT", ["EXT:RING"])
    assert m.get_active_controls().patch_oscillation is True


def test_item3_unknown_control_x_propagates_through_gated_clocks() -> None:
    """Item 3: Unknown X on LDPC/LDAR/LDDR1/LDCY merges hold vs clocked outcomes bit-by-bit."""
    # Exact repro: two external ports drive 0x01 and 0x00 -> BUS0=X -> LDPC; PC=00H in count mode -> 0000000X
    m = TrainerMachine()
    m.apply_experiment_preset(1)
    m.set_external_bus_port("P1", 0x01, "GND", active_low=True)
    m.set_external_bus_port("P2", 0x00, "GND", active_low=True)
    m.set_patch("LDPC", "BUS0")
    m.pc = 0x00

    # Probe sees LDPC=X
    s_ldpc = sample_oscilloscope(m, ch1="T4", ch2="LDPC", timebase_ns_per_div=100.0)
    assert set(s_ldpc["y2_states"]) == {"X"}

    m.press_kqd()
    assert m.pc == 0x00 and m.pc_x == 0x01
    assert m.get_state()["registers_bits"]["PC"] == "0000000X"

    # LDAR=X in parallel load mode (AR=0x00, BUS=0000000X -> AR=0000000X)
    m.set_patch("LDPC", None)
    m.set_patch("LDAR", "BUS0")
    m.ar = 0x00
    m.press_kqd()
    assert m.ar == 0x00 and m.ar_x == 0x01

    # LDDR1=X (DR1=0x05=00000101, BUS=0000000X -> hold=00000101, load=0000000X -> merge=00000X0X)
    m.set_patch("LDAR", None)
    m.set_patch("LDDR1", "BUS0")
    m.dr1 = 0x05
    m.press_kqd()
    assert m.get_state()["registers_bits"]["DR1"] == "00000X0X"

    # LDCY=X (CY=0, DR1=00H, DR2=FFH, S=1001, CN=1 -> /CN+8=0 -> hold=0, load=1 -> CY=X)
    m.set_patch("LDDR1", None)
    m.dr1, m.dr1_x = 0x00, 0x00
    m.dr2, m.dr2_x = 0xFF, 0x00
    m.set_switch("S3", 1)
    m.set_switch("S0", 1)
    m.set_switch("CN", 1)
    m.cy, m.cy_x = 0, 0
    m.set_patch("LDCY", "BUS0")
    m.press_kqd()
    assert m.cy_x == 1 and m.get_state()["registers_bits"]["CY"] == "X"


def test_item4_external_bus_port_reads_live_bus_enable_directly() -> None:
    """Item 4: External tri-state bus port OE wired directly to BUS0 sees live bus level."""
    m = TrainerMachine()
    m.apply_experiment_preset(1)
    m.set_sw_byte(0x01)
    m.set_switch("L4", 1)  # SW -> BUS (BUS0=1, BUS1=0)
    m.set_external_bus_port("EXT1", 0x03, "BUS0", active_low=False)

    bus = m.compute_bus()
    assert set(bus.drivers) == {"SW", "EXT(EXT1)"}
    assert bus.contention is True
    assert bus.bit_states == "000000X1"
    assert bus.x_mask == 0x02 and bus.conflict_bits == 0x02


def test_item5_toggling_data_switches_never_accelerates_backend_clock(tmp_path: Path) -> None:
    """Item 5: Toggling SW0 rapidly in ~2 Hz low-speed mode must NEVER add extra CPU cycles."""
    httpd, port = create_server("127.0.0.1", 0, eeprom_path=tmp_path / "sw_clock.json")
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    try:
        _req(base + "/api/preset", {"exp": 1})
        _req(base + "/api/switch", {"name": "KDP", "value": 0})
        _, b0 = _req(base + "/api/button", {"button": "KQD"})
        st0 = json.loads(b0)
        assert st0["running"] is True and st0["freq_mode"] == "low"
        c0 = st0["cycle_count"]

        t_start = time.monotonic()
        for _ in range(10):
            _req(base + "/api/switch", {"name": "SW0"})
        elapsed = time.monotonic() - t_start

        _, b1 = _req(base + "/api/state")
        st1 = json.loads(b1)
        assert st1["running"] is True
        # At 2 Hz (0.50 s/cycle), 10 rapid switch clicks in <0.4s must add 0 (at most 1 if slow host) cycles!
        max_allowed = 0 if elapsed < 0.40 else int(elapsed / 0.45) + 1
        assert (st1["cycle_count"] - c0) <= max_allowed
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_item6_eeprom_write_disk_failure_keeps_live_cm_clean_and_returns_500(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Item 6: Disk failure during CM write/import/reset preserves old live & persisted CM and returns 500."""
    import os

    eeprom_file = tmp_path / "fail_eeprom.json"
    httpd, port = create_server("127.0.0.1", 0, eeprom_path=eeprom_file)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    try:
        code, _ = _req_status(base + "/api/cm/write", {"addr": 0x7E, "hex": "AAAAAAAA", "label": "OLD"})
        assert code == 200

        def _boom(src: object, dst: object) -> None:
            raise OSError("Simulated disk full during os.replace")

        monkeypatch.setattr(os, "replace", _boom)

        for endpoint, payload in (
            ("/api/cm/write", {"addr": 0x7E, "hex": "BBBBBBBB", "label": "NEW"}),
            ("/api/cm/import", {"replace_all": False, "rows": [{"addr": 0x7E, "hex": "CCCCCCCC"}]}),
            ("/api/cm/reset", {}),
        ):
            code, body = _req_status(base + endpoint, payload)
            assert code == 500
            assert "error" in json.loads(body)

        # Live CM must STILL match old AAAAAAAA, and no orphan .tmp files may remain!
        _, cm_body = _req(base + "/api/cm")
        row = json.loads(cm_body)["rows"][0x7E]
        assert row["hex"] == "AAAAAAAA" and row["label"] == "OLD"
        assert list(tmp_path.glob("*.tmp")) == []
    finally:
        monkeypatch.undo()
        httpd.shutdown()
        httpd.server_close()

    # Restart server from same EEPROM image -> still AAAAAAAA (zero divergence!)
    httpd2, port2 = create_server("127.0.0.1", 0, eeprom_path=eeprom_file)
    t2 = threading.Thread(target=httpd2.serve_forever, daemon=True)
    t2.start()
    try:
        _, cm_body2 = _req(f"http://127.0.0.1:{port2}/api/cm")
        row2 = json.loads(cm_body2)["rows"][0x7E]
        assert row2["hex"] == "AAAAAAAA" and row2["label"] == "OLD"
    finally:
        httpd2.shutdown()
        httpd2.server_close()


def test_item7_scope_does_not_repeat_one_shot_startup_edge_as_periodic() -> None:
    """Item 7: One-shot P9 rising edge at 515 ns stays anchored on screen at 500 ns/div (never all-1)."""
    m = TrainerMachine()
    m.apply_experiment_preset(6)
    m.set_jumper("A_TX1", "horizontal")
    m.set_jumper("A_TX2", "horizontal")  # high freq: T2=500 ns -> MIR updates at 515 ns
    m.set_jumper("A_TX3", "horizontal")
    m.set_jumper("A_TX4", "horizontal")
    m.set_cm_word(0x00, encode_microinstruction(p=9, next_addr=0x00), "LOOP_P9")
    m.press_clr()
    m.set_switch("KDP", 0)
    m.running = True  # Pre-cycle state: MIR=0 (P9=0); cycle 0 sets P9=1 at 515 ns and holds 1 thereafter!

    s = sample_oscilloscope(m, ch1="P9", ch2="T2", timebase_ns_per_div=500.0)
    assert s["triggered"] is True
    assert s["y1_states"][0] == "0"
    assert s["y1_states"][-1] == "1"
    rise_t = next(t for t, st in zip(s["times_ns"], s["y1_states"]) if st == "1")
    assert 730.0 <= rise_t <= 770.0  # Real one-shot edge centered at 1.5 div (750 ns)!


def test_item8_ram_last_read_addr_and_trace_signals_capture_in_cycle_events() -> None:
    """Item 8: ram.last_read_addr records actual read address; trace signals include transient T1/T4 controls."""
    # Part A: CS <- T1 (reads addr 00H during T1), AR increments 00H -> 01H at T4 -> last_read_addr MUST be 00H!
    m = TrainerMachine()
    m.apply_experiment_preset(3)
    m.set_jumper("A_TX1", "horizontal")
    m.set_jumper("A_TX2", "horizontal")
    m.set_jumper("B_TX11", "horizontal")  # AR count +1
    m.ram.write(0x00, 0x33)
    m.ram.write(0x01, 0x44)
    m.ar = 0x00
    m.set_patch("CS", "T1")
    m.set_switch("LDAR", 1)
    tr_a = m.press_kqd()
    assert m.ar == 0x01
    assert m.ram.last_read_addr == 0x00
    assert "CS=1" in tr_a["signals"]

    # Part B: LDAR <- T4 loads AR <= 5AH -> trace signals MUST include LDAR=1!
    m2 = TrainerMachine()
    m2.apply_experiment_preset(1)
    m2.set_sw_byte(0x5A)
    m2.set_switch("L4", 1)  # SW -> BUS
    m2.set_patch("LDAR", "T4")
    tr_b = m2.press_kqd()
    assert m2.ar == 0x5A
    assert "AR <= 5AH" in tr_b["events"]
    assert "LDAR=1" in tr_b["signals"]


# ----------------------------------------------------------------------
# Round 4 Deep-Acceptance Regressions (All 6 Categories / 9 Independent Repros)
# ----------------------------------------------------------------------

def test_round4_1_cross_cycle_ram_access_preserves_200ns_delay() -> None:
    """Cross-cycle RAM read: CS<-NOT(T4) at 1925 ns must NOT finish at 2000 ns; ready only at 2125 ns."""
    m = TrainerMachine()
    m.apply_experiment_preset(3)
    m.set_jumper("A_TX1", "horizontal")
    m.set_jumper("A_TX2", "horizontal")  # high freq: phase_ns=500, cycle_ns=2000, T4 fall=1925 ns
    m.set_jumper("B_TX14", "left")       # AR clocks on T3; also test with T3 held high via A_TX6
    m.set_jumper("A_TX6", "horizontal")  # Hold T3 high so LDAR<-T1 triggers AR clock at 2010 ns (2025 ns Q)
    m.ram.write(0x00, 0x5A)
    m.ar = 0x00
    m.set_external_gate("NT4", "NOT", ["T4"])
    m.set_patch("CS", "EXT:NT4")
    m.set_patch("LDAR", "T1")
    m.set_switch("KDP", 0)

    # Cycle 0 (0..2000 ns): CS drops at T4=1500 ns, re-asserts at 1925 ns -> due at 2125 ns!
    m.press_kqd()
    rec0 = m.last_cycle_record
    assert rec0 is not None
    # At 2000 ns (end of cycle 0), RAM has only waited 75 ns -> BUS MUST still be floating Z (no 5AH yet!)
    assert rec0.events[-1][0] == pytest.approx(2000.0)
    assert "RAM" not in rec0.events[-1][1].bus.drivers
    assert rec0.events[-1][1].bus.floating is True

    # Cycle 1 (2000..4000 ns): AR clocks at 2010 ns (Q at 2025 ns) BEFORE 2125 ns -> latches X, NOT 5AH!
    m.step_cycle()
    rec1 = m.last_cycle_record
    assert rec1 is not None
    assert m.ar_x == 0xFF  # Sampled floating bus at 2010 ns, NOT future 5AH!
    # Verify exact 2125 ns arrival (125 ns into cycle 1) when AR stays stable (no LDAR overwrite)
    m2 = TrainerMachine()
    m2.apply_experiment_preset(3)
    m2.set_jumper("A_TX1", "horizontal")
    m2.set_jumper("A_TX2", "horizontal")
    m2.ram.write(0x00, 0x5A)
    m2.ar = 0x00
    m2.set_external_gate("NT4", "NOT", ["T4"])
    m2.set_patch("CS", "EXT:NT4")
    m2.set_switch("KDP", 0)
    m2.press_kqd()   # Cycle 0: CS asserts at 1925 ns
    m2.step_cycle()  # Cycle 1: RAM_OUT due at local 125 ns (2125 ns absolute)
    rec2 = m2.last_cycle_record
    assert rec2 is not None
    for t_ns, snap in rec2.events:
        if t_ns < 125.0:
            assert "RAM" not in snap.bus.drivers, f"RAM drove bus early at local {t_ns} ns"
    first_ready = next(t for t, snap in rec2.events if "RAM" in snap.bus.drivers and snap.bus.value == 0x5A)
    assert first_ready == pytest.approx(125.0)


def test_round4_2_nand_sr_latch_holds_state_after_release() -> None:
    """Two cross-coupled NAND gates form an active-low SR latch that holds state without oscillating."""
    m = TrainerMachine()
    m.apply_experiment_preset(1)
    # Active-low /S = EXT_IN0, /R = EXT_IN1
    m.set_external_input("EXT_IN0", 0)  # /S = 0 (SET)
    m.set_external_input("EXT_IN1", 1)  # /R = 1
    m.set_external_gate("Q", "NAND", ["EXT_IN0", "EXT_IN1"])
    m.set_external_gate("QB", "NAND", ["EXT_IN1", "EXT:Q"])
    m.set_external_gate("Q", "NAND", ["EXT_IN0", "EXT:QB"])

    st_set = m.get_state()
    assert st_set["external"]["gate_outputs"]["Q"] == "1"
    assert st_set["external"]["gate_outputs"]["QB"] == "0"
    assert st_set["controls"]["patch_oscillation"] is False

    # Release SET (/S = 1, /R = 1 -> HOLD): MUST keep Q=1, QB=0 with NO false oscillation!
    m.set_external_input("EXT_IN0", 1)
    st_hold1 = m.get_state()
    assert st_hold1["external"]["gate_outputs"]["Q"] == "1"
    assert st_hold1["external"]["gate_outputs"]["QB"] == "0"
    assert st_hold1["controls"]["patch_oscillation"] is False

    # Now RESET (/S = 1, /R = 0 -> Q=0, QB=1) and release -> MUST hold Q=0, QB=1!
    m.set_external_input("EXT_IN1", 0)
    st_rst = m.get_state()
    assert st_rst["external"]["gate_outputs"]["Q"] == "0"
    assert st_rst["external"]["gate_outputs"]["QB"] == "1"
    assert st_rst["controls"]["patch_oscillation"] is False

    m.set_external_input("EXT_IN1", 1)
    st_hold0 = m.get_state()
    assert st_hold0["external"]["gate_outputs"]["Q"] == "0"
    assert st_hold0["external"]["gate_outputs"]["QB"] == "1"
    assert st_hold0["controls"]["patch_oscillation"] is False


def test_round4_3_unknown_cs_merges_ram_and_unknown_ldpc_matches_probe() -> None:
    """Unknown CS=X merges RAM hold vs write (00H vs AAH -> X0X0X0X0); X patched to high LDPC agrees with probe."""
    # Part A: CS = X (via BUF of unpowered /IR0 -> X), RAM[0x00]=0x00, BUS=0xAA, WE=1 -> X0X0X0X0!
    m = TrainerMachine()
    m.apply_experiment_preset(3)  # C-board unplugged -> /IR0 is Z -> BUF(/IR0) is X!
    m.set_external_gate("XSIG", "BUF", ["/IR0"])
    m.ram.write(0x00, 0x00)
    m.ar = 0x00
    m.set_sw_byte(0xAA)
    m.set_switch("L4", 1)  # SW -> BUS = 0xAA
    m.set_switch("WE", 1)
    m.set_patch("CS", "EXT:XSIG")

    m.press_kqd()
    assert m.ram.data[0x00] == 0x00 and m.ram.x_mask[0x00] == 0xAA
    assert m.get_state()["ram_bits"][0x00] == "X0X0X0X0" if "ram_bits" in m.get_state() else True
    from experiment_cpu.hardware.logic4 import bits_to_str
    assert bits_to_str(m.ram.data[0x00], m.ram.x_mask[0x00], 0, 8) == "X0X0X0X0"

    # Part B: Unknown X patched onto ALREADY-HIGH LDPC switch: probe reads X AND PC merges hold/inc -> 0000000X!
    m2 = TrainerMachine()
    m2.apply_experiment_preset(1)
    m2.set_external_gate("XSIG", "BUF", ["/IR0"])
    m2.set_switch("LDPC", 1)  # Switch already pressed HIGH
    m2.set_patch("LDPC", "EXT:XSIG")
    m2.pc = 0x00

    s_probe = sample_oscilloscope(m2, ch1="T4", ch2="LDPC", timebase_ns_per_div=100.0)
    assert set(s_probe["y2_states"]) == {"X"}
    m2.press_kqd()
    assert m2.pc == 0x00 and m2.pc_x == 0x01
    assert m2.get_state()["registers_bits"]["PC"] == "0000000X"


def test_round4_4_external_bus_port_unknown_oe_preserves_agreeing_bits() -> None:
    """Two ports driving A5H where second port OE=X must yield A5H (both on & off agree on all 8 bits)."""
    m = TrainerMachine()
    m.apply_experiment_preset(1)
    m.set_external_gate("XSIG", "BUF", ["/IR0"])  # Unplugged C-board -> Z -> BUF(Z) = X
    m.set_external_bus_port("P1", 0xA5, "GND", active_low=True)       # Always ON -> A5H
    m.set_external_bus_port("P2", 0xA5, "EXT:XSIG", active_low=False) # OE = X -> off=A5H, on=A5H!

    bus = m.compute_bus()
    assert bus.value == 0xA5 and bus.x_mask == 0x00 and bus.z_mask == 0x00
    assert bus.bit_states == "10100101"

    # If P2 differs only on bit 0 (0xA4), bits 7..1 stay known and ONLY bit 0 becomes X!
    m.set_external_bus_port("P2", 0xA4, "EXT:XSIG", active_low=False)
    bus2 = m.compute_bus()
    assert bus2.bit_states == "1010010X" and bus2.x_mask == 0x01

    # Solo uncertain driver (no definite driver): off=Z vs on=A4H -> XXXXXXXX
    m.remove_external_bus_port("P1")
    bus3 = m.compute_bus()
    assert bus3.bit_states == "XXXXXXXX" and bus3.x_mask == 0xFF


def test_round4_5_scope_wide_timebase_pre_trigger_and_deleted_gate_frozen_replay() -> None:
    """Wide 50 us/div timebase aligns one-shot P9 at 75 us (1.5 div); frozen single-shot replays deleted EXT gate."""
    # Part A: One-shot P9 rising at 515 ns aligned to 1.5 div at BOTH 500 ns/div AND 50 us/div!
    m = TrainerMachine()
    m.apply_experiment_preset(6)
    m.set_jumper("A_TX1", "horizontal")
    m.set_jumper("A_TX2", "horizontal")
    m.set_jumper("A_TX3", "horizontal")
    m.set_jumper("A_TX4", "horizontal")
    m.set_cm_word(0x00, encode_microinstruction(p=9, next_addr=0x00), "LOOP_P9")
    m.press_clr()
    m.set_switch("KDP", 0)
    m.running = True

    s_wide = sample_oscilloscope(m, ch1="P9", ch2="T2", timebase_ns_per_div=50_000.0)
    assert s_wide["triggered"] is True
    assert s_wide["y1_states"][0] == "0"
    assert s_wide["y1_states"][-1] == "1"
    first_hi_ns = next(t for t, st in zip(s_wide["times_ns"], s_wide["y1_states"]) if st == "1")
    # Pre-trigger is 1.5 * 50 us = 75,000 ns (sample step ~1,253 ns)
    assert 74_000.0 <= first_hi_ns <= 77_000.0

    # Part B: Capture EXT:G1 in single-shot, then delete G1 -> frozen replay MUST still succeed!
    m2 = TrainerMachine()
    m2.apply_experiment_preset(1)
    m2.set_jumper("A_TX1", "horizontal")
    m2.set_jumper("A_TX2", "horizontal")
    m2.set_external_gate("G1", "NOT", ["T4"])
    m2.press_kqd()
    shot_before = sample_oscilloscope(m2, ch1="T4", ch2="EXT:G1", timebase_ns_per_div=100.0)
    assert shot_before["single_shot"] is True and "0" in shot_before["y2_states"] and "1" in shot_before["y2_states"]

    m2.remove_external_gate("G1")
    shot_after = sample_oscilloscope(m2, ch1="T4", ch2="EXT:G1", timebase_ns_per_div=100.0)
    assert shot_after["y2_states"] == shot_before["y2_states"]

    # After CLR wipes the frozen record, probing the deleted gate properly raises ValueError
    m2.press_clr()
    with pytest.raises(ValueError):
        sample_oscilloscope(m2, ch1="T4", ch2="EXT:G1", timebase_ns_per_div=100.0)


def test_round4_6_identical_ram_byte_read_addr_and_sampling_edge_ld1_trace() -> None:
    """Consecutive reads 00H->01H with identical 0xCC update last_read_addr; LD1<-T4 records LD1=1 in trace."""
    # Part A: RAM[0x00] = 0xCC, RAM[0x01] = 0xCC; read 00H then auto-increment AR->01H and read 01H!
    m = TrainerMachine()
    m.apply_experiment_preset(3)
    m.set_jumper("A_TX1", "horizontal")
    m.set_jumper("A_TX2", "horizontal")
    m.set_jumper("B_TX11", "horizontal")  # AR auto-increment
    m.ram.write(0x00, 0xCC)
    m.ram.write(0x01, 0xCC)
    m.ar = 0x00
    m.set_switch("CS", 1)
    m.set_switch("WE", 0)
    m.set_switch("LDAR", 1)

    m.press_kqd()  # T4 increments AR 00H -> 01H at 1525 ns -> RAM_OUT completes 01H read at 1725 ns!
    assert m.ar == 0x01
    assert m.ram.last_read_addr == 0x01

    # Part B: LD1 <- T4 loads PC <= 5AH; trace signals MUST report LD1=1 (NOT LD1=0)!
    m2 = TrainerMachine()
    m2.apply_experiment_preset(1)
    m2.set_sw_byte(0x5A)
    m2.set_switch("L4", 1)     # SW -> BUS
    m2.set_switch("LDPC", 1)
    m2.set_patch("LD1", "T4")
    tr = m2.press_kqd()
    assert m2.pc == 0x5A
    assert "PC <= 5AH" in tr["events"]
    assert "LD1=1" in tr["signals"]
    assert "LD1=0" not in tr["signals"]
