/**
 * Procedural 3D-lit Hardware Model of the 3-Board Computer Organization Trainer
 * (沈美娥等《计算机组成原理实验指导教程》北京理工大学出版社, 图2-2 / 图2-3 / 图2-4)
 *
 * Strictly reconciles textbook standard nomenclature (KQD, CLR, KDP + LED,
 * 2816(一)~(四), leader callout lines for SW→BUS..R2→BUS, LDR0..LDIR, P6..P1,
 * bit indices 7..0, and all jumpers TX1..TX15) with the physical PCB layout.
 */

export const SUITCASE_W = 1040;
export const SUITCASE_H = 1380;

export const CONTROL_SWITCH_NAMES = [
  "S3", "S2", "S1", "S0", "M", "CS", "WE", "CN",
  "LDAR", "LDPC", "LD1", "LDR3", "LD3", "LDCY", "YS1", "YS0",
];
export const DATA_SWITCH_NAMES = ["SW7", "SW6", "SW5", "SW4", "SW3", "SW2", "SW1", "SW0"];
export const ENCODER_SWITCH_NAMES = ["L6", "L5", "L4", "L3", "L2", "L1", "L0"];

export const JUMPER_META = {
  // A-BOARD (10 jumpers)
  A_TX1:  { label: "TX1",  kind: "vh", tip: "A板 TX1 主频选择: 同垂直=低频(~2Hz) / 一竖一横=中频(~5kHz) / 同水平=高频(~500kHz)" },
  A_TX2:  { label: "TX2",  kind: "vh", tip: "A板 TX2 主频选择: 同垂直=低频(~2Hz) / 一竖一横=中频(~5kHz) / 同水平=高频(~500kHz)" },
  A_TX3:  { label: "TX3",  kind: "vh", tip: "A板 TX3 (DZ 单指令): 垂直=单指令停机有效 / 水平=断开 DZ" },
  A_TX4:  { label: "TX4",  kind: "vh", tip: "A板 TX4 (TJ 停机): 垂直=停机指令 TJ 有效 / 水平=断开 TJ" },
  A_TX5:  { label: "TX5",  kind: "vh", tip: "T4 垂直接 U10，水平上拉至 +5 V" },
  A_TX6:  { label: "TX6",  kind: "vh", tip: "T3 垂直接 U10，水平上拉至 +5 V" },
  A_TX7:  { label: "TX7",  kind: "vh", tip: "T2 垂直接 U10，水平上拉至 +5 V" },
  A_TX8:  { label: "TX8",  kind: "vh", tip: "A板 TX8: 垂直=A板 U1/U2/U5/U7 输出接通(实验1-4) / 水平=A板控制输出三态浮空(插上 C板时须置水平避免总线冲突)" },
  A_TX9:  { label: "TX9",  kind: "lr", tip: "A板 TX9 (SW→BUS 4针T形座，公共端接 U3 1/19 脚): 左位=常通送总线 / 右位=仅在 T4 脉冲送总线 / 垂直(图2-8顶针 /SW-BUS#)=默认断开板上通路，可由外部 /SW-OE 低有效控制（顶针实板走线待通断实测）" },
  A_TX:   { label: "TX",   kind: "vh", tip: "U9 中断向量驱动。水平接 /P7，垂直接 +5 V 禁止输出" },
  // B-BOARD (15 jumpers)
  B_TX1:  { label: "TX1",  kind: "vh", tip: "B板 TX1 (ALU→BUS): 垂直=三态门受控允许 / 水平=接+5V封锁" },
  B_TX2:  { label: "TX2",  kind: "vh", tip: "进位输入依次选择右侧 CN、上方 T4、左侧 GND" },
  B_TX3:  { label: "TX3",  kind: "vh", tip: "R0-SR 右移串入。垂直接 R0H，水平使用实验接线" },
  B_TX4:  { label: "TX4",  kind: "vh", tip: "R0-SL 左移串入。垂直补零，水平使用实验接线" },
  B_TX5:  { label: "TX5",  kind: "vh", tip: "R1-SR 右移串入。垂直接 R1H，水平使用实验接线" },
  B_TX6:  { label: "TX6",  kind: "vh", tip: "R1-SL 左移串入。垂直补零，水平使用实验接线" },
  B_TX7:  { label: "TX7",  kind: "vh", tip: "R2-SR 右移串入。垂直接 R2H，水平使用实验接线" },
  B_TX8:  { label: "TX8",  kind: "vh", tip: "R2-SL 左移串入。垂直补零，水平使用实验接线" },
  B_TX9:  { label: "TX9",  kind: "lr", tip: "B板 TX9 (U18): 左位=接+5V断开 / 右位=接/(T3·WE)，仅写周期T3将AR送总线" },
  B_TX10: { label: "TX10", kind: "lr", tip: "RAM 片选。左接 CS，右接地经 U14 反相后禁止读写" },
  B_TX11: { label: "TX11", kind: "vh", tip: "B板 TX11 (AR工作方式): 垂直=并行置数 / 水平=计数加一" },
  B_TX12: { label: "TX12", kind: "vh", tip: "B板 TX12 (PC→BUS): 垂直=三态门受控允许 / 水平=接+5V封锁" },
  B_TX13: { label: "TX13", kind: "vh", tip: "垂直(默认)将 R1H 接至 U7 的 TL-L 数据端(2D)；水平断开 R1H，可经实验接线接入 TL-L-D（悬空为 TTL 高电平 1）" },
  B_TX14: { label: "TX14", kind: "lr", tip: "B板 TX14 (AR时钟选择): 右位=T4打入(默认) / 左位=T3打入" },
  B_TX15: { label: "TX15", kind: "vh", tip: "B板 TX15 (P6 判别源): 垂直=接 INTR 中断请求 / 水平=接 R3 溢出标志 OF(R3=FFH)" },
  // C-BOARD (7 jumpers)
  C_TX1:  { label: "TX1",  kind: "vh", tip: "MAR6 /Sd。垂直使用板上上拉与 K40 置位，水平断开板上通路并可外接低有效信号" },
  C_TX2:  { label: "TX2",  kind: "vh", tip: "MAR5 /Sd。垂直使用板上上拉，水平可外接低有效信号" },
  C_TX3:  { label: "TX3",  kind: "vh", tip: "MAR4 /Sd。垂直使用板上上拉，水平可外接低有效信号" },
  C_TX4:  { label: "TX4",  kind: "vh", tip: "MAR3 /Sd。垂直使用板上分支逻辑，水平可外接低有效信号" },
  C_TX5:  { label: "TX5",  kind: "vh", tip: "MAR2 /Sd。垂直使用板上分支逻辑，水平可外接低有效信号" },
  C_TX6:  { label: "TX6",  kind: "vh", tip: "MAR1 /Sd。垂直使用板上分支逻辑，水平可外接低有效信号" },
  C_TX7:  { label: "TX7",  kind: "vh", tip: "MAR0 /Sd。垂直使用板上分支逻辑，水平可外接低有效信号" },
};

