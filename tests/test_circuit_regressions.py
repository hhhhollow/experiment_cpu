"""Pin-level and Chapter 4 acceptance cases independent of the factory microprogram."""

import json
from pathlib import Path

import pytest

from experiment_cpu.hardware import TrainerMachine, encode_microinstruction, sample_oscilloscope
from experiment_cpu.server import _import_rom


def test_table_4_14_on_blank_control_memory():
    # Table 4-13, pp. 92–94, entries reached by Table 4-14 (p. 97).
    rom = {
        0x05: 0x00000608, 0x08: 0x00000017, 0x17: 0x00320D18, 0x18: 0x04C00120,
        0x22: 0x006A0032, 0x23: 0x00AA0033, 0x25: 0x00600035, 0x26: 0x00600036,
        0x29: 0x00600039, 0x2A: 0x01002005, 0x2B: 0x00320D3B, 0x2C: 0x00320D3C,
        0x32: 0x0404C240, 0x33: 0x04400240, 0x35: 0x00A80045, 0x36: 0x011CC005,
        0x39: 0x00A80049, 0x3B: 0x0504C005, 0x3C: 0x0480004C, 0x41: 0x00044170,
        0x43: 0x081CC170, 0x45: 0x611CCE85, 0x49: 0x191CC005, 0x4C: 0xA81A0250,
        0x50: 0x0504C005, 0x51: 0x07280005, 0x52: 0xA9190D05, 0x62: 0x001CC064,
        0x63: 0xA81CC065, 0x64: 0x05000005, 0x65: 0x05000005, 0x72: 0x06280062,
        0x73: 0x06280063,
    }
    m = TrainerMachine()
    m.apply_experiment_preset(6)
    _import_rom(m, {"rows": [{"addr": k, "word": v} for k, v in rom.items()]})
    m.ram.load_bytes(0, bytes.fromhex("B0 08 B1 07 C2 03 51 94 68 25 3D C5 11 C8 10 76 A0"))
    m.uar = 0x17
    m.set_switch("KDP", 0)
    for reg, expected in (("r0", 8), ("r1", 7), ("r2", 7), ("r1", 1), ("r0", 0xF6), ("r0", 7)):
        m.run_until_stop(32)
        assert m.stop_reason == "DZ_SINGLE_INSTR"
        assert getattr(m, reg) == expected
    for addr, expected in ((1, 4), (1, 0xFB), (0x11, 1)):
        m.run_until_stop(32)
        assert m.ram.data[addr] == expected
    m.run_until_stop(32)
    assert m.pc == 0x10
    m.run_until_stop(32)
    assert m.stop_reason == "TJ_HALT"


@pytest.mark.parametrize("a,b", [(0, 255), (255, 0), (1, 255), (21, 19), (255, 3),
                                 (127, 128), (128, 128), (200, 200), (255, 255)])
def test_unsigned_multiply_rom(a, b):
    m = TrainerMachine()
    m.apply_experiment_preset(6)
    image = Path(__file__).resolve().parents[1] / "examples" / "mul8.json"
    _import_rom(m, json.loads(image.read_text()))
    for jumper in ("B_TX3", "B_TX5", "B_TX15", "A_TX3"):
        m.set_jumper(jumper, "horizontal")
    m.set_patch("R0-SR", "CY")
    m.set_patch("R1-SR", "TL-R")
    m.set_sw_byte(0xF7)
    # INC R2 after MUL goes through the ordinary P(6) check again.
    m.ram.load_bytes(0, [0x41, b, 0x42, a, 0xF0, 0xA2, 0x70])
    m.r0 = 0xCC
    m.uar = 0x57
    m.set_switch("KDP", 0)
    m.run_until_stop(150)
    assert m.stop_reason == "TJ_HALT"
    assert ((m.r0 << 8) | m.r1) == a * b
    assert m.r2 == ((a + 1) & 0xFF)


@pytest.mark.parametrize("tx,p,vector", [("vertical", 7, False), ("horizontal", 7, True),
                                          ("vertical", 9, False), ("horizontal", 9, False)])
