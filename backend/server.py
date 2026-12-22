import sys, os, secrets, time, json, threading, traceback, queue, shutil
from pathlib import Path
from datetime import datetime, timezone
sys.path.insert(0,str(Path(__file__).resolve().parent))
from engine import ROOT,DATA,Image,inference,generate
import protection as policy
import community
import video
from django.conf import settings
settings.configure(SECRET_KEY=secrets.token_urlsafe(48),DEBUG=False,ROOT_URLCONF=__name__,
    ALLOWED_HOSTS=['localhost','127.0.0.1','orbit.radish-mu.cloud'],INSTALLED_APPS=[],
    MIDDLEWARE=['protection.protect','django.middleware.security.SecurityMiddleware','django.middleware.common.CommonMiddleware'],
    DATA_UPLOAD_MAX_NUMBER_FILES=1,DATA_UPLOAD_MAX_NUMBER_FIELDS=8,APPEND_SLASH=False)
from django.core.wsgi import get_wsgi_application
from django.http import FileResponse,JsonResponse,HttpResponseRedirect
from django.urls import path,re_path
from django.views.static import serve
from django.views.decorators.http import require_POST
from django.views.decorators.cache import never_cache
from PIL import ImageOps
jobs=DATA/'jobs'
jobs.mkdir(exist_ok=True)
pending=queue.Queue(10)
lock=policy.guard
state='warming_up'
def error(code,msg,status):
    return JsonResponse({'error':dict(code=code,message=msg)},status=status)
def missing():
    return error('not_found','작업을 찾지 못했습니다.',404)
def record(out,**values):
    tmp=out/'state.tmp'
    tmp.write_text(json.dumps(dict(job_id=out.name,kind='video' if out.name.startswith('v_') else 'photo',**values)),encoding='utf8')
    with lock:tmp.replace(out/'state.json')
def read(out):
    with lock:return json.loads((out/'state.json').read_text(encoding='utf8'))
def owner_token(request):
    token = request.COOKIES.get('orbit_owner', '')
    return token if policy.re.fullmatch('[a-f0-9]{64}', token) else None


def set_owner(request, response, token):
    response.set_cookie('orbit_owner', token, httponly=True,
                        secure=request.get_host() == 'orbit.radish-mu.cloud',
                        samesite='Strict', max_age=86400)
    return response


@never_cache
def app_page(request):
    response = serve(request, path='index.html', document_root=ROOT/'frontend/app')
    response['Cloudflare-CDN-Cache-Control'] = 'no-store'
    response['Vary'] = 'Cookie'
    if not owner_token(request):
        set_owner(request, response, secrets.token_hex(32))
    return response


VIDEO_SCOPE = video.scope()


def video_enabled(request):
    return VIDEO_SCOPE == 'research' or (
        VIDEO_SCOPE == 'local' and request.get_host().split(':')[0] in ('localhost','127.0.0.1')
        and 'CF-Connecting-IP' not in request.headers and request.META.get('REMOTE_ADDR') == '127.0.0.1'
    )


def health(request):
    return JsonResponse(dict(photo_worker=state,queue_length=pending.qsize(),video_worker=state if video_enabled(request) else 'disabled',community='ready'))
