"""Небольшие листы для анализа моделью. На каждом ряду подпись и номер."""
import json
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from analyze import ask
from reel import report


def compact(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def rowsheets(rows, width=224, height=126, page=8):
    """Один ряд на событие или сцену. Координаты отсчитываются внутри изображения."""
    font = ImageFont.load_default(size=16)
    for i in range(0, len(rows), page):
        batch = rows[i:i+page]
        cols = len(batch[0][1])
        sheet = Image.new('RGB', ((width+2)*cols, (height+25)*len(batch)), '#111b24')
        pen = ImageDraw.Draw(sheet)
        for pos, (label, images) in enumerate(batch):
            y = pos*(height+25)
            pen.text((4, y+1), label, font=font, fill='#d2fff9')
            for col, image in enumerate(images):
                tile = ImageOps.contain(image, (width, height), Image.Resampling.LANCZOS)
                x = col*(width+2) + (width-tile.width)//2
                sheet.paste(tile, (x, y+23+(height-tile.height)//2))
        yield sheet


NAMES = ['Исследователь', 'Режиссёр', 'Колорист', 'Монтажёр', 'Критик']
PROMPTS = ['scout', 'story', 'colorist', 'editor', 'critic']


class Session:
    """Каждая роль получает собственное задание и ограниченный набор изображений."""
    def __init__(self, options):
        self.options = options
        self.steps = []
        self.current = 0
        self.started = 0.
        self.calls = 0
        self.warnings = []

    def begin(self, stage):
        self.current = stage
        self.started = time.monotonic()
        self.calls = 0
        self.progress('Подготовка кадров')

    def progress(self, msg):
        report(f'{self.current}/5 · {NAMES[self.current-1]} · {msg}')

    def consult(self, data, sheets, validate):
        name = PROMPTS[self.current-1]
        text = (Path(__file__).parent/'underwater-grade'/f'{name}.md').read_text()
        prompt = compact(dict(data, authorBrief=self.options['prompt'][:1000]))
        pictures = list(sheets)
        self.calls += 1
        try:
            return ask(text, prompt, pictures, validate, timeout=480)
        except ValueError:
            # Повторяем только некорректный ответ. Не перехватываем отмену и тайм-аут.
            self.progress('Уточнение ответа')
            self.calls += 1
            return ask(text + "\nReturn only valid JSON matching the requested schema and IDs.",
                       prompt, pictures, validate, timeout=480)

    def finish(self, detail):
        self.steps.append(dict(stage=NAMES[self.current-1], detail=detail, calls=self.calls,
                               seconds=round(time.monotonic()-self.started, 1)))
        self.progress('Готово')


def array(value):
    return value if isinstance(value, list) else []


def integer(value, low, high, default):
    return value if type(value) == int and low <= value <= high else default


def choice(value, allowed, default):
    return value if isinstance(value, str) and value in allowed else default
