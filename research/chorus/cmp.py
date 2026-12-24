from fit2 import *; import os,sys
sys.path.insert(0,"/goinfre/ruiferna/tao/src")
import soundfile as sf
from itertools import accumulate,pairwise
S={**json.load(open("songs.json")),**json.load(open("songs2.json"))}
def old(i,excerpt=15,FS=.25):
    p=f"wav/{i}.wav" if os.path.exists(f"wav/{i}.wav") else f"wav2/{i}.wav"; x,sr=sf.read(p,dtype="float32"); duration=len(x)/sr; k=int(sr*FS)
    lv=[float(np.sqrt((x[a:a+k]**2).mean())) for a in range(0,len(x),k)]; pk=max(lv); lv=[l/pk for l in lv]
    latest=duration-excerpt; width=round(excerpt/FS); first=round(min(8.0,latest/3)/FS); last=min(len(lv)-width,int(max(latest-3,latest/2)/FS))
    en=[0.0,*accumulate(lv)]; on=[0.0,0.0,*accumulate(max(0.0,b-a) for a,b in pairwise(lv))]; mid=duration*.45
    sc=lambda f:(en[f+width]-en[f]+2*(on[f+width]-on[f]))/width-.05*abs(f*FS-mid)/duration
    return max(range(first,last+1),key=sc)*FS
o={i:err(i,old(i)) for i in Y}; print("OLD ",rep(o))
allc=list(range(len(names))); e=cv(allc,.03); print("NEW ",rep(e))
print("excerpt opens with the drop (start 1.25 s before, drop heard in first 4 s): old",np.mean([-4<=v<=.3 for v in o.values()]).round(2),"new",np.mean([-3<=v<=1.25 for v in e.values()]).round(2))
for i,v in sorted(e.items(),key=lambda x:-abs(x[1])):
    if abs(v)>2: print(f"{v:+6.1f} {str(S[i][0])[:28]:28} ref {[round(y,1) for y in Y[i]]} T={F[i][2]:.0f}", [(round(s['start']),s['label'][:5]) for s in L[i]])