def test_u9_vector_and_interrupt_clear_are_independent(tx, p, vector):
    m = TrainerMachine()
    m.apply_experiment_preset(6)
    m.set_jumper("A_TX", tx)
    m.press_intr()
    m.set_cm_word(0, encode_microinstruction(p=p, ldar=1))
    m.press_kqd()
    assert m.ar == (0xF0 if vector else 0)
    assert ("VEC(F0H)" in m.compute_bus().drivers) == vector
    assert m.intr == int(p != 7)
    assert m.get_state()["leds"]["BUS"] == m.compute_bus().value


def test_interrupt_return_and_second_request():
    m = TrainerMachine()
    m.apply_experiment_preset(6)
    m.set_switch("KDP", 0)
    m.set_sw_byte(0x30)
    m.ram.load_bytes(0, [0xA0, 0xA1, 0x70])
    m.ram.load_bytes(0x30, [0xA2, 0x18, 0xF0])  # INC R2, JMP indirect [F0]
    m.uar = 0x57
    for return_pc in (1, 2):
        m.run_until_stop(32)  # Main instruction, then DZ
        assert m.pc == return_pc
        m.press_intr()  # Raise the request before this instruction's P(6) check.
        m.run_until_stop(32)  # ISR increments R2
        assert (m.ram.data[0xF0], m.r2, m.intr) == (return_pc, return_pc, 0)
        m.run_until_stop(32)
        assert m.pc == return_pc
    m.run_until_stop(32)
    assert (m.stop_reason, m.r0, m.r1) == ("TJ_HALT", 1, 1)


def test_t4_drives_carry_bus_registers_and_scope():
    m = TrainerMachine()
    m.apply_experiment_preset(1)
    for jumper in ("A_TX1", "A_TX2"):
        m.set_jumper(jumper, "horizontal")
    m.dr1, m.dr2 = 0, 0xFF
    for switch in ("L5", "S3", "S0", "LDCY"):
        m.set_switch(switch, 1)
    m.set_jumper("B_TX2", "vertical")
    m.set_switch("KDP", 0)
    m.press_kqd()
    # Causally: T4·LDCY clocks U25 at T4+10ns BEFORE /CN+8 falls at T4+38ns, so CY samples pre-edge /CN+8=1 -> CY=0!
    assert m.cy == 0 and m.cy_x == 0
    assert m.compute_bus().value == 0xFF
    assert m.compute_bus(in_t4_pulse=True).value == 0
    scope = sample_oscilloscope(m, "CN+8", "BUS0", 100)
    for trace in ("y1", "y2"):
        assert scope[trace][0] == 1 and min(scope[trace]) == 0 and scope[trace][-1] == 1
    m.set_jumper("B_TX2", "ground")
    m.set_switch("CN", 1)
    assert m.compute_bus(in_t4_pulse=True).value == 0xFF


def test_m2114_chip_select_and_read_between_write_pulses():
    m = TrainerMachine()
    m.set_switch("CS", 1)
    m.set_switch("WE", 1)
    m.ram.write(0, 0x5A)
    assert m.compute_bus().drivers == ["RAM"]
    assert m.compute_bus(in_t3_pulse=True).floating
    m.set_jumper("B_TX10", "right")
    for cs in (0, 1):
        m.set_switch("CS", cs)
        assert m.compute_bus().floating
        m.press_kqd()
        assert m.ram.data[0] == 0x5A


def test_mar_external_branch_and_disconnected_input():
    m = TrainerMachine()
    m.apply_experiment_preset(6)
    m.set_patch("MAR6", "/MS3")
    m.set_jumper("C_TX1", "horizontal")
    m.set_jumper("C_TX4", "horizontal")
    m.set_cm_word(0, encode_microinstruction(p=3, next_addr=1))
    m.cy = 1
    m.press_kqd()
    assert m.uar == 0x41  # route the carry branch to bit 6 in place of bit 3
    m.set_patch("MAR6", None)
    m.press_clr()
    m.cy = 1
    m.press_kqd()
    assert m.uar == 1


