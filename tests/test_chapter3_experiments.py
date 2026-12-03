"""Comprehensive hardware verification tests for all 6 Chapter 3 experiments."""

from __future__ import annotations

import pytest

from experiment_cpu.hardware import (
    TrainerMachine,
    alu_8bit,
    encode_microinstruction,
    sample_oscilloscope,
)


def _set_bus_src(m: TrainerMachine, code: int) -> None:
    """Set L6 L5 L4 (0=NOP, 1=SW, 2=ALU, 3=PC, 4=R0, 5=R1, 6=R2)."""
    m.set_switch("L6", (code >> 2) & 1)
    m.set_switch("L5", (code >> 1) & 1)
    m.set_switch("L4", code & 1)


def _set_ldr(m: TrainerMachine, code: int) -> None:
    """Set L3 L2 (0=NOP, 1=LDR0, 2=LDR1, 3=LDR2)."""
    m.set_switch("L3", (code >> 1) & 1)
    m.set_switch("L2", code & 1)


def _set_lddr(m: TrainerMachine, code: int) -> None:
    """Set L1 L0 (0=NOP, 1=LDDR1, 2=LDDR2, 3=LDIR)."""
    m.set_switch("L1", (code >> 1) & 1)
    m.set_switch("L0", code & 1)


def _set_alu(m: TrainerMachine, s: int, mode_m: int, cn: int) -> None:
    m.set_switch("S3", (s >> 3) & 1)
    m.set_switch("S2", (s >> 2) & 1)
    m.set_switch("S1", (s >> 1) & 1)
    m.set_switch("S0", s & 1)
    m.set_switch("M", mode_m)
    m.set_switch("CN", cn)


# ======================================================================
# 74LS181 Complete 48-Operation Truth Table Verification (Appendix 2 p.103)
# ======================================================================

@pytest.mark.parametrize("a,b", [(0xAA, 0x55), (0xBB, 0x01), (0xF0, 0x77), (0x66, 0x33)])
def test_74ls181_all_48_operations(a: int, b: int) -> None:
    na = (~a) & 0xFF
    nb = (~b) & 0xFF
    expected_logic = [
        na,
        (~(a | b)) & 0xFF,
        na & b,
        0x00,
        (~(a & b)) & 0xFF,
        nb,
        a ^ b,
        a & nb,
        na | b,
        (~(a ^ b)) & 0xFF,
        b,
        a & b,
        0xFF,
        a | nb,
        a | b,
        a,
    ]
    expected_arith_nc = [
        a,
        a | b,
        a | nb,
        0xFF,
        (a + (a & nb)) & 0xFF,
        ((a | b) + (a & nb)) & 0xFF,
        (a - b - 1) & 0xFF,
        ((a & nb) - 1) & 0xFF,
        (a + (a & b)) & 0xFF,
        (a + b) & 0xFF,
        ((a | nb) + (a & b)) & 0xFF,
        ((a & b) - 1) & 0xFF,
        (a + a) & 0xFF,
        ((a | b) + a) & 0xFF,
        ((a | nb) + a) & 0xFF,
        (a - 1) & 0xFF,
    ]
    for s in range(16):
        assert alu_8bit(a, b, s, m=1, cn=0).f == expected_logic[s], f"Logic S={s:04b}"
        assert alu_8bit(a, b, s, m=0, cn=0).f == expected_arith_nc[s], f"Arith NC S={s:04b}"
        assert alu_8bit(a, b, s, m=0, cn=1).f == ((expected_arith_nc[s] + 1) & 0xFF), f"Arith C S={s:04b}"


# ======================================================================
# Experiment 1: Control Signals, Timing, Simple ALU & Carry Delay Scope
# ======================================================================

def test_exp1_simple_alu_and_tx9_and_scope() -> None:
    m = TrainerMachine()
    m.apply_experiment_preset(1)

    # Test A_TX9 left (continuous SW->BUS) vs right (T4-pulsed)
    m.set_sw_byte(0x5A)
    _set_bus_src(m, 1)  # SW->BUS
    assert m.compute_bus().value == 0x5A
    m.set_jumper("A_TX9", "right")
    assert m.compute_bus().floating is True
    assert m.compute_bus().value == 0x00
    m.press_kqd()
    assert m.last_t4_bus_value == 0x5A
    m.set_jumper("A_TX9", "left")

    # (03H) + (01H) -> DR1, then repeated KQD increments DR1
    m.set_sw_byte(0x03)
    _set_bus_src(m, 1)  # SW->BUS
    _set_lddr(m, 1)     # LDDR1
    m.press_kqd()
    assert m.dr1 == 0x03

    m.set_sw_byte(0x01)
    _set_lddr(m, 2)     # LDDR2
    m.press_kqd()
    assert m.dr2 == 0x01

    _set_alu(m, 0b1001, mode_m=0, cn=0)  # F = A + B
    _set_bus_src(m, 2)  # ALU->BUS
    _set_lddr(m, 1)     # LDDR1
    m.press_kqd()
    assert m.dr1 == 0x04
    m.press_kqd()
    assert m.dr1 == 0x05
    m.press_kqd()
    assert m.dr1 == 0x06

    # Carry propagation delay scope (DR1=00H, DR2=FFH, L1L0=00 per p.54, B_TX2=vertical)
    _set_lddr(m, 0)
    m.dr1 = 0x00
    m.dr2 = 0xFF
    _set_alu(m, 0b1001, mode_m=0, cn=0)
    m.set_jumper("A_TX1", "horizontal")
    m.set_jumper("A_TX2", "horizontal")
    m.set_jumper("B_TX2", "vertical")
    m.set_switch("KDP", 0)
    m.press_kqd()
    assert m.running is True
    scope = sample_oscilloscope(m, ch1="T4", ch2="CN+8", timebase_ns_per_div=50.0)
    assert scope["clock_active"] is True
    # Verify CN+8 starts HIGH (no carry when CN=0) and falls LOW ~38ns after T4 rising edge
    assert scope["y2"][0] == 1.0
    t4_rise = next(t for t, v in zip(scope["times_ns"], scope["y1"]) if v > 0.5)
    cn8_fall = next(t for t, v in zip(scope["times_ns"], scope["y2"]) if v < 0.5 and t >= t4_rise)
    assert 34.0 <= (cn8_fall - t4_rise) <= 42.0


