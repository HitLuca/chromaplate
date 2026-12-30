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
function syncPresetName() {
  const p = TRACE_PRESETS[Number($("#detail-preset").value)];
  const custom = PRESET_FIELDS.some((k) => String($(`#trace-form [name="${k}"]`).value) !== String(p[k]));
  $("#detail-name").textContent = custom ? "Custom" : p.name;
}
$("#trace-form").addEventListener("input", (e) => {
  if (PRESET_FIELDS.includes(e.target.name)) syncPresetName();
});
applyTracePreset(Number($("#detail-preset").value));

const TOKEN = new URLSearchParams(location.search).get("token");
if (TOKEN) {
  sessionStorage.setItem("cp_token", TOKEN);
  history.replaceState(null, "", location.pathname + location.hash);
}
const withToken = (url) => {
  const t = sessionStorage.getItem("cp_token");
  return t ? url + (url.includes("?") ? "&" : "?") + "token=" + encodeURIComponent(t) : url;
};

let job = null;
let pollTimer = null;
let versions = { trace: 0, check: 0, build: 0, verify: 0 };
let piecesStale = false;
let keepColours = [];
let baseColour = "auto";
let paletteManual = false;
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
  if (job) {
    history.replaceState(null, "", "#job=" + encodeURIComponent(job.id) + "&panel=" + encodeURIComponent(name));
  }
}

function enterApp(panel) {
  $("#start").hidden = true;
  $("#steps").hidden = false;
  showPanel(panel);
}
$("#start-new").addEventListener("click", () => enterApp("upload"));
$("#start-continue").addEventListener("click", () => { $("#projects").hidden = false; });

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
    $("#project-name").value = j.name || "";
    $("#project-bar").hidden = false;
    $("#input-img").src = withToken(j.artifacts.input);
    $("#input-name").textContent = file.name;
    $("#input-preview").hidden = false;
    versions = { trace: 0, check: 0, build: 0, verify: 0 };
    renderedBuild = -1;
    viewerData = null;
    keepPick.src = ""; keepPick.canvas = null; keepPick.ctx = null;
    $("#keep-img").removeAttribute("src");
    resetResults();
    $('#build-form [name="print_colours"]').value = "";
    baseColour = "auto";
    keepColours = [];
    renderKeep();
    pickState.picked = [];
    paletteManual = false;
    loadPicker(withToken(j.artifacts.input));
    render();
    showPanel("trace");
    setStatus("idle", "Image ready");
    refreshProjects();
  } catch (e) {
    setStatus("error", "Upload failed");
    toast(e.message);
  }
}

// ------------------------------------------------------------------ projects
function setSelectValue(el, value) {
  if (value != null && value !== "" && ![...el.options].some((o) => o.value === String(value))) {
    const o = document.createElement("option");
    o.value = String(value);
    o.textContent = String(value);
    el.append(o);
  }
  el.value = value == null ? "" : String(value);
}

function applyForm(form, vals) {
  if (!vals) return;
  for (const el of form.elements) {
    if (!el.name) continue;
    if (el.type === "checkbox") el.checked = !!vals[el.name];
    else if (el.name in vals) {
      if (el.tagName === "SELECT") setSelectValue(el, vals[el.name]);
      else el.value = vals[el.name];
    }
  }
}

const hexLum = (h) => { const [r, g, b] = hexRgb(h); return 0.299 * r + 0.587 * g + 0.114 * b; };

function renderBase() {
  const pal = (job && job.palette) || [];
  const darkest = pal.length ? pal.reduce((best, c) => hexLum(c) < hexLum(best) ? c : best, pal[0]) : null;
  const values = ["auto", "none", ...pal];
  if (!values.includes(baseColour)) values.push(baseColour);
  const chip = (value, label, swatch, title) => {
    const on = baseColour === value;
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip keep" + (on ? " selected" : "");
    b.title = title || label;
    b.setAttribute("aria-pressed", on ? "true" : "false");
    if (swatch) {
      const sw = document.createElement("i");
      sw.style.background = swatch;
      b.append(sw);
    }
    const code = document.createElement("code");
    code.textContent = label;
    b.append(code);
    if (on) {
      const tick = document.createElement("b");
      tick.textContent = "✓";
      b.append(tick);
    }
    b.addEventListener("click", () => {
      baseColour = value;
      piecesStale = true;
      $("#pieces").hidden = true;
      renderBase();
    });
    return b;
  };
  $("#base-colour-chips").replaceChildren(
    chip("auto", "auto" + (darkest ? " (darkest)" : ""), darkest || "", "auto = darkest traced colour"),
    chip("none", "none", "", "none = no base"),
    ...pal.map((c) => chip(c, c, c, c)),
  );
  $('#build-form [name="base_colour"]').value = baseColour;
}

