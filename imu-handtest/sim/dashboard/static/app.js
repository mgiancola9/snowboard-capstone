/* Fake board dashboard. Plain JS, no build step. Charts: uPlot (static/uPlot.iife.min.js). */
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const el = (tag, attrs = {}, ...kids) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null && v !== false) e.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k != null) e.append(k.nodeType ? k : document.createTextNode(k));
  return e;
};
const clone = (o) => JSON.parse(JSON.stringify(o));
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

const IMU = ["t_ms", "roll", "pitch", "yaw", "roll_acc", "pitch_acc", "ax", "ay", "az", "gx", "gy", "gz"];
const G = 9.80665;
const LIVE_WINDOW_S = 10;

// ---------------------------------------------------------------------------------
// Units
// ---------------------------------------------------------------------------------
function fmtOhm(v) {
  if (v >= 1e6) return +(v / 1e6).toPrecision(3) + " MΩ";
  if (v >= 1e3) return +(v / 1e3).toPrecision(3) + " kΩ";
  return +v.toPrecision(3) + " Ω";
}
function fmtFarad(v) {
  if (!v) return "none";
  if (v >= 1e-6) return +(v * 1e6).toPrecision(3) + " µF";
  if (v >= 1e-9) return +(v * 1e9).toPrecision(3) + " nF";
  return +(v * 1e12).toPrecision(3) + " pF";
}
function cutoffHz(r, c) { return c ? 1 / (2 * Math.PI * r * c) : Infinity; }

// ---------------------------------------------------------------------------------
// Data: firmware lines -> columns
// ---------------------------------------------------------------------------------
function columnsFromLines(header, lines, labels) {
  const cols = header.map(() => []);
  for (const line of lines) {
    const p = line.split(",");
    if (p.length !== header.length) continue;
    for (let i = 0; i < p.length; i++) cols[i].push(+p[i]);
  }
  return { header, cols, labels: labels || [] };
}

// The arrays the charts need, from columns by name
function chartData(d, tStart) {
  const ix = (name) => d.header.indexOf(name);
  const t = d.cols[ix("t_ms")];
  const t0 = tStart ?? (t.length ? t[0] : 0);
  const x = t.map((v) => (v - t0) / 1000);
  const col = (n) => (ix(n) >= 0 ? d.cols[ix(n)] : x.map(() => null));
  const ax = col("ax"), ay = col("ay"), az = col("az");
  const amag = ax.map((v, i) => Math.hypot(v, ay[i], az[i]));
  const pcols = d.header.filter((h) => /^p\d+_mv$/.test(h));
  return {
    x, t0,
    angles: [col("roll"), col("pitch"), col("yaw"), col("roll_acc"), col("pitch_acc")],
    pressure: pcols.map(col), pnames: pcols.map((h) => h.replace("_mv", "")),
    gyro: [col("gx"), col("gy"), col("gz")],
    accel: [ax, ay, az, amag],
    labels: d.labels,
  };
}

// ---------------------------------------------------------------------------------
// Charts: four panels, cursor and zoom kept in step
// ---------------------------------------------------------------------------------
class ChartSet {
  constructor(host, opts = {}) {
    this.host = host;
    this.opts = opts;           // { floor, ceiling, names }
    this.plots = [];
    this.syncKey = "k" + Math.random().toString(36).slice(2);
    this.last = null;
    this.ro = new ResizeObserver(() => this.resize());
    this.ro.observe(host);
  }

  width() { return Math.max(320, this.host.clientWidth - 22); }

  panelDefs(cd) {
    const s = [css("--series-1"), css("--series-2"), css("--series-3"), css("--series-4")];
    const n = css("--neutral-series");
    const names = this.opts.names || cd.pnames;
    return [
      { title: "Board angle", unit: "°", data: cd.angles, series: [
        { label: "roll", stroke: s[0] }, { label: "pitch", stroke: s[1] }, { label: "yaw", stroke: s[2] },
        { label: "roll (accel only)", stroke: s[0], dash: [4, 4], width: 1 },
        { label: "pitch (accel only)", stroke: s[1], dash: [4, 4], width: 1 }] },
      { title: "Pressure", unit: "mV", data: cd.pressure, refs: [this.opts.floor, this.opts.ceiling],
        range: [0, 3300], labels: true,
        series: cd.pressure.map((_, i) => ({ label: names[i] || cd.pnames[i], stroke: s[i % 4] })) },
      { title: "Rotation rate", unit: "°/s", data: cd.gyro, series: [
        { label: "gx", stroke: s[0] }, { label: "gy", stroke: s[1] }, { label: "gz", stroke: s[2] }] },
      { title: "Acceleration", unit: "m/s²", data: cd.accel, refs: [G], series: [
        { label: "ax", stroke: s[0] }, { label: "ay", stroke: s[1] }, { label: "az", stroke: s[2] },
        { label: "|a|", stroke: n, width: 1 }] },
    ];
  }

