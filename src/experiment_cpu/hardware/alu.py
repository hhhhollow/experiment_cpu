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
    f_x: int = 0          # Unknown bitmask for F[7:0]
    cn4_bar_x: int = 0    # 1 if Cn+4_bar is unknown ('X')
    cn8_bar_x: int = 0    # 1 if Cn+8_bar is unknown ('X')
    carry_out_x: int = 0  # 1 if carry_out is unknown ('X')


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


def _alu_8bit_slice_4val(
    a: int, b: int, s: int, m: int, cn: int,
    a_x: int, b_x: int, cn_x: int,
) -> tuple[int, int, int, int, int, int]:
    """Exact bit-by-bit 4-value propagation for fixed concrete (s, m)."""
    s0 = (s >> 0) & 1
    s1 = (s >> 1) & 1
    s2 = (s >> 2) & 1
    s3 = (s >> 3) & 1
    c_set = (0, 1) if cn_x else (1 if cn else 0,)

    f_val = 0
    f_x = 0
    cn4_set: tuple[int, ...] = (0,)

    for i in range(8):
        a_opts = (0, 1) if ((a_x >> i) & 1) else ((a >> i) & 1,)
        b_opts = (0, 1) if ((b_x >> i) & 1) else ((b >> i) & 1,)
        f_possible = 0
        c_next = 0
        for ai in a_opts:
            for bi in b_opts:
                nbi = 1 - bi
                g_i = (ai & bi & s3) | (ai & nbi & s2)
                p_i = ai | (bi & s0) | (nbi & s1)
                if m:
                    fi = 1 - (p_i ^ g_i)
                    f_possible |= 1 << fi
                    for ci in c_set:
                        c_next |= 1 << (g_i | (p_i & ci))
                else:
                    pg = p_i ^ g_i
                    for ci in c_set:
                        f_possible |= 1 << (pg ^ ci)
                        c_next |= 1 << (g_i | (p_i & ci))
        if f_possible == 3:
            f_x |= 1 << i
        elif f_possible == 2:
            f_val |= 1 << i
        c_set = tuple(v for v in (0, 1) if c_next & (1 << v))
        if i == 3:
            cn4_set = c_set

    cn4_bar_x = 1 if len(cn4_set) > 1 else 0
    cn4_bar = 0 if cn4_bar_x else (0 if cn4_set[0] else 1)
    cn8_bar_x = 1 if len(c_set) > 1 else 0
    cn8_bar = 0 if cn8_bar_x else (0 if c_set[0] else 1)
    return f_val, f_x, cn4_bar, cn4_bar_x, cn8_bar, cn8_bar_x


def alu_8bit_4val(
    a: int, b: int, s: int, m: int, cn: int,
    *,
    a_x: int = 0, b_x: int = 0, s_x: int = 0, m_x: int = 0, cn_x: int = 0,
) -> ALUResult:
    """Bit-accurate 4-value 8-bit 74LS181 ALU model preserving known and unknown ('X') bits."""
    a &= 0xFF
    b &= 0xFF
    s &= 0xF
    m = 1 if m else 0
    cn = 1 if cn else 0
    a_x &= 0xFF
    b_x &= 0xFF
    s_x &= 0xF
    m_x = 1 if m_x else 0
    cn_x = 1 if cn_x else 0

    if not (a_x or b_x or s_x or m_x or cn_x):
        return alu_8bit(a, b, s, m, cn)

    if not (s_x or m_x):
        f_val, f_x, cn4_bar, cn4_bar_x, cn8_bar, cn8_bar_x = _alu_8bit_slice_4val(
            a, b, s, m, cn, a_x, b_x, cn_x,
        )
        entry = ALU_OPS_TABLE[s]
        desc = entry["logic"] if m else (entry["arith_nc"] if (not cn_x and cn == 0) else entry["arith_c"])
        if cn_x and not m:
            desc = f"{entry['arith_nc']} / {entry['arith_c']} (CN=X)"
        return ALUResult(
            f=f_val, cn4_bar=cn4_bar, cn8_bar=cn8_bar,
            carry_out=0 if cn8_bar_x else (0 if cn8_bar else 1),
            desc=desc,
            f_x=f_x, cn4_bar_x=cn4_bar_x, cn8_bar_x=cn8_bar_x, carry_out_x=cn8_bar_x,
        )

    # Unknown control bits (s_x or m_x): merge all concrete (s, m) variants.
    m_opts = (0, 1) if m_x else (m,)
    s_opts = [cand for cand in range(16) if ((cand ^ s) & (~s_x & 0xF)) == 0]
    f_seen_0 = 0
    f_seen_1 = 0
    f_x = 0
    cn4_seen = 0
    cn8_seen = 0
    for mc in m_opts:
        for sc in s_opts:
            fv, fx, c4, c4x, c8, c8x = _alu_8bit_slice_4val(a, b, sc, mc, cn, a_x, b_x, cn_x)
            f_x |= fx
            known = (~fx) & 0xFF
            f_seen_1 |= fv & known
            f_seen_0 |= (~fv) & known
            cn4_seen |= 3 if c4x else (1 << c4)
            cn8_seen |= 3 if c8x else (1 << c8)
    f_x |= f_seen_0 & f_seen_1
    f_val = f_seen_1 & (~f_x & 0xFF)
    cn4_bar_x = 1 if cn4_seen == 3 else 0
    cn4_bar = 0 if cn4_bar_x else (1 if cn4_seen == 2 else 0)
    cn8_bar_x = 1 if cn8_seen == 3 else 0
    cn8_bar = 0 if cn8_bar_x else (1 if cn8_seen == 2 else 0)
    return ALUResult(
        f=f_val, cn4_bar=cn4_bar, cn8_bar=cn8_bar,
        carry_out=0 if cn8_bar_x else (0 if cn8_bar else 1),
        desc="ALU(控制未知 X)",
        f_x=f_x, cn4_bar_x=cn4_bar_x, cn8_bar_x=cn8_bar_x, carry_out_x=cn8_bar_x,
    )
