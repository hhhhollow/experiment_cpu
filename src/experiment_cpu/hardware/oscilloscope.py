"""Dual-trace digital oscilloscope sampling the trainer's pin transitions."""
from __future__ import annotations

from bisect import bisect_right
from copy import deepcopy
from math import isfinite
from typing import Any

from .machine import PinSample, TrainerMachine

VALID_PROBES = ("T1", "T2", "T3", "T4", "CN+8", "CY", "DR1H", "DR2H", "AR0", "BUS0")
ALU_CARRY_PROP_DELAY_NS = 38.0
M2114_ACCESS_TIME_NS = 200.0  # OKI MSM2114L-2, maximum address-to-data access time
REG_CLK_TO_Q_NS = 15.0
BUF_PROP_DELAY_NS = 12.0
PULSE_DUTY = 0.85
HIGH_FREQ_PHASE_NS = 500.0
MED_FREQ_PHASE_NS = 50_000.0
LOW_FREQ_PHASE_NS = 125_000_000.0
MAX_SCOPE_CYCLES = 1024
MODEL_NOTE = "仿真参数：ALU 进位 38 ns，寄存器 15 ns，缓冲器 12 ns。MSM2114L-2 按手册最大访问时间 200 ns。"


def _level(machine: TrainerMachine, probe: str, phase: int, pins: PinSample) -> int:
    if probe.startswith("T"):
        return int(machine.phase_high(int(probe[1]), phase))
    if probe == "CN+8":
        return pins.alu.cn8_bar
    if probe == "DR1H":
        return pins.dr1 >> 7
    if probe == "DR2H":
        return pins.dr2 >> 7
    if probe == "AR0":
        return pins.ar & 1
    if probe == "CY":
        return pins.cy
    return pins.bus.value & 1


def _delay(probe: str, old: PinSample, new: PinSample) -> float:
    if probe == "CN+8":
        return ALU_CARRY_PROP_DELAY_NS
    if probe == "BUS0":
        drivers = new.bus.drivers
        if "RAM" in drivers and (old.ar != new.ar or "RAM" not in old.bus.drivers):
            return M2114_ACCESS_TIME_NS
        if "ALU" in drivers and old.alu.f != new.alu.f:
            return ALU_CARRY_PROP_DELAY_NS + BUF_PROP_DELAY_NS
        return BUF_PROP_DELAY_NS
    return 0.0


def _cycle_key(m: TrainerMachine) -> tuple:
    # Only mutable circuit state enters the key. Front panel connections and
    # ROM are fixed throughout this capture. Trace counters never feed a pin.
    return (m.dr1, m.dr2, m.r0, m.r1, m.r2, m.r3, m.tl, m.tl_left, m.ar, m.pc,
            m.cy, m.intr, m.ir, m.uar, m.mir_word, bytes(m.ram.data))


