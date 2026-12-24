import httpx,json,time,os,subprocess
UA={"User-Agent":"tao/1.0.0 (+https://github.com/ruiribeiro04/tao)"}
c=httpx.Client(headers=UA,timeout=40); U="https://rs.animethemes.moe/graphql"
r=c.post(U,json={"query":'{ __type(name:"ThemeShuffleInput"){ inputFields{ name type{name kind ofType{name}} } } }'}).json(); print(r)
q='query($n:Int!){ themeShuffle(first:$n, input:{%s}){ id slug type song{title{romaji}} anime{ year title{romaji} } entries{ videos{nodes{ id audio{link size} }} } } }'
for inp in ("type:[OP], yearGte:1998","type:[OP]",""):
    d=c.post(U,json={"query":q%inp if inp else q.replace(", input:{%s}",""),"variables":{"n":90}}).json()
    if not d.get("errors"): break
    print(inp,str(d["errors"])[:200])
S=json.load(open("songs2.json")) if os.path.exists("songs2.json") else {}
FF="/goinfre/ruiferna/tao/.venv/lib/python3.14/site-packages/imageio_ffmpeg/binaries/ffmpeg-linux-x86_64-v9.0.2"
os.makedirs("wav2",exist_ok=True)
for t in d["data"]["themeShuffle"]:
    if t["type"]!="OP" or not t["song"] or len(S)>=70: continue
    v=[x for e in t["entries"] for x in e["videos"]["nodes"] if x["audio"]]
    if not v: continue
    i=f"r{v[0]['id']}"
    if i in S: continue
    try: a=c.get(v[0]["audio"]["link"],headers={**UA,"Range":"bytes=0-"})
    except Exception as e: print(e); continue
    if a.status_code not in(200,206): print(a.status_code,v[0]["audio"]["link"]); time.sleep(5); continue
    open("tmp/a.ogg","wb").write(a.content)
    p=subprocess.run([FF,"-v","error","-y","-i","tmp/a.ogg","-ac","1","-ar","24000",f"wav2/{i}.wav"],capture_output=True)
    if p.returncode==0: S[i]=(t["song"]["title"]["romaji"],t["anime"]["title"]["romaji"],t["anime"]["year"])
    json.dump(S,open("songs2.json","w"),ensure_ascii=False); time.sleep(1.2)
print(len(S))