def test_scope_long_window_halt_and_capture_limit():
    m = TrainerMachine()
    m.apply_experiment_preset(6)
    for jumper in ("A_TX1", "A_TX2", "A_TX3"):
        m.set_jumper(jumper, "horizontal")
    m.set_switch("KDP", 0)
    m.ram.load_bytes(0, [0xA0] * 80 + [0x70])
    m.uar = 0x57
    m.press_kqd()
    before = m.get_state()
    scope = sample_oscilloscope(m, "T4", "BUS0", 200_000_000)
    assert scope["halted_in_window"] and not scope["truncated"]
    assert scope["halted_at_ns"] is not None
    assert all(v == 0 for t, v in zip(scope["times_ns"], scope["y1"]) if t > scope["halted_at_ns"] + 1e6)
    assert m.get_state() == before
    m.ram.load_bytes(0, [0xA0] * 256)
    scope = sample_oscilloscope(m, "T4", "BUS0", 200_000_000)
    assert scope["truncated"] and not scope["halted_in_window"]
    assert scope["times_ns"][-1] == pytest.approx(scope["captured_ns"])
    assert scope["captured_ns"] < scope["total_ns"]


def test_a_tx8_vertical_with_c_board_preserves_c_exclusive_signals_and_models_ttl_conflict():
    """Issue 1: A_TX8 only tri-states A-board U1/U2/U5/U7; C-board P/DZ/TJ//P7 stay live and shared lines conflict."""
    m = TrainerMachine()
    m.apply_experiment_preset(6)
    m.set_jumper("A_TX8", "vertical")  # Forgot to set A_TX8 horizontal with C-board seated!
    m.ir = 0x03
    m.uar = 0x03  # 03H: SW->BUS->DR1 (b=1, a=1), TJ=1, P(4), next=50H
    m.set_sw_byte(0xAA)
    m.set_switch("KDP", 0)

    entry = m.press_kqd()
    ctrl = m.get_active_controls()
    st = m.get_state()

    # Both boards are driving shared control lines -> TTL contention
    assert ctrl.source == "A+C"
    assert ctrl.a_c_conflict is True
    assert ctrl.control_contention is True
    assert "LDDR1" in ctrl.contention_signals
    assert "/SW-BUS" in ctrl.contention_signals
    assert entry["control_contention"] is True

    # Active-high LDDR1 is pulled low (0 & 1 = 0) by unpressed A-board switch -> DR1 failed to load
    assert ctrl.lddr1 == 0
    assert m.dr1 == 0x00
    # Active-low /SW-BUS resolves active (0 | 1 = 1) -> SW still drives BUS!
    assert ctrl.sw_bus == 1
    assert m.compute_bus().value == 0xAA

    # C-board exclusive P(4), P4 LED, TJ LED, and TJ halt STILL work despite A_TX8=vertical!
    assert ctrl.p_field == 4
    assert ctrl.tj == 1
    assert st["leds"]["P"]["P4"] == 1
    assert st["leds"]["TJ"] == 1
    assert m.uar == 0x53  # P(4) with IR[1:0]=11 branched 50H -> 53H!
    assert m.running is False
    assert m.stop_reason == "TJ_HALT"

    # C-board exclusive /P7 still clears INTR and drives U9 vector F0H when A_TX=horizontal
    m.press_clr()
    m.press_intr()
    assert m.intr == 1
    m.uar = 0x5F  # p=7, ldar=1
    m.press_kqd()
    assert m.intr == 0
    assert "VEC(F0H)" in m.compute_bus().drivers


