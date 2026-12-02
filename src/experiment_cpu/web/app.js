import {
  CONTROL_SWITCH_NAMES,
  DATA_SWITCH_NAMES,
  ENCODER_SWITCH_NAMES,
  JUMPER_META,
  PIN_SUITCASE_POS,
  SUITCASE_H,
  SUITCASE_W,
  buildHardwareMachine,
} from "/pcb_model.js";

let state = null;
let cmRows = [];

// Camera pan & zoom state
let cam = { scale: 0.65, tx: 0, ty: 0 };
let isDragging = false;
let dragStart = { x: 0, y: 0, tx: 0, ty: 0 };

// Transient LED pulse states
let lastT1PulseId = 0;
let t1BlinkOn = false;
let t1Timer = null;
let busFlashVal = null;
let busFlashTimer = null;
let contLoopTimer = null;
let contLoopFreqMode = null;

// Bench Oscilloscope state (hidden until user clips a probe on a pin)
let scopeVisible = false;
let scopeCh1 = "T4";
let scopeCh2 = "CN+8";
let scopeTimebase = 100;
let lastScopeData = null;
let scopeRequest = 0;
let lastScopeRequest = 0;

// DOM refs
const bench = document.getElementById("bench");
const cameraRig = document.getElementById("cameraRig");
const bakeliteBed = document.getElementById("bakeliteBed");
const cableOverlay = document.getElementById("cableOverlay");
const scopeUnit = document.getElementById("scopeUnit");
const progBackdrop = document.getElementById("progBackdrop");
const hwToast = document.getElementById("hwToast");

// ---------------- Tactile Web Audio Mechanical Clicks ----------------

let audioCtx = null;
function playClick(kind = "switch") {
  try {
    if (!audioCtx) {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return;
      audioCtx = new AC();
    }
    if (audioCtx.state === "suspended") audioCtx.resume();
    const now = audioCtx.currentTime;
    const osc = audioCtx.createOscillator();
    const gain = audioCtx.createGain();
    osc.connect(gain);
    gain.connect(audioCtx.destination);

    if (kind === "jumper") {
      osc.type = "triangle";
      osc.frequency.setValueAtTime(1600, now);
      osc.frequency.exponentialRampToValueAtTime(420, now + 0.022);
      gain.gain.setValueAtTime(0.08, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.025);
      osc.start(now);
      osc.stop(now + 0.026);
    } else if (kind === "connector") {
      osc.type = "sine";
      osc.frequency.setValueAtTime(240, now);
      osc.frequency.exponentialRampToValueAtTime(65, now + 0.075);
      gain.gain.setValueAtTime(0.14, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.08);
      osc.start(now);
      osc.stop(now + 0.085);
    } else if (kind === "button") {
      osc.type = "square";
      osc.frequency.setValueAtTime(520, now);
      osc.frequency.exponentialRampToValueAtTime(140, now + 0.032);
      gain.gain.setValueAtTime(0.07, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.035);
      osc.start(now);
      osc.stop(now + 0.038);
    } else {
      // Crisp PS-22F03 latching switch click
      osc.type = "triangle";
      osc.frequency.setValueAtTime(980, now);
      osc.frequency.exponentialRampToValueAtTime(210, now + 0.024);
      gain.gain.setValueAtTime(0.09, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.028);
      osc.start(now);
      osc.stop(now + 0.03);
    }
  } catch {
    // Audio optional
  }
}

// ---------------- Utilities ----------------

const hex2 = (v) => (v & 0xFF).toString(16).toUpperCase().padStart(2, "0");

let toastTimer = null;
function showToast(msg, warn = false) {
  hwToast.textContent = msg;
  hwToast.classList.toggle("warn", warn);
  hwToast.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => hwToast.classList.remove("show"), warn ? 3200 : 1600);
}

async function apiGet(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

async function apiPost(url, body = {}) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ error: res.statusText }));
    throw new Error(err.error || res.statusText);
  }
  return res.json();
}

// ---------------- Camera: Fit, Zoom, Pan & Double-Click Focus ----------------

function applyCamera(smooth = false) {
  cameraRig.style.transition = smooth ? "transform 0.28s cubic-bezier(0.22, 1, 0.36, 1)" : "none";
  cameraRig.style.transform = `translate(${cam.tx}px, ${cam.ty}px) scale(${cam.scale})`;
}

function fitSuitcase(smooth = false) {
  const vw = bench.clientWidth;
  const vh = bench.clientHeight;
  const pad = 28;
  const scale = Math.min((vw - pad * 2) / SUITCASE_W, (vh - pad * 2) / SUITCASE_H);
  cam.scale = scale;
  cam.tx = (vw - SUITCASE_W * scale) / 2;
  cam.ty = (vh - SUITCASE_H * scale) / 2;
  applyCamera(smooth);
}

function focusBoardRegion(yCenter, regionHeight) {
  const vw = bench.clientWidth;
  const vh = bench.clientHeight;
  const scale = Math.min((vw - 44) / 980, (vh - 44) / regionHeight);
  cam.scale = Math.max(0.45, Math.min(2.0, scale));
  cam.tx = (vw - SUITCASE_W * cam.scale) / 2;
  cam.ty = vh / 2 - yCenter * cam.scale;
  applyCamera(true);
}

