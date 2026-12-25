from pathlib import Path
import json, os, subprocess as sp, sys, tempfile
import numpy as np
from PIL import Image
from io import BytesIO

root = Path(os.environ.get('AQUALENS_AGENT_DIR', Path.home() / 'Library/Application Support/AquaLens'))
here=Path(__file__).resolve().parent
def scan(file,duration,n):
    sheet=Image.new('RGB',(960,180*(n//3)))
    metrics=[]
    for i in range(n):
        t=duration*(i+.5)/n
        png=sp.check_output([root/'video/bin/ffmpeg','-nostdin','-v','error','-ss',str(t),'-i',file,'-frames:v','1','-vf','scale=320:180:force_original_aspect_ratio=decrease','-f','image2pipe','-vcodec','png','-'],timeout=18)
        if not png: continue
        im=Image.open(BytesIO(png)).convert('RGB')
        sheet.paste(im,((i%3)*320+(320-im.width)//2,(i//3)*180+(180-im.height)//2))
        r,g,b=np.asarray(im,dtype=float).transpose(2,0,1)
        metrics.append([round(float(x)) for x in [100*r.mean()/max(1,g.mean()),100*(r<5).mean(),*np.percentile(g,[5,50,95])/2.55,100*((b>g*1.12)&(g>50)&(r<g*.75)).mean()]])
    if not metrics: raise ValueError('Не удалось извлечь кадры')
    return sheet,metrics

def analyze(file,duration,montage=False):
    n=12 if montage and duration>22 else 6
    sheet,rows=scan(file,duration,n)
    prompt='Замеры кадров по порядку [R/G, доля потерянного красного, G05, G50, G95, оценка воды] в процентах — '+json.dumps(rows)
    if montage:
        prompt+=f' Режим монтажа. Всего {n} кадров за {duration:.1f} с. Добавь picks с index, score и kind. Три столбца, порядок слева направо и сверху вниз.'
    skill=(here/'underwater-grade/SKILL.md').read_text()
    with tempfile.TemporaryDirectory(prefix='aqualens-') as folder:
        image=Path(folder)/'frames.jpg'
        sheet.save(image,quality=92)
        cmd=[root/'llm/bin/python',root/'start.py','--print','--no-session','--no-tools','--no-extensions','--no-mcp','--no-context-files','--no-skills','--no-prompt-templates','--thinking','off','--system-prompt',skill,'@'+str(image),prompt]
        proc=sp.Popen(cmd,stdin=sp.DEVNULL,stdout=sp.PIPE,stderr=sp.PIPE,text=True,start_new_session=True)
        try:
            out,err=proc.communicate(timeout=180)
        except sp.TimeoutExpired:
            import signal
            os.killpg(proc.pid,signal.SIGTERM)
            proc.wait(timeout=38)
            raise
        for idx in reversed(range(len(out))):
            if out[idx]=='{':
                try: d=json.JSONDecoder().raw_decode(out[idx:])[0]
                except ValueError: continue
                if d.get('profile') not in ('deep','medium','shallow'):continue
                bounds=dict(amount=(0,100),warmth=(-50,50),water=(-50,50),contrast=(0,90),detail=(0,60),exposure=(-40,40))
                if not all(type(d.get(k)) in (int,float) and lo<=d[k]<=hi for k,(lo,hi) in bounds.items()):continue
                return dict(picks=d.get('picks',[]),profile=d['profile'],reason=str(d.get('reason',''))[:180],**{k:d[k]/100 for k in bounds})
        raise ValueError((err+out)[-650:])
if __name__=='__main__':
    print(json.dumps(analyze(sys.argv[1],float(sys.argv[2])),ensure_ascii=False))
