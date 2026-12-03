"""4-value digital logic primitives ('0', '1', 'Z', 'X') for faithful bus, register, and gate modeling."""

from __future__ import annotations

from typing import Iterable

LOGIC_0 = "0"
LOGIC_1 = "1"
LOGIC_Z = "Z"
LOGIC_X = "X"

VALID_GATE_OPS = ("BUF", "NOT", "AND", "NAND", "OR", "NOR", "XOR", "XNOR")
BusDriver = tuple[str, int, int]


def bit_state(val: int, x_mask: int = 0, z_mask: int = 0, bit: int = 0) -> str:
    """Return '0', '1', 'Z', or 'X' for one bit of a multi-bit word."""
    if (z_mask >> bit) & 1:
        return LOGIC_Z
    if (x_mask >> bit) & 1:
        return LOGIC_X
    return LOGIC_1 if ((val >> bit) & 1) else LOGIC_0


def bits_to_str(val: int, x_mask: int = 0, z_mask: int = 0, width: int = 8) -> str:
    """Format a width-bit 4-value vector MSB..LSB as characters from {'0','1','Z','X'}."""
    return "".join(bit_state(val, x_mask, z_mask, b) for b in range(width - 1, -1, -1))


def invert_4val(level: str) -> str:
    if level == LOGIC_0:
        return LOGIC_1
    if level == LOGIC_1:
        return LOGIC_0
    return LOGIC_X


def eval_gate_4val(op: str, inputs: Iterable[str]) -> str:
    """Evaluate a combinational gate using IEEE-1364 4-value logic."""
    op = op.upper()
    vals = list(inputs)
    if not vals:
        raise ValueError("Gate requires at least one input")
    if op == "BUF":
        return vals[0] if vals[0] in (LOGIC_0, LOGIC_1) else LOGIC_X
    if op == "NOT":
        return invert_4val(vals[0])
    if op in ("AND", "NAND"):
        if LOGIC_0 in vals:
            out = LOGIC_0
        elif all(v == LOGIC_1 for v in vals):
            out = LOGIC_1
        else:
            out = LOGIC_X
        return invert_4val(out) if op == "NAND" else out
    if op in ("OR", "NOR"):
        if LOGIC_1 in vals:
            out = LOGIC_1
        elif all(v == LOGIC_0 for v in vals):
            out = LOGIC_0
        else:
            out = LOGIC_X
        return invert_4val(out) if op == "NOR" else out
    if op in ("XOR", "XNOR"):
        if any(v not in (LOGIC_0, LOGIC_1) for v in vals):
            return LOGIC_X
        parity = 0
        for v in vals:
            parity ^= (1 if v == LOGIC_1 else 0)
        out = LOGIC_1 if parity else LOGIC_0
        return invert_4val(out) if op == "XNOR" else out
    raise ValueError(f"Unknown gate op: {op!r}")


def resolve_tri_state_8bit(drivers: list[BusDriver]) -> tuple[int, int, int, int]:
    """Resolve 8-bit tri-state bus drivers: each driver is (name, value, x_mask).

    Returns:
        (value, x_mask, z_mask, conflict_bits)
        - No drivers: (0, 0, 0xFF, 0) -> all 8 bits High-Z ('Z')
        - 1 driver: (val & ~x, x, 0, 0)
        - >1 drivers: bits where drivers disagree (or any driver has X) become 'X'
          and are flagged in conflict_bits; bits where all drivers agree keep '0'/'1'.
    """
    if not drivers:
        return 0x00, 0x00, 0xFF, 0x00
    if len(drivers) == 1:
        _, v, xm = drivers[0]
        xm &= 0xFF
        return (v & (~xm) & 0xFF), xm, 0x00, 0x00

    value = 0
    x_mask = 0
    conflict_bits = 0
    for bit in range(8):
        mask = 1 << bit
        any_x = False
        seen_0 = False
        seen_1 = False
        for _, v, xm in drivers:
            if xm & mask:
                any_x = True
                break
            if v & mask:
                seen_1 = True
            else:
                seen_0 = True
        if any_x or (seen_0 and seen_1):
            x_mask |= mask
            conflict_bits |= mask
        elif seen_1:
            value |= mask
    return value, x_mask, 0x00, conflict_bits


def resolve_tri_state_8bit_with_uncertain(
    definite_drivers: list[BusDriver],
    uncertain_drivers: list[BusDriver],
) -> tuple[int, int, int, int]:
    """Resolve independently optional drivers against a definite bus baseline."""
    value, x_mask, z_mask, conflict_bits = resolve_tri_state_8bit(definite_drivers)
    if not uncertain_drivers:
        return value, x_mask, z_mask, conflict_bits
    if not definite_drivers:
        return 0, 0xFF, 0, 0

    optional_conflict = 0
    for _, driver_value, driver_x in uncertain_drivers:
        optional_conflict |= (value ^ driver_value) | driver_x
    optional_conflict &= ~x_mask & 0xFF
    return value & ~optional_conflict, x_mask | optional_conflict, 0, conflict_bits | optional_conflict


def resolve_tri_state_8bit_with_grouped_enables(
    definite_drivers: list[BusDriver],
    uncertain_drivers: dict[str, tuple[list[BusDriver], list[BusDriver]]],
) -> tuple[int, int, int, int]:
    """Merge bus outcomes with each unknown source's low and high driver groups.

    The two groups for one source are mutually exclusive. Groups for different
    sources are independent, so their possible driven bits can be folded together
    without simulating every combination of source levels.
    """
    one, unknown, z_mask, conflict_bits = resolve_tri_state_8bit(definite_drivers)
    if not uncertain_drivers:
        return one, unknown, z_mask, conflict_bits

    zero = ~(one | unknown | z_mask) & 0xFF
    can_drive = always_driven = bool(definite_drivers)
    for low_drivers, high_drivers in uncertain_drivers.values():
        low_ones, low_x, low_z, low_conflict = resolve_tri_state_8bit(low_drivers)
        high_ones, high_x, high_z, high_conflict = resolve_tri_state_8bit(high_drivers)
        group_one = low_ones | high_ones
        low_zeros = ~(low_ones | low_x | low_z) & 0xFF
        high_zeros = ~(high_ones | high_x | high_z) & 0xFF
        group_zero = low_zeros | high_zeros
        group_unknown = low_x | high_x
        conflict_bits |= low_conflict | high_conflict
        if can_drive and (low_drivers or high_drivers):
            conflict_bits |= (zero & group_one) | (one & group_zero) | unknown | group_unknown
        can_drive |= bool(low_drivers or high_drivers)
        always_driven |= bool(low_drivers and high_drivers)
        zero |= group_zero
        one |= group_one
        unknown |= group_unknown

    if not can_drive:
        return 0, 0, 0xFF, 0
    x_mask = (unknown | (zero & one)) if always_driven else 0xFF
    return one & ~x_mask, x_mask, 0, conflict_bits


def merge_4val(v1: int, x1: int, v2: int, x2: int, width: int = 8) -> tuple[int, int]:
    """Merge two possible register outcomes (e.g., hold vs write on an X clock/enable).

    Bits that are known and identical in both outcomes stay known; bits that differ
    or are unknown in either outcome become X.
    """
    mask = (1 << width) - 1
    diff = (v1 ^ v2) & mask
    out_x = (x1 | x2 | diff) & mask
    out_v = v1 & (~out_x) & mask
    return out_v, out_x
