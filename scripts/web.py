"""Small stdlib web UI for the chromaplate pipeline. Nothing in the CLI scripts is modified.

usage: uv run scripts/web.py [--host 127.0.0.1] [--port 8000] [--token SECRET] [--self-check]

Each upload becomes a job in out/web/<id>/. A step runs the matching script as a subprocess with the
options sent by the browser; its full stdout/stderr is kept in job.json and polled back by the UI.
"""
import argparse
import io
import json
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "web"
JOBS_DIR = ROOT / "out" / "web"
MAX_UPLOAD = 50 * 1024 * 1024
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}
HEX = re.compile(r"#[0-9a-fA-F]{6}")
MIME = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
        ".js": "text/javascript; charset=utf-8", ".png": "image/png", ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg", ".webp": "image/webp", ".svg": "image/svg+xml",
        ".json": "application/json", ".stl": "model/stl", ".zip": "application/zip"}

jobs, jobs_lock = {}, threading.Lock()
run_lock = threading.Lock()  # vtracer/trimesh are CPU-heavy: one pipeline step at a time
token = None


def job_dir(job):
    return JOBS_DIR / job["id"]


def save(job):
    (job_dir(job) / "job.json").write_text(json.dumps(job, indent=1))


def clean_name(name, strip_ext=False):
    if strip_ext:
        name = Path(name).stem
    name = re.sub(r"[^A-Za-z0-9._ -]+", "_", name or "").strip(" .")[:80]
    return "chromaplate" if re.fullmatch(r"[_ -]*", name) else name


def new_job(data, filename):
    ext = Path(filename).suffix.lower()
    if ext not in IMAGE_EXT:
        raise ValueError("upload must be a PNG, JPEG or WebP image")
    if not data:
        raise ValueError("empty upload")
    try:
        Image.open(io.BytesIO(data)).verify()
    except Exception:
        raise ValueError("upload is not a readable image")
    jid = uuid.uuid4().hex
    (JOBS_DIR / jid).mkdir(parents=True)
    (JOBS_DIR / jid / ("input" + ext)).write_bytes(data)
    job = {"id": jid, "name": clean_name(filename, strip_ext=True), "created": time.time(),
           "state": "idle", "step": None, "log": "", "error": None, "input": "input" + ext,
           "traced": False, "raw": False, "manifest": None, "preview": False, "previewing": False,
           "verify": False, "palette": [], "islands": None, "pieces": None, "checks": [], "passed": None}
    with jobs_lock:
        jobs[jid] = job
        save(job)
    return job


def public(job):
    out = {k: job.get(k) for k in ("id", "name", "created", "state", "step", "log", "error", "palette",
                                   "islands", "manifest", "checks", "passed", "previewing", "pieces",
                                   "forms")}
    base = f"/api/jobs/{job['id']}/files/"
    art = {}
    if job.get("input"):
        art["input"] = base + job["input"]
    if job.get("traced"):
        art["traced"] = base + "traced.svg"
    if job.get("raw"):
        art["raw"] = base + "traced.raw.svg"
    if job.get("pieces"):
        art["flagged"] = base + "check/flagged.svg"
        art["simplified"] = base + "check/simplified.svg"
    if job.get("manifest"):
        art["manifest"] = base + "build/manifest.json"
        art["zip"] = f"/api/jobs/{job['id']}/zip"
    if job.get("preview"):
        art["preview"] = base + "build/preview.png"
    if job.get("verify"):
        art["verify"] = base + "build/verify.png"
    out["artifacts"] = art
    out["can"] = {"trace": bool(job.get("input")), "build": bool(job.get("traced")),
                  "verify": bool(job.get("manifest"))}
    return out


# ------------------------------------------------------------------ step options

def number(opts, key, lo, hi, cast=float):
    v = opts.get(key)
    if v in (None, ""):
        return None
    try:
        f = cast(v)
    except (TypeError, ValueError):
        raise ValueError(f"{key} must be a number")
    if not lo <= f <= hi:
        raise ValueError(f"{key} must be between {lo} and {hi}")
    return f


def colour(opts, key, allow_none=True):
    v = (opts.get(key) or "").strip().lower()
    if v in ("", "auto"):
        return "auto"
    if allow_none and v == "none":
        return "none"
    if not HEX.fullmatch(v):
        raise ValueError(f"{key} must be 'auto', 'none' or #rrggbb")
    return v