function syncPrintColours() {
  const el = $('#build-form [name="print_colours"]');
  const cur = el.value;
  const n = (job && job.palette && job.palette.length) || 12;
  if (el.dataset.count === String(n)) return;
  el.dataset.count = String(n);
  const all = document.createElement("option");
  all.value = "";
  all.textContent = "all traced colours";
  el.replaceChildren(all, ...Array.from({ length: n }, (_, i) => {
    const o = document.createElement("option");
    o.value = o.textContent = String(i + 1);
    return o;
  }));
  setSelectValue(el, cur);
}

function syncBuildMode() {
  const single = $('#build-form [name="mode"]').value === "single";
  $("#single-opts").hidden = $("#single-opts").disabled = !single;
  $("#multi-opts").hidden = $("#multi-opts").disabled = single;
}

async function openJob(id, panel) {
  try {
    const r = await fetch(withToken(`/api/jobs/${id}`));
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || r.statusText);
    clearInterval(pollTimer);
    pollTimer = null;
    job = j;
    $("#project-name").value = j.name || "";
    $("#project-bar").hidden = false;
    versions = { trace: 0, check: 0, build: 0, verify: 0 };
    renderedBuild = -1;
    viewerData = null;
    piecesStale = false;
    keepPick.src = ""; keepPick.canvas = null; keepPick.ctx = null;
    $("#keep-img").removeAttribute("src");
    resetResults();
    const art = j.artifacts || {};
    pickState.picked = [];
    if (art.input) {
      $("#input-img").src = withToken(art.input);
      $("#input-name").textContent = j.name || "";
      $("#input-preview").hidden = false;
      loadPicker(withToken(art.input));
    } else {
      $("#input-preview").hidden = true;
      $("#picker-block").hidden = true;
    }
    const forms = j.forms || {};
    syncPrintColours();
    $('#build-form [name="base_colour"]').value = "auto";
    applyForm($("#trace-form"), forms.trace);
    applyForm($("#build-form"), forms.build || forms.check);
    baseColour = $('#build-form [name="base_colour"]').value || "auto";
    syncBuildMode();
    syncPresetName();
    keepColours = ($('#build-form [name="keep_colours"]').value || "").split(",").filter(Boolean);
    renderKeep();
    const savedPalette = ((forms.trace || {}).palette || "").trim();
    paletteManual = !!savedPalette;
    pickState.picked = savedPalette ? savedPalette.split(",").filter(Boolean) : [...(j.palette || [])];
    renderPicks();
    render();
    const can = j.can || {};
    const fallback = j.manifest ? "build" : art.traced ? "trace" : "upload";
    enterApp(panel && (panel === "upload" || can[panel]) ? panel : fallback);
    if (j.state === "running") poll();
  } catch (e) {
    toast(e.message);
    $("#project-bar").hidden = true;
    history.replaceState(null, "", location.pathname);
  }
}

async function refreshProjects() {
  try {
    const r = await fetch(withToken("/api/jobs"));
    if (!r.ok) return;
    const list = await r.json();
    $("#project-list").replaceChildren(...list.map((p) => {
      const li = document.createElement("li");
      const b = document.createElement("button");
      b.type = "button";
      b.className = "project" + (job && job.id === p.id ? " active" : "");
      const img = document.createElement("img");
      if (p.input) img.src = withToken(`/api/jobs/${p.id}/files/${p.input}`);
      img.alt = "";
      const name = document.createElement("span");
      name.className = "project-name";
      name.textContent = p.name;
      const meta = document.createElement("span");
      meta.className = "project-meta";
      meta.textContent = `${new Date(p.created * 1000).toLocaleString()} · ` +
        (p.built ? "built" : p.traced ? "traced" : "uploaded");
      b.append(img, name, meta);
      b.addEventListener("click", () => openJob(p.id));
      li.append(b);
      return li;
    }));
    if (list.length === 0) $("#projects").hidden = true;
    $("#start-continue").disabled = list.length === 0;
  } catch (e) { /* the list is optional */ }
}
refreshProjects();
const hashParams = new URLSearchParams(location.hash.slice(1));
if (hashParams.get("job")) openJob(hashParams.get("job"), hashParams.get("panel"));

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

