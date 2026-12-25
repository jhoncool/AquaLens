import sys, json, tempfile, subprocess as sp
from pathlib import Path
from analyze import analyze, root, here

def report(text):
    print(text,flush=True)

def select(inputs,mixed,photos=False):
    candidates=[]
    for order,item in enumerate(inputs):
        file,duration=item['path'],item['duration']
        report(f'Pi анализирует видео {order+1} из {len(inputs)}')
        advice=analyze(file,duration,True)
        n=12 if duration>22 else 6
        picks=advice.pop('picks',[])
        if not isinstance(picks,list): picks=[]
        seen=set()
        for pick in picks:
            if not isinstance(pick,dict): continue
            i=pick.get('index')
            score=pick.get('score')
            if type(i)!=int or i in seen or not 1<=i<=n or type(score)!=int or not 1<=score<=100:continue
            seen.add(i)
            t=(i-.5)*duration/n
            candidates.append((score,order,t,mixed and pick.get('kind')=='photo',advice))
        if not seen: raise ValueError('Pi не выбрал фрагмент')
    chosen=[]
    remaining=30
    # Сначала берём лучший момент из каждого источника, затем добавляем остальные.
    for first in [True,False]:
        for score,order,t,photo,grade in sorted(candidates,key=lambda x:-x[0]):
            if remaining<2:break
            used=[c for c in chosen if c[0]==order]
            if first != (not used):continue
            if photos:photo=True
            elif not chosen and len(candidates)==1:photo=False
            if photo and not photos and sum(c[4] for c in chosen)>=3:photo=False
            duration=inputs[order]['duration']
            length=min(remaining,2 if photo else min(duration,5))
            start=t if photo else min(max(0,t-length/2),duration-length)
            end=start+(.1 if photo else length)
            if any(start<c[2]+.3 and end>c[1]-.3 for c in used):continue
            chosen.append((order,start,end,length,photo,grade))
            remaining-=length
    if not chosen: raise ValueError('Нет подходящих фрагментов')
    if not photos and all(c[4] for c in chosen):
        order,t,_,length,_,grade=chosen[0]
        length=min(inputs[order]['duration'],length)
        start=max(0,t-length/2)
        start=min(start,inputs[order]['duration']-length)
        chosen[0]=(order,start,start+length,length,False,grade)
    return sorted(chosen,key=lambda c:c[:2])

def render(inputs,chosen,out,trim):
    ff=[root/'video/bin/ffmpeg','-v','error','-nostdin','-n']
    with tempfile.TemporaryDirectory(prefix='aquacut-') as folder:
        base=Path(folder)
        parts=[]
        for k,(order,start,end,length,photo,grade) in enumerate(chosen):
            item=inputs[order]
            report(f'Монтаж {k+1} из {len(chosen)} · '+('стоп-кадр' if photo else 'видео'))
            src=base/f'cut{k}.mp4'
            sp.run([trim,item['path'],src,str(start),str(end-start),json.dumps(grade)],check=True,timeout=240)
            vf='scale=1920:1080:force_original_aspect_ratio=decrease:force_divisible_by=2,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1'
            if photo:vf+=',trim=end_frame=1,setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration=2'
            vf+=',fps=30,format=yuv420p'
            audio='0:a:0' if item['audio'] and not photo else '1:a:0'
            part=base/f'p{k}.mp4'
            sp.run(ff+['-i',src,'-f','lavfi','-i','anullsrc=r=48000:cl=stereo','-map','0:v:0','-map',audio,
                       '-vf',vf,'-af',f'aresample=48000,apad,afade=t=in:d=0.04,afade=t=out:st={max(0,length-.08)}:d=0.08',
                       '-t',str(length),'-c:v','libx264','-crf','17','-preset','veryfast','-c:a','aac','-ar','48000','-ac','2',part],check=True,timeout=180)
            parts.append('file '+part.name)
        listing=base/'list.txt'
        listing.write_text('\n'.join(parts)+'\n')
        sp.run(ff+['-f','concat','-safe','1','-i',listing,'-c:v','copy','-c:a','aac','-t','30','-movflags','+faststart',out],check=True,timeout=120)

if __name__=='__main__':
    items=json.loads(sys.argv[1])
    render(items,select(items,sys.argv[2]=="mixed",sys.argv[2]=="photos"),sys.argv[3],sys.argv[4])
