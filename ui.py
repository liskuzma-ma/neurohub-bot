from aiogram.types import InlineKeyboardButton as B, InlineKeyboardMarkup, Message
from aiogram.exceptions import TelegramBadRequest
from catalog import NAMES,TEXT,PICTURES,FIELDS,LABEL,FLASH,M4,options,settings,valid

def button(text,data):
    return B(text=text,callback_data=data)

def keyboard(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)

def menu(model):
    rows = [[button('💬 Текст','texts'),button('🎨 Изображения','images')],
            [button('⚙️ Настройки','prefs'),button('🆕 Новый чат','reset')],
            [button('👤 Профиль','profile'),button('❔ Помощь','help')]]
    return ('NeuroHub · 1.0\n\nВыбрано: '+NAMES[model]+
        '\nОтправьте текст или голосовое до 3 минут. В режиме изображений каждое описание создаёт одну картинку.\n\n'
        'Запросы обрабатывает PlusVibeAPI. Не отправляйте секреты. /privacy — о данных.',keyboard(rows))

def models(model,group):
    items = TEXT if group=='texts' else PICTURES
    buttons = [button(('✓ ' if key==model else '')+title,'pick|'+key) for key,title in items.items()]
    rows = [buttons[i:i+2] for i in range(0,len(buttons),2)]
    return 'Выберите модель — сразу откроются её настройки.',keyboard(rows+[[button('← Меню','home')]])

def prefs(model,saved):
    cfg = settings(model,saved)
    lines = [NAMES[model], '']
    if model==FLASH:
        lines.append('🧠 Thinking всегда включён. Настройки глубины нет.')
    elif model==M4:
        lines.append('🧠 Reasoning управляется моделью. Выбор глубины не заявлен.')
    elif model in TEXT:
        lines.append('🧠 Глубина рассуждений. Стандарт API — уровень выбирает провайдер. Чем глубже, тем дольше может быть ответ.')
    else:
        lines.append('Одна картинка по описанию. Высокое разрешение может стоить дороже. Выберите параметры и отправьте текст или голосовое.')
    rows = []
    for key,vals in options(model).items():
        lines.append(FIELDS[key]+': '+LABEL.get(cfg[key],cfg[key]))
        choices = []
        for val in vals:
            if not valid(model,cfg | {key:val}):
                continue
            title = LABEL.get(val,val)
            if key=='quality':
                title = '✨ '+title
            if key=='complexity':
                title = '🧩 '+title
            choices.append(button(('✓ ' if cfg[key]==val else '')+title,'set|'+model+'|'+key+'|'+val))
        width = 4 if key=='aspect_ratio' else 2 if key in ('effort','background') else 3
        rows.extend(choices[i:i+width] for i in range(0,len(choices),width))
    if model in TEXT:
        lines.append('Авто — модель решает, нужен ли поиск. Для одного запроса: /web или /noweb перед вопросом.')
    elif 'tier' in cfg:
        lines.append('Flare — скорость, Sunburst — точность. 21:9 только в 1K.')
    lines.append('Изменения сохраняются сразу.')
    rows.append([button('← Модели','texts' if model in TEXT else 'images'),button('Готово ✓','home')])
    return '\n'.join(lines),keyboard(rows)

HELP = ('/models — выбор режима\n/settings — параметры активной модели\n/new — очистить её диалог\n/clear — удалить все диалоги\n'
    '/web вопрос — обязательно искать\n/noweb вопрос — без поиска\n/last — проверить последнюю генерацию без нового заказа\n'
    '/id — ваш Telegram ID\n/privacy — хранение данных\n\nГолосовое сразу выполняется как запрос. Для картинок выберите модель и пришлите описание. Редактирование фото не подключено.')
PRIVACY = ('Запросы, контекст и аудио передаются PlusVibeAPI для обработки. В режиме поиска туда же отправляется сформулированный моделью поисковый запрос. '
    'В PostgreSQL: Telegram ID и настройки, до 6 последних пар реплик на каждую текстовую модель примерно до 7 дней; метаданные попыток и ID заданий — около 30 дней. '
    'Аудио и изображения в базе не сохраняются. Расшифровка в текстовом режиме становится репликой. /clear удаляет историю диалогов из БД бота, но не сообщения Telegram, резервные копии и данные провайдера. Не отправляйте конфиденциальные данные.')

async def show(event,screen):
    text,kb = screen
    if isinstance(event,Message):
        return await event.answer(text,reply_markup=kb)
    try:
        await event.message.edit_text(text,reply_markup=kb)
    except TelegramBadRequest as exc:
        if 'message is not modified' not in str(exc).lower():
            await event.message.answer(text,reply_markup=kb)