def trace_argv(job, opts):
    jd = job_dir(job)
    argv = [sys.executable, str(ROOT / "scripts" / "trace.py"), str(jd / job["input"]), str(jd / "traced.svg")]
    palette = (opts.get("palette") or "").strip()
    if palette:
        cols = [c.strip().lower() for c in palette.split(",")]
        if not all(HEX.fullmatch(c) for c in cols):
            raise ValueError("palette must be comma-separated #rrggbb colours")
        argv += ["--palette", ",".join(cols)]
    bg = (opts.get("background") or "auto").strip().lower()
    if bg not in ("auto", "none") and not HEX.fullmatch(bg):
        raise ValueError("background must be 'auto', 'none' or #rrggbb")
    argv += ["--background", bg]
    for key, flag, lo, hi, cast in (
            ("max_colours", "--max-colours", 1, 256, int),
            ("min_share", "--min-share", 0, 1, float),
            ("merge_distance", "--merge-distance", 0, 442, float),
            ("bg_tolerance", "--bg-tolerance", 0, 255, int),
            ("upscale_to", "--upscale-to", 0, 20000, int),
            ("denoise", "--denoise", 0, 31, int),
            ("flat_tolerance", "--flat-tolerance", 0, 255, int),
            ("speckle", "--speckle", 0, 100, float),
            ("corner", "--corner", 0, 180, int)):
        v = number(opts, key, lo, hi, cast)
        if v is not None:
            if key == "denoise" and v % 2 == 0:
                raise ValueError("denoise must be 0 or an odd filter size")
            argv += [flag, str(v)]
    if opts.get("keep_raw"):
        argv.append("--keep-raw")
    return argv


def build_argv(job, opts):
    jd = job_dir(job)
    argv = [sys.executable, str(ROOT / "scripts" / "build.py"), str(jd / "traced.svg"), str(jd / "build")]
    width, height = number(opts, "width", 1, 2000), number(opts, "height", 1, 2000)
    if width is not None and height is not None:
        raise ValueError("set width or height, not both")
    if width is not None:
        argv += ["--width", str(width)]
    if height is not None:
        argv += ["--height", str(height)]
    for key, flag, lo, hi in (("colour_height", "--colour-height", 0.01, 100),
                              ("base_thickness", "--base-thickness", 0, 100),
                              ("offset", "--offset", 0, 10),
                              ("close", "--close", 0, 10),
                              ("merge_small", "--merge-small", 0, 100)):
        v = number(opts, key, lo, hi)
        if v is not None:
            argv += [flag, str(v)]
    pc = number(opts, "print_colours", 0, 256, int)
    if pc is not None:
        argv += ["--print-colours", str(pc)]
    keep = [c.strip().lower() for c in (opts.get("keep_colours") or "").split(",") if c.strip()]
    if keep:
        if not all(HEX.fullmatch(c) for c in keep):
            raise ValueError("keep_colours must be comma-separated #rrggbb colours")
        if pc:
            raise ValueError("set printer colours or keep colours, not both")
        argv += ["--keep-colours", ",".join(keep)]
    bc = colour(opts, "base_colour")
    if bc != "auto":
        argv += ["--base-colour", bc]
    return argv


def check_argv(job, opts):
    jd = job_dir(job)
    argv = [sys.executable, str(ROOT / "scripts" / "small_pieces.py"), str(jd / "traced.svg"), str(jd / "check")]
    for key, flag, lo, hi in (("width", "--width", 1, 2000), ("height", "--height", 1, 2000),
                              ("base_thickness", "--base-thickness", 0, 100), ("min_piece", "--min-piece", 0, 100)):
        v = number(opts, key, lo, hi)
        if v is not None:
            argv += [flag, str(v)]
    bc = colour(opts, "base_colour")
    if bc != "auto":
        argv += ["--base-colour", bc]
    pc = number(opts, "print_colours", 0, 256, int)
    if pc is not None:
        argv += ["--print-colours", str(pc)]
    keep = [c.strip().lower() for c in (opts.get("keep_colours") or "").split(",") if c.strip()]
    if keep:
        if not all(HEX.fullmatch(c) for c in keep):
            raise ValueError("keep_colours must be comma-separated #rrggbb colours")
        if pc:
            raise ValueError("set printer colours or keep colours, not both")
        argv += ["--keep-colours", ",".join(keep)]
    return argv