# ======================================================================
# Experiment 2: General Registers R0..R2 & 6 Specified Operations (Fig 3-2)
# ======================================================================

def test_exp2_registers_and_operations() -> None:
    m = TrainerMachine()
    m.apply_experiment_preset(2)

    # Load R0=05H, R1=06H, R2=07H
    m.set_switch("YS1", 1)
    m.set_switch("YS0", 1)
    _set_bus_src(m, 1)  # SW->BUS
    for code, val in [(1, 0x05), (2, 0x06), (3, 0x07)]:
        m.set_sw_byte(val)
        _set_ldr(m, code)
        m.press_kqd()
    assert (m.r0, m.r1, m.r2) == (0x05, 0x06, 0x07)

    # Verify Exp 2 Q4: when YS1=YS0=11, R0->BUS cannot drive bus!
    _set_ldr(m, 0)
    _set_bus_src(m, 4)  # R0->BUS
    assert m.compute_bus().floating is True

    # Read back with YS1=YS0=00
    m.set_switch("YS1", 0)
    m.set_switch("YS0", 0)
    assert m.compute_bus().value == 0x05
    _set_bus_src(m, 5)  # R1->BUS
    assert m.compute_bus().value == 0x06
    _set_bus_src(m, 6)  # R2->BUS
    assert m.compute_bus().value == 0x07

    # ADD R2, R1: (R2)+(R1)->R1 => 07H + 06H = 0DH
    _set_bus_src(m, 6); _set_lddr(m, 1); m.press_kqd()  # R2->DR1
    _set_bus_src(m, 5); _set_lddr(m, 2); m.press_kqd()  # R1->DR2
    _set_lddr(m, 0)
    _set_alu(m, 0b1001, 0, 0)
    _set_bus_src(m, 2)  # ALU->BUS
    m.set_switch("YS1", 1); m.set_switch("YS0", 1)
    _set_ldr(m, 2)      # LDR1
    m.press_kqd()
    assert m.r1 == 0x0D

    # SUB R1, R0: (R1)-(R0)->R0 => 0DH - 05H = 08H
    m.set_switch("YS1", 0); m.set_switch("YS0", 0); _set_ldr(m, 0)
    _set_bus_src(m, 5); _set_lddr(m, 1); m.press_kqd()  # R1->DR1
    _set_bus_src(m, 4); _set_lddr(m, 2); m.press_kqd()  # R0->DR2
    _set_lddr(m, 0)
    _set_alu(m, 0b0110, 0, 1)  # A - B
    _set_bus_src(m, 2)
    m.set_switch("YS1", 1); m.set_switch("YS0", 1); _set_ldr(m, 1)
    m.press_kqd()
    assert m.r0 == 0x08

    # COM R2: ~R2 -> R2 => ~07H = F8H
    m.set_switch("YS1", 0); m.set_switch("YS0", 0); _set_ldr(m, 0)
    _set_bus_src(m, 6); _set_lddr(m, 2); m.press_kqd()
    _set_lddr(m, 0)
    _set_alu(m, 0b0101, 1, 0)  # ~B
    _set_bus_src(m, 2)
    m.set_switch("YS1", 1); m.set_switch("YS0", 1); _set_ldr(m, 3)
    m.press_kqd()
    assert m.r2 == 0xF8


# ======================================================================
# Experiment 3: M2114 SRAM, Auto-Increment AR, Contention & tA Scope
# ======================================================================

