"""32-bit horizontal microinstruction format & factory 图2-13 EEPROM ROM (4 x 2816).

Bit layout (Tables 2-12 to 2-17, book pp. 42-43):
  31..28 : S3 S2 S1 S0   (ALU select)
  27     : M             (ALU mode: 0=arith, 1=logic)
  26     : CS            (RAM chip select)
  25     : WE            (RAM write enable: 1=write, 0=read)
  24     : DZ            (Single-instruction stop flag)
  23..22 : A field       (00=NOP, 01=LDDR1, 10=LDDR2, 11=LDIR)
  21..19 : B field       (000=NOP, 001=SW->BUS, 010=R2->BUS, 011=ALU->BUS,
                          100=Rs->BUS, 101=Rd->BUS, 110=PC->BUS)
  18     : LDRi          (Load Rd register selected by IR[1:0])
  17     : LDAR          (Load / count AR)
  16     : LD1           (PC mode: 1=load, 0=count)
  15..14 : YS1 YS0       (R0..R2 mode: 00=hold, 01=shr, 10=shl, 11=load)
  13     : TJ            (Halt / console stop flag)
  12     : LD3           (R3 mode: 0=load, 1=count)
  11..8  : P field       (0=NOP, 1=P1..7=P7, 8=LDR1', 9..12=P9..P12,
                          13=LDPC, 14=CN, 15=LDR3')
  7      : LDCY          (Latch carry flag CY)
  6..0   : NEXT_uAR      (7-bit sequential next microaddress)
"""

from __future__ import annotations

from dataclasses import dataclass

A_NAMES = {0: "NOP", 1: "LDDR1", 2: "LDDR2", 3: "LDIR"}
B_NAMES = {
    0: "NOP",
    1: "SW->BUS",
    2: "R2->BUS",
    3: "ALU->BUS",
    4: "Rs->BUS",
    5: "Rd->BUS",
    6: "PC->BUS",
    7: "NOP",
}
P_NAMES = {
    0: "NOP",
    1: "P(1)",
    2: "P(2)",
    3: "P(3)",
    4: "P(4)",
    5: "P(5)",
    6: "P(6)",
    7: "P(7)",
    8: "LDR1'",
    9: "P9",
    10: "P10",
    11: "P11",
    12: "P12",
    13: "LDPC",
    14: "CN",
    15: "LDR3'",
}
YS_NAMES = {0: "HOLD", 1: "SHR", 2: "SHL", 3: "LOAD"}


@dataclass(frozen=True)
class MicroInstruction:
    word: int
    s: int
    m: int
    cs: int
    we: int
    dz: int
    a: int
    b: int
    ldri: int
    ldar: int
    ld1: int
    ys: int
    tj: int
    ld3: int
    p: int
    ldcy: int
    next_addr: int

    @property
    def cn(self) -> int:
        return 1 if self.p == 14 else 0

    @property
    def ldpc(self) -> int:
        return 1 if self.p == 13 else 0

    @property
    def ldr1_force(self) -> int:
        return 1 if self.p == 8 else 0

    @property
    def ldr3_force(self) -> int:
        return 1 if self.p == 15 else 0

    def to_bytes_4(self) -> tuple[int, int, int, int]:
        """Return (chip1_CM31_24, chip2_CM23_16, chip3_CM15_8, chip4_CM7_0)."""
        return (
            (self.word >> 24) & 0xFF,
            (self.word >> 16) & 0xFF,
            (self.word >> 8) & 0xFF,
            self.word & 0xFF,
        )

    def describe(self) -> str:
        parts: list[str] = []
        if self.b != 0:
            parts.append(B_NAMES.get(self.b, "?"))
        if self.cs:
            parts.append("BUS->RAM" if self.we else "RAM->BUS")
        if self.b == 3:
            parts.append(f"ALU(S={self.s:04b},M={self.m},CN={self.cn})")
        if self.a != 0:
            parts.append(A_NAMES[self.a])
        if self.ldri:
            parts.append(f"LDRi({YS_NAMES[self.ys]})")
        if self.ldar:
            parts.append("LDAR")
        if self.ldpc:
            parts.append("BUS->PC" if self.ld1 else "PC+1")
        if self.ldr3_force:
            parts.append("R3+1" if self.ld3 else "BUS->R3")
        if self.ldcy:
            parts.append("LDCY")
        if 1 <= self.p <= 12:
            parts.append(P_NAMES[self.p])
        if self.tj:
            parts.append("TJ")
        if self.dz:
            parts.append("DZ")
        if not parts:
            parts.append("NOP")
        return ", ".join(parts) + f" -> {self.next_addr:02X}H"


