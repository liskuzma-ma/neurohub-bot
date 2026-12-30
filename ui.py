from aiogram.types import InlineKeyboardButton as B, InlineKeyboardMarkup, Message
from aiogram.exceptions import TelegramBadRequest
from catalog import NAMES,TEXT,PICTURES,FIELDS,LABEL,FLASH,M4,options,settings,valid

VISION = {m for m in TEXT if m not in {M4,'gpt-6.3-astra'}}
FALLBACK = 'gpt-6.2-sol'

def button(text,data):
    return B(text=text,callback_data=data)

def keyboard(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)

def back():
    return keyboard([[button('← Меню','home')]])

def menu(model):
    rows = [[button('💬 Текст и анализ','texts'),button('🎨 Изображения','images')],
            [button('⚙️ Настройки','prefs'),button('🆕 Новый чат','reset')],
            [button('📎 Файлы','files'),button('👤 Профиль','profile')],
            [button('❔ Помощь','help'),button('🔐 Данные','privacy')]]
    hint = 'Отправьте вопрос, фото, альбом или файл.' if model in TEXT else 'Текст — новая картинка. Фото с заданием — редактирование.'
    if model in TEXT and model not in VISION:
        hint += ' Для фото автоматически используется GPT-6.2 Sol.'
    return ('NeuroHub · 1.1\n\nВыбрано: '+NAMES[model]+'\n'+hint+'\n\nЗадание можно написать в подписи или следующим сообщением. Не отправляйте секреты. /privacy',keyboard(rows))

def models(model,group):
    items = TEXT if group=='texts' else PICTURES
    buttons = [button(('✓ ' if key==model else '')+title,'pick|'+key) for key,title in items.items()]
    return 'Выберите модель',keyboard([buttons[i:i+2] for i in range(0,len(buttons),2)]+[[button('← Меню','home')]])

def prefs(model,saved):
    cfg = settings(model,saved)
    lines = [NAMES[model], '']
    if model==FLASH:
        lines.append('🧠 Thinking всегда включён.')
    elif model==M4:
        lines.append('🧠 Глубина рассуждений не настраивается.')
    elif model in TEXT:
        lines.append('🧠 Стандарт — глубину выбирает модель.')
    else:
        lines.append('Для правки отправьте фото с заданием. Альбом — одна работа: первое фото основное, остальные образцы. Без фото создаётся новая картинка.')
    if model in TEXT and model not in VISION:
        lines.append('Фото обрабатывает GPT-6.2 Sol. Выбор модели для обычного текста не меняется.')
    rows = []
    for key,vals in options(model).items():
        lines.append(FIELDS[key]+': '+LABEL.get(cfg[key],cfg[key]).replace('Стандарт API','Стандарт'))
        choices = []
        for val in vals:
            if not valid(model,cfg | {key:val}):
                continue
            title = LABEL.get(val,val).replace('Стандарт API','Стандарт')
            title = {'quality':'✨ ','complexity':'🧩 '}.get(key,'')+title
            choices.append(button(('✓ ' if cfg[key]==val else '')+title,'set|'+model+'|'+key+'|'+val))
        width = 4 if key=='aspect_ratio' else 2 if key in ('effort','background') else 3
        rows.extend(choices[i:i+width] for i in range(0,len(choices),width))
    if model in TEXT:
        lines.append('Поиск для одного вопроса: /web или /noweb. Для вложений поиск отключён.')
    elif 'tier' in cfg:
        lines.append('Flare — скорость, Sunburst — точность. 21:9 только в 1K.')
    lines.append('Изменения сохраняются сразу.')
    rows.append([button('← Модели','texts' if model in TEXT else 'images'),button('Готово ✓','home')])
    return '\n'.join(lines),keyboard(rows)

FILES = '''📎 Файлы и альбомы
В текстовом режиме пришлите фото, ZIP, PY, DOCX, PDF, XLSX или TXT с вопросом. Без подписи добавьте задание в течение 10 минут. /cancel снимает вложения.

Чтобы получить файл, укажите формат в задании или используйте:
/pdf Составь памятку
/docx Подготовь письмо
/xlsx Составь план расходов
/py Напиши конвертер единиц
/zip Собери проект с README
/txt Напиши список дел

Для выгрузки последнего текстового ответа без новой генерации: /save pdf, /save docx или /save txt.

PDF читается по текстовому слою; для скана отправьте фото. Word — DOCX. Перед отправкой удалите секреты.'''
HELP = '''/models — выбрать модель
/settings — настройки
/new — новый диалог
/clear — очистить все диалоги
/files — файлы и форматы
/cancel — убрать отложенные вложения
/web вопрос — искать в интернете
/noweb вопрос — без поиска
/last — последняя картинка
/id — ваш ID
/privacy — об обработке данных

Голосовые до 3 минут. Альбом отправляйте одной группой. В графическом режиме фото с подписью запускает правку. Можно ответить на одно фото сообщением с заданием.'''
PRIVACY = '''Для выполнения задания вопросы, контекст, изображения, извлечённый текст и голос передаются внешним сервисам ИИ. При редактировании сервис может создавать доступные по ссылке копии фото. Не присылайте секреты и конфиденциальные данные.

База бота хранит ID и настройки, до 6 пар реплик на модель около 7 дней, технические записи около 30 дней. Ответы могут содержать выдержки из вложений. Сами загруженные файлы в БД не записываются. Для файлов без задания временно хранятся ссылки Telegram в памяти процесса. /clear удаляет диалоги из БД бота, но не сообщения Telegram, резервные копии и записи внешних сервисов.'''

async def show(event,screen):
    text,kb = screen
    if isinstance(event,Message):
        return await event.answer(text,reply_markup=kb)
    try:
        await event.message.edit_text(text,reply_markup=kb)
    except TelegramBadRequest as exc:
        if 'message is not modified' not in str(exc).lower():
            await event.message.answer(text,reply_markup=kb)
