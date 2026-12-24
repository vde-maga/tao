import sys,os,json,glob,time
d=os.path.abspath("sf"); sys.path.append(d); os.environ["SONGFORMER_LOCAL_DIR"]=d
import torch; torch.set_num_threads(12)
from transformers import AutoModel
m=AutoModel.from_pretrained(d,trust_remote_code=True,low_cpu_mem_usage=False).eval()
S=json.load(open("songs.json")); out={}
for f in sorted(glob.glob("wav/*.wav")):
    i=os.path.basename(f)[:-4]; t=time.time()
    try:
        with torch.no_grad(): r=m(f)
        out[i]=r; print(i,(S.get(i) or ["?"])[0],[(round(x["start"],1),x["label"]) for x in r] if isinstance(r,list) else r,f"{time.time()-t:.0f}s",flush=True)
    except Exception as e: print(i,repr(e)[:300],flush=True)
    json.dump(out,open("sf.json","w"),default=str)
