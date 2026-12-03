/**
 * Pure camera pan/zoom math and keyboard shortcut classifier for the lab bench.
 */

export const FIT_PADDING = 28;
export const MAX_SCALE = 4.0;
export const MIN_SCALE_FLOOR = 0.15;
export const KEY_ZOOM_FACTOR = 1.2;

// Exponential wheel gains: ~16-20% per notched mouse click, smooth 1:1 on trackpad pinch/scroll.
export const WHEEL_SENSITIVITY = 0.0015;
export const PINCH_SENSITIVITY = 0.008;
export const MAX_WHEEL_STEP = 0.18;

export function getFitScale(vw, vh, contentW, contentH) {
  const safeW = Math.max(1, vw - FIT_PADDING * 2);
  const safeH = Math.max(1, vh - FIT_PADDING * 2);
  return Math.max(MIN_SCALE_FLOOR, Math.min(safeW / contentW, safeH / contentH));
}

export function computeScaleBounds(vw, vh, contentW, contentH) {
  const fit = getFitScale(vw, vh, contentW, contentH);
  return {
    min: Math.max(MIN_SCALE_FLOOR, Math.min(0.28, fit * 0.75)),
    max: Math.max(MAX_SCALE, fit * 2),
    fit,
  };
}

export function fitCamera(vw, vh, contentW, contentH) {
  const scale = getFitScale(vw, vh, contentW, contentH);
  return {
    scale,
    tx: (vw - contentW * scale) / 2,
    ty: (vh - contentH * scale) / 2,
  };
}

export function clampCamera(cam, vw, vh, contentW, contentH) {
  const { min, max } = computeScaleBounds(vw, vh, contentW, contentH);
  const scale = Math.max(min, Math.min(max, cam.scale));
  const sw = contentW * scale;
  const sh = contentH * scale;
  const keepX = Math.min(180, sw * 0.5, vw * 0.5);
  const keepY = Math.min(180, sh * 0.5, vh * 0.5);
  return {
    scale,
    tx: Math.max(keepX - sw, Math.min(vw - keepX, cam.tx)),
    ty: Math.max(keepY - sh, Math.min(vh - keepY, cam.ty)),
  };
}

export function zoomAroundPoint(cam, targetScale, anchorX, anchorY, vw, vh, contentW, contentH) {
  const { min, max } = computeScaleBounds(vw, vh, contentW, contentH);
  const nextScale = Math.max(min, Math.min(max, targetScale));
  const ratio = nextScale / cam.scale;
  return clampCamera(
    {
      scale: nextScale,
      tx: anchorX - (anchorX - cam.tx) * ratio,
      ty: anchorY - (anchorY - cam.ty) * ratio,
    },
    vw,
    vh,
    contentW,
    contentH,
  );
}

export function resizeCamera(cam, oldVw, oldVh, newVw, newVh, contentW, contentH, isFitView) {
  if (isFitView || oldVw <= 0 || oldVh <= 0) {
    return fitCamera(newVw, newVh, contentW, contentH);
  }
  return clampCamera(
    {
      scale: cam.scale,
      tx: cam.tx + (newVw - oldVw) / 2,
      ty: cam.ty + (newVh - oldVh) / 2,
    },
    newVw,
    newVh,
    contentW,
    contentH,
  );
}

export function wheelZoomFactor(e, viewportHeight = 800) {
  let dy = Number(e.deltaY) || 0;
  let dx = Number(e.deltaX) || 0;
  if (e.deltaMode === 1) {
    dy *= 28;
    dx *= 28;
  } else if (e.deltaMode === 2) {
    const pagePx = Math.max(200, viewportHeight || 800);
    dy *= pagePx;
    dx *= pagePx;
  }
  if (dy === 0) return 1;
  // Sideways two-finger swipes (non-pinch) should not zoom.
  if (!e.ctrlKey && Math.abs(dx) > Math.abs(dy)) return 1;
  const sens = e.ctrlKey ? PINCH_SENSITIVITY : WHEEL_SENSITIVITY;
  const step = Math.max(-MAX_WHEEL_STEP, Math.min(MAX_WHEEL_STEP, -dy * sens));
  return Math.exp(step);
}

export function classifyShortcut(e, { modalOpen = false, isFormControl = false } = {}) {
  const hasPrimaryMod = Boolean((e.metaKey || e.ctrlKey) && !e.altKey);
  const noMod = !e.metaKey && !e.ctrlKey && !e.altKey;

  if (noMod && e.key === "Escape") return "escape";
  if (modalOpen) return null;

  const isZoomIn =
    e.code === "Equal" || e.code === "NumpadAdd" || e.key === "+" || e.key === "=";
  const isZoomOut =
    e.code === "Minus" || e.code === "NumpadSubtract" || e.key === "-" || e.key === "_";
  const isZoomReset =
    !e.shiftKey && (e.code === "Digit0" || e.code === "Numpad0" || e.key === "0");

  // Browser zoom shortcuts always control the bench camera instead of breaking viewport fit.
  if (hasPrimaryMod) {
    if (isZoomIn) return "zoom_in";
    if (isZoomOut) return "zoom_out";
    if (isZoomReset) return "zoom_reset";
    return null;
  }

  if (!noMod || isFormControl || e.isComposing) return null;

  if (isZoomIn) return "zoom_in";
  if (isZoomOut) return "zoom_out";
  if (isZoomReset) return "zoom_reset";
  if (e.code === "Space" && !e.shiftKey) return "kqd";
  if (e.key === "r" || e.key === "R") return "clr";
  return null;
}
