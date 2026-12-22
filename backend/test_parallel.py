import sys, tempfile, io
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

sys.path[:0] = [str(Path(__file__).resolve().parent)]
import engine

with tempfile.TemporaryDirectory() as t:
    engine.DATA = Path(t)
    import server
    from django.test import Client
    from django.core.files.uploadedfile import SimpleUploadedFile

    server.state = "ready"
    buf = io.BytesIO()
    engine.Image.new("RGB", (64, 64)).save(buf, format="JPEG")
    photo = buf.getvalue()

    def client(token=None):
        c = Client(HTTP_HOST="localhost")
        if token:
            c.cookies["orbit_owner"] = token
        return c

    def upload(token):
        c = client(token)
        r = c.post(
            "/api/v1/jobs/photo", {"file": SimpleUploadedFile("mug.jpg", photo, "image/jpeg")}
        )
        assert r.status_code == 202, r.status_code
        return c.cookies["orbit_owner"].value, "/api/v1/jobs/" + r.json()["job_id"]

    page = client()
    r = page.get("/app/")
    assert r.status_code == 200 and "no-store" in r["Cache-Control"]
    seed = page.cookies["orbit_owner"].value
    page.get("/app/index.html")
    assert seed == page.cookies["orbit_owner"].value
    with ThreadPoolExecutor(10) as pool:
        rows = list(pool.map(upload, [seed] * 10))
    browser = client(rows[-1][0])
    assert all(
        browser.get(u).status_code == 200 and client().get(u).status_code == 404 for k, u in rows
    )
    assert {k for k, u in rows} == {seed}
    print("10 parallel first uploads OK")
