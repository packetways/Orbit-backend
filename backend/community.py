"""Anonymous community API. Published assets and their post share one transaction."""

import hashlib
import json
import re
import secrets
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from django.contrib.auth.hashers import check_password, make_password
from django.http import HttpResponse, JsonResponse
from django.urls import path, re_path

import protection as policy

FILES = {
    "model.ply": "application/octet-stream",
    "thumb.jpg": "image/jpeg",
    "model_camera.json": "application/json",
    "model_input.png": "image/png",
}
TAGS = ("show", "tip", "ask")
SCHEMA = """
PRAGMA auto_vacuum=FULL;
CREATE TABLE IF NOT EXISTS posts(
 id INTEGER PRIMARY KEY AUTOINCREMENT, tag TEXT, title TEXT, body TEXT, nickname TEXT,
 password_hash TEXT, created_at TEXT, job_id TEXT, views INTEGER DEFAULT 0,
 up INTEGER DEFAULT 0, down INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS comments(
 id INTEGER PRIMARY KEY AUTOINCREMENT, post_id INTEGER REFERENCES posts ON DELETE CASCADE,
 parent_id INTEGER, nickname TEXT, body TEXT, password_hash TEXT, created_at TEXT);
CREATE INDEX IF NOT EXISTS by_post ON comments(post_id,id);
CREATE TABLE IF NOT EXISTS votes(
 post_id INTEGER REFERENCES posts ON DELETE CASCADE, voter TEXT, PRIMARY KEY(post_id,voter));
CREATE TABLE IF NOT EXISTS assets(
 post_id INTEGER REFERENCES posts ON DELETE CASCADE, name TEXT, data BLOB,
 PRIMARY KEY(post_id,name));
"""
SELECT = """SELECT id,tag,title,body,nickname,created_at,job_id,views,up,down,
 (SELECT count(*) FROM comments WHERE post_id=posts.id AND password_hash IS NOT NULL)
 AS comment_count FROM posts """


class Failure(Exception):
    def __init__(self, message, status=400, code="invalid"):
        self.response = JsonResponse({"error": dict(code=code, message=message)}, status=status)


def field(data, key, size, label):
    value = data.get(key)
    if isinstance(value, str):
        if key != "password":
            value = value.strip()
        if value.strip() and (4 if key == "password" else 1) <= len(value) <= size:
            return value
    raise Failure(label + " 항목을 확인해 주세요.")


def check(data, row):
    if not check_password(field(data, "password", 32, "비밀번호"), row["password_hash"]):
        raise Failure("비밀번호가 맞지 않습니다.", 403, "wrong_password")


def post(row):
    result = dict(row)
    job = result.pop("job_id")
    base = f"/media/community/{row['id']}/"
    result["model"] = (
        dict(
            job_id=job,
            thumbnail_url=base + "thumb.jpg",
            model_url=base + "model.ply",
            camera_url=base + "model_camera.json",
        )
        if job
        else None
    )
    result["best"] = result["up"] >= 20
    return result


def comments(db, item):
    roots = {}
    for row in db.execute(
        """SELECT id,parent_id,nickname,body,created_at,
            password_hash IS NULL AS deleted FROM comments WHERE post_id=? ORDER BY id""",
        (item["id"],),
    ):
        c = dict(row)
        parent = c.pop("parent_id")
        c.update(
            deleted=bool(c["deleted"]),
            replies=[],
            up=0,
            is_author=c["nickname"] == item["nickname"],
        )
        if parent:
            roots[parent]["replies"].append(c)
        else:
            roots[c["id"]] = c
    return [c for c in roots.values() if not c["deleted"] or c["replies"]]


def listing(db, query):
    page = query.get("page", "1")
    if not re.fullmatch("[1-9][0-9]{0,8}", page):
        raise Failure("페이지 번호를 확인해 주세요.")
    page = int(page)
    where, args = " WHERE 1", []
    if query.get("tag"):
        where += " AND tag=?"
        args.append(query["tag"])
    if query.get("best") == "1":
        where += " AND up>=20"
    if query.get("q"):
        where += " AND instr(lower(title||char(10)||body||char(10)||nickname),lower(?))>0"
        args.append(query["q"])
    total = db.execute("SELECT count(*) FROM posts" + where, args).fetchone()[0]
    rows = db.execute(
        SELECT + where + " ORDER BY id DESC LIMIT 20 OFFSET ?", args + [(page - 1) * 20]
    )
    return JsonResponse(dict(items=[post(r) for r in rows], total=total, page=page, page_size=20))


