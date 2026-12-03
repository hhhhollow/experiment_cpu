"""Independent acceptance checks for continuous operation and board wiring.

Run from the experiment_cpu project with uv run pytest.
"""

import pytest

from experiment_cpu.hardware import TrainerMachine, sample_oscilloscope
from experiment_cpu.hardware.machine import read_signal_4val


def isolated_machine():
    machine = TrainerMachine()
    machine.apply_experiment_preset(1)
    for jumper in ("A_TX1", "A_TX2", "A_TX8"):
        machine.set_jumper(jumper, "horizontal")
    return machine


def pending_read(load_ar=False, second_byte=0xA5):
    machine = isolated_machine()
    if load_ar:
        machine.set_jumper("A_TX6", "horizontal")
        machine.set_jumper("B_TX14", "left")
        machine.set_patch("LDAR", "T1")
    machine.ram.write(0, 0x5A)
    machine.ram.write(0x5A, second_byte)
    machine.set_external_gate("select", "NOT", ["T4"])
    machine.set_patch("CS", "EXT:select")
    machine.set_switch("KDP", 0)
    machine.press_kqd()
    record = machine.last_cycle_record
    assert machine.running and record.events[-1][1].bus.bit_states == "ZZZZZZZZ"
    return machine


def held_unknown_bit():
    machine = isolated_machine()
    machine.set_external_bus_port("a", 0x80, "GND")
    machine.set_external_bus_port("b", 0x00, "GND")
    machine.set_patch("LDDR2", "+5V")
    machine.press_kqd()  # Latch the one differing bit in DR2.
    assert machine.dr2_x == 0x80
    machine.set_patch("LDDR2", None)
    machine.remove_external_bus_port("a")
    machine.remove_external_bus_port("b")
    return machine


def test_documented_waveform_through_public_scope_call():
    machine = pending_read()
    before = machine.cycle_count
    scope = sample_oscilloscope(machine, ch1="T1", ch2="BUS1", timebase_ns_per_div=100)
    assert scope["triggered"] and machine.cycle_count == before

    def first_high(channel):
        return next(t for t, val in zip(scope["times_ns"], scope[channel]) if val == "1")

    assert first_high("y2_states") - first_high("y1_states") == pytest.approx(125.0, abs=3.0)


def test_live_state_reports_actual_ram_output_at_the_boundary():
    machine = pending_read()
    live = machine.get_state()["bus"]
    assert live["bit_states"] == machine.last_cycle_record.events[-1][1].bus.bit_states
    assert live["drivers"] == [] and live["floating"]
    assert machine.compute_bus().floating


def test_disconnected_switch_does_not_complete_or_cancel_an_unrelated_read():
    def run(click_switch):
        machine = pending_read(load_ar=True)
        if click_switch:
            machine.set_switch("SW7", 1)  # SW buffer is disabled throughout.
        machine.step_cycle()
        rec = machine.last_cycle_record
        at_25 = next(s for t, s in rec.events if t == 25.0)
        return at_25.bus.bit_states, at_25.ar, at_25.ar_x

    baseline = run(False)
    assert baseline == ("ZZZZZZZZ", 0, 0xFF)
    assert run(True) == baseline


def test_continuously_selected_ram_keeps_driving_across_cycle_boundaries():
    machine = isolated_machine()
    machine.ram.write(0, 0x5A)
    machine.set_patch("CS", "+5V")
    machine.set_switch("KDP", 0)
    for advance in (machine.press_kqd, machine.step_cycle):
        advance()
        record = machine.last_cycle_record
        assert record is not None
        assert {(snap.ar, snap.bus.bit_states) for _, snap in record.events} == {(0, "01011010")}
        assert machine.compute_bus().drivers == ["RAM"]


def test_new_unknown_address_restarts_access_after_early_ar_clock():
    # The only nonzero byte is RAM[0]. Address uncertainty preserves its zero bits.
    machine = pending_read(load_ar=True, second_byte=0)
    machine.step_cycle()
    record = machine.last_cycle_record
    levels = [(t, snap.bus.bit_states) for t, snap in record.events]
    assert all(bits == "ZZZZZZZZ" for t, bits in levels if t < 225)
    assert (225.0, "0X0XX0X0") in levels


def test_onboard_pc_tristate_treats_unknown_enable_as_optional():
    def run(enable):
        machine = held_unknown_bit()
        machine.set_external_bus_port("data", 0x0F, "GND")
        machine.set_patch("/PC-BUS", enable)
        machine.set_patch("LDDR1", "+5V")
        machine.press_kqd()
        return machine.get_state()["registers_bits"]["DR1"]

    assert run("GND") == "0000XXXX"
    assert run("+5V") == "00001111"
    assert run("DR2H") == "0000XXXX"


def test_complementary_enables_on_the_same_bit_preserve_common_output():
    def run(enable):
        machine = held_unknown_bit()
        machine.set_external_bus_port("high", 0xA5, enable, active_low=False)
        machine.set_external_bus_port("low", 0xA5, enable, active_low=True)
        return machine.compute_bus().bit_states

    assert run("GND") == run("+5V") == "10100101"
    assert run("DR2H") == "10100101"


