"""Structured Chapter 3 experiment guides, checklists, tables, and sample programs."""

from __future__ import annotations

from typing import Any

# Table 3-1 (book pp. 54-55) operand presets for 74LS181 full verification
TABLE_3_1_ROWS: list[dict[str, Any]] = [
    {"s": "0000", "dr1": 0xAA, "dr2": 0x55},
    {"s": "0001", "dr1": 0xAA, "dr2": 0x55},
    {"s": "0010", "dr1": 0xAA, "dr2": 0x55},
    {"s": "0011", "dr1": 0xAA, "dr2": 0x55},
    {"s": "0100", "dr1": 0xBB, "dr2": 0x01},
    {"s": "0101", "dr1": 0xBB, "dr2": 0x01},
    {"s": "0110", "dr1": 0xBB, "dr2": 0x01},
    {"s": "0111", "dr1": 0xBB, "dr2": 0x01},
    {"s": "1000", "dr1": 0xF0, "dr2": 0x77},
    {"s": "1001", "dr1": 0xF0, "dr2": 0x77},
    {"s": "1010", "dr1": 0xF0, "dr2": 0x77},
    {"s": "1011", "dr1": 0xF0, "dr2": 0x77},
    {"s": "1100", "dr1": 0x66, "dr2": 0x33},
    {"s": "1101", "dr1": 0x66, "dr2": 0x33},
    {"s": "1110", "dr1": 0x66, "dr2": 0x33},
    {"s": "1111", "dr1": 0x66, "dr2": 0x33},
]

# Table 2-3 (book pp. 27-28) Complete Instruction Set Summary
ISA_SUMMARY: list[dict[str, str]] = [
    {"mnemonic": "RAR Rd",       "format": "0101 ** Rd",    "func": "1/2 (Rd) -> Rd (右移)"},
    {"mnemonic": "RAL Rd",       "format": "0110 ** Rd",    "func": "2 (Rd) -> Rd (左移)"},
    {"mnemonic": "INC Rd",       "format": "1010 ** Rd",    "func": "(Rd) + 1 -> Rd, 置Cy"},
    {"mnemonic": "COM Rd",       "format": "1011 ** Rd",    "func": "~(Rd) -> Rd (取反)"},
    {"mnemonic": "MOV Rs, Rd",   "format": "1001 Rs Rd",    "func": "(Rs) -> Rd"},
    {"mnemonic": "AND Rs, Rd",   "format": "1100 Rs Rd",    "func": "(Rs) & (Rd) -> Rd"},
    {"mnemonic": "ADD Rs, Rd",   "format": "1101 Rs Rd",    "func": "(Rs) + (Rd) -> Rd, 置Cy"},
    {"mnemonic": "SUB Rs, Rd",   "format": "1110 Rs Rd",    "func": "(Rs) - (Rd) -> Rd, 置Cy"},
    {"mnemonic": "OUT Rd",       "format": "1000 ** Rd",    "func": "(Rd) -> BUS -> DR2"},
    {"mnemonic": "HLT",          "format": "0111 ****",     "func": "停机 (TJ=1)"},
    {"mnemonic": "LDI DATA, Rd", "format": "0100 ** Rd / DATA", "func": "DATA -> Rd (双字节)"},
    {"mnemonic": "LAD X, D, Rd", "format": "00 X 00 Rd / D", "func": "(M[E]) -> Rd (双字节)"},
    {"mnemonic": "STA X, D, Rd", "format": "00 X 01 Rd / D", "func": "(Rd) -> M[E] (双字节)"},
    {"mnemonic": "JMP X, D",     "format": "00 X 10 ** / D", "func": "E -> PC (无条件转移)"},
    {"mnemonic": "JC X, D",      "format": "00 X 11 ** / D", "func": "若 Cy=1 则 E -> PC"},
]

