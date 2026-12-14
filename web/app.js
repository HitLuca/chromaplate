const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
$$(".tip").forEach((b) => b.setAttribute("aria-label", "About: " + b.dataset.tip));

// trace detail presets: upscale_to drives cost; denoise stays at 3 so thin outlines survive
const TRACE_PRESETS = [
  { name: "Fast", upscale_to: 1500, denoise: 3, flat_tolerance: 16, speckle: 8, corner: 60 },
  { name: "Balanced", upscale_to: 2000, denoise: 3, flat_tolerance: 16, speckle: 4, corner: 60 },
  { name: "Detailed", upscale_to: 3000, denoise: 3, flat_tolerance: 16, speckle: 2, corner: 50 },
];
const PRESET_FIELDS = ["upscale_to", "denoise", "flat_tolerance", "speckle", "corner"];
function flashField(el) {
  el.classList.remove("flash");
  void el.offsetWidth;
  el.classList.add("flash");
  el.addEventListener("animationend", () => el.classList.remove("flash"), { once: true });
}
function applyTracePreset(i, animate = false) {
  const p = TRACE_PRESETS[i];
  if (!p) return;
  for (const [k, v] of Object.entries(p)) {
    if (k === "name") continue;
    const el = $(`#trace-form [name="${k}"]`);
    if (el && String(el.value) !== String(v)) {
      el.value = v;
      if (animate) flashField(el);
    }
  }
  $("#detail-name").textContent = p.name;
}
$("#detail-preset").addEventListener("input", (e) => applyTracePreset(Number(e.target.value), true));
$("#trace-form").addEventListener("input", (e) => {
  if (PRESET_FIELDS.includes(e.target.name)) $("#detail-name").textContent = "Custom";
});
applyTracePreset(Number($("#detail-preset").value));

const TOKEN = new URLSearchParams(location.search).get("token");
if (TOKEN) {
  sessionStorage.setItem("cp_token", TOKEN);
  history.replaceState(null, "", location.pathname);
}
const withToken = (url) => {
  const t = sessionStorage.getItem("cp_token");
  return t ? url + (url.includes("?") ? "&" : "?") + "token=" + encodeURIComponent(t) : url;
};

let job = null;
let pollTimer = null;
let versions = { trace: 0, check: 0, build: 0, verify: 0 };
let piecesStale = false;
let renderedBuild = -1;
let toastTimer = null;
let viewerData = null;
let viewerGl = null;
let viewerCam = { yaw: 0.611, pitch: 0.908, zoom: 1 };
let drag = null;
let raf = null;

// ------------------------------------------------------------------ chrome
function showPanel(name) {
  $$(".panel").forEach((p) => p.classList.toggle("active", p.id === "panel-" + name));
  $$(".step").forEach((b) => b.classList.toggle("active", b.dataset.panel === name));
}

$$(".step").forEach((b) => b.addEventListener("click", () => showPanel(b.dataset.panel)));

function setStatus(kind, text) {
  const el = $("#status");
  el.className = "badge " + kind;
  el.textContent = text;
}

function toast(msg) {
  const el = $("#toast");
  el.textContent = msg;
  el.hidden = false;
  el.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 6000);
}

function setRunning(running) {
  $$("button.run").forEach((b) => { b.disabled = running; });
  $("#drop").style.pointerEvents = running ? "none" : "";
}

// ------------------------------------------------------------------ upload
async function upload(file) {
  if (!file) return;
  if (job && job.state === "running") return toast("a step is already running");
  setStatus("running", "Uploading…");
  try {
    const r = await fetch(withToken(`/api/jobs?filename=${encodeURIComponent(file.name)}`),
      { method: "POST", body: file });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || r.statusText);
    clearInterval(pollTimer);
    job = j;
    $("#input-img").src = withToken(j.artifacts.input);
    $("#input-name").textContent = file.name;
    $("#input-preview").hidden = false;
    versions = { trace: 0, check: 0, build: 0, verify: 0 };
    renderedBuild = -1;
    viewerData = null;
    resetResults();
    pickState.picked = [];
    loadPicker(withToken(j.artifacts.input));
    render();
    showPanel("trace");
    setStatus("idle", "Image ready");
  } catch (e) {
    setStatus("error", "Upload failed");
    toast(e.message);
  }
}