bench.addEventListener("mousedown", (e) => {
  if (e.target.closest(".hw-switch, .hw-jumper, .hw-btn-blue, .hw-btn-sq, .test-pin, .zif-socket, .cb-toggle, .power-plug, .patch-button, .patch-trigger")) {
    return;
  }
  isDragging = true;
  bench.classList.add("dragging");
  cameraRig.style.transition = "none";
  dragStart = { x: e.clientX, y: e.clientY, tx: cam.tx, ty: cam.ty };
});

window.addEventListener("mousemove", (e) => {
  if (!isDragging) return;
  cam.tx = dragStart.tx + (e.clientX - dragStart.x);
  cam.ty = dragStart.ty + (e.clientY - dragStart.y);
  applyCamera(false);
});

window.addEventListener("mouseup", () => {
  isDragging = false;
  bench.classList.remove("dragging");
});

bench.addEventListener("wheel", (e) => {
  e.preventDefault();
  const rect = bench.getBoundingClientRect();
  const mx = e.clientX - rect.left;
  const my = e.clientY - rect.top;
  const factor = e.deltaY < 0 ? 1.11 : 0.90;
  const newScale = Math.max(0.32, Math.min(2.6, cam.scale * factor));
  const ratio = newScale / cam.scale;
  cam.tx = mx - (mx - cam.tx) * ratio;
  cam.ty = my - (my - cam.ty) * ratio;
  cam.scale = newScale;
  applyCamera(false);
}, { passive: false });

// Double-click any PCB to focus on it; double-click desk outside suitcase to reset to full view
bench.addEventListener("dblclick", (e) => {
  if (e.target.closest(".hw-switch, .hw-jumper, .hw-btn-blue, .hw-btn-sq, .test-pin, .zif-socket, .cb-toggle, .power-plug, .patch-button, .patch-trigger")) {
    return;
  }
  const pcb = e.target.closest(".pcb");
  if (!pcb) {
    fitSuitcase(true);
  } else if (pcb.id === "pcb-A") {
    focusBoardRegion(1142, 430);
  } else if (pcb.id === "pcb-B") {
    focusBoardRegion(710, 415);
  } else if (pcb.id === "pcb-C") {
    focusBoardRegion(260, 460);
  }
});

window.addEventListener("resize", () => fitSuitcase(false));

// ---------------- Hardware Action Handlers ----------------

const hwHandlers = {
  async onSwitch(name) {
    playClick("switch");
    applyState(await apiPost("/api/switch", { name }));
  },

  async onJumper(name) {
    playClick("jumper");
    const next = await apiPost("/api/jumper", { name });
    applyState(next);
    const pos = next.jumpers[name];
    const posCn = { vertical: "垂直", horizontal: "水平", left: "左位", right: "右位", ground: "左位 GND" }[pos] || pos;
    showToast(`${name.replace("_", " ")} → ${posCn}`);
  },

  async onButton(btnName, domEl) {
    playClick("button");
    if (domEl) {
      domEl.classList.add("pressed");
      setTimeout(() => domEl.classList.remove("pressed"), 120);
    }
    applyState(await apiPost("/api/button", { button: btnName }));
  },

  async onToggleCBoard() {
    playClick("connector");
    const nextConn = !state.c_board_connected;
    applyState(await apiPost("/api/board", { c_board_connected: nextConn }));
    showToast(nextConn ? "已插上 C 板（微程序控制板）" : "已拔下 C 板（仅 A + B 板运行）");
  },

  async onPowerReset() {
    playClick("connector");
    applyState(await apiPost("/api/reset"));
    await fetchAndRenderCm();
    const curAddr = editorAddress() ?? 0;
    loadCmAddrIntoEditor(curAddr);
    showToast("已断电重启（2816 EEPROM 微程序保留）");
  },

  onProbe(pinName, channel) {
    playClick("jumper");
    if (channel === 1) {
      scopeCh1 = pinName;
      document.getElementById("scopeCh1").value = pinName;
    } else {
      scopeCh2 = pinName;
      document.getElementById("scopeCh2").value = pinName;
    }
    scopeVisible = true;
    scopeUnit.classList.remove("hidden");
    renderProbePinsAndCables();
    refreshScope();
  },

  async onOpenPatch() {
    const panel = document.getElementById("patchInputs");
    if (!panel.childElementCount) {
      const { inputs, sources } = await apiGet("/api/patch");
      for (const [pin, jumper] of Object.entries(inputs)) {
        const label = document.createElement("label");
        label.textContent = `${pin} · ${jumper.replace("_", " ")}`;
        const select = document.createElement("select");
        select.dataset.pin = pin;
        select.add(new Option("未接线", ""));
        for (const source of sources) select.add(new Option(source, source));
        select.addEventListener("change", async () => {
          select.disabled = true;
          try {
            applyState(await apiPost("/api/patch", { pin, source: select.value || null }));
          } catch (err) {
            select.value = state.patch_wires[pin] || "";
            showToast(err.message, true);
          } finally {
            select.disabled = false;
          }
        });
        label.append(select);
        panel.append(label);
      }
    }
    for (const select of panel.querySelectorAll("select")) {
      select.value = state.patch_wires[select.dataset.pin] || "";
    }
    document.getElementById("patchDialog").showModal();
  },

  async onOpenProgrammer() {
    playClick("switch");
    await fetchAndRenderCm();
    const curAddr = editorAddress() ?? 0x1D;
    loadCmAddrIntoEditor(curAddr);
    progBackdrop.classList.remove("hidden");
  },
};