function raster(img) {
  const w = img.naturalWidth || 1000, h = img.naturalHeight || 1000;
  const scale = Math.min(1, 4000 / Math.max(w, h));
  const c = document.createElement("canvas");
  c.width = Math.round(w * scale);
  c.height = Math.round(h * scale);
  const ctx = c.getContext("2d", { willReadFrequently: true });
  ctx.drawImage(img, 0, 0, c.width, c.height);
  return { canvas: c, ctx };
}

function loadPicker(src) {
  const img = new Image();
  img.onload = () => {
    Object.assign(pickState, raster(img));
    $("#picker-img").src = src;
    $("#picker-block").hidden = false;
    renderPicks();
  };
  img.src = src;
}

const keepPick = { canvas: null, ctx: null, src: "" };

// the build picker samples the traced SVG so only colours that made it into the trace can be picked
function loadKeepPicker(src) {
  if (keepPick.src === src) return;
  keepPick.src = src;
  const img = new Image();
  img.onload = () => {
    if (keepPick.src !== src) return;
    Object.assign(keepPick, raster(img));
    $("#keep-img").src = src;
  };
  img.src = src;
}

function sampleAt(e, imgEl = $("#picker-img"), state = pickState) {
  if (!state.ctx) return null;
  const rect = imgEl.getBoundingClientRect();
  const fx = (e.clientX - rect.left) / rect.width;
  const fy = (e.clientY - rect.top) / rect.height;
  if (fx < 0 || fx >= 1 || fy < 0 || fy >= 1) return null;
  const x = Math.min(state.canvas.width - 1, Math.floor(fx * state.canvas.width));
  const y = Math.min(state.canvas.height - 1, Math.floor(fy * state.canvas.height));
  const d = state.ctx.getImageData(x, y, 1, 1).data;
  const hex = "#" + [d[0], d[1], d[2]].map((v) => v.toString(16).padStart(2, "0")).join("");
  return { x, y, a: d[3], hex };
}

function drawLoupe(e, imgEl = $("#picker-img"), loupe = $("#loupe"), hexEl = $("#loupe-hex"), state = pickState) {
  const s = sampleAt(e, imgEl, state);
  if (!s) { loupe.hidden = true; return; }
  const canvas = loupe.querySelector("canvas");
  const ctx = canvas.getContext("2d");
  const Z = canvas.width / 13;  // 13 source pixels across the lens
  ctx.imageSmoothingEnabled = false;
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.fillStyle = "#fff";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.drawImage(state.canvas, s.x - 6.5, s.y - 6.5, 13, 13, 0, 0, canvas.width, canvas.height);
  ctx.strokeStyle = "rgba(0,0,0,.8)";
  ctx.lineWidth = 1;
  ctx.strokeRect(canvas.width / 2 - Z / 2, canvas.height / 2 - Z / 2, Z, Z);
  hexEl.textContent = s.a < 128 ? "transparent" : s.hex;
  const box = loupe.parentElement.getBoundingClientRect();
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
      paletteManual = pickState.picked.length > 0;
      renderPicks();
    });
    chip.append(sw, code, rm);
    return chip;
  }));
  $("#pick-empty").hidden = pickState.picked.length > 0;
  $("#pick-clear").hidden = pickState.picked.length === 0;
  const manual = pickState.picked.length > 0 && paletteManual;
  // trace.py reads these only when detecting the palette; explicit --palette bypasses them
  for (const name of ["max_colours", "min_share"]) {
    $(`#trace-form [name="${name}"]`).disabled = manual;
  }
  // auto-detected colours show as chips but leave --palette empty so auto-detection still runs
  $('#trace-form [name="palette"]').value = manual ? pickState.picked.join(",") : "";
}

$("#pick-clear").addEventListener("click", () => {
  pickState.picked = [];
  paletteManual = false;
  renderPicks();
});

function renderKeep() {
  const palette = (job && job.palette) || [];
  $("#keep-block").hidden = palette.length === 0;
  $("#keep-palette").replaceChildren(...palette.map((c) => {
    const on = keepColours.includes(c);
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip keep" + (on ? " selected" : "");
    b.setAttribute("aria-pressed", on ? "true" : "false");
    b.title = (on ? "stop printing " : "print ") + c + " in the multicolour job";
    const sw = document.createElement("i");
    sw.style.background = c;
    const code = document.createElement("code");
    code.textContent = c;
    if (on) {
      const tick = document.createElement("b");
      tick.textContent = "✓";
      b.append(sw, code, tick);
    } else {
      b.append(sw, code);
    }
    b.addEventListener("click", () => toggleKeep(c));
    return b;
  }));
  $("#keep-empty").hidden = keepColours.length > 0;
  $("#keep-clear").hidden = keepColours.length === 0;
  $('#build-form [name="keep_colours"]').value = keepColours.join(",");
  $('#build-form [name="print_colours"]').disabled = keepColours.length > 0;
}