$("#drop").addEventListener("click", () => $("#file").click());
$("#drop").addEventListener("dragover", (e) => { e.preventDefault(); $("#drop").classList.add("over"); });
$("#drop").addEventListener("dragleave", () => $("#drop").classList.remove("over"));
$("#drop").addEventListener("drop", (e) => {
  e.preventDefault();
  $("#drop").classList.remove("over");
  upload(e.dataTransfer.files[0]);
});
$("#file").addEventListener("change", (e) => { upload(e.target.files[0]); e.target.value = ""; });

// ------------------------------------------------------------------ palette picker
const pickState = { canvas: null, ctx: null, picked: [] };
const rgbDist2 = (a, b) => {
  const [r1, g1, b1] = hexRgb(a), [r2, g2, b2] = hexRgb(b);
  return (r1 - r2) ** 2 + (g1 - g2) ** 2 + (b1 - b2) ** 2;
};
const mergeDist = () => Number($('#trace-form [name="merge_distance"]').value) || 40;

function loadPicker(src) {
  const img = new Image();
  img.onload = () => {
    const scale = Math.min(1, 4000 / Math.max(img.naturalWidth, img.naturalHeight));
    const c = document.createElement("canvas");
    c.width = Math.round(img.naturalWidth * scale);
    c.height = Math.round(img.naturalHeight * scale);
    const ctx = c.getContext("2d", { willReadFrequently: true });
    ctx.drawImage(img, 0, 0, c.width, c.height);
    pickState.canvas = c;
    pickState.ctx = ctx;
    $("#picker-img").src = src;
    $("#picker-block").hidden = false;
    renderPicks();
  };
  img.src = src;
}

function sampleAt(e) {
  if (!pickState.ctx) return null;
  const rect = $("#picker-img").getBoundingClientRect();
  const fx = (e.clientX - rect.left) / rect.width;
  const fy = (e.clientY - rect.top) / rect.height;
  if (fx < 0 || fx >= 1 || fy < 0 || fy >= 1) return null;
  const x = Math.min(pickState.canvas.width - 1, Math.floor(fx * pickState.canvas.width));
  const y = Math.min(pickState.canvas.height - 1, Math.floor(fy * pickState.canvas.height));
  const d = pickState.ctx.getImageData(x, y, 1, 1).data;
  const hex = "#" + [d[0], d[1], d[2]].map((v) => v.toString(16).padStart(2, "0")).join("");
  return { x, y, a: d[3], hex };
}

function drawLoupe(e) {
  const s = sampleAt(e);
  const loupe = $("#loupe");
  if (!s) { loupe.hidden = true; return; }
  const canvas = $("#loupe-canvas");
  const ctx = canvas.getContext("2d");
  const Z = canvas.width / 13;  // 13 source pixels across the lens
  ctx.imageSmoothingEnabled = false;
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.fillStyle = "#fff";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.drawImage(pickState.canvas, s.x - 6.5, s.y - 6.5, 13, 13, 0, 0, canvas.width, canvas.height);
  ctx.strokeStyle = "rgba(0,0,0,.8)";
  ctx.lineWidth = 1;
  ctx.strokeRect(canvas.width / 2 - Z / 2, canvas.height / 2 - Z / 2, Z, Z);
  $("#loupe-hex").textContent = s.a < 128 ? "transparent" : s.hex;
  const box = $("#picker").getBoundingClientRect();
  loupe.hidden = false;
  loupe.style.left = Math.max(0, Math.min(box.width - 136, e.clientX - box.left + 18)) + "px";
  loupe.style.top = Math.max(0, Math.min(box.height - 136, e.clientY - box.top + 18)) + "px";
}

