"""NeuroHub 1.1.1. Replace main.py ONLY on top of the 1.1 update.
DEV_ID: one numeric Telegram user ID. Does not grant access by itself.
DEV_UNCAP_OUTPUT=1: omit the local chat max_tokens for this ID only.
No migration. Uses the existing 1.0 storage and 1.1 media, formats and ui.
"""
import asyncio
import logging
import os
import time
from contextlib import suppress

import aiohttp
from aiogram import Bot, Dispatcher
from aiogram.types import Message, CallbackQuery, BotCommand, BufferedInputFile
from aiogram.exceptions import TelegramAPIError

import storage as db
import ui
import media
from catalog import TEXT, NAMES, settings, options, valid, web_mode
from formats import public, infer, render, FORMATS, ALIASES
from provider import Usage, Notice

COMMANDS = [('start','Меню'),('models','Модели'),('settings','Настройки'),('new','Новый диалог'),('files','Работа с файлами'),('save','Выгрузить ответ: /save pdf'),('cancel','Убрать вложения'),('web','Вопрос с поиском'),('noweb','Вопрос без поиска'),('last','Последняя картинка'),('clear','Очистить все диалоги'),('privacy','О данных'),('help','Помощь'),('id','Мой ID')]


def dev_id():
    raw = os.getenv('DEV_ID','').strip()
    if not raw or raw == '0':
        return 0
    if not raw.isascii() or not raw.isdecimal() or len(raw)>19 or not 0<int(raw)<2**63:
        logging.warning('Invalid DEV_ID. Developer mode disabled; expected one numeric Telegram user ID.')
        return 0
    return int(raw)


class DeveloperClient(media.Client):
    async def request(self,path,**kwargs):
        if path=='/v1/chat/completions' and kwargs.get('payload') is not None:
            kwargs['payload']=dict(kwargs['payload'])
            kwargs['payload'].pop('max_tokens',None)
        return await super().request(path,**kwargs)


async def reserve(pool, owner, uid, mid, model, kind, voice):
    # No schema changes. The original quota logic remains active if DEV_ID is unset.
    if not owner:
        return await db.reserve(pool,uid,mid,model,kind,voice)
    async with pool.acquire() as c, c.transaction():
        if uid!=owner:
            per=db.number('DAILY_TEXT',30) if kind=='text' else db.number('DAILY_IMAGE',3)
            await c.execute('SELECT pg_advisory_xact_lock(38720261)')
            row=await c.fetchrow('''SELECT count(*) AS total,
                count(*) FILTER (WHERE uid=$1 AND kind=$2) AS personal
                FROM nh_requests WHERE created_at>=CURRENT_DATE AND uid<>$3''',uid,kind,owner)
            if row['total']>=db.number('DAILY_TOTAL',100) or row['personal']>=per:
                return 'Дневной лимит исчерпан. Обновление в 00:00 UTC.'
        # Preserve logging and duplicate protection even for the developer.
        ok=await c.fetchval('''INSERT INTO nh_requests(uid,mid,model,kind,voice)
            VALUES ($1,$2,$3,$4,$5) ON CONFLICT DO NOTHING RETURNING true''',uid,mid,model,kind,voice)
        if not ok:
            return 'Это сообщение уже принято.'


async def send_text(m,text):
    text=public(text)
    if len(text)>12000:
        return await m.answer_document(BufferedInputFile(text.encode(),filename='answer.txt'),caption='Полный ответ')
    while text:
        end=min(len(text),3500)
        if end<len(text):
            cut=max(text.rfind('\n',0,end),text.rfind(' ',0,end))
            if cut>1500:
                end=cut
        await m.answer(text[:end],disable_web_page_preview=True)
        text=text[end:].lstrip()
        if text:
            await asyncio.sleep(1)


async def attachment(m,fmt,body):
    try:
        raw=await asyncio.to_thread(render,fmt,body)
    except Exception as exc:
        logging.warning('render %s: %s',fmt,type(exc).__name__)
        raise Notice('Файл не сформирован: модель вернула неполный или неподходящий формат. Упростите задание.') from None
    await m.answer_document(BufferedInputFile(raw,filename='NeuroHub.'+fmt),caption='Готово · '+fmt.upper())