function printerLimit() {
  const v = $('#build-form [name="print_colours"]').value;
  return v === "" ? null : Number(v);
}

function expectedBase() {
  const form = $("#build-form");
  const thick = Number(form.querySelector('[name="base_thickness"]').value || 0);
  const bc = (form.querySelector('[name="base_colour"]').value || "auto").trim().toLowerCase();
  if (bc === "none" || !(thick > 0)) return null;
  if (bc !== "auto") return bc;
  const pal = (job && job.palette) || [];
  if (!pal.length) return null;
  return pal.reduce((best, c) => hexLum(c) < hexLum(best) ? c : best, pal[0]);
}

function printedCount(list) {
  const base = expectedBase();
  return list.length + (base && !list.includes(base) ? 1 : 0);
}

function keepExceeds(list) {
  const limit = printerLimit();
  return limit != null && printedCount(list) > limit ? limit : null;
}

function toggleKeep(c) {
  if (!keepColours.includes(c)) {
    const next = [...keepColours, c];
    const limit = keepExceeds(next);
    if (limit != null) {
      return toast(`Printer colours is set to ${limit} — printing ${c} would need ${printedCount(next)} colours including the base. Raise Printer colours or pick fewer.`);
    }
    keepColours = next;
  } else {
    keepColours = keepColours.filter((p) => p !== c);
  }
  piecesStale = true;
  $("#pieces").hidden = true;
  renderKeep();
}

$("#keep-clear").addEventListener("click", () => { keepColours = []; renderKeep(); });
$("#keep-picker").addEventListener("mousemove", (e) => drawLoupe(e, $("#keep-img"), $("#keep-loupe"), $("#keep-loupe-hex"), keepPick));
$("#keep-picker").addEventListener("mouseleave", () => { $("#keep-loupe").hidden = true; });
$("#keep-picker").addEventListener("click", (e) => {
  const s = sampleAt(e, $("#keep-img"), keepPick);
  if (!s) return;
  if (s.a < 128) return toast("that pixel is transparent");
  const palette = (job && job.palette) || [];
  if (!palette.length) return toast("trace the image first");
  const nearest = palette.reduce((best, c) => rgbDist2(c, s.hex) < rgbDist2(best, s.hex) ? c : best, palette[0]);
  if (!keepColours.includes(nearest)) toggleKeep(nearest);
});