def test_intr_is_asynchronously_cleared_and_suppressed_by_p7():
    """Issue 2: Backplane /P7 directly drives U25B /2Rd async clear (independent of T4 and A_TX5)."""
    m = TrainerMachine()
    m.apply_experiment_preset(6)

    # 1. Execute 58H (P=7) so MIR holds P=7; pressing INTR while MIR.p==7 must be suppressed
    m.uar = 0x58
    m.press_kqd()
    assert m.get_active_controls().p_field == 7
    m.press_intr()
    assert m.intr == 0

    # 2. Switch A_TX5 horizontal (T4 pulled up to +5V); load a non-P7 MIR, raise INTR,
    #    then single-step 58H: async /P7 at T2 MUST clear INTR even without a T4 rising edge!
    m.press_clr()
    m.set_jumper("A_TX5", "horizontal")
    m.press_intr()
    assert m.intr == 1
    m.uar = 0x58
    m.press_kqd()
    assert m.intr == 0
    # Pressing INTR while MIR still holds P=7 with A_TX5 horizontal remains suppressed
    m.press_intr()
    assert m.intr == 0

    # 3. Verify INTR clears immediately at T2 (not delayed until T4) when MIR loads P=7
    m.set_jumper("A_TX5", "vertical")
    m.press_clr()
    m.press_intr()
    assert m.intr == 1
    m.uar = 0x58
    m.press_kqd()
    rec = m.last_cycle_record
    assert rec is not None
    # Pre-T2: INTR still 1; immediately after MIR loads P=7 at T2+REG_CLK_TO_Q_NS: /P7 clears INTR before T3!
    assert rec.events[0][1].intr == 1
    t2_end = 2.0 * rec.phase_ns
    t_clear = next(t for t, s in rec.events if s.intr == 0)
    assert rec.phase_ns < t_clear < t2_end
    assert m.intr == 0


def test_unplugging_c_board_clears_volatile_registers_and_keeps_eeprom():
    """Issue 3: Unplugging C-board cuts +5V to uAR/MIR/IR while preserving 2816 EEPROM."""
    m = TrainerMachine()
    m.apply_experiment_preset(6)
    custom_word = encode_microinstruction(b=1, a=3, next_addr=0x01)
    m.set_cm_word(0x70, custom_word, "PERSIST")

    m.set_sw_byte(0x03)
    m.press_kqd()  # 00H: SW(03H)->IR, uAR->01H, MIR!=0
    assert m.ir == 0x03 and m.uar == 0x01 and m.mir_word != 0

    # Unplug C-board -> volatile C-board registers power off to 0
    m.set_c_board_connected(False)
    st = m.get_state()
    assert (m.uar, m.ir, m.mir_word) == (0, 0, 0)
    assert (st["registers"]["uAR"], st["registers"]["IR"], st["registers"]["MIR"]) == (0, 0, 0)
    assert m.cm[0x70] == custom_word

    # Re-plug C-board -> old pre-unplug MIR must NOT drive the bus
    m.set_c_board_connected(True)
    assert m.mir_word == 0
    assert m.compute_bus().floating is True


def test_k40_respects_c_tx1_and_does_not_corrupt_running_stop_reason():
    """Issue 5: K40 routes through C_TX1 for MAR6 /Sd and never sets stop_reason='K40' while running."""
    m = TrainerMachine()
    m.apply_experiment_preset(6)

    # C_TX1 vertical (default): K40 -> 0x40
    m.press_k40()
    assert m.uar == 0x40 and m.stop_reason == "K40"

    # C_TX1 horizontal (disconnected or tied +5V): K40 clears MAR5..0 and does NOT force MAR6=1
    m.set_jumper("C_TX1", "horizontal")
    m.press_k40()
    assert m.uar == 0x00
    m.set_patch("MAR6", "+5V")
    m.press_k40()
    assert m.uar == 0x00
    m.set_patch("MAR6", "GND")
    m.press_k40()
    assert m.uar == 0x40  # External low still asserts MAR6 /Sd

    # While running=True, pressing K40 must NOT produce contradictory running=True + stop_reason='K40'
    m.set_patch("MAR6", None)
    m.set_jumper("C_TX1", "vertical")
    m.set_jumper("A_TX3", "horizontal")
    m.set_switch("KDP", 0)
    m.uar = 0x57
    m.press_kqd()
    assert m.running is True and m.stop_reason == "RUNNING"
    m.press_k40()
    assert m.uar == 0x40
    assert m.running is True
    assert m.stop_reason == "RUNNING"


