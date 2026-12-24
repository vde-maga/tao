import nn as N, fit2 as F, numpy as np, json, pickle, torch
Y=[i for i in N.D if i in F.Y]; ids=sorted(Y); np.random.RandomState(1).shuffle(ids); allc=list(range(len(F.names)))
P={}
for f in range(6):
    te=ids[f::6]; tr=[i for i in ids if i not in te]; m=F.fit(tr,allc,.03); ms=[N.train(tr,s) for s in range(3)]
    for i in te:
        a=F.pred(i,m,allc); s,c=N.scores(ms,i); n=min(len(a),len(s)); a=a[:n]-a[:n].max(); a=a-np.log(np.exp(a).sum()); P[i]=(a,s[:n],c[:n])
    print(f,flush=True)
pickle.dump(P,open("P.pkl","wb"))
def go(w,k,smooth=0):
    e={}
    for i,(a,s,c) in P.items():
        n=len(a); t=np.arange(n)*.25; C=np.r_[0,np.cumsum(c)]; ix=np.arange(n); aft=(C[np.minimum(n,ix+48)]-C[ix])/48; bef=(C[ix]-C[np.maximum(0,ix-32)])/32
        q=w*a+(1-w)*s+k*(aft-bef); q=np.where((t<12)|(t>N.D[i][3]-14),-1e9,q); e[i]=N.err(i,q.argmax()*.25)
    return e
for w in (0,.3,.5,.7,1):
    for k in (0,2,4): print(w,k,N.rep(go(w,k)))