// ---------------- State Application & Realistic LED Rendering ----------------

function applyState(newState) {
  state = newState;

  if (state.t1_pulse_id !== lastT1PulseId) {
    lastT1PulseId = state.t1_pulse_id;
    t1BlinkOn = true;
    clearTimeout(t1Timer);
    t1Timer = setTimeout(() => {
      t1BlinkOn = false;
      document.getElementById("sled-T1")?.classList.remove("on");
    }, 160);

    const pulseBusVal =
      state.last_t4_bus_value !== null && state.last_t4_bus_value !== undefined
        ? state.last_t4_bus_value
        : (state.last_t3_u18_bus_value !== null && state.last_t3_u18_bus_value !== undefined
            ? state.last_t3_u18_bus_value
            : null);
    if (pulseBusVal !== null) {
      busFlashVal = pulseBusVal;
      clearTimeout(busFlashTimer);
      busFlashTimer = setTimeout(() => {
        busFlashVal = null;
        renderBoardHardware();
      }, 240);
    }
  }

  if (state.bus.contention) {
    showToast(`⚠ 总线冲突: ${state.bus.drivers.join(" + ")}`, true);
  }

  manageContinuousLoop();
  renderBoardHardware();
  if (scopeVisible) refreshScope();
  if (!progBackdrop.classList.contains("hidden")) renderCmTable();
}

function manageContinuousLoop() {
  if (state && state.running) {
    const mode = state.freq_mode || (state.high_freq ? "high" : "low");
    if (contLoopTimer && contLoopFreqMode !== mode) {
      clearInterval(contLoopTimer);
      contLoopTimer = null;
      contLoopFreqMode = null;
    }
    if (!contLoopTimer) {
      const intervalMs = mode === "high" ? 60 : mode === "med" ? 80 : 320;
      const batch = mode === "high" ? 12 : mode === "med" ? 2 : 1;
      contLoopFreqMode = mode;
      contLoopTimer = setInterval(async () => {
        if (!state || !state.running) {
          clearInterval(contLoopTimer);
          contLoopTimer = null;
          contLoopFreqMode = null;
          return;
        }
        try {
          applyState(await apiPost("/api/tick", { count: batch }));
        } catch {
          clearInterval(contLoopTimer);
          contLoopTimer = null;
          contLoopFreqMode = null;
        }
      }, intervalMs);
    }
  } else if (contLoopTimer) {
    clearInterval(contLoopTimer);
    contLoopTimer = null;
    contLoopFreqMode = null;
  }
}