def test_exp3_memory_read_write_autoincrement_and_scope() -> None:
    m = TrainerMachine()
    m.apply_experiment_preset(3)

    # Write 88H, 99H, AAH, BBH to 00H, 11H, 22H, 33H
    for addr, val in [(0x00, 0x88), (0x11, 0x99), (0x22, 0xAA), (0x33, 0xBB)]:
        # addr -> AR
        m.set_switch("CS", 0); m.set_switch("WE", 0)
        m.set_sw_byte(addr); _set_bus_src(m, 1); m.set_switch("LDAR", 1)
        m.press_kqd()
        assert m.ar == addr
        # val -> M[addr]
        m.set_switch("LDAR", 0)
        m.set_sw_byte(val); m.set_switch("CS", 1); m.set_switch("WE", 1)
        m.press_kqd()

    # Check Exp 3 Q1: Bus contention if SW->BUS left ON while reading RAM!
    m.set_switch("WE", 0); m.set_switch("CS", 1)
    assert m.compute_bus().contention is True
    assert set(m.compute_bus().drivers) == {"SW", "RAM"}

    # Disable SW->BUS -> clean read!
    _set_bus_src(m, 0)
    assert m.compute_bus().contention is False
    assert m.compute_bus().value == 0xBB

    # Auto-increment batch write (Table 3-2: 80, C0, E0, F0, F8, FC, FE, FF into 00..07)
    m.set_switch("CS", 0); m.set_switch("WE", 0)
    m.set_sw_byte(0x00); _set_bus_src(m, 1); m.set_switch("LDAR", 1)
    m.press_kqd()
    assert m.ar == 0x00

    m.set_jumper("B_TX11", "horizontal")  # Count +1 mode
    m.set_switch("CS", 1); m.set_switch("WE", 1)
    batch = [0x80, 0xC0, 0xE0, 0xF0, 0xF8, 0xFC, 0xFE, 0xFF]
    for idx, val in enumerate(batch):
        m.set_sw_byte(val)
        m.press_kqd()
        assert m.ram.data[idx] == val
        assert m.ar == (idx + 1)

    # Step (6)-(7): U18 AR->BUS sequential write M[i]=i, then measure M2114 tA ≈ 200ns
    m.ar = 0x00
    _set_bus_src(m, 0)
    m.set_jumper("B_TX9", "right")   # AR -> BUS via U18
    m.set_switch("CS", 1); m.set_switch("WE", 1); m.set_switch("LDAR", 1)
    for _ in range(16):
        m.press_kqd()
    for i in range(16):
        assert m.ram.data[i] == i

    # Switch to high-freq continuous read mode WITHOUT moving B_TX9 back to left!
    # Per Fig 2-7 (p.33) & Exp 3 (pp.61-62): B_TX9 right connects U18 /OE to /(T3 & WE),
    # so switching WE=0 automatically tri-states U18 with zero contention!
    m.set_jumper("A_TX1", "horizontal")
    m.set_jumper("A_TX2", "horizontal")
    m.set_switch("WE", 0)
    m.set_switch("KDP", 0)
    m.ar = 0x00
    assert m.compute_bus().contention is False
    m.press_kqd()
    scope = sample_oscilloscope(m, ch1="AR0", ch2="BUS0", timebase_ns_per_div=100.0)
    assert scope["bus_contention"] is False
    # Find AR0 transition and BUS0 transition ~200ns later
    t_ar = next(
        t for i, (t, v) in enumerate(zip(scope["times_ns"], scope["y1"]))
        if i > 0 and v != scope["y1"][i - 1]
    )
    t_bus = next(
        t for i, (t, v) in enumerate(zip(scope["times_ns"], scope["y2"]))
        if i > 0 and v != scope["y2"][i - 1] and t > t_ar
    )
    assert 185.0 <= (t_bus - t_ar) <= 215.0


# ======================================================================
# Experiment 4: Datapath Operations (e.g. (PC)-(M04H)->R0, (R1)^(R0)->R0)
# ======================================================================

def test_exp4_combined_datapath() -> None:
    m = TrainerMachine()
    m.apply_experiment_preset(4)
    m.pc = 0x20
    m.ram.write(0x04, 0x07)

    # (PC) - (M04H) -> R0: 0x20 - 0x07 = 0x19
    # 1. PC -> DR1
    _set_bus_src(m, 3); _set_lddr(m, 1); m.press_kqd()
    # 2. 04H -> AR
    _set_lddr(m, 0); m.set_sw_byte(0x04); _set_bus_src(m, 1); m.set_switch("LDAR", 1); m.press_kqd()
    # 3. M[04H] -> DR2
    m.set_switch("LDAR", 0); _set_bus_src(m, 0); m.set_switch("CS", 1); _set_lddr(m, 2); m.press_kqd()
    # 4. DR1 - DR2 -> R0
    m.set_switch("CS", 0); _set_lddr(m, 0)
    _set_alu(m, 0b0110, 0, 1)  # A - B
    _set_bus_src(m, 2)
    m.set_switch("YS1", 1); m.set_switch("YS0", 1); _set_ldr(m, 1)
    m.press_kqd()
    assert m.r0 == 0x19

    # (R1) XOR (R0) -> R0
    m.r1 = 0xF0
    m.set_switch("YS1", 0); m.set_switch("YS0", 0); _set_ldr(m, 0)
    _set_bus_src(m, 5); _set_lddr(m, 1); m.press_kqd()  # R1->DR1
    _set_bus_src(m, 4); _set_lddr(m, 2); m.press_kqd()  # R0->DR2
    _set_lddr(m, 0); _set_alu(m, 0b0110, 1, 0)  # A ^ B
    _set_bus_src(m, 2); m.set_switch("YS1", 1); m.set_switch("YS0", 1); _set_ldr(m, 1)
    m.press_kqd()
    assert m.r0 == (0xF0 ^ 0x19)


# ======================================================================
# Experiment 5: Console WM/RM/QD, K40 (QD*), and Exp 5 Program (p.69)
# ======================================================================

def _console_wm_bytes(m: TrainerMachine, start_addr: int, data: list[int]) -> None:
    """Use ONLY physical console WM (03H) button presses in KDP=1 mode!"""
    m.set_switch("KDP", 1)
    m.press_clr()
    assert m.uar == 0x00
    # 00H: SW=03H -> IR
    m.set_sw_byte(0x03); m.press_kqd()
    assert m.ir == 0x03 and m.uar == 0x01
    # 01H: SW=start_addr -> PC
    m.set_sw_byte(start_addr); m.press_kqd()
    assert m.pc == start_addr and m.uar == 0x02
    for idx, byte in enumerate(data):
        # 02H: PC -> AR
        m.press_kqd()
        assert m.ar == ((start_addr + idx) & 0xFF) and m.uar == 0x03
        # 03H: SW=byte -> DR1, P(4) -> 53H
        m.set_sw_byte(byte); m.press_kqd()
        assert m.dr1 == byte and m.uar == 0x53
        # 53H: DR1 -> RAM[AR], PC+1, next=02H
        m.press_kqd()
        assert m.uar == 0x02


