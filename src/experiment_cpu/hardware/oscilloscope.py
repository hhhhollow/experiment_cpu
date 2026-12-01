"""Virtual Dual-Trace Oscilloscope model for Chapter 3 Experiments 1 & 3.

Supports probing real hardware test jacks:
- A-BOARD: T1, T2, T3, T4
- B-BOARD: CN+8, CY, AR0, BUS0

NOTE ON DELAY PARAMETERS:
Propagation delays (38 ns for two cascaded DM74LS181N chips, 200 ns for
MSM2114L-2RS read access time tA) are datasheet-typical simulation models,
not measurements from a specific physical board. All waveforms reflect live
board jumpers, registers, RAM contents, and bus contention state.
"""

from __future__ import annotations

from typing import Any

from .alu import alu_8bit
from .machine import TrainerMachine

VALID_PROBES = ("T1", "T2", "T3", "T4", "CN+8", "CY", "AR0", "BUS0")

# Datasheet-typical IC timing model constants (nanoseconds)
ALU_CARRY_PROP_DELAY_NS = 38.0    # 2 x DM74LS181N typical ripple carry delay
M2114_ACCESS_TIME_NS = 200.0      # MSM2114L-2RS datasheet typical tA = 200ns
HIGH_FREQ_PHASE_NS = 500.0        # 500ns per phase -> 2us CPU cycle (500 kHz)
LOW_FREQ_PHASE_NS = 125_000_000.0 # 125ms per phase -> 0.5s CPU cycle (2 Hz)