function renderBoardHardware() {
  if (!state) return;

  // 1. C-BOARD physical seated / unplugged state
  document.getElementById("pcb-C")?.classList.toggle("unplugged", !state.c_board_connected);
  document.getElementById("cbConnector")?.classList.toggle("unplugged", !state.c_board_connected);

  // 2. A-BOARD 16 Control Switches + LEDs (show C-BOARD microcommands in cyan when A_TX8=horizontal)
  const cDriven = state.controls.source === "C_BOARD";
  for (const name of CONTROL_SWITCH_NAMES) {
    const sw = document.getElementById(`sw-${name}`);
    if (!sw) continue;
    const latched = !!state.switches[name];
    const sigOn = !!state.controls[name];
    sw.classList.toggle("latched", latched);
    sw.classList.toggle("led-on", sigOn && !cDriven);
    sw.classList.toggle("led-c", sigOn && cDriven);
  }

  // 3. A-BOARD Data Switches (SW7..SW0) & Encoded Switches (L6..L0)
  for (const name of [...DATA_SWITCH_NAMES, ...ENCODER_SWITCH_NAMES]) {
    const sw = document.getElementById(`sw-${name}`);
    if (!sw) continue;
    const on = !!state.switches[name];
    sw.classList.toggle("latched", on);
    sw.classList.toggle("led-on", on);
  }

  // 4. KDP & INTR latching visual states + active external patch-wire badge
  document.getElementById("btn-KDP")?.classList.toggle("latched", !!state.kdp);
  document.getElementById("btn-INTR")?.classList.toggle("latched", !!state.registers.INTR);
  const patchBtn = document.getElementById("btnPatch");
  if (patchBtn) {
    const wireCount = Object.keys(state.patch_wires || {}).length;
    patchBtn.textContent = wireCount > 0 ? `实验接线 · ${wireCount}` : "实验接线";
    patchBtn.classList.toggle("has-wires", wireCount > 0);
  }

  // 5. All Jumpers (physical shunt rotation / slide)
  for (const [name, meta] of Object.entries(JUMPER_META)) {
    const el = document.getElementById(`jmp-${name}`);
    if (!el) continue;
    el.className = `hw-jumper ${meta.kind} pos-${state.jumpers[name]}`;
  }

  // 6. Multi-bit LED banks
  const banks = {
    BUS: [8, busFlashVal !== null ? busFlashVal : state.leds.BUS],
    DR1: [8, state.leds.DR1],
    AR:  [8, state.leds.AR],
    PC:  [8, state.leds.PC],
    uAR: [7, state.c_board_connected ? state.leds.uAR : 0],
    IR:  [8, state.c_board_connected ? state.leds.IR  : 0],
  };
  for (const [bankName, [width, val]] of Object.entries(banks)) {
    for (let b = 0; b < width; b++) {
      document.getElementById(`led-${bankName}-${b}`)?.classList.toggle("on", ((val >> b) & 1) === 1);
    }
  }

  // 7. Single LEDs across A, B, C boards
  const singleMap = {
    SW_BUS:   state.controls.SW_BUS,
    ALU_BUS:  state.controls.ALU_BUS,
    PC_BUS:   state.controls.PC_BUS,
    R0_BUS:   state.controls.R0_BUS,
    R1_BUS:   state.controls.R1_BUS,
    R2_BUS:   state.controls.R2_BUS,
    LDR0:     state.controls.LDR0,
    LDR1:     state.controls.LDR1,
    LDR2:     state.controls.LDR2,
    LDDR1:    state.controls.LDDR1,
    LDDR2:    state.controls.LDDR2,
    LDIR:     state.controls.LDIR,
    TJ:       state.leds.TJ,
    DZ:       state.leds.DZ,
    T1:       t1BlinkOn ? 1 : 0,
    KDP_LED:  state.kdp,
    PWR_A:    1,
    INTR_LED: state.leds.INTR,
    CN8_LED:  state.leds.CN8,
    CY_LED:   state.leds.CY,
    PWR_B:    1,
    PWR_C:    state.c_board_connected ? 1 : 0,
    P1:       state.c_board_connected ? state.leds.P.P1 : 0,
    P2:       state.c_board_connected ? state.leds.P.P2 : 0,
    P3:       state.c_board_connected ? state.leds.P.P3 : 0,
    P4:       state.c_board_connected ? state.leds.P.P4 : 0,
    P5:       state.c_board_connected ? state.leds.P.P5 : 0,
    P6:       state.c_board_connected ? state.leds.P.P6 : 0,
  };
  for (const [id, on] of Object.entries(singleMap)) {
    document.getElementById(`sled-${id}`)?.classList.toggle("on", !!on);
  }

  renderProbePinsAndCables();
}

function renderProbePinsAndCables() {
  for (const name of Object.keys(PIN_SUITCASE_POS)) {
    const pin = document.getElementById(`pin-${name}`);
    if (!pin) continue;
    pin.classList.toggle("ch1", scopeVisible && scopeCh1 === name);
    pin.classList.toggle("ch2", scopeVisible && scopeCh2 === name);
  }

  // Draw curved probe wires from clipped pins toward right edge (bench oscilloscope)
  cableOverlay.innerHTML = "";
  if (!scopeVisible) return;
  const ns = "http://www.w3.org/2000/svg";
  const drawCable = (pinName, color, endY) => {
    const p = PIN_SUITCASE_POS[pinName];
    if (!p) return;
    const path = document.createElementNS(ns, "path");
    const cx1 = p.x + 120;
    const cy1 = p.y - 30;
    const cx2 = SUITCASE_W - 40;
    const cy2 = endY;
    path.setAttribute("d", `M ${p.x} ${p.y} C ${cx1} ${cy1}, ${cx2} ${cy2}, ${SUITCASE_W + 40} ${endY}`);
    path.setAttribute("fill", "none");
    path.setAttribute("stroke", color);
    path.setAttribute("stroke-width", "3.5");
    path.setAttribute("stroke-linecap", "round");
    path.setAttribute("opacity", "0.88");
    cableOverlay.appendChild(path);
  };
  drawCable(scopeCh1, "#facc15", 1040);
  drawCable(scopeCh2, "#22d3ee", 1090);
}

// ---------------- Bench Dual-Trace Oscilloscope ----------------

async function refreshScope() {
  const request = ++scopeRequest;
  const data = await apiGet(
    `/api/scope?ch1=${encodeURIComponent(scopeCh1)}&ch2=${encodeURIComponent(scopeCh2)}&timebase=${scopeTimebase}`
  );
  if (request < lastScopeRequest || data.ch1 !== scopeCh1 || data.ch2 !== scopeCh2 ||
      data.timebase_ns_per_div !== scopeTimebase) return;
  lastScopeRequest = request;
  lastScopeData = data;
  document.getElementById("scopeFreqTag").textContent = data.clock_active
    ? data.freq_label
    : `STOP (${data.freq_label})`;
  document.getElementById("scopeHint").textContent = data.hint;
  drawScope();
}

function fmtTimeNs(ns) {
  if (Math.abs(ns) >= 1_000_000) return `${(ns / 1_000_000).toFixed(2)} ms`;
  if (Math.abs(ns) >= 1_000) return `${(ns / 1_000).toFixed(2)} μs`;
  return `${ns.toFixed(1)} ns`;
}