def _console_rm_bytes(m: TrainerMachine, start_addr: int, count: int) -> list[int]:
    """Use ONLY physical console RM (02H) button presses in KDP=1 mode!"""
    m.set_switch("KDP", 1)
    m.press_clr()
    m.set_sw_byte(0x02); m.press_kqd()        # 00H -> 01H
    m.set_sw_byte(start_addr); m.press_kqd()  # 01H -> 02H
    out: list[int] = []
    for _ in range(count):
        m.press_kqd()  # 02H: PC->AR -> 03H
        m.press_kqd()  # 03H: P(4) -> 52H
        m.press_kqd()  # 52H: RAM->BUS->DR1, PC+1 -> 02H
        out.append(m.compute_bus().value)
    return out


def _console_qd_start(m: TrainerMachine, entry_addr: int) -> None:
    """Use ONLY physical console QD (00H) button presses to reach Fetch (57H)."""
    m.set_switch("KDP", 1)
    m.press_clr()
    m.set_sw_byte(0x00); m.press_kqd()       # 00H: 00H -> IR -> 01H
    m.press_kqd()                            # 01H -> 02H
    m.press_kqd()                            # 02H -> 03H
    m.set_sw_byte(entry_addr); m.press_kqd() # 03H: entry -> DR1, P(4) -> 50H
    assert m.uar == 0x50
    m.press_kqd()                            # 50H: DR1 -> PC -> 58H
    assert m.pc == entry_addr and m.uar == 0x58
    m.press_kqd()                            # 58H: 0->INTR -> 57H
    assert m.uar == 0x57


def test_exp5_console_and_program_and_k40() -> None:
    m = TrainerMachine()
    m.apply_experiment_preset(5)

    # Exp 5 program (book p.69):
    # 10H: LDI 06H, R1 (41, 06)
    # 12H: LDI 03H, R2 (42, 03)
    # 14H: ADD R1, R2  (D6)
    # 15H: STA X0, 18, R2 (06, 18)
    # 17H: HLT (70)
    prog = [0x41, 0x06, 0x42, 0x03, 0xD6, 0x06, 0x18, 0x70]
    _console_wm_bytes(m, 0x10, prog)
    assert _console_rm_bytes(m, 0x10, len(prog)) == prog

    # Launch via QD -> continuous run (A_TX3=horiz, A_TX4=vert, KDP=0)
    _console_qd_start(m, 0x10)
    m.set_jumper("A_TX3", "horizontal")
    m.set_jumper("A_TX4", "vertical")
    m.set_switch("KDP", 0)
    steps = m.run_until_stop(max_cycles=200)
    assert m.stop_reason == "TJ_HALT"
    assert len(steps) < 50
    assert m.r1 == 0x06
    assert m.r2 == 0x09
    assert m.ram.data[0x18] == 0x09

    # Test K40 (QD*): directly execute INC R2 (1010 00 10 = 0xA2) via SW!
    m.set_switch("KDP", 1)
    m.press_k40()
    assert m.uar == 0x40
    m.set_sw_byte(0xA2)
    m.press_kqd()  # 40H: SW->IR, P(1) -> 1AH
    assert m.ir == 0xA2 and m.uar == 0x1A
    m.press_kqd()  # 1AH: R2->DR1 -> 0AH
    assert m.dr1 == 0x09 and m.uar == 0x0A
    m.press_kqd()  # 0AH: DR1+1->R2 -> 55H
    assert m.r2 == 0x0A and m.uar == 0x55


# ======================================================================
# Experiment 6: Detection Program (Table 3-3) + Addressing Modes + Custom CM
# ======================================================================

