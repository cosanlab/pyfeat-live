# tests/backend/test_generate_liveportrait.py
"""X-Renderer: liveportrait routes live Generate frames to the LivePortrait session."""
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
    """Tints the frame so the test can tell which renderer produced it."""

    def __init__(self, tint):
        self.tint, self.resets = tint, 0

    def reset(self):
        self.resets += 1

    def edit(self, rgb, *, expression, aus=None, strength, mouth_mode, blendshapes=None):
        return np.full_like(rgb, self.tint)

    def edit_multi(self, rgb, edits_map, max_faces=4):
        return np.full_like(rgb, self.tint), [{"bbox": [1, 2, 3, 4], "slot": 0}]


@pytest.fixture
def sessions(monkeypatch):
    from backend.routers import generate as gen
    mesh, lp = _StubSession(40), _StubSession(200)
    monkeypatch.setattr(gen, "_get_live_session", lambda app: mesh)
    monkeypatch.setattr(gen, "_get_lp_session", lambda app: lp)
    return mesh, lp


@pytest.fixture
def client(sessions):
    with TestClient(create_app()) as c:
        yield c


def _post(client, **extra):
    headers = {"Content-Type": "image/jpeg", "X-Live": "1", "X-Live-Multi": "1",
               "X-Face-Edits-Map": json.dumps({"0": {"aus": {"AU12": 2.0}, "strength": 0.6}}), **extra}
    return client.post("/api/generate/frame", content=_jpeg(np.full((96, 128, 3), 90, np.uint8)), headers=headers)


def _mean(r):
    return float(np.array(Image.open(io.BytesIO(r.content)).convert("RGB")).mean())


def test_default_renderer_is_the_mesh_session(client):
    r = _post(client)
    assert r.status_code == 200
    assert abs(_mean(r) - 40) < 10


def test_liveportrait_header_selects_liveportrait_session(client, sessions):
    r = _post(client, **{"X-Renderer": "liveportrait", "X-Live-Reset": "1"})
    assert r.status_code == 200
    assert abs(_mean(r) - 200) < 10
    assert json.loads(r.headers["X-Faces"]) == [{"bbox": [1, 2, 3, 4], "slot": 0}]
    mesh, lp = sessions
    assert (mesh.resets, lp.resets) == (0, 1)


def test_single_face_live_path_also_switches(client):
    r = client.post("/api/generate/frame", content=_jpeg(np.full((96, 128, 3), 90, np.uint8)),
                    headers={"Content-Type": "image/jpeg", "X-Live": "1", "X-Renderer": "liveportrait"})
    assert r.status_code == 200
    assert abs(_mean(r) - 200) < 10


def test_unavailable_liveportrait_is_a_503_with_reason(monkeypatch):
    from backend.routers import generate as gen

    def boom(app):
        raise RuntimeError("LivePortraitSession needs LIVEPORTRAIT_REPO pointing at a LivePortrait checkout")

    monkeypatch.setattr(gen, "_get_lp_session", boom)
    with TestClient(create_app()) as c:
        r = _post(c, **{"X-Renderer": "liveportrait"})
    assert r.status_code == 503
    assert "LIVEPORTRAIT_REPO" in r.json()["detail"]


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
        r = _post(c, **{"X-Renderer": "liveportrait", "X-Live-Reset": "1", "X-Max-Faces": "2"})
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