function renderPicks() {
  $("#pick-chips").replaceChildren(...pickState.picked.map((c) => {
    const chip = document.createElement("span");
    chip.className = "chip pick";
    const sw = document.createElement("i");
    sw.style.background = c;
    const code = document.createElement("code");
    code.textContent = c;
    const rm = document.createElement("button");
    rm.type = "button";
    rm.textContent = "×";
    rm.setAttribute("aria-label", "remove " + c);
    rm.addEventListener("click", () => {
      pickState.picked = pickState.picked.filter((p) => p !== c);
      renderPicks();
    });
    chip.append(sw, code, rm);
    return chip;
  }));
  $("#pick-empty").hidden = pickState.picked.length > 0;
  $("#pick-clear").hidden = pickState.picked.length === 0;
  const picked = pickState.picked.length > 0;
  // trace.py reads these only when detecting the palette; explicit --palette bypasses them
  for (const name of ["max_colours", "min_share"]) {
    const el = $('#trace-form [name="' + name + '"]');
    if (picked && !el.disabled) {
      el.dataset.value = el.value;
      el.type = "text";
      el.value = "not used — picked palette";
      el.disabled = true;
    } else if (!picked && el.disabled) {
      el.disabled = false;
      el.type = "number";
      el.value = el.dataset.value || el.defaultValue;
    }
  }
  // empty = detect the palette; picked colours are sent as --palette
  $('#trace-form [name="palette"]').value = pickState.picked.join(",");
}

$("#pick-clear").addEventListener("click", () => {
  pickState.picked = [];
  renderPicks();
});

function addPick(hex) {
  const d2 = mergeDist() ** 2;
  const near = pickState.picked.find((p) => rgbDist2(p, hex) <= d2);
  if (near) {
    toast(`${hex} merges into ${near} (within merge distance ${mergeDist()})`);
    return;
  }
  pickState.picked.push(hex);
  renderPicks();
}

$("#picker").addEventListener("mousemove", drawLoupe);
$("#picker").addEventListener("mouseleave", () => { $("#loupe").hidden = true; });
$("#picker").addEventListener("click", (e) => {
  const s = sampleAt(e);
  if (!s) return;
  if (s.a < 128) return toast("that pixel is transparent");
  addPick(s.hex);
});
$('#trace-form [name="merge_distance"]').addEventListener("input", () => {
  const d2 = mergeDist() ** 2;
  const kept = [];
  for (const c of pickState.picked) if (!kept.some((p) => rgbDist2(p, c) <= d2)) kept.push(c);
  if (kept.length !== pickState.picked.length) {
    pickState.picked = kept;
    renderPicks();
  }
});

// ------------------------------------------------------------------ steps
function formValues(form) {
  const o = {};
  for (const el of form.elements) {
    if (!el.name || el.matches(":disabled")) continue;
    if (el.type === "checkbox") o[el.name] = el.checked;
    else if (el.value !== "") o[el.name] = el.value;
  }
  return o;
}

