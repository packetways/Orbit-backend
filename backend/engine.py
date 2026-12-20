import os, sys, json, time, traceback
from pathlib import Path
BASE=Path(__file__).resolve().parents[1]
ROOT=Path(os.environ.get('ORBIT_ROOT',BASE.parent/'Orbit')).resolve()
DATA=BASE/'.cache'/'django'
DATA.mkdir(parents=True,exist_ok=True)
ASSETS=Path(os.environ.get('ORBIT_ASSETS',BASE/'assets'))
sys.path[:0]=[str(p) for p in (BASE/'.cache/web', ROOT/'src', ROOT/'third_party/idol-sdk', ASSETS/'idol-deps')]
os.chdir(ROOT)
from PIL import Image
def inference(mode='fast'):
    import yaml
    from idol_compress.lite import IdolLite
    key='distill2_k10_g131072' if mode=='fast' else 'int8_steps20_g131072'
    weights=ASSETS/'idol-weights'
    cfg=dict(extends=str(ROOT/'configs'/(key+'.yaml')),weights=str(weights),
             encoders=dict(dinov3=str(weights/'dinov3-teacher'),flux2_vae=str(weights/'flux2')),
             runtime=dict(optimize=False))
    if mode=='fast':
        cfg['compress']=[dict(method='distilled',checkpoint=str(ASSETS/'idol-fewstep-review/k10/student.safetensors'))]
    elif sys.platform=='win32':
        import sysconfig
        from types import SimpleNamespace
        from triton.runtime import build

        # The embedded Python uses the matching CPython 3.13 headers and import library from Anaconda.
        python_dev = Path(os.environ["USERPROFILE"]) / "anaconda3"
        if not (python_dev / "include" / "Python.h").is_file() or not (python_dev / "libs" / "python313.lib").is_file():
            raise FileNotFoundError("INT8 requires the local CPython 3.13 headers and import library")
        os.environ.setdefault("CC", str(ASSETS / "idol-deps" / "triton" / "runtime" / "tcc" / "tcc.exe"))
        build.find_python = lambda: [str(python_dev / "libs")]
        build.sysconfig = SimpleNamespace(
            get_paths=lambda *a, **kw: {**sysconfig.get_paths(*a, **kw), "include": str(python_dev / "include")},
            get_config_var=sysconfig.get_config_var,
            get_python_version=sysconfig.get_python_version,
            get_default_scheme=sysconfig.get_default_scheme,
        )

    file=DATA/(mode+'.yaml')
    file.write_text(yaml.safe_dump(cfg),encoding='utf8')
    return IdolLite(str(file))

def generate(model,src,out,kind='real',stage=lambda s:None):
    import importlib.util
    from idol_compress.render import load_ply
    from idol_compress.mesh import write_glb,write_stl
    from scipy.ndimage import gaussian_filter
    from scipy.spatial import cKDTree
    from skimage.measure import marching_cubes
    import fast_simplification as fs
    import numpy as np
    out.mkdir(exist_ok=True,parents=True)
    stage('generate')
    res=model.generate(str(src),str(out),name='model',mode=kind,fit_camera=False)
    stage('saving')
    with Image.open(out/'model_input.png') as im:
        im.thumbnail((320,320));im.convert('RGB').save(out/'thumb.jpg',quality=90)
    splat=load_ply(str(out/'model.ply'),device='cpu')
    mesh=None
    try:
        xyz=splat.means.numpy()
        occ=np.histogramdd(xyz,bins=128,range=[(-.55,.55)]*3,weights=splat.opacities.numpy())[0]
        density=gaussian_filter(occ,1.2)
        v,f,*_=marching_cubes(density,min(.09,density.max()*.2),gradient_direction='ascent')
        v=(v+.5)*1.1/128-.55
        if len(f)>20000:v,f=fs.simplify(v,f,target_count=20000)
        colors=splat.colors.numpy()[cKDTree(xyz).query(v)[1]]
        write_glb(str(out/'model.glb'),v,f,(colors*255).astype('uint8'))
        stats=write_stl(str(out/'model.stl'),v,f)
        mesh=dict(faces=len(f),size=stats['size_mm'])
    except Exception:traceback.print_exc()
    meta=dict(mesh=mesh,config=model.config.name,gaussians=len(splat))
    (out/'info.json').write_text(json.dumps(meta))
    return meta

if __name__=='__main__':
    model=inference()
    for name in ['nb-armchair','fig-alien','fur-egg-chair','food-strawberry','nb-boombox','obj-perfume']:
        src=ROOT/'third_party/idol-sdk/demo/examples'/(name+'.webp')
        out=DATA/'catalog'/name
        if src.exists() and not (out/'info.json').exists():print(name,generate(model,src,out,'synthetic'),flush=True)