@require_POST
def upload(request, is_video=False):
    if request.headers.get('Sec-Fetch-Site')=='cross-site' or request.headers.get('Origin') not in (None,('https' if request.get_host()=='orbit.radish-mu.cloud' else request.scheme)+'://'+request.get_host()):
        return error('forbidden','다른 사이트에서 요청할 수 없습니다.',403)
    if is_video and not video_enabled(request):
        return error('not_implemented','영상 처리가 꺼져 있습니다.',501)
    f=request.FILES.get('file')
    if is_video:
        if f and f.size>video.LIMIT:
            return error('too_large','200MB 이하 영상을 사용해 주세요.',413)
        if not f or not video.validate(f):
            return error('bad_file','60초 이내의 MP4 또는 MOV 영상을 확인해 주세요.',400)
        kind,mode='video',None
    else:
        if not f:return error('bad_file','사진을 선택해 주세요.',400)
        if f.size>60*1024**2:return error('too_large','60MB 이하 사진을 사용해 주세요.',413)
        mode=request.POST.get('mode','fast');kind=request.POST.get('photo_kind','real')
        if mode not in ('fast','quality') or kind not in ('real','synthetic') or request.POST.get('fit_camera','true') not in ('true','false'):
            return error('bad_request','지원하지 않는 설정입니다.',400)
        try:
            with Image.open(f,formats=['PNG','JPEG','WEBP']) as im:
                if im.width*im.height>32000000 or max(im.size)>6*min(im.size):raise ValueError()
                im=ImageOps.exif_transpose(im).convert('RGBA')
        except (ValueError,OSError,Image.DecompressionBombError,SyntaxError):
            return error('bad_file','JPG, PNG, WEBP 사진을 확인해 주세요.',400)
    if state!='ready':return error('warming_up','모델 준비 중입니다.',503)
    token = owner_token(request) or secrets.token_hex(32)
    with lock:
        if is_video:
            with pending.mutex:
                if sum(row[1]=='video' for row in pending.queue)>=2:
                    return error('queue_full','동영상 대기열이 가득 찼습니다.',503)
        if pending.full():
            return error('queue_full','대기열이 가득 찼습니다.',503)
        policy.sweep(jobs)
        if not policy.room(jobs,policy.VIDEO_RESERVE if is_video else policy.RESERVE):
            return error('storage_full','저장 공간이 가득 찼습니다. 잠시 후 다시 시도해 주세요.',507)
        out=jobs/(('v_' if is_video else 'p_')+secrets.token_hex(16))
        out.mkdir()
        try:
            (out/'owner').write_text(policy.hashlib.sha256(token.encode()).hexdigest())
            if is_video:
                with (out/'source.mp4').open('wb') as dest:
                    for chunk in f.chunks():
                        dest.write(chunk)
            else:
                im.save(out/'source.png')
            info=dict(job_id=out.name,kind='video' if is_video else 'photo',status='queued',queue_position=pending.qsize()+1,
                      created_at=datetime.now(timezone.utc).isoformat())
            (out/'state.json').write_text(json.dumps(info))
            pending.put_nowait((out,kind,mode,time.time()))
        except Exception:
            for f in out.iterdir():f.unlink()
            out.rmdir()
            raise
    response=JsonResponse(info,status=202)
    return set_owner(request, response, token)
def owned(view):
    def check(request,id):
        if id.startswith('v_') and not video_enabled(request):return missing()
        with lock:
            if not policy.authorize(request,jobs/id):return missing()
            return view(request,id)
    return check
@owned
def status(request,id):
    out=jobs/id
    if not (out/'state.json').exists():return missing()
    data=read(out)
    if data['status']=='running':data['elapsed_s']=round(time.time()-data.pop('started'),2)
    if data['status']=='queued':
        with pending.mutex:
            data['queue_position']=next((i for i,x in enumerate(pending.queue,1) if x[0]==out),1)
        data['estimate_s']=10*data['queue_position']
    return JsonResponse(data)
def load_catalog(root):
    from idol_compress.embedding import load
    import numpy as np

    items, vectors = [], []
    for entry in sorted(root.glob('*/info.json')):
        folder = entry.parent
        url = '/media/catalog/' + folder.name + '/'
        items.append(dict(id='demo:' + folder.name,
                          name=folder.name.split('-', 1)[-1].replace('-', ' '),
                          source='demo', thumbnail_url=url+'thumb.jpg',
                          model_url=url+'model.ply', camera_url=url+'model_camera.json'))
        vectors.append(load(folder/'model_embedding.json'))
    return items, np.stack(vectors) if vectors else None


catalog, vectors = load_catalog(DATA/'catalog')


@owned
def similar(request,id):
    from idol_compress.embedding import load
    out=jobs/id
    if not (out/'state.json').exists():return missing()
    if read(out)['status']!='done':return error('not_ready','작업이 완료되지 않았습니다.',409)
    try:limit=max(1,min(10,int(request.GET.get('limit',5))))
    except ValueError:return error('bad_request','잘못된 개수입니다.',400)
    if id.startswith('v_'):return JsonResponse(dict(job_id=id,items=[]))
    items = []
    if vectors is not None:
        scores = vectors @ load(out/'model_embedding.json')
        indices = sorted(range(len(catalog)), key=scores.__getitem__, reverse=True)[:limit]
        items = [dict(catalog[i], similarity=float(scores[i])) for i in indices]
    return JsonResponse(dict(job_id=id, items=items))