async function run(step, body) {
  if (!job || job.state === "running") return;
  setRunning(true);
  setStatus("running", step + " running…");
  versions[step]++;
  try {
    const r = await fetch(withToken(`/api/jobs/${job.id}/${step}`), {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || r.statusText);
    poll();
  } catch (e) {
    setRunning(false);
    setStatus("error", "Error");
    toast(e.message);
  }
}

function poll() {
  clearInterval(pollTimer);
  let running = true;
  pollTimer = setInterval(async () => {
    const id = job.id;
    try {
      const r = await fetch(withToken(`/api/jobs/${id}`));
      const j = await r.json();
      if (!r.ok) throw new Error(j.error || r.statusText);
      job = j;
      render();
      if (j.state !== "running" && !j.previewing) {
        clearInterval(pollTimer);
        pollTimer = null;
      }
      if (running && j.state !== "running") {
        running = false;
        setRunning(false);
        if (j.state === "done") {
          setStatus("done", j.step[0].toUpperCase() + j.step.slice(1) + " complete");
        } else {
          setStatus("error", "Error");
          $("#log-box").open = true;
          toast(j.error || "step failed");
        }
      }
    } catch (e) {
      clearInterval(pollTimer);
      pollTimer = null;
      setRunning(false);
      setStatus("error", "Connection lost");
      toast(e.message);
    }
  }, 1000);
}

$("#trace-form").addEventListener("submit", (e) => { e.preventDefault(); run("trace", formValues(e.target)); });
$("#build-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const v = formValues(e.target);
  if (v.keep_colours) delete v.print_colours;  // an explicit colour list overrides the count
  if (v.mode === "multi" && !v.print_colours && !v.keep_colours && job && (job.palette || []).length) {
    v.print_colours = String(job.palette.length);  // blank = every traced colour prints
  }
  const body = {};
  if (v.size_value) body[v.size_mode || "height"] = v.size_value;
  delete v.size_mode;
  delete v.size_value;
  if (v.merge) body.merge_small = v.min_piece;
  delete v.mode;
  delete v.merge;
  delete v.min_piece;
  run("build", Object.assign(v, body));
});
$("#check-run").addEventListener("click", () => {
  const v = formValues($("#build-form"));
  piecesStale = false;
  run("check", { [v.size_mode]: v.size_value, base_colour: v.base_colour,
    base_thickness: v.base_thickness, min_piece: v.min_piece });
});
$('#build-form [name="mode"]').addEventListener("change", (e) => {
  const single = e.target.value === "single";
  $("#single-opts").hidden = $("#single-opts").disabled = !single;
  $("#multi-opts").hidden = $("#multi-opts").disabled = single;
  render();
});
// a check result only describes the values it was run with
$("#build-form").addEventListener("input", (e) => {
  if (["size_mode", "size_value", "base_colour", "base_thickness", "min_piece"].includes(e.target.name)) {
    piecesStale = true;
    render();
  }
});
$("#verify-run").addEventListener("click", () => run("verify", {}));
$("#trace-next").addEventListener("click", () => showPanel("build"));
$("#build-next").addEventListener("click", () => showPanel("verify"));

// ------------------------------------------------------------------ render
function resetResults() {
  $("#palette-chips").replaceChildren();
  $("#trace-meta").textContent = "";
  $("#trace-preview").hidden = true;
  $("#raw-link").hidden = true;
  $("#parts-wrap").hidden = true;
  $("#parts").querySelector("tbody").replaceChildren();
  $("#build-meta").textContent = "";
  $("#zip-link").hidden = true;
  $("#preview-card").hidden = true;
  $("#viewer-card").hidden = true;
  $("#pieces").hidden = true;
  $("#verify-banner").hidden = true;
  $("#checks").replaceChildren();
  $("#verify-card").hidden = true;
}

