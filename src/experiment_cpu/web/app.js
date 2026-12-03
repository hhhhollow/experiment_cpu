import {
  KEY_ZOOM_FACTOR,
  clampCamera,
  classifyShortcut,
  computeScaleBounds,
  fitCamera,
  resizeCamera,
  wheelZoomFactor,
  zoomAroundPoint,
} from "/camera.js";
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
let isFitView = true;
let lastViewport = { w: 0, h: 0 };
let isDragging = false;
let dragStart = { x: 0, y: 0 };
let gestureStartScale = null;

// Transient LED pulse & continuous-run synchronization states
let lastT1PulseId = null;
let t1BlinkOn = false;
let t1Timer = null;
let busFlashVal = null;
let busFlashTimer = null;
let contLoopTimer = null;
let pollInFlight = false;
let actionEpoch = 0;
let lastAppliedSeq = -1;
let patchCatalogCache = null;

// Bench Oscilloscope state (hidden until user clips a probe on a pin)
let scopeVisible = false;
let scopeCh1 = "T4";
let scopeCh2 = "CN+8";
let scopeTimebase = 100;
let lastScopeData = null;
let scopeRequest = 0;
let lastScopeRequest = 0;
let scopeInFlight = false;
let scopePending = false;
let scopeAbortController = null;
let cableAnimFrame = null;

// DOM refs
const bench = document.getElementById("bench");
const cameraRig = document.getElementById("cameraRig");
const bakeliteBed = document.getElementById("bakeliteBed");
const cableOverlay = document.getElementById("cableOverlay");
const scopeUnit = document.getElementById("scopeUnit");
const monitorUnit = document.getElementById("monitorUnit");
const btnToggleMonitor = document.getElementById("btnToggleMonitor");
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

function bumpActionEpoch() {
  actionEpoch += 1;
  if (contLoopTimer) {
    clearTimeout(contLoopTimer);
    contLoopTimer = null;
  }
}

async function apiGet(url, signal = undefined) {
  const res = await fetch(url, signal ? { signal } : undefined);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ error: res.statusText }));
    throw new Error(err.error || res.statusText);
  }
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

function trackCablesDuringTransition(durationMs = 320) {
  if (cableAnimFrame) cancelAnimationFrame(cableAnimFrame);
  if (!scopeVisible) return;
  const endAt = performance.now() + durationMs;
  const tick = (now) => {
    renderProbePinsAndCables();
    if (scopeVisible && now < endAt) {
      cableAnimFrame = requestAnimationFrame(tick);
    } else {
      cableAnimFrame = null;
    }
  };
  cableAnimFrame = requestAnimationFrame(tick);
}

const INTERACTIVE_SEL =
  ".hw-switch, .hw-jumper, .hw-btn-blue, .hw-btn-sq, .test-pin, .zif-socket, .cb-toggle, .ba-toggle, .power-plug, .patch-button, .patch-trigger";

function viewportSize() {
  return { vw: bench.clientWidth || window.innerWidth, vh: bench.clientHeight || window.innerHeight };
}

function showZoomToast(msg) {
  if (hwToast.classList.contains("show") && hwToast.classList.contains("warn")) return;
  showToast(msg, false);
}

function applyCamera(smooth = false) {
  cameraRig.style.transition = smooth ? "transform 0.22s cubic-bezier(0.22, 1, 0.36, 1)" : "none";
  cameraRig.style.transform = `translate(${cam.tx}px, ${cam.ty}px) scale(${cam.scale})`;
  if (scopeVisible) {
    renderProbePinsAndCables();
    if (smooth) trackCablesDuringTransition(260);
  }
}

function fitSuitcase(smooth = false) {
  const { vw, vh } = viewportSize();
  lastViewport = { w: vw, h: vh };
  isFitView = true;
  cam = fitCamera(vw, vh, SUITCASE_W, SUITCASE_H);
  applyCamera(smooth);
}

function zoomTo(targetScale, anchorX, anchorY, smooth = false) {
  const { vw, vh } = viewportSize();
  lastViewport = { w: vw, h: vh };
  isFitView = false;
  cam = zoomAroundPoint(cam, targetScale, anchorX, anchorY, vw, vh, SUITCASE_W, SUITCASE_H);
  applyCamera(smooth);
}

function zoomByKeyboard(factor, smooth = true) {
  const { vw, vh } = viewportSize();
  const prevScale = cam.scale;
  zoomTo(cam.scale * factor, vw / 2, vh / 2, smooth);
  const { fit } = computeScaleBounds(vw, vh, SUITCASE_W, SUITCASE_H);
  const pct = Math.round((cam.scale / fit) * 100);
  showZoomToast(cam.scale === prevScale ? `已达缩放极限 (${pct}%)` : `缩放 ${pct}%`);
}

function focusBoardRegion(yCenter, regionHeight) {
  const { vw, vh } = viewportSize();
  lastViewport = { w: vw, h: vh };
  const { min, max } = computeScaleBounds(vw, vh, SUITCASE_W, SUITCASE_H);
  const rawScale = Math.min((vw - 44) / 980, (vh - 44) / regionHeight);
  const scale = Math.max(min, Math.min(Math.min(max, 2.2), rawScale));
  isFitView = false;
  cam = clampCamera(
    { scale, tx: (vw - SUITCASE_W * scale) / 2, ty: vh / 2 - yCenter * scale },
    vw,
    vh,
    SUITCASE_W,
    SUITCASE_H,
  );
  applyCamera(true);
}

function stopDragging() {
  if (!isDragging) return;
  isDragging = false;
  bench.classList.remove("dragging");
}

bench.addEventListener("mousedown", (e) => {
  if (e.button !== 0 && e.button !== 1) return;
  if (e.button === 0 && e.target.closest(INTERACTIVE_SEL)) return;
  if (e.button === 1) e.preventDefault();
  isDragging = true;
  bench.classList.add("dragging");
  cameraRig.style.transition = "none";
  dragStart = { x: e.clientX, y: e.clientY };
});

window.addEventListener("mousemove", (e) => {
  if (!isDragging) return;
  const dx = e.clientX - dragStart.x;
  const dy = e.clientY - dragStart.y;
  if (dx === 0 && dy === 0) return;
  dragStart = { x: e.clientX, y: e.clientY };
  const { vw, vh } = viewportSize();
  isFitView = false;
  cam = clampCamera({ scale: cam.scale, tx: cam.tx + dx, ty: cam.ty + dy }, vw, vh, SUITCASE_W, SUITCASE_H);
  applyCamera(false);
});

window.addEventListener("mouseup", stopDragging);
window.addEventListener("blur", stopDragging);

bench.addEventListener("wheel", (e) => {
  e.preventDefault();
  const rect = bench.getBoundingClientRect();
  const factor = wheelZoomFactor(e, rect.height);
  if (factor === 1) return;
  zoomTo(cam.scale * factor, e.clientX - rect.left, e.clientY - rect.top, false);
}, { passive: false });

// Safari macOS trackpad pinch emits GestureEvents instead of ctrl+wheel.
bench.addEventListener("gesturestart", (e) => {
  e.preventDefault();
  gestureStartScale = cam.scale;
}, { passive: false });

bench.addEventListener("gesturechange", (e) => {
  e.preventDefault();
  if (gestureStartScale === null || !Number.isFinite(e.scale) || e.scale <= 0) return;
  const rect = bench.getBoundingClientRect();
  const hasPos = Number.isFinite(e.clientX) && Number.isFinite(e.clientY) && (e.clientX !== 0 || e.clientY !== 0);
  const mx = hasPos ? e.clientX - rect.left : rect.width / 2;
  const my = hasPos ? e.clientY - rect.top : rect.height / 2;
  zoomTo(gestureStartScale * e.scale, mx, my, false);
}, { passive: false });

