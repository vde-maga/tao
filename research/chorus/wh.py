import json,os
from faster_whisper import WhisperModel
S=json.load(open("songs.json")); m=WhisperModel("large-v3-turbo",device="cpu",compute_type="int8",cpu_threads=8)
out={}
for i in ["10628","13317","2032","5664","2024","16581","17147","4744","3349","2610","7968","14961","6126","17581","18205","16032","5185","2764"]:
    seg,_=m.transcribe(f"wav/{i}.wav",language="en" if i=="14961" else "ja",word_timestamps=True,vad_filter=False,condition_on_previous_text=False,beam_size=5)
    r=[(round(s.words[0].start if s.words else s.start,1),s.text) for s in seg]; out[i]=r
    print(i,S[i][0],[x for x in r if x[0]>35],flush=True); json.dump(out,open("wh.json","w"),ensure_ascii=False)