def media(request,group,id,file):
    if id.startswith('v_') and not video_enabled(request):return missing()
    with lock:
        p=DATA/group/id/file
        if group=='jobs' and (not policy.authorize(request,p.parent) or read(p.parent)['status']!='done'):
            return missing()
        if not p.is_file() or p.is_symlink() or p.resolve().parent!=(DATA/group).resolve()/id:return missing()
        response = FileResponse(p.open('rb'),as_attachment=p.suffix in ('.stl','.glb'))
        if p.suffix == '.sog':
            response['Link'] = f'</media/jobs/{id}/MODEL_USAGE_NOTICE.txt>; rel="license"'
        return response
def cleaner():
    while True:
        time.sleep(30)
        policy.sweep(jobs)
def worker():
    global state
    mode='fast'
    model=inference()
    state='ready'
    print('GPU ready',flush=True)
    while True:
        out,kind,wanted,arrival=pending.get()
        try:
            start=time.time()
            def stage(s):record(out,status='running',stage=s,started=start)
            if kind == 'video':
                import gc, torch
                if model:
                    model.close()
                    model=None
                gc.collect()
                torch.cuda.empty_cache()
                result=video.generate(out,stage)
                result.update(seconds=round(time.time()-start,2),wait_s=round(start-arrival,2))
                record(out,status='done',result=result)
                continue
            stage('find_object')
            if wanted!=mode or model is None:
                if model:model.close()
                model=None
                model=inference(wanted);mode=wanted
            meta=generate(model,out/'source.png',out,kind,stage)
            url='/media/jobs/'+out.name+'/'
            def file(name,**kwargs):return dict(url=url+name,bytes=(out/name).stat().st_size,**kwargs)
            m=meta['mesh']
            mesh=dict(faces=m['faces'],glb=file('model.glb',draco=False),stl=file('model.stl',size_mm=m['size'])) if m else None
            result=dict(model=file('model.ply',format='ply',gaussians=meta['gaussians']),camera=dict(url=url+'model_camera.json',reliable=False),
                        input_url=url+'model_input.png',thumbnail_url=url+'thumb.jpg',mesh=mesh,mode=mode,config=meta['config'],
                        seconds=round(time.time()-start,2),wait_s=round(start-arrival,2))
            record(out,status='done',result=result)
        except Exception as exc:
            traceback.print_exc()
            if kind == 'video':
                record(out,status='failed',error=dict(code='video_failed',message='영상의 3D 생성에 실패했습니다. 여러 각도에서 천천히 찍은 영상을 사용해 주세요.'))
                continue
            empty='no object' in str(exc).lower() or 'only a pixel' in str(exc)
            record(out,status='failed',error=dict(code='no_object' if empty else 'failed',message='물체가 크게 나온 사진을 골라 주세요.' if empty else '3D 생성에 실패했습니다.'))
        finally:
            for name in ('source.png','source.mp4','scene.ply'):
                (out/name).unlink(missing_ok=True)
            if kind=='video':
                import gc, torch
                gc.collect()
                torch.cuda.empty_cache()
            pending.task_done()
urlpatterns=community.routes(jobs)+[
    path('',lambda r:HttpResponseRedirect('/app/')),
    path('app/', app_page), path('app/index.html', app_page),
    re_path(r'^(?P<path>(?:app|vendor|viewer)/.+)$',serve,dict(document_root=ROOT/'frontend')),
    path('api/v1/health',never_cache(health)),path('api/v1/jobs/photo',upload),
    path('api/v1/jobs/video',upload,dict(is_video=True)),
    path('api/v1/jobs/<slug:id>',never_cache(status)),path('api/v1/jobs/<slug:id>/similar',similar),
    re_path(r'^media/(?P<group>jobs|catalog)/(?P<id>[a-z0-9_-]+)/(?P<file>MODEL_USAGE_NOTICE\.txt|model\.(?:ply|glb|stl|sog)|model_camera\.json|model_input\.png|thumb\.jpg)$',media)]
app=get_wsgi_application()
if __name__=='__main__':
    from waitress import serve as run
    for f in jobs.glob('*/state.json'):
        if not policy.valid(f.parent) or f.is_symlink():continue
        if read(f.parent)['status'] in ('running','queued'):
            record(f.parent,status='failed',error=dict(code='failed',message='서버가 재시작되었습니다.'))
        for name in ('source.png','source.mp4','scene.ply'):
            (f.parent/name).unlink(missing_ok=True)
    policy.sweep(jobs)
    threading.Thread(target=cleaner,daemon=True).start()
    threading.Thread(target=worker,daemon=True).start()
    run(app,host='127.0.0.1',port=8797,threads=4,max_request_body_size=201*1024**2)