class Albums:
    def __init__(self):
        self.groups={}
        self.closed={}

    def add(self,key,m):
        now=time.monotonic()
        if self.closed.get(key,0)>now:
            return False
        rows=self.groups.setdefault(key,{})
        rows[m.message_id]=m
        return True

    def take(self,key):
        rows=self.groups.pop(key,{})
        self.closed[key]=time.monotonic()+600
        return [rows[n] for n in sorted(rows)]


class App:
    def __init__(self,pool,http):
        self.pool,self.http=pool,http
        self.allowed={int(x.strip()) for x in os.getenv('ALLOWED_IDS','').split(',') if x.strip()}
        self.public=os.getenv('PUBLIC_ACCESS','0')=='1'
        self.owner=dev_id()
        self.uncap=os.getenv('DEV_UNCAP_OUTPUT','0').strip()=='1'
        if self.owner and not self.public and self.owner not in self.allowed:
            logging.warning('DEV_ID not in ALLOWED_IDS: developer mode inactive for closed access.')
            self.owner=0
        self.busy=set()
        self.slots=asyncio.Semaphore(db.number('MAX_PARALLEL',4))
        self.cooldown={}
        self.pending={}
        self.albums=Albums()
        self.timers={}
        self.tasks=set()
        self.late=set()

    def developer(self,uid):
        return bool(self.owner and uid==self.owner)

    def client(self,uid,fmt=None):
        cls=DeveloperClient if self.developer(uid) and self.uncap else media.Client
        limit=db.number('MAX_FILE_OUTPUT',8192) if fmt else db.number('MAX_OUTPUT',4096)
        return cls(self.http,os.environ['PLUSVIBE_API_KEY'],limit,fmt)

    def dev_status(self):
        limit='не передаётся (действуют правила модели)' if self.uncap else 'включён (MAX_OUTPUT, MAX_FILE_OUTPUT)'
        return ('🛠 NeuroHub 1.1.1 · режим разработчика\n'
                'Дневные квоты текста и изображений: выключены\n'
                'Общий дневной лимит: не применяется\n'
                'Пауза между запросами: выключена\n'
                'max_tokens: '+limit+'\n'
                'Защита от дублей и ограничения ресурсов сохранены. Вызовы API платные.')

    async def sweep(self):
        while True:
            await asyncio.sleep(30)
            now=time.monotonic()
            self.pending={k:v for k,v in self.pending.items() if v[0]>now}
            self.albums.closed={k:v for k,v in self.albums.closed.items() if v>now}
            self.late.intersection_update(self.albums.closed)
            self.cooldown={k:v for k,v in self.cooldown.items() if v>now}

    async def flush(self,key):
        await asyncio.sleep(2.3)
        self.timers.pop(key,None)
        batch=self.albums.take(key)
        if batch:
            await self.dispatch(batch[0],batch)

    async def handle(self,event):
        cb=isinstance(event,CallbackQuery)
        m=event.message if cb else event
        if not isinstance(m,Message) or m.chat.type!='private' or not event.from_user:
            return
        uid=event.from_user.id
        if uid!=m.chat.id:
            return
        if not cb and (m.text or '').strip()=='/id':
            return await m.answer('Ваш Telegram ID: '+str(uid))
        if not self.public and uid not in self.allowed:
            if cb:
                return await event.answer('Закрытое тестирование',show_alert=True)
            return await m.answer('Сейчас идёт закрытое тестирование. Ваш Telegram ID: '+str(uid))
        if not cb and (m.text or '').strip()=='/dev':
            return await m.answer(self.dev_status() if self.developer(uid) else 'Режим разработчика не активен для этого аккаунта.')
        if not cb and m.media_group_id:
            key=(uid,m.media_group_id)
            if not self.albums.add(key,m):
                if key not in self.late:
                    self.late.add(key)
                    await m.answer('Часть альбома пришла с задержкой и не вошла в запрос. Второй запрос не создавался.')
                return
            old=self.timers.get(key)
            if old:
                old.cancel()
            t=asyncio.create_task(self.flush(key))
            self.timers[key]=t
            self.tasks.add(t)
            t.add_done_callback(self.tasks.discard)
            return
        if not cb and (m.text or '').strip()=='/cancel':
            for key in list(self.timers):
                if key[0]==uid:
                    self.timers.pop(key).cancel()
                    self.albums.take(key)
            self.pending.pop(uid,None)
            return await m.answer('Отложенные вложения убраны. Уже запущенные задания не отменяются.')
        if not cb and (m.text or m.voice):
            waits=[t for k,t in self.timers.items() if k[0]==uid]
            if waits:
                await asyncio.sleep(2.6)
                if any(k[0]==uid for k in self.timers):
                    return await m.answer('Альбом ещё загружается. Дождитесь подтверждения и повторите задание.')
        await self.dispatch(event,[])

    async def dispatch(self,event,batch):
        cb=isinstance(event,CallbackQuery)
        m=event.message if cb else event
        uid=event.from_user.id
        if uid in self.busy:
            msg='Сначала дождитесь предыдущего ответа, затем повторите сообщение.'
            return await event.answer(msg) if cb else await m.answer(msg)
        self.busy.add(uid)
        try:
            if cb:
                with suppress(TelegramAPIError):
                    await event.answer()
            await self.route(event,m,uid,cb,batch)
        except Notice as exc:
            with suppress(TelegramAPIError):
                await m.answer(public(str(exc)))
        except Exception as exc:
            logging.error('handler: %s',type(exc).__name__)
            with suppress(TelegramAPIError):
                await m.answer('Не удалось завершить операцию. Для картинки проверьте /last перед новым запросом.')
        finally:
            self.busy.discard(uid)

    async def route(self,event,m,uid,cb,batch):
        model,saved=await db.profile(self.pool,uid)
        items=batch or ([m] if not cb and (m.photo or m.document) else [])
        text='' if cb else ('\n'.join(x.caption.strip() for x in items if x.caption) if items else (m.text or '')).strip()
        cmd,override,fmt='',None,None
        if text.startswith('/'):
            parts=text.split(maxsplit=1)
            cmd=parts[0].split('@')[0].lower()
            text=parts[1].strip() if len(parts)>1 else ''
        actions={'/start':'home','/models':'home','/settings':'prefs','/new':'reset','/clear':'clear','/files':'files','/help':'help','/privacy':'privacy','/last':'last','/save':'save','/id':'profile'}
        if cmd in ('/web','/noweb'):
            if model not in TEXT or not text:
                raise Notice('Выберите текстовую модель и добавьте вопрос после команды.')
            override='on' if cmd=='/web' else 'off'
        elif cmd and cmd[1:] in (*FORMATS,'word','excel'):
            fmt=ALIASES.get(cmd[1:],cmd[1:])
            if not text:
                raise Notice('Добавьте задание после команды, например /pdf Составь план проекта.')
        elif cmd and cmd not in actions:
            raise Notice('Неизвестная команда. Список: /help')
        act=(event.data or '') if cb else actions.get(cmd,'')
        if act=='home':
            msg,kb=ui.menu(model)
            return await ui.show(event,(msg.replace('NeuroHub · 1.1\n','NeuroHub · 1.1.1\n'),kb))
        if act in ('texts','images'):
            return await ui.show(event,ui.models(model,act))
        if act in ('help','privacy','files'):
            return await ui.show(event,({'help':ui.HELP,'privacy':ui.PRIVACY,'files':ui.FILES}[act],ui.back()))
        if act=='profile':
            desc=f'Профиль · {uid}\nМодель: {NAMES[model]}\nВалюта: Токен\nВ версии 1.1.1 платежи отключены.'
            if self.developer(uid):
                desc+='\n🛠 Разработчик · /dev'
            return await ui.show(event,(desc,ui.back()))
        if act in ('reset','clear'):
            self.pending.pop(uid,None)
            if act=='clear':
                await self.pool.execute('DELETE FROM nh_turns WHERE uid=$1',uid)
                return await ui.show(event,('История всех диалогов удалена из базы бота.',ui.back()))
            if model in TEXT:
                await self.pool.execute('DELETE FROM nh_turns WHERE uid=$1 AND model=$2',uid,model)
            return await ui.show(event,('Новый запрос · '+NAMES[model],ui.back()))
        if act.startswith('pick|'):
            model=act.split('|',1)[1]
            if model not in NAMES:
                raise Notice('Откройте /models заново.')
            await db.save(self.pool,uid,model,saved)
            act='prefs'
        if act.startswith('set|'):
            p=act.split('|')
            if len(p)!=4 or p[1]!=model or p[3] not in options(model).get(p[2],[]):
                raise Notice('Это меню устарело. Откройте /settings.')
            cfg=settings(model,saved)|{p[2]:p[3]}
            if not valid(model,cfg):
                raise Notice('21:9 доступно только в 1K.')
            saved[model]=cfg
            await db.save(self.pool,uid,model,saved)
            act='prefs'
        if act=='prefs':
            return await ui.show(event,ui.prefs(model,saved))
        if cb:
            raise Notice('Откройте /start заново.')
        if act not in ('last','save'):
            if not items and not m.voice and not text:
                raise Notice('Отправьте текст, голосовое, фото или документ. /files')
            if m.voice and (m.voice.duration>180 or (m.voice.file_size or 0)>8000000):
                raise Notice('Голосовое должно быть до 3 минут и до 8 МБ.')
            if not items and m.reply_to_message and (m.reply_to_message.photo or m.reply_to_message.document):
                items=[m.reply_to_message]
            waiting=self.pending.get(uid)
            if waiting and waiting[0]>time.monotonic():
                items=list({x.message_id:x for x in [*waiting[1],*items]}.values())
            media.validate(items)
            if items and not text and not m.voice:
                self.pending[uid]=(time.monotonic()+600,items)
                return await m.answer(f'📎 Вложений: {len(items)}. Теперь напишите задание одним сообщением. Время ожидания — 10 минут. Убрать: /cancel')
            if items and override=='on':
                raise Notice('Поиск в интернете для вложений отключён. Отправьте задание без /web.')
            if model not in TEXT and (fmt or any(media.spec(x)[1] not in media.PIC for x in items)):
                raise Notice('Для документов выберите текстовую модель в /models и отправьте задание с файлом.')
        if not self.developer(uid):
            now=time.monotonic()
            if self.cooldown.get(uid,0)>now:
                raise Notice('Подождите несколько секунд и повторите запрос.')
            self.cooldown[uid]=now+3
            if self.slots.locked():
                raise Notice('Все места заняты. Попробуйте чуть позже.')
        # Developer waits for a free slot rather than skipping the server's memory guard.
        async with self.slots:
            if act=='last':
                row=await self.pool.fetchrow('''SELECT model,job_id,mid FROM nh_requests WHERE uid=$1 AND job_id IS NOT NULL ORDER BY created_at DESC LIMIT 1''',uid)
                if not row:
                    raise Notice('Сохранённых заданий нет.')
                url=await self.client(uid).result(row['job_id'])
                if not url:
                    raise Notice('Изображение пока не готово. Проверьте /last позже.')
                await media.deliver(m,url,row['model'])
                await self.pool.execute('UPDATE nh_requests SET status=$3 WHERE uid=$1 AND mid=$2',uid,row['mid'],'sent')
                return
            if act=='save':
                fmt=ALIASES.get(text.lower(),text.lower())
                if fmt not in ('pdf','docx','txt'):
                    raise Notice('Пример: /save pdf, /save txt или /save docx.')
                hist=await db.history(self.pool,uid,model)
                if not hist or len(hist[-1]['content'])>=5000 or hist[-1]['content'].startswith('[Файл:'):
                    raise Notice('Нет полного текстового ответа в истории. Используйте /pdf или /docx с заданием.')
                return await attachment(m,fmt,hist[-1]['content'])
            await self.process(m,uid,model,saved,text,override,fmt,items)

    async def process(self,m,uid,model,saved,text,override,fmt,items):
        editing=model not in TEXT
        kind='image' if editing else 'text'
        cfg=settings(model,saved)
        selected=model
        if not editing and model not in ui.VISION and any(media.spec(x)[1] in media.PIC for x in items):
            model=ui.FALLBACK
            cfg=settings(model,saved)
        mid=m.message_id
        issue=await reserve(self.pool,self.owner,uid,mid,model,kind,bool(m.voice))
        if issue:
            raise Notice(issue)
        self.pending.pop(uid,None)
        usage=Usage()
        state,progress,job='failed',None,None
        try:
            progress=await m.answer('⏳ '+NAMES[model]+(f' · вложений: {len(items)}' if items else '')+'…')
            async with asyncio.timeout(440):
                if m.voice:
                    f=await m.bot.download(m.voice)
                    text=await self.client(uid).transcribe(f.read())
                if not text or len(text)>4096:
                    raise Notice('Пришлите задание от 1 до 4096 символов.')
                images,docs=await media.load(items,editing)
                if not editing:
                    fmt=fmt or infer(text)
                    api=self.client(uid,fmt)
                    ctx=await db.history(self.pool,uid,selected)
                    mode='off' if items or fmt else web_mode(text,cfg['web'],override)
                    if fmt and override=='on':
                        raise Notice('Сначала выполните поиск отдельно, затем используйте /save pdf, /save docx или /save txt.')
                    result=await api.chat(model,cfg,ctx,media.content(text,images,docs),mode,usage)
                    result=public(result)
                    if fmt:
                        if api.truncated:
                            raise Notice('Модель не завершила файл в пределах лимита. Уменьшите объём задания.')
                        await attachment(m,fmt,result)
                        result='[Файл: '+fmt+']'
                    else:
                        await send_text(m,result)
                    state='sent'
                    question=('[Вложения: '+str(len(items))+'] ' if items else '')+text
                    await db.remember(self.pool,uid,selected,public(question),result)
                else:
                    api=self.client(uid)
                    job=await api.create(model,cfg,text,images)
                    await self.pool.execute('UPDATE nh_requests SET job_id=$3 WHERE uid=$1 AND mid=$2',uid,mid,job)
                    state='submitted'
                    url=await api.result(job,wait=True)
                    if not url:
                        raise Notice('Задание ещё выполняется. Позже отправьте /last — без повторного заказа.')
                    await media.deliver(m,url,model)
                    state='sent'
        except (TimeoutError,aiohttp.ClientError):
            raise Notice('Связь прервалась. '+('Проверьте /last.' if job else 'Автоповтора не было.')) from None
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
    pool=await db.connect()
    logging.info('PostgreSQL ready')
    gc=asyncio.create_task(db.cleanup(pool))
    try:
        async with aiohttp.ClientSession() as session, Bot(token=os.environ['BOT_TOKEN']).context() as bot:
            app=App(pool,session)
            sweep=asyncio.create_task(app.sweep())
            try:
                dp=Dispatcher()
                dp.message.register(app.handle)
                dp.callback_query.register(app.handle)
                await asyncio.sleep(3)
                await bot.delete_webhook(drop_pending_updates=False)
                await bot.set_my_commands([BotCommand(command=k,description=v) for k,v in COMMANDS])
                logging.info('NeuroHub 1.1.1: polling, public=%s, allowed=%d, developer=%s',app.public,len(app.allowed),bool(app.owner))
                await dp.start_polling(bot,close_bot_session=False,allowed_updates=['message','callback_query'])
            finally:
                work=[sweep,*app.tasks]
                for t in work:
                    t.cancel()
                await asyncio.gather(*work,return_exceptions=True)
    finally:
        gc.cancel()
        with suppress(asyncio.CancelledError):
            await gc
        await pool.close()


if __name__=='__main__':
    try:
        asyncio.run(main())
    except Exception as exc:
        logging.error('Startup/runtime: %s',type(exc).__name__)
        raise SystemExit(1) from None
