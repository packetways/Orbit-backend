import hashlib
import re
import secrets
import threading
import time
from pathlib import Path

LIMIT = 10_000_000_000
TTL = 3600
# 32 MP RGBA PNG plus the fixed 131072 splats, input and mesh exports.
RESERVE = 192 * 1024**2
VIDEO_RESERVE = 256 * 1024**2
guard = threading.RLock()
allowed = {'source.mp4','scene.ply','model.sog','MODEL_USAGE_NOTICE.txt','source.png','state.json','state.tmp','owner','model.ply','model_camera.json',
           'model_input.png','model_run.json','model_embedding.json','model.glb',
           'model.stl','thumb.jpg','info.json'}

def valid(folder):
    return bool(re.fullmatch('[pv]_[0-9a-f]{32}', folder.name)) and not (
        folder.is_symlink() or folder.is_junction()) and folder.is_dir()

def expired(folder, now):
    import json
    state = folder/'state.json'
    if not state.exists():
        return now-folder.stat().st_mtime >= TTL
    if state.is_symlink():
        return False
    data = json.loads(state.read_text(encoding='utf8'))
    return data.get('status') in ('done','failed') and now-state.stat().st_mtime >= TTL

def sweep(root):
    with guard:
        for folder in root.iterdir():
            try:
                if not valid(folder) or not expired(folder,time.time()):
                    continue
                files=list(folder.iterdir())
                if any(f.name not in allowed or f.is_symlink() or not f.is_file() for f in files):
                    continue
                for f in sorted(files,key=lambda x:x.name=='state.json'):
                    f.unlink(missing_ok=True)
                folder.rmdir()
            except (OSError, ValueError):
                continue

def usage(root):
    import json
    used=0
    for folder in root.iterdir():
        if not valid(folder):
            continue
        size=sum(f.stat().st_size for f in folder.iterdir() if f.is_file())
        state=folder/'state.json'
        if state.exists() and json.loads(state.read_text())['status'] in ('queued','running'):
            size=max(size,VIDEO_RESERVE if folder.name.startswith('v_') else RESERVE)
        used+=size
    return used

def room(root, reserve=RESERVE):
    db = root.parent/'community.sqlite3'
    return usage(root)+(db.stat().st_size if db.exists() else 0)+reserve <= LIMIT

def authorize(request,folder):
    token=request.COOKIES.get('orbit_owner','')
    if not valid(folder) or not re.fullmatch('[a-f0-9]{64}',token):
        return False
    try:
        return (not expired(folder,time.time()) and
                secrets.compare_digest((folder/'owner').read_text(),hashlib.sha256(token.encode()).hexdigest()))
    except (OSError,ValueError):
        return False

def protect(get_response):
    def handle(request):
        response=get_response(request)
        if request.path.startswith(('/api/','/media/')):
            response['Cache-Control']='private, no-store, no-cache, max-age=0, must-revalidate'
            response['Cloudflare-CDN-Cache-Control']='no-store'
            response['CDN-Cache-Control']='no-store'
            response['Pragma']='no-cache'
            response['Expires']='0'
            response['Vary']='Cookie'
            response['Cross-Origin-Resource-Policy']='same-origin'
        return response
    return handle