def test_exp6_table3_3_single_instruction_and_continuous() -> None:
    m = TrainerMachine()
    m.apply_experiment_preset(6)

    # Table 3-3 (book pp.70-71):
    # 00: 40 FE  LDI FE, R0
    # 02: 04 0D  STA X0, 0D, R0
    # 04: B0     COM R0
    # 05: 00 0D  LAD X0, 0D, R0
    # 07: A0     INC R0
    # 08: 0C 0C  JC  X0, 0C
    # 0A: 08 07  JMP X0, 07
    # 0C: 70     HLT
    prog = [0x40, 0xFE, 0x04, 0x0D, 0xB0, 0x00, 0x0D, 0xA0, 0x0C, 0x0C, 0x08, 0x07, 0x70]
    _console_wm_bytes(m, 0x00, prog)
    _console_qd_start(m, 0x00)

    # Run in SINGLE-INSTRUCTION mode (KDP=0, A_TX3=vertical, A_TX4=vertical)
    m.set_switch("KDP", 0)
    m.set_jumper("A_TX3", "vertical")
    m.set_jumper("A_TX4", "vertical")

    # 1. LDI FE, R0
    m.run_until_stop()
    assert m.stop_reason == "DZ_SINGLE_INSTR" and m.r0 == 0xFE
    # 2. STA X0, 0D, R0
    m.run_until_stop()
    assert m.ram.data[0x0D] == 0xFE
    # 3. COM R0
    m.run_until_stop()
    assert m.r0 == 0x01
    # 4. LAD X0, 0D, R0
    m.run_until_stop()
    assert m.r0 == 0xFE
    # 5. INC R0 -> FF, CY=0
    m.run_until_stop()
    assert m.r0 == 0xFF and m.cy == 0
    # 6. JC X0, 0C (not taken -> PC stays 0A)
    m.run_until_stop()
    assert m.pc == 0x0A
    # 7. JMP X0, 07 -> PC=07
    m.run_until_stop()
    assert m.pc == 0x07
    # 8. INC R0 -> 00, CY=1!
    m.run_until_stop()
    assert m.r0 == 0x00 and m.cy == 1
    # 9. JC X0, 0C (taken -> PC=0C)
    m.run_until_stop()
    assert m.pc == 0x0C
    # 10. HLT -> TJ_HALT!
    m.run_until_stop()
    assert m.stop_reason == "TJ_HALT"
    assert m.r0 == 0x00 and m.cy == 1 and m.ram.data[0x0D] == 0xFE

    # Re-run entire program in CONTINUOUS mode (A_TX3=horizontal)
    m.r0 = 0x55
    _console_qd_start(m, 0x00)
    m.set_switch("KDP", 0)
    m.set_jumper("A_TX3", "horizontal")
    m.run_until_stop(max_cycles=300)
    assert m.stop_reason == "TJ_HALT"
    assert m.r0 == 0x00 and m.cy == 1 and m.ram.data[0x0D] == 0xFE


def test_addressing_modes_indirect_indexed_relative_and_custom_cm() -> None:
    m = TrainerMachine()
    m.apply_experiment_preset(6)

    # Indirect X=01 (LAD X1, 20H, R0): M[20H]=25H, M[25H]=77H
    # Indexed  X=10 (LAD X2, 05H, R1) with R2=20H -> E=25H -> 77H
    # Relative X=11 (STA X3, 02H, R1) -> PC after fetch D is 08H, E=0AH -> M[0AH]=77H
    # SUB R0, R1 (1110 00 01 = E1): R0(77H) - R1(77H) -> R1 = 00H
    # HLT (70)
    m.r2 = 0x20
    m.ram.write(0x20, 0x25)
    m.ram.write(0x25, 0x77)
    prog = [
        0x10, 0x20,  # 00..01: LAD X=01, D=20H, R0  (00 01 00 00)
        0x21, 0x05,  # 02..03: LAD X=10, D=05H, R1  (00 10 00 01)
        0x35, 0x04,  # 04..05: STA X=11, D=04H, R1  (00 11 01 01) -> PC=06 -> E=0AH
        0xE1,        # 06:     SUB R0, R1
        0x70,        # 07:     HLT
    ]
    m.ram.load_bytes(0x00, prog)
    m.pc = 0x00
    m.uar = 0x57
    m.set_switch("KDP", 0)
    m.set_jumper("A_TX3", "horizontal")
    m.run_until_stop(max_cycles=200)
    assert m.stop_reason == "TJ_HALT"
    assert m.r0 == 0x77
    assert m.ram.data[0x0A] == 0x77
    assert m.r1 == 0x00

    # Custom EEPROM edit test: modify 17H (HLT) to also set R0=0xFF via ALU before halting
    custom = encode_microinstruction(s=0xC, m=1, b=3, ldri=1, ys=3, tj=1, dz=1, next_addr=0x55)
    m.set_cm_word(0x17, custom, "Custom HLT")
    m.pc = 0x07
    m.uar = 0x57
    m.run_until_stop(max_cycles=50)
    assert m.stop_reason == "TJ_HALT"
    assert m.r0 == 0xFF


# ======================================================================
# Regression Tests for All 5 QA Findings
# ======================================================================

def test_regression_b_tx9_read_and_a_tx9_t3_write_timing() -> None:
    """Issue 2: B_TX9 right tri-states U18 when WE=0; A_TX9 right SW does NOT write at T3."""
    m = TrainerMachine()
    m.apply_experiment_preset(3)

    # 1. Write AAH to 22H normally, then set B_TX9 right + WE=0 + CS=1 + SW->BUS=0
    m.ram.write(0x22, 0xAA)
    m.ar = 0x22
    m.set_jumper("B_TX9", "right")
    _set_bus_src(m, 0)
    m.set_switch("CS", 1)
    m.set_switch("WE", 0)
    bus = m.compute_bus()
    assert bus.contention is False
    assert bus.drivers == ["RAM"]
    assert bus.value == 0xAA  # Must show AAH from RAM, NOT 22H from AR!

    # 2. A_TX9 == "right": SW->BUS pulses ONLY at T4, NOT at T3 when M2114 writes!
    m.set_jumper("B_TX9", "left")
    m.set_jumper("A_TX9", "right")
    m.ram.write(0x10, 0x55)
    m.ar = 0x10
    m.set_sw_byte(0xAA)
    _set_bus_src(m, 1)  # SW->BUS
    _set_lddr(m, 1)     # LDDR1 (latches at T4)
    m.set_switch("CS", 1)
    m.set_switch("WE", 1)
    m.press_kqd()
    # T3 writes the undriven (Z) bus -> SRAM retains unknown X bits.
    # At T4+10ns, T4·LDDR1 clocks DR1 BEFORE U3 enables SW->BUS at T4+22ns!
    assert m.ram.data[0x10] == 0 and m.ram.x_mask[0x10] == 0xFF
    assert set(m.compute_bus(in_t4_pulse=True).drivers) == {"SW", "RAM"}
    assert m.dr1_x == 0xFF
    m.set_jumper("B_TX10", "right")
    m.press_kqd()
    # With A_TX9="right", BUS flashes 0xAA during T4 (book p.53), while DR1 clocked at T4+10ns saw Z -> X
    assert m.last_t4_bus_value == 0xAA
    assert m.dr1_x == 0xFF
    # Switching A_TX9="left" (continuous SW->BUS, book p.53) cleanly latches 0xAA into DR1
    m.set_jumper("A_TX9", "left")
    m.press_kqd()
    assert m.dr1 == 0xAA and m.dr1_x == 0