// Coordinates of every oscilloscope test pin in SUITCASE space (for drawing probe cables)
export const PIN_SUITCASE_POS = {};

function el(tag, cls, style = {}, attrs = {}) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  Object.assign(node.style, style);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "text") node.textContent = v;
    else node.setAttribute(k, v);
  }
  return node;
}

function addSilk(parent, text, x, y, cls = "silk-sm") {
  parent.appendChild(el("div", `silk ${cls}`, { left: `${x}px`, top: `${y}px` }, { text }));
}

function addScrews(parent, w, h) {
  for (const [x, y] of [[10, 10], [w - 32, 10], [10, h - 32], [w - 32, h - 32]]) {
    parent.appendChild(el("div", "screw", { left: `${x}px`, top: `${y}px` }));
  }
}

function addIC(parent, ref, part, x, y, w = 84, h = 28, big = false) {
  const chip = el("div", `ic${big ? " ic-big" : ""}`, {
    left: `${x}px`, top: `${y}px`, width: `${w}px`, height: `${h}px`,
  });
  chip.appendChild(el("div", "ic-legs-top"));
  chip.appendChild(el("div", "ic-legs-bot"));
  chip.appendChild(el("div", "ic-part", {}, { text: part }));
  if (ref) chip.appendChild(el("div", "ic-ref", {}, { text: ref }));
  parent.appendChild(chip);
}

function addSwitch(parent, name, x, y, onClick, tip = "") {
  const sw = el("div", "hw-switch", { left: `${x}px`, top: `${y}px` }, {
    id: `sw-${name}`,
    title: tip || name,
  });
  sw.appendChild(el("div", "sw-mini-led"));
  const housing = el("div", "sw-housing");
  housing.appendChild(el("div", "sw-cap"));
  sw.appendChild(housing);
  sw.appendChild(el("div", "sw-lbl", {}, { text: name }));
  sw.addEventListener("click", (e) => {
    e.stopPropagation();
    onClick(name);
  });
  parent.appendChild(sw);
}

function addJumper(parent, name, x, y, onClick) {
  const meta = JUMPER_META[name];
  const jmp = el("div", `hw-jumper ${meta.kind}`, { left: `${x}px`, top: `${y}px` }, {
    id: `jmp-${name}`,
    title: meta.tip,
  });
  if (meta.kind === "vh") {
    if (name === "B_TX2") jmp.appendChild(el("div", "pin p-ground"));
    jmp.appendChild(el("div", "pin p-top"));
    jmp.appendChild(el("div", "pin p-corner"));
    jmp.appendChild(el("div", "pin p-right"));
  } else {
    if (name === "A_TX9") jmp.appendChild(el("div", "pin p-top-mid"));
    jmp.appendChild(el("div", "pin p-left"));
    jmp.appendChild(el("div", "pin p-mid"));
    jmp.appendChild(el("div", "pin p-right"));
  }
  jmp.appendChild(el("div", "shunt"));
  jmp.addEventListener("click", (e) => {
    e.stopPropagation();
    onClick(name);
  });
  parent.appendChild(jmp);
}

function addLedBank(parent, bankName, bits, x, y, splitAt = 4, showBitIdx = true) {
  let curX = x;
  bits.forEach((b, idx) => {
    if (splitAt > 0 && idx === splitAt) curX += 9;
    parent.appendChild(el("div", "led-rect", { left: `${curX}px`, top: `${y}px` }, {
      id: `led-${bankName}-${b}`,
      title: `${bankName}[${b}]`,
    }));
    if (showBitIdx) {
      addSilk(parent, String(b), curX + 2, y - 11, "silk-tiny");
    }
    curX += 12;
  });
  parent.appendChild(el("div", "res-pack", {
    left: `${x - 2}px`, top: `${y + 18}px`, width: `${curX - x + 2}px`,
  }));
}

function addRoundLed(parent, id, color, x, y, tip) {
  parent.appendChild(el("div", `led-round ${color}`, { left: `${x}px`, top: `${y}px` }, {
    id: `sled-${id}`,
    title: tip,
  }));
}

function addTestPin(parent, name, x, y, boardOriginX, boardOriginY, handlers) {
  const pin = el("div", "test-pin", { left: `${x}px`, top: `${y}px` }, {
    id: `pin-${name}`,
    title: `${name} 示波器测试插孔（左键接 CH1 / 右键接 CH2）`,
  });
  PIN_SUITCASE_POS[name] = {
    x: 26 + boardOriginX + x + 7,
    y: 26 + boardOriginY + y + 9,
  };
  pin.addEventListener("click", (e) => {
    e.stopPropagation();
    handlers.onProbe(name, e.shiftKey ? 2 : 1);
  });
  pin.addEventListener("contextmenu", (e) => {
    e.preventDefault();
    e.stopPropagation();
    handlers.onProbe(name, 2);
  });
  parent.appendChild(pin);
}

function makeTracesSvg(w, h, lines) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", "pcb-traces");
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
  for (const [d, op] of lines) {
    const p = document.createElementNS(ns, "path");
    p.setAttribute("d", d);
    p.setAttribute("fill", "none");
    p.setAttribute("stroke", `rgba(88, 224, 152, ${op ?? 0.22})`);
    p.setAttribute("stroke-width", "1.4");
    svg.appendChild(p);
  }
  return svg;
}

/** Crisp white PCB silkscreen callout leader lines (matching textbook Fig 2-2/2-3/2-4 & photo) */
function makeSilkLinesSvg(w, h, paths) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", "pcb-silk-svg");
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
  for (const d of paths) {
    const p = document.createElementNS(ns, "path");
    p.setAttribute("d", d);
    p.setAttribute("fill", "none");
    p.setAttribute("stroke", "rgba(244, 255, 248, 0.85)");
    p.setAttribute("stroke-width", "1.2");
    p.setAttribute("stroke-linecap", "square");
    svg.appendChild(p);
  }
  return svg;
}