function drawScope() {
  if (!lastScopeData) return;
  const c = document.getElementById("scopeCanvas");
  const ctx = c.getContext("2d");
  const W = c.width, H = c.height;

  ctx.fillStyle = "#041213";
  ctx.fillRect(0, 0, W, H);

  // Graticule
  ctx.strokeStyle = "rgba(34, 211, 238, 0.16)";
  ctx.lineWidth = 1;
  for (let i = 1; i < 10; i++) {
    const x = (W / 10) * i;
    ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, H); ctx.stroke();
  }
  for (let j = 1; j < 8; j++) {
    const y = (H / 8) * j;
    ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W, y); ctx.stroke();
  }

  const { times_ns, y1, y2, total_ns } = lastScopeData;
  const drawTrace = (ys, baseY, amp, color, label) => {
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    ctx.shadowColor = color;
    ctx.shadowBlur = 5;
    ctx.beginPath();
    for (let i = 0; i < times_ns.length; i++) {
      const x = (times_ns[i] / total_ns) * W;
      const y = baseY - ys[i] * amp;
      if (i === 0) {
        ctx.moveTo(x, y);
      } else {
        if (ys[i] !== ys[i - 1]) ctx.lineTo(x, baseY - ys[i - 1] * amp);
        ctx.lineTo(x, y);
      }
    }
    ctx.stroke();
    ctx.shadowBlur = 0;
    ctx.fillStyle = color;
    ctx.font = "bold 11px ui-monospace, monospace";
    ctx.fillText(label, 7, baseY - amp - 6);
  };

  drawTrace(y1, H * 0.42, H * 0.25, "#facc15", `CH1:${lastScopeData.ch1}`);
  drawTrace(y2, H * 0.87, H * 0.25, "#22d3ee", `CH2:${lastScopeData.ch2}`);

  if (lastScopeData.truncated && lastScopeData.captured_ns < total_ns) {
    const capX = Math.max(2, (lastScopeData.captured_ns / total_ns) * W);
    ctx.fillStyle = "rgba(15, 23, 42, 0.58)";
    ctx.fillRect(capX, 0, W - capX, H);
    ctx.save();
    ctx.setLineDash([5, 3]);
    ctx.strokeStyle = "#f59e0b";
    ctx.lineWidth = 1.4;
    ctx.beginPath(); ctx.moveTo(capX, 0); ctx.lineTo(capX, H); ctx.stroke();
    ctx.restore();
  }

  const curAFrac = Number(document.getElementById("curASlider").value) / 1000;
  const curBFrac = Number(document.getElementById("curBSlider").value) / 1000;
  const tA = curAFrac * total_ns;
  const tB = curBFrac * total_ns;
  const dt = Math.abs(tB - tA);

  const drawCur = (frac, color, tag) => {
    const x = frac * W;
    ctx.save();
    ctx.setLineDash([4, 4]);
    ctx.strokeStyle = color;
    ctx.lineWidth = 1.2;
    ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, H); ctx.stroke();
    ctx.restore();
    ctx.fillStyle = color;
    ctx.font = "bold 10px ui-monospace, monospace";
    ctx.fillText(tag, Math.min(W - 14, x + 3), 13);
  };
  drawCur(curAFrac, "#facc15", "A");
  drawCur(curBFrac, "#22d3ee", "B");

  if (!lastScopeData.clock_active) {
    ctx.fillStyle = "rgba(245, 158, 11, 0.22)";
    ctx.fillRect(W - 134, 6, 128, 20);
    ctx.strokeStyle = "#f59e0b";
    ctx.strokeRect(W - 134, 6, 128, 20);
    ctx.fillStyle = "#fde68a";
    ctx.font = "bold 10px ui-monospace, monospace";
    ctx.fillText("STOP · 无连续触发", W - 125, 19);
  } else if (lastScopeData.truncated) {
    const badgeText = `已采集 ${fmtTimeNs(lastScopeData.captured_ns)} (缩小时基)`;
    ctx.font = "bold 10px ui-monospace, monospace";
    const bw = Math.min(W - 16, ctx.measureText(badgeText).width + 16);
    ctx.fillStyle = "rgba(245, 158, 11, 0.24)";
    ctx.fillRect(W - bw - 6, 6, bw, 20);
    ctx.strokeStyle = "#f59e0b";
    ctx.strokeRect(W - bw - 6, 6, bw, 20);
    ctx.fillStyle = "#fde68a";
    ctx.fillText(badgeText, W - bw + 2, 19);
  } else if (lastScopeData.bus_contention && (scopeCh1 === "BUS0" || scopeCh2 === "BUS0")) {
    ctx.fillStyle = "rgba(239, 68, 68, 0.3)";
    ctx.fillRect(W - 146, 6, 140, 20);
    ctx.strokeStyle = "#ef4444";
    ctx.strokeRect(W - 146, 6, 140, 20);
    ctx.fillStyle = "#fecaca";
    ctx.font = "bold 10px ui-monospace, monospace";
    ctx.fillText("⚠ BUS CONTENTION", W - 138, 19);
  }

  document.getElementById("curALabel").textContent = fmtTimeNs(tA);
  document.getElementById("curBLabel").textContent = fmtTimeNs(tB);
  const dtEl = document.getElementById("deltaTLabel");
  if (!lastScopeData.clock_active) {
    dtEl.style.color = "#f59e0b";
    dtEl.textContent = `光标间距 ${fmtTimeNs(dt)}（停机无波形）`;
  } else if (lastScopeData.truncated && Math.max(tA, tB) > lastScopeData.captured_ns) {
    dtEl.style.color = "#f59e0b";
    dtEl.textContent = "光标超出已采集范围";
  } else if (lastScopeData.bus_contention && (scopeCh1 === "BUS0" || scopeCh2 === "BUS0")) {
    dtEl.style.color = "#f87171";
    dtEl.textContent = `Δt = ${fmtTimeNs(dt)}（⚠ 总线冲突）`;
  } else {
    dtEl.style.color = "#4ade80";
    dtEl.textContent = `Δt = ${fmtTimeNs(dt)}`;
  }
}