function addPick(hex) {
  const d2 = mergeDist() ** 2;
  const near = pickState.picked.find((p) => rgbDist2(p, hex) <= d2);
  if (near) {
    toast(`${hex} merges into ${near} (within merge distance ${mergeDist()})`);
    return;
  }
  paletteManual = true;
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
    paletteManual = kept.length > 0;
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
  if (step !== "verify") body._form = formValues(step === "trace" ? $("#trace-form") : $("#build-form"));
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
          if (j.step === "trace") {
            paletteManual = ($('#trace-form [name="palette"]').value || "").trim() !== "";
            pickState.picked = [...(j.palette || [])];
            renderPicks();
          }
          setStatus("done", j.step[0].toUpperCase() + j.step.slice(1) + " complete");
          refreshProjects();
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
  if (v.keep_colours) {
    const limit = keepExceeds(keepColours);
    if (limit != null) {
      return toast(`Printer colours is set to ${limit} — ${printedCount(keepColours)} colours are picked including the base. Raise Printer colours or pick fewer.`);
    }
  }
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
  const body = { [v.size_mode]: v.size_value, base_colour: v.base_colour,
    base_thickness: v.base_thickness, min_piece: v.min_piece };
  if (v.mode !== "single") {
    if (v.keep_colours) body.keep_colours = v.keep_colours;
    else body.print_colours = v.print_colours || String((job && job.palette || []).length || 1);
  }
  run("check", body);
});
$('#build-form [name="mode"]').addEventListener("change", () => {
  syncBuildMode();
  render();
});
async function renameProject(raw) {
  if (!job) return;
  const name = (raw || "").trim();
  if (!name || name === job.name) {
    $("#project-name").value = job.name || "";
    $("#out-name").value = job.name || "";
    return;
  }
  try {
    const r = await fetch(withToken(`/api/jobs/${job.id}/name`), {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }),
    });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || r.statusText);
    job.name = j.name;
    $("#project-name").value = j.name;
    $("#out-name").value = j.name;
    setZipDownload();
    refreshProjects();
  } catch (e) {
    toast(e.message);
    $("#project-name").value = job.name || "";
    $("#out-name").value = job.name || "";
  }
}
function setZipDownload() {
  if (!job) return;
  $("#zip-link").download = (job.name || "chromaplate") + ".zip";
}
$("#project-name").addEventListener("change", (e) => renameProject(e.target.value));
$("#project-name").addEventListener("keydown", (e) => {
  if (e.key === "Enter") e.target.blur();
  if (e.key === "Escape") { e.target.value = job ? job.name || "" : ""; e.target.blur(); }
});
$("#out-name").addEventListener("change", (e) => renameProject(e.target.value));
// a check result only describes the values it was run with
$("#build-form").addEventListener("input", (e) => {
  if (["size_mode", "size_value", "base_colour", "base_thickness", "min_piece", "mode", "print_colours"].includes(e.target.name)) {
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
  $("#download-row").hidden = true;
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
    loadKeepPicker(src);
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
  const palette = job.palette || [];
  if (palette.length) keepColours = keepColours.filter((c) => palette.includes(c));
  syncPrintColours();
  renderBase();
  renderKeep();
  $("#trace-next").hidden = !art.traced;
  $("#build-next").hidden = !job.manifest;
  if (art.raw) {
    $("#raw-link").href = withToken(art.raw) + "?v=" + versions.trace;
    $("#raw-link").hidden = false;
  }

  const pieces = !piecesStale && job.pieces;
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
    $("#download-row").hidden = true;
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
    $("#out-name").value = job.name || "";
    setZipDownload();
    $("#zip-link").href = withToken(art.zip);
    $("#download-row").hidden = false;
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
  const posChunks = [], colChunks = [], parts = [];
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
    parts.push({ name: p.name, hex: p.hex, glued: !!p.glued, vStart: total / 3, vCount: t.length / 3, visible: true });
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
  viewerData = { count: total / 3, radius, parts, lifted: false, lift: radius * 0.5 };
  $("#viewer-card").hidden = false;
  renderViewerControls();
  drawViewer();
}

function renderViewerControls() {
  const box = $("#viewer-controls");
  if (!viewerData) { box.hidden = true; return; }
  const lift = $("#viewer-lift");
  lift.hidden = !viewerData.parts.some((p) => p.glued);
  lift.textContent = viewerData.lifted ? "Drop glue-on parts back" : "Lift glue-on parts";
  $("#viewer-parts").replaceChildren(...viewerData.parts.map((p) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip keep" + (p.visible ? " selected" : "");
    b.title = (p.visible ? "hide " : "show ") + p.name;
    const sw = document.createElement("i");
    sw.style.background = p.hex;
    const code = document.createElement("code");
    code.textContent = p.name + (p.glued ? " · glue-on" : "");
    b.append(sw, code);
    b.addEventListener("click", () => {
      p.visible = !p.visible;
      renderViewerControls();
      drawViewer();
    });
    return b;
  }));
  box.hidden = false;
}

$("#viewer-lift").addEventListener("click", () => {
  if (!viewerData) return;
  viewerData.lifted = !viewerData.lifted;
  renderViewerControls();
  drawViewer();
});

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
      uniform float zOff;
      varying vec3 shade;
      void main() {
        float rx = rot.x * pos.x - rot.y * pos.y;
        float ry = rot.y * pos.x + rot.x * pos.y;
        float pz = pos.z + zOff;
        gl_Position = vec4(rx * scale.x, (rot.z * ry + rot.w * pz) * scale.y,
                           (rot.w * ry - rot.z * pz) * scale.z, 1.0);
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
  const { parts, radius, lifted, lift } = viewerData;
  const { yaw, pitch, zoom } = viewerCam;
  const scale = Math.min(W, H) * 0.44 * zoom / radius;
  gl.viewport(0, 0, canvas.width, canvas.height);
  gl.uniform4f(gl.getUniformLocation(program, "rot"), Math.cos(yaw), Math.sin(yaw), Math.cos(pitch), Math.sin(pitch));
  gl.uniform3f(gl.getUniformLocation(program, "scale"), 2 * scale / W, 2 * scale / H, 0.5 / radius);
  const zOff = gl.getUniformLocation(program, "zOff");
  gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
  for (const p of parts) {
    if (!p.visible) continue;
    gl.uniform1f(zOff, lifted && p.glued ? lift : 0);
    gl.drawArrays(gl.TRIANGLES, p.vStart, p.vCount);
  }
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
