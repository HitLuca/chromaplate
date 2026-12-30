import io
import json
import threading
import urllib.parse
import urllib.request
from contextlib import contextmanager
from http.server import ThreadingHTTPServer

import pytest
from PIL import Image

import web


def png_bytes():
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), (255, 0, 0)).save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setattr(web, "JOBS_DIR", tmp_path / "web")
    monkeypatch.setattr(web, "jobs", {})
    monkeypatch.setattr(web, "token", None)
    web.JOBS_DIR.mkdir()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        yield base
    finally:
        srv.shutdown()
        srv.server_close()


@contextmanager
def request(url, method="GET", data=None, headers=None):
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    with urllib.request.urlopen(req) as r:
        yield r


def call(url, method="GET", data=None, headers=None):
    with request(url, method, data, headers) as r:
        return json.loads(r.read())


def test_clean_name():
    assert web.clean_name("Santa hat.png", strip_ext=True) == "Santa hat"
    assert web.clean_name("../bad/name\"?.png", strip_ext=True) == "name_"
    assert web.clean_name("头像") == "chromaplate"
    assert web.clean_name("   ") == "chromaplate"


def test_upload_name_rename_zip_and_reload(server):
    job = call(server + "/api/jobs?filename=" + urllib.parse.quote("santa hat.png"),
               method="POST", data=png_bytes())
    assert job["name"] == "santa hat"

    listed = call(server + "/api/jobs")
    assert [(p["id"], p["name"]) for p in listed] == [(job["id"], "santa hat")]

    job = call(f"{server}/api/jobs/{job['id']}/name", method="POST",
               data=json.dumps({"name": "xmas plate"}).encode(),
               headers={"Content-Type": "application/json"})
    assert job["name"] == "xmas plate"

    bd = web.JOBS_DIR / job["id"] / "build"
    bd.mkdir()
    (bd / "manifest.json").write_text("{}")
    web.jobs[job["id"]]["manifest"] = {}
    web.save(web.jobs[job["id"]])
    with request(f"{server}/api/jobs/{job['id']}/zip") as r:
        assert r.headers["Content-Disposition"] == 'attachment; filename="xmas plate.zip"'

    # a server restart drops memory and reloads the saved project from disk
    web.jobs.clear()
    reloaded = call(f"{server}/api/jobs/{job['id']}")
    assert reloaded["name"] == "xmas plate"
    assert reloaded["manifest"] == {}


def test_step_form_values_persist_with_job(server, monkeypatch):
    job = call(server + "/api/jobs?filename=art.png", method="POST", data=png_bytes())
    monkeypatch.setattr(web, "start", lambda job, *a: web.save(job))
    (web.JOBS_DIR / job["id"] / "traced.svg").write_text("<svg/>")
    call(f"{server}/api/jobs/{job['id']}/build", method="POST",
         data=json.dumps({"height": "80", "_form": {"size_value": "80", "mode": "multi"}}).encode(),
         headers={"Content-Type": "application/json"})
    saved = json.loads((web.JOBS_DIR / job["id"] / "job.json").read_text())
    assert saved["forms"]["build"] == {"size_value": "80", "mode": "multi"}
    web.jobs.clear()
    reloaded = call(f"{server}/api/jobs/{job['id']}")
    assert reloaded["forms"]["build"]["size_value"] == "80"