def test_partial_address_write_propagates_to_each_candidate_byte():
    def write(address):
        machine = isolated_machine()
        machine.set_external_bus_port("a", 1 if address == 1 else 0, "GND")
        if address is None:
            machine.set_external_bus_port("b", 1, "GND")  # Only AR0 is unknown.
        machine.set_patch("LDAR", "+5V")
        machine.press_kqd()
        if address is None:
            assert machine.get_state()["registers_bits"]["AR"] == "0000000X"
            machine.remove_external_bus_port("b")
        machine.set_patch("LDAR", None)
        machine.remove_external_bus_port("a")
        machine.set_external_bus_port("write_data", 0xFF, "GND")
        machine.set_patch("CS", "+5V")
        machine.set_patch("WE", "+5V")
        machine.press_kqd()
        return [machine.ram.read_4val(i) for i in range(3)]

    assert write(0) == [(0xFF, 0), (0, 0), (0, 0)]
    assert write(1) == [(0, 0), (0xFF, 0), (0, 0)]
    assert write(None) == [(0, 0xFF), (0, 0xFF), (0, 0)]


@pytest.mark.parametrize(("enable", "t3_bits", "memory"), [
    ("GND", "0000XXXX", (0x0F, 0)),
    ("+5V", "00000000", (0, 0)),
    ("DR2H", "0000XXXX", (0, 0x0F)),
])
def test_ram_write_enable_preserves_possible_read_output(enable, t3_bits, memory):
    machine = held_unknown_bit()
    machine.ram.write(0, 0x0F)
    machine.set_external_bus_port("data", 0, "GND")
    machine.set_patch("CS", "+5V")
    machine.set_patch("WE", enable)
    assert machine.compute_bus(in_t3_pulse=True).bit_states == t3_bits

    machine.press_kqd()
    record = machine.last_cycle_record
    t3_settled = next(snap for t, snap in reversed(record.events) if t <= 2 * record.phase_ns + 250)
    assert t3_settled.phases[2] == 1 and t3_settled.bus.bit_states == t3_bits
    assert machine.ram.read_4val(0) == memory


def test_possible_ram_write_samples_only_the_write_branch():
    machine = held_unknown_bit()
    machine.set_external_bus_port("address", 0xA5, "GND")
    machine.set_patch("LDAR", "+5V")
    machine.press_kqd()
    assert machine.ar == 0xA5 and machine.ar_x == 0
    machine.set_patch("LDAR", None)
    machine.remove_external_bus_port("address")
    machine.ram.write(0xA5, 0xA5)
    machine.set_jumper("B_TX9", "right")
    machine.set_external_bus_port("read_only", 0xF0, "DR2H")
    machine.set_patch("CS", "+5V")
    machine.set_patch("WE", "DR2H")

    machine.press_kqd()
    record = machine.last_cycle_record
    t3_settled = next(snap for t, snap in reversed(record.events) if t <= 2 * record.phase_ns + 250)
    assert t3_settled.phases[2] == 1 and t3_settled.bus.bit_states == "1X1X0X0X"
    assert machine.ram.read_4val(0xA5) == (0xA5, 0)


def test_possible_ram_write_excludes_read_bus_feedback():
    machine = held_unknown_bit()
    machine.ram.write(0, 0x01)
    machine.set_external_bus_port("zero", 0, "GND")
    machine.set_external_bus_port("feedback", 0xF0, "BUS0", active_low=False)
    machine.set_patch("CS", "+5V")
    machine.set_patch("WE", "DR2H")

    machine.press_kqd()
    assert machine.ram.read_4val(0) == (0, 0x01)


def test_tied_unknown_ram_controls_restart_read_access_after_t3():
    machine = held_unknown_bit()
    machine.ram.write(0, 0xFF)
    machine.set_external_bus_port("data", 0, "GND")
    machine.set_patch("CS", "DR2H")
    machine.set_patch("WE", "DR2H")

    machine.press_kqd()
    record = machine.last_cycle_record
    t4_start = 3 * record.phase_ns
    at_t4 = next(snap for t, snap in reversed(record.events) if t <= t4_start)
    assert at_t4.bus.bit_states == "00000000"
    assert next(t for t, snap in record.events if t >= t4_start and snap.bus.x_mask) == pytest.approx(1635)


def test_independent_oscillator_does_not_undo_a_valid_sr_reset():
    def release_reset(add_ring):
        machine = isolated_machine()
        machine.set_external_input("EXT_IN1", 1)
        machine.set_external_gate("Q", "BUF", ["+5V"])
        machine.set_external_gate("QB", "NAND", ["EXT_IN1", "EXT:Q"])
        machine.set_external_gate("Q", "NAND", ["EXT_IN0", "EXT:QB"])
        machine.set_external_input("EXT_IN0", 1)
        if add_ring:
            machine.set_external_gate("ring", "NOT", ["EXT:ring"])
        machine.set_external_input("EXT_IN1", 0)
        reset = machine.get_state()["external"]["gate_outputs"]
        assert (reset["Q"], reset["QB"]) == ("0", "1")
        machine.set_external_input("EXT_IN1", 1)
        st = machine.get_state()
        assert st["controls"]["patch_oscillation"] == add_ring
        out = st["external"]["gate_outputs"]
        return out["Q"], out["QB"]

    assert release_reset(False) == ("0", "1")
    assert release_reset(True) == ("0", "1")


def test_trace_shows_the_four_value_mode_at_the_pc_edge():
    machine = held_unknown_bit()
    machine.set_external_bus_port("data", 0x55, "GND")
    machine.set_patch("LDPC", "+5V")
    machine.set_patch("LD1", "DR2H")
    trace = machine.press_kqd()
    assert machine.get_state()["registers_bits"]["PC"] == "0X0X0X01"
    assert {read_signal_4val("LD1", snap) for _, snap in machine.last_cycle_record.events} == {"X"}
    assert "LD1=X" in trace["signals"], trace["signals"]
