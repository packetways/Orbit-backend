"""GPU-free checks for the optional video API, using temporary job files."""

import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engine

with tempfile.TemporaryDirectory() as temp:
    engine.DATA = Path(temp)
    import server
    from django.test import Client
    from django.core.files.uploadedfile import SimpleUploadedFile

    server.state = "ready"
    c = Client(HTTP_HOST="localhost")

    def send():
        return c.post(
            "/api/v1/jobs/video", {"file": SimpleUploadedFile("test.mp4", b"not a valid video")}
        )

    server.VIDEO_SCOPE = "off"
    assert send().status_code == 501
    server.VIDEO_SCOPE = "local"
    assert (
        c.get("/api/v1/health", HTTP_CF_CONNECTING_IP="192.0.2.1").json()["video_worker"] == "disabled"
    )
    server.VIDEO_SCOPE = "research"
    assert send().status_code == 400
    with patch.object(server.video, "validate", return_value=True):
        first = send()
        assert first.status_code == 202 and first.json()["kind"] == "video"
        assert send().status_code == 202 and send().status_code == 503
    jid = first.json()["job_id"]
    folder = server.jobs / jid
    assert server.policy.usage(server.jobs) == 2 * server.policy.VIDEO_RESERVE
    server.record(folder, status="done")
    (folder / "model.sog").write_bytes(b"sample")
    url = "/media/jobs/" + jid + "/model.sog"
    r = c.get(url)
    assert r.status_code == 200 and "no-store" in r["Cache-Control"]
    r.close()
    assert Client(HTTP_HOST="localhost").get(url).status_code == 404
    os.utime(folder / "state.json", (time.time() - 3700,) * 2)
    assert c.get(url).status_code == 404
    server.policy.sweep(server.jobs)
    assert not folder.exists()
    print("Video access, limits and expiry OK")