EXPERIMENTS: list[dict[str, Any]] = [
    {
        "id": 1,
        "title": "实验一 基本控制信号及简单运算器组成",
        "pages": "P50 - P55",
        "boards": "A板（控制信号板）+ B板（数据通路板）",
        "c_board": False,
        "required_jumpers": {
            "A_TX8": "vertical",
            "A_TX9": "left",
            "A_TX3": "horizontal",
            "A_TX4": "horizontal",
            "B_TX1": "vertical",
            "B_TX2": "horizontal",
        },
        "tasks": [
            {
                "name": "（一）1. 时序电路（连续 & 单拍）",
                "steps": [
                    "连续低频：置 A板 TX1/TX2 垂直，TX3/TX4 水平，DP=0（连续）；按 C (CLR) 再按 K (KQD)，观察 A板右上方 T1 绿色指示灯周期闪烁。",
                    "连续高频示波器：置 A板 TX1/TX2 水平，切至「双踪示波器」探头接 T1/T2/T3/T4，观测四相时序波形。",
                    "单拍模式：置 DP=1（单拍），按一次 K (KQD)，每按一次仅发送一组 T1~T4，T1 灯闪烁一次即停。",
                ],
            },
            {
                "name": "（一）2. 微命令开关与 TX9 两种模式",
                "steps": [
                    "依次拨动 S3..CN、LDAR..YS0、L6L5L4 (001~110)、L3L2 (01~11)、L1L0 (01~11)，观察 A板相应指示灯。",
                    "置 A板 TX9 左位，SW7~SW0 设任意值，L6L5L4=001 (SW→BUS)，BUS 8位黄灯常亮显示开关数据。",
                    "置 A板 TX9 右位，保持 SW→BUS 有效、DP=1；此时 BUS 灯全灭，仅在按 K (KQD) 的 T4 脉冲瞬间闪亮。",
                ],
            },
            {
                "name": "（二）1. 简单运算器加法 (03H)+(01H)→DR1",
                "steps": [
                    "确认 A板 TX9 左位、TX8 垂直、DP=1（单拍）。",
                    "置 03H→DR1：SW=0000 0011 (03H)，L6L5L4=001 (SW→BUS)，L1L0=01 (LDDR1)，按 K (KQD)，观察 B板 DR1 灯=03H。",
                    "置 01H→DR2：SW=0000 0001 (01H)，L6L5L4=001 (SW→BUS)，L1L0=10 (LDDR2)，按 K (KQD)。",
                    "算术加：(DR1)+(DR2)→DR1：置 S3S2S1S0 M CN = 100100，L6L5L4=010 (ALU→BUS)，L1L0=01 (LDDR1)，按 K，DR1=04H；连续按 K 观察 04H→05H→06H 循环累加。",
                ],
            },
            {
                "name": "（二）2. 示波器观测加法器进位延迟 Δt",
                "steps": [
                    "先用上述方法送 00H→DR1，FFH→DR2；注意将 L1L0 复位为 00（防止连续脉冲覆盖 DR1！）。",
                    "置 S3S2S1S0 M = 10010 (A+B)，置 A板 TX1/TX2 水平（高频），B板 TX2 垂直（T4 接入 CN），DP=0，按 K 启动。",
                    "打开「双踪示波器」：CH1 接 T4，CH2 接 CN+8，时基调至 50ns/div，用光标测量 T4 上升沿至 CN+8 下降沿的进位延迟 Δt（约 38 ns）。",
                ],
            },
            {
                "name": "（二）3. 验证 74LS181 全部功能（表 3-1）",
                "steps": [
                    "将 B板 TX2 恢复为水平位置，按表 3-1 设置 DR1/DR2 及 S3..S0、M、CN，在下方「表 3-1 实验记录」中实时采样并核对理论值。",
                ],
            },
        ],
        "has_table_3_1": True,
    },
    {
        "id": 2,
        "title": "实验二 运算器组成实验",
        "pages": "P56 - P58",
        "boards": "A板 + B板（三片 74LS299 通用寄存器 R0/R1/R2）",
        "c_board": False,
        "required_jumpers": {
            "A_TX8": "vertical",
            "A_TX9": "left",
            "B_TX1": "vertical",
            "B_TX2": "horizontal",
        },
        "tasks": [
            {
                "name": "(1) 向 R0、R1、R2 分别置数 05H、06H、07H",
                "steps": [
                    "置 DP=1（单拍），YS1 YS0 = 11（并行置数），L6L5L4=001 (SW→BUS)。",
                    "SW=05H，L3L2=01 (LDR0)，按 K；SW=06H，L3L2=10 (LDR1)，按 K；SW=07H，L3L2=11 (LDR2)，按 K。",
                ],
            },
            {
                "name": "(2) 读出检查 R0、R1、R2 内容",
                "steps": [
                    "先置 YS1 YS0 = 00（保持状态！注意：74LS299 在 11 状态时禁止输出到总线），L3L2=00。",
                    "依次置 L6L5L4 = 100 (R0→BUS)、101 (R1→BUS)、110 (R2→BUS)，从 A板 BUS 灯检查 05H、06H、07H。",
                ],
            },
            {
                "name": "(3) 按图 3-2 完成六项指定运算操作",
                "steps": [
                    "① CLR R0 (0→R0)：S3..S0 M=0011 1 (F=0), ALU→BUS, YS=11, LDR0, 按 K。",
                    "② INC R1 ((R1)+1→R1)：(R1)→DR1 [YS=00, R1→BUS, LDDR1, K]；再 (DR1)+1→R1 [S=0000, M=0, CN=1, ALU→BUS, YS=11, LDR1, K]。",
                    "③ COM R2 (~(R2)→R2)：(R2)→DR2 [YS=00, R2→BUS, LDDR2, K]；再 ~(DR2)→R2 [S=0101, M=1, ALU→BUS, YS=11, LDR2, K]。",
                    "④ MOV R1, R0 ((R1)→R0)：(R1)→DR2；再 (DR2)→R0 [S=1010, M=1, ALU→BUS, YS=11, LDR0, K]。",
                    "⑤ ADD R2, R1 ((R2)+(R1)→R1)：(R2)→DR1；(R1)→DR2；(DR1)+(DR2)→R1 [S=1001, M=0, CN=0, ALU→BUS, YS=11, LDR1, K]。",
                    "⑥ SUB R1, R0 ((R1)-(R0)→R0)：(R1)→DR1；(R0)→DR2；(DR1)-(DR2)→R0 [S=0110, M=0, CN=1, ALU→BUS, YS=11, LDR0, K]。",
                ],
            },
        ],
    },
    {
        "id": 3,
        "title": "实验三 主存储器原理实验",
        "pages": "P59 - P64",
        "boards": "A板 + B板（2×M2114 256×8 SRAM + AR + PC）",
        "c_board": False,
        "required_jumpers": {
            "A_TX8": "vertical",
            "A_TX9": "left",
            "A_TX3": "horizontal",
            "A_TX4": "horizontal",
            "B_TX9": "left",
            "B_TX10": "left",
            "B_TX11": "vertical",
        },
        "tasks": [
            {
                "name": "(1)~(2) 向 00H/11H/22H/33H 写入 88H/99H/AAH/BBH 并读出校验",
                "steps": [
                    "置地址→AR：B板 TX11 垂直，SW=22H，SW→BUS，LDAR=1 (CS=0, WE=0)，按 K，看 B板 AR 灯=22H。",
                    "写数据：LDAR=0，SW=AAH，SW→BUS，CS=1, WE=1，按 K（T3 写入 M2114）。重复写入全部 4 个单元。",
                    "读数据：置地址→AR 后，必须关闭 SW→BUS (L6L5L4=000，否则总线冲突！)，置 CS=1, WE=0，从 BUS 灯直接读出数据。",
                ],
            },
            {
                "name": "(3)~(5) 存储器与 R0/R1/R2/PC 间双向传送",
                "steps": [
                    "(M05H)→R0：05H→AR；关 SW→BUS，CS=1, WE=0；YS1YS0=11, LDR0=1，按 K 写入 R0。",
                    "R1→(M02H)：02H→AR；YS=00, R1→BUS, CS=1, WE=1，按 K 写入内存。",
                    "自行完成：(PC)→R2，(PC)→M03H，(M09H)→PC [LD1=1, LDPC=1]，(R0)→PC。",
                ],
            },
            {
                "name": "(6) 双踪示波器测量 M2114 读出时间 tA",
                "steps": [
                    "写地址号入内存：置 B板 TX11 水平（AR 计数+1），B板 TX9 右位（图 2-7 中 U18 接 U14 Pin3 /(T3·WE)，仅在写操作 T3 时刻将 AR 送总线），关闭 SW→BUS，CS=1, WE=1, LDAR=1，DP=0，按 K 连续写入（每单元存入其地址号）。",
                    "高频连续读出：改 WE=0（此时 /(T3·WE) 恒高，U18 自动断开浮空，无需拔动 B板 TX9；保持 CS=1, LDAR=1, SW→BUS=0, DP=0），置 A板 TX1/TX2 水平（高频），按 K 启动连续读出。",
                    "打开「双踪示波器」：CH1 接 AR0，CH2 接 BUS0，时基 100ns/div，自行移动 A/B 光标测量 AR0 跳变到 BUS0 跳变的模拟读出时间 tA（OKI MSM2114L-2 手册最大访问时间参数 200 ns）。",
                ],
            },
            {
                "name": "(7) 利用 AR 加一功能连续写入表 3-2（00H~07H）",
                "steps": [
                    "B板 TX11 垂直，SW=00H，SW→BUS，LDAR=1，按 K 将首地址 00H 送 AR。",
                    "改 B板 TX11 水平（计数+1），保持 LDAR=1, SW→BUS, CS=1, WE=1；依次将 SW 设为 80H, C0H, E0H, F0H, F8H, FCH, FEH, FFH，每改一次按一下 K（T3 写入当前地址，T4 自动 AR+1）。",
                    "将 AR 重新置 00H，改 TX11 水平、关 SW→BUS、CS=1, WE=0, LDAR=1，反复按 K 依次读出 8 个单元核对。",
                ],
            },
        ],
    },
    {
        "id": 4,
        "title": "实验四 简单数据通路组成",
        "pages": "P64 - P65",
        "boards": "A板 + B板（完整单总线数据通路手动控制）",
        "c_board": False,
        "required_jumpers": {
            "A_TX8": "vertical",
            "A_TX9": "left",
            "B_TX1": "vertical",
            "B_TX2": "horizontal",
            "B_TX9": "left",
            "B_TX11": "vertical",
            "B_TX12": "vertical",
        },
        "tasks": [
            {
                "name": "准备数据",
                "steps": [
                    "确认 B板 TX9 左位、TX11 垂直、A板 TX8 垂直、DP=1。",
                    "参照实验二、三，向 R0/R1/R2 及存储器 00H~07H 预置不同测试数据。",
                ],
            },
            {
                "name": "手动完成 8 项指定操作 + 另外自行设计 2 种操作（第 64 页要求）",
                "steps": [
                    "① (R1) + (R2) → R1",
                    "② (PC) - (M04H) → R0  （PC→DR1，04H→AR，M[04H]→DR2，S=0110 M=0 CN=1 ALU→R0）",
                    "③ (R2) → R1  （注意不能直传，须经 DR1 或 DR2 中转！）",
                    "④ (R0) → M25H",
                    "⑤ (M07H) → R1",
                    "⑥ (PC) + (M01H) → PC  （最后一步置 LD1=1, LDPC=1）",
                    "⑦ (R2) + (M03H) → MABH",
                    "⑧ (R1) ⊕ (R0) → R0  （异或：S3S2S1S0 M = 0110 1）",
                    "⑨【教材 P64 第(6)项】另外自行设计两种操作，按指定格式及操作顺序记录全部微命令控制信号和时序信号（可在「寄存器与内存」页复制每拍完整微命令与时序记录），并在实验箱上验证通过。",
                ],
            },
        ],
    },
    {
        "id": 5,
        "title": "实验五 微程序控制器组成实验",
        "pages": "P65 - P69",
        "boards": "A板 + B板 + C板（三板联机，A板 TX8 水平！）",
        "c_board": True,
        "required_jumpers": {
            "A_TX": "horizontal",
            "A_TX8": "horizontal",
            "A_TX9": "left",
            "A_TX3": "vertical",
            "A_TX4": "vertical",
            "B_TX1": "vertical",
            "B_TX2": "horizontal",
            "B_TX9": "left",
            "B_TX10": "left",
            "B_TX11": "vertical",
            "B_TX12": "vertical",
        },
        "tasks": [
            {
                "name": "1. 控制台指令 WM(03H) / RM(02H) / QD(00H) 单拍实操",
                "steps": [
                    "确认 C板已插入、A板 TX8 水平（此时 A板开关脱离总线，仅作 C板微命令显示灯），DP=1（单拍）。",
                    "【WM 写内存】①按 C(CLR) 使 μAR=00H；②SW=03H 按 K (IR=03H, μAR=01H)；③SW=首地址(如 10H) 按 K (PC=10H, μAR=02H)；④按 K (PC→AR, μAR=03H)；⑤SW=要写入的数据 按 K (SW→DR1, P4亮, μAR=53H)；⑥按 K (DR1→RAM, PC+1, μAR=02H)。连续写后续地址只需重复 ④⑤⑥！",
                    "【RM 读内存】①按 C；②SW=02H 按 K；③SW=首地址 按 K；④按 K (PC→AR)；⑤按 K (μAR→52H)；⑥按 K (读出数据在 BUS 灯显示，PC+1，μAR=02H)。",
                    "【QD 启动程序】①按 C；②SW=00H 按 K；③按 K；④按 K；⑤SW=程序入口地址(如 10H) 按 K (μAR→50H)；⑥按 K (DR1→PC, μAR=58H)；⑦按 K (清 INTR, 进入取指微地址 μAR=57H)。",
                ],
            },
            {
                "name": "2. 用 K40 (QD*) 与控存编辑器验证 ADD / STA 微程序",
                "steps": [
                    "打开右侧「控存微程序」标签页，可查看 4 片 2816 EEPROM 中的完整 32 位微指令编码（含 ADD: 1D→0D→2D 与 STA: 10→04→24→21），并可自行修改烧录验证！",
                    "按 C板右下角 K40 按钮（置 μAR=40H），SW 置机器指令代码后按 K，可直接从 40H 经 P(1) 分支进入该指令的微程序执行。",
                ],
            },
            {
                "name": "3. 用 WM 输入实验五程序（10H~17H）并单拍跟踪运行",
                "steps": [
                    "10H: 41H (0100 0001)  11H: 06H  — LDI 06H, R1",
                    "12H: 42H (0100 0010)  13H: 03H  — LDI 03H, R2",
                    "14H: D6H (1101 0110)            — ADD R1, R2  ((R1)+(R2)→R2)",
                    "15H: 06H (0000 0110)  16H: 18H  — STA X0, 18H, R2",
                    "17H: 70H (0111 0000)            — HLT 停机",
                    "预期结果：停机后 R1=06H, R2=09H, M[18H]=09H（可用 RM 验证 18H 单元！）。",
                ],
            },
        ],
        "sample_program": {
            "name": "实验五程序 (10H~17H)",
            "start_addr": 0x10,
            "bytes": [0x41, 0x06, 0x42, 0x03, 0xD6, 0x06, 0x18, 0x70],
        },
    },
    {
        "id": 6,
        "title": "实验六 微程序控制器（整机联调）",
        "pages": "P69 - P71",
        "boards": "A板 + B板 + C板（完整实验模型机运行程序）",
        "c_board": True,
        "required_jumpers": {
            "A_TX": "horizontal",
            "A_TX8": "horizontal",
            "A_TX9": "left",
            "A_TX3": "vertical",
            "A_TX4": "vertical",
            "B_TX1": "vertical",
            "B_TX2": "horizontal",
            "B_TX9": "left",
            "B_TX10": "left",
            "B_TX11": "vertical",
            "B_TX12": "vertical",
        },
        "tasks": [
            {
                "name": "(1)~(2) 用 WM 输入表 3-3 检测程序（00H~0CH）并用 RM 校验",
                "steps": [
                    "00H: 40H, 01H: FEH — LDI FE, R0  (FE→R0)",
                    "02H: 04H, 03H: 0DH — STA X0, 0D, R0  ((R0)→M[0D])",
                    "04H: B0H           — COM R0  (~R0→R0, 变为 01H)",
                    "05H: 00H, 06H: 0DH — LAD X0, 0D, R0  (M[0D]→R0, 恢复 FEH)",
                    "07H: A0H           — INC R0  ((R0)+1, 第一次 FFH Cy=0; 第二次 00H Cy=1)",
                    "08H: 0CH, 09H: 0CH — JC X0, 0C  (Cy=1 则转 0CH)",
                    "0AH: 08H, 0BH: 07H — JMP X0, 07  (无条件转 07H)",
                    "0CH: 70H           — HLT  (停机)",
                ],
            },
            {
                "name": "(3)~(4) 用 QD 启动至 57H，单拍/单指令跟踪微地址转移",
                "steps": [
                    "用 QD(00H) 将入口地址 00H 送 PC 并进入 μAR=57H。",
                    "单拍方式（DP=1）：逐次按 K，观察 C板 μAR、IR、P1~P6 灯及 A板微命令灯变化。",
                    "单指令方式（DP=0, A板 TX3 垂直, TX4 垂直）：每按一次 K 执行完一条完整机器指令并在 DZ 处自动停机！",
                ],
            },
            {
                "name": "(5)~(6) 连续运行检测程序 & 编写 ≥12 条自编程序",
                "steps": [
                    "连续方式：置 A板 TX3 水平（断开 DZ）、TX4 垂直（保留 TJ 停机）、DP=0，QD 启动至 57H 后按 K，模型机全自动循环运行至 0CH HLT 停机！",
                    "检查最终结果：R0=00H，CY=1，M[0DH]=FEH，PC=0DH。之后可参考指令汇总表自编 ≥12 条指令程序写入并运行！",
                ],
            },
        ],
        "sample_program": {
            "name": "表 3-3 检测程序 (00H~0CH)",
            "start_addr": 0x00,
            "bytes": [0x40, 0xFE, 0x04, 0x0D, 0xB0, 0x00, 0x0D, 0xA0, 0x0C, 0x0C, 0x08, 0x07, 0x70],
        },
    },
]
