"""Run in a fresh interpreter with Django and Pillow installed."""

import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engine

with tempfile.TemporaryDirectory() as temp:
    engine.DATA = Path(temp)
    import server
    from django.test import Client

    c = Client(HTTP_HOST="localhost")
    base = "/api/v1/community/"

    def send(method, url, status=200, **data):
        response = getattr(c, method)(base + url, data=data, content_type="application/json")
        assert response.status_code == status, (url, response.status_code, response.content[:250])
        assert "no-store" in response["Cache-Control"]
        assert b"password_hash" not in response.content
        return response.json() if status != 204 else None

    assert c.get("/api/v1/health").json()["community"] == "ready"
    auth = dict(password="test-pass")
    fields = dict(**auth, nickname="테스트", title="sample", body="내용", tag="show")
    send("post", "posts", 400, **(fields | dict(title=" ")))
    send("post", "posts", 400, **fields, job_id="../invalid")
    folder = server.jobs / ("p_" + "a" * 32)
    folder.mkdir()
    (folder / "owner").write_text(hashlib.sha256(b"b" * 64).hexdigest())
    for name in server.community.FILES:
        (folder / name).write_bytes(b"fixture")
    server.record(folder, status="done")
    send("post", "posts", 400, **fields, job_id=folder.name)
    c.cookies["orbit_owner"] = "b" * 64
    item = send("post", "posts", 201, **fields, job_id=folder.name)
    url = item["model"]["model_url"]
    os.utime(folder / "state.json", (1, 1))
    server.policy.sweep(server.jobs)
    assert not folder.exists()
    assert Client(HTTP_HOST="localhost").get(url).content == b"fixture"
    p = "posts/" + str(item["id"])
    assert send("get", "posts?q=sample&tag=show")["total"] == 1
    assert send("get", p)["views"] == 1
    send("patch", p, 403, password="oops", title="edited")
    assert send("patch", p, **auth, title="edited")["title"] == "edited"
    send("post", p + "/votes", value=1)
    send("post", p + "/votes", 409, value=-1)
    fields2 = dict(**auth, nickname="테스트", body="댓글")
    parent = send("post", p + "/comments", 201, **fields2, parent_id=None)
    reply = send("post", p + "/comments", 201, **fields2, parent_id=parent["id"])
    send("post", p + "/comments", 400, **fields2, parent_id=reply["id"])
    send("delete", "comments/" + str(parent["id"]), 204, **auth)
    root = send("get", p)["comments"][0]
    assert root["deleted"] and root["replies"][0]["is_author"]
    send("delete", p, 204, **auth)
    assert c.get(url).status_code == 404
    send("get", p, 404)
    send("post", "posts", 201, **fields, job_id=None)
    server.policy.LIMIT = 1
    assert not server.policy.room(server.jobs)
    send("post", "posts", 507, **fields)
    print("community integration OK")
