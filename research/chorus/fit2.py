import numpy as np, json, pickle, sys
from scipy.optimize import minimize
F=pickle.load(open("F2.pkl","rb")); L=json.load(open("sf.json"))
try: L={**L,**json.load(open("sf2.json"))}
except Exception: pass
STEP=.25
def runs(seg): # starts of chorus runs
    return [s["start"] for n,s in enumerate(seg) if s["label"]=="chorus" and (n==0 or seg[n-1]["label"]!="chorus")]
Y={i:runs(L[i]) for i in L if i in F}; Y={i:y for i,y in Y.items() if y and 70<F[i][2]<115}
names=next(iter(F.values()))[1]
def grid(i): n=len(F[i][0]); t=np.arange(n)*STEP; return (t>=12)&(t<=F[i][2]-14)
def target(i):
    t=np.arange(len(F[i][0]))*STEP; y=Y[i][-1] if Y[i][-1]<F[i][2]-14 else Y[i][0]
    w=np.exp(-.5*((t-y)/.5)**2)*grid(i); return w/max(w.sum(),1e-9)
def fit(ids,cols,lam):
    X=np.concatenate([F[i][0][:,cols][grid(i)] for i in ids]); mu,sd=X.mean(0),X.std(0)+1e-6
    A=[((F[i][0][:,cols][grid(i)]-mu)/sd,target(i)[grid(i)]) for i in ids]
    def f(w):
        L=lam*len(ids)*w@w; g=2*lam*len(ids)*w
        for x,p in A:
            s=x@w; s-=s.max(); q=np.exp(s); Z=q.sum(); q/=Z; L-=p@(s-np.log(Z)); g-=x.T@(p-q)
        return L,g
    w=minimize(f,np.zeros(len(cols)),jac=True,method="L-BFGS-B").x; return w,mu,sd
def pred(i,m,cols):
    w,mu,sd=m; s=((F[i][0][:,cols]-mu)/sd)@w; s[~grid(i)]=-1e9; return s
def err(i,t): return min((t-y for y in Y[i]),key=abs)
def cv(cols,lam,k=10,seed=0):
    ids=sorted(Y); np.random.RandomState(seed).shuffle(ids); e={}
    for f in range(k):
        te=ids[f::k]; m=fit([i for i in ids if i not in te],cols,lam)
        for i in te: e[i]=err(i,pred(i,m,cols).argmax()*STEP)
    return e
def rep(e): a=np.abs(np.array(list(e.values()))); return f"n={len(a)} <=1s {np.mean(a<=1):.2f} <=2s {np.mean(a<=2):.2f} <=4s {np.mean(a<=4):.2f} median {np.median(a):.2f}"
if __name__=="__main__":
    allc=list(range(len(names))); ix=lambda *n:[names.index(x) for x in n]
    print("usable",len(Y)); 
    for lam in (.003,.01,.03,.1): print("all",lam,rep(cv(allc,lam)))
    print("prior only",rep(cv(ix("t1","t2","e1","e2"),.01)))
    print("no prior",rep(cv([c for c in allc if names[c] not in("t1","t2","e1","e2")],.01)))
    w,mu,sd=fit(sorted(Y),allc,.01); print(sorted(zip(names,w.round(2)),key=lambda x:-abs(x[1])))
