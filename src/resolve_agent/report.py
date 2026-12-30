"""Self-contained, local comparison of the exact frames used to finish a film."""
import base64
from html import escape
from io import BytesIO
from pathlib import Path
import subprocess
from urllib.parse import quote

from PIL import Image, ImageChops

from reel import FPS
from .media import FF
from .review import proof, detail_crop

NAME = 'AquaLens-Color.html'
TITLES = dict(raw='Исходный цвет', A='A · Основа', B='B · Микшер', C='C · Слой', E='E · Контраст',
              F='F · Слои',Z='Z · Глубина',G='G · Правка 1',H='H · Правка 2')
PROFILES = dict(blue='Синяя вода',green='Зелёная вода',cyan='Бирюзовая вода',reef='Риф',
                wreck='Затонувший объект',lowLight='Слабое освещение',lamp='Фонарь')
ISSUES = dict(mask='Контур героя',waterBlue='Избыток синего',waterGreen='Зелень в воде',
              reefGreen='Зелень на рифе',reefRed='Избыток красного на рифе',
              subjectPale='Блеклый герой',subjectStrong='Избыток цвета на герое',
              dark='Тени',bright='Света',flat='Низкий контраст',harsh='Высокий контраст',
              flicker='Мерцание',ok='Без заметных дефектов',unrated='Оценка недоступна')
STOPS = dict(ok='Проверка пройдена.',unrated='Не удалось уверенно оценить движение.',
             locked='Ручные настройки сохранены.',lockedMask='Маску нельзя менять автоматически.',
             alreadyRefined='Контур уже уточнялся.',refineFailed='Уточнение контура не удалось.',
             worseMask='Новый контур менее надёжен.',noSubject='Нет подтверждённого контура.',
             unchanged='Этот вариант уже проверен.',veto='Правка не прошла проверку.',
             noGain='Улучшение не подтверждено.',limit='Выполнены обе попытки.',
             revisionFailed='Повторная проба не готова. Сохранена предыдущая проверенная версия.',
             unsafe='Вернули основу из-за нестабильности в движении.')
REASONS = dict(exposure='Слишком сильно меняется яркость.', clipping='Теряются светлые или тёмные детали.',
               yellow='Появляется слишком много жёлтого.', water='Вода теряет свой цвет.',
               orange='Оранжевые участки заметно желтеют.',
               violet='Теряется фиолетовый оттенок на мелких деталях.',
               cast='Слишком много синего или окрашиваются светлые детали.',
               flat='Теряется контраст.', similar='Разница с основой слишком мала.',
               depthSimilar='Глубина почти не меняет цвет по сравнению с теми же слоями без неё.',
               mask='Нестабильный контур.',flicker='Заметны скачки яркости.')

# Do not expose exception text, user paths or output from a helper in the page.
LOCAL_REASONS = {
    'AquaLens is already using Resolve': 'Другой монтаж AquaLens уже использовал Resolve.',
    'Mac is locked': 'Экран Mac был заблокирован.',
    'Accessibility permission unavailable': 'Для управления Resolve не было разрешения macOS «Универсальный доступ».',
    'Resolve is in use': 'Во время подключения Resolve был на переднем плане.',
    'A different project is open': 'В Resolve был открыт другой проект.',
    'No ready background console': 'Готового фонового подключения к Resolve не было.',
    'No foreground fallback in AquaLens': 'Не удалось продолжить работу с Resolve в фоне.',
    'Resolve console not available': 'Связь с консолью Resolve прервалась.',
    'Resolve reply unavailable': 'Не удалось прочитать ответ фоновой консоли Resolve.',
    'Resolve MCP is not installed': 'Подключение по MCP не установлено.',
    'No Resolve installation': 'DaVinci Resolve не установлен.',
    'No console': 'Не удалось открыть консоль Resolve.',
    'Resolve did not reach the expected state': 'Resolve не успел подключиться.',
    'Project is not empty': 'В проекте Resolve уже есть материалы.',
    'Colour disabled': 'В плане выключена коррекция цвета.',
    'Resolve console input occupied': 'В консоли Resolve есть текст. Сохраните его и очистите строку ввода.',
    'Мало места для слоёв Resolve': 'Освободите место на диске для слоёв видео и контрольных кадров Resolve.',
    'Мало места для двух слоёв ProRes': 'Освободите место на диске для двух видеослоёв ProRes.',
    'Для одной записи поддерживается до 60 непрерывных сцен': 'В исходнике больше 60 сцен. Эта версия обрабатывает до 60 сцен за один проход.',
    'Нет подходящих ручных масок для этих кадров': 'В выбранной библиотеке нет подходящих ручных масок. Проверьте кадрирование или отключите ручные маски.',
}


