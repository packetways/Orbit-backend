"""LoopMap camera recovery and CUDA Gaussian fitting for noncommercial research."""

from pathlib import Path
import gc
import json
import os
import shutil
import subprocess
import sys
import zipfile
import math

import numpy as np
from PIL import Image, ImageOps

CACHE = Path(os.environ.get("ORBIT_VIDEO_CACHE", Path(__file__).resolve().parents[1] / ".cache"))
WEIGHTS = CACHE / "loopmap/model.safetensors"
CLI = CACHE / "sog/node_modules/@playcanvas/splat-transform/bin/cli.mjs"
NODE = str(CACHE / "sog/node.exe") if (CACHE / "sog/node.exe").is_file() else shutil.which("node")
LIMIT = 200 * 1024**2


def scope():
    if not available():
        return "off"
    config = WEIGHTS.with_name("scope.txt")
    default = config.read_text("utf8").strip() if config.is_file() else "local"
    return os.environ.get("ORBIT_VIDEO_SCOPE", default)


def available():
    import importlib.util

    return bool(
        NODE
        and CLI.is_file()
        and WEIGHTS.is_file()
        and WEIGHTS.with_name("LICENSE").is_file()
        and (CACHE / "loopmap-src/loopmap/__init__.py").is_file()
        and importlib.util.find_spec("av")
    )


def metadata(container):
    stream = container.streams.video[0]
    duration = float(
        stream.duration * stream.time_base if stream.duration else container.duration / 1e6
    )
    w, h = stream.width, stream.height
    if not (
        0 < duration < 61
        and min(w, h) >= 48
        and w * h <= 4096 * 2304
        and max(w, h) <= 5 * min(w, h)
        and stream.codec_context.name in ("h264", "hevc", "av1", "mpeg4", "vp9", "mjpeg")
    ):
        raise ValueError("invalid video")
    return stream, duration


def validate(file):
    import av

    try:
        if Path(file.name).suffix.lower() not in (".mp4", ".mov") or file.read(12)[4:8] != b"ftyp":
            return False
        file.seek(0)
        with av.open(
            file, format="mov", options={"enable_drefs": "0", "use_absolute_path": "0"}
        ) as container:
            metadata(container)
            return True
    except (ValueError, IndexError, TypeError, OSError, OverflowError, av.error.FFmpegError):
        return False
    finally:
        file.seek(0)


def extract(path):
    import av

    frames = []
    with path.open("rb") as source, av.open(
        source, format="mov", options={"enable_drefs": "0", "use_absolute_path": "0"}
    ) as container:
        stream, duration = metadata(container)
        count = min(48, max(8, math.ceil(duration * 10)))
        first = None
        for i, frame in enumerate(container.decode(stream)):
            if i > 7400 or frame.width * frame.height > 4096 * 2304:
                raise ValueError("video bounds")
            if frame.time is None:
                continue
            if first is None:
                first = frame.time
            t = frame.time - first
            if t >= 61:
                raise ValueError("duration")
            if t + 0.001 < len(frames) * duration / count:
                continue
            if len(frames) >= count:
                break
            wh = [
                max(16, round(24 * v / max(stream.width, stream.height)) * 16)
                for v in (stream.width, stream.height)
            ]
            rgb = frame.reformat(width=wh[0], height=wh[1], format="rgb24").to_ndarray()
            frames.append(np.rot90(rgb, round(getattr(frame, "rotation", 0) / 90)))
    if len(frames) < 4:
        raise ValueError("too few frames")
    return np.stack(frames)


def reconstruct(frames):
    import torch

    sys.path.insert(0, str(CACHE / "loopmap-src"))
    from loopmap import LoopMapper, AdaptiveStoppingConfig

    mapper = LoopMapper.from_checkpoint(WEIGHTS, device="cuda", accelerate="off", memory_efficient="on")
    imgs = torch.from_numpy(frames).permute(0, 3, 1, 2).float() / 255
    result = mapper.loop(
        imgs, adaptive_stopping=AdaptiveStoppingConfig(cutoff=0.2, max_steps=8)
    ).stop_result
    return [
        x.detach().cpu().numpy()
        for x in (result.camera_to_world, result.intrinsics, result.points, result.depth)
    ]


