import ctypes as C, torch
from pathlib import Path

src = r"""
extern "C" __global__ void splat(float *p,int *idx,int *start,float *out,float *grad,float *dp,int W,int back){
 int tile=blockIdx.x,x=tile%(W/16)*16+threadIdx.x%16,y=tile/(W/16)*16+threadIdx.x/16;
 int pix=(y*W+x)*4;
 float T=1,r=0,g=0,b=0;
 for(int j=start[tile];j<start[tile+1] && T>.001f;j++){
 int i=idx[j]*7;float *q=p+i;
 float dx=x-q[0],dy=y-q[1],inv=1.f/(q[2]*q[2]),d=(dx*dx+dy*dy)*inv;
 if(d>12.f)continue;
 float e=__expf(-.5f*d),a=e*q[3],w=T*a;
 r+=w*q[4];g+=w*q[5];b+=w*q[6];
 if(back){
 float da=grad[pix+3]*(1-out[pix+3])/(1-a);
 float acc[3]={r,g,b};
 for(int k=0;k<3;k++){
 float h=grad[pix+k];da+=h*(T*q[4+k]-(out[pix+k]-acc[k])/(1-a));
 atomicAdd(dp+i+4+k,h*w);}
 atomicAdd(dp+i,da*a*dx*inv);atomicAdd(dp+i+1,da*a*dy*inv);
 atomicAdd(dp+i+2,da*a*d/q[2]);atomicAdd(dp+i+3,da*e);}
 T*=1-a;}
 if(!back){out[pix]=r;out[pix+1]=g;out[pix+2]=b;out[pix+3]=1-T;}
}
"""
torch.zeros(1, device="cuda")
cu = C.WinDLL("nvcuda.dll")
nv = C.WinDLL(str(Path(torch.__file__).parent / "lib/nvrtc64_120_0.dll"))
ptr = C.c_void_p
pr = ptr()
assert nv.nvrtcCreateProgram(C.byref(pr), src.encode(), b"s.cu", 0, None, None) == 0
opt = (C.c_char_p * 1)(b"--gpu-architecture=compute_120")
if nv.nvrtcCompileProgram(pr, 1, opt):
    log = C.create_string_buffer(10000)
    nv.nvrtcGetProgramLog(pr, log)
    raise RuntimeError(log.value)
n = C.c_size_t()
nv.nvrtcGetPTXSize(pr, C.byref(n))
ptx = C.create_string_buffer(n.value)
nv.nvrtcGetPTX(pr, ptx)
mod = ptr()
fn = ptr()
ret = cu.cuModuleLoadData(C.byref(mod), ptx)
assert ret == 0, ret
assert cu.cuModuleGetFunction(C.byref(fn), mod, b"splat") == 0


def launch(p, idx, start, out, grad, dp, back):
    args = [ptr(x.data_ptr()) for x in (p, idx, start, out, grad, dp)] + [
        C.c_int(out.shape[1]),
        C.c_int(back),
    ]
    params = (ptr * 8)(*[C.addressof(x) for x in args])
    assert (
        cu.cuLaunchKernel(
            fn,
            start.numel() - 1,
            1,
            1,
            256,
            1,
            1,
            0,
            ptr(torch.cuda.current_stream().cuda_stream),
            params,
            None,
        )
        == 0
    )


off = torch.cartesian_prod(*[torch.arange(-1, 2, device="cuda", dtype=torch.int32)] * 2)


class Render(torch.autograd.Function):
    @staticmethod
    def forward(ctx, p, z, H, W):
        assert H % 16 == W % 16 == 0 and p.is_contiguous() and p.dtype == torch.float32
        xy = (p[:, :2] / 16).floor().int()[:, None, :] + off
        x, y = xy.unbind(-1)
        tile = y * (W // 16) + x
        near = ((xy * 16 + 7.5 - p[:, None, :2]).abs() <= 7.5 + 3.47 * p[:, None, 2:3]).all(-1)
        N = H * W // 256
        tile.masked_fill_(
            ~(near & (x >= 0) & (x < W // 16) & (y >= 0) & (y < H // 16) & (z[:, None] > 0)), N
        )
        order = z.argsort()
        keys, ids = tile[order].flatten().sort(stable=True)
        idx = order[ids // 9].int()
        start = torch.searchsorted(
            keys, torch.arange(N + 1, device="cuda", dtype=torch.int32), out_int32=True
        )
        out = p.new_empty(H, W, 4)
        launch(p, idx, start, out, out, out, 0)
        ctx.save_for_backward(p, idx, start, out)
        return out

    @staticmethod
    def backward(ctx, grad):
        p, idx, start, out = ctx.saved_tensors
        dp = torch.zeros_like(p)
        launch(p, idx, start, out, grad.contiguous(), dp, 1)
        return dp, None, None, None