def reset_for(job, step):
    jd = job_dir(job)
    if step == "trace":
        shutil.rmtree(jd / "build", ignore_errors=True)
        shutil.rmtree(jd / "check", ignore_errors=True)
        job["pieces"] = None
        (jd / "traced.svg").unlink(missing_ok=True)
        (jd / "traced.raw.svg").unlink(missing_ok=True)
        job.update(traced=False, raw=False, manifest=None, preview=False, previewing=False, verify=False,
                   palette=[], islands=None, checks=[], passed=None)
    elif step == "check":
        shutil.rmtree(jd / "check", ignore_errors=True)
        job["pieces"] = None
    elif step == "build":
        shutil.rmtree(jd / "build", ignore_errors=True)
        job.update(manifest=None, preview=False, previewing=False, verify=False, checks=[], passed=None)
    else:
        (jd / "build" / "verify.png").unlink(missing_ok=True)
        job.update(verify=False, checks=[], passed=None)


def after_step(job, step, opts):
    jd = job_dir(job)
    if step == "trace":
        if not (jd / "traced.svg").is_file():
            raise RuntimeError("trace.py finished but traced.svg is missing")
        job["traced"] = True
        job["raw"] = (jd / "traced.raw.svg").is_file()
        wanted = (opts.get("palette") or "").strip().lower()
        job["palette"] = [c.strip() for c in wanted.split(",")] if wanted else []
        if not job["palette"]:
            m = re.search(r"palette: (.+)", job["log"])
            if m:
                job["palette"] = re.findall(r"#[0-9a-f]{6}", m.group(1).lower())
        m = re.search(r"(\d+) islands in (\d+) colours", job["log"])
        job["islands"] = int(m.group(1)) if m else None
    elif step == "check":
        m = re.search(r"flagged: (\d+) of (\d+)", job["log"])
        if not m:
            raise RuntimeError("small_pieces.py finished without a result")
        job["pieces"] = {"flagged": int(m.group(1)), "total": int(m.group(2))}
    elif step == "build":
        mp = jd / "build" / "manifest.json"
        if not mp.is_file():
            raise RuntimeError("build.py finished but manifest.json is missing")
        job["manifest"] = json.loads(mp.read_text())
    elif step == "verify":
        job["verify"] = (jd / "build" / "verify.png").is_file()
        job["checks"] = []
        for line in job["log"].splitlines():
            m = re.match(r"\s*\[(ok|FAIL)\] ([^:]+): (.*)", line)
            if m:
                job["checks"].append({"ok": m.group(1) == "ok", "label": m.group(2).strip(),
                                      "detail": m.group(3).strip()})
        job["passed"] = job["state"] != "error"


def _run_argv(argv):
    try:
        p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, timeout=1800)
        log = p.stdout
        if p.stderr:
            log += ("" if not log or log.endswith("\n") else "\n") + p.stderr
        return log, p.returncode == 0
    except subprocess.TimeoutExpired as e:
        out = e.stdout if isinstance(e.stdout, str) else ""
        return (out or "") + "\nstep timed out after 1800 s", False
    except Exception as e:
        return f"{type(e).__name__}: {e}", False


def begin(job, step):
    reset_for(job, step)
    job.update(state="running", step=step, error=None, log="")
    save(job)


def _execute(job, step, argv, opts, prepared=False):
    with run_lock:
        if not prepared:
            with jobs_lock:
                begin(job, step)
        log, ok = _run_argv(argv)
        with jobs_lock:
            job["log"] = log
            try:
                if ok:
                    after_step(job, step, opts)
                job["state"] = "done" if ok else "error"
                if step == "verify":
                    job["passed"] = ok
                if not ok:
                    lines = [ln for ln in log.strip().splitlines() if ln.strip()]
                    job["error"] = lines[-1] if lines else "step failed"
            except Exception as e:
                job["state"] = "error"
                job["error"] = f"{type(e).__name__}: {e}"
            previewing = step == "build" and job["state"] == "done"
            if previewing:
                job["previewing"] = True
            save(job)
        if previewing:
            _preview(job)


