"""Complete 3-board Computer Organization Trainer Machine (A-BOARD, B-BOARD, C-BOARD).

Faithfully models:
- A-BOARD: Control switches, 74LS138/139 decoders, SW7..SW0, timing generator (T1..T4),
           KDP/KQD/CLR buttons, TX1/TX2/TX3/TX4/TX8/TX9/TX jumpers, display LEDs.
- B-BOARD: Dual DM74LS181N ALU, DR1/DR2 (74LS273), R0/R1/R2 (74LS299), R3 (74LS161x2),
           CY (74LS74), M2114x2 256x8 SRAM, AR (74LS161x2), PC (74LS161x2), INTR,
           TX1/TX2/TX9/TX10/TX11/TX12/TX14 jumpers, LEDs.
- C-BOARD: 4x2816 Control Memory (128x32), MIR (74LS273x4), uAR/MAR (74LS74x4),
           IR (74LS273), P(1)..P(6) branch logic, K40 button, TX1..TX7 jumpers, LEDs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .alu import ALUResult, alu_8bit
from .memory import MainMemory
from .microcode import (
    MicroInstruction,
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

# Valid jumper options
JUMPER_OPTIONS: dict[str, tuple[str, str]] = {
    # A-BOARD
    "A_TX1": ("vertical", "horizontal"),   # vertical=low freq, horizontal=high freq
    "A_TX2": ("vertical", "horizontal"),   # vertical=low freq, horizontal=high freq
    "A_TX3": ("vertical", "horizontal"),   # DZ: vertical=enabled, horizontal=disabled(GND)
    "A_TX4": ("vertical", "horizontal"),   # TJ: vertical=enabled, horizontal=disabled(GND)
    "A_TX8": ("vertical", "horizontal"),   # vertical=A-board manual, horizontal=C-board microprogram
    "A_TX9": ("left", "right"),            # SW->BUS: left=continuous, right=T4-gated pulse
    "A_TX":  ("vertical", "horizontal"),   # BUS LEDs enable: vertical=on, horizontal=off
    # B-BOARD
    "B_TX1":  ("vertical", "horizontal"),  # ALU->BUS: vertical=controlled, horizontal=disabled(+5V)
    "B_TX2":  ("horizontal", "vertical"),  # ALU CN: horizontal=CN switch, vertical=T4 clock
    "B_TX9":  ("left", "right"),           # U18 AR->BUS: left=disabled(+5V), right=enabled(GND)
    "B_TX10": ("left", "right"),           # RAM CS: left=controlled by CS, right=always selected(GND)
    "B_TX11": ("vertical", "horizontal"),  # AR mode: vertical=parallel load, horizontal=count +1
    "B_TX12": ("vertical", "horizontal"),  # PC->BUS: vertical=controlled, horizontal=disabled(+5V)
    "B_TX14": ("right", "left"),           # AR clock: right=T4, left=T3
    # C-BOARD (MAR direct-set branch jumpers)
    "C_TX4": ("vertical", "horizontal"),   # MAR3 branch enable (vertical=connected)
    "C_TX5": ("vertical", "horizontal"),   # MAR2 branch enable
    "C_TX6": ("vertical", "horizontal"),   # MAR1 branch enable
    "C_TX7": ("vertical", "horizontal"),   # MAR0 branch enable
}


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


class TrainerMachine:
    """Full state & cycle-accurate T1-T2-T3-T4 simulation of the 3-board lab trainer."""

    def __init__(self) -> None:
        # Switches on A-board (0 = popped out / low, 1 = latched in / high)
        self.switches: dict[str, int] = {
            name: 0
            for name in (*CONTROL_SWITCH_NAMES, *ENCODER_SWITCH_NAMES, *DATA_SWITCH_NAMES)
        }
        self.kdp: int = 1  # Single-step by default (1=single-step, 0=continuous)

        # Jumpers (defaults match Experiment 1 ready state on A+B boards)
        self.jumpers: dict[str, str] = {
            "A_TX1": "vertical",
            "A_TX2": "vertical",
            "A_TX3": "horizontal",
            "A_TX4": "horizontal",
            "A_TX8": "vertical",
            "A_TX9": "left",
            "A_TX":  "vertical",
            "B_TX1":  "vertical",
            "B_TX2":  "horizontal",
            "B_TX9":  "left",
            "B_TX10": "left",
            "B_TX11": "vertical",
            "B_TX12": "vertical",
            "B_TX14": "right",
            "C_TX4": "vertical",
            "C_TX5": "vertical",
            "C_TX6": "vertical",
            "C_TX7": "vertical",
        }

        # Board connectivity (Exp 1-4: A+B; Exp 5-6: A+B+C)
        self.c_board_connected: bool = False

        # B-board registers & memory
        self.dr1: int = 0
        self.dr2: int = 0
        self.r0: int = 0
        self.r1: int = 0
        self.r2: int = 0
        self.r3: int = 0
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
        self.stop_reason: str = "IDLE"
        self.trace: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    # Switch / Jumper / Button controls
    # ------------------------------------------------------------------

    @property
    def sw_byte(self) -> int:
        val = 0
        for i in range(8):
            val |= (self.switches[f"SW{i}"] & 1) << i
        return val

    def set_sw_byte(self, value: int) -> None:
        value &= 0xFF
        for i in range(8):
            self.switches[f"SW{i}"] = (value >> i) & 1

    def set_switch(self, name: str, value: int) -> None:
        if name == "KDP":
            self.kdp = 1 if value else 0
            return
        if name not in self.switches:
            raise KeyError(f"Unknown switch: {name}")
        self.switches[name] = 1 if value else 0

    def toggle_switch(self, name: str) -> int:
        if name == "KDP":
            self.kdp = 0 if self.kdp else 1
            return self.kdp
        if name not in self.switches:
            raise KeyError(f"Unknown switch: {name}")
        self.switches[name] = 0 if self.switches[name] else 1
        return self.switches[name]

    def set_jumper(self, name: str, position: str) -> None:
        if name not in JUMPER_OPTIONS:
            raise KeyError(f"Unknown jumper: {name}")
        if position not in JUMPER_OPTIONS[name]:
            raise ValueError(f"Invalid position {position!r} for {name}")
        self.jumpers[name] = position

    def toggle_jumper(self, name: str) -> str:
        if name not in JUMPER_OPTIONS:
            raise KeyError(f"Unknown jumper: {name}")
        opts = JUMPER_OPTIONS[name]
        nxt = opts[1] if self.jumpers[name] == opts[0] else opts[0]
        self.jumpers[name] = nxt
        return nxt

    def set_c_board_connected(self, connected: bool) -> None:
        self.c_board_connected = bool(connected)

    def press_clr(self) -> None:
        """Press master clear button CLR (C on A-board)."""
        self.uar = 0
        self.mir_word = 0
        self.cy = 0
        self.running = False
        self.last_p_fired = 0
        self.last_t4_bus_value = None
        self.last_t3_u18_bus_value = None
        self.stop_reason = "CLR"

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
            self.stop_reason = "K40"

    def press_intr(self) -> None:
        """Toggle/set manual interrupt switch on B-board."""
        self.intr = 0 if self.intr else 1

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
            f0_bus=1 if mir.p == 9 else 0,
        )

    def compute_alu(self, ctrl: ActiveControls | None = None) -> ALUResult:
        if ctrl is None:
            ctrl = self.get_active_controls()
        # B_TX2="vertical" connects CN to T4 clock (reads as 0 at rest, toggles on scope)
        cn_in = 0 if self.jumpers["B_TX2"] == "vertical" else ctrl.cn
        return alu_8bit(self.dr1, self.dr2, ctrl.s_val, ctrl.m, cn_in)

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
        if alu_res is None:
            alu_res = self.compute_alu(ctrl)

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

        # RAM -> BUS (when CS active and WE == 0)
        ram_cs = (ctrl.cs == 1) or (self.jumpers["B_TX10"] == "right")
        if ram_cs and ctrl.we == 0:
            drivers.append(("RAM", self.ram.data[self.ar & 0xFF]))

        # B_TX9 == "right": Fig 2-7 wires TX9 right pin to U14 pin 3 = /(T3 & WE).
        # Thus U18 (74LS244) drives AR onto BUS ONLY during T3 when WE == 1!
        # When WE == 0 (RAM read), /(T3 & WE) stays HIGH so U18 is tri-stated.
        if self.jumpers["B_TX9"] == "right" and in_t3_pulse and ctrl.we == 1:
            drivers.append(("AR(U18)", self.ar))

        # Interrupt vector F0H -> BUS (microaddress 5FH)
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

    def step_cycle(self) -> dict[str, Any]:
        """Execute one complete T1 -> T2 -> T3 -> T4 timing cycle."""
        self.cycle_count += 1
        self.t1_pulse_id += 1
        self.last_p_fired = 0
        self.last_t4_bus_value = None
        self.last_t3_u18_bus_value = None
        events: list[str] = []
        timing_phases: list[str] = []

        # === T1: Start timing pulse ===
        exec_uar = self.uar

        # === T2: C-board latches MIR = CM[uAR] ===
        if self.c_board_connected:
            self.mir_word = self.cm[self.uar & 0x7F] & 0xFFFFFFFF

        ctrl = self.get_active_controls()
        alu_res = self.compute_alu(ctrl)

        # === T3: C-board loads sequential next uAR; RAM Write; AR if B_TX14==T3 ===
        if self.c_board_connected:
            mir = decode_microinstruction(self.mir_word)
            self.uar = mir.next_addr & 0x7F

        bus_t3 = self.compute_bus(ctrl, in_t3_pulse=True, in_t4_pulse=False, alu_res=alu_res)
        if self.jumpers["B_TX9"] == "right" and ctrl.we == 1:
            self.last_t3_u18_bus_value = bus_t3.value

        # RAM write happens strictly on T3 (U14 NANDs T3 & WE -> M2114 /WE).
        # If A_TX9=="right", SW->BUS only drives on T4 and is NOT yet on BUS at T3!
        ram_cs = (ctrl.cs == 1) or (self.jumpers["B_TX10"] == "right")
        if ram_cs and ctrl.we == 1:
            self.ram.write(self.ar, bus_t3.value)
            timing_phases.append("T3(RAM写)")
            events.append(f"RAM[{self.ar:02X}H] <= {bus_t3.value:02X}H")

        # AR update at T3 if B_TX14 == "left"
        if self.jumpers["B_TX14"] == "left" and ctrl.ldar:
            timing_phases.append("T3(AR)")
            if self.jumpers["B_TX11"] == "vertical":
                self.ar = bus_t3.value & 0xFF
                events.append(f"AR <= {self.ar:02X}H (T3)")
            else:
                self.ar = (self.ar + 1) & 0xFF
                events.append(f"AR <= {self.ar:02X}H (+1,T3)")

        # === T4: Simultaneous edge-triggered register updates ===
        # Recompute bus with in_t4_pulse=True (handles A_TX9="right" T4-gated SW->BUS)
        bus_t4 = self.compute_bus(ctrl, in_t3_pulse=False, in_t4_pulse=True, alu_res=alu_res)
        if ctrl.sw_bus and self.jumpers["A_TX9"] == "right":
            self.last_t4_bus_value = bus_t4.value

        # Sample next register values simultaneously before committing
        new_dr1 = self.dr1
        new_dr2 = self.dr2
        new_ir = self.ir
        new_r0 = self.r0
        new_r1 = self.r1
        new_r2 = self.r2
        new_r3 = self.r3
        new_ar = self.ar
        new_pc = self.pc
        new_cy = self.cy
        new_intr = self.intr
        t4_latched = False

        if ctrl.lddr1:
            new_dr1 = bus_t4.value
            events.append(f"DR1 <= {new_dr1:02X}H")
            t4_latched = True
        if ctrl.lddr2:
            new_dr2 = bus_t4.value
            events.append(f"DR2 <= {new_dr2:02X}H")
            t4_latched = True
        if ctrl.ldir and self.c_board_connected:
            new_ir = bus_t4.value
            events.append(f"IR <= {new_ir:02X}H")
            t4_latched = True

        ys = ctrl.ys_val
        if ctrl.ldr0:
            new_r0 = self._apply_74ls299(self.r0, ys, bus_t4.value)
            events.append(f"R0 <= {new_r0:02X}H")
            t4_latched = True
        if ctrl.ldr1:
            new_r1 = self._apply_74ls299(self.r1, ys, bus_t4.value)
            events.append(f"R1 <= {new_r1:02X}H")
            t4_latched = True
        if ctrl.ldr2:
            new_r2 = self._apply_74ls299(self.r2, ys, bus_t4.value)
            events.append(f"R2 <= {new_r2:02X}H")
            t4_latched = True

        if ctrl.ldr3:
            new_r3 = ((self.r3 + 1) & 0xFF) if ctrl.ld3 else bus_t4.value
            events.append(f"R3 <= {new_r3:02X}H")
            t4_latched = True

        if self.jumpers["B_TX14"] == "right" and ctrl.ldar:
            t4_latched = True
            if self.jumpers["B_TX11"] == "vertical":
                new_ar = bus_t4.value
                events.append(f"AR <= {new_ar:02X}H")
            else:
                new_ar = (self.ar + 1) & 0xFF
                events.append(f"AR <= {new_ar:02X}H (+1)")

        if ctrl.ldpc:
            t4_latched = True
            if ctrl.ld1:
                new_pc = bus_t4.value
                events.append(f"PC <= {new_pc:02X}H")
            else:
                new_pc = (self.pc + 1) & 0xFF
                events.append(f"PC <= {new_pc:02X}H (+1)")

        if ctrl.ldcy:
            new_cy = alu_res.carry_out
            events.append(f"CY <= {new_cy}")
            t4_latched = True

        if ctrl.p_field == 7:
            new_intr = 0
            events.append("INTR <= 0")
            t4_latched = True

        if t4_latched:
            timing_phases.append("T4")

        # Commit T4 register updates
        self.dr1 = new_dr1 & 0xFF
        self.dr2 = new_dr2 & 0xFF
        self.ir = new_ir & 0xFF
        self.r0 = new_r0 & 0xFF
        self.r1 = new_r1 & 0xFF
        self.r2 = new_r2 & 0xFF
        self.r3 = new_r3 & 0xFF
        self.ar = new_ar & 0xFF
        self.pc = new_pc & 0xFF
        self.cy = new_cy & 1
        self.intr = new_intr & 1

        # === T4 Branch Logic on C-BOARD (P(1)..P(6), book p.47) ===
        if self.c_board_connected and ctrl.source == "C_BOARD":
            p = ctrl.p_field
            if 1 <= p <= 6:
                self.last_p_fired = p
            or_mask = 0
            # MS3 -> MAR3 (C_TX4)
            if self.jumpers["C_TX4"] == "vertical":
                if (p == 1 and ((self.ir >> 7) & 1)) or (p == 3 and self.cy):
                    or_mask |= 0x08
            # MS2 -> MAR2 (C_TX5)
            if self.jumpers["C_TX5"] == "vertical":
                of_or_intr = 1 if (self.r3 == 0xFF or self.intr == 1) else 0
                if (p == 1 and ((self.ir >> 6) & 1)) or (p == 6 and of_or_intr):
                    or_mask |= 0x04
            # MS1 -> MAR1 (C_TX6)
            if self.jumpers["C_TX6"] == "vertical":
                if (
                    (p == 1 and ((self.ir >> 5) & 1))
                    or (p == 2 and ((self.ir >> 3) & 1))
                    or (p == 4 and ((self.ir >> 1) & 1))
                    or (p == 5 and (self.r1 & 1))
                ):
                    or_mask |= 0x02
            # MS0 -> MAR0 (C_TX7)
            if self.jumpers["C_TX7"] == "vertical":
                if (
                    (p == 1 and ((self.ir >> 4) & 1))
                    or (p == 2 and ((self.ir >> 2) & 1))
                    or (p == 4 and ((self.ir >> 0) & 1))
                ):
                    or_mask |= 0x01

            if or_mask:
                self.uar = (self.uar | or_mask) & 0x7F
            if 1 <= p <= 6:
                events.append(f"P({p}) -> uAR={self.uar:02X}H")

        # === Stop Condition (Table 2-11, book p.40) ===
        if self.kdp == 1:
            self.running = False
            self.stop_reason = "KDP_SINGLE_STEP"
        elif self.jumpers["A_TX4"] == "vertical" and ctrl.tj == 1:
            self.running = False
            self.stop_reason = "TJ_HALT"
        elif self.jumpers["A_TX3"] == "vertical" and ctrl.dz == 1:
            self.running = False
            self.stop_reason = "DZ_SINGLE_INSTR"
        else:
            self.stop_reason = "RUNNING"

        # Build complete micro-command & timing snapshot for lab reports (Exp 2/4)
        signals = self._summarize_microcommands(ctrl)
        timing_str = "KQD(" + ("+".join(timing_phases) if timing_phases else "T1~T4") + ")"
        effective_bus = bus_t3 if (ram_cs and ctrl.we == 1 and bus_t4.floating) else bus_t4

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
                "R0": self.r0, "R1": self.r1, "R2": self.r2,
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

    @staticmethod
    def _apply_74ls299(val: int, ys: int, bus: int) -> int:
        if ys == 0:
            return val & 0xFF
        if ys == 1:  # Right shift (serial in = 0, or arithmetic? hardware serial pin grounded = 0)
            return (val >> 1) & 0xFF
        if ys == 2:  # Left shift
            return (val << 1) & 0xFF
        return bus & 0xFF  # ys == 3: Parallel load

    # ------------------------------------------------------------------
    # Experiment Presets (Jumpers & Board Connection Only!)
    # ------------------------------------------------------------------

    def apply_experiment_preset(self, exp_num: int) -> None:
        """Configure exact board connections & jumpers specified in Chapter 3."""
        # Reset switches to clean 0 state and clear timing
        for k in self.switches:
            self.switches[k] = 0
        self.press_clr()

        # Baseline safe jumpers
        self.jumpers.update({
            "A_TX1": "vertical",
            "A_TX2": "vertical",
            "A_TX3": "horizontal",
            "A_TX4": "horizontal",
            "A_TX8": "vertical",
            "A_TX9": "left",
            "A_TX":  "vertical",
            "B_TX1":  "vertical",
            "B_TX2":  "horizontal",
            "B_TX9":  "left",
            "B_TX10": "left",
            "B_TX11": "vertical",
            "B_TX12": "vertical",
            "B_TX14": "right",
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
            self.jumpers["A_TX8"] = "horizontal"
            self.jumpers["A_TX3"] = "vertical"
            self.jumpers["A_TX4"] = "vertical"
            self.kdp = 1
        elif exp_num == 6:
            # Exp 6: A+B+C, A_TX8=horizontal, A_TX3/TX4=vertical, KDP=1 (or 0 for continuous)
            self.c_board_connected = True
            self.jumpers["A_TX8"] = "horizontal"
            self.jumpers["A_TX3"] = "vertical"
            self.jumpers["A_TX4"] = "vertical"
            self.kdp = 1
        else:
            raise ValueError(f"Unknown experiment number: {exp_num}")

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

        bus_led_val = bus.value if self.jumpers["A_TX"] == "vertical" else 0
        high_freq = (
            self.jumpers["A_TX1"] == "horizontal"
            and self.jumpers["A_TX2"] == "horizontal"
        )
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
            "c_board_connected": self.c_board_connected,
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
                "R0": self.r0,
                "R1": self.r1,
                "R2": self.r2,
                "R3": self.r3,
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
