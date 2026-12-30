import asyncio
from contextlib import suppress
import logging
import os
import time
import aiohttp
from aiogram import Bot, Dispatcher
from aiogram.types import Message, CallbackQuery, BotCommand, InlineKeyboardButton, BufferedInputFile
from aiogram.exceptions import TelegramAPIError
import storage as db
import ui
from catalog import TEXT, NAMES, settings, options, valid, web_mode
from provider import PlusVibe, Usage, Notice

COMMANDS = [('start','Меню'),('models','Модели'),('settings','Настройки'),('new','Новый диалог'),
    ('web','Поиск для одного вопроса'),('noweb','Вопрос без поиска'),('last','Последняя картинка'),
    ('clear','Очистить все диалоги'),('privacy','О данных'),('help','Помощь'),('id','Мой ID')]

async def image(m,url,model):
    title = NAMES.get(model,model)
    if len(url)>1900:
        await m.answer_document(BufferedInputFile(url.encode(),filename='original-url.txt'),caption=title)
        return
    keys = ui.keyboard([[InlineKeyboardButton(text='Открыть оригинал ↗',url=url)]])
    try:
        await m.answer_photo(url,caption=title,reply_markup=keys)
    except TelegramAPIError:
        await m.answer('Изображение готово: '+title,reply_markup=keys)

async def send_text(m,text):
    if len(text)>12000:
        await m.answer_document(BufferedInputFile(text.encode(),filename='answer.txt'),caption='Полный ответ')
        return
    while text:
        end = min(len(text),3500)
        if end<len(text):
            cut = max(text.rfind('\n',0,end),text.rfind(' ',0,end))
            if cut>1500:
                end = cut
        await m.answer(text[:end],disable_web_page_preview=True)
        text = text[end:].lstrip()
        if text:
            await asyncio.sleep(1)