function render() {
  if (!job) return;
  setRunning(job.state === "running");
  if (job.state !== "running") {
    setStatus(job.state === "error" ? "error" : job.state === "done" ? "done" : "idle",
      job.state === "error" ? "Error" : job.state === "done" ? "Done" : "Ready");
  }

  const can = job.can || {};
  $$(".step").forEach((b) => {
    const k = b.dataset.panel;
    b.disabled = k !== "upload" && !can[k];
  });

  $("#log").textContent = job.log || "";
  $("#log-state").textContent = job.step ? `· ${job.step}` : "";

  const art = job.artifacts || {};
  if (art.traced) {
    const src = withToken(art.traced) + "?v=" + versions.trace;
    if ($("#traced-img").getAttribute("src") !== src) $("#traced-img").src = src;
    $("#trace-preview").hidden = false;
  }
  $("#palette-chips").replaceChildren(...(job.palette || []).map((c) => {
    const chip = document.createElement("span");
    chip.className = "chip";
    const i = document.createElement("i");
    i.style.background = c;
    const t = document.createElement("code");
    t.textContent = c;
    chip.append(i, t);
    return chip;
  }));
  $("#trace-meta").textContent = job.islands ? `${job.islands} islands` : "";
  $("#build-palette").textContent = (job.palette || []).length ? "Traced colours: " + job.palette.join("  ") : "";
  $("#trace-next").hidden = !art.traced;
  $("#build-next").hidden = !job.manifest;
  if (art.raw) {
    $("#raw-link").href = withToken(art.raw) + "?v=" + versions.trace;
    $("#raw-link").hidden = false;
  }

  const pieces = !$("#single-opts").hidden && !piecesStale && job.pieces;
  $("#pieces").hidden = !pieces;
  if (pieces) {
    $("#pieces-meta").textContent = `${pieces.flagged} of ${pieces.total} pieces to glue are too small. ` +
      "Change the smallest size and check again, or tick merge before building.";
    for (const k of ["flagged", "simplified"]) {
      const src = withToken(art[k]) + "?v=" + versions.check;
      if ($(`#${k}-img`).getAttribute("src") !== src) $(`#${k}-img`).src = $(`#${k}-link`).href = src;
    }
  }

  if (job.manifest) {
    renderBuild(art);
    if (art.preview) {
      const src = withToken(art.preview) + "?v=" + versions.build;
      if ($("#preview-img").getAttribute("src") !== src) $("#preview-img").src = src;
    }
    $("#preview-card").hidden = !art.preview;
  } else if (renderedBuild !== -1) {
    renderedBuild = -1;
    viewerData = null;
    $("#parts-wrap").hidden = true;
    $("#parts").querySelector("tbody").replaceChildren();
    $("#build-meta").textContent = "";
    $("#zip-link").hidden = true;
    $("#preview-card").hidden = true;
    $("#viewer-card").hidden = true;
  }

  if (job.checks && job.checks.length) {
    const ok = job.passed === true;
    const banner = $("#verify-banner");
    banner.hidden = false;
    banner.className = "banner " + (ok ? "ok" : "bad");
    banner.textContent = ok ? "PASS — every check passed" : "FAILED — see the checks below";
    $("#checks").replaceChildren(...job.checks.map((c) => {
      const li = document.createElement("li");
      li.className = c.ok ? "ok" : "bad";
      li.append(c.label + ": ");
      const s = document.createElement("span");
      s.textContent = c.detail;
      li.append(s);
      return li;
    }));
  } else if (job.state === "error" && job.step === "verify") {
    const banner = $("#verify-banner");
    banner.hidden = false;
    banner.className = "banner bad";
    banner.textContent = "FAILED — " + (job.error || "verify failed");
    $("#checks").replaceChildren();
  } else {
    $("#verify-banner").hidden = true;
    $("#checks").replaceChildren();
    if (!art.verify) $("#verify-card").hidden = true;
  }
  if (art.verify) {
    const src = withToken(art.verify) + "?v=" + versions.verify;
    if ($("#verify-img").getAttribute("src") !== src) $("#verify-img").src = src;
    $("#verify-card").hidden = false;
  }
}

function renderBuild(art) {
  if (renderedBuild === versions.build) return;
  renderedBuild = versions.build;
  const man = job.manifest;
  $("#build-meta").textContent =
    `${man.size_mm[0]} × ${man.size_mm[1]} mm · colour ${man.colour_height} mm · base ${man.base_thickness} mm`;
  const tbody = $("#parts").querySelector("tbody");
  tbody.replaceChildren(...man.parts.map((p) => {
    const tr = document.createElement("tr");
    const name = document.createElement("td");
    const sw = document.createElement("span");
    sw.className = "swatch";
    sw.style.background = p.hex;
    name.append(sw, p.name + (p.has_base ? " + base" : ""));
    const group = document.createElement("td");
    group.textContent = p.glued ? "glue-on" : "multi-colour";
    const area = document.createElement("td");
    area.textContent = p.area_mm2.toFixed(1);
    const z = document.createElement("td");
    z.textContent = `${p.z[0]}–${p.z[1]} mm`;
    const dl = document.createElement("td");
    const a = document.createElement("a");
    a.href = withToken(`/api/jobs/${job.id}/files/build/${encodeURIComponent(p.file)}`);
    a.download = p.file;
    a.textContent = "STL";
    dl.append(a);
    tr.append(name, group, area, z, dl);
    return tr;
  }));
  $("#parts-wrap").hidden = false;
  if (art.zip) {
    $("#zip-link").href = withToken(art.zip);
    $("#zip-link").hidden = false;
  }
  loadViewer(versions.build).catch(() => {});
}

