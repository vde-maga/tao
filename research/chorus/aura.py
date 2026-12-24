from afeat import *; import sys, glob, os, json, pickle
STEP=0.25
def logit_feats(x):
    mel,ch,rms,fl=feats(x); mel,ch,rms,fl=pool(mel),pool(ch),pool(rms[:,None])[:,0],pool(fl[:,None])[:,0]
    T=len(x)/SR; n=len(rms)
    z=lambda a:(a-a.mean(0))/(a.std(0)+1e-3)
    hi=mel[:,15:].mean(1); lo=mel[:,:4].mean(1); mid=mel[:,6:14].mean(1)
    c=np.sqrt(ch); c=c/(np.linalg.norm(c,axis=1,keepdims=True)+1e-3)
    m=z(mel); r,f,h,l,md=map(z,(rms,fl,hi,lo,mid))
    def d(a,w):  # after minus before, at every step
        P=np.concatenate([np.zeros((1,)+a.shape[1:]),np.cumsum(a,0)]); t=np.arange(n)
        a0,b0=np.maximum(0,t-w),np.minimum(n,t+w); s=(slice(None),)+(None,)*(a.ndim-1)
        return (P[b0]-P[t])/np.maximum(1,b0-t)[s]-(P[t]-P[a0])/np.maximum(1,t-a0)[s]
    nov=lambda a,w:np.linalg.norm(d(a,w),axis=1)
    def fwd(a,w): P=np.r_[0,np.cumsum(a)]; t=np.arange(n); e=np.minimum(n,t+w); return (P[e]-P[t])/np.maximum(1,e-t)
    dip=np.array([-min(r[max(0,t-3):t+1]) for t in range(n)])
    t=np.arange(n)*STEP
    # section starts sit on local peaks of change
    pk=nov(m,8); peak=np.array([pk[i]-pk[max(0,i-8):i+9].mean() for i in range(n)])
    cols=dict(n2=nov(m,2)/4,n8=nov(m,8)/4,n32=nov(m,32)/4,c16=nov(c,16)*4,c40=nov(c,40)*4,r1=d(r,1),r4=d(r,4),r16=d(r,16),r48=d(r,48),h4=d(h,4),h32=d(h,32),l2=d(l,2),l16=d(l,16),f16=d(f,16),f48=d(f,48),md32=d(md,32),dip=dip,after=fwd(r,60),afterh=fwd(h,60),peak=peak,
      t1=(t-54)/10,t2=((t-54)/10)**2,e1=(T-t-34)/10,e2=((T-t-34)/10)**2)
    return np.stack(list(cols.values()),1),list(cols),T
def build():
    if os.path.exists("F.pkl"): F=pickle.load(open("F.pkl","rb"))
    else: F={}
    for f in glob.glob("wav/*.wav")+glob.glob("wav2/*.wav"):
        i=os.path.basename(f)[:-4]
        if i in F: continue
        x,_=sf.read(f,dtype="float32"); x=ss.resample_poly(x,1,2).astype("float32"); F[i]=logit_feats(x)
    pickle.dump(F,open("F.pkl","wb")); return F
if __name__=="__main__":
    import time; t=time.time(); F=build(); print(len(F),round(time.time()-t,1),"s")