def _preview(job):
    """Runs after the build is reported done: the STLs are usable long before the picture is."""
    manifest = job["manifest"]
    bd = job_dir(job) / "build"
    log, _ = _run_argv([sys.executable, str(ROOT / "scripts" / "preview.py"), str(bd)])
    with jobs_lock:
        if job["manifest"] is not manifest:  # a newer trace or build replaced these parts
            return
        job.update(previewing=False, preview=(bd / "preview.png").is_file())
        if job["step"] == "build":
            job["log"] += ("" if not job["log"] or job["log"].endswith("\n") else "\n") + log
        save(job)


def start(job, step, argv, opts):
    with jobs_lock:
        begin(job, step)
    threading.Thread(target=_execute, args=(job, step, argv, opts, True), daemon=True).start()


def list_jobs():
    out = []
    for d in sorted(JOBS_DIR.glob("*/job.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            j = json.loads(d.read_text())
        except (OSError, ValueError):
            continue
        name = j.get("name") or clean_name((d.parent.name)[:8])
        out.append({"id": j.get("id") or d.parent.name, "name": name,
                    "created": j.get("created") or d.stat().st_mtime, "state": j.get("state"),
                    "traced": bool(j.get("traced")), "built": bool(j.get("manifest")),
                    "preview": bool(j.get("preview")), "input": j.get("input")})
    return out[:50]


def zip_build(job):
    jd, bd = job_dir(job), job_dir(job) / "build"
    zpath = jd / "build.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        group = lambda f: 0 if f.name.startswith("multicolour-") else 1 if f.name.startswith("glued-") else 2
        for f in sorted(bd.iterdir(), key=lambda f: (group(f), f.name)):
            if f.is_file():
                z.write(f, f.name)
        if (jd / "traced.svg").is_file():
            z.write(jd / "traced.svg", "traced.svg")
    return zpath


# ------------------------------------------------------------------ HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "Chromaplate"

    def log_message(self, *args):
        pass

    def _auth(self, u):
        if token is None:
            return True
        given = self.headers.get("X-Token") or (parse_qs(u.query).get("token") or [""])[0]
        return secrets.compare_digest(given, token)

    def _json(self, obj, code=200):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _file(self, path, download=None):
        if not path.is_file():
            return self._json({"error": "not found"}, 404)
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", MIME.get(path.suffix.lower(), "application/octet-stream"))
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{download}"')
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _body(self, limit):
        n = int(self.headers.get("Content-Length") or 0)
        if n > limit:
            raise ValueError("request body too large")
        return self.rfile.read(n)

    def _job(self, jid):
        with jobs_lock:
            job = jobs.get(jid)
        if job is None:
            # the job folder survives a server restart; its job.json is the only state not kept in memory
            path = JOBS_DIR / jid / "job.json"
            if not re.fullmatch(r"[0-9a-f]{32}", jid) or not path.is_file():
                raise LookupError("job not found")
            job = json.loads(path.read_text())
            if job.get("state") == "running":
                job.update(state="error", error="the step was interrupted by a server restart")
            job["previewing"] = False
            with jobs_lock:
                job = jobs.setdefault(jid, job)
        return job

    def do_GET(self):
        try:
            u = urlparse(self.path)
            if u.path in ("/", "/index.html"):
                return self._file(WEB_DIR / "index.html")
            if u.path.startswith("/static/"):
                f = (WEB_DIR / unquote(u.path[len("/static/"):])).resolve()
                if WEB_DIR.resolve() not in f.parents:
                    return self._json({"error": "not found"}, 404)
                return self._file(f)
            if not self._auth(u):
                return self._json({"error": "unauthorised"}, 401)
            seg = [s for s in u.path.split("/") if s]
            if seg == ["api", "jobs"]:
                return self._json(list_jobs())
            if len(seg) == 3 and seg[:2] == ["api", "jobs"]:
                return self._json(public(self._job(seg[2])))
            if len(seg) == 4 and seg[:2] == ["api", "jobs"] and seg[3] == "zip":
                job = self._job(seg[2])
                return self._file(zip_build(job), f"{job.get('name') or 'chromaplate'}.zip")
            if len(seg) >= 5 and seg[:2] == ["api", "jobs"] and seg[3] == "files":
                job = self._job(seg[2])
                jd = job_dir(job).resolve()
                f = (jd / "/".join(seg[4:])).resolve()
                if jd not in f.parents:
                    return self._json({"error": "not found"}, 404)
                return self._file(f)
            self._json({"error": "not found"}, 404)
        except LookupError as e:
            self._json({"error": str(e)}, 404)
        except Exception as e:
            self._json({"error": f"{type(e).__name__}: {e}"}, 500)

    def do_POST(self):
        try:
            u = urlparse(self.path)
            if not self._auth(u):
                return self._json({"error": "unauthorised"}, 401)
            seg = [s for s in u.path.split("/") if s]
            if seg == ["api", "jobs"]:
                name = (parse_qs(u.query).get("filename") or ["input.png"])[0]
                return self._json(public(new_job(self._body(MAX_UPLOAD), name)), 201)
            if len(seg) == 4 and seg[:2] == ["api", "jobs"] and seg[3] == "name":
                job = self._job(seg[2])
                raw = (json.loads(self._body(64 * 1024) or b"{}").get("name") or "").strip()
                if not raw:
                    raise ValueError("name must not be empty")
                with jobs_lock:
                    job["name"] = clean_name(raw)
                    save(job)
                return self._json(public(job))
            if len(seg) == 4 and seg[:2] == ["api", "jobs"] and seg[3] in ("trace", "check", "build", "verify"):
                job = self._job(seg[2])
                step = seg[3]
                if job["state"] == "running":
                    return self._json({"error": "a step is already running"}, 409)
                opts = json.loads(self._body(1024 * 1024) or b"{}") if step != "verify" else {}
                form = opts.pop("_form", None)
                if form is not None:
                    job.setdefault("forms", {})[step] = form
                if step == "trace":
                    if not job.get("input"):
                        raise LookupError("upload an image first")
                    argv = trace_argv(job, opts)
                elif step in ("check", "build"):
                    if not (job_dir(job) / "traced.svg").is_file():
                        return self._json({"error": "trace the image first"}, 409)
                    argv = (check_argv if step == "check" else build_argv)(job, opts)
                else:
                    if not (job_dir(job) / "build" / "manifest.json").is_file():
                        return self._json({"error": "build the parts first"}, 409)
                    argv = [sys.executable, str(ROOT / "scripts" / "verify.py"),
                            str(job_dir(job) / "build")]
                start(job, step, argv, opts)
                return self._json({"ok": True}, 202)
            self._json({"error": "not found"}, 404)
        except LookupError as e:
            self._json({"error": str(e)}, 404)
        except ValueError as e:
            self._json({"error": str(e)}, 400)
        except Exception as e:
            self._json({"error": f"{type(e).__name__}: {e}"}, 500)


# ------------------------------------------------------------------ entry points

def self_check():
    src = ROOT / "data" / "01_input_transparent.png"
    job = new_job(src.read_bytes(), src.name)
    for step, argv, opts in (
            ("trace", trace_argv(job, {}), {}),
            ("build", build_argv(job, {"height": "80"}), {"height": "80"}),
            ("verify", [sys.executable, str(ROOT / "scripts" / "verify.py"),
                        str(job_dir(job) / "build")], {})):
        _execute(job, step, argv, opts)
        if job["state"] != "done":
            raise SystemExit(f"self-check: {step} failed\n{job['log']}")
    checks = {"traced.svg": job["traced"], "preview.png": job["preview"],
              "verify.png": job["verify"]}
    if not all(checks.values()) or not job["passed"]:
        raise SystemExit(f"self-check: missing artifacts {checks}, passed={job['passed']}\n{job['log']}")
    shutil.rmtree(job_dir(job), ignore_errors=True)
    with jobs_lock:
        jobs.pop(job["id"], None)
    print("self-check passed: trace -> build -> preview -> verify")


def main():
    global token
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--token", help="shared secret, passed as ?token= or X-Token")
    ap.add_argument("--self-check", action="store_true")
    a = ap.parse_args()
    token = a.token
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    if a.self_check:
        return self_check()
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    srv.daemon_threads = True
    note = " (token required)" if token else ""
    print(f"Chromaplate web UI on http://{a.host}:{a.port}{note}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
