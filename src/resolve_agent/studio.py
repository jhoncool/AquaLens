"""One strict Resolve finish for both cuts and frame-preserving recordings."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess as sp
import tempfile

from reel import report
from . import critic, depth, finish, layers, media, recording, recovery, review, water as water_profile
from . import report as page

DEFAULT_DETAIL = dict(fish=.80,distant=.45,fins=.65,spots=.75,body=.50,bars=.55,water=0.)
ERRORS = (OSError,ValueError,TypeError,KeyError,IndexError,RuntimeError,sp.SubprocessError)


def custom(grade):
    mix = grade.get('detailMix') or {}
    return (grade.get('amount')==0 or grade.get('colorLocked') or bool(grade.get('colonies')) or bool(mix.get('tints'))
            or any(mix.get(key,value)!=value for key,value in DEFAULT_DETAIL.items()))


def decorate(folder,job,settings,options,grades):
    """Keep the user's base and all tracking geometry upstream of the shared finish."""
    job['studio'] = True
    job.setdefault('size',[1920,1080])
    clock = None
    if job.get('whole'):
        clock = recording.timestamps(json.loads((folder/'source-clock.json').read_text()))
    tuning = settings.get('tuning',{})
    strength = tuning.get('amount',1.)
    for i,(row,grade) in enumerate(zip(job['clips'],grades,strict=True)):
        points = None
        if clock is not None:
            offset = row['firstFrame']
            points = clock[offset:offset+row['frames']]
        row['control'],row['controlTimes'] = critic.window(row['frames'],row['anchor'],points)
        if points is None:
            row['controlTimes'] = [round(row['start']+t,6) for t in row['controlTimes']]
        row['layers'] = bool(settings.get('zones',True))
        row['keepBase'] = bool(row.get('keepBase') or custom(grade) or not row['layers']
                               or not options.get('compare',True) or not settings.get('adaptive',True))
        if row['keepBase']:
            row['lockNote'] = 'Сохранены выбранные настройки цвета и деталей.'
            continue
        reef = grade.get('reefPower',settings.get('reefPower',tuning.get('reef',.4)))
        fauna = grade.get('faunaPower',settings.get('subjectPower',tuning.get('fauna',.85)))
        habitat = row.get('habitat') or (grade.get('zones') or {}).get('habitat')
        def measure(layer):
            path = Path(f'{layers.stem(folder,job,i)}-{layer}.mov')
            return media.calibration(path,lambda rgb:water_profile.profile(rgb,habitat),frames=row['samples'])
        row['profile'] = water_profile.combine(measure('raw'),measure('base'))
        if habitat=='wreck':
            reef = 0.
        softness = .52 if grade.get('reefLook')=='reefSoft' else 1.
        subject = row.get('hint') or {}
        if subject.get('prompt')=='scuba diver':
            fauna = 0.
        row['limits'] = [round(max(0,min(1,k*strength*softness)),4)
                         for k in (.72,reef,fauna,.7,.7)]

    layers.prepare(folder,job,options.get('sam',True),options.get('library'))
    for row in job['clips']:
        if row.get('keepBase'):
            continue
        water,reef,hero,*_ = row['limits']
        # If SAM was inconclusive, do not invent a foreground from a loose box.
        if not row.get('subject'):
            row['limits'][2] = hero = 0.
        preset = row['profile']
        row['passes'] = dict(F=[round(water*preset['water'],4),round(reef*preset['reef'],4),
                                round(hero*.52,4),0.,0.])
    if options.get('depth') is True:
        depth.prepare(folder,job)
    critic.save(folder,'job.json',job)