def sample_oscilloscope(
    machine: TrainerMachine, ch1: str = "T4", ch2: str = "CN+8",
    timebase_ns_per_div: float = 100.0, num_samples: int = 400,
) -> dict[str, Any]:
    """Capture ten divisions. Repeat a waveform only after a full circuit state repeats."""
    ch1 = ch1 if ch1 in VALID_PROBES else "T4"
    ch2 = ch2 if ch2 in VALID_PROBES else "CN+8"
    tb = max(10.0, float(timebase_ns_per_div))
    if not isfinite(tb * 10):
        tb = 100.0
    total = 10 * tb
    phase_ns, freq = {
        "high": (HIGH_FREQ_PHASE_NS, "高频 ~500 kHz"),
        "med": (MED_FREQ_PHASE_NS, "中频 ~5 kHz"),
        "low": (LOW_FREQ_PHASE_NS, "低频 ~2 Hz"),
    }[machine.freq_mode]
    cycle_ns = 4 * phase_ns
    trigger_phase = int(ch1[1]) if ch1.startswith("T") else 4
    if ch1 == "AR0" and machine.jumpers["B_TX14"] == "left":
        trigger_phase = 3
    start = ((trigger_phase - 1) * phase_ns - 1.5 * tb) % cycle_ns
    ctrl = machine.get_active_controls()
    previous = machine._sample_pins(ctrl, 0)
    channels = set((ch1, ch2))
    changes = {probe: [(0.0, _level(machine, probe, 0, previous))] for probe in channels}
    drivers = set(previous.bus.drivers)
    contention = previous.bus.contention
    captured = total
    repeat = None
    halted_at = None

    if machine.running:
        clone = deepcopy(machine)
        seen = {}
        for idx in range(MAX_SCOPE_CYCLES):
            key = _cycle_key(clone)
            if key in seen:
                # Capture one extra cycle, so delays across the period boundary
                # have the same history as subsequent repetitions.
                repeat = ((seen[key] + 1) * cycle_ns, (idx - seen[key]) * cycle_ns)
            seen[key] = idx
            clone.step_cycle()
            prev_phase = 0
            for edge, (before, after) in enumerate(clone.last_cycle_phases):
                phase = 0 if edge % 2 else (edge // 2 + 1)
                edge_ns = idx * cycle_ns + (edge // 2 + (PULSE_DUTY if edge % 2 else 0)) * phase_ns
                for probe in channels:
                    old = _level(clone, probe, prev_phase, previous)
                    first = _level(clone, probe, phase, before)
                    final = _level(clone, probe, phase, after)
                    if first != old:
                        changes[probe].append((edge_ns + _delay(probe, previous, before), first))
                    if final != first:
                        changes[probe].append((edge_ns + REG_CLK_TO_Q_NS + _delay(probe, before, after), final))
                drivers.update(before.bus.drivers)
                drivers.update(after.bus.drivers)
                contention |= before.bus.contention or after.bus.contention
                prev_phase, previous = phase, after
            end = (idx + 1) * cycle_ns
            if not clone.running:
                if start <= end <= start + total:
                    halted_at = end - start
                break
            if repeat or end >= start + total:
                break
        else:
            captured = min(total, max(0.0, end - start))

    times = [round(captured * i / max(1, num_samples - 1), 2) for i in range(num_samples)]
    samples = {}
    for probe, transitions in changes.items():
        transitions.sort(key=lambda change: change[0])
        edge_times = [t for t, _ in transitions]
        values = []
        for t in times:
            at = start + t
            if repeat:
                origin, period = repeat
                if at >= origin + period:
                    at = origin + (at - origin) % period
            values.append(float(transitions[bisect_right(edge_times, at) - 1][1]))
        samples[probe] = values

    if captured < total:
        hint = f"已采集 {captured / 1e6:.3g} ms，后续留空。缩小时基可查看细节。"
    elif not machine.running:
        hint = "STOP · 时钟已停，显示各插孔的静态电平。"
    elif contention and "BUS0" in channels:
        hint = f"总线冲突（{' + '.join(sorted(drivers))}），BUS0 显示数字争用模型的结果。"
    elif halted_at is not None:
        hint = f"程序在窗口内 {halted_at / 1e6:.3g} ms 处停机，后续显示静态电平。"
    else:
        hint = MODEL_NOTE
    for phase in (2, 3, 4):
        if f"T{phase}" in channels and machine.phase_high(phase):
            hint += f" TX{9 - phase} 将 T{phase} 上拉至 +5 V。"
    return {"ch1": ch1, "ch2": ch2, "timebase_ns_per_div": tb, "total_ns": total,
            "captured_ns": captured, "truncated": captured < total, "halted_in_window": halted_at is not None,
            "halted_at_ns": halted_at,
            "clock_active": machine.running, "bus_contention": contention,
            "bus_drivers": sorted(drivers), "freq_label": freq, "model_note": MODEL_NOTE,
            "times_ns": times, "y1": samples[ch1], "y2": samples[ch2], "hint": hint}
