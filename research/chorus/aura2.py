from afeat import *; import glob,os,json,pickle
STEP=0.25
def boxsum(P,a,b,c,d): return P[b,d]-P[a,d]-P[b,c]+P[a,c]
def logit_feats(x):
    mel,ch,rms,fl=feats(x); mel,ch,rms,fl=pool(mel),pool(ch),pool(rms[:,None])[:,0],pool(fl[:,None])[:,0]
    T=len(x)/SR; n=len(rms); t=np.arange(n)
    # loudness relative to the loud parts of the song: robust to fades
    z=lambda a:(a-np.median(a,0))/(np.percentile(a,90,axis=0)-np.percentile(a,10,axis=0)+.15)
    m=np.clip(z(mel),-3,3); r=np.clip(z(rms),-3,2); f=np.clip(z(fl),-3,3)
    hi=m[:,15:].mean(1); lo=m[:,:4].mean(1); md=m[:,7:14].mean(1)
    c=np.sqrt(ch); c=c-c.mean(0); c/=np.linalg.norm(c,axis=1,keepdims=True)+1e-3
    def cs(a): return np.concatenate([np.zeros((1,)+a.shape[1:]),np.cumsum(a,0)])
    def mean(a,s,e):
        P=cs(a); s=np.clip(s,0,n); e=np.clip(e,0,n); k=np.maximum(1,e-s); return (P[e]-P[s])/(k[:,None] if a.ndim>1 else k)
    d=lambda a,w,v=None:mean(a,t,t+(v or w))-mean(a,t-w,t)
    nov=lambda a,w:np.linalg.norm(d(a,w),axis=1)/np.sqrt(a.shape[1])
    # similarity matrix of 2 s context vectors
    e=np.concatenate([mean(m,t-4,t+4),1.5*mean(c,t-4,t+4)],1); e=e-e.mean(0); e/=np.linalg.norm(e,axis=1,keepdims=True)+1e-3
    Smx=e@e.T; P=np.zeros((n+1,n+1)); P[1:,1:]=Smx.cumsum(0).cumsum(1)
    def blk(a,b,c_,d_):
        a,b,c_,d_=[np.clip(v,0,n) for v in(a,b,c_,d_)]; return boxsum(P,a,b,c_,d_)/np.maximum(1,(b-a)*(d_-c_))
    k=[]
    for w in (16,32,64): k.append(blk(t,t+w,t,t+w)+blk(t-w,t,t-w,t)-2*blk(t-w,t,t,t+w))
    endn=np.full(n,n-4)
    tail=blk(t,endn,t,endn)-blk(t-48,t,t,endn)          # everything after hangs together, and apart from before
    intro=blk(t,t+32,np.zeros(n,int)+8,np.zeros(n,int)+56) # intros quote the chorus
    pre=blk(t-40,t-8,t,t+32)
    # chroma-only recurrence, for repeats of the first half in the second
    rk=lambda a,w:np.array([a[i]-np.max(a[max(0,i-w):i+w+1]) for i in range(n)])
    n8=nov(m,8); J=d(r,2)+d(hi,2); 
    q=np.sort(r); rank=np.searchsorted(q,mean(r,t,t+48))/n; 
    dip=-np.array([r[max(0,i-4):i+1].min() for i in t]); 
    onset=np.array([f[max(0,i-1):i+2].max() for i in t])
    F=dict(n2=nov(m,2),n4=nov(m,4),n8=n8,n16=nov(m,16),n32=nov(m,32),c16=nov(c,16),c32=nov(c,32),
     r1=d(r,1),r2=d(r,2),r8=d(r,8),r32=d(r,32),h2=d(hi,2),h8=d(hi,8),h32=d(hi,32),l2=d(lo,2),l8=d(lo,8),l32=d(lo,32),m8=d(md,8),m32=d(md,32),f8=d(f,8),f32=d(f,32),
     k16=k[0],k32=k[1],k64=k[2],tail=tail,intro=intro,pre=pre,pk8=rk(n8,8),pkk=rk(k[1],12),pkJ=rk(J,6),dip=dip,onset=onset,after=mean(r,t,t+64),afterh=mean(hi,t,t+64),afterm=mean(md,t,t+64),rank=rank,before=mean(r,t-32,t),
     t1=(t*STEP-54)/10,t2=((t*STEP-54)/10)**2,e1=(T-t*STEP-34)/10,e2=((T-t*STEP-34)/10)**2,e3=np.maximum(0,(20-(T-t*STEP))/5))
    return np.nan_to_num(np.stack(list(F.values()),1)),list(F),T
if __name__=="__main__":
    F={}
    for f in glob.glob("wav/*.wav")+glob.glob("wav2/*.wav"):
        i=os.path.basename(f)[:-4]; x,_=sf.read(f,dtype="float32"); F[i]=logit_feats(ss.resample_poly(x,1,2).astype("float32"))
    pickle.dump(F,open("F2.pkl","wb")); print(len(F))
