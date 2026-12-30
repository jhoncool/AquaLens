"""Run the local MCP workflow or finish the same plan natively when Resolve is unavailable."""
from contextlib import contextmanager
from contextvars import ContextVar
import fcntl
import json
import os
from pathlib import Path
import subprocess
import tempfile

from analyze import root
from reel import render, report

from . import media, offline, review, report as color_report

RUNTIME = root/'resolve-mcp-0.7'
CLIENT = Path(__file__).resolve().with_name('bridge.py')
_console = ContextVar('resolve_console',default=None)


def reason(error):
    """Keep subprocess arguments (file paths, masks and user notes) out of the log."""
    if isinstance(error,(subprocess.TimeoutExpired,subprocess.CalledProcessError)):
        command = error.cmd
        tool = Path(command[0]).name if isinstance(command,(list,tuple)) and command else 'Process'
        if isinstance(error,subprocess.TimeoutExpired):
            return f'{tool} · истекло время ожидания ({error.timeout} с)'
        return f'{tool} · код завершения {error.returncode}'
    return str(error)[:350]


@contextmanager
def workspace():
    """One owner of the Resolve console throughout preparation, review and render."""
    if not (RUNTIME/'bin/python').is_file():
        raise RuntimeError('Resolve MCP is not installed')
    with (RUNTIME/'aqualens.lock').open('a') as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise BlockingIOError('AquaLens is already using Resolve') from error
        # None means outside the lock. A newly locked job has no grant yet.
        token = _console.set(())
        try:
            yield
        finally:
            _console.reset(token)


def call(folder, commands, timeout):
    command = [RUNTIME/'bin/python','-B','-I',CLIENT]
    grant = _console.get()
    if grant and grant[0]==folder.resolve():
        command += ['--console',str(grant[1])]
    # The MCP server is short-lived. Its working directory, not a path supplied
    # by the colourist, determines which job it is allowed to operate on.
    proc = subprocess.run(command,cwd=folder,text=True,input=json.dumps(commands),
                          capture_output=True,timeout=timeout)
    records = [json.loads(row) for row in proc.stdout.splitlines() if row.strip()]
    with (folder/'mcp.jsonl').open('a') as f:
        for item in records:
            print(json.dumps(item,ensure_ascii=False),file=f)
    if proc.returncode or len(records) < len(commands):
        last = records[-1] if records else {}
        raise RuntimeError(last.get('data',{}).get('reason') or last.get('error')
                           or 'Resolve MCP did not finish')
    if any('error' in r or r['data'].get('failed') for r in records):
        raise RuntimeError('Unsuccessful Resolve action')
    return [r['data'] for r in records]


def action(tool, version, **kwargs):
    return dict(tool=tool,args=dict(version=version),**kwargs)


def connect(folder, launch):
    owned = _console.get() is not None
    if owned:
        _console.set(())
    session, = call(folder,[dict(tool='connect',args=dict(launch=launch))],145)
    pid = session.get('pid')
    if owned and launch is True and type(pid) is int and pid>0:
        _console.set((folder.resolve(),pid))
    return session


