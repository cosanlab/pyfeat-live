# tests/backend/test_generate_liveportrait.py
"""Generate frames are rendered by the LivePortrait session (the only renderer)."""
import io
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.main import create_app


def _jpeg(arr):
    buf = io.BytesIO()
    Image.fromarray(arr, "RGB").save(buf, format="JPEG", quality=90)
    return buf.getvalue()


class _StubSession:
    """Tints the frame so the test can tell the session produced it."""

    def __init__(self, tint):
        self.tint, self.resets = tint, 0

    def reset(self):
        self.resets += 1

    def edit(self, rgb, *, expression, aus=None, strength, blendshapes=None):
        return np.full_like(rgb, self.tint)

    def edit_multi(self, rgb, edits_map, max_faces=4):
        return np.full_like(rgb, self.tint), [{"bbox": [1, 2, 3, 4], "slot": 0}]


@pytest.fixture
def lp(monkeypatch):
    from backend.routers import generate as gen
    lp = _StubSession(200)
    monkeypatch.setattr(gen, "_get_lp_session", lambda app: lp)
    return lp


@pytest.fixture
def client(lp):
    with TestClient(create_app()) as c:
        yield c


def _post(client, **extra):
    headers = {"Content-Type": "image/jpeg", "X-Live": "1", "X-Live-Multi": "1",
               "X-Face-Edits-Map": json.dumps({"0": {"aus": {"AU12": 2.0}, "strength": 0.6}}), **extra}
    return client.post("/api/generate/frame", content=_jpeg(np.full((96, 128, 3), 90, np.uint8)), headers=headers)


def _mean(r):
    return float(np.array(Image.open(io.BytesIO(r.content)).convert("RGB")).mean())


def test_multi_face_live_frame_uses_the_session(client, lp):
    r = _post(client, **{"X-Live-Reset": "1"})
    assert r.status_code == 200
    assert abs(_mean(r) - 200) < 10
    assert json.loads(r.headers["X-Faces"]) == [{"bbox": [1, 2, 3, 4], "slot": 0}]
    assert lp.resets == 1


def test_single_face_live_frame_uses_the_session(client):
    r = client.post("/api/generate/frame", content=_jpeg(np.full((96, 128, 3), 90, np.uint8)),
                    headers={"Content-Type": "image/jpeg", "X-Live": "1"})
    assert r.status_code == 200
    assert abs(_mean(r) - 200) < 10


def test_unavailable_liveportrait_is_a_503_with_reason(monkeypatch):
    from backend.routers import generate as gen

    def boom(app):
        raise RuntimeError("could not download the LivePortrait weights from KlingTeam/LivePortrait: offline")

    monkeypatch.setattr(gen, "_get_lp_session", boom)
    with TestClient(create_app()) as c:
        r = _post(c)
    assert r.status_code == 503
    assert "could not download the LivePortrait weights" in r.json()["detail"]


class _PipelinedStub(_StubSession):
    """Looks like a pipelined LivePortraitSession: frames go through submit(), not edit_multi()."""
    pipelined = True

    def __init__(self, tint):
        super().__init__(tint)
        self.submitted, self.closed = [], False

    def submit(self, rgb, edits_map, max_faces=4):
        from concurrent.futures import Future
        self.submitted.append((rgb.shape, edits_map, max_faces))
        fut = Future()
        fut.set_result((np.full_like(rgb, self.tint), [{"bbox": [5, 6, 7, 8], "slot": 2}]))
        return fut

    def edit_multi(self, *a, **k):
        raise AssertionError("pipelined sessions must be driven through submit()")

    def close(self):
        self.closed = True


def test_pipelined_session_uses_submit_and_skips_the_generate_lock(monkeypatch):
    import asyncio
    from backend.routers import generate as gen
    lp = _PipelinedStub(200)
    monkeypatch.setattr(gen, "_get_lp_session", lambda app: lp)
    app = create_app()
    with TestClient(app) as c:
        # Hold the generate lock for the whole request: a pipelined frame must not wait on it.
        app.state.generate_lock = _HeldLock()
        r = _post(c, **{"X-Live-Reset": "1", "X-Max-Faces": "2"})
        assert r.status_code == 200
        assert abs(_mean(r) - 200) < 10
        assert json.loads(r.headers["X-Faces"]) == [{"bbox": [5, 6, 7, 8], "slot": 2}]
        assert lp.resets == 1
        assert lp.submitted == [((96, 128, 3), {"0": {"aus": {"AU12": 2.0}, "strength": 0.6}}, 2)]
        app.state.generate_liveportrait = lp
    assert lp.closed                                   # app shutdown stops the worker processes


class _HeldLock:
    async def __aenter__(self):
        raise AssertionError("the pipelined path must not take generate_lock")

    async def __aexit__(self, *exc):
        return False


def test_frame_request_never_starts_a_download(monkeypatch):
    from backend.routers import generate as gen
    built = []
    monkeypatch.setattr(gen, "_get_lp_session", lambda app: built.append(1))
    monkeypatch.setattr(gen, "_models_status", lambda: {"state": "missing", "done": 0, "total": 0, "error": None})
    with TestClient(create_app()) as c:
        r = _post(c)
    assert r.status_code == 503
    assert "not downloaded" in r.json()["detail"]
    assert built == []


def test_models_download_reports_progress(monkeypatch):
    import sys
    import threading
    import types
    from backend.routers import generate as gen
    gate, present = threading.Event(), [False]

    def download(progress):
        progress(5, 10)
        gate.wait(5)
        present[0] = True

    fake = types.SimpleNamespace(status=lambda: {"ready": present[0]}, download=download)
    pkg = types.ModuleType("pyfeat_generator.liveportrait")
    pkg.assets = fake
    monkeypatch.setitem(sys.modules, "pyfeat_generator.liveportrait", pkg)
    monkeypatch.setitem(sys.modules, "pyfeat_generator.liveportrait.assets", fake)
    monkeypatch.setattr(gen, "_MODELS", {"state": "unknown", "done": 0, "total": 0, "error": None})
    with TestClient(create_app()) as c:
        assert c.get("/api/generate/models").json()["state"] == "missing"
        assert c.post("/api/generate/models/download").json()["state"] == "downloading"
        for _ in range(100):
            st = c.get("/api/generate/models").json()
            if st["total"]:
                break
        assert (st["state"], st["done"], st["total"]) == ("downloading", 5, 10)
        gate.set()
        for _ in range(200):
            st = c.get("/api/generate/models").json()
            if st["state"] == "ready":
                break
        assert st["state"] == "ready"
