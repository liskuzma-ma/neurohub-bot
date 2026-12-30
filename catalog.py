import re

LUNA = 'gpt-6-luna'
FLASH = 'minimax-m3.1-flash'
M4 = 'minimax-m4'
BANANA = 'nano-banana-3'
IMAGE = 'gpt-image-2-6'
WHISPER = 'whisper-large-v3-turbo'
TEXT = {LUNA:'GPT-6 Luna', 'gpt-6.1-terra':'GPT-6.1 Terra', 'gpt-6.2-sol':'GPT-6.2 Sol',
        'gpt-6.3-astra':'GPT-6.3 Astra', FLASH:'MiniMax M3.1 Flash', M4:'MiniMax M4'}
PICTURES = {BANANA:'Nano Banana 3', IMAGE:'GPT Image 2.6'}
NAMES = TEXT | PICTURES
EFFORT = ['low','medium','high','xhigh','max']
WEB = ['auto','on','off']
FIELDS = {'effort':'🧠 Рассуждения','web':'🌐 Веб-поиск','aspect_ratio':'📐 Кадр',
          'resolution':'🔎 Разрешение','background':'🎨 Фон','quality':'✨ Качество',
          'tier':'⚡ Вариант','complexity':'🧩 Сложность'}
LABEL = {'auto':'Авто','on':'Всегда','off':'Никогда','minimal':'Минимум','low':'Низкий',
         'medium':'Средний','high':'Высокий','xhigh':'Очень высокий','max':'Максимум',
         'transparent':'Прозрачный','opaque':'Сплошной','flare':'Flare','sunburst':'Sunburst',
         'default':'Стандарт API'}

def options(model):
    if model in TEXT:
        if model in (FLASH, M4):
            return {'web':WEB}
        levels = (['minimal'] if model == LUNA else []) + EFFORT
        return {'effort':['default'] + levels, 'web':WEB}
    if model == BANANA:
        return {'aspect_ratio':'auto 1:1 2:3 3:2 1:4 4:1 3:4 4:3 4:5 5:4 1:8 8:1 9:16 16:9 21:9'.split(),
                'resolution':['1K','2K','4K','8K'], 'background':['auto','transparent','opaque']}
    if model == IMAGE:
        return {'aspect_ratio':'1:1 16:9 9:16 4:3 3:4 3:2 2:3 21:9'.split(),
                'resolution':['1K','2K','4K'], 'quality':['high','medium','low'],
                'complexity':['high','medium','low'], 'tier':['flare','sunburst']}
    raise ValueError('Unknown model')

def settings(model, saved):
    old = saved.get(model,{})
    return {k:old[k] if old.get(k) in vals else vals[0] for k,vals in options(model).items()}

def valid(model, cfg):
    return not (model == IMAGE and cfg['aspect_ratio'] == '21:9' and cfg['resolution'] != '1K')

def web_mode(prompt, default, override=None):
    if override:
        return override
    if default != 'auto':
        return default
    s = ' '.join(prompt.lower().replace('ё','е').split())
    if re.search(r'без (?:веб[- ]?)?(?:поиска|интернета)|не (?:ищи|гугли|используй (?:интернет|(?:веб[- ]?)?поиск)|заходи в интернет)|не надо искать|не нужно искать',s):
        return 'off'
    if re.search(r'погугли|(?:найди|поищи|проверь|посмотри) (?:в интернете|в сети|онлайн|в гугле)|используй (?:веб[- ]?поиск|интернет)',s):
        return 'on'
    return 'auto'