def test_regression_eeprom_persists_across_power_reset() -> None:
    """Issue 3: 2816 EEPROM retains burned microprogram across power_reset (book p.45)."""
    m = TrainerMachine()
    m.apply_experiment_preset(5)

    # Change 2DH (ADD: DR1+DR2->Rd) to bitwise AND (S=1011, M=1)
    and_word = encode_microinstruction(s=0xB, m=1, b=3, ldri=1, ys=3, dz=1, next_addr=0x55)
    m.set_cm_word(0x2D, and_word, "Custom AND")

    # Run Exp 5 program: 06H & 03H = 02H -> M[18H]
    prog = [0x41, 0x06, 0x42, 0x03, 0xD6, 0x06, 0x18, 0x70]
    m.ram.load_bytes(0x10, prog)
    m.pc = 0x10
    m.uar = 0x57
    m.set_jumper("A_TX3", "horizontal")
    m.set_switch("KDP", 0)
    m.run_until_stop(max_cycles=100)
    assert m.ram.data[0x18] == 0x02

    # Power-cycle reset clears volatile RAM & regs, but MUST preserve 2816 EEPROM!
    m.power_reset()
    assert m.ram.data[0x18] == 0x00
    assert m.cm[0x2D] == and_word
    assert m.cm_labels[0x2D] == "Custom AND"

    # Explicit factory restore resets EEPROM
    m.reset_cm_factory()
    assert m.cm[0x2D] != and_word


def test_regression_trace_records_complete_signals_and_timing() -> None:
    """Issue 4: Every trace entry includes full micro-commands and timing signal."""
    m = TrainerMachine()
    m.apply_experiment_preset(4)
    m.set_sw_byte(0x22)
    _set_bus_src(m, 1)  # SW->BUS
    m.set_switch("LDAR", 1)
    entry = m.press_kqd()
    assert "SW=22H" in entry["signals"]
    assert "SW→BUS" in entry["signals"]
    assert "LDAR=1" in entry["signals"]
    assert "T4" in entry["timing"]


def test_regression_scope_contention_and_stopped_clock() -> None:
    """Issue 5: Oscilloscope detects stopped clock AND bus contention honestly."""
    m = TrainerMachine()
    m.apply_experiment_preset(3)
    # Stopped clock
    s_stop = sample_oscilloscope(m, ch1="AR0", ch2="BUS0", timebase_ns_per_div=100.0)
    assert s_stop["clock_active"] is False
    assert "STOP" in s_stop["hint"]

    # Running continuous read with intentional SW->BUS contention (SW=0x00 pulls BUS0 low)
    for i in range(16):
        m.ram.write(i, i)
    m.set_jumper("B_TX11", "horizontal")
    m.set_jumper("A_TX1", "horizontal")
    m.set_jumper("A_TX2", "horizontal")
    m.set_sw_byte(0x00)
    _set_bus_src(m, 1)  # Contends with RAM!
    m.set_switch("CS", 1)
    m.set_switch("WE", 0)
    m.set_switch("LDAR", 1)
    m.set_switch("KDP", 0)
    m.press_kqd()
    s_bad = sample_oscilloscope(m, ch1="AR0", ch2="BUS0", timebase_ns_per_div=100.0)
    assert s_bad["bus_contention"] is True
    assert "总线冲突" in s_bad["hint"]
    # SW0=0 contends with RAM BUS0=1 on odd addresses -> 4-value unknown 'X' preserved on conflicting bits!
    assert "X" in s_bad["y2_states"]
    assert set(s_bad["y2_states"]) <= {"0", "X"}


# ======================================================================
# Full-Hardware Schematic Reproduction Tests (All 32 Jumpers, TL, R3, Scope)
# ======================================================================