  build(cd) {
    this.host.innerHTML = "";
    this.plots = [];
    const text = css("--text-secondary"), grid = css("--grid"), band = css("--band");
    const syncing = { on: false };
    for (const def of this.panelDefs(cd)) {
      const panel = el("div", { class: "panel" }, el("h3", {}, `${def.title} (${def.unit})`));
      this.host.append(panel);
      const refs = (def.refs || []).filter((v) => v != null);
      const labels = () => this.last && this.last.labels;
      const x = this.last ? this.last.x : cd.x;
      const opts = {
        width: this.width(), height: 170,
        scales: { x: { time: false }, y: def.range ? { range: (u, lo, hi) => [Math.min(def.range[0], lo), Math.max(def.range[1], hi)] } : {} },
        series: [{ label: "t", value: (u, v) => (v == null ? "–" : v.toFixed(2) + " s") },
          ...def.series.map((s) => ({ ...s, width: s.width || 1.5, points: { show: false },
            value: (u, v) => (v == null ? "–" : v.toFixed(def.unit === "mV" ? 0 : 2)) }))],
        axes: [
          { stroke: text, grid: { stroke: grid, width: 1 }, ticks: { stroke: grid, width: 1 }, values: (u, vals) => vals.map((v) => v + " s") },
          { stroke: text, grid: { stroke: grid, width: 1 }, ticks: { stroke: grid, width: 1 }, size: 52 },
        ],
        cursor: { sync: { key: this.syncKey }, drag: { x: true, y: false } },
        legend: { live: true },
        hooks: {
          drawAxes: [(u) => {
            const { ctx, bbox } = u;
            ctx.save();
            const lab = labels();
            if (lab && lab.length) {   // shade labelled stretches
              ctx.fillStyle = band;
              let start = null, cur = "";
              const xs = u.data[0];
              const flush = (end) => {
                if (start == null || !cur) return;
                const a = u.valToPos(xs[start], "x", true), b = u.valToPos(xs[end], "x", true);
                ctx.fillRect(a, bbox.top, Math.max(1, b - a), bbox.height);
                if (def.labels) {
                  ctx.fillStyle = text; ctx.font = `${12 * devicePixelRatio}px system-ui`;
                  ctx.fillText(`label ${cur}`, a + 4 * devicePixelRatio, bbox.top + 14 * devicePixelRatio);
                  ctx.fillStyle = band;
                }
              };
              for (let i = 0; i < xs.length; i++) {
                const l = lab[i] || "";
                if (l !== cur) { flush(i); start = i; cur = l; }
              }
              flush(xs.length - 1);
            }
            ctx.strokeStyle = text; ctx.setLineDash([2 * devicePixelRatio, 3 * devicePixelRatio]); ctx.lineWidth = devicePixelRatio;
            for (const r of refs) {
              const y = u.valToPos(r, "y", true);
              if (y < bbox.top || y > bbox.top + bbox.height) continue;
              ctx.beginPath(); ctx.moveTo(bbox.left, y); ctx.lineTo(bbox.left + bbox.width, y); ctx.stroke();
            }
            ctx.restore();
          }],
          setScale: [(u, key) => {
            if (key !== "x" || syncing.on) return;
            syncing.on = true;
            for (const p of this.plots) if (p !== u) p.setScale("x", { min: u.scales.x.min, max: u.scales.x.max });
            syncing.on = false;
          }],
        },
      };
      this.plots.push(new uPlot(opts, [x, ...def.data], panel));
    }
  }

  set(cd, keepZoom = false) {
    const shape = (c) => `${c.pressure.length}|${(this.opts.names || c.pnames).join()}`;
    const rebuild = !this.plots.length || !this.last || shape(cd) !== shape(this.last) || this.dirty;
    this.last = cd;
    if (rebuild) { this.dirty = false; this.build(cd); return; }
    const defs = this.panelDefs(cd);
    this.plots.forEach((p, i) => p.setData([cd.x, ...defs[i].data], !keepZoom));
  }

  restyle() { this.dirty = true; if (this.last) this.set(this.last); }
  resize() { const w = this.width(); for (const p of this.plots) p.setSize({ width: w, height: 170 }); }
}