def explanation(info):
    """Only fixed, user-facing text may reach the app or the comparison page."""
    if info.get('engine') != 'AquaLens' or not info.get('fallback'):
        return ''
    default = ('Проверка в Resolve не завершилась.' if info.get('connection')
               else 'Resolve был недоступен.')
    return LOCAL_REASONS.get(info['fallback'], default)


def movie_link(info):
    # A manually named MP4 is one level above its report. Never interpret
    # a filename as a path, URL scheme, query, fragment or HTML markup.
    name = info.get('manualMovie')
    if name is None:
        return 'AquaLens.mp4'
    if (not isinstance(name, str) or Path(name).name != name or '/' in name
            or not name.lower().endswith('.mp4')):
        raise ValueError('Expected the MP4 filename')
    return '../' + quote(name, safe='')


def summary(info, choices):
    """Show the actual route and the decisions, even after a partial Resolve run."""
    description = ''
    if info.get('engine')=='Resolve' and info.get('packagingEngine')=='AquaLens':
        description = ('Пробы и рендер выполнены в DaVinci Resolve. AquaLens сохранила MP4 '
                       'и сверила его с выбранными кадрами.')
        if info.get('mode')=='whole':
            description += ' Сохранены исходные границы и время показа кадров.'
    elif info.get('mode') == 'whole':
        description = ('Пробы подготовлены в DaVinci Resolve.' if info.get('proofEngine') == 'Resolve'
                       else ('Пробы подготовлены в AquaLens. '+explanation(info)).strip())
        description += ' AquaLens применила выбранный цвет к исходным кадрам и сохранила запись целиком.'
        if info.get('reverted'):
            description += ' После сверки MP4 восстановлена основная коррекция.'
    elif info['engine'] == 'Resolve':
        description = ('DaVinci Resolve собрал один фильм. Вариант A сохраняет цвет AquaLens. '
                       'Варианты B, C и E используют обработку Resolve.')
    elif info.get('mixer') == 'local':
        description = (explanation(info) + ' AquaLens сравнил варианты и собрал фильм на этом Mac.').strip()
    counts = ' &nbsp; · &nbsp; '.join(f'{TITLES[k]} × {choices.count(k)}'
                                      for k in 'ABCEFZGH' if k in choices)
    return (f'<p>{description}</p>' if description else '') + f'<p class="brand">{counts}</p>'

STYLE = """
:root {color-scheme:dark;--mint:#80dfcf;--quiet:#b8cdd3;--line:#304953}
* {box-sizing:border-box}
body {background:#071821;color:#f3f8fa;margin:0;font:16px/1.48 system-ui,sans-serif}
main {max-width:1180px;margin:auto;padding:40px clamp(16px,4vw,50px)}
header {margin-bottom:32px}
h1,h2,p,figure {margin:0}
h1 {font-size:clamp(32px,5vw,48px);letter-spacing:-.045em;line-height:1.2;margin:12px 0}
h2 {font-size:21px;letter-spacing:-.025em}
p {max-width:80ch;color:var(--quiet);margin-top:8px}
small {font-size:13px;color:var(--quiet);font-variant-numeric:tabular-nums}
a {color:var(--mint);text-underline-offset:4px}
.brand {font-weight:650;letter-spacing:.04em;color:var(--mint)}
.line {display:flex;justify-content:space-between;align-items:baseline;gap:10px;flex-wrap:wrap}
section {padding:24px 0 36px;border-top:1px solid var(--line)}
.options {display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-top:18px}
input {position:absolute;opacity:0;width:1px;height:1px}
label {border:1px solid var(--line);color:var(--quiet);padding:6px 13px;border-radius:24px;cursor:pointer;font-size:14px}
input:focus-visible+label {outline:3px solid white;outline-offset:2px}
input:checked+label {color:#021919;background:var(--mint);border-color:transparent}
label:hover {border-color:var(--mint)}
figure {display:none;order:2;width:100%;margin-top:6px}
input:checked+label+figure {display:block}
.pair {display:grid;grid-template-columns:minmax(0,1.95fr) minmax(0,1fr);gap:10px}
.contours {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;margin-top:12px}
.contours img {aspect-ratio:auto}
img {display:block;width:100%;height:auto;aspect-ratio:16/9;object-fit:contain;background:#040f13;border-radius:7px}
.detail {display:flex;flex-direction:column;justify-content:center;gap:8px}
figcaption {font-size:14px;color:var(--quiet);margin-top:10px}
details {margin-top:14px;font-size:14px}
summary {color:var(--mint);cursor:pointer}
@media(max-width:700px){.pair {grid-template-columns:1fr}.detail {max-width:480px}label {padding:6px 10px}main{padding-top:24px}}
"""