def sample_oscilloscope(
    machine: TrainerMachine,
    ch1: str = "T4",
    ch2: str = "CN+8",
    timebase_ns_per_div: float = 100.0,
    num_samples: int = 400,
) -> dict[str, Any]:
    """Sample dual-trace waveforms over 10 horizontal divisions."""
    ch1 = ch1 if ch1 in VALID_PROBES else "T4"
    ch2 = ch2 if ch2 in VALID_PROBES else "CN+8"

    ctrl = machine.get_active_controls()
    high_freq = (
        machine.jumpers["A_TX1"] == "horizontal"
        and machine.jumpers["A_TX2"] == "horizontal"
    )
    med_freq = machine.jumpers["A_TX1"] != machine.jumpers["A_TX2"]
    clock_active = machine.running or (
        machine.cycle_count > 0
        and machine.kdp == 0
        and machine.stop_reason == "RUNNING"
    )

    if high_freq:
        phase_ns = HIGH_FREQ_PHASE_NS
        freq_label = "高频 (~500kHz, T=2.0μs)"
    elif med_freq:
        phase_ns = 50_000.0
        freq_label = "中频 (~5kHz, T=200μs)"
    else:
        phase_ns = LOW_FREQ_PHASE_NS
        freq_label = "低频 (~2Hz, T=0.5s)"

    cycle_ns = 4.0 * phase_ns
    total_ns = 10.0 * max(10.0, float(timebase_ns_per_div))
    dt = total_ns / max(1, num_samples - 1)

    # Precompute ALU carry sensitivity to CN (Exp 1 step 2: B_TX2 == "vertical")
    alu_cn0 = alu_8bit(machine.dr1, machine.dr2, ctrl.s_val, ctrl.m, 0)
    alu_cn1 = alu_8bit(machine.dr1, machine.dr2, ctrl.s_val, ctrl.m, 1)

    # Precompute RAM sequential read/write state & contention check (Exp 3 step 6/7)
    ar_counting = (
        clock_active
        and machine.jumpers["B_TX11"] == "horizontal"
        and ctrl.ldar == 1
    )
    ram_cs = (ctrl.cs == 1) or (machine.jumpers["B_TX10"] == "right")
    ram_reading = ram_cs and ctrl.we == 0
    ram_writing_u18 = (
        ram_cs
        and ctrl.we == 1
        and machine.jumpers["B_TX9"] == "right"
    )

    ar_base = machine.ar & 0xFF
    static_bus = machine.compute_bus(ctrl)
    bus_contention = static_bus.contention
    other_drivers = [d for d in static_bus.drivers if d != "RAM"]

    # Determine wired-AND mask for bit 0 from any non-RAM conflicting bus drivers
    other_bit0 = 1
    if other_drivers:
        if "SW" in other_drivers:
            other_bit0 &= (machine.sw_byte & 1)
        if "ALU" in other_drivers:
            other_bit0 &= (alu_cn1.f if ctrl.cn else alu_cn0.f) & 1
        if "PC" in other_drivers:
            other_bit0 &= (machine.pc & 1)
        if "R0" in other_drivers:
            other_bit0 &= (machine.r0 & 1)
        if "R1" in other_drivers:
            other_bit0 &= (machine.r1 & 1)
        if "R2" in other_drivers:
            other_bit0 &= (machine.r2 & 1)
        if "VEC(F0H)" in other_drivers:
            other_bit0 &= 0

    def eval_probe(probe: str, t_ns: float) -> float:
        trig_offset = 1.5 * timebase_ns_per_div
        if ch1 in ("T1", "T2", "T3", "T4"):
            trig_phase = {"T1": 0, "T2": 1, "T3": 2, "T4": 3}[ch1]
            t_rel = t_ns - trig_offset + trig_phase * phase_ns
        else:
            t_rel = t_ns - trig_offset + 3.0 * phase_ns

        if not clock_active:
            if probe in ("T1", "T2", "T3", "T4"):
                return 0.0
            if probe == "CN+8":
                return float(
                    alu_cn0.cn8_bar
                    if (machine.jumpers["B_TX2"] == "vertical" or ctrl.cn == 0)
                    else alu_cn1.cn8_bar
                )
            if probe == "CY":
                return float(machine.cy)
            if probe == "AR0":
                return float(machine.ar & 1)
            if probe == "BUS0":
                return float(static_bus.value & 1)
            return 0.0

        cyc_idx = int(t_rel // cycle_ns)
        phase_pos = t_rel % cycle_ns
        phase_idx = int(phase_pos // phase_ns)  # 0=T1, 1=T2, 2=T3, 3=T4
        in_phase_frac = (phase_pos % phase_ns) / phase_ns

        if probe == "T1":
            return 1.0 if (phase_idx == 0 and in_phase_frac < 0.85) else 0.0
        if probe == "T2":
            return 1.0 if (phase_idx == 1 and in_phase_frac < 0.85) else 0.0
        if probe == "T3":
            return 1.0 if (phase_idx == 2 and in_phase_frac < 0.85) else 0.0
        if probe == "T4":
            return 1.0 if (phase_idx == 3 and in_phase_frac < 0.85) else 0.0

        if probe == "CN+8":
            if machine.jumpers["B_TX2"] == "vertical":
                t4_delayed = eval_probe("T4", t_ns - ALU_CARRY_PROP_DELAY_NS)
                return float(alu_cn1.cn8_bar if t4_delayed > 0.5 else alu_cn0.cn8_bar)
            return float(alu_cn1.cn8_bar if ctrl.cn else alu_cn0.cn8_bar)

        if probe == "CY":
            return float(machine.cy)

        if probe == "AR0":
            if not ar_counting:
                return float(ar_base & 1)
            steps = cyc_idx + (1 if phase_idx >= 3 else 0)
            addr = (ar_base + steps) & 0xFF
            return float(addr & 1)

        if probe == "BUS0":
            if ar_counting and ram_reading:
                t_del = t_rel - M2114_ACCESS_TIME_NS
                d_cyc = int(t_del // cycle_ns)
                d_phase = int((t_del % cycle_ns) // phase_ns)
                steps = d_cyc + (1 if d_phase >= 3 else 0)
                addr = (ar_base + steps) & 0xFF
                ram_bit0 = machine.ram.data[addr] & 1
                # If another driver contends with RAM, apply realistic wired-AND corruption
                if bus_contention:
                    return float(ram_bit0 & other_bit0)
                return float(ram_bit0)
            if ar_counting and ram_writing_u18:
                # U18 drives AR0 onto BUS0 ONLY during T3 when WE==1 (Fig 2-7)
                if phase_idx == 2 and in_phase_frac < 0.85:
                    addr = (ar_base + cyc_idx) & 0xFF
                    u18_bit0 = addr & 1
                    return float(u18_bit0 & other_bit0) if other_drivers else float(u18_bit0)
                return float(static_bus.value & 1)
            return float(static_bus.value & 1)

        return 0.0

    times = [round(i * dt, 2) for i in range(num_samples)]
    y1 = [eval_probe(ch1, t) for t in times]
    y2 = [eval_probe(ch2, t) for t in times]

    # Check if BUS0 actually toggles in the sampled window
    y2_toggles = (min(y2) != max(y2)) if y2 else False
    y1_toggles = (min(y1) != max(y1)) if y1 else False

    # Honest, contention-aware contextual status hint
    hint = ""
    if not clock_active:
        hint = "STOP：时序电路未连续运行（当前为静态电平，无法测边沿延时；请置 DP=0、TX3/TX4 水平，按 K 启动连续时序）。"
    elif bus_contention and ("BUS0" in (ch1, ch2)):
        hint = (
            f"⚠ 检测到总线冲突（{' + '.join(static_bus.drivers)}）！"
            "BUS0 波形已被竞争信号拉低/干扰，当前数据不可用于正常读出时间测量；请先关闭多余总线来源（如 SW→BUS）。"
        )
    elif {ch1, ch2} == {"T4", "CN+8"} and machine.jumpers["B_TX2"] == "vertical":
        if alu_cn0.cn8_bar != alu_cn1.cn8_bar:
            hint = (
                f"进位链已触发翻转！仿真采用两片 DM74LS181N 手册典型进位延迟模型（Δt ≈ {ALU_CARRY_PROP_DELAY_NS:.0f} ns），"
                "请手动拖动 A/B 光标对齐两个边沿读数（注：为芯片手册典型值模型，非特定实板实测值）。"
            )
        else:
            hint = "当前 DR1/DR2/ALU 设置下 CN 变化不会引起 CN+8 翻转（建议设 DR1=00H, DR2=FFH, S=1001, M=0，且 L1L0=00）。"
    elif {ch1, ch2} == {"AR0", "BUS0"} and ar_counting and ram_reading:
        if y1_toggles and y2_toggles:
            hint = (
                f"M2114 连续读出中！仿真采用 MSM2114L-2RS 手册典型读出时间模型（tA ≈ {M2114_ACCESS_TIME_NS:.0f} ns），"
                "请手动拖动 A/B 光标对齐 AR0 与 BUS0 边沿读数（注：为手册典型值模型，写报告请注明仿真参数）。"
            )
        else:
            hint = "M2114 处于连续读出模式，但当前扫描窗口内连续单元末位数据无 0/1 变化（请先按步骤⑤写入地址号或调大时基）。"
    elif ch1 in ("T1", "T2", "T3", "T4") and ch2 in ("T1", "T2", "T3", "T4"):
        hint = f"四相时序信号观测：{freq_label}（拖动 A/B 光标可测脉宽与相位差）。"

    return {
        "ch1": ch1,
        "ch2": ch2,
        "timebase_ns_per_div": timebase_ns_per_div,
        "total_ns": total_ns,
        "clock_active": clock_active,
        "bus_contention": bus_contention,
        "bus_drivers": static_bus.drivers,
        "model_note": f"仿真延时模型：74LS181 进位 {ALU_CARRY_PROP_DELAY_NS:.0f}ns / M2114 读出 {M2114_ACCESS_TIME_NS:.0f}ns（手册典型值）",
        "freq_label": freq_label,
        "times_ns": times,
        "y1": y1,
        "y2": y2,
        "hint": hint,
    }