def encode_microinstruction(
    *,
    s: int = 0,
    m: int = 0,
    cs: int = 0,
    we: int = 0,
    dz: int = 0,
    a: int = 0,
    b: int = 0,
    ldri: int = 0,
    ldar: int = 0,
    ld1: int = 0,
    ys: int = 0,
    tj: int = 0,
    ld3: int = 0,
    p: int = 0,
    ldcy: int = 0,
    next_addr: int = 0,
) -> int:
    """Pack microinstruction fields into a 32-bit unsigned integer."""
    word = 0
    word |= (s & 0xF) << 28
    word |= (m & 1) << 27
    word |= (cs & 1) << 26
    word |= (we & 1) << 25
    word |= (dz & 1) << 24
    word |= (a & 0x3) << 22
    word |= (b & 0x7) << 19
    word |= (ldri & 1) << 18
    word |= (ldar & 1) << 17
    word |= (ld1 & 1) << 16
    word |= (ys & 0x3) << 14
    word |= (tj & 1) << 13
    word |= (ld3 & 1) << 12
    word |= (p & 0xF) << 8
    word |= (ldcy & 1) << 7
    word |= next_addr & 0x7F
    return word


def decode_microinstruction(word: int) -> MicroInstruction:
    word &= 0xFFFFFFFF
    return MicroInstruction(
        word=word,
        s=(word >> 28) & 0xF,
        m=(word >> 27) & 1,
        cs=(word >> 26) & 1,
        we=(word >> 25) & 1,
        dz=(word >> 24) & 1,
        a=(word >> 22) & 0x3,
        b=(word >> 19) & 0x7,
        ldri=(word >> 18) & 1,
        ldar=(word >> 17) & 1,
        ld1=(word >> 16) & 1,
        ys=(word >> 14) & 0x3,
        tj=(word >> 13) & 1,
        ld3=(word >> 12) & 1,
        p=(word >> 8) & 0xF,
        ldcy=(word >> 7) & 1,
        next_addr=word & 0x7F,
    )


