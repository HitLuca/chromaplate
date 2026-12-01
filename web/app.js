const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];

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
let versions = { trace: 0, build: 0, verify: 0 };
let renderedBuild = -1;
let toastTimer = null;
let viewerData = null;
let viewerCam = { yaw: 0.611, pitch: 0.908, zoom: 1 };
let drag = null;
let raf = null;
let rafFull = false;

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
    job = j;
    $("#input-img").src = withToken(j.artifacts.input);
    $("#input-name").textContent = file.name;
    $("#input-preview").hidden = false;
    versions = { trace: 0, build: 0, verify: 0 };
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
    if (!el.name || el.disabled) continue;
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
  pollTimer = setInterval(async () => {
    const id = job.id;
    try {
      const r = await fetch(withToken(`/api/jobs/${id}`));
      const j = await r.json();
      if (!r.ok) throw new Error(j.error || r.statusText);
      const prev = job;
      job = j;
      render();
      if (prev.state === "running" && j.state !== "running") {
        clearInterval(pollTimer);
        pollTimer = null;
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
  const body = {};
  if (v.size_value) body[v.size_mode || "height"] = v.size_value;
  delete v.size_mode;
  delete v.size_value;
  run("build", Object.assign(v, body));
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
  $("#trace-next").hidden = !art.traced;
  $("#build-next").hidden = !job.manifest;
  if (art.raw) {
    $("#raw-link").href = withToken(art.raw) + "?v=" + versions.trace;
    $("#raw-link").hidden = false;
  }

  if (job.manifest) {
    renderBuild(art);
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
    tr.append(name, area, z, dl);
    return tr;
  }));
  $("#parts-wrap").hidden = false;
  if (art.zip) {
    $("#zip-link").href = withToken(art.zip);
    $("#zip-link").hidden = false;
  }
  if (art.preview) {
    const src = withToken(art.preview) + "?v=" + versions.build;
    if ($("#preview-img").getAttribute("src") !== src) $("#preview-img").src = src;
    $("#preview-card").hidden = false;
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
  const posChunks = [], colChunks = [], palette = [];
  let total = 0;
  for (const p of man.parts) {
    const r = await fetch(withToken(`/api/jobs/${id}/files/build/${encodeURIComponent(p.file)}`));
    if (!r.ok) return viewerFallback();
    const t = parseBinarySTL(await r.arrayBuffer());
    if (!t) return viewerFallback();
    const [cr, cg, cb] = hexRgb(p.hex);
    const base = palette.length;
    for (let l = 0; l <= 12; l++) {
      const sh = 0.55 + 0.45 * (l / 12);
      palette.push(`rgb(${Math.round(cr * sh)},${Math.round(cg * sh)},${Math.round(cb * sh)})`);
    }
    const idx = new Uint16Array(t.length / 9);
    for (let i = 0; i < idx.length; i++) {
      const k = i * 9;
      const ux = t[k + 3] - t[k], uy = t[k + 4] - t[k + 1], uz = t[k + 5] - t[k + 2];
      const vx = t[k + 6] - t[k], vy = t[k + 7] - t[k + 1], vz = t[k + 8] - t[k + 2];
      const nx = uy * vz - uz * vy, ny = uz * vx - ux * vz, nz = ux * vy - uy * vx;
      const ln = Math.hypot(nx, ny, nz) || 1;
      const sh = Math.max(0, (nx * 0.35 - ny * 0.45 + nz * 0.82) / ln);
      idx[i] = base + Math.round(sh * 12);
    }
    posChunks.push(t);
    colChunks.push(idx);
    total += idx.length;
    if (job.id !== id || versions.build !== version) return; // a newer build replaced this one
  }
  const pos = new Float32Array(total * 9);
  const col = new Uint16Array(total);
  let o = 0, c = 0;
  for (let i = 0; i < posChunks.length; i++) {
    pos.set(posChunks[i], o); o += posChunks[i].length;
    col.set(colChunks[i], c); c += colChunks[i].length;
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
  viewerData = { pos, col, palette, count: total, radius, depth: new Float32Array(total) };
  $("#viewer-card").hidden = false;
  drawViewer(true);
}

function viewerFallback() {
  viewerData = null;
  $("#viewer-card").hidden = true;
}

function drawViewer(full) {
  if (!viewerData) return;
  const canvas = $("#viewer");
  const W = Math.max(320, canvas.clientWidth || 640);
  const H = canvas.clientHeight || 460;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  if (canvas.width !== Math.round(W * dpr) || canvas.height !== Math.round(H * dpr)) {
    canvas.width = Math.round(W * dpr);
    canvas.height = Math.round(H * dpr);
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);

  const { pos, col, palette, count, radius, depth } = viewerData;
  const { yaw, pitch, zoom } = viewerCam;
  const ca = Math.cos(yaw), sa = Math.sin(yaw), ce = Math.cos(pitch), se = Math.sin(pitch);
  const scale = Math.min(W, H) * 0.44 * zoom / radius;
  const cx = W / 2, cy = H / 2;
  const step = full ? 1 : Math.max(1, Math.floor(count / 15000));
  const idx = [];
  for (let i = 0; i < count; i += step) {
    const k = i * 9;
    const d = [0, 0, 0], sx = [0, 0, 0], sy = [0, 0, 0];
    for (let v = 0; v < 3; v++) {
      const x = pos[k + v * 3], y = pos[k + v * 3 + 1], z = pos[k + v * 3 + 2];
      const rx = ca * x - sa * y;
      const ry = sa * x + ca * y;
      sx[v] = rx;
      sy[v] = ce * ry + se * z;
      d[v] = ce * z - se * ry;  // larger = nearer the camera
    }
    if ((sx[1] - sx[0]) * (sy[2] - sy[0]) - (sx[2] - sx[0]) * (sy[1] - sy[0]) <= 0) continue;  // back face
    depth[i] = Math.min(d[0], d[1], d[2]);
    idx.push(i);
  }
  idx.sort((a, b) => depth[a] - depth[b]);  // farthest first; centroid order lets big faces paint over the parts
  for (const i of idx) {
    const k = i * 9;
    let x, y, X0, Y0, X1, Y1, X2, Y2;
    x = pos[k]; y = pos[k + 1];
    X0 = cx + (ca * x - sa * y) * scale;
    Y0 = cy - (ce * (sa * x + ca * y) + se * pos[k + 2]) * scale;
    x = pos[k + 3]; y = pos[k + 4];
    X1 = cx + (ca * x - sa * y) * scale;
    Y1 = cy - (ce * (sa * x + ca * y) + se * pos[k + 5]) * scale;
    x = pos[k + 6]; y = pos[k + 7];
    X2 = cx + (ca * x - sa * y) * scale;
    Y2 = cy - (ce * (sa * x + ca * y) + se * pos[k + 8]) * scale;
    ctx.fillStyle = palette[col[i]];
    ctx.beginPath();
    ctx.moveTo(X0, Y0);
    ctx.lineTo(X1, Y1);
    ctx.lineTo(X2, Y2);
    ctx.closePath();
    ctx.fill();
  }
}

function scheduleDraw(full) {
  rafFull = rafFull || full;
  if (raf) return;
  raf = requestAnimationFrame(() => {
    raf = null;
    const f = rafFull;
    rafFull = false;
    drawViewer(f);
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
  scheduleDraw(false);
});
canvas.addEventListener("pointerup", () => { drag = null; scheduleDraw(true); });
canvas.addEventListener("pointercancel", () => { drag = null; scheduleDraw(true); });
canvas.addEventListener("wheel", (e) => {
  if (!viewerData) return;
  e.preventDefault();
  viewerCam.zoom = Math.max(0.3, Math.min(3, viewerCam.zoom * (e.deltaY > 0 ? 0.93 : 1.07)));
  scheduleDraw(true);
}, { passive: false });
window.addEventListener("resize", () => { if (viewerData) scheduleDraw(true); });