// Summary table (the charts' table view)
function statsTable(table, cd, opts = {}) {
  const rows = [];
  const stat = (name, arr, unit, digits = 2, extra = "") => {
    const v = arr.filter((a) => a != null && !Number.isNaN(a));
    if (!v.length) return;
    let mn = Infinity, mx = -Infinity, sum = 0;
    for (const a of v) { if (a < mn) mn = a; if (a > mx) mx = a; sum += a; }
    const mean = sum / v.length;
    const sd = Math.sqrt(v.reduce((s, a) => s + (a - mean) ** 2, 0) / v.length);
    rows.push([name, unit, mn.toFixed(digits), mean.toFixed(digits), mx.toFixed(digits), sd.toFixed(digits), extra]);
  };
  const names = opts.names || cd.pnames;
  cd.pressure.forEach((p, i) => {
    const floor = opts.floor ?? 142, ceil = opts.ceiling ?? 3155;
    const atFloor = p.filter((v) => v <= floor).length / Math.max(1, p.length);
    const atCeil = p.filter((v) => v >= ceil).length / Math.max(1, p.length);
    stat(names[i] || cd.pnames[i], p, "mV", 0,
      `${(atFloor * 100).toFixed(0)}% at floor, ${(atCeil * 100).toFixed(0)}% at ceiling`);
  });
  ["roll", "pitch", "yaw"].forEach((n, i) => stat(n, cd.angles[i], "°"));
  ["gx", "gy", "gz"].forEach((n, i) => stat(n, cd.gyro[i], "°/s"));
  stat("|a|", cd.accel[3], "m/s²");
  table.innerHTML = "";
  table.append(el("tr", {}, ...["Signal", "Unit", "Min", "Mean", "Max", "Std dev", "Note"].map((h) => el("th", {}, h))));
  for (const r of rows) table.append(el("tr", {}, ...r.map((c) => el("td", {}, c))));
}

// ---------------------------------------------------------------------------------
// Simulate tab
// ---------------------------------------------------------------------------------
const sim = {
  defaults: null, settings: null, scenario: "tilt", duration: "", seed: "",
  charts: null, es: null, live: [], liveLabels: [], recording: null, label: "",
  timer: null, req: 0,
};

const scenarioKey = (s) => s.replace("-", "_");

function setPath(obj, path, value) {
  let o = obj;
  for (let i = 0; i < path.length - 1; i++) o = o[path[i]];
  o[path[path.length - 1]] = value;
}
function getPath(obj, path) { return path.reduce((o, k) => (o == null ? o : o[k]), obj); }

function changed() {
  clearTimeout(sim.timer);
  sim.timer = setTimeout(() => (sim.es ? startLive() : regenerate()), 200);
}

// A number field, optionally with a slider (log scale for parts)
function numberField({ label, path, unit, min, max, step, log, fmt, hint, onAfter }) {
  const v0 = getPath(sim.settings, path);
  const num = el("input", { type: "number", step: step || "any", value: v0 });
  const show = (v) => (fmt ? fmt(v) : unit ? `${+(+v).toPrecision(4)} ${unit}` : "");
  const out = el("span", { class: "unit" }, show(v0));
  const wrap = el("div", { class: "field" }, el("label", {}, label), num);
  let range = null;
  const toSlider = (v) => (log ? Math.log10(Math.max(v, min)) : v);
  const fromSlider = (s) => (log ? +Math.pow(10, s).toPrecision(3) : +s);
  if (min !== undefined) {
    range = el("input", { type: "range", min: toSlider(min), max: toSlider(max),
      step: log ? 0.01 : step || (max - min) / 200, value: toSlider(v0) });
    wrap.append(range);
  }
  if (fmt || unit) wrap.append(el("span", { class: "hint" }, out));
  if (hint) wrap.append(el("span", { class: "hint" }, hint));
  const apply = (v, from) => {
    if (!Number.isFinite(v)) return;
    setPath(sim.settings, path, v);
    if (from !== "num") num.value = v;
    if (range && from !== "range") range.value = toSlider(v);
    out.textContent = show(v);
    onAfter && onAfter(v);
    changed();
  };
  num.addEventListener("input", () => apply(parseFloat(num.value), "num"));
  range && range.addEventListener("input", () => apply(fromSlider(range.value), "range"));
  return wrap;
}

function selectField(label, options, value, onChange) {
  const s = el("select", {}, ...options.map(([v, t]) => el("option", { value: v, selected: v === value }, t)));
  s.addEventListener("change", () => onChange(s.value));
  return el("div", { class: "field" }, el("label", {}, label), s);
}

