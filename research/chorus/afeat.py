import numpy as np, soundfile as sf, scipy.signal as ss, json
SR=12000; N=1024; H=512; FPS=SR/H
def load(i):
    x,sr=sf.read(f"wav/{i}.wav",dtype="float32"); return x[::2] if False else ss.resample_poly(x,1,2).astype("float32")
def spec(x):
    w=np.hanning(N).astype("float32"); n=1+(len(x)-N)//H
    f=np.lib.stride_tricks.sliding_window_view(x,N)[::H][:n]*w
    return np.abs(np.fft.rfft(f,axis=1)).astype("float32")
fr=np.fft.rfftfreq(N,1/SR)
def bank(m=24):
    mel=lambda f:2595*np.log10(1+f/700); e=700*(10**(np.linspace(mel(60),mel(5900),m+2)/2595)-1)
    return np.maximum(0,np.minimum((fr[None]-e[:-2,None])/(e[1:-1]-e[:-2])[:,None],(e[2:,None]-fr[None])/(e[2:]-e[1:-1])[:,None])).astype("float32")
B=bank()
def chroma_map():
    M=np.zeros((12,len(fr)),"float32")
    for k,f in enumerate(fr):
        if 100<f<2500: M[int(round(12*np.log2(f/440)))%12,k]=1
    return M
C=chroma_map()
def feats(x):
    S=spec(x); mel=np.log(1e-3+S@B.T); ch=(S**1)@C.T; ch/=ch.sum(1,keepdims=True)+1e-6
    rms=np.log(1e-3+np.sqrt((S**2).mean(1))); fl=np.maximum(0,np.diff(mel,axis=0,prepend=mel[:1])).mean(1)
    return mel,ch,rms,fl
def pool(a,step=0.25):
    k=np.arange(0,len(a)/FPS,step); idx=(k*FPS).astype(int); idx=np.append(idx,len(a))
    return np.stack([a[p:q].mean(0) if q>p else a[min(p,len(a)-1)] for p,q in zip(idx[:-1],idx[1:])])
