from pathlib import Path
import signal
import math, json, os, subprocess as sp, sys, tempfile
import numpy as np
from PIL import Image
from io import BytesIO

def stop_processing(*_):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise SystemExit(143)


root = Path(os.environ.get('AQUALENS_AGENT_DIR', Path.home() / 'Library/Application Support/AquaLens'))
here=Path(__file__).resolve().parent
def scan(file,duration,n):
    sheet=Image.new('RGB',(960,180*(n//3)))
    metrics=[]
    for i in range(n):
        t=duration*(i+.5)/n
        png=sp.check_output([root/'video/bin/ffmpeg','-nostdin','-v','error','-ss',str(t),'-i',file,'-frames:v','1','-vf','scale=320:180:force_original_aspect_ratio=decrease','-f','image2pipe','-vcodec','png','-'],timeout=18)
        if not png:
            metrics.append(None)
            continue
        im=Image.open(BytesIO(png)).convert('RGB')
        sheet.paste(im,((i%3)*320+(320-im.width)//2,(i//3)*180+(180-im.height)//2))
        r,g,b=np.asarray(im,dtype=float).transpose(2,0,1)
        metrics.append([round(float(x)) for x in [100*r.mean()/max(1,g.mean()),100*(r<5).mean(),*np.percentile(g,[5,50,95])/2.55,100*((b>g*1.12)&(g>50)&(r<g*.75)).mean()]])
    if not any(metrics): raise ValueError('Не удалось извлечь кадры')
    return sheet,metrics

def sample_count(duration, options):
    if not options:
        return 6
    step = options['hold'] if options['mode']=='photos' else options['clip']
    return max(6,min(24,3*math.ceil(duration / max(3, step*1.5))))


def analyze(file,duration,options=None):
    n=sample_count(duration,options)
    sheet,rows=scan(file,duration,n)
    prompt='Замеры кадров по порядку [R/G, доля потерянного красного, G05, G50, G95, оценка воды] в процентах — '+json.dumps(rows)
    if options:
        mode={'mixed':'видео со стоп-кадрами по выбору', 'video':'только видео', 'photos':'только стоп-кадры'}[options['mode']]
        prompt+=f""" Режим монтажа. В этой записи {n} проб за {duration:.2f} с в трёх столбцах.
Общая цель {options['seconds']} с на все записи. Режим — {mode}. План около {options['clip']} с. Стоп-кадр {options['hold']} с.
Выбери до {min(n,12)} разных моментов по содержанию. Предложи вступление и финал, если они есть. Для каждого укажи index, score, kind, role.
Пожелания автора к содержанию и настроению в виде строки JSON — """+json.dumps(options['prompt'],ensure_ascii=False)
    else:
        prompt+=' Обычная цветокоррекция. Верни только настройки цвета и reason.'
    skill=(here/'underwater-grade/SKILL.md').read_text()
    return ask(skill, prompt, [sheet], parse_grade)


def parse_grade(d):
    if d.get('profile') not in ('deep','medium','shallow'):
        return None
    bounds=dict(amount=(0,100),warmth=(-50,50),water=(-50,50),contrast=(0,90),detail=(0,60),exposure=(-40,40))
    if not all(type(d.get(k)) in (int,float) and lo<=d[k]<=hi for k,(lo,hi) in bounds.items()):
        return None
    return dict(picks=d.get('picks',[]),profile=d['profile'],reason=str(d.get('reason',''))[:180],**{k:d[k]/100 for k in bounds})


def ask(skill, prompt, sheets, parse, timeout=180):
    """Один локальный вызов. Исходники и имена файлов остаются у приложения."""
    with tempfile.TemporaryDirectory(prefix='aqualens-') as folder:
        images=[]
        for i, sheet in enumerate(sheets):
            image=Path(folder)/f'frames-{i}.jpg'
            sheet.save(image,quality=92)
            images.append('@'+str(image))
        cmd=[root/'llm/bin/python',root/'start.py','--print','--no-session','--no-tools','--no-extensions','--no-mcp','--no-context-files','--no-skills','--no-prompt-templates','--thinking','off','--system-prompt',skill,*images,prompt]
        proc=sp.Popen(cmd,stdin=sp.DEVNULL,stdout=sp.PIPE,stderr=sp.PIPE,text=True,start_new_session=True)
        try:
            out,err=proc.communicate(timeout=timeout)
        except (sp.TimeoutExpired, SystemExit, KeyboardInterrupt):
            # Останавливаем свой процесс запуска. Он сам освобождает только свой сервер.
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=65)
            raise
        if proc.returncode:
            raise RuntimeError("Локальный агент не смог завершить анализ")
        decoder=json.JSONDecoder()
        for idx in reversed(range(len(out))):
            if out[idx]=='{':
                try:
                    d=decoder.raw_decode(out[idx:])[0]
                except ValueError:
                    continue
                if isinstance(d, dict):
                    result=parse(d)
                    if result is not None:
                        return result
        raise ValueError("Не удалось прочитать ответ агента")


if __name__=='__main__':
    signal.signal(signal.SIGTERM, stop_processing)
    print(json.dumps(analyze(sys.argv[1],float(sys.argv[2])),ensure_ascii=False))