bench.addEventListener("gestureend", (e) => {
  e.preventDefault();
  gestureStartScale = null;
}, { passive: false });

// Double-click any PCB to focus on it; double-click desk outside suitcase to reset to full view
bench.addEventListener("dblclick", (e) => {
  if (e.target.closest(INTERACTIVE_SEL)) {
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

window.addEventListener("resize", () => {
  const { vw, vh } = viewportSize();
  cam = resizeCamera(cam, lastViewport.w, lastViewport.h, vw, vh, SUITCASE_W, SUITCASE_H, isFitView);
  lastViewport = { w: vw, h: vh };
  applyCamera(false);
  clampScopeToViewport();
  renderProbePinsAndCables();
});

// ---------------- Hardware Action Handlers ----------------

const hwHandlers = {
  async onSwitch(name) {
    playClick("switch");
    bumpActionEpoch();
    applyState(await apiPost("/api/switch", { name }));
  },

  async onJumper(name) {
    playClick("jumper");
    bumpActionEpoch();
    const next = await apiPost("/api/jumper", { name });
    applyState(next);
    const pos = next.jumpers[name];
    const posCn = (name === "A_TX9" && pos === "vertical")
      ? "垂直(顶针 /SW-BUS# · 默认断开 / 外部 /SW-OE)"
      : ({ vertical: "垂直", horizontal: "水平", left: "左位", right: "右位", ground: "左位 GND" }[pos] || pos);
    if (name === "A_TX8" && next.controls.a_c_conflict) {
      showToast("⚠ C板已插上且 A板 TX8 置垂直：控制总线并联冲突，请将 TX8 拨回水平", true);
    } else {
      showToast(`${name.replace("_", " ")} → ${posCn}`);
    }
  },

  async onButton(btnName, domEl) {
    playClick("button");
    if (domEl) {
      domEl.classList.add("pressed");
      setTimeout(() => domEl.classList.remove("pressed"), 120);
    }
    bumpActionEpoch();
    applyState(await apiPost("/api/button", { button: btnName }));
  },

  async onToggleBBoard() {
    playClick("connector");
    bumpActionEpoch();
    const nextConn = !state.b_board_connected;
    const next = await apiPost("/api/board", { b_board_connected: nextConn });
    applyState(next);
    if (nextConn && next.controls.a_c_conflict) {
      showToast("⚠ 已插上 B 板（C 板恢复供电），A板 TX8 仍为垂直将导致控制总线冲突", true);
    } else {
      showToast(nextConn ? "已插上 B 板（数据通路板恢复供电）" : "已拔下 B 板（B/C 板一并断电，仅 A 板独立运行）");
    }
  },

  async onToggleCBoard() {
    playClick("connector");
    bumpActionEpoch();
    const nextConn = !state.c_board_connected;
    const next = await apiPost("/api/board", { c_board_connected: nextConn });
    applyState(next);
    if (nextConn && !next.b_board_connected) {
      showToast("已插上 C 板（当前 B 板未插接，C 板暂未上电）");
    } else if (nextConn && next.controls.a_c_conflict) {
      showToast("⚠ 已插上 C板，但 A板 TX8 仍为垂直！请将 A板 TX8 拨至水平以免控制总线冲突", true);
    } else {
      showToast(nextConn ? "已插上 C 板（微程序控制板）" : "已拔下 C 板（掉电清零 μAR/MIR/IR，仅 A+B 运行）");
    }
  },

  async onPowerReset() {
    playClick("connector");
    bumpActionEpoch();
    applyState(await apiPost("/api/reset"));
    await fetchAndRenderCm();
    const curAddr = editorAddress() ?? 0;
    loadCmAddrIntoEditor(curAddr);
    showToast("已断电重启（开关/跳线/板卡连接/飞线与 2816 EEPROM 保留）");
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
    clampScopeToViewport();
    renderProbePinsAndCables();
    refreshScope(true);
  },

  async onOpenPatch() {
    await renderExternalAndPatchModal(true);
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
  if (!newState) return;
  if (typeof newState.state_seq === "number") {
    if (newState.state_seq < lastAppliedSeq) return;
    lastAppliedSeq = newState.state_seq;
  }
  state = newState;

  const pulseBusVal =
    state.last_t4_bus_value !== null && state.last_t4_bus_value !== undefined
      ? state.last_t4_bus_value
      : (state.last_t3_u18_bus_value !== null && state.last_t3_u18_bus_value !== undefined
          ? state.last_t3_u18_bus_value
          : null);

  if (lastT1PulseId === null) {
    lastT1PulseId = state.t1_pulse_id;
  } else if (state.t1_pulse_id > lastT1PulseId) {
    lastT1PulseId = state.t1_pulse_id;
    t1BlinkOn = true;
    clearTimeout(t1Timer);
    t1Timer = setTimeout(() => {
      t1BlinkOn = false;
      document.getElementById("sled-T1")?.classList.remove("on");
    }, 160);

    if (pulseBusVal !== null) {
      busFlashVal = pulseBusVal;
      clearTimeout(busFlashTimer);
      busFlashTimer = setTimeout(() => {
        busFlashVal = null;
        renderBoardHardware();
      }, 240);
    }
  } else if (state.t1_pulse_id < lastT1PulseId) {
    // Power reset brought t1_pulse_id back to 0: clear transient LEDs without false blink
    lastT1PulseId = state.t1_pulse_id;
    clearTimeout(t1Timer);
    t1BlinkOn = false;
    clearTimeout(busFlashTimer);
    busFlashVal = null;
  }

  // CLR or power reset clears backend pulse memory -> drop residual BUS/T1 glow immediately
  if (pulseBusVal === null) {
    clearTimeout(busFlashTimer);
    busFlashVal = null;
  }
  if (state.stop_reason === "CLR" || state.t1_pulse_id === 0) {
    clearTimeout(t1Timer);
    t1BlinkOn = false;
  }

  if (state.controls.patch_oscillation) {
    showToast("⚠ 检测到组合逻辑飞线反馈振荡环路", true);
  } else if (state.controls.control_contention) {
    const sigs = (state.controls.contention_signals || []).slice(0, 6).join(", ");
    showToast(`⚠ 控制总线冲突(A板 TX8 未置水平): ${sigs}`, true);
  } else if (state.bus.contention) {
    showToast(`⚠ 总线冲突: ${state.bus.drivers.join(" + ")}`, true);
  }

  manageContinuousLoop();
  renderBoardHardware();
  if (scopeVisible) refreshScope(false);
  if (!progBackdrop.classList.contains("hidden")) renderCmTable();
  if (document.getElementById("patchDialog")?.open) renderExternalLiveBadges();
}

function manageContinuousLoop() {
  if (contLoopTimer) {
    clearTimeout(contLoopTimer);
    contLoopTimer = null;
  }
  if (!state || !state.running || pollInFlight) return;

  // Read-only poll of the authoritative backend clock thread (browser never pushes CPU ticks)
  const intervalMs = 80;
  const myEpoch = actionEpoch;

  contLoopTimer = setTimeout(async () => {
    contLoopTimer = null;
    if (!state || !state.running || myEpoch !== actionEpoch || pollInFlight) return;
    pollInFlight = true;
    try {
      const next = await apiGet("/api/state");
      pollInFlight = false;
      if (myEpoch !== actionEpoch) {
        manageContinuousLoop();
        return;
      }
      applyState(next);
    } catch {
      pollInFlight = false;
      if (state && state.running) {
        contLoopTimer = setTimeout(() => manageContinuousLoop(), 250);
      }
    }
  }, intervalMs);
}

function renderExternalLiveBadges() {
  const sec = document.getElementById("externalSection");
  if (!sec || !state?.external) return;
  const outputs = state.external.gate_outputs || {};
  for (const tag of sec.querySelectorAll("[data-ext-gate-out]")) {
    const gid = tag.dataset.extGateOut;
    const val = outputs[gid] ?? "0";
    tag.textContent = `= ${val}`;
    tag.classList.toggle("is-x", val === "X");
    tag.classList.toggle("is-z", val === "Z");
  }
}

async function renderExternalAndPatchModal(refreshCatalog = false) {
  if (refreshCatalog || !patchCatalogCache) {
    const [patchData, extData] = await Promise.all([apiGet("/api/patch"), apiGet("/api/external")]);
    patchCatalogCache = { patchData, extData };
  }
  const { patchData, extData } = patchCatalogCache;
  const { inputs, sources, groups } = patchData;

  // 1. Render External Breadboard Circuits section
  const extSec = document.getElementById("externalSection");
  extSec.replaceChildren();

  const extTitle = document.createElement("div");
  extTitle.className = "patch-group-title";
  extTitle.textContent = "外部面包板电路（逻辑输入 / 组合逻辑门 / 8位三态总线端口）";
  extSec.append(extTitle);

  // External logic inputs EXT_IN0..EXT_IN3
  const inRow = document.createElement("div");
  inRow.className = "ext-inputs-row";
  const curInputs = state?.external?.inputs || extData.inputs || {};
  for (const name of Object.keys(curInputs)) {
    const val = Number(curInputs[name] || 0);
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `ext-toggle-btn${val ? " active" : ""}`;
    btn.textContent = `${name} = ${val}`;
    btn.addEventListener("click", async () => {
      try {
        applyState(await apiPost("/api/external", { action: "set_input", name, value: val ? 0 : 1 }));
        await renderExternalAndPatchModal(true);
      } catch (err) {
        showToast(err.message, true);
      }
    });
    inRow.append(btn);
  }
  extSec.append(inRow);

  // Existing external gates
  const gateList = document.createElement("div");
  gateList.className = "ext-list";
  const curGates = state?.external?.gates || extData.gates || {};
  const gateOutputs = state?.external?.gate_outputs || {};
  for (const [gid, cfg] of Object.entries(curGates)) {
    const item = document.createElement("div");
    item.className = "ext-item";
    const info = document.createElement("span");
    info.textContent = `EXT:${gid} = ${cfg.op}(${(cfg.inputs || []).join(", ")}) `;
    const outSpan = document.createElement("span");
    const outVal = gateOutputs[gid] ?? "0";
    outSpan.className = `ext-state-tag${outVal === "X" ? " is-x" : outVal === "Z" ? " is-z" : ""}`;
    outSpan.dataset.extGateOut = gid;
    outSpan.textContent = `= ${outVal}`;
    info.append(outSpan);
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "ext-del-btn";
    delBtn.textContent = "删除";
    delBtn.addEventListener("click", async () => {
      try {
        applyState(await apiPost("/api/external", { action: "remove_gate", id: gid }));
        await populateScopeProbes();
        await renderExternalAndPatchModal(true);
      } catch (err) {
        showToast(err.message, true);
      }
    });
    item.append(info, delBtn);
    gateList.append(item);
  }
  extSec.append(gateList);

  // Add external combinational gate form
  const gateForm = document.createElement("div");
  gateForm.className = "ext-form";
  const gIdIn = document.createElement("input");
  gIdIn.placeholder = "门ID 如 G1";
  gIdIn.style.width = "74px";
  const gOpSel = document.createElement("select");
  for (const op of (extData.valid_ops || ["NAND", "AND", "OR", "NOR", "XOR", "XNOR", "NOT", "BUF"])) {
    gOpSel.add(new Option(op, op));
  }
  gOpSel.value = "NAND";
  const gInputsIn = document.createElement("input");
  gInputsIn.placeholder = "输入信号(逗号分隔) 如 P9,IR7,T4";
  gInputsIn.style.flex = "1";
  gInputsIn.style.minWidth = "170px";
  const gAddBtn = document.createElement("button");
  gAddBtn.type = "button";
  gAddBtn.textContent = "添加逻辑门";
  gAddBtn.addEventListener("click", async () => {
    const id = gIdIn.value.trim();
    const ins = gInputsIn.value.split(",").map((s) => s.trim()).filter(Boolean);
    if (!id || !ins.length) return showToast("请输入门 ID 及至少一个输入信号", true);
    try {
      applyState(await apiPost("/api/external", { action: "set_gate", id, op: gOpSel.value, inputs: ins }));
      await populateScopeProbes();
      await renderExternalAndPatchModal(true);
      showToast(`已添加外部逻辑门 EXT:${id}`);
    } catch (err) {
      showToast(err.message, true);
    }
  });
  gateForm.append(gIdIn, gOpSel, gInputsIn, gAddBtn);
  extSec.append(gateForm);

  // Existing external 8-bit tri-state bus ports
  const portList = document.createElement("div");
  portList.className = "ext-list";
  const curPorts = state?.external?.bus_ports || extData.bus_ports || {};
  for (const [pid, cfg] of Object.entries(curPorts)) {
    const item = document.createElement("div");
    item.className = "ext-item";
    const info = document.createElement("span");
    info.textContent = `总线口 EXT(${pid}): 0x${hex2(cfg.data)} · ${cfg.active_low ? "低有效" : "高有效"} OE=${cfg.oe_source}`;
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "ext-del-btn";
    delBtn.textContent = "删除";
    delBtn.addEventListener("click", async () => {
      try {
        applyState(await apiPost("/api/external", { action: "remove_bus_port", id: pid }));
        await renderExternalAndPatchModal(true);
      } catch (err) {
        showToast(err.message, true);
      }
    });
    item.append(info, delBtn);
    portList.append(item);
  }
  extSec.append(portList);

  // Add external 8-bit tri-state bus port form
  const portForm = document.createElement("div");
  portForm.className = "ext-form";
  const pIdIn = document.createElement("input");
  pIdIn.placeholder = "端口ID 如 IO1";
  pIdIn.style.width = "74px";
  const pDataIn = document.createElement("input");
  pDataIn.placeholder = "字节Hex 如 5A";
  pDataIn.style.width = "76px";
  const pOeSel = document.createElement("select");
  for (const src of sources) pOeSel.add(new Option(src, src));
  pOeSel.value = sources.includes("/P10") ? "/P10" : sources[0];
  const pLowLbl = document.createElement("label");
  pLowLbl.style.display = "inline-flex";
  pLowLbl.style.alignItems = "center";
  pLowLbl.style.gap = "3px";
  pLowLbl.style.fontSize = "11px";
  const pLowChk = document.createElement("input");
  pLowChk.type = "checkbox";
  pLowChk.checked = true;
  pLowLbl.append(pLowChk, "低有效");
  const pAddBtn = document.createElement("button");
  pAddBtn.type = "button";
  pAddBtn.textContent = "添加总线口";
  pAddBtn.addEventListener("click", async () => {
    const id = pIdIn.value.trim();
    const rawHex = pDataIn.value.trim();
    if (!id || !/^[0-9a-f]{1,2}$/i.test(rawHex)) return showToast("请输入端口 ID 与 1 字节十六进制数据 (00~FF)", true);
    try {
      applyState(await apiPost("/api/external", {
        action: "set_bus_port",
        id,
        data: parseInt(rawHex, 16),
        oe_source: pOeSel.value,
        active_low: pLowChk.checked,
      }));
      await renderExternalAndPatchModal(true);
      showToast(`已添加外部总线口 EXT(${id})`);
    } catch (err) {
      showToast(err.message, true);
    }
  });
  portForm.append(pIdIn, pDataIn, pOeSel, pLowLbl, pAddBtn);
  extSec.append(portForm);

  // 2. Render Patch Wire selectors (with live dynamic sources including EXT:<id>)
  const panel = document.getElementById("patchInputs");
  panel.replaceChildren();
  const sections = groups && groups.length
    ? groups
    : [{ group: "全部接线输入", pins: Object.keys(inputs) }];
  for (const sec of sections) {
    const block = document.createElement("div");
    const title = document.createElement("div");
    title.className = "patch-group-title";
    title.textContent = sec.group;
    const grid = document.createElement("div");
    grid.className = "patch-group-grid";
    for (const pin of sec.pins) {
      const jumper = inputs[pin];
      if (!jumper) continue;
      const label = document.createElement("label");
      label.textContent = `${pin} · ${jumper.replace("_", " ")}`;
      const select = document.createElement("select");
      select.dataset.pin = pin;
      select.add(new Option("未接线", ""));
      for (const source of sources) select.add(new Option(source, source));
      select.value = state?.patch_wires?.[pin] || "";
      select.addEventListener("change", async () => {
        select.disabled = true;
        try {
          bumpActionEpoch();
          applyState(await apiPost("/api/patch", { pin, source: select.value || null }));
        } catch (err) {
          select.value = state.patch_wires[pin] || "";
          showToast(err.message, true);
        } finally {
          select.disabled = false;
        }
      });
      label.append(select);
      grid.append(label);
    }
    block.append(title, grid);
    panel.append(block);
  }
}

function renderBoardHardware() {
  if (!state) return;
  const bConn = state.b_board_connected !== false;
  const cPow = state.c_board_powered ?? (bConn && state.c_board_connected);

  // 1. B-BOARD & C-BOARD physical seated / unplugged & power-chain states
  document.getElementById("pcb-B")?.classList.toggle("unplugged", !bConn);
  document.getElementById("baConnector")?.classList.toggle("unplugged", !bConn);
  document.getElementById("pcb-C")?.classList.toggle("unplugged", !state.c_board_connected);
  document.getElementById("pcb-C")?.classList.toggle("unpowered", !cPow);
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

  // 4. KDP & INTR latching visual states + active external patch-wire/circuit badge
  document.getElementById("btn-KDP")?.classList.toggle("latched", !!state.kdp);
  document.getElementById("btn-INTR")?.classList.toggle("latched", bConn && !!state.registers.INTR);
  const patchBtn = document.getElementById("btnPatch");
  if (patchBtn) {
    const wireCount = Object.keys(state.patch_wires || {}).length;
    const extCount =
      Object.keys(state.external?.gates || {}).length +
      Object.keys(state.external?.bus_ports || {}).length;
    const total = wireCount + extCount;
    patchBtn.textContent = total > 0 ? `实验接线 · ${total}` : "实验接线";
    patchBtn.classList.toggle("has-wires", total > 0);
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
    uAR: [7, cPow ? state.leds.uAR : 0],
    IR:  [8, cPow ? state.leds.IR  : 0],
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
    PWR_A:    state.leds.PWR_A ?? 1,
    INTR_LED: state.leds.INTR,
    CN8_LED:  state.leds.CN8,
    CY_LED:   state.leds.CY,
    PWR_B:    state.leds.PWR_B ?? (bConn ? 1 : 0),
    PWR_C:    state.leds.PWR_C ?? (cPow ? 1 : 0),
    P1:       cPow ? state.leds.P.P1 : 0,
    P2:       cPow ? state.leds.P.P2 : 0,
    P3:       cPow ? state.leds.P.P3 : 0,
    P4:       cPow ? state.leds.P.P4 : 0,
    P5:       cPow ? state.leds.P.P5 : 0,
    P6:       cPow ? state.leds.P.P6 : 0,
  };
  for (const [id, on] of Object.entries(singleMap)) {
    document.getElementById(`sled-${id}`)?.classList.toggle("on", !!on);
  }

  renderMonitorHud();
  renderProbePinsAndCables();
}

function formatBitsGrouped(bits) {
  if (!bits) return "";
  return bits.length > 4 ? `${bits.slice(0, bits.length - 4)} ${bits.slice(-4)}` : bits;
}

function formatHex4Val(val, xMask = 0, zMask = 0, width = 8, bitsStr = "") {
  const fullMask = (1 << width) - 1;
  const xm = xMask & fullMask;
  const zm = zMask & fullMask;
  let bits = bitsStr;
  if (!bits) {
    bits = "";
    for (let b = width - 1; b >= 0; b -= 1) {
      if ((zm >> b) & 1) bits += "Z";
      else if ((xm >> b) & 1) bits += "X";
      else bits += ((val >> b) & 1) ? "1" : "0";
    }
  }
  if (zm === fullMask) return { text: "ZZ", tone: "is-z", bits };
  if (xm === fullMask) return { text: "XX", tone: "is-x", bits };
  if (xm || zm) {
    const nibbles = Math.ceil(width / 4);
    let out = "";
    for (let i = nibbles - 1; i >= 0; i -= 1) {
      const shift = i * 4;
      const nMask = Math.min(0xF, fullMask >> shift);
      const nx = (xm >> shift) & nMask;
      const nz = (zm >> shift) & nMask;
      if (!nx && !nz) out += ((val >> shift) & nMask).toString(16).toUpperCase();
      else if (!nx && nz === nMask) out += "Z";
      else out += "X";
    }
    return { text: `${out}H`, tone: xm ? "is-x" : "is-z", bits };
  }
  const hexWidth = Math.ceil(width / 4);
  return {
    text: `${(val & fullMask).toString(16).toUpperCase().padStart(hexWidth, "0")}H`,
    tone: "",
    bits,
  };
}

function makeMonPill(text, tone = "") {
  const el = document.createElement("span");
  el.className = tone ? `mon-pill ${tone}` : "mon-pill";
  el.textContent = text;
  return el;
}

function makeBusRow(name, valText, valTone, bitsText, subRight, rowTone = "") {
  const row = document.createElement("div");
  row.className = rowTone ? `mon-bus-row ${rowTone}` : "mon-bus-row";
  const top = document.createElement("div");
  top.className = "mon-row-top";
  const lbl = document.createElement("span");
  lbl.className = "mon-name";
  lbl.textContent = name;
  const val = document.createElement("span");
  val.className = valTone ? `mon-val ${valTone}` : "mon-val";
  val.textContent = valText;
  top.append(lbl, val);

  const sub = document.createElement("div");
  sub.className = "mon-row-sub";
  const bits = document.createElement("span");
  bits.className = valTone ? `mon-bits ${valTone}` : "mon-bits";
  bits.textContent = formatBitsGrouped(bitsText);
  const right = document.createElement("span");
  right.textContent = subRight;
  sub.append(bits, right);

  row.append(top, sub);
  return row;
}

function renderMonitorHud() {
  if (!state || !monitorUnit || monitorUnit.classList.contains("collapsed")) return;

  const bConn = state.b_board_connected !== false;
  const cPow = state.c_board_powered ?? (bConn && state.c_board_connected);
  const regs = state.registers || {};
  const regX = state.registers_unknown || {};
  const regBits = state.registers_bits || {};
  const ctrl = state.controls || {};
  const bus = state.bus || {};
  const alu = state.alu || {};

  // 1. Control source, board power & clock summary pills
  const metaEl = document.getElementById("monMeta");
  metaEl.replaceChildren();
  const srcMeta = {
    A_BOARD: ["控源: A板手动", "is-ok"],
    C_BOARD: ["控源: C板微程序", "is-ok"],
    "A+C": ["⚠ A/C控制冲突", "is-err"],
    NONE: ["控源: 断开(TX8水平)", "is-warn"],
  }[ctrl.source] || [`控源: ${ctrl.source || "?"}`, ""];
  metaEl.append(makeMonPill(srcMeta[0], srcMeta[1]));
  metaEl.append(makeMonPill(
    !bConn ? "仅A板(B/C断电)" : (cPow ? "A+B+C 联机" : "A+B板"),
    !bConn ? "is-warn" : "",
  ));
  metaEl.append(makeMonPill(
    `${state.kdp ? "单拍" : (state.running ? "连续运行" : "连续待机")} · #${state.cycle_count ?? 0}`,
    state.running ? "is-ok" : "",
  ));

  // 2. BUS / SW / ALU live readouts
  const busList = document.getElementById("monBusList");
  busList.replaceChildren();
  const busFmt = formatHex4Val(bus.value ?? 0, bus.x_mask ?? 0, bus.z_mask ?? 0, 8, bus.bit_states || "");
  const busDrivers = bus.drivers || [];
  const busSub = bus.contention
    ? `⚠ 冲突: ${busDrivers.join(" + ")}`
    : (bus.floating ? "浮空 Z" : (busDrivers.length ? `驱动: ${busDrivers.join(", ")}` : "不确定驱动"));
  busList.append(makeBusRow(
    "BUS",
    bus.floating ? "ZZ (浮空)" : busFmt.text,
    busFmt.tone,
    busFmt.bits,
    busSub,
    bus.contention || bus.x_mask ? "is-err" : "",
  ));

  const swByte = state.sw_byte ?? 0;
  busList.append(makeBusRow("SW7..0", `${hex2(swByte)}H`, "", swByte.toString(2).padStart(8, "0"), "数据开关"));

  if (!bConn) {
    busList.append(makeBusRow("ALU F", "断电", "is-z", "ZZZZZZZZ", "B板未连接"));
  } else {
    const aluFmt = formatHex4Val(alu.f ?? 0, alu.f_x ?? 0, 0, 8, alu.f_bits || "");
    busList.append(makeBusRow("ALU F", aluFmt.text, aluFmt.tone, aluFmt.bits, alu.desc || ""));
  }

  // 3. Registers grid (B-board & C-board)
  const regGrid = document.getElementById("monRegGrid");
  regGrid.replaceChildren();
  const regSpecs = [
    ["DR1", "DR1", 8, bConn],
    ["DR2", "DR2", 8, bConn],
    ["R0", "R0", 8, bConn],
    ["R1", "R1", 8, bConn],
    ["R2", "R2", 8, bConn],
    ["R3", "R3", 8, bConn],
    ["AR", "AR", 8, bConn],
    ["PC", "PC", 8, bConn],
    ["μAR", "uAR", 7, cPow],
    ["IR", "IR", 8, cPow],
  ];
  for (const [label, key, width, powered] of regSpecs) {
    const card = document.createElement("div");
    const xm = regX[key] ?? 0;
    const fmt = powered
      ? formatHex4Val(regs[key] ?? 0, xm, 0, width, regBits[key] || "")
      : { text: "断电", tone: "is-z", bits: "Z".repeat(width) };
    card.className = `mon-reg-card${!powered ? " is-off" : (fmt.tone === "is-x" ? " is-x" : "")}`;
    const top = document.createElement("div");
    top.className = "mon-row-top";
    const nm = document.createElement("span");
    nm.className = "mon-name";
    nm.textContent = label;
    const val = document.createElement("span");
    val.className = fmt.tone ? `mon-val ${fmt.tone}` : "mon-val";
    val.textContent = fmt.text;
    top.append(nm, val);

    const bits = document.createElement("div");
    bits.className = fmt.tone ? `mon-bits ${fmt.tone}` : "mon-bits";
    bits.textContent = formatBitsGrouped(fmt.bits);
    card.append(top, bits);
    regGrid.append(card);
  }

  // 4. 1-bit status flags
  const flagsEl = document.getElementById("monFlags");
  flagsEl.replaceChildren();
  const ofIsX = bConn && (((regs.R3 ?? 0) | (regX.R3 ?? 0)) === 0xFF) && Boolean(regX.R3);
  const flagSpecs = [
    ["CY", bConn ? (regX.CY ? "X" : String(regs.CY ?? 0)) : "Z"],
    ["INTR", bConn ? (regX.INTR ? "X" : String(regs.INTR ?? 0)) : "Z"],
    ["OF", bConn ? (ofIsX ? "X" : String(regs.OF ?? 0)) : "Z"],
    ["TL-R", bConn ? (regX.TL ? "X" : String(regs.TL ?? 0)) : "Z"],
    ["TL-L", bConn ? (regX["TL-L"] ? "X" : String(regs["TL-L"] ?? 0)) : "Z"],
  ];
  for (const [label, v] of flagSpecs) {
    const tag = document.createElement("span");
    tag.className = `mon-flag${v === "1" ? " is-on" : (v === "X" ? " is-x" : "")}`;
    tag.textContent = `${label}=${v}`;
    flagsEl.append(tag);
  }

  // 5. Current MIR microinstruction (when C-board is powered)
  const mirEl = document.getElementById("monMir");
  if (cPow) {
    mirEl.classList.remove("hidden");
    const mirHex = regX.MIR
      ? "XXXXXXXX"
      : ((regs.MIR >>> 0).toString(16).toUpperCase().padStart(8, "0"));
    const srcTag = regs.MIR_source_uAR !== null && regs.MIR_source_uAR !== undefined
      ? `[${hex2(regs.MIR_source_uAR)}H] `
      : "";
    const detail = [regs.CM_label, regs.MIR_desc].filter(Boolean).join(" · ");
    mirEl.textContent = `MIR ${srcTag}${mirHex}${detail ? ` — ${detail}` : ""}`;
  } else {
    mirEl.classList.add("hidden");
  }

  // 6. Current RAM[AR] readout + non-zero / active RAM cells
  const ramCur = document.getElementById("monRamCur");
  const ramList = document.getElementById("monRamList");
  ramCur.replaceChildren();
  ramList.replaceChildren();
  ramCur.classList.remove("is-x");

  if (!bConn) {
    ramCur.textContent = "B板未连接（M2114 断电）";
    return;
  }

  const ramData = state.ram || [];
  const ramX = state.ram_unknown || [];
  const arVal = (regs.AR ?? 0) & 0xFF;
  const arUnknown = Boolean(regX.AR);

  if (arUnknown) {
    ramCur.classList.add("is-x");
    ramCur.textContent = `⚠ AR=${formatBitsGrouped(regBits.AR || "XXXXXXXX")}（含未知位，无法读写 RAM）`;
  } else {
    const rv = ramData[arVal] ?? 0;
    const rx = ramX[arVal] ?? 0;
    const rf = formatHex4Val(rv, rx, 0, 8);
    if (rf.tone === "is-x") ramCur.classList.add("is-x");

    const top = document.createElement("div");
    top.className = "mon-row-top";
    const lbl = document.createElement("span");
    lbl.className = "mon-name";
    lbl.textContent = `RAM[${hex2(arVal)}H]`;
    const val = document.createElement("span");
    val.className = rf.tone ? `mon-val ${rf.tone}` : "mon-val";
    val.textContent = rf.text;
    top.append(lbl, val);

    const sub = document.createElement("div");
    sub.className = "mon-row-sub";
    const bits = document.createElement("span");
    bits.className = rf.tone ? `mon-bits ${rf.tone}` : "mon-bits";
    bits.textContent = formatBitsGrouped(rf.bits);
    const csUnknown = Array.isArray(ctrl.x_signals) && ctrl.x_signals.includes("CS");
    const ramMode = state.jumpers?.B_TX10 !== "left"
      ? ["B_TX10右位(封锁)", "is-warn"]
      : (csUnknown
          ? ["CS=X(未知)", "is-err"]
          : (ctrl.CS && ctrl.WE
              ? ["CS=1 WE=1(写)", "is-warn"]
              : (ctrl.CS ? ["CS=1 读出中", "is-ok"] : ["CS=0 未片选", ""])));
    sub.append(bits, makeMonPill(ramMode[0], ramMode[1]));
    ramCur.append(top, sub);
  }

  const lastW = state.ram_meta?.last_written;
  const lastR = state.ram_meta?.last_read;
  let shown = 0;
  for (let addr = 0; addr < ramData.length; addr += 1) {
    const v = ramData[addr] ?? 0;
    const xm = ramX[addr] ?? 0;
    if (v === 0 && xm === 0 && addr !== lastW && addr !== lastR) continue;
    const cell = document.createElement("div");
    const rf = formatHex4Val(v, xm, 0, 8);
    const isAr = !arUnknown && addr === arVal;
    cell.className = `mon-ram-cell${isAr ? " is-ar" : ""}${rf.tone === "is-x" ? " is-x" : ""}`;
    const aSpan = document.createElement("span");
    aSpan.textContent = `${hex2(addr)}H`;
    const vSpan = document.createElement("b");
    vSpan.textContent = rf.text;
    cell.append(aSpan, vSpan);
    ramList.append(cell);
    shown += 1;
  }
  if (shown === 0) {
    const empty = document.createElement("div");
    empty.className = "mon-ram-empty";
    empty.textContent = "全部 256 单元均为 00H";
    ramList.append(empty);
  }
}

function getProbeAnchorElement(pinName) {
  const direct = document.getElementById(`pin-${pinName}`);
  if (direct) return direct;
  if (/^BUS[0-7]$/.test(pinName)) return document.getElementById(`led-BUS-${pinName.slice(3)}`);
  if (/^AR[0-7]$/.test(pinName)) return document.getElementById(`led-AR-${pinName.slice(2)}`);
  if (/^MAR[0-6]$/.test(pinName)) return document.getElementById(`led-uAR-${pinName.slice(3)}`);
  if (/^\/?IR[0-7]$/.test(pinName)) {
    const bit = pinName.slice(-1);
    return document.getElementById(`led-IR-${bit}`);
  }
  if (/^\/?P([1-6])$/.test(pinName)) return document.getElementById(`sled-P${pinName.slice(-1)}`);
  if (/^\/?P([7-9]|1[0-5])$/.test(pinName)) return document.getElementById("cPatchHeader");
  if (/^\/MS[0-3]$/.test(pinName)) {
    const bit = Number(pinName.slice(3));
    return document.getElementById(`jmp-C_TX${7 - bit}`);
  }
  if (pinName === "INTR") return document.getElementById("sled-INTR_LED");
  if (pinName === "OF") return document.getElementById("jmp-B_TX15");
  if (pinName === "TL-R" || pinName === "TL-L") return document.getElementById("jmp-B_TX13");
  const shiftMap = {
    "R0-SR": "B_TX3", "R0H": "B_TX3", "R0-SL": "B_TX4", "R0L": "B_TX4",
    "R1-SR": "B_TX5", "R1H": "B_TX5", "R1-SL": "B_TX6", "R1L": "B_TX6",
    "R2-SR": "B_TX7", "R2H": "B_TX7", "R2-SL": "B_TX8", "R2L": "B_TX8",
  };
  if (shiftMap[pinName]) return document.getElementById(`jmp-${shiftMap[pinName]}`);
  if (pinName.startsWith("/") && pinName.endsWith("-BUS")) {
    const id = pinName.slice(1).replace("-", "_");
    return document.getElementById(`sled-${id}`);
  }
  if (pinName.startsWith("EXT_IN") || pinName.startsWith("EXT:")) {
    return document.getElementById("btnPatch");
  }
  return (
    document.getElementById(`sw-${pinName}`) ||
    document.getElementById(`sled-${pinName}`) ||
    document.getElementById("pcb-B")
  );
}

function renderProbePinsAndCables() {
  for (const name of Object.keys(PIN_SUITCASE_POS)) {
    const pin = document.getElementById(`pin-${name}`);
    if (!pin) continue;
    pin.classList.toggle("ch1", scopeVisible && scopeCh1 === name);
    pin.classList.toggle("ch2", scopeVisible && scopeCh2 === name);
  }

  // Draw live viewport-space probe cables from PCB pin/anchor directly to the dragged scope bezel
  cableOverlay.replaceChildren();
  if (!scopeVisible) return;
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  cableOverlay.setAttribute("viewBox", `0 0 ${vw} ${vh}`);
  const scopeRect = scopeUnit.getBoundingClientRect();
  if (!scopeRect.width || !scopeRect.height) return;

  const ns = "http://www.w3.org/2000/svg";
  const drawCable = (pinName, color, jackFracY) => {
    const anchor = getProbeAnchorElement(pinName);
    if (!anchor) return;
    const ar = anchor.getBoundingClientRect();
    const sx = ar.left + ar.width / 2;
    const sy = ar.top + ar.height / 2;

    const scopeCenterX = scopeRect.left + scopeRect.width / 2;
    const attachLeft = sx <= scopeCenterX;
    const ex = attachLeft ? scopeRect.left + 2 : scopeRect.right - 2;
    const ey = Math.max(
      scopeRect.top + 36,
      Math.min(scopeRect.bottom - 20, scopeRect.top + scopeRect.height * jackFracY),
    );
    const dx = ex - sx;
    const dir = attachLeft ? -1 : 1;
    const bend = Math.max(48, Math.min(180, Math.abs(dx) * 0.45));
    const cx1 = sx + (dx >= 0 ? bend : -bend);
    const cy1 = sy + 28;
    const cx2 = ex + dir * bend;
    const cy2 = ey + 18;

    const path = document.createElementNS(ns, "path");
    path.setAttribute("d", `M ${sx.toFixed(1)} ${sy.toFixed(1)} C ${cx1.toFixed(1)} ${cy1.toFixed(1)}, ${cx2.toFixed(1)} ${cy2.toFixed(1)}, ${ex.toFixed(1)} ${ey.toFixed(1)}`);
    path.setAttribute("fill", "none");
    path.setAttribute("stroke", color);
    path.setAttribute("stroke-width", "3");
    path.setAttribute("stroke-linecap", "round");
    path.setAttribute("opacity", "0.9");
    cableOverlay.appendChild(path);

    for (const [px, py, rad] of [[sx, sy, 4.2], [ex, ey, 4.8]]) {
      const dot = document.createElementNS(ns, "circle");
      dot.setAttribute("cx", px.toFixed(1));
      dot.setAttribute("cy", py.toFixed(1));
      dot.setAttribute("r", String(rad));
      dot.setAttribute("fill", color);
      dot.setAttribute("stroke", "#0b0d10");
      dot.setAttribute("stroke-width", "1.4");
      cableOverlay.appendChild(dot);
    }
  };
  drawCable(scopeCh1, "#facc15", 0.62);
  drawCable(scopeCh2, "#22d3ee", 0.72);
}

// ---------------- Bench Dual-Trace Oscilloscope ----------------

async function populateScopeProbes() {
  try {
    const { groups } = await apiGet("/api/scope/probes");
    if (!Array.isArray(groups) || !groups.length) return;
    for (const [id, current] of [["scopeCh1", scopeCh1], ["scopeCh2", scopeCh2]]) {
      const sel = document.getElementById(id);
      if (!sel) continue;
      sel.replaceChildren();
      for (const grp of groups) {
        const og = document.createElement("optgroup");
        og.label = grp.group;
        for (const p of grp.probes) {
          og.append(new Option(p, p));
        }
        sel.append(og);
      }
      sel.value = current;
    }
  } catch {
    // Fallback to static options in index.html
  }
}

async function refreshScope(urgent = false) {
  if (!scopeVisible) return;
  if (scopeInFlight) {
    if (urgent) {
      scopeAbortController?.abort();
    } else {
      scopePending = true;
      return;
    }
  }
  scopeInFlight = true;
  scopePending = false;
  const controller = new AbortController();
  scopeAbortController = controller;
  const request = ++scopeRequest;
  const reqCh1 = scopeCh1;
  const reqCh2 = scopeCh2;
  const reqTb = scopeTimebase;
  try {
    const data = await apiGet(
      `/api/scope?ch1=${encodeURIComponent(reqCh1)}&ch2=${encodeURIComponent(reqCh2)}&timebase=${reqTb}`,
      controller.signal,
    );
    if (request < lastScopeRequest || data.ch1 !== scopeCh1 || data.ch2 !== scopeCh2 ||
        data.timebase_ns_per_div !== scopeTimebase) {
      return;
    }
    lastScopeRequest = request;
    lastScopeData = data;
    const freqTag = data.clock_active
      ? (data.triggered === false ? `WAIT (${data.freq_label})` : data.freq_label)
      : (data.single_shot
          ? (data.triggered === false ? `SINGLE·WAIT (${data.freq_label})` : `SINGLE (${data.freq_label})`)
          : `STOP (${data.freq_label})`);
    document.getElementById("scopeFreqTag").textContent = freqTag;
    document.getElementById("scopeHint").textContent = data.hint;
    drawScope();
  } catch (err) {
    if (err?.name !== "AbortError") {
      showToast(`示波器采样失败: ${err.message}`, true);
    }
  } finally {
    if (scopeAbortController === controller) {
      scopeAbortController = null;
      scopeInFlight = false;
    }
    if (scopePending && scopeVisible) {
      scopePending = false;
      refreshScope(false);
    }
  }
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

  const { times_ns, y1, y2, y1_states, y2_states, total_ns } = lastScopeData;
  const drawTrace = (ys, states, baseY, amp, color, label) => {
    const n = times_ns.length;
    const stAt = (i) => (states ? states[i] : (ys[i] >= 0.5 ? "1" : "0"));

    // 1. Draw shaded 'X' (unknown/contention) bands & 'Z' (high-Z) dashed mid-lines
    let i = 0;
    while (i < n) {
      const st = stAt(i);
      if (st !== "X" && st !== "Z") { i += 1; continue; }
      let j = i + 1;
      while (j < n && stAt(j) === st) j += 1;
      const x0 = (times_ns[i] / total_ns) * W;
      const x1 = (times_ns[Math.min(j, n - 1)] / total_ns) * W;
      const span = Math.max(2, x1 - x0);
      if (st === "X") {
        ctx.save();
        ctx.fillStyle = "rgba(239, 68, 68, 0.28)";
        ctx.fillRect(x0, baseY - amp, span, amp);
        ctx.strokeStyle = "#ef4444";
        ctx.lineWidth = 1.6;
        ctx.beginPath();
        ctx.moveTo(x0, baseY - amp); ctx.lineTo(x0 + span, baseY - amp);
        ctx.moveTo(x0, baseY); ctx.lineTo(x0 + span, baseY);
        ctx.stroke();
        if (span >= 14) {
          ctx.fillStyle = "#fca5a5";
          ctx.font = "bold 9px ui-monospace, monospace";
          ctx.fillText("X", x0 + span / 2 - 3, baseY - amp / 2 + 3);
        }
        ctx.restore();
      } else {
        ctx.save();
        ctx.setLineDash([4, 4]);
        ctx.strokeStyle = "#94a3b8";
        ctx.lineWidth = 1.6;
        ctx.beginPath();
        ctx.moveTo(x0, baseY - amp * 0.5);
        ctx.lineTo(x0 + span, baseY - amp * 0.5);
        ctx.stroke();
        ctx.setLineDash([]);
        if (span >= 14) {
          ctx.fillStyle = "#cbd5e1";
          ctx.font = "bold 9px ui-monospace, monospace";
          ctx.fillText("Z", x0 + span / 2 - 3, baseY - amp * 0.5 - 3);
        }
        ctx.restore();
      }
      i = j;
    }

    // 2. Draw crisp digital 0/1 segments
    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    ctx.shadowColor = color;
    ctx.shadowBlur = 5;
    let inRun = false;
    ctx.beginPath();
    for (let k = 0; k < n; k++) {
      const st = stAt(k);
      if (st !== "0" && st !== "1") {
        inRun = false;
        continue;
      }
      const x = (times_ns[k] / total_ns) * W;
      const y = baseY - (st === "1" ? amp : 0);
      if (!inRun) {
        ctx.moveTo(x, y);
        inRun = true;
      } else {
        const prevSt = stAt(k - 1);
        if (st !== prevSt) ctx.lineTo(x, baseY - (prevSt === "1" ? amp : 0));
        ctx.lineTo(x, y);
      }
    }
    ctx.stroke();
    ctx.restore();

    ctx.fillStyle = color;
    ctx.font = "bold 11px ui-monospace, monospace";
    ctx.fillText(label, 7, baseY - amp - 6);
  };

  drawTrace(y1, y1_states, H * 0.42, H * 0.25, "#facc15", `CH1:${lastScopeData.ch1}`);
  drawTrace(y2, y2_states, H * 0.87, H * 0.25, "#22d3ee", `CH2:${lastScopeData.ch2}`);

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

  const hasWave = lastScopeData.clock_active || lastScopeData.single_shot;
  const busProbed = /^BUS[0-7]$/.test(scopeCh1) || /^BUS[0-7]$/.test(scopeCh2);

  if (!hasWave) {
    ctx.fillStyle = "rgba(245, 158, 11, 0.22)";
    ctx.fillRect(W - 134, 6, 128, 20);
    ctx.strokeStyle = "#f59e0b";
    ctx.strokeRect(W - 134, 6, 128, 20);
    ctx.fillStyle = "#fde68a";
    ctx.font = "bold 10px ui-monospace, monospace";
    ctx.fillText("STOP · 无连续触发", W - 125, 19);
  } else if (lastScopeData.triggered === false) {
    const waitTxt = lastScopeData.single_shot ? "SINGLE · 等待触发" : "WAIT · 等待触发";
    ctx.fillStyle = "rgba(245, 158, 11, 0.24)";
    ctx.fillRect(W - 134, 6, 128, 20);
    ctx.strokeStyle = "#f59e0b";
    ctx.strokeRect(W - 134, 6, 128, 20);
    ctx.fillStyle = "#fde68a";
    ctx.font = "bold 10px ui-monospace, monospace";
    ctx.fillText(waitTxt, W - 125, 19);
  } else if (lastScopeData.single_shot) {
    ctx.fillStyle = "rgba(34, 197, 94, 0.22)";
    ctx.fillRect(W - 132, 6, 126, 20);
    ctx.strokeStyle = "#22c55e";
    ctx.strokeRect(W - 132, 6, 126, 20);
    ctx.fillStyle = "#bbf7d0";
    ctx.font = "bold 10px ui-monospace, monospace";
    ctx.fillText("SINGLE · 单次捕获", W - 123, 19);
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
  } else if (lastScopeData.bus_contention && busProbed) {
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
  if (!hasWave) {
    dtEl.style.color = "#f59e0b";
    dtEl.textContent = `光标间距 ${fmtTimeNs(dt)}（停机无波形）`;
  } else if (lastScopeData.truncated && Math.max(tA, tB) > lastScopeData.captured_ns) {
    dtEl.style.color = "#f59e0b";
    dtEl.textContent = "光标超出已采集范围";
  } else if (lastScopeData.bus_contention && busProbed) {
    dtEl.style.color = "#f87171";
    dtEl.textContent = `Δt = ${fmtTimeNs(dt)}（⚠ 总线冲突）`;
  } else {
    dtEl.style.color = "#4ade80";
    dtEl.textContent = `Δt = ${fmtTimeNs(dt)}`;
  }
}

function clampScopeToViewport() {
  if (!scopeVisible) return;
  const margin = 8;
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const r = scopeUnit.getBoundingClientRect();
  if (!r.width || !r.height) return;
  const maxLeft = Math.max(margin, vw - r.width - margin);
  const maxTop = Math.max(margin, vh - r.height - margin);
  const clampedLeft = Math.min(Math.max(margin, r.left), maxLeft);
  const clampedTop = Math.min(Math.max(margin, r.top), maxTop);
  if (scopeUnit.style.left || r.left < margin || r.top < margin || r.right > vw - margin || r.bottom > vh - margin) {
    scopeUnit.style.right = "auto";
    scopeUnit.style.bottom = "auto";
    scopeUnit.style.left = `${Math.round(clampedLeft)}px`;
    scopeUnit.style.top = `${Math.round(clampedTop)}px`;
  }
}

// Make bench oscilloscope draggable on desk (clamped to viewport, cables live-tracked)
function wireScopeDrag() {
  const handle = document.getElementById("scopeDragHandle");
  let dragging = false, sx = 0, sy = 0, ox = 0, oy = 0, w = 0, h = 0;
  handle.addEventListener("mousedown", (e) => {
    if (e.target.closest("button")) return;
    dragging = true;
    const r = scopeUnit.getBoundingClientRect();
    sx = e.clientX; sy = e.clientY; ox = r.left; oy = r.top; w = r.width; h = r.height;
    scopeUnit.style.right = "auto";
    scopeUnit.style.bottom = "auto";
    scopeUnit.style.left = `${Math.round(ox)}px`;
    scopeUnit.style.top = `${Math.round(oy)}px`;
  });
  window.addEventListener("mousemove", (e) => {
    if (!dragging) return;
    const margin = 8;
    const maxLeft = Math.max(margin, window.innerWidth - w - margin);
    const maxTop = Math.max(margin, window.innerHeight - h - margin);
    const nextLeft = Math.min(Math.max(margin, ox + e.clientX - sx), maxLeft);
    const nextTop = Math.min(Math.max(margin, oy + e.clientY - sy), maxTop);
    scopeUnit.style.left = `${Math.round(nextLeft)}px`;
    scopeUnit.style.top = `${Math.round(nextTop)}px`;
    renderProbePinsAndCables();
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

  btnToggleMonitor?.addEventListener("click", () => {
    const collapsed = monitorUnit.classList.toggle("collapsed");
    btnToggleMonitor.textContent = collapsed ? "+" : "−";
    btnToggleMonitor.setAttribute("aria-expanded", String(!collapsed));
    if (!collapsed) renderMonitorHud();
  });

  document.getElementById("btnCloseScope").addEventListener("click", () => {
    scopeVisible = false;
    scopeUnit.classList.add("hidden");
    renderProbePinsAndCables();
  });
  document.getElementById("scopeCh1").addEventListener("change", (e) => {
    scopeCh1 = e.target.value;
    renderProbePinsAndCables();
    refreshScope(true);
  });
  document.getElementById("scopeCh2").addEventListener("change", (e) => {
    scopeCh2 = e.target.value;
    renderProbePinsAndCables();
    refreshScope(true);
  });
  document.getElementById("scopeTimebase").addEventListener("change", (e) => {
    scopeTimebase = Number(e.target.value);
    refreshScope(true);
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
      const res = await apiPost("/api/cm/write", { addr, hex: hexStr, label });
      bumpActionEpoch();
      await fetchAndRenderCm();
      if (res.state) applyState(res.state);
      else applyState(await apiGet("/api/state"));
      loadCmAddrIntoEditor(addr);
      showToast(`2816[${hex2(addr)}H] = 0x${hexStr.toUpperCase()} 写入完成`);
    } catch (err) {
      showToast(`写入失败: ${err.message}`, true);
      manageContinuousLoop();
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
      bumpActionEpoch();
      playClick("button");
      await fetchAndRenderCm();
      if (res.state) applyState(res.state);
      else applyState(await apiGet("/api/state"));
      const curAddr = editorAddress() ?? 0;
      loadCmAddrIntoEditor(curAddr);
      showToast(`2816 批量烧录成功（写入 ${res.imported} 条微指令）`);
    } catch (err) {
      showToast(`导入失败: ${err.message}`, true);
      manageContinuousLoop();
    }
  });
  document.getElementById("btnCmReset").addEventListener("click", async () => {
    playClick("button");
    try {
      const res = await apiPost("/api/cm/reset");
      bumpActionEpoch();
      await fetchAndRenderCm();
      if (res.state) applyState(res.state);
      else applyState(await apiGet("/api/state"));
      const curAddr = editorAddress() ?? 0;
      loadCmAddrIntoEditor(curAddr);
      showToast("已恢复 2816 出厂图 2-13 微程序");
    } catch (err) {
      showToast(`恢复失败: ${err.message}`, true);
      manageContinuousLoop();
    }
  });

  // Keyboard shortcuts: Cmd/Ctrl or plain +/-/0 = zoom/fit, Space = KQD, R = CLR, Esc = close/fit
  window.addEventListener("keydown", (e) => {
    const modalOpen = patchDialog.open || !progBackdrop.classList.contains("hidden");
    const active = document.activeElement;
    const tag = active?.tagName;
    const isFormControl = Boolean(
      tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA" || active?.isContentEditable,
    );
    const action = classifyShortcut(e, { modalOpen, isFormControl });
    if (!action) return;

    if (action === "zoom_in") {
      e.preventDefault();
      zoomByKeyboard(KEY_ZOOM_FACTOR, !e.repeat);
    } else if (action === "zoom_out") {
      e.preventDefault();
      zoomByKeyboard(1 / KEY_ZOOM_FACTOR, !e.repeat);
    } else if (action === "zoom_reset") {
      e.preventDefault();
      fitSuitcase(true);
      showZoomToast("适应窗口 (100%)");
    } else if (action === "kqd") {
      e.preventDefault();
      hwHandlers.onButton("KQD", document.getElementById("btn-KQD"));
    } else if (action === "clr") {
      hwHandlers.onButton("CLR", document.getElementById("btn-CLR"));
    } else if (action === "escape") {
      if (patchDialog.open) return;
      if (!progBackdrop.classList.contains("hidden")) {
        progBackdrop.classList.add("hidden");
      } else if (scopeVisible) {
        scopeVisible = false;
        scopeUnit.classList.add("hidden");
        renderProbePinsAndCables();
      } else if (!isFormControl) {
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

  await populateScopeProbes();
  const initState = await apiGet("/api/state");
  applyState(initState);
  await fetchAndRenderCm();
  if (isFitView) fitSuitcase(false);
}

init().catch((err) => {
  console.error(err);
  showToast("实验箱初始化失败", true);
});