// Make bench oscilloscope draggable on desk
function wireScopeDrag() {
  const handle = document.getElementById("scopeDragHandle");
  let dragging = false, sx = 0, sy = 0, ox = 0, oy = 0;
  handle.addEventListener("mousedown", (e) => {
    if (e.target.closest("button")) return;
    dragging = true;
    const r = scopeUnit.getBoundingClientRect();
    sx = e.clientX; sy = e.clientY; ox = r.left; oy = r.top;
    scopeUnit.style.right = "auto";
    scopeUnit.style.bottom = "auto";
    scopeUnit.style.left = `${ox}px`;
    scopeUnit.style.top = `${oy}px`;
  });
  window.addEventListener("mousemove", (e) => {
    if (!dragging) return;
    scopeUnit.style.left = `${ox + e.clientX - sx}px`;
    scopeUnit.style.top = `${oy + e.clientY - sy}px`;
  });
  window.addEventListener("mouseup", () => { dragging = false; });
}

// ---------------- 2816 EEPROM Programmer Modal ----------------

const CM_FIELDS = [
  { key: "s",  label: "S3..S0 (0-15)", type: "num", max: 15 },
  { key: "m",  label: "M (0算/1逻)",   type: "bool" },
  { key: "cs", label: "CS (片选)",     type: "bool" },
  { key: "we", label: "WE (1写/0读)",  type: "bool" },
  { key: "dz", label: "DZ (单指令停)", type: "bool" },
  { key: "a",  label: "A字段(锁存)",   type: "sel", opts: [[0,"00 NOP"],[1,"01 LDDR1"],[2,"10 LDDR2"],[3,"11 LDIR"]] },
  { key: "b",  label: "B字段(总线源)", type: "sel", opts: [[0,"000 NOP"],[1,"001 SW"],[2,"010 R2"],[3,"011 ALU"],[4,"100 Rs"],[5,"101 Rd"],[6,"110 PC"],[7,"111 保留"]] },
  { key: "ldri", label: "LDRi (写Rd)", type: "bool" },
  { key: "ldar", label: "LDAR (写AR)", type: "bool" },
  { key: "ld1",  label: "LD1 (PC方式)",type: "bool" },
  { key: "ys",   label: "YS1..0(299)", type: "sel", opts: [[0,"00 保持"],[1,"01 右移"],[2,"10 左移"],[3,"11 置数"]] },
  { key: "tj",   label: "TJ (停机)",   type: "bool" },
  { key: "ld3",  label: "LD3 (R3)",    type: "bool" },
  { key: "p",    label: "P字段(测试)", type: "sel", opts: [
    [0,"0000 NOP"],[1,"0001 P(1)"],[2,"0010 P(2)"],[3,"0011 P(3)"],[4,"0100 P(4)"],
    [5,"0101 P(5)"],[6,"0110 P(6)"],[7,"0111 P(7)"],[8,"1000 LDR1'"],
    [9,"1001 P9"],[10,"1010 P10"],[11,"1011 P11"],[12,"1100 P12"],
    [13,"1101 LDPC"],[14,"1110 CN=1"],[15,"1111 LDR3'"],
  ] },
  { key: "ldcy", label: "LDCY (置Cy)", type: "bool" },
  { key: "next_addr", label: "下地址 (Hex)", type: "hex" },
];

function buildCmEditorFields() {
  const grid = document.getElementById("cmFieldGrid");
  grid.innerHTML = CM_FIELDS.map((f) => {
    if (f.type === "bool") {
      return `<label>${f.label}<select id="cmf-${f.key}"><option value="0">0</option><option value="1">1</option></select></label>`;
    }
    if (f.type === "sel") {
      const opts = f.opts.map(([v, t]) => `<option value="${v}">${t}</option>`).join("");
      return `<label>${f.label}<select id="cmf-${f.key}">${opts}</select></label>`;
    }
    if (f.type === "hex") {
      return `<label>${f.label}<input id="cmf-${f.key}" type="text" value="55" maxlength="2" /></label>`;
    }
    return `<label>${f.label}<input id="cmf-${f.key}" type="number" min="0" max="${f.max}" value="0" /></label>`;
  }).join("");

  grid.querySelectorAll("select, input").forEach((el) => {
    el.addEventListener("input", syncFieldsToCmHex);
    el.addEventListener("change", syncFieldsToCmHex);
  });
}