// Every scalar in a section, as plain fields
function genericFields(sectionPath, obj, skip = []) {
  const out = [];
  for (const [k, v] of Object.entries(obj)) {
    if (skip.includes(k) || typeof v === "object" && !Array.isArray(v)) continue;
    const path = [...sectionPath, k];
    if (Array.isArray(v)) {
      const inp = el("input", { type: "text", value: v.join(", ") });
      inp.addEventListener("input", () => {
        const arr = inp.value.split(",").map((s) => parseFloat(s)).filter(Number.isFinite);
        if (arr.length) { setPath(sim.settings, path, arr); changed(); }
      });
      out.push(el("div", { class: "field" }, el("label", {}, k), inp));
    } else if (typeof v === "number") {
      out.push(numberField({ label: k, path }));
    } else {
      const inp = el("input", { type: "text", value: v });
      inp.addEventListener("input", () => { setPath(sim.settings, path, inp.value); changed(); });
      out.push(el("div", { class: "field" }, el("label", {}, k), inp));
    }
  }
  return out;
}

function channelCard(i) {
  const ch = sim.settings.channel[i];
  const color = css(`--series-${(i % 4) + 1}`);
  const D = sim.defaults;
  const name = el("input", { type: "text", value: ch.name ?? `p${i}` });
  name.addEventListener("input", () => { ch.name = name.value; changed(); });
  const remove = el("button", { class: "link", onclick: () => { sim.settings.channel.splice(i, 1); renderSettings(); changed(); } }, "Remove");
  const card = el("div", { class: "channel" },
    el("div", { class: "channel-head" }, el("span", { class: "swatch", style: `background:${color}` }), el("strong", {}, `p${i}`), name, remove),
    selectField("Placement", D.placements.map((p) => [p, p]), ch.placement ?? "none", (v) => { ch.placement = v; changed(); }),
    numberField({ label: "Load share", path: ["channel", i, "load_share"], min: 0, max: 1, step: 0.01,
      hint: "share of that spot's load the sensor carries" }),
    selectField("Wiring fault", D.faults.map((f) => [f, f || "none"]), ch.fault ?? "", (v) => { ch.fault = v; changed(); }));
  const own = "pulldown_ohm" in ch || "filter_cap_f" in ch || "vcc_v" in ch;
  const ownBox = el("input", { type: "checkbox", checked: own });
  const ownFields = el("div", { hidden: !own });
  const fillOwn = () => {
    ownFields.innerHTML = "";
    if (!ownBox.checked) return;
    for (const k of ["pulldown_ohm", "filter_cap_f", "vcc_v"]) if (!(k in ch)) ch[k] = sim.settings.pcb[k];
    ownFields.append(
      numberField({ label: "Pull-down", path: ["channel", i, "pulldown_ohm"], min: 1e3, max: 1e7, log: true, fmt: fmtOhm }),
      numberField({ label: "Filter capacitor", path: ["channel", i, "filter_cap_f"], min: 1e-9, max: 1e-5, log: true, fmt: fmtFarad }),
      numberField({ label: "Supply", path: ["channel", i, "vcc_v"], unit: "V", min: 1.8, max: 5, step: 0.05 }));
  };
  ownBox.addEventListener("change", () => {
    if (!ownBox.checked) for (const k of ["pulldown_ohm", "filter_cap_f", "vcc_v"]) delete ch[k];
    ownFields.hidden = !ownBox.checked; fillOwn(); changed();
  });
  fillOwn();
  card.append(el("label", { class: "check" }, ownBox, "Its own parts (differs from Circuit)"), ownFields);
  return card;
}