// ------------------------------------------------------------------ 3D viewer
const hexRgb = (h) => [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)];

function parseBinarySTL(buf) {
  if (buf.byteLength < 84) return null;
  const dv = new DataView(buf);
  const n = dv.getUint32(80, true);
  if (84 + n * 50 !== buf.byteLength) return null;  // ASCII STL is not supported by the viewer
  const out = new Float32Array(n * 9);
  let o = 84, w = 0;
  for (let i = 0; i < n; i++) {
    o += 12;
    for (let j = 0; j < 9; j++) { out[w++] = dv.getFloat32(o, true); o += 4; }
    o += 2;
  }
  return out;
}

async function loadViewer(version) {
  const man = job.manifest;
  if (!man) return;
  const id = job.id;
  const posChunks = [], colChunks = [];
  let total = 0;
  for (const p of man.parts) {
    const r = await fetch(withToken(`/api/jobs/${id}/files/build/${encodeURIComponent(p.file)}`));
    if (!r.ok) return viewerFallback();
    const t = parseBinarySTL(await r.arrayBuffer());
    if (!t) return viewerFallback();
    const rgb = hexRgb(p.hex);
    const col = new Uint8Array(t.length);
    for (let k = 0; k < t.length; k += 9) {
      const ux = t[k + 3] - t[k], uy = t[k + 4] - t[k + 1], uz = t[k + 5] - t[k + 2];
      const vx = t[k + 6] - t[k], vy = t[k + 7] - t[k + 1], vz = t[k + 8] - t[k + 2];
      const nx = uy * vz - uz * vy, ny = uz * vx - ux * vz, nz = ux * vy - uy * vx;
      const ln = Math.hypot(nx, ny, nz) || 1;
      const sh = 0.55 + 0.45 * Math.max(0, (nx * 0.35 - ny * 0.45 + nz * 0.82) / ln);
      for (let j = 0; j < 9; j++) col[k + j] = Math.round(rgb[j % 3] * sh);
    }
    posChunks.push(t);
    colChunks.push(col);
    total += t.length;
    if (job.id !== id || versions.build !== version) return; // a newer build replaced this one
  }
  const pos = new Float32Array(total);
  const col = new Uint8Array(total);
  let o = 0;
  for (let i = 0; i < posChunks.length; i++) {
    pos.set(posChunks[i], o);
    col.set(colChunks[i], o);
    o += posChunks[i].length;
  }
  const lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity];
  for (let i = 0; i < pos.length; i += 3) {
    for (let k = 0; k < 3; k++) {
      if (pos[i + k] < lo[k]) lo[k] = pos[i + k];
      if (pos[i + k] > hi[k]) hi[k] = pos[i + k];
    }
  }
  for (let i = 0; i < pos.length; i += 3) {
    pos[i] -= (lo[0] + hi[0]) / 2;
    pos[i + 1] -= (lo[1] + hi[1]) / 2;
    pos[i + 2] -= (lo[2] + hi[2]) / 2;
  }
  const radius = Math.max(hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]) / 2 || 1;
  if (!initViewerGl()) return viewerFallback();
  uploadAttribute("pos", pos, viewerGl.gl.FLOAT, false);
  uploadAttribute("col", col, viewerGl.gl.UNSIGNED_BYTE, true);
  viewerData = { count: total / 3, radius };
  $("#viewer-card").hidden = false;
  drawViewer();
}

function viewerFallback() {
  viewerData = null;
  $("#viewer-card").hidden = true;
}

