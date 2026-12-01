import { graphStyle } from "./graphTypes.js";

export function playGraphFlow(network, edges, focusId) {
  if (!network || !focusId) return () => {};

  const ids = edges.filter(edge => !edge.hidden && !edge.dashes && edge.arrows?.to?.enabled &&
    (edge.from === focusId || edge.to === focusId)).map(edge => edge.id);
  if (!ids.length) return () => {};

  const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const interval = 1000;
  let time = 0, frame = 0, lastPaint = 0;
  function draw(ctx) {
    if (!frame) return;
    // Use vis-network's routed geometry so the trace follows curved edges.
    const edgeId = ids[Math.floor(time / interval) % ids.length];
    const path = network.body?.edges?.[edgeId]?.edgeType;
    if (typeof path?.getPoint !== "function") return;
    const progress = (time % interval) / interval;
    const head = 0.14 + progress * 0.72;
    const tail = Math.max(0.12, head - 0.15);
    const scale = network.getScale();
    ctx.save();
    ctx.lineCap = "round";
    ctx.strokeStyle = graphStyle.trace;
    ctx.fillStyle = graphStyle.traceHead;
    ctx.shadowColor = graphStyle.trace;
    ctx.shadowBlur = 9;
    ctx.globalAlpha = Math.min(1, progress * 8, (1 - progress) * 8);
    ctx.lineWidth = 3 / scale;
    ctx.beginPath();
    for (let step = 0; step <= 6; step += 1) {
      const point = path.getPoint(tail + (head - tail) * step / 6);
      if (step === 0) ctx.moveTo(point.x, point.y);
      else ctx.lineTo(point.x, point.y);
    }
    ctx.stroke();
    const point = path.getPoint(head);
    ctx.beginPath();
    ctx.arc(point.x, point.y, 3.1 / scale, 0, 2 * Math.PI);
    ctx.fill();
    ctx.restore();
  }

  function pause() {
    cancelAnimationFrame(frame);
    frame = 0;
    lastPaint = 0;
  }
  function tick(now) {
    frame = requestAnimationFrame(tick);
    if (!lastPaint) lastPaint = now;
    if (now - lastPaint >= 1000 / 30) {
      time += now - lastPaint;
      lastPaint = now;
      network.redraw();
    }
  }
  function syncPlayback() {
    if (motion.matches || document.hidden) {
      pause();
      network.redraw();
    } else if (!frame) frame = requestAnimationFrame(tick);
  }

  network.on("afterDrawing", draw);
  motion.addEventListener("change", syncPlayback);
  document.addEventListener("visibilitychange", syncPlayback);
  syncPlayback();
  return () => {
    pause();
    network.off("afterDrawing", draw);
    motion.removeEventListener("change", syncPlayback);
    document.removeEventListener("visibilitychange", syncPlayback);
  };
}