function renderSettings() {
  const S = sim.settings, D = sim.defaults;
  const aside = $("#settings");
  aside.innerHTML = "";
  const sc = scenarioKey(sim.scenario);

  const dur = el("input", { type: "number", min: 0.1, max: D.max_seconds, step: "any", placeholder: S.scenario[sc].duration_s, value: sim.duration });
  dur.addEventListener("input", () => { sim.duration = dur.value; changed(); });
  const seed = el("input", { type: "number", step: 1, placeholder: S.board.seed, value: sim.seed });
  seed.addEventListener("input", () => { sim.seed = seed.value; changed(); });

  const capNone = el("input", { type: "checkbox", checked: !S.pcb.filter_cap_f });
  const capField = numberField({ label: "Filter capacitor", path: ["pcb", "filter_cap_f"], min: 1e-9, max: 1e-5, log: true, fmt: fmtFarad,
    onAfter: () => { capNone.checked = !S.pcb.filter_cap_f; cut.textContent = cutText(); } });
  const cutText = () => `Filter corner ≈ ${Number.isFinite(cutoffHz(S.pcb.pulldown_ohm, S.pcb.filter_cap_f)) ? cutoffHz(S.pcb.pulldown_ohm, S.pcb.filter_cap_f).toFixed(1) + " Hz" : "none"} (pull-down × capacitor, unloaded sensor)`;
  const cut = el("div", { class: "hint", style: "color:var(--text-secondary);font-size:12px" }, cutText());
  capNone.addEventListener("change", () => {
    S.pcb.filter_cap_f = capNone.checked ? 0 : 1e-7;
    renderSettings(); changed();
  });

  aside.append(
    el("h2", {}, "Scenario"),
    selectField("Scenario", Object.keys(D.scenarios).map((k) => [k, k]), sim.scenario, (v) => { sim.scenario = v; renderSettings(); changed(); }),
    el("div", { class: "hint", style: "color:var(--text-secondary);font-size:12px;margin:-2px 0 6px" }, D.scenarios[sim.scenario]),
    el("div", { class: "field" }, el("label", {}, "Duration (s)"), dur),
    el("div", { class: "field" }, el("label", {}, "Seed"), seed),

    el("h2", {}, "Circuit"),
    numberField({ label: "Supply", path: ["pcb", "vcc_v"], unit: "V", min: 1.8, max: 5, step: 0.05 }),
    numberField({ label: "Pull-down resistor", path: ["pcb", "pulldown_ohm"], min: 1e3, max: 1e7, log: true, fmt: fmtOhm,
      onAfter: () => (cut.textContent = cutText()) }),
    capField,
    el("label", { class: "check" }, capNone, "No capacitor"),
    cut,

    el("h2", {}, `Pressure sensors (${S.channel.length})`),
    ...S.channel.map((_, i) => channelCard(i)),
    el("button", { class: "btn", disabled: S.channel.length >= 4, onclick: () => {
      const n = S.channel.length;
      S.channel.push({ name: `p${n}`, pin: 0, placement: ["front-toe", "front-heel", "rear-toe", "rear-heel"][n] || "none", load_share: 0.1, fault: "" });
      renderSettings(); changed();
    } }, "Add a sensor"),

    el("h2", {}, "Rider"),
    numberField({ label: "Mass", path: ["rider", "mass_kg"], unit: "kg", min: 30, max: 130, step: 1 }),
    numberField({ label: "Share on front foot", path: ["rider", "front_foot_share"], min: 0.2, max: 0.8, step: 0.01 }),

    el("h2", {}, `Scenario: ${sim.scenario}`),
    ...genericFields(["scenario", sc], S.scenario[sc], ["duration_s"]),

    el("h2", {}, "Everything else"),
    ...["sensor", "adc", "imu", "board"].map((sec) =>
      el("details", {}, el("summary", {}, sec), ...genericFields([sec], S[sec]))),
    el("details", {}, el("summary", {}, "other scenarios"),
      ...Object.keys(S.scenario).filter((k) => k !== sc).map((k) =>
        el("details", { style: "margin-left:10px" }, el("summary", {}, k), ...genericFields(["scenario", k], S.scenario[k])))),
  );
}

function requestBody() {
  return { scenario: sim.scenario, settings: sim.settings, duration: sim.duration || null, seed: sim.seed || null };
}

function setStatus(text, error = false) {
  const s = $("#sim-status");
  s.textContent = text;
  s.classList.toggle("error", error);
}

function chartOpts() {
  return { floor: sim.settings.adc.floor_mv, ceiling: sim.settings.adc.ceiling_mv,
           names: sim.settings.channel.map((c, i) => c.name || `p${i}`) };
}

async function regenerate() {
  const id = ++sim.req;
  setStatus("Generating…");
  try {
    const r = await fetch("/api/generate", { method: "POST", body: JSON.stringify(requestBody()) });
    const j = await r.json();
    if (id !== sim.req) return;
    if (!r.ok) return setStatus(j.error, true);
    const cd = chartData(columnsFromLines(j.header, j.lines, j.labels));
    sim.charts.opts = chartOpts();
    sim.charts.set(cd);
    statsTable($("#sim-stats"), cd, chartOpts());
    setStatus(`${j.lines.length} samples, ${(j.lines.length / j.rate_hz).toFixed(1)} s at ${j.rate_hz} Hz. Drag across a chart to zoom, double-click to zoom out.`);
  } catch (e) {
    if (id === sim.req) setStatus("Can't reach the dashboard server. Is dashboard.py still running?", true);
  }
}