function addConnectorRuler(parent, y) {
  for (let pin = 5; pin <= 30; pin += 5) {
    const x = 318 + pin * 9.1;
    addSilk(parent, String(pin), x, y, "silk-tiny");
  }
}

/**
 * Build the complete 3-board hardware assembly inside #bakeliteBed.
 */
export function buildHardwareMachine(bed, handlers) {
  bed.innerHTML = "";

  // =========================================================================
  // 1. C-BOARD (微程序控制板) — top: 118, left: 24, 940 x 334
  // =========================================================================
  const pcbC = el("div", "pcb pcb-c", {}, { id: "pcb-C" });
  addScrews(pcbC, 940, 334);

  const cTraces = [];
  for (let i = 0; i < 26; i++) {
    const x = 330 + i * 10.5;
    cTraces.push([`M ${x} 334 L ${x} ${172 + (i % 5) * 18}`, 0.19]);
  }
  for (let i = 0; i < 6; i++) {
    const y = 78 + i * 7;
    cTraces.push([`M 480 ${y} L 870 ${y}`, 0.16]);
  }
  pcbC.appendChild(makeTracesSvg(940, 334, cTraces));

  // Crisp white silkscreen leader lines on C-BOARD (P6..P1 LEDs -> labels)
  const cSilkLines = [
    // P6..P1 exact vertical leader lines from each LED down to its label
    "M 134 307 L 134 316", // P6
    "M 146 307 L 146 316", // P5
    "M 158 307 L 158 316", // P4
    "M 178 307 L 178 316", // P3
    "M 190 307 L 190 316", // P2
    "M 202 307 L 202 316", // P1
    // K40 outline bracket
    "M 842 284 L 882 284 L 882 322 L 842 322 Z",
  ];
  pcbC.appendChild(makeSilkLinesSvg(940, 334, cSilkLines));
  addConnectorRuler(pcbC, 321);

  // JY32-ICBoard1 Daughterboard + 4 Cyan TEXTOOL ZIF Sockets (matching Fig 2-4 + photo!)
  const daughter = el("div", "zif-daughter");
  addSilk(daughter, "JY32-ICBoard1 · 控制存储器 CM (4×2816 EEPROM)", 16, 156, "silk-xs");
  const zifSpecs = [
    { num: 3, u: "U14", cn: "2816(三)", bits: "CM15-8",  x: 22 },
    { num: 2, u: "U13", cn: "2816(二)", bits: "CM23-16", x: 130 },
    { num: 1, u: "U12", cn: "2816(一)", bits: "CM31-24", x: 238 },
    { num: 4, u: "U15", cn: "2816(四)", bits: "CM7-0",   x: 346 },
  ];
  for (const z of zifSpecs) {
    const sock = el("div", "zif-socket", { left: `${z.x}px` }, {
      title: `${z.cn} (${z.u} · ${z.bits}, 芯片标号 #${z.num}) — 点击打开 2816 写入仪`,
    });
    sock.appendChild(el("div", "zif-lever"));
    const chip = el("div", "zif-chip");
    chip.appendChild(el("div", "zif-sticker", {}, { text: String(z.num) }));
    sock.appendChild(chip);
    sock.addEventListener("click", (e) => {
      e.stopPropagation();
      handlers.onOpenProgrammer(z.num);
    });
    daughter.appendChild(sock);
    addSilk(daughter, `${z.u} ${z.bits}`, z.x + 4, 124, "silk-tiny");
    addSilk(daughter, z.cn, z.x + 14, 136, "silk-tiny");
  }
  pcbC.appendChild(daughter);

  // C-BOARD Left: MIR (U10, U9, U8, U11 = 74LS273 x4), uAR 7-bit LEDs, Decoders (74LS138 x4, 74LS240 x3), P6..P1
  addIC(pcbC, "U10(MIR15-8)",  "SN74LS273N", 34,  112, 86, 25);
  addIC(pcbC, "U9(MIR23-16)",  "SN74LS273N", 138, 112, 86, 25);
  addIC(pcbC, "U8(MIR31-24)",  "SN74LS273N", 242, 112, 86, 25);
  addIC(pcbC, "U11(MIR7-0)",   "SN74LS273N", 346, 112, 86, 25);

  addSilk(pcbC, "μAR 显示灯", 104, 162, "silk-sm");
  addLedBank(pcbC, "uAR", [6, 5, 4, 3, 2, 1, 0], 186, 162, 3, true);

  addIC(pcbC, "U7", "74LS138N", 40,  204, 76, 23);
  addIC(pcbC, "U6", "74LS138N", 132, 204, 76, 23);
  addIC(pcbC, "U5", "74LS138N", 224, 204, 76, 23);
  addIC(pcbC, "U4", "74LS138N", 316, 204, 76, 23);

  addIC(pcbC, "U3", "74LS240N", 40,  252, 82, 23);
  addIC(pcbC, "U2", "74LS240N", 142, 252, 82, 23);
  addIC(pcbC, "U1", "74LS240N", 244, 252, 82, 23);

  // P12..P7 test header block (matching photo crop_C.jpg!) — clickable to open patch wiring panel
  const pHdr = el("div", "pin-header-block patch-trigger", { left: "66px", top: "290px" }, {
    id: "cPatchHeader",
    title: "P12~P7 扩展排针（点击打开实验接线面板，配置 MAR / 移位 / TL-L / 控制孔飞线）",
  });
  for (let i = 0; i < 6; i++) pHdr.appendChild(el("span"));
  pHdr.addEventListener("click", (e) => {
    e.stopPropagation();
    handlers.onOpenPatch();
  });
  pcbC.appendChild(pHdr);
  addSilk(pcbC, "P12-P7", 64, 316, "silk-tiny");

  const patchButton = el("button", "patch-button", { left: "244px", top: "297px" }, {
    id: "btnPatch",
    type: "button",
    title: "打开实验接线面板（为 MAR6~0 / R0~R2 移位串入端配置外部飞线）",
  });
  patchButton.textContent = "实验接线";
  patchButton.addEventListener("click", (e) => {
    e.stopPropagation();
    handlers.onOpenPatch();
  });
  pcbC.appendChild(patchButton);

  // P6..P1 LEDs with exact staggered labels below leader lines
  const pSpecs = [
    ["P6", 130], ["P5", 142], ["P4", 154],
    ["P3", 174], ["P2", 186], ["P1", 198],
  ];
  for (const [pname, px] of pSpecs) {
    pcbC.appendChild(el("div", "led-rect", { left: `${px}px`, top: "290px" }, {
      id: `sled-${pname}`, title: `判别测试字段 ${pname}`,
    }));
    addSilk(pcbC, pname, px - 1, 318, "silk-tiny");
  }

  addSilk(pcbC, "C- BOARD", 386, 256, "silk-title");
  addSilk(pcbC, "(微程序控制板)", 402, 286, "silk-xs");

  // C-BOARD Right: MAR flip-flops (U16 74LS244, U20..U17 74LS74 x4) + ALL 7 jumpers TX4,TX5,TX3,TX1,TX2,TX6,TX7
  addIC(pcbC, "U16", "74LS244N", 494, 34, 74, 24);
  addIC(pcbC, "U20", "74LS74N",  580, 34, 64, 24);
  addIC(pcbC, "U19", "74LS74N",  656, 34, 64, 24);
  addIC(pcbC, "U18", "74LS74N",  732, 34, 64, 24);
  addIC(pcbC, "U17", "74LS74N",  808, 34, 64, 24);
  addRoundLed(pcbC, "PWR_C", "red", 894, 40, "C板 +5V 电源灯");
  addSilk(pcbC, "电源", 890, 58, "silk-tiny");

  // Exact jumper row matching Fig 2-4 & photo crop_C.jpg: ALL 7 interactive (TX4, TX5, TX3, TX1, TX2, TX6, TX7)
  const cJmps = [
    ["C_TX4", "TX4", 496],
    ["C_TX5", "TX5", 556],
    ["C_TX3", "TX3", 616],
    ["C_TX1", "TX1", 676],
    ["C_TX2", "TX2", 736],
    ["C_TX6", "TX6", 796],
    ["C_TX7", "TX7", 856],
  ];
  for (const [jid, lbl, jx] of cJmps) {
    addJumper(pcbC, jid, jx, 82, handlers.onJumper);
    addSilk(pcbC, lbl, jx + 2, 114, "silk-tiny");
  }

  // Address branch logic (74LS55 x7, 74LS10, 74LS11 x3, 74LS32)
  addIC(pcbC, "U21", "74LS55", 494, 138, 62, 23);
  addIC(pcbC, "U22", "74LS55", 566, 138, 62, 23);
  addIC(pcbC, "U23", "74LS55", 638, 138, 62, 23);
  addIC(pcbC, "U24", "74LS55", 710, 138, 62, 23);
  addIC(pcbC, "U25", "74LS10", 782, 138, 62, 23);
  addIC(pcbC, "U26", "74LS11", 854, 138, 62, 23);

  addIC(pcbC, "U27", "74LS55", 494, 190, 62, 23);
  addIC(pcbC, "U28", "74LS55", 566, 190, 62, 23);
  addIC(pcbC, "U29", "74LS55", 638, 190, 62, 23);
  addIC(pcbC, "U30", "74LS11", 710, 190, 62, 23);
  addIC(pcbC, "U32", "74LS11", 782, 190, 62, 23);
  addIC(pcbC, "U31", "74LS32", 854, 190, 62, 23);

  addIC(pcbC, "U34(IR)", "SN74LS273N", 568, 242, 86, 25);
  addIC(pcbC, "U35",     "SN74LS240N", 674, 242, 86, 25);
  addIC(pcbC, "U33",     "74LS20P",    832, 242, 62, 23);

  addLedBank(pcbC, "IR", [7, 6, 5, 4, 3, 2, 1, 0], 574, 294, 4, true);
  addSilk(pcbC, "IR 显示灯", 684, 296, "silk-sm");

  const btnK40 = el("div", "hw-btn-sq dark-cap", { left: "846px", top: "287px" }, {
    id: "btn-K40", title: "K40 (QD*): 将微地址寄存器 μAR 置为 40H（实验五单条指令微程序测试）",
  });
  btnK40.appendChild(el("div", "sq-cap"));
  btnK40.addEventListener("click", (e) => { e.stopPropagation(); handlers.onButton("K40", btnK40); });
  pcbC.appendChild(btnK40);
  addSilk(pcbC, "K40", 888, 296, "silk-sm");

  bed.appendChild(pcbC);

  // Clickable C <-> B Eurocard 64-Pin Connector (Click to Plug/Unplug C-BOARD!)
  const cbConn = el("div", "euro-conn cb-toggle", {}, {
    id: "cbConnector",
    title: "点击此处插拔 C-BOARD（微程序控制板）64针排针接口",
  });
  cbConn.appendChild(el("div", "conn-pins"));
  cbConn.appendChild(el("div", "conn-gap"));
  cbConn.appendChild(el("div", "conn-code", {}, { text: "9001-31641C00A · C↔B（点击插拔 C 板）" }));
  cbConn.addEventListener("click", (e) => {
    e.stopPropagation();
    handlers.onToggleCBoard();
  });
  bed.appendChild(cbConn);

  // =========================================================================
  // 2. B-BOARD (数据通路板) — top: 506, left: 24, 940 x 364
  // =========================================================================
  const pcbB = el("div", "pcb pcb-b", {}, { id: "pcb-B" });
  addScrews(pcbB, 940, 364);

  const bTraces = [];
  for (let i = 0; i < 28; i++) {
    const x = 334 + i * 10;
    bTraces.push([`M ${x} 0 L ${x} 364`, 0.2]);
  }
  bTraces.push(["M 30 140 L 152 140", 0.18]);
  bTraces.push(["M 590 144 L 880 144", 0.18]);
  pcbB.appendChild(makeTracesSvg(940, 364, bTraces));

  // Crisp silkscreen callout lines on B-BOARD (TX1<-ALU-BUS, TX12<-PC-BUS, TX2<-CN, AR0/BUS0 boxes)
  const bSilkLines = [
    "M 398 220 L 386 220 L 386 213", // ALU-BUS -> TX1
    "M 884 220 L 884 226",           // PC-BUS -> TX12
    "M 885 37 L 896 37",             // TX2 -> CN
    "M 884 123 L 906 123 L 906 147 L 884 147 Z", // AR0 pin box
    "M 884 175 L 906 175 L 906 199 L 884 199 Z", // BUS0 pin box
  ];
  pcbB.appendChild(makeSilkLinesSvg(940, 364, bSilkLines));
  addConnectorRuler(pcbB, 4);
  addConnectorRuler(pcbB, 350);

  // Top-left: TX15, INTR LED, DR1H/DR2H probe pins, CN+8 LED + pin, CY LED + pin (matching Fig 2-3!)
  addSilk(pcbB, "TX15", 42, 5, "silk-tiny");
  addJumper(pcbB, "B_TX15", 40, 16, handlers.onJumper);

  addSilk(pcbB, "INTR", 82, 6, "silk-xs");
  addRoundLed(pcbB, "INTR_LED", "red", 88, 22, "INTR 中断标志灯");

  addSilk(pcbB, "DR1H", 116, 6, "silk-xs");
  addTestPin(pcbB, "DR1H", 122, 20, 24, 506, handlers);
  addSilk(pcbB, "DR2H", 152, 6, "silk-xs");
  addTestPin(pcbB, "DR2H", 158, 20, 24, 506, handlers);

  addSilk(pcbB, "CN+8", 202, 6, "silk-xs silk-bar");
  addRoundLed(pcbB, "CN8_LED", "red", 194, 22, "ALU 进位输出 (CN+8 低有效)");
  addTestPin(pcbB, "CN+8", 214, 20, 24, 506, handlers);

  addSilk(pcbB, "CY", 266, 6, "silk-xs");
  addRoundLed(pcbB, "CY_LED", "amber", 256, 22, "进位标志触发器 CY");
  addTestPin(pcbB, "CY", 276, 20, 24, 506, handlers);

  // R3 counter (74LS161 x2) + CY (74LS74) + U12 (74LS08)
  addIC(pcbB, "U10(R3H)", "74LS161N", 40,  52, 68, 24);
  addIC(pcbB, "U11(R3L)", "74LS161N", 120, 52, 68, 24);
  addIC(pcbB, "U25(CY)",  "74LS74N",  200, 52, 68, 24);
  addIC(pcbB, "U12",      "74LS08N",  280, 52, 68, 24);

  // DR1 8-bit LEDs (bits 7..0)
  addLedBank(pcbB, "DR1", [7, 6, 5, 4, 3, 2, 1, 0], 34, 110, 4, true);
  addSilk(pcbB, "DR1 显示灯", 52, 134, "silk-sm");

  // Two large 24-pin DM74LS181N ALUs
  addIC(pcbB, "U2(ALU高4位)", "DM74LS181N", 154, 108, 120, 48, true);
  addIC(pcbB, "U3(ALU低4位)", "DM74LS181N", 292, 108, 120, 48, true);

  // DR1, DR2 latches + ALU output buffer G1 + B_TX1
  addIC(pcbB, "U4(DR1)", "SN74LS273N", 46,  188, 86, 26);
  addIC(pcbB, "U5(DR2)", "SN74LS273N", 150, 188, 86, 26);
  addIC(pcbB, "U1(G1)",  "SN74LS244N", 254, 188, 86, 26);

  addJumper(pcbB, "B_TX1", 362, 196, handlers.onJumper);
  addSilk(pcbB, "TX1",     396, 194, "silk-xs");
  addSilk(pcbB, "ALU→BUS", 398, 212, "silk-xs silk-bar");

  // Manual INTR switch (with clear INTR label per Fig 2-3!)
  const btnIntr = el("div", "hw-btn-sq dark-cap", { left: "10px", top: "222px" }, {
    id: "btn-INTR", title: "B板手动中断开关 INTR",
  });
  btnIntr.appendChild(el("div", "sq-cap"));
  btnIntr.addEventListener("click", (e) => { e.stopPropagation(); handlers.onButton("INTR", btnIntr); });
  pcbB.appendChild(btnIntr);
  addSilk(pcbB, "INTR", 12, 256, "silk-tiny");

  // 3 x SN74LS299N General Registers (R2, R1, R0)
  addIC(pcbB, "U9(R2)", "SN74LS299N", 50,  256, 92, 26);
  addIC(pcbB, "U8(R1)", "SN74LS299N", 162, 256, 92, 26);
  addIC(pcbB, "U6(R0)", "SN74LS299N", 274, 256, 92, 26);

  // Shift serial jumpers TX8..TX3 along bottom-left (ALL 6 interactive, matching Fig 2-6 & crop_B.jpg!)
  const shiftJmps = [
    ["B_TX8", "TX8", 46],
    ["B_TX7", "TX7", 98],
    ["B_TX6", "TX6", 150],
    ["B_TX5", "TX5", 202],
    ["B_TX4", "TX4", 254],
    ["B_TX3", "TX3", 306],
  ];
  for (const [jid, lbl, jx] of shiftJmps) {
    addJumper(pcbB, jid, jx, 310, handlers.onJumper);
    addSilk(pcbB, lbl, jx + 3, 342, "silk-tiny");
  }

  addSilk(pcbB, "B- BOARD", 434, 162, "silk-title");
  addSilk(pcbB, "(数据通路板)", 452, 192, "silk-xs");

  // B-BOARD Right: Jumpers TX10, TX9, TX14, TX2 with clear orientation legends
  addSilk(pcbB, "TX10",    682, 7,  "silk-xs");
  addSilk(pcbB, "CS",      664, 30, "silk-tiny");
  addJumper(pcbB, "B_TX10", 678, 20, handlers.onJumper);

  addSilk(pcbB, "TX9",     744, 7,  "silk-xs");
  addJumper(pcbB, "B_TX9",  738, 20, handlers.onJumper);

  addSilk(pcbB, "TX14",    798, 7,  "silk-xs");
  addSilk(pcbB, "T3",      782, 30, "silk-tiny");
  addSilk(pcbB, "T4",      826, 30, "silk-tiny");
  addJumper(pcbB, "B_TX14", 794, 20, handlers.onJumper);

  addSilk(pcbB, "TX2",     862, 7,  "silk-xs");
  addSilk(pcbB, "CN",      898, 32, "silk-xs");
  addJumper(pcbB, "B_TX2",  856, 20, handlers.onJumper);

  addIC(pcbB, "U18", "SN74LS244N", 580, 50, 82, 23);
  addIC(pcbB, "U14", "74LS00N",    678, 50, 66, 23);
  addIC(pcbB, "U15", "74LS08N",    758, 50, 66, 23);

  // AR 8-bit LEDs + AR0 probe pin
  addLedBank(pcbB, "AR", [7, 6, 5, 4, 3, 2, 1, 0], 818, 92, 4, true);
  addSilk(pcbB, "AR 显示灯", 832, 114, "silk-xs");
  addTestPin(pcbB, "AR0", 888, 126, 24, 506, handlers);
  addSilk(pcbB, "AR0", 909, 130, "silk-xs");

  // 2 x MSM2114L-2RS SRAM + U21 buffer + BUS0 probe pin
  addIC(pcbB, "U16(RAM高4)", "MSM2114L-2RS", 588, 134, 86, 26);
  addIC(pcbB, "U17(RAM低4)", "MSM2114L-2RS", 690, 134, 86, 26);
  addIC(pcbB, "U21",         "SN74LS244N",   792, 134, 82, 26);
  addTestPin(pcbB, "BUS0", 888, 178, 24, 506, handlers);
  addSilk(pcbB, "BUS0", 909, 182, "silk-xs");

  // AR counters (U19, U20) + PC output buffer G4 (U22) + B_TX12
  addIC(pcbB, "U19(AR高)", "74LS161N",   588, 198, 72, 24);
  addIC(pcbB, "U20(AR低)", "74LS161N",   678, 198, 72, 24);
  addIC(pcbB, "U22(G4)",   "SN74LS244N", 768, 198, 82, 24);

  addSilk(pcbB, "PC→BUS", 864, 206, "silk-xs silk-bar");
  addJumper(pcbB, "B_TX12", 872, 224, handlers.onJumper);
  addSilk(pcbB, "TX12",     904, 232, "silk-xs");

  // PC counters (U23, U24) + U13, U7(TL) + Power LED
  addIC(pcbB, "U13",       "74LS08N",  588, 260, 66, 24);
  addIC(pcbB, "U7(TL)",    "74LS74N",  668, 260, 66, 24);
  addIC(pcbB, "U23(PC高)", "74LS161N", 748, 260, 68, 24);
  addIC(pcbB, "U24(PC低)", "74LS161N", 830, 260, 68, 24);
  addRoundLed(pcbB, "PWR_B", "red", 908, 282, "B板 +5V 电源灯");

  // TX13 (R1H to TL-L D) + B_TX11 (AR load/count) + PC 8-bit LEDs
  addJumper(pcbB, "B_TX13", 622, 310, handlers.onJumper);
  addSilk(pcbB, "TX13", 624, 342, "silk-tiny");
  addJumper(pcbB, "B_TX11", 698, 310, handlers.onJumper);
  addSilk(pcbB, "TX11", 700, 342, "silk-tiny");

  addLedBank(pcbB, "PC", [7, 6, 5, 4, 3, 2, 1, 0], 758, 312, 4, true);
  addSilk(pcbB, "PC 显示灯", 782, 336, "silk-sm");

  bed.appendChild(pcbB);

  // Clickable B <-> A Eurocard 64-Pin Connector (Click to Plug/Unplug B-BOARD!)
  const baConn = el("div", "euro-conn ba-toggle", {}, {
    id: "baConnector",
    title: "点击此处插拔 B-BOARD（数据通路板）64针排针接口（拔下时 B 板与 C 板一并断电，仅 A 板独立运行）",
  });
  baConn.appendChild(el("div", "conn-pins"));
  baConn.appendChild(el("div", "conn-gap"));
  baConn.appendChild(el("div", "conn-code", {}, { text: "9001-31641C00A · B↔A（点击插拔 B 板）" }));
  baConn.addEventListener("click", (e) => {
    e.stopPropagation();
    handlers.onToggleBBoard();
  });
  bed.appendChild(baConn);

  // =========================================================================
  // 3. A-BOARD (控制信号板) — top: 922, left: 24, 940 x 394
  // =========================================================================
  const pcbA = el("div", "pcb pcb-a", {}, { id: "pcb-A" });
  addScrews(pcbA, 940, 394);

  const aTraces = [];
  for (let i = 0; i < 28; i++) {
    const x = 334 + i * 10;
    aTraces.push([`M ${x} 0 L ${x} ${180 + (i % 4) * 35}`, 0.19]);
  }
  for (let i = 0; i < 8; i++) {
    aTraces.push([`M ${44 + i * 32} 325 L ${44 + i * 32} 298`, 0.18]);
    aTraces.push([`M ${316 + i * 32} 325 L ${316 + i * 32} 298`, 0.18]);
    aTraces.push([`M ${642 + i * 35} 325 L ${642 + i * 35} 298`, 0.18]);
  }
  pcbA.appendChild(makeTracesSvg(940, 394, aTraces));

  // CRITICAL: Crisp white silkscreen callout leader lines directly connecting EVERY label to its exact LED!
  // Matches Fig 2-2 (p.23) & physical board crop_A.jpg!
  const aSilkLines = [
    // Left 3 bus-source LEDs (centers x = 158.5, 170.5, 182.5; top y = 48):
    //   PC→BUS  (top label y=13)  --> rightmost of left-3 (x=182.5)
    //   ALU→BUS (mid label y=25)  --> middle of left-3    (x=170.5)
    //   SW→BUS  (bot label y=37)  --> leftmost of left-3  (x=158.5)
    "M 136 13 L 182.5 13 L 182.5 47",
    "M 136 25 L 170.5 25 L 170.5 47",
    "M 136 37 L 158.5 37 L 158.5 47",

    // Right 3 bus-source LEDs (centers x = 200.5, 212.5, 224.5; top y = 48):
    //   R0→BUS (top label y=13) --> leftmost of right-3  (x=200.5)
    //   R1→BUS (mid label y=25) --> middle of right-3    (x=212.5)
    //   R2→BUS (bot label y=37) --> rightmost of right-3 (x=224.5)
    "M 246 13 L 200.5 13 L 200.5 47",
    "M 246 25 L 212.5 25 L 212.5 47",
    "M 246 37 L 224.5 37 L 224.5 47",

    // 6 Load LEDs (LDR0, LDR1, LDR2, LDDR1, LDDR2, LDIR) -> vertical leader lines straight down to each label
    "M 272.5 117 L 272.5 129",
    "M 284.5 117 L 284.5 129",
    "M 296.5 117 L 296.5 129",
    "M 314.5 117 L 314.5 129",
    "M 326.5 117 L 326.5 129",
    "M 338.5 117 L 338.5 129",

    // T4..T1 pin callout bracket
    "M 456 45 L 544 45",

    // SW→BUS leader line into TX9
    "M 594 233 L 604 233",

    // KDP switch down to its KDP indicator LED
    "M 898 130 L 898 136",

    // Subtle switch-group silkscreen brackets along bottom row (S3..S0 | M..CN | LDAR..YS0 | SW7..SW0)
    "M 34 378 L 154 378",
    "M 162 378 L 282 378",
    "M 306 378 L 554 378",
    "M 632 378 L 902 378",
  ];
  pcbA.appendChild(makeSilkLinesSvg(940, 394, aSilkLines));
  addConnectorRuler(pcbA, 4);

  // Top-left: U4 + 6 Bus-Source LEDs with EXACT Fig 2-2 labels & leader lines
  addIC(pcbA, "U4", "SN74LS240N", 34, 48, 86, 25);
  addSilk(pcbA, "PC→BUS",  96,  8,  "silk-xs");
  addSilk(pcbA, "ALU→BUS", 90,  20, "silk-xs");
  addSilk(pcbA, "SW→BUS",  96,  32, "silk-xs");
  addSilk(pcbA, "R0→BUS",  249, 8,  "silk-xs");
  addSilk(pcbA, "R1→BUS",  249, 20, "silk-xs");
  addSilk(pcbA, "R2→BUS",  249, 32, "silk-xs");

  const srcLeds = [
    ["SW_BUS",  154, "SW→BUS 有效 (L6L5L4=001)"],
    ["ALU_BUS", 166, "ALU→BUS 有效 (L6L5L4=010)"],
    ["PC_BUS",  178, "PC→BUS 有效 (L6L5L4=011)"],
    ["R0_BUS",  196, "R0→BUS 有效 (L6L5L4=100)"],
    ["R1_BUS",  208, "R1→BUS 有效 (L6L5L4=101)"],
    ["R2_BUS",  220, "R2→BUS 有效 (L6L5L4=110)"],
  ];
  for (const [id, lx, tip] of srcLeds) {
    pcbA.appendChild(el("div", "led-rect", { left: `${lx}px`, top: "48px" }, { id: `sled-${id}`, title: tip }));
  }
  pcbA.appendChild(el("div", "res-pack", { left: "152px", top: "66px", width: "79px" }));
  addSilk(pcbA, "对应 L6L5L4", 160, 74, "silk-tiny");

  // Mid-left: U5, U7 + 6 Load LEDs (LDR0..LDIR) with aligned vertical silkscreen
  addIC(pcbA, "U5", "74LS244N", 34,  106, 86, 25);
  addIC(pcbA, "U7", "74LS240N", 148, 106, 86, 25);
  const loadLeds = [
    ["LDR0", 268], ["LDR1", 280], ["LDR2", 292],
    ["LDDR1", 310], ["LDDR2", 322], ["LDIR", 334],
  ];
  for (const [id, lx] of loadLeds) {
    pcbA.appendChild(el("div", "led-rect", { left: `${lx}px`, top: "100px" }, { id: `sled-${id}`, title: id }));
    addSilk(pcbA, id, lx - 1, 132, "silk-vert");
  }
  pcbA.appendChild(el("div", "res-pack", { left: "266px", top: "118px", width: "79px" }));

  addIC(pcbA, "U6", "74LS138N", 34,  158, 78, 23);
  addIC(pcbA, "U8", "74LS139N", 162, 158, 78, 23);

  // 7 Encoded Latching Switches L6..L0
  const lPositions = [
    ["L6", 34], ["L5", 66], ["L4", 98],
    ["L3", 146], ["L2", 178],
    ["L1", 224], ["L0", 256],
  ];
  for (const [lname, lx] of lPositions) {
    addSwitch(pcbA, lname, lx, 198, handlers.onSwitch);
  }

  // Center-top: T4 - T1 Red Oscilloscope Test Pins (22px spacing, exact labels directly above each pin!)
  addSilk(pcbA, "T4", 460, 31, "silk-xs");
  addSilk(pcbA, "T3", 482, 31, "silk-xs");
  addSilk(pcbA, "T2", 504, 31, "silk-xs");
  addSilk(pcbA, "T1", 526, 31, "silk-xs");
  addTestPin(pcbA, "T4", 460, 48, 24, 922, handlers);
  addTestPin(pcbA, "T3", 482, 48, 24, 922, handlers);
  addTestPin(pcbA, "T2", 504, 48, 24, 922, handlers);
  addTestPin(pcbA, "T1", 526, 48, 24, 922, handlers);

  // Center: TJ / DZ LEDs + TX3(DZ) / TX4(TJ) / TX8 / TX jumpers
  addSilk(pcbA, "TJ", 482, 92, "silk-sm");
  addRoundLed(pcbA, "TJ", "red",    504, 92, "TJ 停机微命令指示灯");
  addRoundLed(pcbA, "DZ", "yellow", 548, 92, "DZ 单指令微命令指示灯");
  addSilk(pcbA, "DZ", 568, 92, "silk-sm");

  addSilk(pcbA, "A- BOARD", 358, 134, "silk-title");
  addSilk(pcbA, "(控制信号板)", 382, 162, "silk-xs");

  addJumper(pcbA, "A_TX3", 504, 136, handlers.onJumper);
  addSilk(pcbA, "TX3(DZ)", 494, 168, "silk-tiny");
  addJumper(pcbA, "A_TX4", 552, 136, handlers.onJumper);
  addSilk(pcbA, "TX4(TJ)", 542, 168, "silk-tiny");

  addJumper(pcbA, "A_TX8", 358, 198, handlers.onJumper);
  addSilk(pcbA, "TX8", 392, 206, "silk-sm");

  addJumper(pcbA, "A_TX", 498, 246, handlers.onJumper);
  addSilk(pcbA, "TX", 478, 254, "silk-xs");

  // Right: Timing Generator (TX5=T4, TX6=T3, TX7=T2 phase jumpers, T1 Green LED, Power Plug + LED, KDP + KDP LED, TX1/TX2, KQD, CLR)
  addSilk(pcbA, "TX5", 614, 6, "silk-tiny");
  addJumper(pcbA, "A_TX5", 612, 17, handlers.onJumper);
  addSilk(pcbA, "TX6", 650, 6, "silk-tiny");
  addJumper(pcbA, "A_TX6", 648, 17, handlers.onJumper);
  addSilk(pcbA, "TX7", 686, 6, "silk-tiny");
  addJumper(pcbA, "A_TX7", 684, 17, handlers.onJumper);

  addSilk(pcbA, "T1", 726, 10, "silk-sm");
  addRoundLed(pcbA, "T1", "green", 728, 27, "T1 时序脉冲指示灯");

  addSilk(pcbA, "电源", 865, 24, "silk-xs");
  addRoundLed(pcbA, "PWR_A", "red", 872, 42, "A板 +5V 电源灯");

  const pwrPlug = el("div", "power-plug", {}, {
    id: "btnPowerPlug",
    title: "电源插头（点击断电重启：清除易失寄存器与 RAM，保留机械开关、跳线、板卡插接、实验飞线与 2816 EEPROM）",
  });
  pwrPlug.addEventListener("click", (e) => {
    e.stopPropagation();
    handlers.onPowerReset();
  });
  pcbA.appendChild(pwrPlug);

  addIC(pcbA, "U10", "74LS08N",  624, 54,  68, 24);
  addIC(pcbA, "U13", "74LS20N",  708, 54,  68, 24);
  addIC(pcbA, "U16", "74LS00N",  792, 54,  68, 24);

  addIC(pcbA, "U11", "74LS08N",  624, 112, 68, 24);
  addIC(pcbA, "U14", "74LS00N",  708, 112, 68, 24);
  addIC(pcbA, "U17", "74LS04N",  792, 112, 68, 24);

  addIC(pcbA, "U12", "74LS175N", 624, 170, 72, 24);
  addIC(pcbA, "U15", "74LS74N",  712, 170, 68, 24);

  // KDP (单拍与连续开关) + its dedicated LED indicator right below per Fig 2-2 & p.52!
  addSilk(pcbA, "KDP", 888, 86, "silk-xs");
  const btnKdp = el("div", "hw-btn-sq", { left: "882px", top: "99px" }, {
    id: "btn-KDP", title: "KDP 单拍与连续开关：按下(灯亮)=单拍(1)，弹起(灯灭)=连续(0)",
  });
  btnKdp.appendChild(el("div", "sq-cap"));
  btnKdp.addEventListener("click", (e) => { e.stopPropagation(); handlers.onSwitch("KDP"); });
  pcbA.appendChild(btnKdp);
  addRoundLed(pcbA, "KDP_LED", "red", 891, 136, "KDP 单拍指示灯（红灯亮=单拍，灭=连续）");
  addSilk(pcbA, "单拍", 910, 138, "silk-tiny");

  // TX1 / TX2 Main Clock Frequency Jumpers
  addJumper(pcbA, "A_TX1", 814, 162, handlers.onJumper);
  addSilk(pcbA, "TX1", 816, 194, "silk-xs");
  addJumper(pcbA, "A_TX2", 866, 162, handlers.onJumper);
  addSilk(pcbA, "TX2", 868, 194, "silk-xs");

  // TX9 (SW→BUS) + BUS 8-bit LEDs with bit indices 7..0
  addSilk(pcbA, "SW→BUS", 554, 228, "silk-xs");
  addSilk(pcbA, "TX9",    610, 206, "silk-xs");
  addJumper(pcbA, "A_TX9", 604, 220, handlers.onJumper);

  addLedBank(pcbA, "BUS", [7, 6, 5, 4, 3, 2, 1, 0], 648, 224, 4, true);
  addSilk(pcbA, "BUS 显示灯", 674, 248, "silk-xs");

  // Blue Momentary Buttons: standard textbook names KQD (启动) & CLR (清零)!
  const btnK = el("div", "hw-btn-blue", { left: "822px", top: "212px" }, {
    id: "btn-KQD", title: "KQD 时序启动 / 单拍按钮（快捷键 Space）",
  });
  btnK.appendChild(el("div", "blue-cap"));
  btnK.addEventListener("click", (e) => { e.stopPropagation(); handlers.onButton("KQD", btnK); });
  pcbA.appendChild(btnK);
  addSilk(pcbA, "KQD", 826, 250, "silk-xs");
  addSilk(pcbA, "启动", 827, 260, "silk-tiny");

  const btnC = el("div", "hw-btn-blue", { left: "874px", top: "212px" }, {
    id: "btn-CLR", title: "CLR 总清零按钮（快捷键 R）",
  });
  btnC.appendChild(el("div", "blue-cap"));
  btnC.addEventListener("click", (e) => { e.stopPropagation(); handlers.onButton("CLR", btnC); });
  pcbA.appendChild(btnC);
  addSilk(pcbA, "CLR", 879, 250, "silk-xs");
  addSilk(pcbA, "清零", 880, 260, "silk-tiny");

  // Buffer ICs above bottom switches
  addIC(pcbA, "U1", "SN74LS244N", 64,  274, 84, 24);
  addIC(pcbA, "U2", "SN74LS244N", 340, 274, 84, 24);
  addIC(pcbA, "U3", "SN74LS244N", 626, 274, 84, 24);
  addIC(pcbA, "U9", "SN74LS244N", 726, 274, 84, 24);

  for (const [cx, cy] of [[18, 92], [130, 114], [140, 166], [280, 276], [584, 152], [912, 286]]) {
    pcbA.appendChild(el("div", "cap", { left: `${cx}px`, top: `${cy}px` }));
  }

  // Bottom Row: 16 Control Switches + 8 External Data Input Switches (SW7..SW0)
  for (let i = 0; i < 8; i++) {
    addSwitch(pcbA, CONTROL_SWITCH_NAMES[i], 32 + i * 32, 324, handlers.onSwitch);
  }
  for (let i = 0; i < 8; i++) {
    addSwitch(pcbA, CONTROL_SWITCH_NAMES[8 + i], 304 + i * 32, 324, handlers.onSwitch);
  }
  for (let i = 0; i < 8; i++) {
    addSwitch(pcbA, DATA_SWITCH_NAMES[i], 630 + i * 35, 324, handlers.onSwitch);
  }
  addSilk(pcbA, "微命令开关组", 252, 381, "silk-tiny");
  addSilk(pcbA, "外部数据输入开关 (SW7~SW0)", 700, 381, "silk-tiny");

  bed.appendChild(pcbA);
}
