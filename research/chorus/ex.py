from feat import *; from ref import R,S,drops,L
import itertools
D={}
for i in R:
    x=load(i); mel,ch,rms,fl=feats(x); D[i]=dict(mel=pool(mel),ch=pool(ch),rms=pool(rms[:,None])[:,0],fl=pool(fl[:,None])[:,0],T=len(x)/SR)
def z(a): return (a-a.mean(0))/(a.std(0)+1e-6)
def side(a,t,w,g=0):  # mean after - mean before
    n=len(a); b=a[max(0,t-w):max(1,t)]; f=a[t+g:t+g+w]
    return f.mean(0)-b.mean(0) if len(f) and len(b) else 0*a[0]
def F(d):
    mel,rms,fl=z(d["mel"]),z(d["rms"]),z(d["fl"]); hi=z(d["mel"][:,14:].mean(1)); lo=z(d["mel"][:,:5].mean(1)); n=len(rms); c=np.sqrt(d["ch"]); c=c/np.linalg.norm(c,axis=1,keepdims=True)
    out=np.zeros((n,8))
    for t in range(n):
        out[t]=[np.linalg.norm(side(mel,t,32))/4, side(rms,t,32), side(fl,t,32), side(hi,t,32), np.linalg.norm(side(c,t,32))*4, side(rms,t,4), -min(rms[max(0,t-4):t+1]) if t else 0, rms[t:t+48].mean()]
    return out
X={i:F(D[i]) for i in D}
names="novelty dRMS dFlux dHigh dChroma jump dip loudAfter".split()
import pickle; pickle.dump((D,X),open("X.pkl","wb"))
def score(fn,tol=(1.5,3)):
    e=[]
    for i in X:
        t=fn(i); e.append(min((t-x for x in drops(i)),key=abs))
    e=np.array(e); return [round(float((np.abs(e)<=k).mean()),2) for k in tol],round(float(np.median(np.abs(e))),1),e
print("constant 54s",score(lambda i:54.0)[:2]); print("constant T-35.5",score(lambda i:D[i]["T"]-35.5)[:2])
G=lambda t,m,s:-0.5*((t-m)/s)**2
for k,nm in enumerate(names):
    print(nm,score(lambda i:0.25*max(range(40,len(X[i])-60),key=lambda t:z(X[i])[t,k]+G(t*.25,54,10)))[:2])