def routes(jobs):
    database = jobs.parent / "community.sqlite3"
    with closing(sqlite3.connect(database)) as db:
        db.executescript(SCHEMA)

    def publish(db, pid, job, request):
        if not isinstance(job, str) or not re.fullmatch("p_[0-9a-f]{32}", job):
            raise Failure("작업 번호를 확인해 주세요.")
        folder = jobs / job
        if (
            not policy.authorize(request, folder)
            or json.loads((folder / "state.json").read_bytes())["status"] != "done"
        ):
            raise Failure("본인이 완료한 작업만 올릴 수 있습니다.")
        for name in FILES:
            f = folder / name
            if not f.is_file() or f.is_symlink() or f.resolve().parent != folder.resolve():
                raise Failure("결과 파일을 확인해 주세요.")
            db.execute("INSERT INTO assets VALUES(?,?,?)", (pid, name, f.read_bytes()))

    def dispatch(db, request, action, data, pid, name, encoded):
        method = request.method
        now = datetime.now(timezone.utc).isoformat()
        if action == "asset":
            row = db.execute(
                "SELECT data FROM assets WHERE post_id=? AND name=?", (pid, name)
            ).fetchone()
            if not row:
                raise Failure("파일이 없습니다.", 404, "post_not_found")
            return HttpResponse(row[0], content_type=FILES[name])
        if action == "remove":
            row = db.execute("SELECT password_hash FROM comments WHERE id=?", (pid,)).fetchone()
            if not row or not row[0]:
                raise Failure("댓글이 없습니다.", 404, "comment_not_found")
            check(data, row)
            db.execute(
                "UPDATE comments SET nickname='',body='',password_hash=NULL WHERE id=?", (pid,)
            )
            return HttpResponse(status=204)
        if not pid and method == "GET":
            return listing(db, request.GET)
        if pid:
            row = db.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()
            if not row:
                raise Failure("글이 없습니다.", 404, "post_not_found")
        if action == "votes":
            value = data.get("value")
            if type(value) is not int or value not in (-1, 1):
                raise Failure("추천 값을 확인해 주세요.")
            voter = request.COOKIES.get("orbit_voter", "")
            if not re.fullmatch("[a-f0-9]{64}", voter):
                voter = secrets.token_hex(32)
            key = hashlib.sha256(voter.encode()).hexdigest()
            if not db.execute("INSERT OR IGNORE INTO votes VALUES(?,?)", (pid, key)).rowcount:
                raise Failure("이미 투표했습니다.", 409, "already_voted")
            up, down = row["up"] + (value == 1), row["down"] + (value == -1)
            db.execute("UPDATE posts SET up=?,down=? WHERE id=?", (up, down, pid))
            response = JsonResponse(dict(up=up, down=down, best=up >= 20))
            response.set_cookie(
                "orbit_voter",
                voter,
                max_age=31536000,
                httponly=True,
                secure=request.get_host() == "orbit.radish-mu.cloud",
                samesite="Strict",
            )
            return response
        if method == "POST":
            nick = field(data, "nickname", 12, "닉네임")
        if action == "comments":
            parent = data.get("parent_id")
            if parent is not None and (
                type(parent) is not int
                or not 0 < parent < 2**63
                or not db.execute(
                    """SELECT 1 FROM comments WHERE id=? AND post_id=?
                    AND parent_id IS NULL AND password_hash IS NOT NULL""",
                    (parent, pid),
                ).fetchone()
            ):
                raise Failure("답글을 달 댓글을 확인해 주세요.")
            body = field(data, "body", 500, "댓글")
            cid = db.execute(
                "INSERT INTO comments VALUES(NULL,?,?,?,?,?,?)",
                (pid, parent, nick, body, encoded, now),
            ).lastrowid
            return JsonResponse(
                dict(
                    id=cid,
                    nickname=nick,
                    body=body,
                    created_at=now,
                    up=0,
                    replies=[],
                    is_author=nick == row["nickname"],
                ),
                status=201,
            )
        if method in ("PATCH", "DELETE"):
            check(data, row)
            if method == "DELETE":
                db.execute("DELETE FROM posts WHERE id=?", (pid,))
                return HttpResponse(status=204)
            data = dict(row) | data
        if method == "GET":
            db.execute("UPDATE posts SET views=views+1 WHERE id=?", (pid,))
        else:
            tag = data.get("tag")
            if tag not in TAGS:
                raise Failure("분류를 선택해 주세요.")
            title = field(data, "title", 60, "제목")
            body = field(data, "body", 3000, "본문")
            if method == "POST":
                job = data.get("job_id")
                if job is not None and not isinstance(job, str):
                    raise Failure("작업 번호를 확인해 주세요.")
                pid = db.execute(
                    """INSERT INTO posts(tag,title,body,nickname,password_hash,created_at,job_id)
                                  VALUES(?,?,?,?,?,?,?)""",
                    (tag, title, body, nick, encoded, now, job),
                ).lastrowid
                if job is not None:
                    publish(db, pid, job, request)
            else:
                db.execute(
                    "UPDATE posts SET tag=?,title=?,body=? WHERE id=?", (tag, title, body, pid)
                )
        item = post(db.execute(SELECT + " WHERE id=?", (pid,)).fetchone())
        if method == "GET":
            item["comments"] = comments(db, item)
        return JsonResponse(item, status=201 if method == "POST" else 200)

    def api(request, action="posts", pid=None, name=None):
        try:
            allowed = {
                "posts": ("GET", "PATCH", "DELETE") if pid else ("GET", "POST"),
                "asset": ("GET",),
                "remove": ("DELETE",),
                "votes": ("POST",),
                "comments": ("POST",),
            }
            if request.method not in allowed[action]:
                raise Failure("지원하지 않는 요청입니다.", 405)
            if pid is not None and not re.fullmatch("[1-9][0-9]{0,17}", str(pid)):
                raise Failure("번호를 확인해 주세요.")
            data, encoded = {}, None
            if request.method != "GET":
                if request.headers.get("Sec-Fetch-Site") == "cross-site" or request.headers.get(
                    "Origin"
                ) not in (
                    None,
                    ("https" if request.get_host() == "orbit.radish-mu.cloud" else request.scheme)
                    + "://"
                    + request.get_host(),
                ):
                    raise Failure("다른 사이트에서 요청할 수 없습니다.", 403, "forbidden")
                if (
                    request.content_type != "application/json"
                    or int(request.META.get("CONTENT_LENGTH") or 0) > 65536
                ):
                    raise Failure("JSON 요청을 확인해 주세요.")
                data = json.loads(request.body.decode())
                if not isinstance(data, dict):
                    raise Failure("입력 내용을 확인해 주세요.")
                if request.method == "POST" and action != "votes":
                    encoded = make_password(field(data, "password", 32, "비밀번호"))
            with policy.guard, closing(sqlite3.connect(database)) as db, db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA foreign_keys=ON")
                if request.method in ("POST", "PATCH"):
                    available = policy.LIMIT - policy.usage(jobs)
                    pages = available // db.execute("PRAGMA page_size").fetchone()[0]
                    if pages <= db.execute("PRAGMA page_count").fetchone()[0]:
                        raise Failure("저장 공간이 가득 찼습니다.", 507, "storage_full")
                    db.execute(f"PRAGMA max_page_count={pages}")
                response = dispatch(db, request, action, data, pid, name, encoded)
                if (
                    request.method == "GET"
                    and action == "posts"
                    and not re.fullmatch("[a-f0-9]{64}", request.COOKIES.get("orbit_voter", ""))
                ):
                    response.set_cookie(
                        "orbit_voter",
                        secrets.token_hex(32),
                        max_age=31536000,
                        httponly=True,
                        secure=request.get_host() == "orbit.radish-mu.cloud",
                        samesite="Strict",
                    )
                return response
        except Failure as exc:
            return exc.response
        except (ValueError, RecursionError, OverflowError):
            return Failure("입력 내용을 확인해 주세요.").response
        except (sqlite3.Error, OSError) as exc:
            if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL:
                return Failure("저장 공간이 가득 찼습니다.", 507, "storage_full").response
            return Failure("저장소를 확인할 수 없습니다.", 503, "unavailable").response

    base = "api/v1/community/"
    return [
        path(base + "posts", api),
        path(base + "posts/<int:pid>", api),
        path(base + "posts/<int:pid>/votes", api, {"action": "votes"}),
        path(base + "posts/<int:pid>/comments", api, {"action": "comments"}),
        path(base + "comments/<int:pid>", api, {"action": "remove"}),
        re_path(
            r"^media/community/(?P<pid>[0-9]+)/(?P<name>model\.ply|thumb\.jpg|model_camera\.json|model_input\.png)$",
            api,
            {"action": "asset"},
        ),
    ]