function syncFieldsToCmHex() {
  const f = {};
  for (const spec of CM_FIELDS) {
    const input = document.getElementById(`cmf-${spec.key}`);
    const raw = input.value.trim();
    if (!raw || !input.checkValidity() || (spec.type === "hex" && !/^(?:[0-7]?[0-9a-f])$/i.test(raw))) {
      document.getElementById("cmEditHex").value = "";
      return;
    }
    f[spec.key] = parseInt(raw, spec.type === "hex" ? 16 : 10);
  }
  const word = (
    ((f.s & 0xF) << 28) | ((f.m & 1) << 27) | ((f.cs & 1) << 26) | ((f.we & 1) << 25) |
    ((f.dz & 1) << 24) | ((f.a & 3) << 22) | ((f.b & 7) << 19) | ((f.ldri & 1) << 18) |
    ((f.ldar & 1) << 17) | ((f.ld1 & 1) << 16) | ((f.ys & 3) << 14) | ((f.tj & 1) << 13) |
    ((f.ld3 & 1) << 12) | ((f.p & 0xF) << 8) | ((f.ldcy & 1) << 7) | (f.next_addr & 0x7F)
  ) >>> 0;
  document.getElementById("cmEditHex").value = word.toString(16).toUpperCase().padStart(8, "0");
}

function syncHexToCmFields() {
  const raw = document.getElementById("cmEditHex").value.trim();
  if (!/^[0-9a-fA-F]{1,8}$/.test(raw)) return;
  const w = (parseInt(raw, 16) >>> 0);
  const fields = {
    s: (w >>> 28) & 0xF,
    m: (w >>> 27) & 1,
    cs: (w >>> 26) & 1,
    we: (w >>> 25) & 1,
    dz: (w >>> 24) & 1,
    a: (w >>> 22) & 3,
    b: (w >>> 19) & 7,
    ldri: (w >>> 18) & 1,
    ldar: (w >>> 17) & 1,
    ld1: (w >>> 16) & 1,
    ys: (w >>> 14) & 3,
    tj: (w >>> 13) & 1,
    ld3: (w >>> 12) & 1,
    p: (w >>> 8) & 0xF,
    ldcy: (w >>> 7) & 1,
    next_addr: w & 0x7F,
  };
  for (const spec of CM_FIELDS) {
    const el = document.getElementById(`cmf-${spec.key}`);
    if (!el) continue;
    el.value = spec.type === "hex" ? hex2(fields[spec.key]) : String(fields[spec.key]);
  }
}

function editorAddress() {
  const raw = document.getElementById("cmEditAddr").value.trim();
  return /^[0-7]?[0-9a-f]$/i.test(raw) ? parseInt(raw, 16) : null;
}

function loadCmAddrIntoEditor(addr) {
  const row = cmRows[addr];
  if (!row) return;
  document.getElementById("cmEditAddr").value = hex2(row.addr);
  document.getElementById("cmEditHex").value = row.hex;
  document.getElementById("cmEditLabel").value = row.label || "";
  for (const spec of CM_FIELDS) {
    const el = document.getElementById(`cmf-${spec.key}`);
    const val = row.fields[spec.key];
    el.value = spec.type === "hex" ? hex2(val) : String(val);
  }
}

async function fetchAndRenderCm() {
  const data = await apiGet("/api/cm");
  cmRows = data.rows;
  renderCmTable();
}

function renderCmTable() {
  const tbody = document.getElementById("cmTableBody");
  if (!tbody || !cmRows.length) return;
  const curUar = state ? state.registers.uAR : -1;
  const showAll = document.getElementById("cmShowAll")?.checked;
  tbody.replaceChildren();
  for (const row of cmRows) {
    if (!showAll && !row.word && !row.label && row.addr !== curUar) continue;
    const tr = tbody.insertRow();
    tr.dataset.cmAddr = row.addr;
    tr.classList.toggle("active-row", row.addr === curUar);
    const addr = document.createElement("b");
    addr.textContent = `${hex2(row.addr)}H`;
    tr.insertCell().append(addr);
    for (const chip of row.chips) tr.insertCell().textContent = hex2(chip);
    const desc = tr.insertCell();
    desc.style.textAlign = "left";
    if (row.label) {
      const label = document.createElement("b");
      label.style.color = "#7dd3fc";
      label.textContent = row.label;
      desc.append(label, " · ");
    }
    desc.append(row.desc);
    tr.addEventListener("click", () => loadCmAddrIntoEditor(row.addr));
  }
}

// ---------------- Wire Instrument & Keyboard Events ----------------