def jpeg(image, width=900):
    if image.width > width:
        image = image.resize((width,round(width*image.height/image.width)),Image.Resampling.LANCZOS)
    out = BytesIO()
    image.save(out,format='JPEG',quality=89,subsampling=0)
    return 'data:image/jpeg;base64,'+base64.b64encode(out.getvalue()).decode('ascii')


def original(folder, job, i, frame):
    # The ungraded track has the same crop, camera path and frame rate as the proofs.
    path = folder/'media'/f"{job['run']}-{i+1:03}-raw.mov"
    data = subprocess.check_output(FF+['-ss',f'{frame/FPS:.8f}','-i',path,'-map','0:v:0',
        '-vf','scale=in_color_matrix=bt709:out_range=full,format=rgb24',
        '-frames:v','1','-an','-f','rawvideo','-'], timeout=20)
    return Image.frombytes('RGB',tuple(job.get('size',[1920,1080])),data)


def clock(frame):
    minutes, seconds = divmod(frame/FPS,60)
    return f'{int(minutes)}:{seconds:04.1f}'.replace('.',',')


def contours(folder,job,index):
    """When the grades look alike, show the mask the critic actually evaluated."""
    from . import layers
    clip = job['clips'][index]
    if not clip.get('refined') or not clip.get('useRefined'):
        return ''
    at = clip['control'].index(clip['anchor'])
    start = max(0,min(at-1,len(clip['control'])-3))
    points = clip['control'][start:start+3]
    width,height = job['size']
    ratio = min(1.,480/max(width,height))
    size = [max(2,round(n*ratio)) for n in (width,height)]
    prefix = layers.stem(folder,job,index)
    original = dict(edge='EdgeTAM',sam21='SAM 2.1').get(clip['subject']['tracker'],'Первый контур')
    result = [f'<div class="contours"><strong>{original}</strong><strong>Уточнение · SAM 2.1</strong>']
    try:
        plates = [layers.alpha(Path(f'{prefix}-{k}.mov'),points,size) for k in ('subject','refined')]
    except (OSError,ValueError,subprocess.SubprocessError):
        return ''
    for pos,masks in enumerate(zip(*plates,strict=True),start):
        stamp = clock(clip['controlTimes'][pos]*FPS)
        for mask in masks:
            result.append(f'<div><img src="{jpeg(Image.fromarray(mask))}" alt="Контур · {stamp}">'
                          f'<small>{stamp}</small></div>')
    return ('<details><summary>Сравнить маски до и после уточнения</summary>'
            + ''.join(result) + '</div></details>')


def depth_note(clip,chosen):
    if chosen in clip.get('useDepth',[]):
        return 'Применена поправка по относительной глубине'
    return {'ready':'Выбран вариант без глубины', 'locked':'Цвет закреплён, глубина отключена',
            'unavailable':'Нет локальной модели глубины', 'weak':'Недостаточно тёплых участков вблизи',
            'unstable':'Нестабильная глубина, поправка пропущена',
            'proofFailed':'Resolve не подтвердил пробу с глубиной, сравнили обычные слои',
            'unprotected':'Нет надёжной маски героя, глубина пропущена',
            'unsuitable':'Поправка по глубине не подходит для этой сцены'
            }.get(clip.get('depthStatus'),'Не удалось проверить глубину, сохранены обычные пробы')