def test_a_board_phase_gating_tx5_tx6_tx7_and_3speed_oscillator() -> None:
    """A_TX5/6/7 select the clock or a pull-up; A_TX1/2 select three frequencies."""
    m = TrainerMachine()
    assert len(m.jumpers) == 32
    assert m.freq_mode == "low"
    m.set_jumper("A_TX1", "horizontal")
    assert m.freq_mode == "med"
    m.set_jumper("A_TX2", "horizontal")
    assert m.freq_mode == "high"

    m.apply_experiment_preset(1)
    m.set_sw_byte(0xAA)
    _set_bus_src(m, 1)
    _set_lddr(m, 1)
    m.set_jumper("A_TX5", "horizontal")  # low -> pull-up clocks DR1 once
    assert m.dr1 == 0xAA
    m.set_sw_byte(0x55)
    m.press_kqd()
    assert m.dr1 == 0xAA and not m.running
    _set_lddr(m, 0)
    _set_lddr(m, 1)  # new gated edge with T4 still high, even at rest
    assert m.dr1 == 0x55
    m.set_jumper("A_TX5", "vertical")
    m.set_sw_byte(0x11)
    m.press_kqd()
    assert m.dr1 == 0x11

    m.apply_experiment_preset(3)
    m.ar = 5
    m.set_sw_byte(0x77)
    _set_bus_src(m, 1)
    m.set_switch("CS", 1)
    m.set_switch("WE", 1)
    m.set_jumper("A_TX6", "horizontal")
    assert m.ram.data[5] == 0x77
    m.set_sw_byte(0x99)
    assert m.ram.data[5] == 0x99  # active /WE follows data without another clock
    m.set_jumper("B_TX10", "right")
    m.set_sw_byte(0x33)
    m.press_kqd()
    assert m.ram.data[5] == 0x99

    m.apply_experiment_preset(5)
    m.uar = 0x57
    m.set_jumper("A_TX7", "horizontal")
    assert m.mir_word == m.cm[0x57]
    m.press_k40()
    m.press_kqd()
    assert m.mir_word == m.cm[0x57]
    m.press_clr()
    m.press_kqd()  # held high, so CLR's cleared MIR stays cleared
    assert m.mir_word == 0
    m.set_jumper("A_TX7", "vertical")
    m.press_k40()
    m.press_kqd()
    assert m.mir_word == m.cm[0x40]


def test_b_board_74ls299_shift_jumpers_and_tl_chain() -> None:
    """Register serial inputs and both halves of U7, Fig. 2-6."""
    m = TrainerMachine()
    m.apply_experiment_preset(2)

    # 1. Arithmetic vs logical right shift on R0 (B_TX3) + U7 TL latch
    m.r0 = 0x81
    m.set_switch("YS1", 0); m.set_switch("YS0", 1)  # SHR
    _set_ldr(m, 1)  # LDR0
    m.press_kqd()
    assert m.r0 == 0xC0  # B_TX3=vertical preserves sign bit 7
    assert m.tl == 1     # U7 TL latched pre-shift R0[0] == 1!

    m.set_jumper("B_TX3", "horizontal")  # logical SHR (0 into bit 7)
    m.press_kqd()
    assert m.r0 == 0x60
    assert m.tl == 0

    # 2. Left shift (B_TX4 vertical = 0 in) vs left rotate with external R0H feedback
    m.r0 = 0x81
    m.set_switch("YS1", 1); m.set_switch("YS0", 0)  # SHL
    m.press_kqd()
    assert m.r0 == 0x02
    m.r0 = 0x81
    m.set_jumper("B_TX4", "horizontal")
    m.set_patch("R0-SL", "R0H")
    m.press_kqd()
    assert m.r0 == 0x03  # rotated MSB into LSB!

    # 3. TL-R feeds external R1-SR; B_TX13 vertical (factory default) connects R1H to TL-L 2D.
    m.set_jumper("B_TX3", "vertical")
    m.set_jumper("B_TX5", "horizontal")
    m.set_patch("R1-SR", "TL-R")
    assert m.jumpers["B_TX13"] == "vertical"
    m.r0 = 0x03
    m.r1 = 0x00
    m.tl_left = 1
    m.set_switch("YS1", 0); m.set_switch("YS0", 1)  # SHR
    _set_ldr(m, 1); m.press_kqd()  # R0 -> 0x01, TL -> 1
    assert m.r0 == 0x01 and m.tl == 1
    _set_ldr(m, 2); m.press_kqd()  # Pre-edge R1H=0 -> tl_left=0; R1 shifts TL(1) into MSB -> 0x80!
    assert m.r1 == 0x80 and m.tl_left == 0

    m.press_kqd()
    assert m.tl_left == 1  # Pre-edge R1H=1 captured on the R1 clock with B_TX13 vertical!

    # Switching B_TX13 horizontal disconnects R1H from U7 2D (2CK is still clocked by R1):
    # external patch drives 2D, and open TTL 2D floats HIGH (1).
    m.set_jumper("B_TX13", "horizontal")
    m.set_patch("TL-L-D", "GND")
    m.r1 = 0x80
    m.press_kqd()
    assert m.tl_left == 0  # External GND captured despite R1H == 1
    m.set_patch("TL-L-D", None)
    m.r1 = 0x00
    m.press_kqd()
    assert m.tl_left == 1  # Open TTL 2D floats HIGH (1) on R1 clock, not frozen at 0!


