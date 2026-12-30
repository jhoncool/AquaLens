"""Optional per-shot depth plate shared by Resolve and the local preview."""
import json
from pathlib import Path
import subprocess as sp
import tempfile

from analyze import root
from reel import report
from . import layers
from .depth_worker import MODEL, REVISION

COMMAND = Path(__file__).with_name('depth_worker.py')


def generate(folder,job,index):
    row = job['clips'][index]
    size = job['size']
    frames = row['frames']
    prefix = layers.stem(folder,job,index).resolve()
    proxy = [max(2,round(n*min(1.,448/max(size))/2)*2) for n in size]
    if min(proxy)<56 or frames<3:
        return 'weak'
    python = root/'depth/.venv/bin/python'
    if not python.is_file():
        python = root/'llm/bin/python'
    if not (root/'depth'/MODEL/'model.safetensors').is_file() or not python.is_file():
        return 'unavailable'
    layers.reserve(folder,job,frames)
    report(f'Глубина · ближний риф, сцена {index+1} из {len(job["clips"])}')
    with tempfile.TemporaryDirectory(dir=folder) as directory:
        work = Path(directory)
        layers.isolated_worker(work,[python,'-I','-B',COMMAND,root,prefix,str(frames),*map(str,proxy)],
                               180+frames*2)
        data = json.loads((work/'depth.json').read_text())
        if data['status'] in ('weak','unstable'):
            return data['status']
        if data['status']!='ready' or not 0<=data['coverage']<=1:
            raise ValueError('Некорректная карта глубины')
        layers.pack(Path(f'{prefix}-base.mov'),work,work/'layer.mov',frames,size,mask_size=proxy)
        (work/'layer.mov').rename(Path(f'{prefix}-depth.mov'))
        row['depth'] = dict(model=MODEL,revision=REVISION,size=proxy,coverage=data['coverage'])
        row['passes']['Z'] = list(row['passes']['F'])
        row['useDepth'] = ['Z']
        return 'ready'


def prepare(folder,job):
    for index,row in enumerate(job['clips']):
        if row.get('keepBase') or 'F' not in row.get('passes',{}):
            status = 'locked'
        elif row.get('hint') and not row.get('subject'):
            status = 'unprotected'
        elif (row['profile']['name'] in ('lowLight','lamp','wreck')
              or row['profile'].get('coverage',0)>.80 or not row['limits'][1]):
            status = 'unsuitable'
        else:
            try:
                status = generate(folder,job,index)
            except (OSError,ValueError,KeyError,TypeError,sp.SubprocessError):
                status = 'failed'
        row['depthStatus'] = status
        if status=='unavailable':
            report('Нет модели глубины · продолжаем обычное сравнение')
        if status=='failed':
            report('Карта глубины не прошла проверку · продолжаем без неё')