def compare(folder,job):
    clips = job['clips']
    versions = 'A'
    if any(not c.get('keepBase') for c in clips):
        if any(not c.get('keepBase') and not c.get('hint') and not c.get('subject') for c in clips):
            versions += 'BCE' if any(c['mix'] for c in clips) else 'E'
        versions += 'F'
        if any(c.get('depth') for c in clips):
            versions += 'Z'
    for n,key in enumerate(versions,1):
        report(f'Resolve · пробы {n} из {len(versions)}')
        try:
            finish.call(folder,[finish.action('assemble',key),finish.action('proofs',key)],400+60*len(clips))
            if key=='Z':
                for i,row in enumerate(clips):
                    if row.get('depth'):
                        for j in range(len(row['samples'])):
                            review.proof(folder,key,i,j).close()
        except ERRORS:
            if key!='Z':
                raise
            # The ordinary F timeline and proofs have already succeeded.
            # Discard an incomplete optional pass without resending a command.
            report('Проба глубины не готова · продолжаем с проверенными слоями')
            versions = versions.replace('Z','')
            for row in clips:
                if row.pop('depth',None):
                    row.pop('useDepth',None)
                    row['passes'].pop('Z',None)
                    row['depthStatus'] = 'proofFailed'
            critic.save(folder,'job.json',job)
    verdict = review.choose(folder,versions)
    def controls(key):
        finish.call(folder,[finish.action('controls',key)],400+120*len(clips))
    def revision(key,count):
        report(f'Resolve · повторная проба, сцен {count}')
        finish.call(folder,[finish.action(t,key) for t in ('assemble','proofs','controls')],400+160*count)
    critic.improve(folder,job,verdict,controls,revision)
    report('Resolve · сверка выбранных слоёв')
    finish.call(folder,[finish.action('assemble','D'),finish.action('proofs','D')],400+60*len(clips))
    review.verify_choice(folder,job,verdict)
    return verdict


def paused(directory,stage,error,preview=None):
    reason = finish.reason(error)
    message = page.LOCAL_REASONS.get(reason)
    if not message:
        message = {
            'connect':'Нет связи со служебным проектом Resolve.',
            'media':'Проверьте место на диске и параметры исходника.',
            'layers':'Проверьте маски и их соответствие кадрам сцены.',
            'proof':'Не удалось проверить пробы или собрать выбранные слои в Resolve.',
            'render':'Resolve не закончил рендер.',
            'verify':'Проверка кадров, звука или времени не прошла.',
        }[stage]
    if stage=='verify' and reason in ('Изменилось время показа кадров','Изменилась длительность видео',
            'Изменилось число звуковых дорожек','Изменилась синхронизация звука',
            'Не удалось восстановить начало звука','Не удалось сохранить звук',
            'Изменился размер кадра','Unexpected audio duration','Unexpected video duration or sync'):
        message = {'Unexpected audio duration':'Не совпала длительность звука',
                   'Unexpected video duration or sync':'Не совпали временные метки видео'}.get(reason,reason)+'.'
    if preview=='render':
        message += ' Сохранена полная проба изображения без звука, 30 кадров/с.'
    elif preview=='samples':
        message += ' Сохранена видеопроба из контрольных кадров без звука.'
    elif preview=='local':
        message += ' Сохранена локальная проба цвета AquaLens без звука. В Resolve её проверить не удалось.'
    report('Экспорт приостановлен · '+message)
    with (directory/'paused.json').open('x') as f:
        json.dump(dict(stage=stage,message=message,bestPreview=preview,
                       needsAccess=reason=='Accessibility permission unavailable'),
                  f,ensure_ascii=False)


def close_resolve(folder,trim):
    try:
        editor, = finish.call(folder,[dict(tool='release')],150)
        pid = editor.get('pid')
        if type(pid) is not int or pid<=0:
            return False
        return sp.run([trim,'--close-resolve',str(pid)],timeout=40).returncode==0
    except ERRORS:
        # Never risk a different project or discard a verified result on a refused quit.
        return False