def fit(frames, poses, K, points, depth):
    import torch
    from video_cuda import Render

    rng = np.random.default_rng(42)
    n, h, w, _ = frames.shape
    R = poses[:, :3, :3]
    places = poses[:, :3, 3]
    if not all(np.isfinite(a).all() for a in (poses, K, depth, points)):
        raise ValueError("invalid camera")
    med = np.median(depth)
    if med <= 0 or np.linalg.norm(np.ptp(places, axis=0)) < med * 0.001:
        raise ValueError("no parallax")
    # Reject depth edges and extreme outliers before sampling.
    dy, dx = np.gradient(depth, axis=(1, 2))
    valid = (depth > med * 0.04) & (depth < med * 8) & (np.hypot(dx, dy) < depth * 0.05)
    ids = np.flatnonzero(valid)
    if len(ids) < 1024:
        raise ValueError("insufficient geometry")
    ids = rng.choice(ids, min(120000, len(ids)), replace=False)
    unit = depth.ravel()[ids] / K[ids // (h * w), 0, 0]

    def gpu(x):
        return torch.as_tensor(x, dtype=torch.float32, device="cuda")

    xyz = gpu(points.reshape(-1, 3)[ids])
    unit = gpu(unit[:, None])
    target = gpu(frames) / 255
    offset = torch.zeros_like(xyz, requires_grad=True)
    color = torch.logit(target.reshape(-1, 3)[ids].clamp(0.01, 0.99)).requires_grad_()
    alpha = torch.full_like(unit, -0.6, requires_grad=True)
    scale = torch.zeros_like(unit, requires_grad=True)
    opt = torch.optim.Adam(
        [
            dict(params=[x], lr=lr)
            for x, lr in zip([offset, color, alpha, scale], [0.025, 0.035, 0.04, 0.012])
        ],
        fused=True,
    )
    rot, centers, intr = map(gpu, [R, places, K])
    steps = 3000
    for j in range(steps):
        if j in (1000, 2200):
            for group in opt.param_groups:
                group["lr"] *= 0.45
        if j % n == 0:
            order = rng.permutation(n)
        i = int(order[j % n])
        opt.zero_grad(set_to_none=True)
        cam = (xyz + offset * unit - centers[i]) @ rot[i]
        z = cam[:, 2:3].clamp_min(med * 0.001)
        uv = cam[:, :2] / z * intr[i].diagonal()[:2] + intr[i, :2, 2]
        radius = ((unit * scale.exp() * intr[i, 0, 0] / z).square() + 0.20).sqrt().clamp(max=4.55)
        pred = Render.apply(
            torch.cat([uv, radius, alpha.sigmoid(), color.sigmoid()], 1), cam[:, 2].contiguous(), h, w
        )
        diff = pred[:, :, :3] - target[i]
        loss = (diff.square() + 0.0001).sqrt().mean() + 0.00002 * offset.square().mean()
        loss.backward()
        opt.step()
        with torch.no_grad():
            scale.clamp_(-2, 1.4)
            alpha.clamp_(-9, 8)
        if j in (0, 999, 2999):
            print("fit", j + 1, loss.item(), flush=True)
    x, s, a, c = [
        v.detach().cpu().numpy()
        for v in (xyz + offset * unit, unit * scale.exp(), alpha, color.sigmoid())
    ]
    # Orbit's viewer starts at +Z, Y points down. Use a depth fallback for parallel camera axes.
    look = R[:, :, 2]
    proj = np.eye(3) - look[:, :, None] * look[:, None, :]
    middle = np.linalg.lstsq(proj.sum(0), (proj @ places[:, :, None]).sum(0)[:, 0], rcond=1e-5)[0]
    if not 0.15 * med < (middle - places[0]) @ look[0] < 4 * med:
        middle = places[0] + look[0] * med
    up = -R[:, :, 1].mean(0)
    if np.linalg.norm(up) < 0.1:
        up = -R[0, :, 1]
    up /= np.linalg.norm(up)
    front = places[0] - middle
    front -= up * (up @ front)
    front /= np.linalg.norm(front)
    dist = np.linalg.norm(places - middle, axis=1).mean()
    x = (x - middle) @ np.stack([np.cross(front, up), -up, front]).T / dist
    keep = (a[:, 0] > -3.89) & (np.linalg.norm(x, axis=1) < 15)
    return x[keep], s[keep] / dist, a[keep], c[keep]


def save(out, x, s, a, c):
    if len(x) < 1000 or not all(np.isfinite(v).all() for v in (x, s, a, c)):
        raise ValueError("empty reconstruction")
    fields = "x y z nx ny nz f_dc_0 f_dc_1 f_dc_2 opacity scale_0 scale_1 scale_2 rot_0 rot_1 rot_2 rot_3".split()
    data = np.zeros((len(x), len(fields)), dtype="<f4")
    data[:, :3] = x
    data[:, 6:9] = (c - 0.5) / 0.28209479
    data[:, 9:10] = a
    data[:, 10:13] = np.log(s)
    data[:, 13] = 1
    ply = out / "scene.ply"
    with ply.open("wb") as f:
        f.write(
            (
                "ply\nformat binary_little_endian 1.0\nelement vertex %d\n" % len(x)
                + "".join("property float " + k + "\n" for k in fields)
                + "end_header\n"
            ).encode()
        )
        data.tofile(f)
    sog = out / "model.sog"
    subprocess.run(
        [NODE, str(CLI), "-w", "-q", str(ply), str(sog), "--sog-version", "2"], check=True, timeout=150
    )
    with zipfile.ZipFile(sog) as z:
        meta = json.loads(z.read("meta.json"))
        if meta["version"] != 2 or meta["count"] != len(x) or z.testzip():
            raise ValueError("sog")
    return len(x)


def generate(out, stage):
    import torch

    stage("extract_frames")
    frames = extract(out / "source.mp4")
    ImageOps.fit(Image.fromarray(frames[0]), (256, 256)).save(out / "thumb.jpg")
    stage("find_cameras")
    geometry = reconstruct(frames)
    gc.collect()
    torch.cuda.empty_cache()
    stage("train")
    values = fit(frames, *geometry)
    stage("saving")
    count = save(out, *values)
    url = "/media/jobs/" + out.name + "/"
    notice = (
        "LoopMap by Meta. Noncommercial research use only.\nhttps://huggingface.co/facebook/loopmap\n"
    )
    (out / "MODEL_USAGE_NOTICE.txt").write_text(
        notice + WEIGHTS.with_name("LICENSE").read_text("utf8"), encoding="utf8"
    )
    return dict(
        model=dict(
            url=url + "model.sog",
            format="sog",
            bytes=(out / "model.sog").stat().st_size,
            gaussians=count,
        ),
        camera=None,
        mesh=None,
        input_url=None,
        thumbnail_url=url + "thumb.jpg",
        frames=len(frames),
        notice_url=url + "MODEL_USAGE_NOTICE.txt",
    )