function wireEvents() {
  wireScopeDrag();
  const patchDialog = document.getElementById("patchDialog");
  document.getElementById("closePatch").addEventListener("click", () => patchDialog.close());
  patchDialog.addEventListener("click", (e) => {
    if (e.target === patchDialog) patchDialog.close();
  });

  document.getElementById("btnCloseScope").addEventListener("click", () => {
    scopeVisible = false;
    scopeUnit.classList.add("hidden");
    renderProbePinsAndCables();
  });
  document.getElementById("scopeCh1").addEventListener("change", (e) => {
    scopeCh1 = e.target.value;
    renderProbePinsAndCables();
    refreshScope();
  });
  document.getElementById("scopeCh2").addEventListener("change", (e) => {
    scopeCh2 = e.target.value;
    renderProbePinsAndCables();
    refreshScope();
  });
  document.getElementById("scopeTimebase").addEventListener("change", (e) => {
    scopeTimebase = Number(e.target.value);
    refreshScope();
  });
  document.getElementById("curASlider").addEventListener("input", drawScope);
  document.getElementById("curBSlider").addEventListener("input", drawScope);

  document.getElementById("btnCloseProg").addEventListener("click", () => {
    progBackdrop.classList.add("hidden");
  });
  progBackdrop.addEventListener("click", (e) => {
    if (e.target === progBackdrop) progBackdrop.classList.add("hidden");
  });
  document.getElementById("btnCmLoadAddr").addEventListener("click", () => {
    const addr = editorAddress();
    if (addr === null) return showToast("微地址范围为 00H～7FH", true);
    loadCmAddrIntoEditor(addr);
  });
  document.getElementById("cmEditHex").addEventListener("input", syncHexToCmFields);
  document.getElementById("cmShowAll").addEventListener("change", renderCmTable);
  document.getElementById("btnCmBurn").addEventListener("click", async () => {
    playClick("button");
    const addr = editorAddress();
    if (addr === null) return showToast("微地址范围为 00H～7FH", true);
    const hexStr = document.getElementById("cmEditHex").value.trim();
    if (!/^[0-9a-f]{1,8}$/i.test(hexStr)) return showToast("请输入有效的 32 位微指令", true);
    const label = document.getElementById("cmEditLabel").value.trim();
    try {
      await apiPost("/api/cm/write", { addr, hex: hexStr, label });
      await fetchAndRenderCm();
      loadCmAddrIntoEditor(addr);
      showToast(`2816[${hex2(addr)}H] = 0x${hexStr.toUpperCase()} 写入完成`);
    } catch (err) {
      showToast(`写入失败: ${err.message}`, true);
    }
  });
  document.getElementById("btnCmExport").addEventListener("click", () => {
    const payload = {
      format: "experiment_cpu_2816_rom_v1",
      rows: cmRows
        .filter((r) => r.word !== 0 || r.label)
        .map((r) => ({ addr: r.addr, hex: r.hex, label: r.label || "" })),
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "cm_2816_rom.json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    showToast(`已导出 2816 控存镜像（${payload.rows.length} 条有效微指令）`);
  });
  const importInput = document.getElementById("cmImportFile");
  document.getElementById("btnCmImport").addEventListener("click", () => {
    importInput.value = "";
    importInput.click();
  });
  importInput.addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      const parsed = JSON.parse(await file.text());
      const res = await apiPost("/api/cm/import", parsed);
      playClick("button");
      await fetchAndRenderCm();
      const curAddr = editorAddress() ?? 0;
      loadCmAddrIntoEditor(curAddr);
      showToast(`2816 批量烧录成功（写入 ${res.imported} 条微指令）`);
    } catch (err) {
      showToast(`导入失败: ${err.message}`, true);
    }
  });
  document.getElementById("btnCmReset").addEventListener("click", async () => {
    playClick("button");
    await apiPost("/api/cm/reset");
    await fetchAndRenderCm();
    const curAddr = editorAddress() ?? 0;
    loadCmAddrIntoEditor(curAddr);
    showToast("已恢复 2816 出厂图 2-13 微程序");
  });

  // Physical keyboard shortcuts: Space = K (KQD), R = C (CLR), 0 = Fit full box, Esc = close popup
  window.addEventListener("keydown", async (e) => {
    if (patchDialog.open || ["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement?.tagName)) return;
    if (e.code === "Space") {
      e.preventDefault();
      hwHandlers.onButton("KQD", document.getElementById("btn-KQD"));
    } else if (e.key === "r" || e.key === "R") {
      hwHandlers.onButton("CLR", document.getElementById("btn-CLR"));
    } else if (e.key === "0") {
      fitSuitcase(true);
    } else if (e.key === "Escape") {
      if (!progBackdrop.classList.contains("hidden")) {
        progBackdrop.classList.add("hidden");
      } else if (scopeVisible) {
        scopeVisible = false;
        scopeUnit.classList.add("hidden");
        renderProbePinsAndCables();
      } else {
        fitSuitcase(true);
      }
    }
  });
}

// ---------------- Bootstrap ----------------

async function init() {
  buildHardwareMachine(bakeliteBed, hwHandlers);
  buildCmEditorFields();
  wireEvents();
  fitSuitcase(false);

  const initState = await apiGet("/api/state");
  applyState(initState);
  await fetchAndRenderCm();
  fitSuitcase(false);
}

init().catch((err) => {
  console.error(err);
  showToast("实验箱初始化失败", true);
});
