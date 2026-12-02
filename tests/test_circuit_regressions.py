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
    assert m.cy == 1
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
    assert all(v == 0 for t, v in zip(scope["times_ns"], scope["y1"]) if t > 2e6)
    assert m.get_state() == before
    m.ram.load_bytes(0, [0xA0] * 256)
    scope = sample_oscilloscope(m, "T4", "BUS0", 200_000_000)
    assert scope["truncated"] and not scope["halted_in_window"]
    assert scope["times_ns"][-1] == pytest.approx(scope["captured_ns"])
    assert scope["captured_ns"] < scope["total_ns"]
