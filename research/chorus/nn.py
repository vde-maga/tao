import numpy as np,json,glob,os,torch,torch.nn as nn,sys,time
from afeat import *
torch.set_num_threads(5); HOP=.25
def inputs(x):
    mel,ch,rms,fl=feats(x); mel,ch,rms,fl=pool(mel),pool(ch),pool(rms[:,None]),pool(fl[:,None])
    mel=(mel-mel.mean(0))/(mel.std(0)+.15); ch=np.sqrt(ch); ch=(ch-ch.mean(0))/.1; z=lambda a:(a-a.mean(0))/(a.std(0)+.05)
    return np.clip(np.concatenate([mel,ch,z(rms),z(fl)],1),-4,4).astype("float32")
L={**json.load(open("sf.json")),**json.load(open("sf2.json"))}
D={}
for i,seg in L.items():
    p=f"wav/{i}.wav" if os.path.exists(f"wav/{i}.wav") else f"wav2/{i}.wav"; x,_=sf.read(p,dtype="float32"); T=len(x)/24000
    r=[s["start"] for n,s in enumerate(seg) if s["label"]=="chorus" and (n==0 or seg[n-1]["label"]!="chorus")]
    if not r or not 70<T<115: continue
    X=inputs(ss.resample_poly(x,1,2).astype("float32")); n=len(X); t=np.arange(n)*HOP
    cho=np.zeros(n,"float32")
    for s in seg:
        if s["label"]=="chorus": cho[(t>=s["start"])&(t<s["end"])]=1
    y=r[-1] if r[-1]<T-14 else r[0]; D[i]=(X,cho,y,T,r)
class Net(nn.Module):
    def __init__(s,d=38,h=32):
        super().__init__(); s.i=nn.Conv1d(d+3,h,5,padding=2); s.b=nn.ModuleList([nn.Conv1d(h,h,3,padding=k,dilation=k) for k in(1,2,4,8,16,32)]); s.o=nn.Conv1d(h,2,1); s.dr=nn.Dropout(.25)
    def forward(s,x):
        x=torch.relu(s.i(x))
        for c in s.b: x=x+s.dr(torch.relu(c(x)))
        return s.o(x)
def pos(n): t=np.arange(n)*HOP; T=n*HOP; return np.stack([(t-54)/20,(T-t-34)/20,((t-54)/20)**2-.5]).astype("float32")
def batch(ids,rng,aug=True):
    xs=[];cs=[];ps=[]
    for i in ids:
        X,c,y,T,_=D[i]; X=X.copy(); n=len(X)
        P=pos(n)
        if aug:
            k=rng.randint(-5,7); X[:,24:36]=np.roll(X[:,24:36],k,1); X[:,:24]+=rng.randn(24)*.25; X+=rng.randn(*X.shape)*.25
            a=rng.randint(0,20); X[:, rng.randint(0,24):][:, :rng.randint(0,5)]=0; P+=rng.randn(3,1)*.1
        t=np.arange(n)*HOP; p=np.exp(-.5*((t-y)/.4)**2); xs.append(np.concatenate([X.T,P])); cs.append(c); ps.append(p/p.sum())
    N=max(x.shape[1] for x in xs); pad=lambda a:np.pad(a,[(0,0)]*(a.ndim-1)+[(0,N-a.shape[-1])]); m=np.stack([pad(np.ones(len(c),"float32")) for c in cs])
    return map(torch.tensor,(np.stack([pad(x) for x in xs]).astype("float32"),np.stack([pad(c) for c in cs]).astype("float32"),np.stack([pad(p) for p in ps]).astype("float32"),m))
def train(ids,seed,ep=140):
    torch.manual_seed(seed); rng=np.random.RandomState(seed); m=Net(); o=torch.optim.AdamW(m.parameters(),3e-3,weight_decay=.03); sch=torch.optim.lr_scheduler.OneCycleLR(o,6e-3,total_steps=ep*max(1,len(ids)//12))
    for e in range(ep):
        ids=list(rng.permutation(ids))
        for b in range(len(ids)//12):
            x,c,p,k=batch(ids[b*12:b*12+12],rng); r=m(x); s=r[:,0].masked_fill(k==0,-1e4); l=-(p*torch.log_softmax(s,1)).sum(1).mean()+ (nn.functional.binary_cross_entropy_with_logits(r[:,1],c,reduction="none")*k).sum()/k.sum()
            o.zero_grad(); l.backward(); nn.utils.clip_grad_norm_(m.parameters(),1); o.step(); sch.step()
    return m.eval()
def scores(ms,i):
    X,c,y,T,r=D[i]; x=torch.tensor(np.concatenate([X.T,pos(len(X))])[None].astype("float32"))
    with torch.no_grad(): return sum(torch.log_softmax(m(x)[0,0],0) for m in ms).numpy()/len(ms), sum(torch.sigmoid(m(x)[0,1]) for m in ms).numpy()/len(ms)
def pick(ms,i):
    s,c=scores(ms,i); n=len(s); t=np.arange(n)*HOP; s=s.copy(); s[(t<12)|(t>D[i][3]-14)]=-1e9; return s.argmax()*HOP
def err(i,t): return min((t-y for y in D[i][4]),key=abs)
def rep(e): a=np.abs(np.array(list(e.values()))); return f"n={len(a)} <=1s {np.mean(a<=1):.2f} <=2s {np.mean(a<=2):.2f} <=4s {np.mean(a<=4):.2f} median {np.median(a):.2f} opens {np.mean([-3<=v<=1.25 for v in e.values()]):.2f}"
if __name__=="__main__":
    ids=sorted(D); np.random.RandomState(0).shuffle(ids); e={}; t0=time.time(); print("songs",len(ids),"params",sum(p.numel() for p in Net().parameters()),flush=True)
    for f in range(6):
        te=ids[f::6]; ms=[train([i for i in ids if i not in te],s) for s in range(3)]
        for i in te: e[i]=err(i,pick(ms,i))
        print(f,rep(e),round(time.time()-t0),flush=True)
    json.dump(e,open("nn_err.json","w"))