class App:
    def __init__(self,pool,api):
        self.pool,self.api = pool,api
        self.allowed = {int(x.strip()) for x in os.getenv('ALLOWED_IDS','').split(',') if x.strip()}
        self.public = os.getenv('PUBLIC_ACCESS','0')=='1'
        self.busy = set()
        self.slots = asyncio.Semaphore(db.number('MAX_PARALLEL',4))
        self.cooldown = {}

    async def handle(self,event):
        cb = isinstance(event,CallbackQuery)
        m = event.message if cb else event
        if not isinstance(m,Message) or m.chat.type!='private' or not event.from_user:
            return
        uid = event.from_user.id
        if uid!=m.chat.id:
            return
        if not cb and (m.text or '').strip()=='/id':
            return await m.answer('Ваш Telegram ID: '+str(uid))
        if not self.public and uid not in self.allowed:
            if cb:
                return await event.answer('Закрытое тестирование',show_alert=True)
            return await m.answer('Сейчас идёт закрытое тестирование. Ваш Telegram ID: '+str(uid))
        if uid in self.busy:
            note = 'Дождитесь завершения предыдущего запроса.'
            return await event.answer(note) if cb else await m.answer(note)
        self.busy.add(uid)
        try:
            if cb:
                with suppress(TelegramAPIError):
                    await event.answer()
            await self.route(event,m,uid,cb)
        except Notice as exc:
            await m.answer(str(exc))
        except Exception as exc:
            logging.error('handler: %s',type(exc).__name__)
            with suppress(TelegramAPIError):
                await m.answer('Не удалось завершить операцию. Для картинки проверьте /last перед новым запросом.')
        finally:
            self.busy.discard(uid)

    async def route(self,event,m,uid,cb):
        model,saved = await db.profile(self.pool,uid)
        text = (m.text or '').strip() if not cb else ''
        cmd,override = '',None
        if text.startswith('/'):
            parts = text.split(maxsplit=1)
            cmd = parts[0].split('@')[0].lower()
            text = parts[1].strip() if len(parts)>1 else ''
        actions = {'/start':'home','/models':'home','/settings':'prefs','/new':'reset','/clear':'clear',
            '/help':'help','/privacy':'privacy','/last':'last','/id':'profile'}
        if cmd in ('/web','/noweb'):
            if model not in TEXT:
                raise Notice('Для веб-поиска выберите текстовую модель в /models.')
            if not text:
                raise Notice('Добавьте вопрос после команды. Например: '+cmd+' Какова ставка ЦБ РФ?')
            override = 'on' if cmd=='/web' else 'off'
        elif cmd and cmd not in actions:
            raise Notice('Неизвестная команда. Список: /help')
        act = (event.data or '') if cb else actions.get(cmd,'')
        back = ui.keyboard([[ui.button('← Меню','home')]])
        if act=='home':
            return await ui.show(event,ui.menu(model))
        if act in ('texts','images'):
            return await ui.show(event,ui.models(model,act))
        if act in ('help','privacy'):
            return await ui.show(event,(ui.HELP if act=='help' else ui.PRIVACY,back))
        if act=='profile':
            desc = f'Профиль · {uid}\nМодель: {NAMES[model]}\nВалюта: Токен\nВ версии 1.0 покупка и списание Токенов отключены.'
            return await ui.show(event,(desc,back))
        if act in ('reset','clear'):
            if act=='clear':
                await self.pool.execute('DELETE FROM nh_turns WHERE uid=$1',uid)
                return await ui.show(event,('История всех диалогов удалена из базы бота.',back))
            if model not in TEXT:
                raise Notice('У изображений нет истории диалога. Каждая генерация независима.')
            await self.pool.execute('DELETE FROM nh_turns WHERE uid=$1 AND model=$2',uid,model)
            return await ui.show(event,('Новый чат · '+NAMES[model]+'\nНапишите вопрос.',back))
        if act.startswith('pick|'):
            model = act.split('|',1)[1]
            if model not in NAMES:
                raise Notice('Откройте /models заново.')
            await db.save(self.pool,uid,model,saved)
            act = 'prefs'
        if act.startswith('set|'):
            parts = act.split('|')
            if len(parts)!=4 or parts[1]!=model or parts[3] not in options(model).get(parts[2],[]):
                raise Notice('Это меню устарело. Откройте /settings.')
            cfg = settings(model,saved) | {parts[2]:parts[3]}
            if not valid(model,cfg):
                raise Notice('21:9 доступно только в 1K.')
            saved[model] = cfg
            await db.save(self.pool,uid,model,saved)
            act = 'prefs'
        if act=='prefs':
            return await ui.show(event,ui.prefs(model,saved))
        if cb:
            raise Notice('Откройте /start заново.')
        if act!='last':
            if not text and not m.voice:
                raise Notice('Пришлите текст или голосовое сообщение.')
            if m.voice and (m.voice.duration>180 or (m.voice.file_size or 0)>8_000_000):
                raise Notice('Голосовое должно быть до 3 минут и до 8 МБ.')
        now = time.monotonic()
        if self.cooldown.get(uid,0)>now:
            raise Notice('Подождите несколько секунд.')
        if len(self.cooldown)>1000:
            self.cooldown = {k:v for k,v in self.cooldown.items() if v>now}
        self.cooldown[uid] = now+3
        if self.slots.locked():
            raise Notice('Все места заняты. Попробуйте чуть позже.')
        async with self.slots:
            if act=='last':
                row = await self.pool.fetchrow('''SELECT model,job_id,mid FROM nh_requests WHERE uid=$1
                    AND job_id IS NOT NULL ORDER BY created_at DESC LIMIT 1''',uid)
                if not row:
                    raise Notice('Сохранённых заданий нет.')
                url = await self.api.result(row['job_id'])
                if not url:
                    raise Notice('Изображение пока не готово. Проверьте /last позже.')
                await image(m,url,row['model'])
                await self.pool.execute('UPDATE nh_requests SET status=$3 WHERE uid=$1 AND mid=$2',uid,row['mid'],'sent')
                return
            await self.process(m,uid,model,settings(model,saved),text,override)

    async def process(self,m,uid,model,cfg,text,override):
        kind = 'text' if model in TEXT else 'image'
        mid = m.message_id
        issue = await db.reserve(self.pool,uid,mid,model,kind,bool(m.voice))
        if issue:
            raise Notice(issue)
        usage = Usage()
        state,progress,job = 'failed',None,None
        try:
            progress = await m.answer('🎙 Распознаю голос…' if m.voice else '⏳ '+NAMES[model]+'…')
            async with asyncio.timeout(420):
                if m.voice:
                    f = await m.bot.download(m.voice)
                    text = await self.api.transcribe(f.read())
                    await progress.edit_text('⏳ '+NAMES[model]+'…')
                if not text or len(text)>4096:
                    raise Notice('Пришлите запрос от 1 до 4096 символов.')
                if kind=='text':
                    ctx = await db.history(self.pool,uid,model)
                    mode = web_mode(text,cfg['web'],override)
                    reply = await self.api.chat(model,cfg,ctx,text,mode,usage)
                    await send_text(m,reply)
                    state = 'sent'
                    await db.remember(self.pool,uid,model,text,reply)
                else:
                    job = await self.api.generate(model,cfg,text)
                    await self.pool.execute('UPDATE nh_requests SET job_id=$3 WHERE uid=$1 AND mid=$2',uid,mid,job)
                    state = 'submitted'
                    url = await self.api.result(job,wait=True)
                    if not url:
                        raise Notice('Задание ещё выполняется. Через минуту отправьте /last — без повторной генерации.')
                    await image(m,url,model)
                    state = 'sent'
        except (TimeoutError,aiohttp.ClientError):
            raise Notice('Связь прервалась. Запрос мог быть оплачен провайдеру. '+
                ('Проверьте /last.' if job else 'Автоповтора не было.')) from None
        finally:
            if progress:
                with suppress(TelegramAPIError):
                    await progress.delete()
            await db.finish(self.pool,uid,mid,state,usage)

async def main():
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    for key in ('BOT_TOKEN','PLUSVIBE_API_KEY','PGHOST','PGDATABASE','PGUSER','PGPASSWORD'):
        if not os.getenv(key,'').strip():
            raise SystemExit('Missing setting: '+key)
    pool = await db.connect()
    logging.info('PostgreSQL ready')
    task = asyncio.create_task(db.cleanup(pool))
    try:
        async with aiohttp.ClientSession() as session, Bot(token=os.environ['BOT_TOKEN']).context() as bot:
            api = PlusVibe(session,os.environ['PLUSVIBE_API_KEY'],db.number('MAX_OUTPUT',4096))
            app = App(pool,api)
            dp = Dispatcher()
            dp.message.register(app.handle)
            dp.callback_query.register(app.handle)
            await asyncio.sleep(3)
            await bot.delete_webhook(drop_pending_updates=False)
            await bot.set_my_commands([BotCommand(command=k,description=v) for k,v in COMMANDS])
            logging.info('NeuroHub 1.0: polling, public=%s, allowed=%d',app.public,len(app.allowed))
            await dp.start_polling(bot,close_bot_session=False,allowed_updates=['message','callback_query'])
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        await pool.close()

if __name__=='__main__':
    try:
        asyncio.run(main())
    except Exception as exc:
        logging.error('Startup/runtime: %s',type(exc).__name__)
        raise SystemExit(1) from None
