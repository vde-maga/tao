import json
S=json.load(open("songs.json")); L=json.load(open("sf.json"))
def drop(i):
    # first chorus of the last run of choruses: the one the song builds up to
    seg=L[i]; k=[n for n,s in enumerate(seg) if s["label"]=="chorus"]
    if not k: return None
    n=k[-1]
    while n-1 in k: n-=1
    return seg[n]["start"]
def drops(i):
    seg=L[i]; return [s["start"] for n,s in enumerate(seg) if s["label"]=="chorus" and (n==0 or seg[n-1]["label"]!="chorus")]
R={i:drop(i) for i in L}
if __name__=="__main__":
    import glob
    bad=0; tot=0
    for i in L:
        cur=json.load(open(f"/goinfre/ruiferna/tao/output/cache/media/{i}/highlight-2-15.json"))["start"]
        d=min((cur-x for x in drops(i)),key=abs); tot+=1
        ok=-6<=d<=2.0; bad+=not ok
        print(f"{S[i][0][:30]:30} chorus {R[i]:5.1f}  current {cur:5.1f}  diff {d:+5.1f} {'' if ok else '  <-- misses the drop'}")
    print("misses",bad,"of",tot)
