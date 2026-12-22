// Price-history step chart (SVG), the same geometry as the local app's
// watcher/services/price_history.py. Single series: no legend; the section
// title names it. Values are also in the change table (tooltips never gate).
import { el, fmtDate, money, pct } from "./ui.js";
import { getLocale, t } from "./i18n.js";

const SVG = "http://www.w3.org/2000/svg";

export function niceTicks(lo, hi, count = 4) {
  if (hi <= lo) {
    const pad = Math.abs(lo) * 0.05 || 1;
    lo -= pad;
    hi += pad;
  }
  const raw = (hi - lo) / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw);
  const start = Math.floor(lo / step) * step;
  const end = Math.ceil(hi / step) * step;
  const ticks = [];
  for (let v = start; v <= end + step / 2; v += step)
    ticks.push(Math.round(v * 1e6) / 1e6);
  return ticks;
}

function svg(tag, attrs = {}, text) {
  const node = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  if (text !== undefined) node.textContent = text;
  return node;
}

function build(points, until, { width, height, left, xTicks }) {
  const right = 16,
    top = 16,
    bottom = 32;
  const pw = width - left - right,
    ph = height - top - bottom;
  const t0 = points[0].at.getTime();
  let t1 = Math.max(until.getTime(), points[points.length - 1].at.getTime());
  if (t1 - t0 < 86400e3) t1 = t0 + 86400e3;
  const ticks = niceTicks(
    Math.min(...points.map((p) => p.price)),
    Math.max(...points.map((p) => p.price)),
  );
  const yLo = ticks[0],
    yHi = ticks[ticks.length - 1];
  const x = (t) => +(left + ((t - t0) / (t1 - t0)) * pw).toFixed(1);
  const y = (v) => +(top + (1 - (v - yLo) / (yHi - yLo)) * ph).toFixed(1);

  const root = svg("svg", {
    viewBox: `0 0 ${width} ${height}`,
    role: "img",
    "aria-label": t("chart.aria", {
      from: fmtDate(points[0].at),
      to: fmtDate(until),
    }),
  });
  for (const v of ticks) {
    root.append(
      svg("line", {
        class: "grid",
        x1: left,
        x2: width - right,
        y1: y(v),
        y2: y(v),
      }),
    );
    root.append(
      svg(
        "text",
        {
          class: "axis",
          x: left - 8,
          y: y(v),
          "text-anchor": "end",
          "dominant-baseline": "middle",
        },
        Math.round(v).toLocaleString(getLocale()),
      ),
    );
  }
  const fracs = xTicks === 3 ? [0, 0.5, 1] : [0, 1];
  fracs.forEach((f, i) => {
    const t = t0 + (t1 - t0) * f;
    root.append(
      svg(
        "text",
        {
          class: "axis",
          x: x(t),
          y: height - 8,
          "text-anchor":
            i === 0 ? "start" : i === fracs.length - 1 ? "end" : "middle",
        },
        fmtDate(new Date(t), true),
      ),
    );
  });
  let d = "";
  const markers = points.map((p, i) => {
    const px = x(p.at.getTime()),
      py = y(p.price);
    d += i === 0 ? `M${px},${py}` : `H${px}V${py}`;
    return { px, py, p };
  });
  d += `H${x(t1)}`;
  root.append(
    svg("path", { class: "area", d: `${d}V${top + ph}H${markers[0].px}Z` }),
  );
  root.append(svg("path", { class: "line", d }));
  const cross = svg("line", {
    class: "crosshair",
    x1: 0,
    x2: 0,
    y1: top,
    y2: top + ph,
  });
  root.append(cross);
  const circles = markers.map(({ px, py, p }) => {
    const c = svg("circle", { class: "marker", cx: px, cy: py, r: 4 });
    root.append(c);
    return c;
  });
  return { root, cross, markers, circles, width };
}

// Render into `container`; `points`: [{at: Date, price: Number, currency, deltaPct}]
export function priceChart(container, points, until) {
  const fig = el("figure", { class: "price-chart" });
  const tip = el(
    "div",
    { class: "chart-tip", role: "status", hidden: true },
    el("strong"),
    el("span"),
  );
  // Reading clientWidth just after mounting the listing forces layout of
  // the entire page. At mobile widths the main gutters and card use 58px.
  const narrow = window.matchMedia("(width < 618px)").matches;
  const chart = build(
    points,
    until,
    narrow
      ? { width: 360, height: 220, left: 56, xTicks: 2 }
      : { width: 720, height: 240, left: 72, xTicks: 3 },
  );
  fig.append(
    chart.root,
    tip,
    el(
      "figcaption",
      { class: "kind" },
      t("chart.caption", { currency: points[0].currency }),
    ),
  );
  container.append(fig);

  function show(i) {
    const { px, py, p } = chart.markers[i];
    chart.cross.setAttribute("x1", px);
    chart.cross.setAttribute("x2", px);
    chart.cross.classList.add("on");
    chart.circles.forEach((c, j) => c.classList.toggle("active", j === i));
    tip.firstChild.textContent = money(p.currency, p.price);
    tip.lastChild.textContent = ` · ${fmtDate(p.at)}${p.deltaPct != null ? ` (${pct(p.deltaPct)})` : ""}`;
    const box = chart.root.getBoundingClientRect(),
      fbox = fig.getBoundingClientRect();
    const k = box.width / chart.width;
    tip.hidden = false;
    const left = box.left - fbox.left + px * k - tip.offsetWidth / 2;
    tip.style.left = `${Math.max(0, Math.min(left, fbox.width - tip.offsetWidth))}px`;
    tip.style.top = `${Math.max(0, box.top - fbox.top + py * k - tip.offsetHeight - 12)}px`;
  }
  function hide() {
    tip.hidden = true;
    chart.cross.classList.remove("on");
    chart.circles.forEach((c) => c.classList.remove("active"));
  }
  chart.root.addEventListener("pointermove", (e) => {
    const box = chart.root.getBoundingClientRect();
    const xv = ((e.clientX - box.left) * chart.width) / box.width;
    let best = 0;
    chart.markers.forEach((m, i) => {
      if (Math.abs(m.px - xv) < Math.abs(chart.markers[best].px - xv)) best = i;
    });
    show(best);
  });
  chart.root.addEventListener("pointerleave", hide);
}