// ---- live mode ----
function startLive() {
  stopLive(false);
  sim.live = []; sim.liveLabels = []; sim.liveHeader = null; sim.liveT0 = null;
  const es = new EventSource("/api/live?q=" + encodeURIComponent(JSON.stringify(requestBody())));
  sim.es = es;
  let last = 0;
  es.addEventListener("header", (ev) => {
    const lines = JSON.parse(ev.data);
    sim.liveHeader = lines[lines.length - 1].split(",");
    if (sim.recording) sim.recording.header = sim.liveHeader;
  });
  es.onmessage = (ev) => {
    const batch = JSON.parse(ev.data);
    const now = Date.now() / 1000;
    const rate = sim.settings.board.rate_hz;
    for (const [i, line] of batch.entries()) {
      sim.live.push(line); sim.liveLabels.push(sim.label);
      if (sim.recording) sim.recording.rows.push([(now - (batch.length - 1 - i) / rate).toFixed(4), line, sim.label]);
    }
    const keep = Math.round(LIVE_WINDOW_S * rate);
    if (sim.live.length > keep) { sim.live.splice(0, sim.live.length - keep); sim.liveLabels.splice(0, sim.liveLabels.length - keep); }
    if (!sim.liveHeader || performance.now() - last < 90) return;
    last = performance.now();
    if (sim.liveT0 == null) sim.liveT0 = +sim.live[0].split(",")[0];
    const cd = chartData(columnsFromLines(sim.liveHeader, sim.live, sim.liveLabels), sim.liveT0);
    sim.charts.opts = chartOpts();
    sim.charts.set(cd);
    setStatus(`Live at ${rate} Hz, last ${LIVE_WINDOW_S} s.` + (sim.recording ? ` Recording: ${sim.recording.rows.length} samples.` : "") + " Keys 0–9 set the label, space clears it.");
  };
  es.onerror = () => { if (sim.es === es) setStatus("Live stream stopped: the settings may be invalid, or the server stopped.", true); };
  $("#btn-live").textContent = "Stop live";
  $("#btn-rec").disabled = false;
  $("#label-badge").hidden = false;
}

function stopLive(refresh = true) {
  if (sim.es) { sim.es.close(); sim.es = null; }
  if (sim.recording) saveRecording();
  $("#btn-live").textContent = "Play live";
  $("#btn-rec").disabled = true;
  $("#label-badge").hidden = true;
  if (refresh) regenerate();
}

function saveRecording() {
  const rec = sim.recording;
  sim.recording = null;
  $("#btn-rec").textContent = "Record";
  $("#label-badge").classList.remove("rec");
  if (!rec || !rec.rows.length) return;
  const head = ["host_time", ...rec.header, "label"].join(",");
  const text = [head, ...rec.rows.map((r) => r.join(","))].join("\r\n") + "\r\n";
  download(`${sim.scenario}_live_sim.csv`, text);
}

