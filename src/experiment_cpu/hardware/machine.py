"""Complete 3-board Computer Organization Trainer Machine (A-BOARD, B-BOARD, C-BOARD).

Digital model of the trainer's processor, control signals and jumper connections:
- A-BOARD: Control switches, 74LS138/139 decoders, SW7..SW0, timing generator (T1..T4),
           KDP/KQD/CLR buttons, TX1..TX9 & TX jumpers (3-speed RC osc, T2..T4 phase gating,
           DZ/TJ stop enables, A/C bus mux, T4-gated SW->BUS, U9 vector output), display LEDs.
- B-BOARD: Dual DM74LS181N ALU, DR1/DR2 (74LS273), R0/R1/R2 (74LS299) with TX3..TX8 & TX13
           shift/rotate/chain wiring, U7 TL (74LS74) chain flip-flop, R3 (74LS161x2) with
           OF overflow & TX15 P(6) mux (INTR vs R3 OF), CY (74LS74), M2114x2 256x8 SRAM,
           AR (74LS161x2), PC (74LS161x2), INTR, TX1..TX15 jumpers, DR1H/DR2H/CN+8/CY/AR0/BUS0 pins.
- C-BOARD: 4x2816 Control Memory (128x32), MIR (74LS273x4), uAR/MAR (74LS74x4),
           IR (74LS273), P(1)..P(6) branch logic, K40 button, TX1..TX7 jumpers, LEDs.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .alu import ALUResult, alu_8bit
from .memory import MainMemory
from .microcode import (
    build_factory_microprogram,
    decode_microinstruction,
)

# All A-board direct latching switches
CONTROL_SWITCH_NAMES = (
    "S3", "S2", "S1", "S0", "M", "CS", "WE", "CN",
    "LDAR", "LDPC", "LD1", "LDR3", "LD3", "LDCY", "YS1", "YS0",
)
ENCODER_SWITCH_NAMES = ("L6", "L5", "L4", "L3", "L2", "L1", "L0")
DATA_SWITCH_NAMES = ("SW7", "SW6", "SW5", "SW4", "SW3", "SW2", "SW1", "SW0")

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
    "A_TX8": ("vertical", "horizontal"),   # vertical=A-board manual, horizontal=C-board microprogram
    "A_TX9": ("left", "right"),            # SW->BUS: left=continuous, right=T4-gated pulse
    "A_TX":  ("vertical", "horizontal"),   # U9 /OE: +5V (off) or backplane A15 (/P7)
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
    "B_TX13": ("vertical", "horizontal"),  # Horizontal connects R1H to U7 pin 12 (TL-L D)
    "B_TX14": ("right", "left"),           # AR clock: right=T4, left=T3
    "B_TX15": ("vertical", "horizontal"),  # P(6) flag select: vertical=INTR interrupt, horizontal=R3 OF overflow
    # C-BOARD (7 jumpers — MAR6..MAR0 direct-set /Sd, Fig 2-12)
    "C_TX1": ("vertical", "horizontal"),   # MAR6..4 /PRE: onboard pull-up or external input
    "C_TX2": ("vertical", "horizontal"),
    "C_TX3": ("vertical", "horizontal"),
    "C_TX4": ("vertical", "horizontal"),   # MAR3..0 /PRE: onboard /MS line or external input
    "C_TX5": ("vertical", "horizontal"),
    "C_TX6": ("vertical", "horizontal"),
    "C_TX7": ("vertical", "horizontal"),
}

MAR_INPUTS = tuple(f"MAR{bit}" for bit in range(7))
PATCH_JUMPERS = {pin: f"C_TX{7 - bit}" for bit, pin in enumerate(MAR_INPUTS)}
PATCH_JUMPERS.update({f"R{i}-{end}": f"B_TX{base + 2 * i}"
                      for i in range(3) for end, base in (("SR", 3), ("SL", 4))})
PATCH_SOURCES = ("GND", "+5V", "CY", "INTR", "OF", "TL-R", "TL-L",
                 *(f"R{i}{end}" for i in range(3) for end in ("H", "L")),
                 *DATA_SWITCH_NAMES, *(f"T{i}" for i in range(1, 5)),
                 *(f"/P{i}" for i in range(1, 16)), *(f"/MS{i}" for i in range(4)))


@dataclass
class ActiveControls:
    """Resolved control signals currently driving the backplane bus."""
    source: str  # "A_BOARD", "C_BOARD", or "NONE"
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
    # Decoded bus sources (1 = active)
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
    # Microprogram-only flags
    dz: int = 0
    tj: int = 0
    p_field: int = 0
    f0_bus: int = 0  # Interrupt vector F0H -> BUS (5FH)

    @property
    def s_val(self) -> int:
        return (self.s3 << 3) | (self.s2 << 2) | (self.s1 << 1) | self.s0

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
        }


@dataclass
class BusState:
    value: int
    drivers: list[str]
    contention: bool
    floating: bool


@dataclass(slots=True)
class PinSample:
    """Settled datapath signals at one point in a clock transition."""
    alu: ALUResult
    bus: BusState
    ar: int
    dr1: int
    dr2: int
    cy: int


class TrainerMachine:
    """Full state & cycle-accurate T1-T2-T3-T4 simulation of the 3-board lab trainer."""

    def __init__(self) -> None:
        # Switches on A-board (0 = popped out / low, 1 = latched in / high)
        self.switches: dict[str, int] = {
            name: 0
            for name in (*CONTROL_SWITCH_NAMES, *ENCODER_SWITCH_NAMES, *DATA_SWITCH_NAMES)
        }
        self.kdp: int = 1  # Single-step by default (1=single-step, 0=continuous)

        # Jumpers (all 32 jumpers initialized to standard hardware defaults)
        self.jumpers: dict[str, str] = {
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

        # Board connectivity (Exp 1-4: A+B; Exp 5-6: A+B+C)
        self.c_board_connected: bool = False
        self.patch_wires: dict[str, str] = {}

        # B-board registers & memory
        self.dr1: int = 0
        self.dr2: int = 0
        self.r0: int = 0
        self.r1: int = 0
        self.r2: int = 0
        self.r3: int = 0
        self.tl: int = 0           # U7 TL-R captures R0L on the R0 clock
        self.tl_left: int = 0      # U7 TL-L captures R1H through TX13 on the R1 clock
        self.ar: int = 0
        self.pc: int = 0
        self.cy: int = 0
        self.intr: int = 0
        self.ram = MainMemory()

        # C-board microprogram controller
        self.cm, self.cm_labels = build_factory_microprogram()
        self.uar: int = 0          # 7-bit uAR / MAR (0x00..0x7F)
        self.mir_word: int = 0     # 32-bit MIR
        self.ir: int = 0           # 8-bit IR
        self.last_p_fired: int = 0 # Which P(1)..P(6) fired on last cycle

        # Timing & execution state
        self.running: bool = False        # Continuous clock flip-flop CR
        self.cycle_count: int = 0
        self.t1_pulse_id: int = 0         # Increments on every cycle so UI blinks T1 LED
        self.last_t4_bus_value: int | None = None  # For A_TX9="right" transient flash display
        self.last_t3_u18_bus_value: int | None = None  # For B_TX9="right" T3 write flash display
        self.last_cycle_phases: list[tuple[PinSample, PinSample]] = []
        self.stop_reason: str = "IDLE"
        self.trace: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    # Switch / Jumper / Button controls
    # ------------------------------------------------------------------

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

    def _branch_bits(self, ctrl: ActiveControls) -> int:
        p = ctrl.p_field
        if p == 1:
            return self.ir >> 4
        if p == 2:
            return (self.ir >> 2) & 3
        if p == 3:
            return self.cy << 3
        if p == 4:
            return self.ir & 3
        if p == 5:
            return (self.r1 & 1) << 1
        if p == 6:
            flag = self.intr if self.jumpers["B_TX15"] == "vertical" else self.r3 == 0xFF
            return flag << 2
        return 0

    def _wire_level(self, source: str, ctrl: ActiveControls, phase: int) -> int:
        if source.startswith("/MS"):
            bits = self._branch_bits(ctrl) if self.phase_high(4, phase) else 0
            return 1 ^ ((bits >> int(source[3:])) & 1)
        if source.startswith("/P"):
            return int(ctrl.p_field != int(source[2:]))
        if source.startswith("SW"):
            return self.switches[source]
        if source in ("T1", "T2", "T3", "T4"):
            return int(self.phase_high(int(source[1]), phase))
        if source.startswith("R"):
            value = getattr(self, source[:2].lower())
            return (value >> 7) if source[2] == "H" else (value & 1)
        return {"GND": 0, "+5V": 1, "CY": self.cy, "INTR": self.intr,
                "OF": int(self.r3 == 0xFF), "TL-R": self.tl, "TL-L": self.tl_left}[source]

    def _apply_mar_presets(self, ctrl: ActiveControls, phase: int) -> None:
        if not self.c_board_connected:
            return
        bits = self._branch_bits(ctrl) if self.phase_high(4, phase) else 0
        for bit, pin in enumerate(MAR_INPUTS):
            mask = 1 << bit
            if self.jumpers[f"C_TX{7 - bit}"] == "horizontal":
                source = self.patch_wires.get(pin)
                asserted = source is not None and self._wire_level(source, ctrl, phase) == 0
            else:
                asserted = bool(bits & mask)
            if asserted:
                self.uar |= mask

    def set_patch(self, pin: str, source: str | None) -> None:
        if pin not in PATCH_JUMPERS or (source is not None and source not in PATCH_SOURCES):
            raise ValueError("Unknown patch input or signal")
        clocks = self._clock_inputs(self.get_active_controls(), 0)
        if source is None:
            self.patch_wires.pop(pin, None)
        else:
            self.patch_wires[pin] = source
        self._transition(clocks, 0, [])

    @property
    def sw_byte(self) -> int:
        val = 0
        for i in range(8):
            val |= (self.switches[f"SW{i}"] & 1) << i
        return val

    def set_sw_byte(self, value: int) -> None:
        value &= 0xFF
        clocks = self._clock_inputs(self.get_active_controls(), 0)
        for i in range(8):
            self.switches[f"SW{i}"] = (value >> i) & 1
        self._transition(clocks, 0, [])

    def clear_switches(self) -> None:
        clocks = self._clock_inputs(self.get_active_controls(), 0)
        self.switches = dict.fromkeys(self.switches, 0)
        self._transition(clocks, 0, [])

    def set_switch(self, name: str, value: int) -> None:
        if name == "KDP":
            self.kdp = 1 if value else 0
            return
        if name not in self.switches:
            raise KeyError(f"Unknown switch: {name}")
        clocks = self._clock_inputs(self.get_active_controls(), 0)
        self.switches[name] = 1 if value else 0
        self._transition(clocks, 0, [])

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
        clocks = self._clock_inputs(self.get_active_controls(), 0)
        self.jumpers[name] = position
        self._transition(clocks, 0, [])

    def toggle_jumper(self, name: str) -> str:
        if name not in JUMPER_OPTIONS:
            raise KeyError(f"Unknown jumper: {name}")
        opts = JUMPER_OPTIONS[name]
        nxt = opts[(opts.index(self.jumpers[name]) + 1) % len(opts)]
        self.set_jumper(name, nxt)
        return nxt

    def set_c_board_connected(self, connected: bool) -> None:
        clocks = self._clock_inputs(self.get_active_controls(), 0)
        self.c_board_connected = bool(connected)
        self._transition(clocks, 0, [])

    def press_clr(self) -> None:
        """Press master clear button CLR (C on A-board)."""
        self.uar = 0
        self.mir_word = 0
        self.cy = 0
        self.running = False
        self.last_p_fired = 0
        self.last_t4_bus_value = None
        self.last_t3_u18_bus_value = None
        self.last_cycle_phases = []
        self.stop_reason = "CLR"
        self._apply_mar_presets(self.get_active_controls(), 0)

    def power_reset(self) -> None:
        """Power-cycle the trainer box: clears all volatile state, preserves 2816 EEPROM.

        Per textbook Section 2.6.2 (p. 45), the 4 x 2816 EEPROM chips retain their
        stored microprogram across power off / power on.
        """
        saved_cm = list(self.cm)
        saved_labels = dict(self.cm_labels)
        self.__init__()
        self.cm = saved_cm
        self.cm_labels = saved_labels

    def press_k40(self) -> None:
        """Press K40 button on C-board -> forces uAR = 40H (QD* entry)."""
        if self.c_board_connected:
            self.uar = 0x40
            self._apply_mar_presets(self.get_active_controls(), 0)
            self.stop_reason = "K40"

    def press_intr(self) -> None:
        """Toggle/set manual interrupt switch on B-board."""
        clocks = self._clock_inputs(self.get_active_controls(), 0)
        self.intr = 0 if self.intr else 1
        self._transition(clocks, 0, [])

    def press_kqd(self) -> dict[str, Any]:
        """Press start/step button KQD (K on A-board).

        In single-step mode (KDP=1), executes exactly one T1-T2-T3-T4 CPU cycle
        and stops. In continuous mode (KDP=0), starts CR=1 and executes the first
        cycle immediately; subsequent cycles can be ticked by the server/UI timer
        or run_continuous().
        """
        self.running = True
        return self.step_cycle()

    # ------------------------------------------------------------------
    # Combinational Logic Evaluation (live board state between pulses)
    # ------------------------------------------------------------------

    def get_active_controls(self) -> ActiveControls:
        """Resolve which board drives the control bus based on A_TX8."""
        if self.jumpers["A_TX8"] == "vertical":
            # A-BOARD manual switches drive control bus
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

        # A_TX8 == "horizontal": A-board control outputs are tri-stated
        if not self.c_board_connected:
            return ActiveControls(source="NONE")

        # C-BOARD MIR drives the control bus (Equations on book p.43 / Fig 2-10, 2-11)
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

        return ActiveControls(
            source="C_BOARD",
            s3=(mir.s >> 3) & 1,
            s2=(mir.s >> 2) & 1,
            s1=(mir.s >> 1) & 1,
            s0=(mir.s >> 0) & 1,
            m=mir.m,
            cs=mir.cs,
            we=mir.we,
            cn=mir.cn,
            ldar=mir.ldar,
            ldpc=mir.ldpc,
            ld1=mir.ld1,
            ldr3=ldr3,
            ld3=mir.ld3,
            ldcy=mir.ldcy,
            ys1=(mir.ys >> 1) & 1,
            ys0=(mir.ys >> 0) & 1,
            sw_bus=1 if mir.b == 1 else 0,
            alu_bus=1 if mir.b == 3 else 0,
            pc_bus=1 if mir.b == 6 else 0,
            r0_bus=r0_bus,
            r1_bus=r1_bus,
            r2_bus=r2_bus,
            ldr0=ldr0,
            ldr1=ldr1,
            ldr2=ldr2,
            lddr1=1 if mir.a == 1 else 0,
            lddr2=1 if mir.a == 2 else 0,
            ldir=1 if mir.a == 3 else 0,
            dz=mir.dz,
            tj=mir.tj,
            p_field=mir.p,
            f0_bus=int(mir.p == 7 and self.jumpers["A_TX"] == "horizontal"),
        )

    def compute_alu(self, ctrl: ActiveControls | None = None, *, in_t4_pulse: bool = False) -> ALUResult:
        if ctrl is None:
            ctrl = self.get_active_controls()
        source = self.jumpers["B_TX2"]
        cn_in = ctrl.cn if source == "horizontal" else 0
        if source == "vertical":
            cn_in = int(in_t4_pulse or self.phase_high(4))
        return alu_8bit(self.dr1, self.dr2, ctrl.s_val, ctrl.m, cn_in)

    def _ram_selected(self, ctrl: ActiveControls) -> bool:
        return self.jumpers["B_TX10"] == "left" and bool(ctrl.cs)

    def compute_bus(
        self,
        ctrl: ActiveControls | None = None,
        *,
        in_t3_pulse: bool = False,
        in_t4_pulse: bool = False,
        alu_res: ALUResult | None = None,
    ) -> BusState:
        """Evaluate the 8-bit shared data bus (BUS7..BUS0) and detect contention."""
        if ctrl is None:
            ctrl = self.get_active_controls()
        in_t3_pulse = in_t3_pulse or self.phase_high(3)
        in_t4_pulse = in_t4_pulse or self.phase_high(4)
        if alu_res is None:
            alu_res = self.compute_alu(ctrl, in_t4_pulse=in_t4_pulse)

        drivers: list[tuple[str, int]] = []

        # SW -> BUS (A_TX9 left=always while SW_BUS=1; right=only during T4 pulse)
        if ctrl.sw_bus and (self.jumpers["A_TX9"] == "left" or in_t4_pulse):
            drivers.append(("SW", self.sw_byte))

        # ALU -> BUS (gated by B_TX1 vertical)
        if ctrl.alu_bus and self.jumpers["B_TX1"] == "vertical":
            drivers.append(("ALU", alu_res.f))

        # PC -> BUS (gated by B_TX12 vertical)
        if ctrl.pc_bus and self.jumpers["B_TX12"] == "vertical":
            drivers.append(("PC", self.pc))

        # R0/R1/R2 -> BUS (74LS299 disables output drivers when S1=S0=1 parallel load!)
        parallel_load_mode = (ctrl.ys1 == 1 and ctrl.ys0 == 1)
        if ctrl.r0_bus and not parallel_load_mode:
            drivers.append(("R0", self.r0))
        if ctrl.r1_bus and not parallel_load_mode:
            drivers.append(("R1", self.r1))
        if ctrl.r2_bus and not parallel_load_mode:
            drivers.append(("R2", self.r2))

        # U14 drives /CS = NOT(TX10 input), /WE = NOT(T3 AND WE).
        if self._ram_selected(ctrl) and not (in_t3_pulse and ctrl.we):
            drivers.append(("RAM", self.ram.data[self.ar & 0xFF]))

        # B_TX9 == "right": Fig 2-7 wires TX9 right pin to U14 pin 3 = /(T3 & WE).
        # Thus U18 (74LS244) drives AR onto BUS ONLY during T3 when WE == 1!
        # When WE == 0 (RAM read), /(T3 & WE) stays HIGH so U18 is tri-stated.
        if self.jumpers["B_TX9"] == "right" and in_t3_pulse and ctrl.we == 1:
            drivers.append(("AR(U18)", self.ar))

        # U9 drives the fixed byte while A15 (/P7) is selected and asserted.
        if ctrl.f0_bus:
            drivers.append(("VEC(F0H)", 0xF0))

        if not drivers:
            return BusState(value=0x00, drivers=[], contention=False, floating=True)

        if len(drivers) == 1:
            return BusState(
                value=drivers[0][1] & 0xFF,
                drivers=[drivers[0][0]],
                contention=False,
                floating=False,
            )

        # Multiple drivers active -> TTL wired-AND corruption & contention flag
        wired = 0xFF
        for _, v in drivers:
            wired &= (v & 0xFF)
        return BusState(
            value=wired,
            drivers=[d[0] for d in drivers],
            contention=True,
            floating=False,
        )

    # ------------------------------------------------------------------
    # Single CPU Cycle (T1 -> T2 -> T3 -> T4)
    # ------------------------------------------------------------------

    def _clock_inputs(self, ctrl: ActiveControls, phase: int) -> set[str]:
        """Levels on the actual clock pins, including the register load gates."""
        t2 = self.phase_high(2, phase)
        t3 = self.phase_high(3, phase)
        t4 = self.phase_high(4, phase)
        clocks = set()
        if self.c_board_connected:
            if t2:
                clocks.add("MIR")
            if t3:
                clocks.add("MAR")
        if ctrl.ldar and (t3 if self.jumpers["B_TX14"] == "left" else t4):
            clocks.add("AR")
        if t4:
            for name, enable in (("DR1", ctrl.lddr1), ("DR2", ctrl.lddr2),
                                 ("IR", ctrl.ldir and self.c_board_connected),
                                 ("R0", ctrl.ldr0), ("R1", ctrl.ldr1), ("R2", ctrl.ldr2),
                                 ("R3", ctrl.ldr3), ("PC", ctrl.ldpc), ("CY", ctrl.ldcy),
                                 ("INTR", ctrl.p_field == 7)):
                if enable:
                    clocks.add(name)
        return clocks

    def _sample_pins(self, ctrl: ActiveControls, phase: int) -> PinSample:
        alu = self.compute_alu(ctrl, in_t4_pulse=phase == 4)
        bus = self.compute_bus(ctrl, in_t3_pulse=phase == 3, in_t4_pulse=phase == 4, alu_res=alu)
        return PinSample(alu, bus, self.ar, self.dr1, self.dr2, self.cy)

    def _latch(self, rising: set[str], ctrl: ActiveControls, pins: PinSample,
               phase: int, events: list[str]) -> None:
        # All flip-flops on these edges sample the same pre-edge state.
        updates = {}
        data = pins.bus.value
        if "MIR" in rising:
            updates["mir_word"] = self.cm[self.uar]
        if "MAR" in rising:
            updates["uar"] = self.mir_word & 0x7F
        for name in ("DR1", "DR2", "IR"):
            if name in rising:
                updates[name.lower()] = data
        for name in ("R0", "R1", "R2"):
            if name in rising:
                value = getattr(self, name.lower())
                updates[name.lower()] = self._shift_74ls299(name, value, ctrl, phase, data)
        if "R0" in rising:
            updates["tl"] = self.r0 & 1
        if "R1" in rising and self.jumpers["B_TX13"] == "horizontal":
            updates["tl_left"] = self.r1 >> 7
        if "R3" in rising:
            updates["r3"] = (self.r3 + 1) & 0xFF if ctrl.ld3 else data
        if "AR" in rising:
            updates["ar"] = data if self.jumpers["B_TX11"] == "vertical" else (self.ar + 1) & 0xFF
        if "PC" in rising:
            updates["pc"] = data if ctrl.ld1 else (self.pc + 1) & 0xFF
        if "CY" in rising:
            updates["cy"] = pins.alu.carry_out
        if "INTR" in rising:
            # Model the clear operation shown at 58H using the /P7 strobe.
            updates["intr"] = 0
        for name, value in updates.items():
            setattr(self, name, value)
            events.append(f"{name.upper()} <= {value:02X}H")

    def _transition(self, previous: set[str], phase: int, events: list[str]
                    ) -> tuple[set[str], PinSample, PinSample]:
        """Settle a clock transition or a change of a switch at rest."""
        ctrl = self.get_active_controls()
        first = pins = self._sample_pins(ctrl, phase)
        last_write = None
        for _ in range(16):
            clocks = self._clock_inputs(ctrl, phase)
            if self._ram_selected(ctrl) and ctrl.we and self.phase_high(3, phase):
                write = (self.ar, pins.bus.value)
                if write != last_write:
                    self.ram.write(*write)
                    events.append(f"RAM[{self.ar:02X}H] <= {pins.bus.value:02X}H")
                    last_write = write
            rising = clocks - previous
            if not rising:
                break
            self._latch(rising, ctrl, pins, phase, events)
            # Loading MIR or IR can create new gated clock edges while T3/T4 is high.
            previous = clocks
            ctrl = self.get_active_controls()
            pins = self._sample_pins(ctrl, phase)
        self._apply_mar_presets(ctrl, phase)
        return clocks, first, pins

    def step_cycle(self) -> dict[str, Any]:
        """Advance one internal four-phase cycle, returning to idle between pulses."""
        self.cycle_count += 1
        self.t1_pulse_id += 1
        self.last_p_fired = 0
        self.last_t4_bus_value = None
        self.last_t3_u18_bus_value = None
        events: list[str] = []
        timing_phases: list[str] = []
        self.last_cycle_phases = []
        exec_uar = self.uar
        clocks = self._clock_inputs(self.get_active_controls(), 0)
        for phase in (1, 0, 2, 0, 3, 0, 4, 0):
            event_count = len(events)
            clocks, before, after = self._transition(clocks, phase, events)
            self.last_cycle_phases.append((before, after))
            if phase and len(events) != event_count:
                timing_phases.append(f"T{phase}")

        ctrl = self.get_active_controls()
        bus_t3 = self.last_cycle_phases[4][0].bus
        bus_t4 = self.last_cycle_phases[6][0].bus
        if self.jumpers["B_TX9"] == "right" and "AR(U18)" in bus_t3.drivers:
            self.last_t3_u18_bus_value = bus_t3.value
        if self.jumpers["A_TX9"] == "right" and "SW" in bus_t4.drivers:
            self.last_t4_bus_value = bus_t4.value
        if 1 <= ctrl.p_field <= 6:
            self.last_p_fired = ctrl.p_field
            events.append(f"P({ctrl.p_field}) -> uAR={self.uar:02X}H")

        # The stop logic is driven by the internal clock, before the output jumpers.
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

        signals = self._summarize_microcommands(ctrl)
        timing_str = "KQD(" + ("+".join(timing_phases) if timing_phases else "T1~T4") + ")"
        effective_bus = bus_t3 if self._ram_selected(ctrl) and ctrl.we else bus_t4

        # Record trace entry
        entry = {
            "cycle": self.cycle_count,
            "source": ctrl.source,
            "exec_uar": exec_uar if self.c_board_connected else None,
            "next_uar": self.uar if self.c_board_connected else None,
            "cm_label": self.cm_labels.get(exec_uar, "") if self.c_board_connected else "",
            "signals": signals,
            "timing": timing_str,
            "bus": effective_bus.value,
            "drivers": effective_bus.drivers,
            "contention": bus_t3.contention or bus_t4.contention,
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

    def _summarize_microcommands(self, ctrl: ActiveControls) -> list[str]:
        """Collect all active micro-command signals for experiment report logging."""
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
            sigs.append(f"YS1YS0={ctrl.ys1}{ctrl.ys0}")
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
            sigs.append(f"LD1={ctrl.ld1}")
            sigs.append("LDPC=1")
        if ctrl.ldr3:
            sigs.append(f"LD3={ctrl.ld3}")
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

    def _shift_74ls299(self, name: str, value: int, ctrl: ActiveControls, phase: int, bus: int) -> int:
        mode = ctrl.ys_val
        if mode == 0:
            return value
        if mode == 3:
            return bus
        right = mode == 1
        pin = f"{name}-{'SR' if right else 'SL'}"
        if self.jumpers[PATCH_JUMPERS[pin]] == "vertical":
            serial = value >> 7 if right else 0
        else:
            source = self.patch_wires.get(pin)
            serial = self._wire_level(source, ctrl, phase) if source else 0
        if right:
            return (serial << 7) | (value >> 1)
        return ((value << 1) & 0xFF) | serial

    # ------------------------------------------------------------------
    # Experiment Presets (Jumpers & Board Connection Only!)
    # ------------------------------------------------------------------

    def apply_experiment_preset(self, exp_num: int) -> None:
        """Configure exact board connections & jumpers specified in Chapter 3."""
        # Reset switches to clean 0 state and clear timing
        for k in self.switches:
            self.switches[k] = 0
        self.patch_wires.clear()

        # Baseline safe defaults for all 32 jumpers
        self.jumpers.update({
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
        })

        if exp_num == 1:
            # Exp 1: A+B, TX9=left, TX8=vertical, TX1/TX2=horizontal or vertical, KDP=1
            self.c_board_connected = False
            self.kdp = 1
        elif exp_num == 2:
            # Exp 2: A+B, A_TX8=vertical, B_TX2=horizontal(right), KDP=1
            self.c_board_connected = False
            self.kdp = 1
        elif exp_num == 3:
            # Exp 3: A+B, KDP=1, A_TX3/TX4=horiz, A_TX8=vert, B_TX9=left, B_TX11=vert
            self.c_board_connected = False
            self.kdp = 1
        elif exp_num == 4:
            # Exp 4: A+B, B_TX9=left, B_TX11=vert, A_TX8=vert, KDP=1
            self.c_board_connected = False
            self.kdp = 1
        elif exp_num == 5:
            # Exp 5: A+B+C, A_TX8=horizontal, A_TX3/TX4=vertical, KDP=1
            self.c_board_connected = True
            self.jumpers["A_TX"] = "horizontal"
            self.jumpers["A_TX8"] = "horizontal"
            self.jumpers["A_TX3"] = "vertical"
            self.jumpers["A_TX4"] = "vertical"
            self.kdp = 1
        elif exp_num == 6:
            # Exp 6: A+B+C, A_TX8=horizontal, A_TX3/TX4=vertical, KDP=1 (or 0 for continuous)
            self.c_board_connected = True
            self.jumpers["A_TX"] = "horizontal"
            self.jumpers["A_TX8"] = "horizontal"
            self.jumpers["A_TX3"] = "vertical"
            self.jumpers["A_TX4"] = "vertical"
            self.kdp = 1
        else:
            raise ValueError(f"Unknown experiment number: {exp_num}")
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
    # Full JSON State Snapshot for UI
    # ------------------------------------------------------------------

    def get_state(self) -> dict[str, Any]:
        ctrl = self.get_active_controls()
        alu_res = self.compute_alu(ctrl)
        bus = self.compute_bus(ctrl, in_t4_pulse=False, alu_res=alu_res)

        bus_led_val = bus.value
        freq_mode = self.freq_mode
        high_freq = freq_mode == "high"
        mir_decoded = decode_microinstruction(self.mir_word)

        # P6..P1 LEDs on C-board reflect MIR P-field (1..6)
        p_leds = {
            f"P{i}": (1 if (self.c_board_connected and ctrl.p_field == i) else 0)
            for i in range(1, 7)
        }

        return {
            "switches": dict(self.switches),
            "kdp": self.kdp,
            "sw_byte": self.sw_byte,
            "jumpers": dict(self.jumpers),
            "patch_wires": dict(self.patch_wires),
            "c_board_connected": self.c_board_connected,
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
                "cn4_bar": alu_res.cn4_bar,
                "cn8_bar": alu_res.cn8_bar,
                "carry_out": alu_res.carry_out,
                "desc": alu_res.desc,
            },
            "bus": {
                "value": bus.value,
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
                "OF": 1 if self.r3 == 0xFF else 0,
                "TL": self.tl,
                "TL-L": self.tl_left,
                "AR": self.ar,
                "PC": self.pc,
                "CY": self.cy,
                "INTR": self.intr,
                "uAR": self.uar,
                "IR": self.ir,
                "MIR": self.mir_word,
                "MIR_desc": mir_decoded.describe() if self.c_board_connected else "",
                "CM_label": self.cm_labels.get(self.uar & 0x7F, "") if self.c_board_connected else "",
            },
            "leds": {
                "BUS": bus_led_val,
                "DR1": self.dr1,
                "AR": self.ar,
                "PC": self.pc,
                "uAR": self.uar if self.c_board_connected else 0,
                "IR": self.ir if self.c_board_connected else 0,
                "TJ": ctrl.tj if self.c_board_connected else 0,
                "DZ": ctrl.dz if self.c_board_connected else 0,
                "CY": self.cy,
                "CN8": alu_res.carry_out,  # Lit when carry generated (Cn8_bar == 0)
                "INTR": self.intr,
                "P": p_leds,
            },
            "ram": self.ram.snapshot(),
            "ram_meta": {
                "last_written": self.ram.last_written_addr,
                "last_read": self.ram.last_read_addr,
            },
            "trace": self.trace[-40:],
        }