def history(clip,row,chosen,index):
    parts = []
    profile = PROFILES.get(clip.get('profile',{}).get('name'))
    if profile:
        parts.append(profile)
    if clip.get('depthStatus'):
        parts.append(depth_note(clip,chosen))
    if clip.get('subject'):
        key = 'refined' if chosen in clip.get('useRefined',[]) else 'subject'
        subject = clip[key]
        tracker = dict(edge='EdgeTAM',sam21='SAM 2.1',manual='ручная маска').get(subject['tracker'],'')
        detector = dict(box='Рамка героя',previous='Уточнение контура').get(subject['detector'],subject['detector'])
        state = 'слой в фильме' if chosen in clip.get('passes',{}) else 'только в пробах'
        if subject.get('instances',1)>1:
            state += f" · Объектов в группе {int(subject['instances'])}"
        parts.append(f'{escape(detector)} → {tracker} · {state}')
    elif clip.get('maskStatus'):
        parts.append({'disabled':'SAM выключен.', 'unavailable':'SAM недоступен.'}.get(
            clip['maskStatus'],'SAM не подтвердил контур.'))
    for pos,item in enumerate(row.get('history',[])):
        vote = item.get('assessment',{})
        label = ISSUES.get(item['issue'],'')
        if pos and item['accepted'] and vote.get('issue')=='ok':
            label += ', проверка пройдена'
        if vote.get('issue') in ISSUES and vote['issue'] not in ('ok',item['issue']):
            label += ' · Qwen отмечает '+ISSUES[vote['issue']].lower()
        at = clock(vote['time']*FPS) if 'time' in vote else ''
        status = (' · принято' if item['accepted'] else ' · отклонено') if pos else ''
        note = escape(str(vote.get('note',''))[:400])
        version = item['version']
        if version not in TITLES or version=='raw':
            raise ValueError('Unknown control version')
        url = f'Resolve/control/{version}-{index+1:03}.mp4'
        parts.append(f'<a href="{url}">Проба {version}</a> {at} · {label}{status}. {note}')
    if row.get('stop') in STOPS:
        parts.append(STOPS[row['stop']])
    return '<p>'+'<br>'.join(parts)+'</p>' if parts else ''


def depth_difference(regular, corrected):
    """Absolute change in the strongest RGB channel, measured before resizing or JPEG."""
    if regular.size!=corrected.size:
        raise ValueError('Размеры проб глубины различаются')
    red,green,blue = ImageChops.difference(regular,corrected).split()
    peak = ImageChops.lighter(red,ImageChops.lighter(green,blue))
    histogram = peak.histogram()
    fraction = f'{100*sum(histogram[3:])/sum(histogram):.1f}'.replace('.',',')
    caption = ('Разница между слоями F и Z усилена в 16 раз только на карте. '
               'Чем светлее участок, тем сильнее изменился цвет. '
               f'Хотя бы один канал изменился на 3 уровня из 255 или больше у {fraction} % пикселей кадра.')
    return peak.point(lambda x:min(255,16*x)),caption