function download(name, text) {
  const a = el("a", { href: URL.createObjectURL(new Blob([text], { type: "text/csv" })), download: name });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

// ---- settings as TOML (only what differs from the starting point) ----
function tomlValue(v) {
  if (typeof v === "string") return JSON.stringify(v);
  if (Array.isArray(v)) return "[" + v.map(tomlValue).join(", ") + "]";
  return String(v);
}
function tomlDiff(cur, base, full = false) {
  const out = [];
  const walk = (c, b, path) => {
    const scal = Object.entries(c).filter(([k, v]) => typeof v !== "object" || Array.isArray(v))
      .filter(([k, v]) => full || JSON.stringify(v) !== JSON.stringify(b && b[k]));
    if (scal.length) { out.push(`[${path.join(".")}]`, ...scal.map(([k, v]) => `${k} = ${tomlValue(v)}`), ""); }
    for (const [k, v] of Object.entries(c)) if (v && typeof v === "object" && !Array.isArray(v)) walk(v, b && b[k], [...path, k]);
  };
  for (const [k, v] of Object.entries(cur)) {
    if (k === "channel") {
      if (full || JSON.stringify(v) !== JSON.stringify(base.channel)) {
        if (!full) out.push("# [[channel]] replaces the whole list, so every channel is listed");
        for (const ch of v) out.push("[[channel]]", ...Object.entries(ch).map(([a, b]) => `${a} = ${tomlValue(b)}`), "");
      }
    } else walk(v, base[k], [k]);
  }
  return out.join("\n") || "# No changes from the starting settings.";
}

// ---------------------------------------------------------------------------------
// Log viewer
// ---------------------------------------------------------------------------------
function parseLog(text) {
  const lines = text.split(/\r?\n/);
  let header = null, hasHost = false, hasLabel = false;
  const rows = [], labels = [], host = [];
  let comments = 0;
  for (const raw of lines) {
    const line = raw.trim();
    if (!line) continue;
    if (line.startsWith("#")) { comments++; continue; }
    if (line.startsWith("host_time") || line.startsWith("t_ms")) {
      header = line.split(",");
      hasHost = header[0] === "host_time";
      hasLabel = header[header.length - 1] === "label";
      continue;
    }
    if (!header) {  // no header line: the firmware's columns, pressure after them
      const n = line.split(",").length - IMU.length;
      if (n < 0 || n > 4) continue;
      header = [...IMU, ...Array.from({ length: n }, (_, i) => `p${i}_mv`)];
    }
    const p = line.split(",");
    if (p.length !== header.length) continue;
    rows.push(p);
  }
  if (!header || !rows.length) throw new Error("No data rows found. Is this a log from the rig or the fake board?");
  const dataHeader = header.filter((h) => h !== "host_time" && h !== "label");
  if (!dataHeader.includes("t_ms")) throw new Error("This file has no t_ms column.");
  const cols = dataHeader.map(() => []);
  for (const p of rows) {
    let j = 0;
    for (let i = 0; i < header.length; i++) {
      const h = header[i];
      if (h === "host_time") { host.push(+p[i]); continue; }
      if (h === "label") { labels.push(p[i]); continue; }
      cols[j++].push(+p[i]);
    }
  }
  return { header: dataHeader, cols, labels: hasLabel ? labels : [], host, comments, hasHost };
}

function checkLog(d, cd) {
  const flags = [];
  const t = d.cols[d.header.indexOf("t_ms")];
  const dts = [];
  let resets = 0;
  for (let i = 1; i < t.length; i++) { const dt = t[i] - t[i - 1]; if (dt < 0) resets++; else dts.push(dt); }
  const sorted = [...dts].sort((a, b) => a - b);
  const median = sorted[Math.floor(sorted.length / 2)] || 0;
  const gaps = dts.filter((dt) => dt > 2.5 * median);
  const maxGap = gaps.length ? Math.max(...gaps) : 0;
  if (resets) flags.push(`t_ms went backwards ${resets} time(s): the board reset during the log. Times after a reset start again from boot.`);
  if (gaps.length) flags.push(`${gaps.length} gap(s) in the data, the longest ${maxGap} ms (normal spacing ${median} ms): samples were lost (USB, or the logger fell behind).`);
  cd.pressure.forEach((p, i) => {
    const name = cd.pnames[i];
    if (!p.length) return;
    const floor = Math.min(...p);
    const max = Math.max(...p);
    let jump = 0;
    for (let k = 1; k < p.length; k++) jump += Math.abs(p[k] - p[k - 1]);
    jump /= Math.max(1, p.length - 1);
    if (max - floor < 3) flags.push(`${name} never moved off ${floor} mV: no supply at the sensor, the sensor not wired, or never pressed.`);
    else if (jump > 300) flags.push(`${name} jumps ${jump.toFixed(0)} mV between samples on average: looks like a floating pin (ground rail not connected, or the resistor in the wrong row).`);
    const clipped = p.filter((v) => v >= 3150).length / p.length;
    if (clipped > 0.05) flags.push(`${name} sits at the ADC ceiling ${(clipped * 100).toFixed(0)}% of the time: readings there are cut off. A smaller pull-down or less load on the sensor would keep it in range.`);
  });
  const amag = cd.accel[3];
  if (amag.length) {
    const m = amag.reduce((s, v) => s + v, 0) / amag.length;
    if (m < 8 || m > 12) flags.push(`Average |a| is ${m.toFixed(2)} m/s² (expect about 9.8 over a log): check the accelerometer units or columns.`);
  }
  return { flags, median, resets, gaps: gaps.length };
}

let viewerCharts = null;
async function openLog(file) {
  const text = await file.text();
  let d;
  try { d = parseLog(text); } catch (e) {
    $("#log-info").hidden = false;
    $("#log-name").textContent = file.name;
    $("#log-summary").innerHTML = ""; $("#log-charts").innerHTML = ""; $("#log-stats").innerHTML = "";
    $("#log-flags").innerHTML = ""; $("#log-flags").append(el("li", {}, e.message));
    return;
  }
  const cd = chartData(d);
  const check = checkLog(d, cd);
  $("#log-info").hidden = false;
  $("#log-name").textContent = file.name + (/_sim/.test(file.name) ? "  (simulated)" : "");
  const n = d.cols[0].length;
  const dur = cd.x.length ? cd.x[cd.x.length - 1] : 0;
  const labelSet = [...new Set(d.labels.filter(Boolean))].sort();
  const items = [["Samples", n.toLocaleString()], ["Length", `${dur.toFixed(1)} s`],
    ["Rate", check.median ? `${(1000 / check.median).toFixed(1)} Hz` : "–"],
    ["Pressure channels", String(cd.pressure.length)], ["Labels used", labelSet.length ? labelSet.join(" ") : "none"],
    ["Gaps / resets", `${check.gaps} / ${check.resets}`]];
  $("#log-summary").innerHTML = "";
  for (const [k, v] of items) $("#log-summary").append(el("div", {}, el("div", { class: "k" }, k), el("div", { class: "v" }, v)));
  $("#log-flags").innerHTML = "";
  if (check.flags.length) for (const f of check.flags) $("#log-flags").append(el("li", {}, f));
  else $("#log-flags").append(el("li", { class: "ok" }, "No wiring or timing problems spotted."));
  if (!viewerCharts) viewerCharts = new ChartSet($("#log-charts"), { floor: 142, ceiling: 3155 });
  viewerCharts.dirty = true;
  viewerCharts.set(cd);
  statsTable($("#log-stats"), cd, { floor: 142, ceiling: 3155 });
}

// ---------------------------------------------------------------------------------
// Wiring up
// ---------------------------------------------------------------------------------
async function init() {
  for (const b of document.querySelectorAll("nav button")) {
    b.addEventListener("click", () => {
      for (const o of document.querySelectorAll("nav button")) o.setAttribute("aria-selected", o === b);
      for (const t of document.querySelectorAll(".tab")) t.classList.toggle("active", t.id === "tab-" + b.dataset.tab);
      $("#sim-note").hidden = b.dataset.tab !== "sim";
      if (b.dataset.tab === "viewer" && sim.es) stopLive();
      requestAnimationFrame(() => { sim.charts && sim.charts.resize(); viewerCharts && viewerCharts.resize(); });
    });
  }

  // Log viewer: file picker and drag-and-drop
  const drop = $("#drop"), file = $("#file");
  $("#pick").addEventListener("click", () => file.click());
  file.addEventListener("change", () => file.files[0] && openLog(file.files[0]));
  for (const ev of ["dragenter", "dragover"]) drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); });
  for (const ev of ["dragleave", "drop"]) drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); });
  drop.addEventListener("drop", (e) => e.dataTransfer.files[0] && openLog(e.dataTransfer.files[0]));

  try {
    const r = await fetch("/api/defaults");
    sim.defaults = await r.json();
  } catch (e) {
    setStatus("Can't reach the dashboard server. Start it with python imu-handtest/sim/dashboard.py", true);
    return;
  }
  sim.settings = clone(sim.defaults.settings);
  sim.charts = new ChartSet($("#sim-charts"), chartOpts());
  renderSettings();

  $("#btn-live").addEventListener("click", () => (sim.es ? stopLive() : startLive()));
  $("#btn-rec").addEventListener("click", () => {
    if (sim.recording) return saveRecording();
    sim.recording = { header: sim.liveHeader, rows: [] };
    $("#btn-rec").textContent = "Stop and save";
    $("#label-badge").classList.add("rec");
  });
  $("#btn-csv").addEventListener("click", async () => {
    const r = await fetch("/api/csv", { method: "POST", body: JSON.stringify(requestBody()) });
    if (!r.ok) return setStatus((await r.json()).error, true);
    download(`${sim.scenario}_sim.csv`, await r.text());
  });
  $("#btn-reset").addEventListener("click", () => {
    sim.settings = clone(sim.defaults.settings); sim.duration = ""; sim.seed = "";
    renderSettings(); changed();
  });
  const dlg = $("#toml-dialog");
  let full = false;
  const showToml = () => ($("#toml-text").value = tomlDiff(sim.settings, sim.defaults.settings, full));
  $("#btn-toml").addEventListener("click", () => { full = false; $("#toml-full").textContent = "Show every setting"; showToml(); dlg.showModal(); });
  $("#toml-full").addEventListener("click", () => { full = !full; $("#toml-full").textContent = full ? "Show only changes" : "Show every setting"; showToml(); });
  $("#toml-copy").addEventListener("click", () => navigator.clipboard.writeText($("#toml-text").value));
  $("#toml-close").addEventListener("click", () => dlg.close());

  document.addEventListener("keydown", (e) => {
    if (!sim.es || e.target.matches("input, select, textarea")) return;
    if (/^[0-9]$/.test(e.key)) sim.label = e.key;
    else if (e.key === " ") { sim.label = ""; e.preventDefault(); }
    else return;
    $("#label-badge").textContent = `label ${sim.label || "–"}`;
  });

  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
    sim.charts.restyle(); viewerCharts && viewerCharts.restyle();
  });
  regenerate();
}

init();
