"""Gate-level accurate DM74LS181N (4-bit) and cascaded 8-bit ALU model.

Follows TI SN74LS181 active-high data convention and Appendix 2 (p.103) of
《计算机组成原理实验指导教程》.

On B-BOARD:
- U3 (low 4 bits, bits 3..0) receives inverted CN (`Cn_bar = not CN`) at pin 7.
- U3 pin 16 (`Cn4_bar`) feeds U2 (high 4 bits, bits 7..4) pin 7 (`Cn_bar`).
- U2 pin 16 (`Cn8_bar`) drives carry flip-flop U25 (74LS74) D input;
  CY is taken from /Q, so CY = 1 when Cn8_bar == 0 (carry generated).
"""

from __future__ import annotations

from dataclasses import dataclass

# Reference names matching Appendix 2 (book p.103) for UI display & Table 3-1
ALU_OPS_TABLE: list[dict[str, str]] = [
    {"s": "0000", "logic": "F = ~A",          "arith_nc": "F = A",                  "arith_c": "F = A + 1"},
    {"s": "0001", "logic": "F = ~(A | B)",    "arith_nc": "F = A | B",              "arith_c": "F = (A | B) + 1"},
    {"s": "0010", "logic": "F = ~A & B",      "arith_nc": "F = A | ~B",             "arith_c": "F = (A | ~B) + 1"},
    {"s": "0011", "logic": "F = 0",           "arith_nc": "F = -1 (0xFF)",          "arith_c": "F = 0"},
    {"s": "0100", "logic": "F = ~(A & B)",    "arith_nc": "F = A + (A & ~B)",       "arith_c": "F = A + (A & ~B) + 1"},
    {"s": "0101", "logic": "F = ~B",          "arith_nc": "F = (A | B) + (A & ~B)", "arith_c": "F = (A | B) + (A & ~B) + 1"},
    {"s": "0110", "logic": "F = A ^ B",       "arith_nc": "F = A - B - 1",          "arith_c": "F = A - B"},
    {"s": "0111", "logic": "F = A & ~B",      "arith_nc": "F = (A & ~B) - 1",       "arith_c": "F = A & ~B"},
    {"s": "1000", "logic": "F = ~A | B",      "arith_nc": "F = A + (A & B)",        "arith_c": "F = A + (A & B) + 1"},
    {"s": "1001", "logic": "F = ~(A ^ B)",    "arith_nc": "F = A + B",              "arith_c": "F = A + B + 1"},
    {"s": "1010", "logic": "F = B",           "arith_nc": "F = (A | ~B) + (A & B)", "arith_c": "F = (A | ~B) + (A & B) + 1"},
    {"s": "1011", "logic": "F = A & B",       "arith_nc": "F = (A & B) - 1",        "arith_c": "F = A & B"},
    {"s": "1100", "logic": "F = 1 (0xFF)",    "arith_nc": "F = A + A",              "arith_c": "F = A + A + 1"},
    {"s": "1101", "logic": "F = A | ~B",      "arith_nc": "F = (A | B) + A",        "arith_c": "F = (A | B) + A + 1"},
    {"s": "1110", "logic": "F = A | B",       "arith_nc": "F = (A | ~B) + A",       "arith_c": "F = (A | ~B) + A + 1"},
    {"s": "1111", "logic": "F = A",           "arith_nc": "F = A - 1",              "arith_c": "F = A"},
]


@dataclass(frozen=True)
class ALUResult:
    f: int
    cn4_bar: int   # Intermediate carry-out from low 74LS181 (U3), active-low
    cn8_bar: int   # Final carry-out from high 74LS181 (U2), active-low
    carry_out: int # Active-high carry flag (1 when cn8_bar == 0)
    desc: str


def alu_4bit_74ls181(a: int, b: int, s: int, m: int, cn_bar: int) -> tuple[int, int]:
    """Simulate a single 4-bit DM74LS181N (active-high data).

    Args:
        a: 4-bit operand A (0..15)
        b: 4-bit operand B (0..15)
        s: 4-bit function select S3..S0 (0..15)
        m: Mode select (1 = logic, 0 = arithmetic)
        cn_bar: Active-low carry-in (1 = no carry, 0 = carry in)

    Returns:
        (f, cn4_bar): 4-bit result F and active-low carry-out Cn+4_bar.
    """
    s0 = (s >> 0) & 1
    s1 = (s >> 1) & 1
    s2 = (s >> 2) & 1
    s3 = (s >> 3) & 1

    f = 0
    c = 0 if cn_bar else 1  # Internal active-high carry chain

    for i in range(4):
        ai = (a >> i) & 1
        bi = (b >> i) & 1
        nbi = 1 - bi

        g_i = (ai & bi & s3) | (ai & nbi & s2)
        p_i = ai | (bi & s0) | (nbi & s1)

        if m:
            fi = 1 - (p_i ^ g_i)
        else:
            fi = (p_i ^ g_i) ^ c
            c = g_i | (p_i & c)

        f |= (fi << i)

    # Carry-out pin Cn+4_bar is active-low (always reflects arithmetic carry chain)
    if m:
        # Compute arithmetic carry chain for Cn+4_bar even when M=1 (hardware behavior)
        c = 0 if cn_bar else 1
        for i in range(4):
            ai = (a >> i) & 1
            bi = (b >> i) & 1
            nbi = 1 - bi
            g_i = (ai & bi & s3) | (ai & nbi & s2)
            p_i = ai | (bi & s0) | (nbi & s1)
            c = g_i | (p_i & c)

    cn4_bar = 0 if c else 1
    return f & 0xF, cn4_bar


def alu_8bit(a: int, b: int, s: int, m: int, cn: int) -> ALUResult:
    """Simulate the cascaded 8-bit ALU (U3 low + U2 high DM74LS181N).

    Args:
        a: 8-bit DR1 value
        b: 8-bit DR2 value
        s: 4-bit S3..S0 (0..15)
        m: 1 = logic, 0 = arithmetic
        cn: Board CN signal (active-high: 0 = no carry -> Cn_bar=1; 1 = carry -> Cn_bar=0)
    """
    a &= 0xFF
    b &= 0xFF
    s &= 0xF
    m = 1 if m else 0
    cn_bar = 0 if cn else 1

    f_low, cn4_bar = alu_4bit_74ls181(a & 0xF, b & 0xF, s, m, cn_bar)
    f_high, cn8_bar = alu_4bit_74ls181((a >> 4) & 0xF, (b >> 4) & 0xF, s, m, cn4_bar)
    f = ((f_high << 4) | f_low) & 0xFF

    entry = ALU_OPS_TABLE[s]
    if m:
        desc = entry["logic"]
    elif cn == 0:
        desc = entry["arith_nc"]
    else:
        desc = entry["arith_c"]

    return ALUResult(
        f=f,
        cn4_bar=cn4_bar,
        cn8_bar=cn8_bar,
        carry_out=0 if cn8_bar else 1,
        desc=desc,
    )