// WebGL for its depth buffer: sorting whole triangles lets big ones paint over nearer parts
function initViewerGl() {
  if (viewerGl) return true;
  const gl = $("#viewer").getContext("webgl");
  if (!gl) return false;
  const program = gl.createProgram();
  for (const [type, source] of [
    [gl.VERTEX_SHADER, `
      attribute vec3 pos, col;
      uniform vec4 rot;
      uniform vec3 scale;
      varying vec3 shade;
      void main() {
        float rx = rot.x * pos.x - rot.y * pos.y;
        float ry = rot.y * pos.x + rot.x * pos.y;
        gl_Position = vec4(rx * scale.x, (rot.z * ry + rot.w * pos.z) * scale.y,
                           (rot.w * ry - rot.z * pos.z) * scale.z, 1.0);
        shade = col;
      }`],
    [gl.FRAGMENT_SHADER, `
      precision mediump float;
      varying vec3 shade;
      void main() { gl_FragColor = vec4(shade, 1.0); }`],
  ]) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    gl.attachShader(program, shader);
  }
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return false;
  gl.useProgram(program);
  gl.enable(gl.DEPTH_TEST);
  viewerGl = { gl, program, buffers: { pos: gl.createBuffer(), col: gl.createBuffer() } };
  return true;
}

function uploadAttribute(name, data, type, normalise) {
  const { gl, program, buffers } = viewerGl;
  gl.bindBuffer(gl.ARRAY_BUFFER, buffers[name]);
  gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
  const at = gl.getAttribLocation(program, name);
  gl.enableVertexAttribArray(at);
  gl.vertexAttribPointer(at, 3, type, normalise, 0, 0);
}

function drawViewer() {
  if (!viewerData) return;
  const canvas = $("#viewer");
  const W = Math.max(320, canvas.clientWidth || 640);
  const H = canvas.clientHeight || 460;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  if (canvas.width !== Math.round(W * dpr) || canvas.height !== Math.round(H * dpr)) {
    canvas.width = Math.round(W * dpr);
    canvas.height = Math.round(H * dpr);
  }
  const { gl, program } = viewerGl;
  const { count, radius } = viewerData;
  const { yaw, pitch, zoom } = viewerCam;
  const scale = Math.min(W, H) * 0.44 * zoom / radius;
  gl.viewport(0, 0, canvas.width, canvas.height);
  gl.uniform4f(gl.getUniformLocation(program, "rot"), Math.cos(yaw), Math.sin(yaw), Math.cos(pitch), Math.sin(pitch));
  gl.uniform3f(gl.getUniformLocation(program, "scale"), 2 * scale / W, 2 * scale / H, 0.5 / radius);
  gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
  gl.drawArrays(gl.TRIANGLES, 0, count);
}

function scheduleDraw() {
  if (raf) return;
  raf = requestAnimationFrame(() => {
    raf = null;
    drawViewer();
  });
}

const canvas = $("#viewer");
canvas.addEventListener("pointerdown", (e) => {
  drag = { x: e.clientX, y: e.clientY };
  canvas.setPointerCapture(e.pointerId);
});
canvas.addEventListener("pointermove", (e) => {
  if (!drag) return;
  viewerCam.yaw += (e.clientX - drag.x) * 0.01;
  viewerCam.pitch = Math.max(-1.2, Math.min(1.2, viewerCam.pitch + (e.clientY - drag.y) * 0.01));
  drag = { x: e.clientX, y: e.clientY };
  scheduleDraw();
});
canvas.addEventListener("pointerup", () => { drag = null; });
canvas.addEventListener("pointercancel", () => { drag = null; });
canvas.addEventListener("wheel", (e) => {
  if (!viewerData) return;
  e.preventDefault();
  viewerCam.zoom = Math.max(0.3, Math.min(3, viewerCam.zoom * (e.deltaY > 0 ? 0.93 : 1.07)));
  scheduleDraw();
}, { passive: false });
window.addEventListener("resize", () => { if (viewerData) scheduleDraw(); });