def run(out,trim,codec,launch,settings,options,info,*,montage=None,whole=None):
    out = Path(out)
    folder = out.parent/'Resolve'
    stage = 'connect'
    if out.exists() or (out.parent/'result.json').exists():
        raise FileExistsError('Результат уже существует')
    preview = options.get('preview') is True
    job = verdict = None
    try:
        with ExitStack() as context:
            if preview:
                stage = 'media'
                folder = Path(context.enter_context(tempfile.TemporaryDirectory(dir=out.parent)))/'Draft'
            else:
                context.enter_context(finish.workspace())
            folder.mkdir(mode=0o700)
            if not preview:
                report('DaVinci Resolve · подключение к служебному проекту' if launch
                       else 'DaVinci Resolve · проверяем фоновое подключение без запуска')
                session = finish.connect(folder,launch)
                info.update(project=session['name'],version=session['version'],connection=session['mode'])
            stage = 'media'
            if whole:
                source,duration,grade,cuts = whole
                job = recording.prepare(folder,source,duration,trim,grade,cuts,settings)
                grades = [grade]*len(job['clips'])
                info.update(mode='whole',duration=duration,sources=[source.name],
                            cuts=[dict(source=0,start=c['start'],frames=c['frames']) for c in job['clips']],
                            frames=sum(c['frames'] for c in job['clips']))
                saved = json.loads((folder/'source-clock.json').read_text())
                info.update(sound=len(saved['tracks'])>1,audioTracks=len(saved['tracks'])-1)
            else:
                inputs,shots = montage
                job = media.prepare(folder,inputs,shots,settings,trim,label='AquaLens' if preview else 'Resolve')
                grades = [s.moment.grade for s in shots]
                for s,row,cut in zip(shots,job['clips'],info['cuts'],strict=True):
                    anchor = min(s.frames-1,max(0,round((s.moment.center-s.start)*30)))
                    row.update(anchor=anchor,start=s.start,hint=layers.hint(s.moment.grade.get('zones')))
                    if 'zoom' in row:
                        cut['zoom'] = row['zoom']
            stage = 'layers'
            decorate(folder,job,settings,options,grades)
            if preview:
                from . import draft
                draft.write(folder,job,info,out.parent)
                report('Локальные пробы готовы · фильм не экспортирован')
                return
            stage = 'proof'
            agent = os.environ.get('AQUALENS_AGENT')
            try:
                os.environ['AQUALENS_AGENT'] = 'qwen'
                verdict = compare(folder,job)
            finally:
                if agent is None:
                    os.environ.pop('AQUALENS_AGENT',None)
                else:
                    os.environ['AQUALENS_AGENT'] = agent
            info.update(choices=verdict['choices'],run=job['run'],proofEngine='Resolve',
                        packagingEngine='AquaLens',engine='Resolve',
                        recipes=dict(A='AquaLens',B='RGB',C='Selective RGB',E='ASC CDL',
                                     F='Fusion',Z='Fusion + relative depth',G='Fusion 1',H='Fusion 2'))
            for row,cut,record in zip(job['clips'],info['cuts'],verdict['shots'],strict=True):
                choice = verdict['choices'][record['id']-1]
                mask = 'refined' if choice in row.get('useRefined',[]) else 'subject'
                cut.update(choice=choice,profile=row.get('profile'),mask=row.get(mask),maskStatus=row.get('maskStatus'),
                           maskUsed=choice in row.get('passes',{}) and bool(row.get(mask)),
                           depth=row.get('depth'),depthStatus=row.get('depthStatus'),
                           depthUsed=choice in row.get('useDepth',[]),
                           history=record['history'],stop=record['stop'],control=record.get('control'))
            info.update(depthRequested=options.get('depth') is True,
                        depthAvailable=sum(bool(c.get('depth')) for c in info['cuts']),
                        depthUsed=sum(c['depthUsed'] for c in info['cuts']))
            info['needsReview'] = sum(c['stop'] not in ('ok','locked') for c in info['cuts'])
            stage = 'render'
            report('DaVinci Resolve · рендер проверенной версии')
            result = finish.call(folder,[finish.action('render','D',wait=True)],1950)
            if result[-1].get('JobStatus')!='Complete':
                raise RuntimeError('Incomplete render')
            stage = 'verify'
            with tempfile.TemporaryDirectory(dir=out.parent) as temp:
                movie,stats = recovery.package(folder,job,verdict['choices'],Path(temp),codec,
                                                source=source if whole else None,trim=trim)
                info.update(stats)
                try:
                    info['maskLibrary'] = layers.library(folder,job,verdict['choices'])
                except ERRORS:
                    info['maskLibrary'] = 0
                    info['maskLibraryError'] = True
                finish.save_report(folder,job,info,verdict,out.parent)
                try:
                    status, = finish.call(folder,[dict(tool='archive')],160)
                    info['archive'] = bool(status.get('saved'))
                except ERRORS:
                    info['archive'] = False
                if options.get('closeResolve',True):
                    report('Сохраняем проект и закрываем DaVinci Resolve')
                    info['resolveClosed'] = close_resolve(folder,trim)
                metadata = Path(temp)/'result.json'
                metadata.write_text(json.dumps(info,ensure_ascii=False,allow_nan=False,indent=2))
                movie.rename(out)
                try:
                    metadata.rename(out.parent/'result.json')
                    (folder/'D.mov').unlink(missing_ok=True)
                except OSError:
                    report('Фильм проверен · служебные файлы остались в папке проекта')
            report('Готово · DaVinci Resolve')
    except ERRORS as error:
        if not preview:
            best = recovery.preserve(folder,stage,job,verdict)
            paused(out.parent,stage,error,best)
        raise