def section(folder, job, info, verdict, i, offset):
    clip, row = job['clips'][i], verdict['shots'][i]
    chosen = verdict['choices'][i]
    times = clip['samples']
    fade = job['fade'] if i == len(job['clips'])-1 else 0
    detail = row.get('detail') or clip.get('detail')
    if detail and times[detail[0]] < clip['frames']-fade:
        pos, *rect = detail
    else:
        rect = None
        pos = min((j for j,t in enumerate(times) if t < clip['frames']-fade),
                  key=lambda j:abs(2*times[j]-clip['frames']))
    at = times[pos]
    cut = info['cuts'][i]
    if 'times' in clip:
        at = round((clip['times'][pos] - cut['start'])*FPS)
        offset = round(cut['start']*FPS)
    source = escape(info['sources'][cut['source']])
    panels = []
    titles = dict(TITLES)
    if (clip.get('depth') and all(k in row.get('metrics',{}) and k in clip.get('passes',{})
            and (folder/'proof'/f'{k}-{i}-{pos}.png').is_file() for k in ('F','Z'))):
        titles['delta'] = 'Разница F и Z ×16'
    for k,name in titles.items():
        if k not in ('raw','delta') and not (folder/'proof'/f'{k}-{i}-{pos}.png').is_file():
            continue
        if k in ('F','Z','G','H') and k not in clip.get('passes',{}):
            continue
        if job.get('studio') and k not in ('raw','A',chosen,'delta') and k not in row.get('metrics',{}) and k not in ('G','H'):
            continue
        if k in ('B','C') and not clip['mix']:
            continue
        if k == 'raw':
            image = original(folder,job,i,times[pos])
            caption = 'Исходные цвета с тем же кадрированием, что в фильме.'
        elif k == 'delta':
            image,caption = depth_difference(proof(folder,'F',i,pos),proof(folder,'Z',i,pos))
        else:
            image = proof(folder,k,i,pos)
            reason = row.get('veto',{}).get(k)
            caption = ('В фильме' if k == chosen else REASONS.get(reason,'Вариант для сравнения.'))
        crop = ''
        if rect:
            crop = (f'<div class="detail"><img alt="Деталь крупнее" src="{jpeg(detail_crop(image,rect))}">'
                    '<small>Увеличенный участок того же кадра</small></div>')
        mark = ' checked' if k == chosen else ''
        key = f's{i}-{k}'
        panels.append(f'<input type="radio" name="shot{i}" id="{key}"{mark}>'
                      f'<label for="{key}">{name}</label><figure>'
                      f'<div class="{"pair" if crop else "single"}">'
                      f'<img src="{jpeg(image)}" alt="{name}">{crop}</div>'
                      f'<figcaption>{caption}</figcaption></figure>')
    note = escape(str(row.get('note',''))[:600])
    if row.get('reviewed'):
        label = 'Первое сравнение по кадрам' if row.get('history') else 'Комментарий локальной модели'
        note = f'<details><summary>{label}</summary><p>{note}</p></details>'
    else:
        note = f'<p>{note}</p>'
    reasons = [f'{TITLES[key]} · {REASONS[reason]}' for key,reason in row.get('veto',{}).items()
               if reason in REASONS and reason != 'similar' and key in TITLES]
    exclusions = ('<p><small>'+'<br>'.join(reasons)+'</small></p>') if reasons else ''
    zoom = f" · Увеличение {(clip['zoom']-1)*100:.1f}%".replace('.',',') if 'zoom' in clip else ''
    return (f'<section><div class="line"><h2>{i+1:02} &nbsp; {TITLES[chosen]}</h2>'
            f'<a href="{movie_link(info)}#t={offset/FPS:.3f}">Смотреть с {clock(offset)} ↗</a></div>'
            f'<small>{source} · Кадр в исходнике {clock(round(cut["start"]*FPS)+at)}'
            f' · В фильме {clock(offset+at)}{zoom}</small>'
            f'<div class="options">{"".join(panels)}</div>{exclusions}{note}{history(clip,row,chosen,i)}'
            f'{contours(folder,job,i)}</section>')


def write(folder, job, info, verdict, directory):
    """A read-only HTML file with embedded proofs, no scripts or remote assets."""
    target = Path(directory)/NAME
    engine = 'DaVinci Resolve' if info.get('proofEngine',info['engine'])=='Resolve' else 'AquaLens'
    whole = info.get('mode') == 'whole'
    mode = 'Только цвет' if whole else 'Автомонтаж'
    duration = info['duration'] if whole else info['frames']/FPS
    seconds = f"{duration:.1f}".replace('.',',')
    header = f"""<!doctype html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'">
<title>Цвет фильма · AquaLens</title><style>{STYLE}</style><main><header>
<div class="line"><div class="brand">{mode} &nbsp; / &nbsp; {engine}</div>
<a href="{movie_link(info)}">Открыть фильм · {seconds} с ↗</a></div>
<h1>Как выбран цвет</h1>
{summary(info, verdict['choices'])}
<p>Сначала показан выбор агента. Переключайте обработку, чтобы сравнить один и тот же момент.
Под кадром указаны причины автоматического отсева. Комментарий модели — её визуальная оценка.
Показаны уменьшенные пробы до кодирования. Фильм остаётся без изменений.</p></header>"""
    offset = 0
    with target.open('x',encoding='utf-8') as f:
        f.write(header)
        for i,clip in enumerate(job['clips']):
            f.write(section(folder,job,info,verdict,i,offset))
            offset += clip['frames']
        f.write('</main></html>')
