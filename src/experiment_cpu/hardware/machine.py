"""Complete 3-board Computer Organization Trainer Machine (A-BOARD, B-BOARD, C-BOARD).

Unified 4-value ('0', '1', 'Z', 'X') causal discrete-event hardware model:
- A-BOARD: Control switches, 74LS138/139 decoders, SW7..SW0, timing generator (T1..T4),
           KDP/KQD/CLR buttons, TX1..TX9 (3-pos TX9) & TX jumpers, display LEDs, power input.
- B-BOARD: Dual DM74LS181N ALU (4-value), DR1/DR2 (74LS273), R0/R1/R2 (74LS299) with
           TX3..TX8 & TX13, U7 TL (74LS74), R3 (74LS161x2) with OF & TX15, U25 CY/INTR
           (74LS74, CY on pin 6 /Q so CLR sets CY=1; INTR /2Rd async clear on /P7),
           M2114x2 256x8 SRAM (4-value), AR & PC (74LS161x2), TX1..TX15.
- C-BOARD: 4x2816 Control Memory (128x32), MIR (74LS273x4), uAR/MAR (74LS74x4),
           IR (74LS273), P(1)..P(6) branch logic, K40 button (via C_TX1), TX1..TX7, LEDs.
- External breadboard: User combinational gates (EXT:<id>), manual logic inputs (EXT_IN0..3),
           and enable-gated 8-bit tri-state bus ports (EXT(<id>)).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, auto
import heapq
import re
from typing import Any

from .alu import ALUResult, alu_8bit_4val
from .logic4 import (
    LOGIC_0,
    LOGIC_1,
    LOGIC_X,
    LOGIC_Z,
    VALID_GATE_OPS,
    BusDriver,
    bit_state,
    bits_to_str,
    eval_gate_4val,
    invert_4val,
    merge_4val,
    resolve_tri_state_8bit_with_grouped_enables,
)
from .memory import MainMemory
from .microcode import (
    build_factory_microprogram,
    decode_microinstruction,
)

# Device propagation delays & timing parameters (shared by machine & oscilloscope)
GATE_PROP_DELAY_NS = 10.0
BUF_PROP_DELAY_NS = 12.0
REG_CLK_TO_Q_NS = 15.0
ALU_CARRY_PROP_DELAY_NS = 38.0
M2114_ACCESS_TIME_NS = 200.0  # OKI MSM2114L-2 max address-to-data access time
PULSE_DUTY = 0.85
HIGH_FREQ_PHASE_NS = 500.0
MED_FREQ_PHASE_NS = 50_000.0
LOW_FREQ_PHASE_NS = 125_000_000.0

FREQ_PHASE_NS: dict[str, float] = {
    "high": HIGH_FREQ_PHASE_NS,
    "med": MED_FREQ_PHASE_NS,
    "low": LOW_FREQ_PHASE_NS,
}
FREQ_LABELS: dict[str, str] = {
    "high": "高频 ~500 kHz",
    "med": "中频 ~5 kHz",
    "low": "低频 ~2 Hz",
}

class _RamAccess(Enum):
    SETTLED = auto()
    PENDING = auto()


_RAM_SETTLED = _RamAccess.SETTLED
_RAM_PENDING = _RamAccess.PENDING
_RamRead = tuple[int, int, int | None]
_RamOutput = _RamAccess | _RamRead

# All A-board direct latching switches
CONTROL_SWITCH_NAMES = (
    "S3", "S2", "S1", "S0", "M", "CS", "WE", "CN",
    "LDAR", "LDPC", "LD1", "LDR3", "LD3", "LDCY", "YS1", "YS0",
)
ENCODER_SWITCH_NAMES = ("L6", "L5", "L4", "L3", "L2", "L1", "L0")
DATA_SWITCH_NAMES = ("SW7", "SW6", "SW5", "SW4", "SW3", "SW2", "SW1", "SW0")
EXTERNAL_INPUT_NAMES = ("EXT_IN0", "EXT_IN1", "EXT_IN2", "EXT_IN3")

# Valid jumper options — ALL 32 jumpers across A-BOARD (10), B-BOARD (15), C-BOARD (7)
JUMPER_OPTIONS: dict[str, tuple[str, ...]] = {
    # A-BOARD (10 jumpers)
    "A_TX1": ("vertical", "horizontal"),   # vertical=+C_mid, horizontal=disconnect (3-speed RC osc)
    "A_TX2": ("vertical", "horizontal"),   # vertical=+C_low, horizontal=disconnect (3-speed RC osc)
    "A_TX3": ("vertical", "horizontal"),   # DZ: vertical=enabled, horizontal=disabled(GND)
    "A_TX4": ("vertical", "horizontal"),   # TJ: vertical=enabled, horizontal=disabled(GND)
    "A_TX5": ("vertical", "horizontal"),   # T4, T3, T2 select U10 or the +5V pull-up (Fig 2-9)
    "A_TX6": ("vertical", "horizontal"),
    "A_TX7": ("vertical", "horizontal"),
    "A_TX8": ("vertical", "horizontal"),   # vertical=A-board U1/U2/U5/U7 enabled, horizontal=tri-stated
    "A_TX9": ("left", "right", "vertical"),  # SW->BUS U3 /OE (Fig 2-2/2-8): left=/SW-BUS, right=/(T4&SW-BUS), vertical=top pin /SW-BUS# (default off / ext /SW-OE; PCB continuity TBD)
    "A_TX":  ("vertical", "horizontal"),   # U9 /OE: vertical=+5V (off), horizontal=backplane A15 (/P7)
    # B-BOARD (15 jumpers)
    "B_TX1":  ("vertical", "horizontal"),  # ALU->BUS: vertical=controlled, horizontal=disabled(+5V)
    "B_TX2":  ("horizontal", "vertical", "ground"),  # CN switch, T4 or GND
    # SR selects sign feedback or the external input. SL selects zero or the external input.
    "B_TX3":  ("vertical", "horizontal"),  # R0-SR
    "B_TX4":  ("vertical", "horizontal"),  # R0-SL
    "B_TX5":  ("vertical", "horizontal"),  # R1-SR
    "B_TX6":  ("vertical", "horizontal"),  # R1-SL
    "B_TX7":  ("vertical", "horizontal"),  # R2-SR
    "B_TX8":  ("vertical", "horizontal"),  # R2-SL
    "B_TX9":  ("left", "right"),           # U18 AR->BUS (Fig 2-7): left=+5V(off), right=/(T3&WE)
    "B_TX10": ("left", "right"),           # U14 inverts CS (left) or GND (right, RAM disabled)
    "B_TX11": ("vertical", "horizontal"),  # AR mode: vertical=parallel load, horizontal=count +1
    "B_TX12": ("vertical", "horizontal"),  # PC->BUS: vertical=controlled, horizontal=disabled(+5V)
    "B_TX13": ("vertical", "horizontal"),  # Vertical connects R1H to U7 pin 12 (TL-L 2D); horizontal=external/open
    "B_TX14": ("right", "left"),           # AR clock: right=T4, left=T3
    "B_TX15": ("vertical", "horizontal"),  # P(6) flag select: vertical=INTR interrupt, horizontal=R3 OF overflow
    # C-BOARD (7 jumpers — MAR6..MAR0 direct-set /Sd, Fig 2-12)
    "C_TX1": ("vertical", "horizontal"),   # MAR6..4 /PRE: onboard pull-up (+K40 on MAR6) or external input
    "C_TX2": ("vertical", "horizontal"),
    "C_TX3": ("vertical", "horizontal"),
    "C_TX4": ("vertical", "horizontal"),   # MAR3..0 /PRE: onboard /MS line or external input
    "C_TX5": ("vertical", "horizontal"),
    "C_TX6": ("vertical", "horizontal"),
    "C_TX7": ("vertical", "horizontal"),
}

MAR_INPUTS = tuple(f"MAR{bit}" for bit in range(7))
SHIFT_INPUTS = tuple(f"R{i}-{end}" for i in range(3) for end in ("SR", "SL"))
ACTIVE_HIGH_CONTROL_PINS = (
    *CONTROL_SWITCH_NAMES,
    "LDR0", "LDR1", "LDR2", "LDDR1", "LDDR2", "LDIR",
    "DZ", "TJ",
)
ACTIVE_LOW_BUS_CONTROL_PINS = (
    "/SW-BUS", "/ALU-BUS", "/PC-BUS", "/R0-BUS", "/R1-BUS", "/R2-BUS",
    "/F0-BUS", "/AR-BUS", "/SW-OE",
)
_ACTIVE_LOW_BUS_FIELD_MAP = {
    "/SW-BUS": "sw_bus",
    "/ALU-BUS": "alu_bus",
    "/PC-BUS": "pc_bus",
    "/R0-BUS": "r0_bus",
    "/R1-BUS": "r1_bus",
    "/R2-BUS": "r2_bus",
    "/F0-BUS": "f0_bus",
    "/AR-BUS": "ar_bus",
    "/SW-OE": "sw_oe_ext",
}
_ACTIVE_HIGH_CTRL_SET = frozenset(ACTIVE_HIGH_CONTROL_PINS)
_SHARED_ACTIVE_HIGH_FIELDS = (
    ("s3", "S3"), ("s2", "S2"), ("s1", "S1"), ("s0", "S0"),
    ("m", "M"), ("cs", "CS"), ("we", "WE"), ("cn", "CN"),
    ("ldar", "LDAR"), ("ldpc", "LDPC"), ("ld1", "LD1"),
    ("ldr3", "LDR3"), ("ld3", "LD3"), ("ldcy", "LDCY"),
    ("ys1", "YS1"), ("ys0", "YS0"),
    ("ldr0", "LDR0"), ("ldr1", "LDR1"), ("ldr2", "LDR2"),
    ("lddr1", "LDDR1"), ("lddr2", "LDDR2"), ("ldir", "LDIR"),
)
_SHARED_ACTIVE_LOW_FIELDS = (
    ("sw_bus", "/SW-BUS"), ("alu_bus", "/ALU-BUS"), ("pc_bus", "/PC-BUS"),
    ("r0_bus", "/R0-BUS"), ("r1_bus", "/R1-BUS"), ("r2_bus", "/R2-BUS"),
)
_SERIAL_IN_ORDER = ("R0-SR", "R0-SL", "R1-SR", "R1-SL", "R2-SR", "R2-SL")
_SERIAL_IN_IDX = {name: i for i, name in enumerate(_SERIAL_IN_ORDER)}
_EXT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,16}$")

PATCH_JUMPERS: dict[str, str] = {pin: f"C_TX{7 - bit}" for bit, pin in enumerate(MAR_INPUTS)}
PATCH_JUMPERS.update({
    f"R{i}-{end}": f"B_TX{base + 2 * i}"
    for i in range(3) for end, base in (("SR", 3), ("SL", 4))
})
PATCH_JUMPERS["TL-L-D"] = "B_TX13"
for _ctrl_pin in ACTIVE_HIGH_CONTROL_PINS:
    PATCH_JUMPERS[_ctrl_pin] = "控制孔(高有效)"
for _bus_pin in ACTIVE_LOW_BUS_CONTROL_PINS:
    PATCH_JUMPERS[_bus_pin] = "A_TX9 上位(低有效)" if _bus_pin == "/SW-OE" else "三态门(低有效)"

PATCH_SOURCES = (
    "GND", "+5V",
    *EXTERNAL_INPUT_NAMES,
    "CY", "INTR", "OF", "TL-R", "TL-L",
    "CN+8", "DR1H", "DR2H", "AR0",
    *(f"R{i}{end}" for i in range(3) for end in ("H", "L")),
    *(f"IR{bit}" for bit in range(7, -1, -1)),
    *(f"/IR{bit}" for bit in range(7, -1, -1)),
    *(f"BUS{bit}" for bit in range(7, -1, -1)),
    *DATA_SWITCH_NAMES,
    *(f"T{i}" for i in range(1, 5)),
    *(f"P{i}" for i in range(1, 16)),
    *(f"/P{i}" for i in range(1, 16)),
    *(f"/MS{i}" for i in range(4)),
)
_PATCH_SOURCES_SET = frozenset(PATCH_SOURCES)


@dataclass
class ActiveControls:
    """Resolved control signals currently driving the backplane bus."""
    source: str  # "A_BOARD", "C_BOARD", "A+C", or "NONE"
    s3: int = 0
    s2: int = 0
    s1: int = 0
    s0: int = 0
    m: int = 0
    cs: int = 0
    we: int = 0
    cn: int = 0
    ldar: int = 0
    ldpc: int = 0
    ld1: int = 0
    ldr3: int = 0
    ld3: int = 0
    ldcy: int = 0
    ys1: int = 0
    ys0: int = 0
    # Decoded bus sources (1 = active, i.e., active-low line pulled LOW)
    sw_bus: int = 0
    alu_bus: int = 0
    pc_bus: int = 0
    r0_bus: int = 0
    r1_bus: int = 0
    r2_bus: int = 0
    # Decoded register loads (1 = active)
    ldr0: int = 0
    ldr1: int = 0
    ldr2: int = 0
    lddr1: int = 0
    lddr2: int = 0
    ldir: int = 0
    # Microprogram-only & external bus-gate flags
    dz: int = 0
    tj: int = 0
    p_field: int = 0
    f0_bus: int = 0    # Interrupt vector F0H -> BUS (U9 /OE active)
    ar_bus: int = 0    # External /AR-BUS patch enable for U18
    sw_oe_ext: int = 0 # External /SW-OE patch enable when A_TX9 == "vertical"
    # Contention & unknown/oscillation status
    a_c_conflict: bool = False
    control_contention: bool = False
    contention_signals: tuple[str, ...] = ()
    x_signals: frozenset[str] = field(default_factory=frozenset)
    patch_oscillation: bool = False

    @property
    def s_val(self) -> int:
        return (self.s3 << 3) | (self.s2 << 2) | (self.s1 << 1) | self.s0

    @property
    def s_x_mask(self) -> int:
        xm = 0
        for bit, name in ((3, "S3"), (2, "S2"), (1, "S1"), (0, "S0")):
            if name in self.x_signals:
                xm |= 1 << bit
        return xm

    @property
    def ys_val(self) -> int:
        return (self.ys1 << 1) | self.ys0

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "S3": self.s3, "S2": self.s2, "S1": self.s1, "S0": self.s0,
            "M": self.m, "CS": self.cs, "WE": self.we, "CN": self.cn,
            "LDAR": self.ldar, "LDPC": self.ldpc, "LD1": self.ld1,
            "LDR3": self.ldr3, "LD3": self.ld3, "LDCY": self.ldcy,
            "YS1": self.ys1, "YS0": self.ys0,
            "SW_BUS": self.sw_bus, "ALU_BUS": self.alu_bus, "PC_BUS": self.pc_bus,
            "R0_BUS": self.r0_bus, "R1_BUS": self.r1_bus, "R2_BUS": self.r2_bus,
            "LDR0": self.ldr0, "LDR1": self.ldr1, "LDR2": self.ldr2,
            "LDDR1": self.lddr1, "LDDR2": self.lddr2, "LDIR": self.ldir,
            "DZ": self.dz, "TJ": self.tj, "P": self.p_field,
            "F0_BUS": self.f0_bus, "AR_BUS": self.ar_bus, "SW_OE_EXT": self.sw_oe_ext,
            "a_c_conflict": self.a_c_conflict,
            "control_contention": self.control_contention,
            "contention_signals": list(self.contention_signals),
            "x_signals": sorted(self.x_signals),
            "patch_oscillation": self.patch_oscillation,
        }


@dataclass(frozen=True)
class BusState:
    value: int
    drivers: list[str]
    contention: bool
    floating: bool
    x_mask: int = 0
    z_mask: int = 0
    conflict_bits: int = 0

    @property
    def bit_states(self) -> str:
        return bits_to_str(self.value, self.x_mask, self.z_mask, 8)


@dataclass(slots=True)
class PinSample:
    """Immutable 4-value circuit snapshot at a specific timestamp."""
    phases: tuple[int, int, int, int]  # (T1, T2, T3, T4) levels
    sw_byte: int
    alu: ALUResult
    bus: BusState
    ctrl: ActiveControls
    ar: int
    ar_x: int
    pc: int
    pc_x: int
    dr1: int
    dr1_x: int
    dr2: int
    dr2_x: int
    r0: int
    r0_x: int
    r1: int
    r1_x: int
    r2: int
    r2_x: int
    r3: int
    r3_x: int
    tl: int
    tl_x: int
    tl_left: int
    tl_left_x: int
    cy: int
    cy_x: int
    intr: int
    intr_x: int
    ir: int
    ir_x: int
    uar: int
    uar_x: int
    mir_x: int
    b_board_connected: bool
    c_board_powered: bool
    r_serial_in: tuple[str, str, str, str, str, str]
    ms_bar_states: tuple[str, str, str, str]
    ext_inputs: dict[str, int]
    ext_gate_out: dict[str, str]
    unstable_ext_gates: frozenset[str] = frozenset()

    def external_gate_seed(self, previous: dict[str, str]) -> dict[str, str]:
        """Carry stable outputs forward while retaining the seed of any oscillating gate."""
        return {
            gid: previous.get(gid, LOGIC_0) if gid in self.unstable_ext_gates else value
            for gid, value in self.ext_gate_out.items()
        }


@dataclass(frozen=True, slots=True)
class RecordedCycle:
    """Frozen immutable timestamped waveform log of one executed CPU cycle."""
    freq_mode: str
    phase_ns: float
    cycle_ns: float
    phase_pullups: tuple[bool, bool, bool]  # (TX7=T2, TX6=T3, TX5=T4) frozen at execution time
    events: tuple[tuple[float, PinSample], ...]
    bus_contention: bool
    bus_drivers: tuple[str, ...]
    ext_gate_ids: tuple[str, ...] = ()


def read_signal_4val(source: str, snap: PinSample) -> str:
    """Single source of truth for reading ANY pin/signal in 4-value logic ('0','1','Z','X')."""
    if source == "GND":
        return LOGIC_0
    if source == "+5V":
        return LOGIC_1
    if source in ("T1", "T2", "T3", "T4"):
        return LOGIC_1 if snap.phases[int(source[1]) - 1] else LOGIC_0
    if source.startswith("SW") and source[2:].isdigit():
        return LOGIC_1 if ((snap.sw_byte >> int(source[2:])) & 1) else LOGIC_0
    if source.startswith("EXT_IN"):
        return LOGIC_1 if snap.ext_inputs.get(source, 0) else LOGIC_0
    if source.startswith("EXT:"):
        return snap.ext_gate_out.get(source[4:], LOGIC_Z)
    if source.startswith("BUS") and source[3:].isdigit():
        return bit_state(snap.bus.value, snap.bus.x_mask, snap.bus.z_mask, int(source[3:]))

    # A/B shared control observation holes
    if source in _ACTIVE_HIGH_CTRL_SET:
        if source in snap.ctrl.x_signals:
            return LOGIC_X
        return LOGIC_1 if getattr(snap.ctrl, source.lower()) else LOGIC_0
    if source in _ACTIVE_LOW_BUS_FIELD_MAP:
        if source in snap.ctrl.x_signals:
            return LOGIC_X
        return LOGIC_0 if getattr(snap.ctrl, _ACTIVE_LOW_BUS_FIELD_MAP[source]) else LOGIC_1

    # C-board outputs: released ('Z') whenever C-board is unpowered
    if source.startswith("/MS") and source[3:].isdigit():
        return snap.ms_bar_states[int(source[3:])] if snap.c_board_powered else LOGIC_Z
    if source.startswith("/P") and source[2:].isdigit():
        if not snap.c_board_powered:
            return LOGIC_Z
        if snap.mir_x & 0xF00:
            return LOGIC_X
        return LOGIC_0 if snap.ctrl.p_field == int(source[2:]) else LOGIC_1
    if source.startswith("P") and source[1:].isdigit():
        if not snap.c_board_powered:
            return LOGIC_Z
        if snap.mir_x & 0xF00:
            return LOGIC_X
        return LOGIC_1 if snap.ctrl.p_field == int(source[1:]) else LOGIC_0
    if source.startswith("MAR") and source[3:].isdigit():
        return bit_state(snap.uar, snap.uar_x, 0, int(source[3:])) if snap.c_board_powered else LOGIC_Z
    if source.startswith("/IR") and source[3:].isdigit():
        return invert_4val(bit_state(snap.ir, snap.ir_x, 0, int(source[3:]))) if snap.c_board_powered else LOGIC_Z
    if source.startswith("IR") and source[2:].isdigit():
        return bit_state(snap.ir, snap.ir_x, 0, int(source[2:])) if snap.c_board_powered else LOGIC_Z

    # B-board outputs: released ('Z') whenever B-board is unplugged/unpowered
    if not snap.b_board_connected:
        return LOGIC_Z
    if source == "CN+8":
        return bit_state(snap.alu.cn8_bar, snap.alu.cn8_bar_x, 0, 0)
    if source == "CY":
        return bit_state(snap.cy, snap.cy_x, 0, 0)
    if source == "DR1H":
        return bit_state(snap.dr1, snap.dr1_x, 0, 7)
    if source == "DR2H":
        return bit_state(snap.dr2, snap.dr2_x, 0, 7)
    if source == "TL-R":
        return bit_state(snap.tl, snap.tl_x, 0, 0)
    if source == "TL-L":
        return bit_state(snap.tl_left, snap.tl_left_x, 0, 0)
    if source == "INTR":
        return bit_state(snap.intr, snap.intr_x, 0, 0)
    if source == "OF":
        if (snap.r3 | snap.r3_x) != 0xFF:
            return LOGIC_0
        return LOGIC_X if snap.r3_x else LOGIC_1
    if source in _SERIAL_IN_IDX:
        return snap.r_serial_in[_SERIAL_IN_IDX[source]]
    if len(source) == 3 and source[0] == "R" and source[1] in "012" and source[2] in "HL":
        idx = int(source[1])
        rval = (snap.r0, snap.r1, snap.r2)[idx]
        rx = (snap.r0_x, snap.r1_x, snap.r2_x)[idx]
        return bit_state(rval, rx, 0, 7 if source[2] == "H" else 0)
    if source.startswith("AR") and source[2:].isdigit():
        return bit_state(snap.ar, snap.ar_x, 0, int(source[2:]))

    raise ValueError(f"Unknown signal source: {source!r}")


class TrainerMachine:
    """Full state & causal discrete-event T1-T2-T3-T4 simulation of the 3-board lab trainer."""

    def __init__(self) -> None:
        # 1. Physical mechanical configuration (persists across power_reset!)
        self.switches: dict[str, int] = {
            name: 0
            for name in (*CONTROL_SWITCH_NAMES, *ENCODER_SWITCH_NAMES, *DATA_SWITCH_NAMES)
        }
        self.kdp: int = 1  # Single-step by default (1=single-step, 0=continuous)
        self.jumpers: dict[str, str] = self._default_jumpers()
        self.b_board_connected: bool = True   # A <-> B 64-pin Eurocard connector
        self.c_board_connected: bool = False  # B <-> C 64-pin Eurocard connector
        self.patch_wires: dict[str, str] = {}
        self.external_inputs: dict[str, int] = {name: 0 for name in EXTERNAL_INPUT_NAMES}
        self.external_gates: dict[str, dict[str, Any]] = {}
        self.external_bus_ports: dict[str, dict[str, Any]] = {}

        # 2. Non-volatile 2816 EEPROM (persists across power_reset & server restarts)
        self.cm, self.cm_labels = build_factory_microprogram()

        # 3. Volatile electrical state (cleared on power_reset)
        self.ram = MainMemory()
        self._reset_volatile_state()

    @staticmethod
    def _default_jumpers() -> dict[str, str]:
        return {
            "A_TX1": "vertical",
            "A_TX2": "vertical",
            "A_TX3": "horizontal",
            "A_TX4": "horizontal",
            "A_TX5": "vertical",
            "A_TX6": "vertical",
            "A_TX7": "vertical",
            "A_TX8": "vertical",
            "A_TX9": "left",
            "A_TX":  "vertical",
            "B_TX1":  "vertical",
            "B_TX2":  "horizontal",
            "B_TX3":  "vertical",
            "B_TX4":  "vertical",
            "B_TX5":  "vertical",
            "B_TX6":  "vertical",
            "B_TX7":  "vertical",
            "B_TX8":  "vertical",
            "B_TX9":  "left",
            "B_TX10": "left",
            "B_TX11": "vertical",
            "B_TX12": "vertical",
            "B_TX13": "vertical",
            "B_TX14": "right",
            "B_TX15": "vertical",
            "C_TX1": "vertical",
            "C_TX2": "vertical",
            "C_TX3": "vertical",
            "C_TX4": "vertical",
            "C_TX5": "vertical",
            "C_TX6": "vertical",
            "C_TX7": "vertical",
        }

    def _clear_c_volatile(self) -> None:
        self.uar: int = 0
        self.uar_x: int = 0
        self.mir_word: int = 0
        self.mir_x: int = 0
        self.mir_source_uar: int | None = None
        self.ir: int = 0
        self.ir_x: int = 0
        self.last_p_fired: int = 0

    def _clear_b_volatile(self) -> None:
        self.dr1: int = 0
        self.dr1_x: int = 0
        self.dr2: int = 0
        self.dr2_x: int = 0
        self.r0: int = 0
        self.r0_x: int = 0
        self.r1: int = 0
        self.r1_x: int = 0
        self.r2: int = 0
        self.r2_x: int = 0
        self.r3: int = 0
        self.r3_x: int = 0
        self.tl: int = 0
        self.tl_x: int = 0
        self.tl_left: int = 0
        self.tl_left_x: int = 0
        self.ar: int = 0
        self.ar_x: int = 0
        self.pc: int = 0
        self.pc_x: int = 0
        self.cy: int = 0
        self.cy_x: int = 0
        self.intr: int = 0
        self.intr_x: int = 0
        self.ram.clear()
        self._clear_live_ram_access()

    def _clear_live_ram_access(self) -> None:
        self._live_ram_state: _RamOutput = _RAM_SETTLED
        self._live_ram_read_addr: tuple[int, int] | None = None
        self._live_ram_pending_remaining_ns: float | None = None
        self._live_ram_pending_target: _RamRead | None = None

    def _reset_volatile_state(self) -> None:
        self._clear_b_volatile()
        self._clear_c_volatile()
        self._ext_gate_state: dict[str, str] = {}
        self.running: bool = False
        self.cycle_count: int = 0
        self.t1_pulse_id: int = 0
        self.last_t4_bus_value: int | None = None
        self.last_t3_u18_bus_value: int | None = None
        self.last_cycle_record: RecordedCycle | None = None
        self.stop_reason: str = "IDLE"
        self.trace: list[dict[str, Any]] = []

    @property
    def c_board_powered(self) -> bool:
        """C-board receives +5V/GND chained through A <-> B <-> C connectors (Fig 2-1)."""
        return self.b_board_connected and self.c_board_connected

    @property
    def freq_mode(self) -> str:
        """Return 3-speed RC oscillator setting from A_TX1 / A_TX2 (Fig 2-9, p.36)."""
        t1 = self.jumpers["A_TX1"]
        t2 = self.jumpers["A_TX2"]
        if t1 == "horizontal" and t2 == "horizontal":
            return "high"
        if t1 != t2:
            return "med"
        return "low"

    def phase_high(self, pin: int, phase: int = 0) -> bool:
        """A phase is pulsed by U10 or held high by its jumper, even at rest."""
        return pin == phase or (pin != 1 and self.jumpers[f"A_TX{9 - pin}"] == "horizontal")

    def _rest_phases(self, phase: int = 0) -> tuple[int, int, int, int]:
        return (
            int(self.phase_high(1, phase)),
            int(self.phase_high(2, phase)),
            int(self.phase_high(3, phase)),
            int(self.phase_high(4, phase)),
        )

    def is_valid_source(self, source: str) -> bool:
        if source in _PATCH_SOURCES_SET:
            return True
        if source.startswith("EXT:") and source[4:] in self.external_gates:
            return True
        return False

    def all_patch_sources(self) -> list[str]:
        return [*PATCH_SOURCES, *(f"EXT:{gid}" for gid in self.external_gates)]

    # ------------------------------------------------------------------
    # Switch / Jumper / Board / Patch / External Breadboard controls
    # ------------------------------------------------------------------

    @property
    def sw_byte(self) -> int:
        val = 0
        for i in range(8):
            val |= (self.switches[f"SW{i}"] & 1) << i
        return val

    def set_sw_byte(self, value: int) -> None:
        value &= 0xFF
        prev_clocks = self._current_rest_clocks()
        for i in range(8):
            self.switches[f"SW{i}"] = (value >> i) & 1
        self._settle_at_rest(prev_clocks)

    def clear_switches(self) -> None:
        prev_clocks = self._current_rest_clocks()
        self.switches = dict.fromkeys(self.switches, 0)
        self._settle_at_rest(prev_clocks)

    def set_switch(self, name: str, value: int) -> None:
        if name == "KDP":
            self.kdp = 1 if value else 0
            return
        if name not in self.switches:
            raise KeyError(f"Unknown switch: {name}")
        prev_clocks = self._current_rest_clocks()
        self.switches[name] = 1 if value else 0
        self._settle_at_rest(prev_clocks)

    def toggle_switch(self, name: str) -> int:
        if name == "KDP":
            self.kdp = 0 if self.kdp else 1
            return self.kdp
        if name not in self.switches:
            raise KeyError(f"Unknown switch: {name}")
        self.set_switch(name, 1 - self.switches[name])
        return self.switches[name]

    def set_jumper(self, name: str, position: str) -> None:
        if name not in JUMPER_OPTIONS:
            raise KeyError(f"Unknown jumper: {name}")
        if position not in JUMPER_OPTIONS[name]:
            raise ValueError(f"Invalid position {position!r} for {name}")
        prev_clocks = self._current_rest_clocks()
        self.jumpers[name] = position
        self._settle_at_rest(prev_clocks)

    def toggle_jumper(self, name: str) -> str:
        if name not in JUMPER_OPTIONS:
            raise KeyError(f"Unknown jumper: {name}")
        opts = JUMPER_OPTIONS[name]
        nxt = opts[(opts.index(self.jumpers[name]) + 1) % len(opts)]
        self.set_jumper(name, nxt)
        return nxt

    def set_b_board_connected(self, connected: bool) -> None:
        connected = bool(connected)
        prev_clocks = self._current_rest_clocks()
        self.b_board_connected = connected
        if not connected:
            # Unplugging A <-> B cuts +5V to both B-board and chained C-board (Fig 2-1).
            self._clear_b_volatile()
            self._clear_c_volatile()
        self._settle_at_rest(prev_clocks)

    def set_c_board_connected(self, connected: bool) -> None:
        connected = bool(connected)
        prev_clocks = self._current_rest_clocks()
        self.c_board_connected = connected
        if not connected:
            self._clear_c_volatile()
        self._settle_at_rest(prev_clocks)

    def set_patch(self, pin: str, source: str | None) -> None:
        if pin not in PATCH_JUMPERS or (source is not None and not self.is_valid_source(source)):
            raise ValueError("Unknown patch input or signal")
        prev_clocks = self._current_rest_clocks()
        if source is None:
            self.patch_wires.pop(pin, None)
        else:
            self.patch_wires[pin] = source
        self._settle_at_rest(prev_clocks)

    def set_external_input(self, name: str, value: int) -> None:
        if name not in self.external_inputs:
            raise ValueError(f"Unknown external input: {name!r}")
        prev_clocks = self._current_rest_clocks()
        self.external_inputs[name] = 1 if value else 0
        self._settle_at_rest(prev_clocks)

    def set_external_gate(self, gate_id: str, op: str, inputs: list[str]) -> None:
        if not isinstance(gate_id, str) or not _EXT_ID_RE.match(gate_id):
            raise ValueError("Gate id must match [A-Za-z0-9_-]{1,16}")
        op_u = str(op).upper()
        if op_u not in VALID_GATE_OPS:
            raise ValueError(f"Unsupported gate op: {op!r}")
        if not isinstance(inputs, list) or not (1 <= len(inputs) <= 8):
            raise ValueError("Gate requires 1..8 input sources")
        for inp in inputs:
            if not isinstance(inp, str):
                raise ValueError("Gate input must be a signal name string")
            if inp == f"EXT:{gate_id}":
                continue  # Allow explicit self-feedback so oscillation detector can exercise it
            if not self.is_valid_source(inp):
                raise ValueError(f"Unknown gate input signal: {inp!r}")
        prev_clocks = self._current_rest_clocks()
        self.external_gates[gate_id] = {"op": op_u, "inputs": list(inputs)}
        self._ext_gate_state.setdefault(gate_id, LOGIC_0)
        self._settle_at_rest(prev_clocks)

    def remove_external_gate(self, gate_id: str) -> None:
        if gate_id not in self.external_gates:
            raise KeyError(f"Unknown external gate: {gate_id!r}")
        prev_clocks = self._current_rest_clocks()
        ref = f"EXT:{gate_id}"
        self.external_gates.pop(gate_id, None)
        self._ext_gate_state.pop(gate_id, None)
        for pin in [p for p, src in self.patch_wires.items() if src == ref]:
            self.patch_wires.pop(pin, None)
        for pid in [p for p, cfg in self.external_bus_ports.items() if cfg["oe_source"] == ref]:
            self.external_bus_ports.pop(pid, None)
        self._settle_at_rest(prev_clocks)

    def set_external_bus_port(
        self, port_id: str, data: int, oe_source: str, *, active_low: bool = True,
    ) -> None:
        if not isinstance(port_id, str) or not _EXT_ID_RE.match(port_id):
            raise ValueError("Bus port id must match [A-Za-z0-9_-]{1,16}")
        if type(active_low) is not bool:
            raise ValueError("active_low must be a boolean")
        if type(data) is not int or not 0 <= data <= 0xFF:
            raise ValueError("Bus port data must be an 8-bit integer (0..255)")
        if not isinstance(oe_source, str) or not self.is_valid_source(oe_source):
            raise ValueError(f"Unknown oe_source signal: {oe_source!r}")
        prev_clocks = self._current_rest_clocks()
        self.external_bus_ports[port_id] = {
            "data": data & 0xFF,
            "oe_source": oe_source,
            "active_low": active_low,
        }
        self._settle_at_rest(prev_clocks)

    def remove_external_bus_port(self, port_id: str) -> None:
        if port_id not in self.external_bus_ports:
            raise KeyError(f"Unknown external bus port: {port_id!r}")
        prev_clocks = self._current_rest_clocks()
        self.external_bus_ports.pop(port_id, None)
        self._settle_at_rest(prev_clocks)

    def press_clr(self) -> None:
        """Press master clear button CLR (C on A-board).

        Per Fig 2-6 / Fig 2-10 / Fig 2-12:
        - Clears C-board uAR (74LS74 /Rd) and MIR (74LS273 /MR).
        - Clears B-board U25A (TCY 74LS74 pin 1 /1CLR -> 1Q=0 -> pin 6 1/Q = CY = 1!).
        - Does NOT clear B-board U25B (INTR /2Rd is wired to /P7, not /CLR).
        - Clears A-board CR flip-flop (stops continuous clock).
        """
        if self.c_board_powered:
            self.uar = 0
            self.uar_x = 0
            self.mir_word = 0
            self.mir_x = 0
            self.mir_source_uar = None
            self.last_p_fired = 0
        if self.b_board_connected:
            # TI SN74LS74A: /1CLR=L, /1PRE=H -> 1Q=0, CY = pin 6 (1/Q) = 1!
            self.cy = 1
            self.cy_x = 0
        self.running = False
        self._clear_live_ram_access()
        self.last_t4_bus_value = None
        self.last_t3_u18_bus_value = None
        self.last_cycle_record = None
        self.stop_reason = "CLR"
        snap = self._sample_pins_settled(self._rest_phases(0))
        self._ext_gate_state = snap.external_gate_seed(self._ext_gate_state)
        self._apply_mar_presets_from_snap(snap)

    def power_reset(self) -> None:
        """Power-cycle the trainer box: clears ONLY volatile electrical state.

        Mechanical settings (switches, KDP, all 32 jumpers, A<->B / B<->C connectors,
        patch wires, external breadboard circuits) and non-volatile 2816 EEPROM persist!
        """
        self._reset_volatile_state()
        snap = self._sample_pins_settled(self._rest_phases(0))
        self._ext_gate_state = snap.external_gate_seed(self._ext_gate_state)
        self._apply_mar_presets_from_snap(snap)
        self._apply_async_intr_clear(snap.ctrl, snap.mir_x)

    def press_k40(self) -> None:
        """Press K40 button on C-board -> clears MAR5..0 and asserts MAR6 /Sd via C_TX1."""
        if not self.c_board_powered:
            return
        self.uar = 0x40 if self.jumpers["C_TX1"] == "vertical" else 0x00
        self.uar_x = 0
        phases = self._rest_phases(0)
        snap = self._sample_at_ram_boundary(phases)
        self._ext_gate_state = snap.external_gate_seed(self._ext_gate_state)
        if self._apply_mar_presets_from_snap(snap):
            self._sample_at_ram_boundary(phases)
        if not self.running:
            self.stop_reason = "K40"

    def press_intr(self) -> None:
        """Toggle/set manual interrupt switch on B-board (suppressed while /P7 asserts /2Rd)."""
        if not self.b_board_connected:
            return
        prev_clocks = self._current_rest_clocks()
        snap = self._sample_pins_settled(self._rest_phases(0))
        if self._p7_clear_active(snap.ctrl, snap.mir_x):
            self.intr = 0
            self.intr_x = 0
        else:
            self.intr = 0 if self.intr else 1
            self.intr_x = 0
        self._settle_at_rest(prev_clocks)

    def press_kqd(self) -> dict[str, Any]:
        """Press start/step button KQD (K on A-board)."""
        self.running = True
        return self.step_cycle()

    # ------------------------------------------------------------------
    # Board Control Resolution & 4-Value Combinational Fixed-Point Solver
    # ------------------------------------------------------------------

    def _p7_clear_active(self, ctrl: ActiveControls, mir_x: int = 0) -> bool:
        """Backplane A15 (/P7) directly drives B-board U25B (INTR) async clear /2Rd."""
        return self.c_board_powered and not (mir_x & 0xF00) and ctrl.p_field == 7

    def _apply_async_intr_clear(
        self, ctrl: ActiveControls, mir_x: int = 0, events: list[str] | None = None,
    ) -> bool:
        if self.b_board_connected and self._p7_clear_active(ctrl, mir_x) and (self.intr or self.intr_x):
            self.intr = 0
            self.intr_x = 0
            if events is not None:
                events.append("INTR <= 00H")
            return True
        return False

    def _a_board_controls(self) -> ActiveControls:
        sw = self.switches
        l654 = (sw["L6"] << 2) | (sw["L5"] << 1) | sw["L4"]
        l32 = (sw["L3"] << 1) | sw["L2"]
        l10 = (sw["L1"] << 1) | sw["L0"]
        return ActiveControls(
            source="A_BOARD",
            s3=sw["S3"], s2=sw["S2"], s1=sw["S1"], s0=sw["S0"],
            m=sw["M"], cs=sw["CS"], we=sw["WE"], cn=sw["CN"],
            ldar=sw["LDAR"], ldpc=sw["LDPC"], ld1=sw["LD1"],
            ldr3=sw["LDR3"], ld3=sw["LD3"], ldcy=sw["LDCY"],
            ys1=sw["YS1"], ys0=sw["YS0"],
            sw_bus=1 if l654 == 1 else 0,
            alu_bus=1 if l654 == 2 else 0,
            pc_bus=1 if l654 == 3 else 0,
            r0_bus=1 if l654 == 4 else 0,
            r1_bus=1 if l654 == 5 else 0,
            r2_bus=1 if l654 == 6 else 0,
            ldr0=1 if l32 == 1 else 0,
            ldr1=1 if l32 == 2 else 0,
            ldr2=1 if l32 == 3 else 0,
            lddr1=1 if l10 == 1 else 0,
            lddr2=1 if l10 == 2 else 0,
            ldir=1 if l10 == 3 else 0,
        )

    def _c_board_controls(self) -> ActiveControls:
        mir = decode_microinstruction(self.mir_word)
        rs_sel = (self.ir >> 2) & 0x3
        rd_sel = self.ir & 0x3

        rs_bus = 1 if mir.b == 4 else 0
        rd_bus = 1 if mir.b == 5 else 0

        r0_bus = 1 if ((rs_bus and rs_sel == 0) or (rd_bus and rd_sel == 0)) else 0
        r1_bus = 1 if ((rs_bus and rs_sel == 1) or (rd_bus and rd_sel == 1)) else 0
        r2_bus = 1 if ((mir.b == 2) or (rs_bus and rs_sel == 2) or (rd_bus and rd_sel == 2)) else 0

        ldr0 = 1 if (mir.ldri and rd_sel == 0) else 0
        ldr1 = 1 if ((mir.ldri and rd_sel == 1) or mir.ldr1_force) else 0
        ldr2 = 1 if (mir.ldri and rd_sel == 2) else 0
        ldr3 = 1 if ((mir.ldri and rd_sel == 3) or mir.ldr3_force) else 0

        x_sigs: set[str] = set()
        if self.mir_x:
            x_sigs.update(ACTIVE_HIGH_CONTROL_PINS)
            x_sigs.update(("/SW-BUS", "/ALU-BUS", "/PC-BUS", "/R0-BUS", "/R1-BUS", "/R2-BUS"))
            if self.mir_x & 0xF00 and self.jumpers["A_TX"] == "horizontal":
                x_sigs.add("/F0-BUS")
        elif self.ir_x:
            if rs_bus and (self.ir_x & 0x0C):
                x_sigs.update(("/R0-BUS", "/R1-BUS", "/R2-BUS"))
            if rd_bus and (self.ir_x & 0x03):
                x_sigs.update(("/R0-BUS", "/R1-BUS", "/R2-BUS"))
            if mir.ldri and (self.ir_x & 0x03):
                x_sigs.update(("LDR0", "LDR1", "LDR2", "LDR3"))

        return ActiveControls(
            source="C_BOARD",
            s3=(mir.s >> 3) & 1, s2=(mir.s >> 2) & 1,
            s1=(mir.s >> 1) & 1, s0=(mir.s >> 0) & 1,
            m=mir.m, cs=mir.cs, we=mir.we, cn=mir.cn,
            ldar=mir.ldar, ldpc=mir.ldpc, ld1=mir.ld1,
            ldr3=ldr3, ld3=mir.ld3, ldcy=mir.ldcy,
            ys1=(mir.ys >> 1) & 1, ys0=(mir.ys >> 0) & 1,
            sw_bus=1 if mir.b == 1 else 0,
            alu_bus=1 if mir.b == 3 else 0,
            pc_bus=1 if mir.b == 6 else 0,
            r0_bus=r0_bus, r1_bus=r1_bus, r2_bus=r2_bus,
            ldr0=ldr0, ldr1=ldr1, ldr2=ldr2,
            lddr1=1 if mir.a == 1 else 0,
            lddr2=1 if mir.a == 2 else 0,
            ldir=1 if mir.a == 3 else 0,
            dz=mir.dz, tj=mir.tj, p_field=mir.p,
            f0_bus=int(mir.p == 7 and self.jumpers["A_TX"] == "horizontal"),
            x_signals=frozenset(x_sigs),
        )

    def _resolve_board_controls(self) -> ActiveControls:
        """Resolve tri-state A-board buffers (A_TX8) and powered C-board outputs."""
        a_enabled = self.jumpers["A_TX8"] == "vertical"
        c_powered = self.c_board_powered
        if a_enabled and not c_powered:
            return self._a_board_controls()
        if not a_enabled and c_powered:
            return self._c_board_controls()
        if not a_enabled and not c_powered:
            return ActiveControls(source="NONE")

        a = self._a_board_controls()
        c = self._c_board_controls()
        merged = ActiveControls(
            source="A+C",
            dz=c.dz, tj=c.tj, p_field=c.p_field, f0_bus=c.f0_bus,
            a_c_conflict=True,
        )
        conflicts: list[str] = []
        for fname, label in _SHARED_ACTIVE_HIGH_FIELDS:
            av = getattr(a, fname)
            cv = getattr(c, fname)
            setattr(merged, fname, av & cv)
            if av != cv:
                conflicts.append(label)
        for fname, label in _SHARED_ACTIVE_LOW_FIELDS:
            av = getattr(a, fname)
            cv = getattr(c, fname)
            setattr(merged, fname, av | cv)
            if av != cv:
                conflicts.append(label)
        merged.contention_signals = tuple(conflicts)
        merged.control_contention = bool(conflicts)
        merged.x_signals = c.x_signals
        return merged

    def _ram_select_4val(self, ctrl: ActiveControls) -> str:
        if not self.b_board_connected or self.jumpers["B_TX10"] != "left":
            return LOGIC_0
        return self._ctrl_bit_4val(ctrl, "cs", "CS")

    def _ram_selected(self, ctrl: ActiveControls) -> bool:
        return self._ram_select_4val(ctrl) == LOGIC_1

    def _ram_write_level(self, ctrl: ActiveControls, t3_high: bool) -> str:
        return self._ctrl_bit_4val(ctrl, "we", "WE") if t3_high else LOGIC_0

    def _ram_read_possible(self, select_level: str, write_level: str) -> bool:
        if select_level == LOGIC_0 or write_level == LOGIC_1:
            return False
        if select_level == write_level == LOGIC_X:
            source = self.patch_wires.get("CS")
            if source is not None and source == self.patch_wires.get("WE"):
                board = self._resolve_board_controls()
                if not (board.cs or board.we or board.x_signals.intersection(("CS", "WE"))):
                    # A shared wire cannot assert CS while deasserting WE.
                    return False
        return True

    def _compute_alu_from_ctrl(self, ctrl: ActiveControls, t4_high: bool) -> ALUResult:
        if not self.b_board_connected:
            return ALUResult(f=0, cn4_bar=1, cn8_bar=1, carry_out=0, desc="B板未连接",
                             f_x=0, cn4_bar_x=0, cn8_bar_x=0, carry_out_x=0)
        source = self.jumpers["B_TX2"]
        cn_x = 0
        if source == "horizontal":
            cn_in = ctrl.cn
            cn_x = 1 if "CN" in ctrl.x_signals else 0
        elif source == "vertical":
            cn_in = int(t4_high)
        else:
            cn_in = 0
        return alu_8bit_4val(
            self.dr1, self.dr2, ctrl.s_val, ctrl.m, cn_in,
            a_x=self.dr1_x, b_x=self.dr2_x,
            s_x=ctrl.s_x_mask, m_x=1 if "M" in ctrl.x_signals else 0, cn_x=cn_x,
        )

    def _compute_bus_from_ctrl(
        self,
        ctrl: ActiveControls,
        phases: tuple[int, int, int, int],
        alu_res: ALUResult,
        *,
        ram_out: _RamOutput | None = None,
        sw_t4_gated: bool | None = None,
        u18_t3_gated: bool | None = None,
        ram_we_lvl: str | None = None,
        ext_gate_out: dict[str, str] | None = None,
        current_bus: BusState | None = None,
        sample_ram_write: bool = False,
    ) -> BusState:
        if ram_out is None:
            ram_out = self._live_ram_state
        t3_high = bool(phases[2])
        t4_high = bool(phases[3])
        if sw_t4_gated is None:
            sw_t4_gated = t4_high
        if u18_t3_gated is None:
            u18_t3_gated = t3_high
        if ram_we_lvl is None:
            ram_we_lvl = self._ram_write_level(ctrl, t3_high)

        drivers: list[BusDriver] = []
        uncertain_drivers: dict[str, tuple[list[BusDriver], list[BusDriver]]] = {}
        board_ctrl: ActiveControls | None = None

        def add_driver(driver: BusDriver, enabled: str, source: str, active_level: int) -> None:
            if enabled == LOGIC_1:
                drivers.append(driver)
            elif enabled == LOGIC_X:
                uncertain_drivers.setdefault(source, ([], []))[active_level].append(driver)

        def control_source(pin: str, field_name: str) -> str:
            nonlocal board_ctrl
            patch_source = self.patch_wires.get(pin)
            if patch_source is not None:
                if board_ctrl is None:
                    board_ctrl = self._resolve_board_controls()
                # An idle board control leaves the patch as the sole source of the X level.
                if pin not in board_ctrl.x_signals and not getattr(board_ctrl, field_name):
                    return patch_source
            if pin == "/F0-BUS" and patch_source is None:
                return "/P7"
            return pin

        def add_controlled_driver(
            driver: BusDriver, pin: str, field_name: str, active_level: int = 0,
        ) -> None:
            enabled = self._ctrl_bit_4val(ctrl, field_name, pin)
            source = control_source(pin, field_name) if enabled == LOGIC_X else pin
            add_driver(driver, enabled, source, active_level)

        ram_sel_lvl = self._ram_select_4val(ctrl)
        ram_entry: BusDriver | None = None
        cs_source = control_source("CS", "cs") if ram_sel_lvl == LOGIC_X else "CS"
        we_source = control_source("WE", "we") if ram_we_lvl == LOGIC_X else "WE"

        def resolve_bus_at_levels(levels: dict[str, int], *, read_ram: bool = False) -> BusState:
            definite = drivers.copy() if levels or read_ram else drivers
            optional = uncertain_drivers.copy() if levels or read_ram else uncertain_drivers
            for source, level in levels.items():
                gated = optional.pop(source, None)
                if gated is not None:
                    definite.extend(gated[level])
            if read_ram and ram_entry is not None:
                selected = levels.get(cs_source)
                if ram_sel_lvl == LOGIC_1 or selected == 1:
                    definite.append(ram_entry)
                elif selected is None:
                    low, high = optional.get(cs_source, ([], []))
                    optional[cs_source] = (low, [*high, ram_entry])
            value, x_mask, z_mask, conflict_bits = resolve_tri_state_8bit_with_grouped_enables(definite, optional)
            return BusState(
                value=value,
                drivers=[d[0] for d in definite],
                contention=len(definite) > 1 or bool(conflict_bits),
                floating=z_mask == 0xFF,
                x_mask=x_mask,
                z_mask=z_mask,
                conflict_bits=conflict_bits,
            )

        def resolve_bus() -> BusState:
            if sample_ram_write:
                write_levels = {}
                if ram_sel_lvl == LOGIC_X:
                    write_levels[cs_source] = 1
                if ram_we_lvl == LOGIC_X:
                    write_levels[we_source] = 1
                return resolve_bus_at_levels(write_levels)
            if ram_entry is None:
                return resolve_bus_at_levels({})

            read_bus = resolve_bus_at_levels({we_source: 0}, read_ram=True)
            write_bus = resolve_bus_at_levels({we_source: 1})
            value, x_mask = merge_4val(read_bus.value, read_bus.x_mask, write_bus.value, write_bus.x_mask)
            x_mask |= read_bus.z_mask ^ write_bus.z_mask
            z_mask = read_bus.z_mask & write_bus.z_mask
            definite = [name for name in read_bus.drivers if name in write_bus.drivers]
            conflict_bits = read_bus.conflict_bits | write_bus.conflict_bits
            return BusState(value, definite, len(definite) > 1 or bool(conflict_bits), z_mask == 0xFF,
                            x_mask, z_mask, conflict_bits)

        # SW -> BUS on A-board (U3 74LS244, A_TX9 3-position jumper: left, right, vertical)
        tx9 = self.jumpers["A_TX9"]
        if tx9 == "vertical":
            add_controlled_driver(("SW", self.sw_byte, 0), "/SW-OE", "sw_oe_ext")
        elif tx9 == "left" or sw_t4_gated:
            add_controlled_driver(("SW", self.sw_byte, 0), "/SW-BUS", "sw_bus")

        # U9 (F0H -> BUS) is on A-board
        add_controlled_driver(("VEC(F0H)", 0xF0, 0), "/F0-BUS", "f0_bus")

        # B-board tri-state bus drivers (only when B-board is connected & powered!)
        if self.b_board_connected:
            if self.jumpers["B_TX1"] == "vertical":
                add_controlled_driver(("ALU", alu_res.f, alu_res.f_x), "/ALU-BUS", "alu_bus")
            if self.jumpers["B_TX12"] == "vertical":
                add_controlled_driver(("PC", self.pc, self.pc_x), "/PC-BUS", "pc_bus")

            register_output_mode = eval_gate_4val("NAND", [
                self._ctrl_bit_4val(ctrl, "ys1", "YS1"),
                self._ctrl_bit_4val(ctrl, "ys0", "YS0"),
            ])
            for name, value, x_mask in (
                ("R0", self.r0, self.r0_x),
                ("R1", self.r1, self.r1_x),
                ("R2", self.r2, self.r2_x),
            ):
                pin = f"/{name}-BUS"
                field_name = f"{name.lower()}_bus"
                if register_output_mode == LOGIC_1:
                    add_controlled_driver((name, value, x_mask), pin, field_name)
                elif register_output_mode == LOGIC_X:
                    enabled = self._ctrl_bit_4val(ctrl, field_name, pin)
                    if enabled != LOGIC_0:
                        source = "74LS299 output mode" if enabled == LOGIC_1 else f"{pin} and 74LS299 output mode"
                        add_driver((name, value, x_mask), LOGIC_X, source, 1)

            if not sample_ram_write and self._ram_read_possible(ram_sel_lvl, ram_we_lvl):
                if ram_out is _RAM_SETTLED:
                    rv, rx, _ = self.ram.read_bus(self.ar, self.ar_x)
                    ram_entry = ("RAM", rv, rx)
                elif isinstance(ram_out, tuple):
                    ram_entry = ("RAM", ram_out[0], ram_out[1])
                if ram_entry is not None and ram_we_lvl == LOGIC_0:
                    add_controlled_driver(ram_entry, "CS", "cs", 1)
                    ram_entry = None

            ar_entry = ("AR(U18)", self.ar, self.ar_x)
            ar_patch_enable = self._ctrl_bit_4val(ctrl, "ar_bus", "/AR-BUS")
            ar_write_enable = LOGIC_0
            if self.jumpers["B_TX9"] == "right" and u18_t3_gated:
                ar_write_enable = self._ctrl_bit_4val(ctrl, "we", "WE")
            if ar_write_enable == LOGIC_1 or ar_patch_enable == LOGIC_1:
                drivers.append(ar_entry)
            elif ar_write_enable == LOGIC_X and ar_patch_enable == LOGIC_X:
                if control_source("WE", "we") == control_source("/AR-BUS", "ar_bus"):
                    drivers.append(ar_entry)
                else:
                    add_driver(ar_entry, LOGIC_X, "U18 output enable", 1)
            elif ar_write_enable == LOGIC_X:
                add_controlled_driver(ar_entry, "WE", "we", 1)
            else:
                add_controlled_driver(ar_entry, "/AR-BUS", "ar_bus")

        if self.external_bus_ports:
            bus_for_oe = current_bus if current_bus is not None else resolve_bus()
            probe_snap = self._make_pin_sample(
                phases, ctrl, alu_res, bus_for_oe, ext_gate_out or {},
            )
            for pid, cfg in self.external_bus_ports.items():
                source = cfg["oe_source"]
                active_level = int(not cfg["active_low"])
                oe_level = read_signal_4val(source, probe_snap)
                if oe_level == LOGIC_X:
                    add_driver((f"EXT({pid})", cfg["data"], 0), LOGIC_X, source, active_level)
                elif oe_level == str(active_level):
                    drivers.append((f"EXT({pid})", cfg["data"], 0))

        return resolve_bus()

    def _compute_ms_bar_states(
        self, ctrl: ActiveControls, t4_high: bool,
    ) -> tuple[str, str, str, str]:
        """Compute active-low /MS0../MS3 outputs of C-board branch logic (Fig 2-12)."""
        if not self.c_board_powered:
            return (LOGIC_Z, LOGIC_Z, LOGIC_Z, LOGIC_Z)
        if not t4_high:
            return (LOGIC_1, LOGIC_1, LOGIC_1, LOGIC_1)
        if self.mir_x & 0xF00:
            return (LOGIC_X, LOGIC_X, LOGIC_X, LOGIC_X)
        p = ctrl.p_field
        # 4-value branch bit evaluation for P(1)..P(6)
        if p == 1:
            bits = [bit_state(self.ir, self.ir_x, 0, b) for b in (4, 5, 6, 7)]
        elif p == 2:
            bits = [bit_state(self.ir, self.ir_x, 0, 2), bit_state(self.ir, self.ir_x, 0, 3), LOGIC_0, LOGIC_0]
        elif p == 3:
            cy_s = bit_state(self.cy, self.cy_x, 0, 0) if self.b_board_connected else LOGIC_Z
            cy_s = LOGIC_0 if cy_s == LOGIC_Z else cy_s
            bits = [LOGIC_0, LOGIC_0, LOGIC_0, cy_s]
        elif p == 4:
            bits = [bit_state(self.ir, self.ir_x, 0, 0), bit_state(self.ir, self.ir_x, 0, 1), LOGIC_0, LOGIC_0]
        elif p == 5:
            r1l = bit_state(self.r1, self.r1_x, 0, 0) if self.b_board_connected else LOGIC_0
            bits = [LOGIC_0, r1l, LOGIC_0, LOGIC_0]
        elif p == 6:
            if not self.b_board_connected:
                flag = LOGIC_0
            elif self.jumpers["B_TX15"] == "vertical":
                flag = bit_state(self.intr, self.intr_x, 0, 0)
            else:
                flag = LOGIC_0 if (self.r3 | self.r3_x) != 0xFF else (LOGIC_X if self.r3_x else LOGIC_1)
            bits = [LOGIC_0, LOGIC_0, flag, LOGIC_0]
        else:
            bits = [LOGIC_0, LOGIC_0, LOGIC_0, LOGIC_0]
        return tuple(invert_4val(b) for b in bits)  # type: ignore[return-value]

    def _compute_serial_inputs(self, snap: PinSample) -> tuple[str, str, str, str, str, str]:
        if not self.b_board_connected:
            return (LOGIC_Z, LOGIC_Z, LOGIC_Z, LOGIC_Z, LOGIC_Z, LOGIC_Z)
        out: list[str] = []
        regs = ((self.r0, self.r0_x), (self.r1, self.r1_x), (self.r2, self.r2_x))
        for i, (rval, rx) in enumerate(regs):
            for end in ("SR", "SL"):
                pin = f"R{i}-{end}"
                if self.jumpers[PATCH_JUMPERS[pin]] == "vertical":
                    out.append(bit_state(rval, rx, 0, 7) if end == "SR" else LOGIC_0)
                else:
                    src = self.patch_wires.get(pin)
                    out.append(read_signal_4val(src, snap) if src is not None else LOGIC_Z)
        return tuple(out)  # type: ignore[return-value]

    def _make_pin_sample(
        self,
        phases: tuple[int, int, int, int],
        ctrl: ActiveControls,
        alu: ALUResult,
        bus: BusState,
        ext_gate_out: dict[str, str],
    ) -> PinSample:
        ms_bar = self._compute_ms_bar_states(ctrl, bool(phases[3]))
        snap = PinSample(
            phases=phases, sw_byte=self.sw_byte, alu=alu, bus=bus, ctrl=ctrl,
            ar=self.ar, ar_x=self.ar_x, pc=self.pc, pc_x=self.pc_x,
            dr1=self.dr1, dr1_x=self.dr1_x, dr2=self.dr2, dr2_x=self.dr2_x,
            r0=self.r0, r0_x=self.r0_x, r1=self.r1, r1_x=self.r1_x,
            r2=self.r2, r2_x=self.r2_x, r3=self.r3, r3_x=self.r3_x,
            tl=self.tl, tl_x=self.tl_x, tl_left=self.tl_left, tl_left_x=self.tl_left_x,
            cy=self.cy, cy_x=self.cy_x, intr=self.intr, intr_x=self.intr_x,
            ir=self.ir, ir_x=self.ir_x, uar=self.uar, uar_x=self.uar_x, mir_x=self.mir_x,
            b_board_connected=self.b_board_connected,
            c_board_powered=self.c_board_powered,
            r_serial_in=(LOGIC_Z, LOGIC_Z, LOGIC_Z, LOGIC_Z, LOGIC_Z, LOGIC_Z),
            ms_bar_states=ms_bar,
            ext_inputs=dict(self.external_inputs),
            ext_gate_out=dict(ext_gate_out),
        )
        snap.r_serial_in = self._compute_serial_inputs(snap)
        return snap

    def _order_external_gates(self) -> tuple[list[str], list[str]]:
        """Partition external gates into topologically ordered acyclic gates and cyclic gates."""
        gids = list(self.external_gates.keys())
        if not gids:
            return [], []
        gid_set = set(gids)
        indeg: dict[str, int] = {g: 0 for g in gids}
        dependents: dict[str, list[str]] = {g: [] for g in gids}
        for gid, gcfg in self.external_gates.items():
            seen_deps: set[str] = set()
            for src in gcfg["inputs"]:
                if src.startswith("EXT:"):
                    dep = src[4:]
                    if dep in gid_set and dep not in seen_deps:
                        seen_deps.add(dep)
                        indeg[gid] += 1
                        dependents[dep].append(gid)
        ready = [g for g in gids if indeg[g] == 0]
        acyclic: list[str] = []
        head = 0
        while head < len(ready):
            g = ready[head]
            head += 1
            acyclic.append(g)
            for nxt in dependents[g]:
                indeg[nxt] -= 1
                if indeg[nxt] == 0:
                    ready.append(nxt)
        acyclic_set = set(acyclic)
        cyclic = [g for g in gids if g not in acyclic_set]
        return acyclic, cyclic

    def _solve_combinational(
        self,
        phases: tuple[int, int, int, int],
        *,
        alu_fixed: ALUResult | None = None,
        bus_fixed: BusState | None = None,
        ram_out: _RamOutput | None = None,
        sw_t4_gated: bool | None = None,
        u18_t3_gated: bool | None = None,
        ram_we_lvl: str | None = None,
        seed_ext_state: dict[str, str] | None = None,
        sample_ram_write: bool = False,
    ) -> PinSample:
        """Propagate patch wires, external gates (acyclic topological + state-preserving cyclic), and bus ports."""
        board_ctrl = self._resolve_board_controls()
        has_ctrl_patches = any(
            (p in self.patch_wires) for p in (*ACTIVE_HIGH_CONTROL_PINS, *ACTIVE_LOW_BUS_CONTROL_PINS)
        )
        if not has_ctrl_patches and not self.external_gates and not self.external_bus_ports:
            alu = alu_fixed if alu_fixed is not None else self._compute_alu_from_ctrl(board_ctrl, bool(phases[3]))
            bus = bus_fixed if bus_fixed is not None else self._compute_bus_from_ctrl(
                board_ctrl, phases, alu,
                ram_out=ram_out, sw_t4_gated=sw_t4_gated,
                u18_t3_gated=u18_t3_gated, ram_we_lvl=ram_we_lvl, sample_ram_write=sample_ram_write,
            )
            return self._make_pin_sample(phases, board_ctrl, alu, bus, {})

        patched_high = [p for p in ACTIVE_HIGH_CONTROL_PINS if p in self.patch_wires]
        patched_low = [p for p in ACTIVE_LOW_BUS_CONTROL_PINS if p in self.patch_wires]
        acyclic_gates, cyclic_gates = self._order_external_gates()

        ctrl = ActiveControls(**board_ctrl.__dict__)
        base_ext = seed_ext_state if seed_ext_state is not None else self._ext_gate_state
        ext_gate_out: dict[str, str] = {gid: base_ext.get(gid, LOGIC_0) for gid in self.external_gates}
        prev_bus: BusState | None = bus_fixed
        prev_sig = None
        seen_sigs: dict[Any, int] = {}
        ext_history: list[dict[str, str]] = []
        unstable_ext_gates: frozenset[str] = frozenset()
        oscillating = False

        max_iters = max(
            32,
            2 * (len(self.external_gates) + len(patched_high) + len(patched_low) + len(self.external_bus_ports)) + 16,
        )

        for _ in range(max_iters):
            alu = alu_fixed if alu_fixed is not None else self._compute_alu_from_ctrl(ctrl, bool(phases[3]))
            bus = bus_fixed if bus_fixed is not None else self._compute_bus_from_ctrl(
                ctrl, phases, alu,
                ram_out=ram_out, sw_t4_gated=sw_t4_gated,
                u18_t3_gated=u18_t3_gated, ram_we_lvl=ram_we_lvl,
                ext_gate_out=ext_gate_out, current_bus=prev_bus, sample_ram_write=sample_ram_write,
            )
            snap = self._make_pin_sample(phases, ctrl, alu, bus, ext_gate_out)

            # Evaluate acyclic external gates in topological order (any depth settles in 1 pass!)
            next_ext: dict[str, str] = dict(ext_gate_out)
            snap.ext_gate_out = next_ext
            for gid in acyclic_gates:
                gcfg = self.external_gates[gid]
                in_vals = [read_signal_4val(src, snap) for src in gcfg["inputs"]]
                next_ext[gid] = eval_gate_4val(gcfg["op"], in_vals)

            # Evaluate cyclic external gates synchronously from pre-pass state so feedback loops oscillate cleanly
            if cyclic_gates:
                pre_cycle_ext = dict(next_ext)
                snap.ext_gate_out = pre_cycle_ext
                for gid in cyclic_gates:
                    gcfg = self.external_gates[gid]
                    in_vals = [read_signal_4val(src, snap) for src in gcfg["inputs"]]
                    next_ext[gid] = eval_gate_4val(gcfg["op"], in_vals)
                snap.ext_gate_out = next_ext

            # Apply control-hole patches onto a clean board_ctrl baseline
            next_ctrl = ActiveControls(**board_ctrl.__dict__)
            next_x = set(board_ctrl.x_signals)
            for pin in patched_high:
                lvl = read_signal_4val(self.patch_wires[pin], snap)
                if lvl == LOGIC_1:
                    fname = pin.lower()
                    setattr(next_ctrl, fname, getattr(next_ctrl, fname) | 1)
                elif lvl == LOGIC_X:
                    next_x.add(pin)
            for pin in patched_low:
                lvl = read_signal_4val(self.patch_wires[pin], snap)
                if lvl == LOGIC_0:
                    fname = _ACTIVE_LOW_BUS_FIELD_MAP[pin]
                    setattr(next_ctrl, fname, getattr(next_ctrl, fname) | 1)
                elif lvl == LOGIC_X:
                    next_x.add(pin)
            next_ctrl.x_signals = frozenset(next_x)

            sig = (
                tuple(next_ctrl.__dict__.values()),
                tuple(sorted(next_ext.items())),
                alu.f, alu.f_x, alu.cn8_bar, alu.cn8_bar_x,
                bus.value, bus.x_mask, bus.z_mask, tuple(bus.drivers),
            )
            ctrl = next_ctrl
            ext_gate_out = next_ext
            prev_bus = bus
            if sig == prev_sig:
                break
            if sig in seen_sigs:
                oscillating = True
                # Only gate outputs that vary during the repeating cycle fail to settle.
                unstable_ext_gates = frozenset(
                    gid for outputs in ext_history[seen_sigs[sig]:]
                    for gid, value in ext_gate_out.items() if outputs[gid] != value
                )
                break
            seen_sigs[sig] = len(ext_history)
            ext_history.append(ext_gate_out)
            prev_sig = sig
        else:
            oscillating = True
            unstable_ext_gates = frozenset(ext_gate_out)

        alu = alu_fixed if alu_fixed is not None else self._compute_alu_from_ctrl(ctrl, bool(phases[3]))
        bus = bus_fixed if bus_fixed is not None else self._compute_bus_from_ctrl(
            ctrl, phases, alu,
            ram_out=ram_out, sw_t4_gated=sw_t4_gated,
            u18_t3_gated=u18_t3_gated, ram_we_lvl=ram_we_lvl,
            ext_gate_out=ext_gate_out, current_bus=prev_bus, sample_ram_write=sample_ram_write,
        )
        if oscillating:
            ctrl.patch_oscillation = True
        snap = self._make_pin_sample(phases, ctrl, alu, bus, ext_gate_out)
        snap.unstable_ext_gates = unstable_ext_gates
        return snap

    def _sample_pins_settled(self, phases: tuple[int, int, int, int]) -> PinSample:
        return self._solve_combinational(phases)

    def get_active_controls(self, phase: int = 0) -> ActiveControls:
        """Return converged backplane controls (including chained patches & external gates)."""
        return self._solve_combinational(self._rest_phases(phase)).ctrl

    def compute_alu(self, ctrl: ActiveControls | None = None, *, in_t4_pulse: bool = False) -> ALUResult:
        phases = self._rest_phases(4 if in_t4_pulse else 0)
        if ctrl is None:
            return self._solve_combinational(phases).alu
        return self._compute_alu_from_ctrl(ctrl, bool(phases[3]))

    def compute_bus(
        self,
        ctrl: ActiveControls | None = None,
        *,
        in_t3_pulse: bool = False,
        in_t4_pulse: bool = False,
        alu_res: ALUResult | None = None,
    ) -> BusState:
        """Evaluate the 8-bit shared data bus (BUS7..BUS0) in 4-value logic."""
        phase = 4 if in_t4_pulse else (3 if in_t3_pulse else 0)
        phases = self._rest_phases(phase)
        if ctrl is None and alu_res is None:
            return self._solve_combinational(phases).bus
        if ctrl is None:
            ctrl = self._solve_combinational(phases).ctrl
        if alu_res is None:
            alu_res = self._compute_alu_from_ctrl(ctrl, bool(phases[3]))
        return self._compute_bus_from_ctrl(ctrl, phases, alu_res)

    # ------------------------------------------------------------------
    # Clocks, Latching, MAR Presets, Rest-Time Settling & Causal Cycle
    # ------------------------------------------------------------------

    @staticmethod
    def _ctrl_bit_4val(ctrl: ActiveControls, field_name: str, pin_name: str) -> str:
        # Must match read_signal_4val(): unknown X on a control pin takes precedence so probes
        # and downstream clock/RAM consumers always agree on the exact same resolved pin level!
        if pin_name in ctrl.x_signals:
            return LOGIC_X
        return LOGIC_1 if getattr(ctrl, field_name) else LOGIC_0

    @staticmethod
    def _classify_clock_edges(
        prev_clks: dict[str, str], next_clks: dict[str, str], names: tuple[str, ...] | set[str],
    ) -> tuple[set[str], set[str]]:
        """Classify clock transitions into (definite_rising, uncertain_rising)."""
        definite: set[str] = set()
        uncertain: set[str] = set()
        for name in names:
            prev = prev_clks.get(name, LOGIC_0)
            cur = next_clks.get(name, LOGIC_0)
            if prev == LOGIC_0 and cur == LOGIC_1:
                definite.add(name)
            elif (prev == LOGIC_0 and cur == LOGIC_X) or (prev == LOGIC_X and cur == LOGIC_1):
                uncertain.add(name)
        return definite, uncertain

    def _clock_levels(
        self, ctrl: ActiveControls, phases: tuple[int, int, int, int],
    ) -> tuple[dict[str, str], dict[str, str]]:
        """Return (direct_clocks, gated_clocks) as 4-value ('0'/'1'/'X') clock levels."""
        t2_lvl = LOGIC_1 if phases[1] else LOGIC_0
        t3_lvl = LOGIC_1 if phases[2] else LOGIC_0
        t4_lvl = LOGIC_1 if phases[3] else LOGIC_0
        direct: dict[str, str] = {}
        gated: dict[str, str] = {}
        if self.c_board_powered:
            direct["MIR"] = t2_lvl
            direct["MAR"] = t3_lvl
            # Modeled on T3·LDIR so 56H/40H settle IR before T4 evaluates P(1);
            # exact C-board U34 pin-11 routing awaits physical PCB trace verification.
            gated["IR"] = eval_gate_4val("AND", [t3_lvl, self._ctrl_bit_4val(ctrl, "ldir", "LDIR")])
        if self.b_board_connected:
            ar_t_lvl = t3_lvl if self.jumpers["B_TX14"] == "left" else t4_lvl
            gated["AR"] = eval_gate_4val("AND", [ar_t_lvl, self._ctrl_bit_4val(ctrl, "ldar", "LDAR")])
            for name, fname, pin in (
                ("DR1", "lddr1", "LDDR1"), ("DR2", "lddr2", "LDDR2"),
                ("R0", "ldr0", "LDR0"), ("R1", "ldr1", "LDR1"), ("R2", "ldr2", "LDR2"),
                ("R3", "ldr3", "LDR3"), ("PC", "ldpc", "LDPC"), ("CY", "ldcy", "LDCY"),
            ):
                gated[name] = eval_gate_4val("AND", [t4_lvl, self._ctrl_bit_4val(ctrl, fname, pin)])
        return direct, gated

    def _current_rest_clocks(self) -> dict[str, str]:
        phases = self._rest_phases(0)
        ctrl = self._solve_combinational(phases).ctrl
        direct, gated = self._clock_levels(ctrl, phases)
        merged = dict(direct)
        merged.update(gated)
        return merged

    def _mar_preset_levels(self, snap: PinSample) -> list[str]:
        """Return 7 active-low /Sd input levels for MAR0..MAR6."""
        if not self.c_board_powered:
            return [LOGIC_1] * 7
        levels: list[str] = []
        for bit, pin in enumerate(MAR_INPUTS):
            if self.jumpers[f"C_TX{7 - bit}"] == "horizontal":
                src = self.patch_wires.get(pin)
                lvl = read_signal_4val(src, snap) if src is not None else LOGIC_Z
                # Open TTL /Sd floats high (inactive)
                levels.append(LOGIC_1 if lvl == LOGIC_Z else lvl)
            elif bit < 4:
                levels.append(snap.ms_bar_states[bit])
            else:
                levels.append(LOGIC_1)  # Onboard +5V pull-up R2/R3/R4
        return levels

    def _apply_mar_presets_from_snap(self, snap: PinSample) -> bool:
        if not self.c_board_powered:
            return False
        changed = False
        for bit, lvl in enumerate(self._mar_preset_levels(snap)):
            mask = 1 << bit
            if lvl == LOGIC_0:
                if not (self.uar & mask) or (self.uar_x & mask):
                    self.uar |= mask
                    self.uar_x &= ~mask
                    changed = True
            elif lvl == LOGIC_X:
                if not (self.uar_x & mask):
                    self.uar_x |= mask
                    self.uar &= ~mask
                    changed = True
        return changed

    def _sample_latch_updates(
        self,
        rising: set[str],
        snap: PinSample,
        *,
        uncertain_rising: set[str] | frozenset[str] = frozenset(),
        record_ram_read: bool = False,
    ) -> dict[str, tuple[int, int] | tuple[int, int, int | None]]:
        """Sample pre-edge D inputs at the exact clock edge (4-value accurate, preserving X clocks)."""
        updates: dict[str, Any] = {}
        bus = snap.bus
        # Latching Z (floating bus) or X (contention) produces unknown X bits in flip-flops!
        bus_x = (bus.x_mask | bus.z_mask) & 0xFF
        bus_v = bus.value & (~bus_x) & 0xFF
        ctrl = snap.ctrl
        active_clks = rising | set(uncertain_rising)

        bus_consumers = ("DR1", "DR2", "IR", "R0", "R1", "R2", "R3", "AR", "PC")
        if record_ram_read and "RAM" in bus.drivers and any(name in active_clks for name in bus_consumers):
            if isinstance(self._live_ram_state, tuple):
                addr = self._live_ram_state[2]
            else:
                addr = None if self.ar_x else self.ar & 0xFF
            if addr is not None:
                self.ram.last_read_addr = addr

        if "MIR" in active_clks and self.c_board_powered:
            if self.uar_x:
                updates["mir"] = (0, 0xFFFFFFFF, None)
            else:
                addr = self.uar & 0x7F
                updates["mir"] = (self.cm[addr], 0, addr)

        if "MAR" in active_clks and self.c_board_powered:
            mx = self.mir_x & 0x7F
            updates["uar"] = ((self.mir_word & 0x7F) & (~mx), mx)

        for name in ("DR1", "DR2", "IR"):
            if name in active_clks:
                updates[name.lower()] = (bus_v, bus_x)

        for idx, name in enumerate(("R0", "R1", "R2")):
            if name in active_clks:
                rval = getattr(self, name.lower())
                rx = getattr(self, f"{name.lower()}_x")
                updates[name.lower()] = self._shift_74ls299_4val(idx, rval, rx, ctrl, snap, bus_v, bus_x)

        if "R0" in active_clks:
            r0l_x = self.r0_x & 1
            updates["tl"] = (0 if r0l_x else (self.r0 & 1), r0l_x)

        if "R1" in active_clks:
            # Fig 2-6: U7 pin 11 (2CK) hardwired to R1's clock; B_TX13 selects pin 12 (2D).
            if self.jumpers["B_TX13"] == "vertical":
                r1h_x = (self.r1_x >> 7) & 1
                updates["tl_left"] = (0 if r1h_x else ((self.r1 >> 7) & 1), r1h_x)
            else:
                src = self.patch_wires.get("TL-L-D")
                if src is None:
                    updates["tl_left"] = (1, 0)  # Open TTL 2D floats HIGH (1)
                else:
                    lvl = read_signal_4val(src, snap)
                    if lvl == LOGIC_Z:
                        updates["tl_left"] = (1, 0)  # Unpowered/released line -> TTL open input HIGH
                    elif lvl == LOGIC_X:
                        updates["tl_left"] = (0, 1)
                    else:
                        updates["tl_left"] = (1 if lvl == LOGIC_1 else 0, 0)

        if "R3" in active_clks:
            ld3_lvl = self._ctrl_bit_4val(ctrl, "ld3", "LD3")
            if ld3_lvl == LOGIC_1:
                updates["r3"] = self._inc_8bit_4val(self.r3, self.r3_x)
            elif ld3_lvl == LOGIC_0:
                updates["r3"] = (bus_v, bus_x)
            else:
                inc_v, inc_x = self._inc_8bit_4val(self.r3, self.r3_x)
                updates["r3"] = merge_4val(inc_v, inc_x, bus_v, bus_x, 8)

        if "AR" in active_clks:
            if self.jumpers["B_TX11"] == "vertical":
                updates["ar"] = (bus_v, bus_x)
            else:
                updates["ar"] = self._inc_8bit_4val(self.ar, self.ar_x)

        if "PC" in active_clks:
            ld1_lvl = self._ctrl_bit_4val(ctrl, "ld1", "LD1")
            if ld1_lvl == LOGIC_1:
                updates["pc"] = (bus_v, bus_x)
            elif ld1_lvl == LOGIC_0:
                updates["pc"] = self._inc_8bit_4val(self.pc, self.pc_x)
            else:
                inc_v, inc_x = self._inc_8bit_4val(self.pc, self.pc_x)
                updates["pc"] = merge_4val(inc_v, inc_x, bus_v, bus_x, 8)

        if "CY" in active_clks:
            # U25A (74LS74): 1D = Cn+8_bar, output CY = pin 6 (1/Q) = NOT(1D)
            if snap.alu.cn8_bar_x:
                updates["cy"] = (0, 1)
            else:
                updates["cy"] = (0 if snap.alu.cn8_bar else 1, 0)

        # For any register whose gated clock was X (uncertain rising edge), merge hold vs clocked value!
        if uncertain_rising:
            clk_to_keys: dict[str, tuple[tuple[str, int], ...]] = {
                "DR1": (("dr1", 8),), "DR2": (("dr2", 8),), "IR": (("ir", 8),),
                "R0": (("r0", 8), ("tl", 1)), "R1": (("r1", 8), ("tl_left", 1)), "R2": (("r2", 8),),
                "R3": (("r3", 8),), "AR": (("ar", 8),), "PC": (("pc", 8),), "CY": (("cy", 1),),
            }
            for clk_name in uncertain_rising:
                for key, width in clk_to_keys.get(clk_name, ()):
                    if key in updates:
                        cand_v, cand_x = updates[key]
                        old_v = getattr(self, key)
                        old_x = getattr(self, f"{key}_x")
                        updates[key] = merge_4val(old_v, old_x, cand_v, cand_x, width)

        return updates

    @staticmethod
    def _inc_8bit_4val(val: int, x_mask: int) -> tuple[int, int]:
        if not x_mask:
            return (val + 1) & 0xFF, 0
        # Exact bit-by-bit increment with carry propagation over X bits
        c_set = (1,)
        out_v = 0
        out_x = 0
        for i in range(8):
            b_opts = (0, 1) if ((x_mask >> i) & 1) else ((val >> i) & 1,)
            f_seen = 0
            c_next = 0
            for bi in b_opts:
                for ci in c_set:
                    f_seen |= 1 << (bi ^ ci)
                    c_next |= 1 << (bi & ci)
            if f_seen == 3:
                out_x |= 1 << i
            elif f_seen == 2:
                out_v |= 1 << i
            c_set = tuple(v for v in (0, 1) if c_next & (1 << v))
        return out_v, out_x

    def _shift_74ls299_4val(
        self, idx: int, value: int, x_mask: int, ctrl: ActiveControls,
        snap: PinSample, bus_v: int, bus_x: int,
    ) -> tuple[int, int]:
        ys1_lvl = self._ctrl_bit_4val(ctrl, "ys1", "YS1")
        ys0_lvl = self._ctrl_bit_4val(ctrl, "ys0", "YS0")
        ys1_opts = (0, 1) if ys1_lvl == LOGIC_X else (int(ys1_lvl),)
        ys0_opts = (0, 1) if ys0_lvl == LOGIC_X else (int(ys0_lvl),)

        def _one_mode(mode: int) -> tuple[int, int]:
            if mode == 0:
                return value, x_mask
            if mode == 3:
                return bus_v, bus_x
            right = mode == 1
            ser_lvl = snap.r_serial_in[idx * 2 + (0 if right else 1)]
            # Receiver bias for R0..R2 serial inputs: Z (unpatched or unpowered) biases to 0
            if ser_lvl == LOGIC_X:
                ser_v, ser_x = 0, 1
            elif ser_lvl == LOGIC_1:
                ser_v, ser_x = 1, 0
            else:  # LOGIC_0 or LOGIC_Z
                ser_v, ser_x = 0, 0
            if right:
                return ((ser_v << 7) | (value >> 1)) & 0xFF, ((ser_x << 7) | (x_mask >> 1)) & 0xFF
            return (((value << 1) & 0xFF) | ser_v), (((x_mask << 1) & 0xFF) | ser_x)

        modes = [(y1 << 1) | y0 for y1 in ys1_opts for y0 in ys0_opts]
        res_v, res_x = _one_mode(modes[0])
        for m in modes[1:]:
            mv, mx = _one_mode(m)
            res_v, res_x = merge_4val(res_v, res_x, mv, mx, 8)
        return res_v, res_x

    def _commit_latch_updates(
        self, updates: dict[str, Any], events: list[str] | None = None,
    ) -> None:
        for key, payload in updates.items():
            if key == "mir":
                word, mx, src_uar = payload
                self.mir_word = word
                self.mir_x = mx
                self.mir_source_uar = src_uar
                if events is not None:
                    events.append(f"MIR_WORD <= {word:08X}H" if not mx else "MIR_WORD <= XXXXXXXX")
            else:
                val, xm = payload
                setattr(self, key, val)
                setattr(self, f"{key}_x", xm)
                if events is not None:
                    if xm:
                        width = 7 if key == "uar" else (1 if key in ("cy", "tl", "tl_left", "intr") else 8)
                        events.append(f"{key.upper()} <= {bits_to_str(val, xm, 0, width)}")
                    else:
                        events.append(f"{key.upper()} <= {val:02X}H")

    def _sync_live_ram_access(self, snap: PinSample) -> bool:
        """Update the RAM access at a continuous-cycle boundary without advancing time."""
        if not self.running:
            return False
        previous_output = self._live_ram_state
        we_lvl = self._ram_write_level(snap.ctrl, bool(snap.phases[2]))
        if not self._ram_read_possible(self._ram_select_4val(snap.ctrl), we_lvl):
            self._live_ram_state = _RAM_PENDING
            self._live_ram_read_addr = None
            self._live_ram_pending_remaining_ns = None
            self._live_ram_pending_target = None
        else:
            address = (self.ar, self.ar_x)
            previous_target = self._live_ram_pending_target
            if previous_target is None and isinstance(previous_output, tuple):
                previous_target = previous_output
            if we_lvl == LOGIC_X and address == self._live_ram_read_addr and previous_target is not None:
                # The read outcome keeps the data from before the possible write.
                return False
            target = self.ram.read_bus(*address)
            if address != self._live_ram_read_addr or target != previous_target:
                if self._live_ram_read_addr is None:
                    self._live_ram_state = _RAM_PENDING
                self._live_ram_read_addr = address
                self._live_ram_pending_remaining_ns = M2114_ACCESS_TIME_NS
                self._live_ram_pending_target = target
        return previous_output != self._live_ram_state

    def _sample_at_ram_boundary(self, phases: tuple[int, int, int, int]) -> PinSample:
        snap = self._solve_combinational(phases)
        if self._sync_live_ram_access(snap):
            snap = self._solve_combinational(phases)
        return snap

    def _settle_at_rest(self, previous_clocks: dict[str, str]) -> None:
        """Settle combinational state, level-sensitive RAM writes, and any rising clocks at rest."""
        phases = self._rest_phases(0)
        before_write: dict[int, tuple[int, int]] = {}
        write_window = None
        clocks = dict(previous_clocks)
        for _ in range(16):
            snap = self._sample_at_ram_boundary(phases)
            self._ext_gate_state = snap.external_gate_seed(self._ext_gate_state)
            self._apply_async_intr_clear(snap.ctrl, snap.mir_x)
            ram_sel_lvl = self._ram_select_4val(snap.ctrl)
            we_lvl = self._ram_write_level(snap.ctrl, bool(phases[2]))
            window = (self.ar, self.ar_x, ram_sel_lvl, we_lvl)
            if window != write_window:
                before_write.clear()
                write_window = window
            if ram_sel_lvl != LOGIC_0 and we_lvl != LOGIC_0:
                data_bus = snap.bus
                if LOGIC_X in (ram_sel_lvl, we_lvl):
                    data_bus = self._solve_combinational(
                        phases, alu_fixed=snap.alu, ram_we_lvl=we_lvl,
                        seed_ext_state=snap.ext_gate_out, sample_ram_write=True,
                    ).bus
                bx = (data_bus.x_mask | data_bus.z_mask) & 0xFF
                bv = data_bus.value & (~bx) & 0xFF
                self.ram.write_bus(self.ar, self.ar_x, bv, bx,
                                   LOGIC_X in (ram_sel_lvl, we_lvl), before_write)
            direct, gated = self._clock_levels(snap.ctrl, phases)
            cur_clocks = dict(direct)
            cur_clocks.update(gated)
            all_names = set(clocks) | set(cur_clocks)
            definite, uncertain = self._classify_clock_edges(clocks, cur_clocks, all_names)
            if not definite and not uncertain:
                clocks = cur_clocks
                break
            updates = self._sample_latch_updates(
                definite, snap, uncertain_rising=uncertain, record_ram_read=True,
            )
            self._commit_latch_updates(updates)
            clocks = cur_clocks
        snap = self._sample_at_ram_boundary(phases)
        self._ext_gate_state = snap.external_gate_seed(self._ext_gate_state)
        self._apply_async_intr_clear(snap.ctrl, snap.mir_x)
        if self._apply_mar_presets_from_snap(snap):
            self._sample_at_ram_boundary(phases)

    def step_cycle(self) -> dict[str, Any]:
        """Advance one causal discrete-event 4-phase CPU cycle (T1 -> T2 -> T3 -> T4)."""
        self.cycle_count += 1
        self.t1_pulse_id += 1
        self.last_p_fired = 0
        self.last_t4_bus_value = None
        self.last_t3_u18_bus_value = None
        events: list[str] = []
        timing_phases_seen: set[int] = set()

        freq_mode = self.freq_mode
        phase_ns = FREQ_PHASE_NS[freq_mode]
        cycle_ns = 4.0 * phase_ns
        pullups = (
            self.jumpers["A_TX7"] == "horizontal",  # T2
            self.jumpers["A_TX6"] == "horizontal",  # T3
            self.jumpers["A_TX5"] == "horizontal",  # T4
        )

        # Initial pre-cycle state at t = 0- (preserving any in-flight cross-cycle M2114 access!)
        phases_list = [0, int(pullups[0]), int(pullups[1]), int(pullups[2])]
        ext_gate_seed: dict[str, str] = dict(self._ext_gate_state)
        has_carried_ram = (
            self._live_ram_pending_remaining_ns is not None
            and self._live_ram_pending_target is not None
        )
        init_snap = self._solve_combinational(
            tuple(phases_list),  # type: ignore[arg-type]
            seed_ext_state=ext_gate_seed,
        )
        ext_gate_seed = init_snap.external_gate_seed(ext_gate_seed)
        alu_state = init_snap.alu
        ram_we_lvl = self._ram_write_level(init_snap.ctrl, bool(phases_list[2]))
        init_ram_sel_lvl = self._ram_select_4val(init_snap.ctrl)
        initial_read_possible = self._ram_read_possible(init_ram_sel_lvl, ram_we_lvl)
        ram_state = self._live_ram_state
        if ram_state is _RAM_SETTLED:
            ram_state = self.ram.read_bus(self.ar, self.ar_x) if initial_read_possible else _RAM_PENDING
        bus_state = init_snap.bus
        sw_t4_gated = bool(phases_list[3])
        u18_t3_gated = bool(phases_list[2])
        direct_clk, gated_clk = self._clock_levels(init_snap.ctrl, tuple(phases_list))  # type: ignore[arg-type]
        clk_state: dict[str, str] = dict(direct_clk)
        clk_state.update(gated_clk)
        ram_was_reading = (
            initial_read_possible
            if self._live_ram_state is _RAM_SETTLED
            else self._live_ram_read_addr is not None
        )
        last_ram_addr = self._live_ram_read_addr or (self.ar, self.ar_x)
        last_ram_write = None
        ram_write_window = None
        ram_write_event_idx: int | None = None
        ram_pre_write_snapshot: dict[int, tuple[int, int]] = {}
        last_ram_read_seen: int | None = (
            ram_state[2]
            if ("RAM" in bus_state.drivers and isinstance(ram_state, tuple) and ram_state[2] is not None)
            else None
        )
        mir_loaded_at: float | None = None
        sampled_modes: dict[str, str] = {}

        recorded_events: list[tuple[float, PinSample]] = [(0.0, init_snap)]
        all_drivers: set[str] = set(init_snap.bus.drivers)
        any_bus_contention = init_snap.bus.contention
        bus_t3_sample: BusState = bus_state
        bus_t4_sample: BusState = bus_state

        # Priority queue: (time_ns, seq, kind, payload)
        pq: list[tuple[float, int, str, Any]] = []
        seq = 0

        def schedule(at: float, kind: str, payload: Any) -> None:
            nonlocal seq
            seq += 1
            heapq.heappush(pq, (at, seq, kind, payload))

        # Schedule the 4 timing pulse edges (T1..T4)
        for p_idx in range(4):
            t_rise = p_idx * phase_ns
            t_fall = (p_idx + PULSE_DUTY) * phase_ns
            schedule(t_rise, "PHASE", (p_idx, 1))
            schedule(t_fall, "PHASE", (p_idx, 0))
        schedule(cycle_ns, "END", None)

        # Generation counters so superseded delayed evaluations are skipped cleanly
        alu_gen = 0
        ram_gen = 0
        bus_gen = 0
        gate_gen = 0
        mar_gen = 0

        pending_alu_target = alu_state
        pending_ram_target: _RamRead | None = (
            self._live_ram_pending_target
            if has_carried_ram
            else (ram_state if isinstance(ram_state, tuple) else None)
        )
        pending_ram_due_ns: float | None = None
        if has_carried_ram and self._live_ram_pending_remaining_ns is not None:
            ram_gen = 1
            pending_ram_due_ns = self._live_ram_pending_remaining_ns
            schedule(pending_ram_due_ns, "RAM_OUT", (ram_gen, pending_ram_target))
        pending_bus_target = bus_state
        pending_gate_state = (
            sw_t4_gated,
            u18_t3_gated,
            ram_we_lvl,
            tuple(sorted(gated_clk.items())),
        )
        last_recorded_t = -1.0

        def current_phase_num(now: float) -> int:
            idx = int(now // phase_ns)
            if 0 <= idx < 4 and (now - idx * phase_ns) < PULSE_DUTY * phase_ns:
                return idx + 1
            return 0

        def make_live_snap() -> PinSample:
            nonlocal ext_gate_seed
            s = self._solve_combinational(
                tuple(phases_list),  # type: ignore[arg-type]
                alu_fixed=alu_state,
                bus_fixed=bus_state,
                ram_out=ram_state,
                sw_t4_gated=sw_t4_gated,
                u18_t3_gated=u18_t3_gated,
                ram_we_lvl=ram_we_lvl,
                seed_ext_state=ext_gate_seed,
            )
            ext_gate_seed = s.external_gate_seed(ext_gate_seed)
            return s

        def record_snap(now: float, snap: PinSample) -> None:
            nonlocal any_bus_contention, last_recorded_t
            all_drivers.update(snap.bus.drivers)
            any_bus_contention |= snap.bus.contention
            if now == last_recorded_t and recorded_events:
                recorded_events[-1] = (now, snap)
            else:
                recorded_events.append((now, snap))
                last_recorded_t = now

        def propagate_after_change(now: float, *, ram_completed: bool = False) -> None:
            nonlocal alu_gen, ram_gen, bus_gen, gate_gen, mar_gen
            nonlocal pending_alu_target, pending_ram_target, pending_ram_due_ns
            nonlocal pending_bus_target, pending_gate_state
            nonlocal ram_was_reading, last_ram_addr, last_ram_write, ram_write_event_idx
            nonlocal ram_write_window
            nonlocal bus_state, ram_state, last_ram_read_seen

            snap = make_live_snap()
            ctrl = snap.ctrl
            p_tuple: tuple[int, int, int, int] = tuple(phases_list)  # type: ignore[arg-type]

            # 1. Async /P7 clear on INTR (immediate on MIR update)
            if self._apply_async_intr_clear(ctrl, self.mir_x, events):
                pnum = current_phase_num(now)
                if pnum:
                    timing_phases_seen.add(pnum)
                snap = make_live_snap()
                ctrl = snap.ctrl

            # 2. Direct clocks (MIR on T2, MAR on T3) — 0 ns gate delay
            direct_now, gated_now = self._clock_levels(ctrl, p_tuple)
            direct_def, direct_unc = self._classify_clock_edges(clk_state, direct_now, ("MIR", "MAR"))
            if direct_def or direct_unc:
                updates = self._sample_latch_updates(
                    direct_def, snap, uncertain_rising=direct_unc, record_ram_read=False,
                )
                if updates:
                    schedule(now + REG_CLK_TO_Q_NS, "REG_Q", (updates, current_phase_num(now)))
            for name in ("MIR", "MAR"):
                clk_state[name] = direct_now.get(name, LOGIC_0)

            # 3. Gated clocks & T3/T4 gate outputs (10 ns gate delay, preserving 4-value X enables)
            we_lvl_now = self._ram_write_level(ctrl, bool(phases_list[2]))
            desired_gate_state = (
                bool(phases_list[3]),
                bool(phases_list[2]),
                we_lvl_now,
                tuple(sorted(gated_now.items())),
            )
            if desired_gate_state != pending_gate_state:
                pending_gate_state = desired_gate_state
                gate_gen += 1
                schedule(now + GATE_PROP_DELAY_NS, "GATE", (gate_gen, desired_gate_state))

            # 4. ALU propagation (38 ns delay)
            target_alu = self._compute_alu_from_ctrl(ctrl, bool(phases_list[3]))
            if target_alu != pending_alu_target:
                pending_alu_target = target_alu
                alu_gen += 1
                schedule(now + ALU_CARRY_PROP_DELAY_NS, "ALU", (alu_gen, target_alu))

            # 5. M2114 SRAM read access (200 ns delay; ONLY RAM_OUT publishes new data) & level-sensitive write
            ram_sel_lvl = self._ram_select_4val(ctrl)
            current_ram_addr = (self.ar, self.ar_x)
            read_possible = self._ram_read_possible(ram_sel_lvl, ram_we_lvl)
            desired_ram = None
            if read_possible:
                if ram_we_lvl == LOGIC_X and current_ram_addr == last_ram_addr and pending_ram_target is not None:
                    # A possible write updates only the branch in which RAM is not reading.
                    desired_ram = pending_ram_target
                else:
                    desired_ram = self.ram.read_bus(*current_ram_addr)
            window = (*current_ram_addr, ram_sel_lvl, ram_we_lvl)
            if window != ram_write_window:
                ram_pre_write_snapshot.clear()
                ram_write_window = window
                last_ram_write = None
                ram_write_event_idx = None
            if ram_sel_lvl != LOGIC_0 and ram_we_lvl != LOGIC_0:
                optional = LOGIC_X in (ram_sel_lvl, ram_we_lvl)
                data_bus = bus_state
                if optional or isinstance(ram_state, tuple) or "RAM" in bus_state.drivers:
                    data_bus = self._solve_combinational(
                        p_tuple, alu_fixed=alu_state, sw_t4_gated=sw_t4_gated, u18_t3_gated=u18_t3_gated,
                        ram_we_lvl=ram_we_lvl, seed_ext_state=snap.ext_gate_out, sample_ram_write=True,
                    ).bus
                bx = (data_bus.x_mask | data_bus.z_mask) & 0xFF
                bv = data_bus.value & (~bx) & 0xFF
                write = (bv, bx)
                if write != last_ram_write:
                    self.ram.write_bus(self.ar, self.ar_x, bv, bx, optional, ram_pre_write_snapshot)
                    address = bits_to_str(self.ar, self.ar_x, 0, 8) if self.ar_x else f"{self.ar:02X}H"
                    if not self.ar_x:
                        bv, bx = self.ram.read_4val(self.ar)
                    data = bits_to_str(bv, bx, 0, 8) if bx else f"{bv:02X}H"
                    ev_str = f"RAM[{address}] <= {data}"
                    if ram_write_event_idx is not None:
                        events[ram_write_event_idx] = ev_str
                    else:
                        ram_write_event_idx = len(events)
                        events.append(ev_str)
                    pnum = current_phase_num(now)
                    if pnum:
                        timing_phases_seen.add(pnum)
                    last_ram_write = write
            if desired_ram is not None:
                if not ram_was_reading:
                    # The read output becomes available only after t_A.
                    ram_state = _RAM_PENDING
                if (
                    (not ram_was_reading)
                    or (current_ram_addr != last_ram_addr)
                    or (desired_ram != pending_ram_target)
                ):
                    pending_ram_target = desired_ram
                    pending_ram_due_ns = now + M2114_ACCESS_TIME_NS
                    ram_gen += 1
                    schedule(pending_ram_due_ns, "RAM_OUT", (ram_gen, desired_ram))
            else:
                if pending_ram_due_ns is not None:
                    ram_gen += 1
                ram_state = _RAM_PENDING
                pending_ram_target = None
                pending_ram_due_ns = None
            ram_was_reading = read_possible
            last_ram_addr = current_ram_addr

            # 6. Data bus drivers (12 ns buffer delay; 0 ns additional when M2114 access completes)
            target_bus = self._compute_bus_from_ctrl(
                ctrl, p_tuple, alu_state,
                ram_out=ram_state, sw_t4_gated=sw_t4_gated,
                u18_t3_gated=u18_t3_gated, ram_we_lvl=ram_we_lvl,
                ext_gate_out=snap.ext_gate_out, current_bus=bus_state,
            )
            if ram_completed:
                # Always record completed RAM read address — even if consecutive addresses hold identical bytes!
                if "RAM" in target_bus.drivers and isinstance(ram_state, tuple) and ram_state[2] is not None:
                    last_ram_read_seen = ram_state[2]
                if target_bus != bus_state:
                    bus_state = target_bus
                    pending_bus_target = target_bus
                    bus_gen += 1
                    prev_ext = snap.ext_gate_out
                    snap = make_live_snap()
                    # Re-evaluate chained patch wires / external gates / bus ports depending on BUS immediately!
                    if snap.ctrl != ctrl or snap.ext_gate_out != prev_ext or self.external_bus_ports:
                        propagate_after_change(now, ram_completed=False)
                        return
            elif target_bus != pending_bus_target:
                pending_bus_target = target_bus
                bus_gen += 1
                schedule(now + BUF_PROP_DELAY_NS, "BUS", (bus_gen, target_bus))

            # 7. Async MAR /Sd presets (10 ns branch-logic gate delay — only when a bit actually needs updating!)
            if self.c_board_powered:
                mar_lvls = self._mar_preset_levels(snap)
                needs_mar_update = False
                for bit, lvl in enumerate(mar_lvls):
                    mask = 1 << bit
                    if lvl == LOGIC_0 and (not (self.uar & mask) or (self.uar_x & mask)):
                        needs_mar_update = True
                        break
                    if lvl == LOGIC_X and not (self.uar_x & mask):
                        needs_mar_update = True
                        break
                if needs_mar_update:
                    mar_gen += 1
                    schedule(now + GATE_PROP_DELAY_NS, "MAR_PRE", mar_gen)

            record_snap(now, snap)

        # Process discrete events in exact chronological order up to cycle_ns
        while pq:
            now = pq[0][0]
            if now > cycle_ns:
                break
            batch: list[tuple[str, Any]] = []
            while pq and pq[0][0] == now:
                _, _, kind, payload = heapq.heappop(pq)
                batch.append((kind, payload))

            hit_end = False
            did_work = False
            ram_done_this_tick = False
            for kind, payload in batch:
                if kind == "END":
                    hit_end = True
                elif kind == "PHASE":
                    did_work = True
                    p_idx, level = payload
                    if p_idx == 0:
                        phases_list[0] = level
                    else:
                        # Jumper pull-ups TX7(T2), TX6(T3), TX5(T4) override low to 1
                        phases_list[p_idx] = 1 if (level or pullups[p_idx - 1]) else 0
                    # Snapshot settled bus at end of T3 / T4 for trace & transient LED flash
                    if p_idx == 2 and level == 0:
                        bus_t3_sample = bus_state
                    elif p_idx == 3 and level == 0:
                        bus_t4_sample = bus_state
                elif kind == "GATE":
                    gen, (new_sw_t4, new_u18_t3, new_we_lvl, new_gated_items) = payload
                    if gen != gate_gen:
                        continue
                    did_work = True
                    sw_t4_gated = new_sw_t4
                    u18_t3_gated = new_u18_t3
                    ram_we_lvl = new_we_lvl
                    if ram_we_lvl == LOGIC_0:
                        last_ram_write = None
                        ram_write_event_idx = None
                        ram_pre_write_snapshot.clear()
                    new_gated_dict = dict(new_gated_items)
                    gated_names = (set(clk_state) - {"MIR", "MAR"}) | set(new_gated_dict)
                    gated_def, gated_unc = self._classify_clock_edges(clk_state, new_gated_dict, gated_names)
                    if gated_def or gated_unc:
                        snap_at_clk = make_live_snap()
                        active_sampled = gated_def | gated_unc
                        if "PC" in active_sampled:
                            sampled_modes["LD1"] = read_signal_4val("LD1", snap_at_clk)
                        if "R3" in active_sampled:
                            sampled_modes["LD3"] = read_signal_4val("LD3", snap_at_clk)
                        if active_sampled & {"R0", "R1", "R2"}:
                            sampled_modes["YS1"] = read_signal_4val("YS1", snap_at_clk)
                            sampled_modes["YS0"] = read_signal_4val("YS0", snap_at_clk)
                        updates = self._sample_latch_updates(
                            gated_def, snap_at_clk, uncertain_rising=gated_unc, record_ram_read=False,
                        )
                        if updates:
                            schedule(now + REG_CLK_TO_Q_NS, "REG_Q", (updates, current_phase_num(now)))
                    # Update tracked gated clock levels
                    for name in gated_names:
                        clk_state[name] = new_gated_dict.get(name, LOGIC_0)
                elif kind == "REG_Q":
                    did_work = True
                    updates, pnum = payload
                    if "mir" in updates:
                        mir_loaded_at = now
                    self._commit_latch_updates(updates, events)
                    if pnum:
                        timing_phases_seen.add(pnum)
                elif kind == "ALU":
                    gen, new_alu = payload
                    if gen != alu_gen:
                        continue
                    did_work = True
                    alu_state = new_alu
                elif kind == "RAM_OUT":
                    gen, new_ram = payload
                    if gen != ram_gen:
                        continue
                    did_work = True
                    ram_state = new_ram
                    pending_ram_due_ns = None
                    ram_done_this_tick = True
                elif kind == "BUS":
                    gen, new_bus = payload
                    if gen != bus_gen:
                        continue
                    did_work = True
                    bus_state = new_bus
                    if "RAM" in bus_state.drivers and isinstance(ram_state, tuple) and ram_state[2] is not None:
                        last_ram_read_seen = ram_state[2]
                    # Record active transient T3 U18 / T4 SW pulses for front-panel LED flash
                    pnum = current_phase_num(now)
                    if pnum == 3:
                        bus_t3_sample = bus_state
                    elif pnum == 4:
                        bus_t4_sample = bus_state
                elif kind == "MAR_PRE":
                    if payload != mar_gen:
                        continue
                    did_work = True
                    snap_mar = make_live_snap()
                    self._apply_mar_presets_from_snap(snap_mar)

            if did_work:
                propagate_after_change(now, ram_completed=ram_done_this_tick)
            if hit_end:
                break

        # Final cycle-boundary snapshot at t = cycle_ns (preserving actual live ram_state / bus_state!)
        end_snap = make_live_snap()
        changed_end = self._apply_async_intr_clear(end_snap.ctrl, self.mir_x, events)
        changed_end = self._apply_mar_presets_from_snap(end_snap) or changed_end
        if changed_end:
            end_snap = make_live_snap()
        record_snap(cycle_ns, end_snap)
        self._ext_gate_state = dict(ext_gate_seed)

        ctrl = end_snap.ctrl
        # Record the EXACT RAM address that drove the bus during this cycle (never end-of-cycle AR!)
        if last_ram_read_seen is not None:
            self.ram.last_read_addr = last_ram_read_seen

        if self.jumpers["B_TX9"] == "right" and "AR(U18)" in bus_t3_sample.drivers:
            self.last_t3_u18_bus_value = bus_t3_sample.value
        if self.jumpers["A_TX9"] == "right" and "SW" in bus_t4_sample.drivers:
            self.last_t4_bus_value = bus_t4_sample.value
        if self.c_board_powered and 1 <= ctrl.p_field <= 6:
            self.last_p_fired = ctrl.p_field
            events.append(f"P({ctrl.p_field}) -> uAR={self.uar:02X}H")

        # Freeze immutable RecordedCycle (including external gate catalog) for Single-Shot replay
        self.last_cycle_record = RecordedCycle(
            freq_mode=freq_mode,
            phase_ns=phase_ns,
            cycle_ns=cycle_ns,
            phase_pullups=pullups,
            events=tuple(recorded_events),
            bus_contention=any_bus_contention,
            bus_drivers=tuple(sorted(all_drivers)),
            ext_gate_ids=tuple(self.external_gates.keys()),
        )

        # Stop logic on A-board (driven by internal clock before output jumpers)
        if self.kdp:
            self.running = False
            self.stop_reason = "KDP_SINGLE_STEP"
        elif self.jumpers["A_TX4"] == "vertical" and ctrl.tj:
            self.running = False
            self.stop_reason = "TJ_HALT"
        elif self.jumpers["A_TX3"] == "vertical" and ctrl.dz:
            self.running = False
            self.stop_reason = "DZ_SINGLE_INSTR"
        else:
            self.stop_reason = "RUNNING"

        # Preserve both the output pins and the time left on any in-flight read.
        if self.running:
            self._live_ram_state = ram_state
            self._live_ram_read_addr = last_ram_addr if ram_was_reading else None
            self._live_ram_pending_remaining_ns = (
                pending_ram_due_ns - cycle_ns if pending_ram_due_ns is not None else None
            )
            self._live_ram_pending_target = (
                pending_ram_target if self._live_ram_pending_remaining_ns is not None else None
            )
        else:
            self._clear_live_ram_access()

        cycle_ctrl = self._aggregate_cycle_controls(
            recorded_events, init_snap.ctrl, mir_loaded_at, sampled_modes,
        )
        signals = self._summarize_microcommands(cycle_ctrl)
        timing_str = "KQD(" + (
            "+".join(f"T{p}" for p in sorted(timing_phases_seen)) if timing_phases_seen else "T1~T4"
        ) + ")"
        effective_bus = bus_t3_sample if (self._ram_selected(cycle_ctrl) and cycle_ctrl.we) else bus_t4_sample
        exec_uar = self.mir_source_uar if self.c_board_powered else None

        entry = {
            "cycle": self.cycle_count,
            "source": cycle_ctrl.source,
            "exec_uar": exec_uar,
            "next_uar": self.uar if self.c_board_powered else None,
            "cm_label": self.cm_labels.get(exec_uar, "") if (exec_uar is not None) else "",
            "signals": signals,
            "timing": timing_str,
            "bus": effective_bus.value,
            "bus_x": effective_bus.x_mask,
            "bus_z": effective_bus.z_mask,
            "bus_bits": effective_bus.bit_states,
            "drivers": sorted(all_drivers),
            "contention": any_bus_contention,
            "control_contention": cycle_ctrl.control_contention,
            "contention_signals": list(cycle_ctrl.contention_signals),
            "patch_oscillation": cycle_ctrl.patch_oscillation,
            "events": events if events else ["NOP"],
            "stop_reason": self.stop_reason,
            "regs": {
                "DR1": self.dr1, "DR2": self.dr2,
                "R0": self.r0, "R1": self.r1, "R2": self.r2, "R3": self.r3,
                "TL": self.tl,
                "AR": self.ar, "PC": self.pc, "IR": self.ir, "CY": self.cy,
            },
        }
        self.trace.append(entry)
        if len(self.trace) > 120:
            self.trace = self.trace[-120:]
        return entry

    @staticmethod
    def _aggregate_cycle_controls(
        recorded_events: list[tuple[float, PinSample]],
        init_ctrl: ActiveControls,
        mir_loaded_at: float | None,
        sampled_modes: dict[str, str] | None = None,
    ) -> ActiveControls:
        """Aggregate all control signals & sampling-edge mode bits active during the cycle (T1..T4)."""
        end_ctrl = recorded_events[-1][1].ctrl
        agg = ActiveControls(**end_ctrl.__dict__)
        conflict_sigs: set[str] = set(agg.contention_signals)
        x_sigs: set[str] = set(agg.x_signals)
        bool_fields = (
            "sw_bus", "alu_bus", "pc_bus", "r0_bus", "r1_bus", "r2_bus",
            "ldr0", "ldr1", "ldr2", "lddr1", "lddr2", "ldir",
            "cs", "we", "ldar", "ldpc", "ldr3", "ldcy", "dz", "tj",
        )
        for t_ns, snap in recorded_events:
            c = snap.ctrl
            pre_mir = mir_loaded_at is not None and t_ns < mir_loaded_at
            for fname in bool_fields:
                if getattr(c, fname):
                    # Before MIR reloads at T2, only include transient signals newly activated
                    # in T1 (not leftover previous-cycle MIR signals already high at t=0-).
                    if pre_mir and getattr(init_ctrl, fname):
                        continue
                    setattr(agg, fname, 1)
            if not pre_mir:
                if c.control_contention:
                    agg.control_contention = True
                    conflict_sigs.update(c.contention_signals)
                if c.patch_oscillation:
                    agg.patch_oscillation = True
                if 1 <= c.p_field <= 6 and agg.p_field == 0:
                    agg.p_field = c.p_field
                if c.alu_bus and not end_ctrl.alu_bus:
                    agg.s3, agg.s2, agg.s1, agg.s0, agg.m, agg.cn = c.s3, c.s2, c.s1, c.s0, c.m, c.cn
                x_sigs.update(c.x_signals)
        # The sampled mode supersedes any levels observed away from the clock edge.
        if sampled_modes:
            for pin, level in sampled_modes.items():
                setattr(agg, pin.lower(), int(level == LOGIC_1))
                if level == LOGIC_X:
                    x_sigs.add(pin)
                else:
                    x_sigs.discard(pin)
        agg.contention_signals = tuple(sorted(conflict_sigs))
        agg.x_signals = frozenset(x_sigs)
        return agg

    def _summarize_microcommands(self, ctrl: ActiveControls) -> list[str]:
        sigs: list[str] = []
        if ctrl.sw_bus:
            sigs.append(f"SW={self.sw_byte:02X}H")
            sigs.append("SW→BUS")
        if ctrl.alu_bus:
            sigs.append(f"S3..S0MCN={ctrl.s_val:04b}{ctrl.m}{ctrl.cn}")
            sigs.append("ALU→BUS")
        if ctrl.pc_bus:
            sigs.append("PC→BUS")
        if ctrl.r0_bus:
            sigs.append("R0→BUS")
        if ctrl.r1_bus:
            sigs.append("R1→BUS")
        if ctrl.r2_bus:
            sigs.append("R2→BUS")
        if ctrl.r0_bus or ctrl.r1_bus or ctrl.r2_bus or ctrl.ldr0 or ctrl.ldr1 or ctrl.ldr2:
            ys1 = self._ctrl_bit_4val(ctrl, "ys1", "YS1")
            ys0 = self._ctrl_bit_4val(ctrl, "ys0", "YS0")
            sigs.append(f"YS1YS0={ys1}{ys0}")
        if ctrl.ldr0:
            sigs.append("LDR0")
        if ctrl.ldr1:
            sigs.append("LDR1")
        if ctrl.ldr2:
            sigs.append("LDR2")
        if ctrl.lddr1:
            sigs.append("LDDR1")
        if ctrl.lddr2:
            sigs.append("LDDR2")
        if ctrl.ldir:
            sigs.append("LDIR")
        if ctrl.cs:
            sigs.append("CS=1")
        if ctrl.we:
            sigs.append("WE=1")
        elif ctrl.cs:
            sigs.append("WE=0")
        if ctrl.ldar:
            sigs.append("LDAR=1")
        if ctrl.ldpc:
            sigs.append(f"LD1={self._ctrl_bit_4val(ctrl, 'ld1', 'LD1')}")
            sigs.append("LDPC=1")
        if ctrl.ldr3:
            sigs.append(f"LD3={self._ctrl_bit_4val(ctrl, 'ld3', 'LD3')}")
            sigs.append("LDR3=1")
        if ctrl.ldcy:
            sigs.append("LDCY=1")
        if ctrl.dz:
            sigs.append("DZ=1")
        if ctrl.tj:
            sigs.append("TJ=1")
        if 1 <= ctrl.p_field <= 6:
            sigs.append(f"P({ctrl.p_field})")
        return sigs

    def run_until_stop(self, max_cycles: int = 512) -> list[dict[str, Any]]:
        """Run cycles while continuous clock CR=1, up to max_cycles."""
        steps: list[dict[str, Any]] = []
        self.running = True
        for _ in range(max_cycles):
            steps.append(self.step_cycle())
            if not self.running:
                break
        return steps

    # ------------------------------------------------------------------
    # Experiment Presets (Validate FIRST before mutating any state!)
    # ------------------------------------------------------------------

    def apply_experiment_preset(self, exp_num: int) -> None:
        """Configure exact board connections & jumpers specified in Chapter 3."""
        if type(exp_num) is not int or exp_num not in (1, 2, 3, 4, 5, 6):
            raise ValueError(f"Unknown experiment number: {exp_num}")

        for k in self.switches:
            self.switches[k] = 0
        self.patch_wires.clear()
        self.external_gates.clear()
        self.external_bus_ports.clear()
        for k in self.external_inputs:
            self.external_inputs[k] = 0

        self.jumpers = self._default_jumpers()
        self.b_board_connected = True
        self.kdp = 1

        if exp_num in (1, 2, 3, 4):
            self.c_board_connected = False
            self._clear_c_volatile()
        else:
            self.c_board_connected = True
            self.jumpers["A_TX"] = "horizontal"
            self.jumpers["A_TX8"] = "horizontal"
            self.jumpers["A_TX3"] = "vertical"
            self.jumpers["A_TX4"] = "vertical"
        self.press_clr()

    # ------------------------------------------------------------------
    # Control Memory (2816 EEPROM) Editor Helpers
    # ------------------------------------------------------------------

    def set_cm_word(self, addr: int, word: int, label: str | None = None) -> None:
        idx = addr & 0x7F
        self.cm[idx] = word & 0xFFFFFFFF
        if label is not None:
            self.cm_labels[idx] = label

    def reset_cm_factory(self) -> None:
        self.cm, self.cm_labels = build_factory_microprogram()

    # ------------------------------------------------------------------
    # Full JSON State Snapshot for UI (Strictly Read-Only!)
    # ------------------------------------------------------------------

    def get_state(self) -> dict[str, Any]:
        snap = self._solve_combinational(self._rest_phases(0))
        ctrl = snap.ctrl
        alu_res = snap.alu
        bus = snap.bus

        bus_led_val = bus.value
        freq_mode = self.freq_mode
        high_freq = freq_mode == "high"
        c_pow = self.c_board_powered
        mir_decoded = decode_microinstruction(self.mir_word)

        p_leds = {
            f"P{i}": (1 if (c_pow and not (self.mir_x & 0xF00) and ctrl.p_field == i) else 0)
            for i in range(1, 7)
        }

        reg_x = {
            "DR1": self.dr1_x, "DR2": self.dr2_x,
            "R0": self.r0_x, "R1": self.r1_x, "R2": self.r2_x, "R3": self.r3_x,
            "TL": self.tl_x, "TL-L": self.tl_left_x,
            "AR": self.ar_x, "PC": self.pc_x, "CY": self.cy_x, "INTR": self.intr_x,
            "uAR": self.uar_x, "IR": self.ir_x, "MIR": self.mir_x,
        }
        reg_bits = {
            "DR1": bits_to_str(self.dr1, self.dr1_x, 0, 8),
            "DR2": bits_to_str(self.dr2, self.dr2_x, 0, 8),
            "R0": bits_to_str(self.r0, self.r0_x, 0, 8),
            "R1": bits_to_str(self.r1, self.r1_x, 0, 8),
            "R2": bits_to_str(self.r2, self.r2_x, 0, 8),
            "R3": bits_to_str(self.r3, self.r3_x, 0, 8),
            "AR": bits_to_str(self.ar, self.ar_x, 0, 8),
            "PC": bits_to_str(self.pc, self.pc_x, 0, 8),
            "CY": bit_state(self.cy, self.cy_x, 0, 0),
            "INTR": bit_state(self.intr, self.intr_x, 0, 0),
            "uAR": bits_to_str(self.uar, self.uar_x, 0, 7) if c_pow else "ZZZZZZZ",
            "IR": bits_to_str(self.ir, self.ir_x, 0, 8) if c_pow else "ZZZZZZZZ",
        }

        return {
            "switches": dict(self.switches),
            "kdp": self.kdp,
            "sw_byte": self.sw_byte,
            "jumpers": dict(self.jumpers),
            "patch_wires": dict(self.patch_wires),
            "b_board_connected": self.b_board_connected,
            "c_board_connected": self.c_board_connected,
            "c_board_powered": c_pow,
            "external": {
                "inputs": dict(self.external_inputs),
                "gates": {gid: dict(cfg) for gid, cfg in self.external_gates.items()},
                "gate_outputs": dict(snap.ext_gate_out),
                "bus_ports": {pid: dict(cfg) for pid, cfg in self.external_bus_ports.items()},
            },
            "freq_mode": freq_mode,
            "high_freq": high_freq,
            "running": self.running,
            "cycle_count": self.cycle_count,
            "t1_pulse_id": self.t1_pulse_id,
            "last_t4_bus_value": self.last_t4_bus_value,
            "last_t3_u18_bus_value": self.last_t3_u18_bus_value,
            "stop_reason": self.stop_reason,
            "controls": ctrl.to_dict(),
            "alu": {
                "f": alu_res.f,
                "f_x": alu_res.f_x,
                "f_bits": bits_to_str(alu_res.f, alu_res.f_x, 0, 8),
                "cn4_bar": alu_res.cn4_bar,
                "cn4_bar_x": alu_res.cn4_bar_x,
                "cn8_bar": alu_res.cn8_bar,
                "cn8_bar_x": alu_res.cn8_bar_x,
                "carry_out": alu_res.carry_out,
                "carry_out_x": alu_res.carry_out_x,
                "desc": alu_res.desc,
            },
            "bus": {
                "value": bus.value,
                "x_mask": bus.x_mask,
                "z_mask": bus.z_mask,
                "conflict_bits": bus.conflict_bits,
                "bit_states": bus.bit_states,
                "led_value": bus_led_val,
                "drivers": bus.drivers,
                "contention": bus.contention,
                "floating": bus.floating,
            },
            "registers": {
                "DR1": self.dr1,
                "DR2": self.dr2,
                "DR1H": (self.dr1 >> 7) & 1,
                "DR2H": (self.dr2 >> 7) & 1,
                "R0": self.r0,
                "R1": self.r1,
                "R2": self.r2,
                "R3": self.r3,
                "OF": 1 if (self.b_board_connected and self.r3 == 0xFF and not self.r3_x) else 0,
                "TL": self.tl,
                "TL-L": self.tl_left,
                "AR": self.ar,
                "PC": self.pc,
                "CY": self.cy,
                "INTR": self.intr,
                "uAR": self.uar,
                "IR": self.ir,
                "MIR": self.mir_word,
                "MIR_source_uAR": self.mir_source_uar if c_pow else None,
                "MIR_desc": mir_decoded.describe() if c_pow else "",
                "CM_label": self.cm_labels.get(self.uar & 0x7F, "") if c_pow else "",
            },
            "registers_unknown": reg_x,
            "registers_bits": reg_bits,
            "leds": {
                "PWR_A": 1,
                "PWR_B": 1 if self.b_board_connected else 0,
                "PWR_C": 1 if c_pow else 0,
                "BUS": bus_led_val,
                "DR1": self.dr1 if self.b_board_connected else 0,
                "AR": self.ar if self.b_board_connected else 0,
                "PC": self.pc if self.b_board_connected else 0,
                "uAR": self.uar if c_pow else 0,
                "IR": self.ir if c_pow else 0,
                "TJ": ctrl.tj,
                "DZ": ctrl.dz,
                "CY": self.cy if self.b_board_connected else 0,
                "CN8": alu_res.carry_out if (self.b_board_connected and not alu_res.carry_out_x) else 0,
                "INTR": self.intr if self.b_board_connected else 0,
                "P": p_leds,
            },
            "ram": self.ram.snapshot(),
            "ram_unknown": self.ram.snapshot_x(),
            "ram_meta": {
                "last_written": self.ram.last_written_addr,
                "last_read": self.ram.last_read_addr,
            },
            "trace": self.trace[-40:],
        }