def test_expanded_patch_sources_targets_and_full_board_scope_single_shot():
    """Issue 6: Active-high P1..P15, IR/BUS sources, custom control targets, full scope probes & single-shot."""
    m = TrainerMachine()
    m.apply_experiment_preset(6)

    # 1. Active-high P9 feeds R0-SR (opposite polarity to /P9!)
    m.set_jumper("B_TX3", "horizontal")
    m.set_patch("R0-SR", "P9")
    m.r0 = 0x00
    m.ir = 0x00  # Rd = R0
    m.set_cm_word(0x60, encode_microinstruction(ldri=1, ys=1, p=9, next_addr=0x61))
    m.uar = 0x60
    m.press_kqd()
    assert m.r0 == 0x80  # P9=1 shifted into R0 MSB!

    # 2. Custom user microcommand: P10 drives LDAR and /P10 drives /F0-BUS (U9)
    m.set_jumper("A_TX", "vertical")  # Normal /P7 disabled on U9
    m.set_patch("LDAR", "P10")
    m.set_patch("/F0-BUS", "/P10")
    m.set_cm_word(0x61, encode_microinstruction(p=10, next_addr=0x62))
    m.ar = 0x00
    m.press_kqd()
    assert m.ar == 0xF0

    # 3. /IR7 branches MAR6 via C_TX1 horizontal
    m.set_jumper("C_TX1", "horizontal")
    m.set_patch("MAR6", "/IR7")
    m.ir = 0x80  # IR7=1 -> /IR7=0 -> MAR6 preset!
    m.set_cm_word(0x62, encode_microinstruction(next_addr=0x01))
    m.press_kqd()
    assert m.uar == 0x41

    # 4. Full-board scope probes & Single-Shot capture in KDP=1 single-step mode
    m2 = TrainerMachine()
    m2.apply_experiment_preset(1)
    m2.set_jumper("A_TX1", "horizontal")
    m2.set_jumper("A_TX2", "horizontal")
    m2.set_jumper("A_TX9", "right")
    m2.set_sw_byte(0x01)
    m2.set_switch("L4", 1)  # SW->BUS
    assert m2.kdp == 1
    m2.press_kqd()
    assert m2.running is False
    shot = sample_oscilloscope(m2, ch1="T4", ch2="BUS0", timebase_ns_per_div=100.0)
    assert shot["single_shot"] is True
    assert shot["capture_mode"] == "single_shot"
    assert max(shot["y1"]) == 1.0 and min(shot["y1"]) == 0.0
    assert "1" in shot["y2_states"] and "Z" in shot["y2_states"]

    # Probe newly exposed board pins (P9, /SW-BUS, MAR6, R0-SR, TL-R, INTR, OF)
    shot_extra = sample_oscilloscope(m, ch1="P10", ch2="MAR6", timebase_ns_per_div=100.0)
    assert shot_extra["ch1"] == "P10" and shot_extra["ch2"] == "MAR6"
    assert sample_oscilloscope(m2, ch1="/SW-BUS", ch2="R0-SR", timebase_ns_per_div=100.0)["y1"][0] == 0.0

    # Unknown probe raises ValueError (no silent rewrite to T4 / CN+8)
    with pytest.raises(ValueError):
        sample_oscilloscope(m2, ch1="BAD_PROBE", ch2="T4")


def test_scope_early_t1_trigger_on_single_cycle_halt_preserves_t1_pulse():
    """Issue 7: High-freq CH1=T1 trigger when halting on cycle 0 must NOT clip the T1 pulse."""
    m = TrainerMachine()
    m.apply_experiment_preset(6)
    m.set_jumper("A_TX1", "horizontal")
    m.set_jumper("A_TX2", "horizontal")
    m.set_switch("KDP", 0)
    m.uar = 0x17  # HLT (TJ=1): executes 1 cycle and halts at end of cycle 0!
    m.running = True

    scope = sample_oscilloscope(m, ch1="T1", ch2="T4", timebase_ns_per_div=100.0)
    assert scope["y1"][0] == 0.0        # Pre-trigger baseline before T1
    assert max(scope["y1"]) == 1.0      # T1 pulse fully captured (not clipped to all-0)!
    t1_rise = next(t for t, v in zip(scope["times_ns"], scope["y1"]) if v > 0.5)
    t1_fall = next(t for t, v in zip(scope["times_ns"], scope["y1"]) if v < 0.5 and t > t1_rise)
    assert 140.0 <= t1_rise <= 160.0    # Trigger edge aligned at 1.5 div (150 ns)
    assert 565.0 <= t1_fall <= 585.0    # 425 ns pulse width (85% of 500 ns phase)
