"""Dual-trace digital storage oscilloscope built on the machine's causal timed event log."""
from __future__ import annotations

from bisect import bisect_right
from copy import deepcopy
from math import ceil, isfinite
from typing import Any

from .logic4 import LOGIC_0, LOGIC_1, LOGIC_X, LOGIC_Z
from .machine import (
    ACTIVE_HIGH_CONTROL_PINS,
    ALU_CARRY_PROP_DELAY_NS,
    BUF_PROP_DELAY_NS,
    EXTERNAL_INPUT_NAMES,
    FREQ_LABELS,
    FREQ_PHASE_NS,
    GATE_PROP_DELAY_NS,
    M2114_ACCESS_TIME_NS,
    REG_CLK_TO_Q_NS,
    TrainerMachine,
    read_signal_4val,
)

_ACTIVE_LOW_BUS_PROBES = (
    "/SW-BUS", "/ALU-BUS", "/PC-BUS", "/R0-BUS", "/R1-BUS", "/R2-BUS",
)

PROBE_GROUPS: list[dict[str, Any]] = [
    {
        "group": "A板 时序插孔",
        "probes": ["T1", "T2", "T3", "T4"],
    },
    {
        "group": "B板 数据通路与标志",
        "probes": [
            "CN+8", "CY", "DR1H", "DR2H", "AR0", "BUS0",
            "TL-R", "TL-L", "OF", "INTR",
        ],
    },
    {
        "group": "B板 移位串入/端点观测孔",
        "probes": [
            "R0-SR", "R0-SL", "R0H", "R0L",
            "R1-SR", "R1-SL", "R1H", "R1L",
            "R2-SR", "R2-SL", "R2H", "R2L",
        ],
    },
    {
        "group": "B板 总线与地址位",
        "probes": [
            *(f"BUS{i}" for i in range(1, 8)),
            *(f"AR{i}" for i in range(1, 8)),
        ],
    },
    {
        "group": "A板 微命令观测孔",
        "probes": [
            *ACTIVE_HIGH_CONTROL_PINS,
            *_ACTIVE_LOW_BUS_PROBES,
        ],
    },
    {
        "group": "C板 微地址/指令/分支观测孔",
        "probes": [
            *(f"P{i}" for i in range(1, 16)),
            *(f"/P{i}" for i in range(1, 16)),
            *(f"MAR{i}" for i in range(6, -1, -1)),
            *(f"IR{i}" for i in range(7, -1, -1)),
            *(f"/IR{i}" for i in range(7, -1, -1)),
            *(f"/MS{i}" for i in range(3, -1, -1)),
        ],
    },
    {
        "group": "外部逻辑输入",
        "probes": list(EXTERNAL_INPUT_NAMES),
    },
]

VALID_PROBES: tuple[str, ...] = tuple(
    probe for grp in PROBE_GROUPS for probe in grp["probes"]
)
VALID_PROBES_SET = frozenset(VALID_PROBES)

MAX_SCOPE_CYCLES = 1024
MODEL_NOTE = (
    f"仿真参数：门电路 {GATE_PROP_DELAY_NS:.0f} ns，ALU 进位 {ALU_CARRY_PROP_DELAY_NS:.0f} ns，"
    f"寄存器 {REG_CLK_TO_Q_NS:.0f} ns，缓冲器 {BUF_PROP_DELAY_NS:.0f} ns，"
    f"MSM2114L-2 访问时间 {M2114_ACCESS_TIME_NS:.0f} ns。"
)

_STATE_TO_FLOAT = {
    LOGIC_0: 0.0,
    LOGIC_1: 1.0,
    LOGIC_Z: 0.5,
    LOGIC_X: 0.5,
}


def _available_ext_gate_ids(machine: TrainerMachine) -> list[str]:
    """Return live external gate IDs plus any frozen single-shot gate IDs still replayable."""
    ids = list(machine.external_gates.keys())
    if not machine.running and machine.last_cycle_record is not None:
        seen = set(ids)
        for gid in machine.last_cycle_record.ext_gate_ids:
            if gid not in seen:
                ids.append(gid)
                seen.add(gid)
    return ids