def check_connection(*, launch=False):
    """Exercise the actual bridge without importing footage or rendering."""
    messages = {
        'started': 'DaVinci Resolve запущен. Служебный проект готов.',
        'attached': 'AquaLens подключилась к открытому DaVinci Resolve.',
        'warm': 'Фоновое подключение к DaVinci Resolve работает.',
    }
    try:
        with workspace(), tempfile.TemporaryDirectory(prefix='aqualens-check-') as tmp:
            mode = connect(Path(tmp),launch)['mode']
            return dict(connected=True,mode=mode,message=messages[mode],needsAccess=False)
    except (OSError,RuntimeError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as error:
        failure = reason(error)
        needs_access = failure == 'Accessibility permission unavailable'
        if needs_access:
            message = 'macOS не разрешает AquaLens управлять интерфейсом Resolve.'
        elif failure == 'No ready background console':
            message = 'Нет фонового подключения. Включи «Разрешить запуск Resolve» и повтори проверку.'
        else:
            message = color_report.explanation(dict(engine='AquaLens',fallback=failure))
        return dict(connected=False,needsAccess=needs_access,message=message)


def save_report(folder, job, info, verdict, directory):
    """The visual explanation is optional. Never discard a verified film for it."""
    try:
        with tempfile.TemporaryDirectory(dir=directory) as tmp:
            color_report.write(folder,job,info,verdict,tmp)
            Path(tmp,color_report.NAME).rename(directory/color_report.NAME)
        info['report'] = True
    except (OSError,RuntimeError,ValueError,IndexError,KeyError,TypeError,subprocess.SubprocessError):
        info['report'] = False


def compare(folder, job):
    """Only approved recipes, bounded to the shot count and prepared frames."""
    versions = 'ABCE' if any(c['mix'] for c in job['clips']) else 'AE'
    for index,k in enumerate(versions,1):
        report(f'Resolve · пробы {index} из {len(versions)}')
        call(folder,[action('assemble',k),action('proofs',k)],400+60*len(job['clips']))
    verdict = review.choose(folder,versions)
    report('Resolve · проверка выбранных слоёв')
    call(folder,[action('assemble','D'),action('proofs','D')],400+60*len(job['clips']))
    review.verify_choice(folder,job,verdict)
    return verdict


def produce(folder, job):
    verdict = compare(folder, job)
    report('Resolve · экспорт одобренного монтажа')
    result = call(folder,[action('render','D',wait=True)],1950)
    if result[-1].get('JobStatus') != 'Complete':
        raise RuntimeError('Incomplete render')
    return verdict


def automatic(inputs, settings, shots, out, trim, *, launch=False, manual_movie=None, studio=None):
    """Finish one cut in a dedicated directory, regardless of how editing began."""
    if os.environ.get('AQUALENS_AGENT','qwen') != 'qwen':
        raise ValueError('Сравнение цвета работает только локально')
    out = Path(out)
    folder = out.parent/'Resolve'
    sound = bool(settings['sound'] and any(
        not s.moment.photo and inputs[s.moment.source]['audio'] for s in shots))
    info = dict(frames=sum(s.frames for s in shots),sound=sound,launchAllowed=launch,
                sources=[Path(i['path']).name for i in inputs],
                cuts=[dict(source=s.moment.source,start=s.start,frames=s.frames) for s in shots])
    if manual_movie is not None:
        info['manualMovie'] = manual_movie
        color_report.movie_link(info)
    plan = dict(settings,mode='mixed')
    if settings.get('grade', True):
        if studio is not None:
            from .studio import run
            return run(out,trim,plan.get('codec','hevc'),launch,plan,studio,info,montage=(inputs,shots))
        finish_color(inputs, plan, shots, out, trim, folder, info, launch)
    else:
        info.update(engine='AquaLens',fallback='Colour disabled',mixer='none')
        report('AquaLens · монтаж без коррекции цвета')
        render(inputs,shots,out,trim,plan)
        media.verify(out,info['frames'],sound)
    info['explanation'] = color_report.explanation(info)
    with (out.parent/'result.json').open('x') as f:
        json.dump(info,f,ensure_ascii=False,allow_nan=False,indent=2)
    report(f"Готово · {info['engine']}")


def finish_color(inputs, plan, shots, out, trim, folder, info, launch):
    job = None
    codec = plan.get('codec','hevc')
    try:
        with workspace():
            folder.mkdir(mode=0o700)
            report('DaVinci Resolve · запуск или подключение' if launch
                   else 'DaVinci Resolve · проверка фонового подключения')
            session = connect(folder,launch)
            info.update(project=session['name'],version=session['version'],connection=session['mode'])
            job = media.prepare(folder,inputs,shots,plan,trim)
            verdict = produce(folder,job)
            info.update(choices=verdict['choices'],run=job['run'])
            report('Resolve · проверка длительности, звука и кодирование')
            try:
                with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
                    movie = Path(tmp)/'film.mp4'
                    media.encode(folder,'D',movie,codec)
                    report('Resolve · сверка фильма с выбранными кадрами')
                    info['verification'] = review.verify_export(folder,job,verdict['choices'],movie)
                    movie.rename(out)
            finally:
                # Only this job's completed render. The project references media/,
                # never this intermediate copy of the entire film.
                try:
                    (folder/'D.mov').unlink(missing_ok=True)
                except OSError:
                    info['cleanupFailed'] = True
            info['engine'] = 'Resolve'
            save_report(folder,job,info,verdict,out.parent)
            # A missing archive must not throw away a good, verified movie.
            try:
                status, = call(folder,[dict(tool='archive')],160)
                info['archive'] = bool(status.get('saved'))
            except (OSError,RuntimeError,ValueError,KeyError,subprocess.SubprocessError):
                info['archive'] = False
    except (OSError,RuntimeError,ValueError,KeyError,subprocess.SubprocessError) as error:
        report('Resolve недоступен · проверяем локальный микшер')
        info.update(engine='AquaLens',fallback=reason(error))
        info.pop('choices',None)
        info.pop('verification',None)
        try:
            with tempfile.TemporaryDirectory(dir=out.parent) as directory:
                scratch = Path(directory)
                if job:
                    # Keep the evidence from a partial Resolve run separate.
                    (scratch/'media').symlink_to(folder/'media',target_is_directory=True)
                    (scratch/'proof').mkdir()
                    (scratch/'job.json').write_text(json.dumps(job))
                else:
                    job = media.prepare(scratch,inputs,shots,plan,trim,label='AquaLens')
                movie = scratch/'film.mp4'
                verdict = offline.finish(scratch,job,movie,codec)
                info.update(choices=verdict['choices'],mixer='local')
                with (out.parent/'local-choices.json').open('x') as f:
                    json.dump(verdict,f,ensure_ascii=False,allow_nan=False,indent=2)
                info['verification'] = verdict['verification']
                movie.rename(out)
                save_report(scratch,job,info,verdict,out.parent)
        except (OSError,RuntimeError,ValueError,KeyError,subprocess.SubprocessError) as offline_error:
            report('AquaLens · сохраняем основную коррекцию без дополнительных слоёв')
            info.pop('choices',None)
            info.pop('verification',None)
            info.update(mixer='none',localFallback=reason(offline_error))
            render(inputs,shots,out,trim,plan)
            media.verify(out,info['frames'],info['sound'])
    if job and info.get('mixer') != 'none':
        info['recipes'] = dict(A='AquaLens', B='RGB', C='Selective RGB', E='ASC CDL')
        for cut,clip in zip(info['cuts'],job['clips'],strict=True):
            if 'zoom' in clip:
                cut['zoom'] = clip['zoom']