def test_b_tx15_interrupt_sequence_and_c_board_tx1_to_tx7() -> None:
    """Verify INTR hardware interrupt (55H->5FH->5EH->5DH->57H) and C_TX1..C_TX7 MAR jumpers."""
    m = TrainerMachine()
    m.apply_experiment_preset(6)
    m.set_jumper("A_TX3", "horizontal")
    m.set_switch("KDP", 0)

    # Main program at 00H: INC R0 (A0), HLT (70)
    # Interrupt Service Routine at 30H: LDI 0xAB, R2 (42 AB), HLT (70)
    m.ram.load_bytes(0x00, [0xA0, 0x70])
    m.ram.load_bytes(0x30, [0x42, 0xAB, 0x70])
    m.set_sw_byte(0x30)  # 5DH loads ISR address from SW -> PC!
    m.pc = 0x00
    m.uar = 0x57

    # Raise hardware interrupt INTR=1 with B_TX15=vertical
    m.press_intr()
    assert m.intr == 1
    m.run_until_stop(max_cycles=120)
    assert m.stop_reason == "TJ_HALT"
    assert m.r0 == 0x01               # First instruction ran
    assert m.ram.data[0xF0] == 0x01   # Return PC=01H saved at M[F0H] by 5FH/5EH!
    assert m.r2 == 0xAB               # ISR at 30H executed!

    # Verify B_TX15=vertical ignores R3==0xFF when INTR=0
    m.press_clr()
    m.intr = 0
    m.r3 = 0xFF
    m.uar = 0x55
    m.set_switch("KDP", 1)
    m.press_kqd()
    assert m.uar == 0x5B  # Did NOT branch to 5FH!

    # Disconnecting the onboard pull-up does not assert /Sd. An external
    # low level sets the bit; releasing it leaves Q latched until CLR or T3.
    for idx, bit in enumerate((6, 5, 4), start=1):
        m.set_jumper(f"C_TX{idx}", "horizontal")
        m.press_clr()
        assert m.uar == 0
        pin = f"MAR{bit}"
        m.set_patch(pin, "GND")
        assert m.uar == (1 << bit)
        m.press_clr()
        assert m.uar == (1 << bit)
        m.set_patch(pin, "+5V")
        assert m.uar == (1 << bit)
        m.press_clr()
        assert m.uar == 0
        m.set_patch(pin, None)
        m.set_jumper(f"C_TX{idx}", "vertical")

    # Verify C_TX4..C_TX7 horizontal disables P(1) opcode dispatch (stays at 10H)
    for j in ("C_TX4", "C_TX5", "C_TX6", "C_TX7"):
        m.set_jumper(j, "horizontal")
    m.press_k40()
    m.set_sw_byte(0xFF)  # Normally jumps to 1FH
    m.press_kqd()
    assert m.uar == 0x10  # All 4 branch lines disabled!


def test_cloned_circuit_oscilloscope_general_behaviors() -> None:
    """Oscilloscope reflects arbitrary live circuits without experiment-specific hardcoding."""
    # 1. DR1H toggles 0->1 when DR1 increments across 0x7F -> 0x80 on T4!
    m = TrainerMachine()
    m.apply_experiment_preset(1)
    m.dr1 = 0x7E
    m.dr2 = 0x01
    _set_alu(m, 0b1001, 0, 0)  # DR1 + DR2
    _set_bus_src(m, 2)         # ALU->BUS
    _set_lddr(m, 1)            # LDDR1
    m.set_jumper("A_TX1", "horizontal")
    m.set_jumper("A_TX2", "horizontal")
    m.set_switch("KDP", 0)
    m.press_kqd()  # dr1 becomes 0x7F
    s = sample_oscilloscope(m, ch1="T4", ch2="DR1H", timebase_ns_per_div=100.0)
    assert s["y2"][0] == 0.0
    assert s["y2"][-1] == 1.0  # Flipped from 0x7F to 0x80 on T4!

    # 2. B_TX14="left" clocks AR on T3 (NOT T4), and M2114 BUS0 follows 200ns after T3!
    m = TrainerMachine()
    m.apply_experiment_preset(3)
    for i in range(16):
        m.ram.write(i, i)
    m.set_jumper("B_TX11", "horizontal")
    m.set_jumper("B_TX14", "left")  # T3 clocks AR!
    m.set_jumper("A_TX1", "horizontal")
    m.set_jumper("A_TX2", "horizontal")
    m.set_switch("CS", 1); m.set_switch("WE", 0); m.set_switch("LDAR", 1); m.set_switch("KDP", 0)
    m.press_kqd()
    s_t3 = sample_oscilloscope(m, ch1="AR0", ch2="BUS0", timebase_ns_per_div=100.0)
    t_ar = next(t for i, (t, v) in enumerate(zip(s_t3["times_ns"], s_t3["y1"])) if i > 0 and v != s_t3["y1"][i - 1])
    t_bus = next(t for i, (t, v) in enumerate(zip(s_t3["times_ns"], s_t3["y2"])) if i > 0 and v != s_t3["y2"][i - 1] and t > t_ar)
    assert 185.0 <= (t_bus - t_ar) <= 215.0

    # 3. A_TX9="right" pulses BUS0 ONLY during T4!
    m = TrainerMachine()
    m.apply_experiment_preset(1)
    m.set_jumper("A_TX9", "right")
    m.set_jumper("A_TX1", "horizontal")
    m.set_jumper("A_TX2", "horizontal")
    m.set_sw_byte(0x01)
    _set_bus_src(m, 1)
    m.set_switch("KDP", 0)
    m.press_kqd()
    s_sw = sample_oscilloscope(m, ch1="T4", ch2="BUS0", timebase_ns_per_div=100.0)
    assert s_sw["y2_states"][0] == "Z"  # Before T4: floating high-Z
    assert "1" in s_sw["y2_states"] and max(s_sw["y2"]) == 1.0  # Pulsed HIGH during T4!
    assert s_sw["y2_states"][-1] == "Z"  # Returned to high-Z after T4!

    # 4. Fig. 2-9 pull-up holds T4 and the T4-enabled switch bus high.
    m.set_jumper("A_TX5", "horizontal")
    s_cut = sample_oscilloscope(m, ch1="T4", ch2="BUS0", timebase_ns_per_div=100.0)
    assert set(s_cut["y1"]) == {1.0}
    assert set(s_cut["y2"]) == {1.0}
    assert "TX5" in s_cut["hint"]