def is_valid_probe(machine: TrainerMachine, probe: str) -> bool:
    if probe in VALID_PROBES_SET:
        return True
    if probe.startswith("EXT:"):
        gid = probe[4:]
        if gid in machine.external_gates:
            return True
        if not machine.running and machine.last_cycle_record is not None:
            return gid in machine.last_cycle_record.ext_gate_ids
    return False


def get_probe_groups(machine: TrainerMachine) -> list[dict[str, Any]]:
    groups = [dict(g) for g in PROBE_GROUPS]
    ext_ids = _available_ext_gate_ids(machine)
    if ext_ids:
        groups.append({
            "group": "自定义外部逻辑门",
            "probes": [f"EXT:{gid}" for gid in ext_ids],
        })
    return groups


def _cycle_key(m: TrainerMachine) -> tuple:
    return (
        m.dr1, m.dr1_x, m.dr2, m.dr2_x,
        m.r0, m.r0_x, m.r1, m.r1_x, m.r2, m.r2_x, m.r3, m.r3_x,
        m.tl, m.tl_x, m.tl_left, m.tl_left_x,
        m.ar, m.ar_x, m.pc, m.pc_x,
        m.cy, m.cy_x, m.intr, m.intr_x,
        m.ir, m.ir_x, m.uar, m.uar_x, m.mir_word, m.mir_x,
        bytes(m.ram.data), bytes(m.ram.x_mask),
        m._live_ram_state, m._live_ram_read_addr,
        m._live_ram_pending_remaining_ns, m._live_ram_pending_target,
        tuple(sorted(m._ext_gate_state.items())),
    )


def _append_record_transitions(
    cycle_offset_ns: float,
    events: tuple[tuple[float, Any], ...],
    channels: set[str],
    changes: dict[str, list[tuple[float, str]]],
) -> None:
    for t_rel, snap in events:
        t_abs = cycle_offset_ns + t_rel
        for probe in channels:
            lvl = read_signal_4val(probe, snap)
            seq = changes[probe]
            if not seq or seq[-1][1] != lvl:
                seq.append((t_abs, lvl))


def _find_ch1_trigger(
    transitions: list[tuple[float, str]],
    pre_trigger: float,
    cycle_ns: float,
    total_ns: float,
    repeat: tuple[float, float] | None,
) -> tuple[float, bool]:
    """Find a genuine CH1 edge trigger time (never guessing from probe name).

    Returns:
        (window_start_ns, triggered)
    """
    if len(transitions) < 2:
        return 0.0, False

    init_state = transitions[0][1]
    # Primary trigger edges: transitions leaving the initial baseline (e.g. 0->1 for T1..T4/LDAR,
    # 1->0 for active-low CN+8 / /SW-BUS, or first edge for toggling AR0).
    primary = [
        t for i in range(1, len(transitions))
        if transitions[i - 1][1] == init_state and transitions[i][1] != init_state
        for t in (transitions[i][0],)
    ]
    edges = primary if primary else [t for t, _ in transitions[1:]]

    # Only repeat edges that actually fall inside the periodic steady-state interval [origin, origin + period).
    # One-shot startup edges (t < origin) are NEVER duplicated as periodic, and EVERY timebase
    # aligns the real trigger edge consistently to pre_trigger (1.5 div)!
    if repeat and edges and edges[-1] < pre_trigger:
        origin, period = repeat
        periodic_edges = [t for t in edges if origin <= t < origin + period]
        if periodic_edges and period > 0:
            k = max(1, ceil((pre_trigger - periodic_edges[0]) / period))
            edges = sorted(edges + [t + k * period for t in periodic_edges])

    for t_edge in edges:
        if t_edge >= pre_trigger:
            return t_edge - pre_trigger, True

    # Single-cycle halt, single-shot, or one-shot startup edge earlier than pre_trigger:
    # anchor the real edge at the 1.5-div trigger line with negative pre-trigger baseline!
    return edges[0] - pre_trigger, True