def build_factory_microprogram() -> tuple[list[int], dict[int, str]]:
    """Build the 128 x 32-bit Control Memory (CM) matching Figure 2-13 (p.48).

    Returns:
        (cm, labels): 128-entry list of 32-bit words and human-readable labels per address.
    """
    cm = [0] * 128
    labels: dict[int, str] = {}

    def put(addr: int, label: str, **kwargs: int) -> None:
        cm[addr & 0x7F] = encode_microinstruction(**kwargs)
        labels[addr & 0x7F] = label

    # --- Console KT entry (00H..03H, 50H..53H, 58H) ---
    put(0x00, "KT: SW->BUS->IR", b=1, a=3, tj=1, next_addr=0x01)
    put(0x01, "KT: SW->BUS->PC", b=1, ld1=1, p=13, next_addr=0x02)
    put(0x02, "KT: PC->BUS->AR", b=6, ldar=1, tj=1, next_addr=0x03)
    put(0x03, "KT: SW->BUS->DR1, P(4)", b=1, a=1, tj=1, p=4, next_addr=0x50)

    put(0x50, "QD(00): DR1->BUS->PC", s=0x0, m=0, b=3, ld1=1, p=13, next_addr=0x58)
    put(0x58, "QD: 0->INTR -> Fetch", p=7, next_addr=0x57)
    put(0x51, "CM(01): (DR1)-1->DR1", s=0xF, m=0, b=3, a=1, next_addr=0x51)
    put(0x52, "RM(10): RAM->BUS->DR1, PC+1", cs=1, we=0, a=1, ld1=0, p=13, next_addr=0x02)
    put(0x53, "WM(11): DR1->BUS->RAM, PC+1", s=0x0, m=0, b=3, cs=1, we=1, ld1=0, p=13, next_addr=0x02)

    # --- Public instruction fetch & interrupt check (55H, 5BH, 57H, 56H, 40H) ---
    put(0x55, "公操作: 判中断 P(6)", p=6, next_addr=0x5B)
    put(0x5B, "无中断 -> 取指", next_addr=0x57)
    put(0x5F, "中断: /P7 经 U9 送 F0H->AR", p=7, ldar=1, next_addr=0x5E)
    put(0x5E, "中断: PC->RAM", b=6, cs=1, we=1, next_addr=0x5D)
    put(0x5D, "中断: SW->PC", b=1, ld1=1, p=13, next_addr=0x57)

    put(0x57, "取指1: PC->AR, PC+1", b=6, ldar=1, ld1=0, p=13, next_addr=0x56)
    put(0x56, "取指2: RAM->IR, P(1)", cs=1, we=0, a=3, p=1, next_addr=0x10)
    put(0x40, "QD*(K40): SW->IR, P(1)", b=1, a=3, p=1, next_addr=0x10)

    # --- Double-word addressing modes (X=00..11 -> 10H..13H) ---
    # X=00 Direct: E = D
    put(0x10, "X=00直接: PC->AR, PC+1", b=6, ldar=1, ld1=0, p=13, next_addr=0x04)
    put(0x04, "X=00: RAM->DR2 (取D)", cs=1, we=0, a=2, next_addr=0x24)
    put(0x24, "X=00: DR2->AR, P(2)", s=0xA, m=1, b=3, ldar=1, p=2, next_addr=0x20)

    # X=01 Indirect: E = (D)
    put(0x11, "X=01间址: PC->AR, PC+1", b=6, ldar=1, ld1=0, p=13, next_addr=0x05)
    put(0x05, "X=01: RAM->DR2 (取D)", cs=1, we=0, a=2, next_addr=0x25)
    put(0x25, "X=01: DR2->AR", s=0xA, m=1, b=3, ldar=1, next_addr=0x28)
    put(0x28, "X=01: RAM->DR2 (取(D))", cs=1, we=0, a=2, next_addr=0x2B)
    put(0x2B, "X=01: DR2->AR, P(2)", s=0xA, m=1, b=3, ldar=1, p=2, next_addr=0x20)

    # X=10 Indexed: E = (R2) + D
    put(0x12, "X=10变址: PC->AR, PC+1", b=6, ldar=1, ld1=0, p=13, next_addr=0x06)
    put(0x06, "X=10: RAM->DR2 (取D)", cs=1, we=0, a=2, next_addr=0x26)
    put(0x26, "X=10: R2->DR1", b=2, a=1, next_addr=0x29)
    put(0x29, "X=10: DR1+DR2->AR,DR2, P(2)", s=0x9, m=0, b=3, ldar=1, a=2, p=2, next_addr=0x20)

    # X=11 Relative: E = (PC) + D
    put(0x13, "X=11相对: PC->AR, PC+1", b=6, ldar=1, ld1=0, p=13, next_addr=0x07)
    put(0x07, "X=11: RAM->DR2 (取D)", cs=1, we=0, a=2, next_addr=0x27)
    put(0x27, "X=11: PC->DR1", b=6, a=1, next_addr=0x2A)
    put(0x2A, "X=11: DR1+DR2->AR,DR2, P(2)", s=0x9, m=0, b=3, ldar=1, a=2, p=2, next_addr=0x20)

    # --- Double-word memory/jump execution (20H..23H, 54H, 5CH) ---
    put(0x20, "LAD: RAM->Rd", cs=1, we=0, ldri=1, ys=3, dz=1, next_addr=0x55)
    put(0x21, "STA: Rd->RAM", b=5, cs=1, we=1, dz=1, next_addr=0x55)
    put(0x22, "JMP: DR2->PC", s=0xA, m=1, b=3, ld1=1, p=13, dz=1, next_addr=0x55)
    put(0x23, "JC: 判Cy P(3)", p=3, next_addr=0x54)
    put(0x54, "JC(Cy=0): NOP", dz=1, next_addr=0x55)
    put(0x5C, "JC(Cy=1): DR2->PC", s=0xA, m=1, b=3, ld1=1, p=13, dz=1, next_addr=0x55)

    # --- Immediate & single-word instructions (14H..1EH) ---
    # LDI DATA, Rd (0100 ** Rd)
    put(0x14, "LDI: PC->AR, PC+1", b=6, ldar=1, ld1=0, p=13, next_addr=0x08)
    put(0x08, "LDI: RAM->Rd", cs=1, we=0, ldri=1, ys=3, dz=1, next_addr=0x55)

    # RAR Rd (0101 ** Rd)
    put(0x15, "RAR: 右移 Rd", ldri=1, ys=1, dz=1, next_addr=0x55)

    # RAL Rd (0110 ** Rd)
    put(0x16, "RAL: 左移 Rd", ldri=1, ys=2, dz=1, next_addr=0x55)

    # HLT (0111 ****)
    put(0x17, "HLT: 停机 TJ", tj=1, dz=1, next_addr=0x55)

    # OUT Rd (1000 ** Rd)
    put(0x18, "OUT: Rd->DR2", b=5, a=2, dz=1, next_addr=0x55)

    # MOV Rs, Rd (1001 Rs Rd)
    put(0x19, "MOV: Rs->DR2", b=4, a=2, next_addr=0x09)
    put(0x09, "MOV: DR2->Rd", s=0xA, m=1, b=3, ldri=1, ys=3, dz=1, next_addr=0x55)

    # INC Rd (1010 ** Rd)
    put(0x1A, "INC: Rd->DR1", b=5, a=1, next_addr=0x0A)
    put(0x0A, "INC: DR1+1->Rd, LDCY", s=0x0, m=0, p=14, b=3, ldri=1, ys=3, ldcy=1, dz=1, next_addr=0x55)

    # COM Rd (1011 ** Rd)
    put(0x1B, "COM: Rd->DR2", b=5, a=2, next_addr=0x0B)
    put(0x0B, "COM: ~DR2->Rd", s=0x5, m=1, b=3, ldri=1, ys=3, dz=1, next_addr=0x55)

    # AND Rs, Rd (1100 Rs Rd)
    put(0x1C, "AND: Rs->DR2", b=4, a=2, next_addr=0x0C)
    put(0x0C, "AND: Rd->DR1", b=5, a=1, next_addr=0x2C)
    put(0x2C, "AND: DR1&DR2->Rd", s=0xB, m=1, b=3, ldri=1, ys=3, dz=1, next_addr=0x55)

    # ADD Rs, Rd (1101 Rs Rd)
    put(0x1D, "ADD: Rs->DR2", b=4, a=2, next_addr=0x0D)
    put(0x0D, "ADD: Rd->DR1", b=5, a=1, next_addr=0x2D)
    put(0x2D, "ADD: DR1+DR2->Rd, LDCY", s=0x9, m=0, b=3, ldri=1, ys=3, ldcy=1, dz=1, next_addr=0x55)

    # SUB Rs, Rd (1110 Rs Rd): (Rs) - (Rd) -> Rd per Table 2-3
    put(0x1E, "SUB: Rs->DR1", b=4, a=1, next_addr=0x0E)
    put(0x0E, "SUB: Rd->DR2", b=5, a=2, next_addr=0x2E)
    put(0x2E, "SUB: DR1-DR2->Rd, LDCY", s=0x6, m=0, p=14, b=3, ldri=1, ys=3, ldcy=1, dz=1, next_addr=0x55)

    return cm, labels