def sample_oscilloscope(
    machine: TrainerMachine,
    ch1: str = "T4",
    ch2: str = "CN+8",
    timebase_ns_per_div: float = 100.0,
    num_samples: int = 400,
    *,
    _already_cloned: bool = False,
) -> dict[str, Any]:
    """Capture ten divisions with real CH1 edge triggering, 4-value states, and frozen single-shot."""
    if not is_valid_probe(machine, ch1):
        raise ValueError(f"Unknown scope probe for ch1: {ch1!r}")
    if not is_valid_probe(machine, ch2):
        raise ValueError(f"Unknown scope probe for ch2: {ch2!r}")
    tb_raw = float(timebase_ns_per_div)
    if not isfinite(tb_raw) or tb_raw <= 0:
        raise ValueError(f"Invalid timebase: {timebase_ns_per_div!r}")
    tb = max(10.0, tb_raw)
    if not isfinite(tb * 10):
        raise ValueError(f"Invalid timebase: {timebase_ns_per_div!r}")
    total = 10.0 * tb
    pre_trigger = 1.5 * tb

    channels = {ch1, ch2}
    captured = total
    repeat: tuple[float, float] | None = None
    halted_at: float | None = None
    single_shot = False
    capture_mode = "static"
    triggered = False

    if machine.running:
        capture_mode = "continuous"
        freq_mode = machine.freq_mode
        phase_ns = FREQ_PHASE_NS[freq_mode]
        cycle_ns = 4.0 * phase_ns
        pullups = (
            machine.jumpers["A_TX7"] == "horizontal",
            machine.jumpers["A_TX6"] == "horizontal",
            machine.jumpers["A_TX5"] == "horizontal",
        )
        clone = machine if _already_cloned else deepcopy(machine)
        init_snap = clone._solve_combinational(clone._rest_phases(0))
        changes: dict[str, list[tuple[float, str]]] = {
            p: [(0.0, read_signal_4val(p, init_snap))] for p in channels
        }
        drivers: set[str] = set(init_snap.bus.drivers)
        contention = init_snap.bus.contention
        seen: dict[tuple, int] = {}
        end = 0.0
        halted_end: float | None = None
        # Ensure we simulate enough cycles to cover a full window even if trigger sits near end of cycle 1
        min_needed_end = total + 2.0 * cycle_ns

        for idx in range(MAX_SCOPE_CYCLES):
            key = _cycle_key(clone)
            if key in seen and repeat is None:
                repeat = ((seen[key] + 1) * cycle_ns, (idx - seen[key]) * cycle_ns)
            seen[key] = idx
            clone.step_cycle()
            rec = clone.last_cycle_record
            assert rec is not None
            _append_record_transitions(idx * cycle_ns, rec.events, channels, changes)
            drivers.update(rec.bus_drivers)
            contention |= rec.bus_contention
            end = (idx + 1) * cycle_ns
            if not clone.running:
                halted_end = end
                break
            if repeat is not None and end >= repeat[0] + repeat[1]:
                break
            if end >= min_needed_end:
                break
        else:
            start, triggered = _find_ch1_trigger(changes[ch1], pre_trigger, cycle_ns, total, repeat)
            captured = min(total, max(0.0, end - start))

        if captured == total:
            start, triggered = _find_ch1_trigger(changes[ch1], pre_trigger, cycle_ns, total, repeat)
            if halted_end is not None and start <= halted_end <= start + total:
                halted_at = halted_end - start
    elif machine.last_cycle_record is not None:
        # Frozen Single-Shot capture: immune to subsequent jumper / frequency changes!
        single_shot = True
        capture_mode = "single_shot"
        rec = machine.last_cycle_record
        freq_mode = rec.freq_mode
        phase_ns = rec.phase_ns
        cycle_ns = rec.cycle_ns
        pullups = rec.phase_pullups
        first_snap = rec.events[0][1]
        changes = {p: [(0.0, read_signal_4val(p, first_snap))] for p in channels}
        _append_record_transitions(0.0, rec.events, channels, changes)
        drivers = set(rec.bus_drivers)
        contention = rec.bus_contention
        start, triggered = _find_ch1_trigger(changes[ch1], pre_trigger, cycle_ns, total, None)
    else:
        freq_mode = machine.freq_mode
        phase_ns = FREQ_PHASE_NS[freq_mode]
        cycle_ns = 4.0 * phase_ns
        pullups = (
            machine.jumpers["A_TX7"] == "horizontal",
            machine.jumpers["A_TX6"] == "horizontal",
            machine.jumpers["A_TX5"] == "horizontal",
        )
        snap = machine._sample_pins_settled(machine._rest_phases(0))
        changes = {p: [(0.0, read_signal_4val(p, snap))] for p in channels}
        drivers = set(snap.bus.drivers)
        contention = snap.bus.contention
        start = 0.0
        triggered = False

    times = [round(captured * i / max(1, num_samples - 1), 2) for i in range(num_samples)]
    sample_states: dict[str, list[str]] = {}
    sample_floats: dict[str, list[float]] = {}
    for probe, transitions in changes.items():
        transitions.sort(key=lambda item: item[0])
        edge_times = [t for t, _ in transitions]
        st_vals: list[str] = []
        fl_vals: list[float] = []
        for t in times:
            at = start + t
            if repeat is not None:
                origin, period = repeat
                if at >= origin + period:
                    at = origin + (at - origin) % period
            idx = max(0, bisect_right(edge_times, at) - 1)
            s = transitions[idx][1]
            st_vals.append(s)
            fl_vals.append(_STATE_TO_FLOAT[s])
        sample_states[probe] = st_vals
        sample_floats[probe] = fl_vals

    freq = FREQ_LABELS[freq_mode]
    bus_probed = any(p.startswith("BUS") and p[3:].isdigit() for p in channels)
    has_x = (LOGIC_X in sample_states[ch1]) or (LOGIC_X in sample_states[ch2])
    has_z = (LOGIC_Z in sample_states[ch1]) or (LOGIC_Z in sample_states[ch2])

    if captured < total:
        hint = f"已采集 {captured / 1e6:.3g} ms，后续留空。缩小时基可查看细节。"
    elif single_shot:
        if not triggered:
            hint = "SINGLE · 等待触发（最近 1 拍内 CH1 无边沿，显示冻结电平）。"
        elif contention and bus_probed:
            hint = f"SINGLE · 单次触发捕获（总线冲突：{' + '.join(sorted(drivers))}，冲突位标为 X）。"
        else:
            hint = "SINGLE · 单次触发已冻结最近 1 拍波形（不受后续拨动跳线影响，按 CLR 清除）。"
    elif not machine.running:
        hint = "STOP · 时钟已停，显示各插孔的静态电平。"
    elif not triggered:
        hint = "等待触发 · CH1 在捕获窗口内无跳变边沿，显示当前电平。"
    elif contention and bus_probed:
        hint = f"总线冲突（{' + '.join(sorted(drivers))}），总线探头保留未知位 X。"
    elif halted_at is not None:
        hint = f"程序在窗口内 {halted_at / 1e6:.3g} ms 处停机，后续显示静态电平。"
    else:
        hint = MODEL_NOTE

    if has_x and "未知位 X" not in hint and "标为 X" not in hint:
        hint += " 波形含不确定态 X。"
    if has_z:
        hint += " 波形含高阻/悬空态 Z。"
    for phase_num, is_pulled in ((2, pullups[0]), (3, pullups[1]), (4, pullups[2])):
        if f"T{phase_num}" in channels and is_pulled:
            hint += f" TX{9 - phase_num} 将 T{phase_num} 上拉至 +5 V。"

    return {
        "ch1": ch1,
        "ch2": ch2,
        "timebase_ns_per_div": tb,
        "total_ns": total,
        "captured_ns": captured,
        "truncated": captured < total,
        "triggered": triggered,
        "halted_in_window": halted_at is not None,
        "halted_at_ns": halted_at,
        "clock_active": machine.running,
        "single_shot": single_shot,
        "capture_mode": capture_mode,
        "bus_contention": contention,
        "bus_drivers": sorted(drivers),
        "freq_label": freq,
        "model_note": MODEL_NOTE,
        "times_ns": times,
        "y1": sample_floats[ch1],
        "y2": sample_floats[ch2],
        "y1_states": sample_states[ch1],
        "y2_states": sample_states[ch2],
        "hint": hint,
    }
