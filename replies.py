"""NeuroHub 1.1.2: chat output and per-answer exports, independent of model history."""
import asyncio
import io
import logging
import re
import secrets
import time
import unicodedata
from contextlib import suppress
from aiogram.types import InlineKeyboardButton as B, InlineKeyboardMarkup as K, BufferedInputFile, LinkPreviewOptions
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramRetryAfter
from formats import public, pdf
from provider import Notice

SCHEMA = '''
CREATE TABLE IF NOT EXISTS nh_exports (
    token text PRIMARY KEY,
    uid bigint NOT NULL REFERENCES nh_users(uid) ON DELETE CASCADE,
    model text NOT NULL,
    body text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS nh_exports_owner_idx ON nh_exports(uid,model,created_at DESC);
CREATE INDEX IF NOT EXISTS nh_exports_age_idx ON nh_exports(created_at);
'''
FORMATS=('pdf','docx','txt')
TTL="created_at > now() - interval '7 days'"
INFO='Полные текстовые ответы для экспорта доступны до 7 дней. /new удаляет их для текущей модели, /clear — для всех. Копии в Telegram не удаляются.'
FILE_HELP='Под текстовым ответом нажмите «💾 Сохранить ответ», затем выберите PDF, Word или TXT. В файл попадёт весь ответ, даже если он пришёл частями. Для последнего ответа текущей модели: /save pdf, /save docx, /save txt.'

def split_text(text,limit=3800):
    # Count UTF-16 units conservatively. Do not strip indentation or consume separators.
    if limit<8:
        raise ValueError('limit')
    start=0
    n=len(text)
    while start<n:
        end=start
        units=0
        while end<n:
            cost=1+(ord(text[end])>65535)
            if units+cost>limit:
                break
            end+=1
            units+=cost
        if end<n:
            floor=start+int((end-start)*0.55)
            for sep in ('\n\n','\n','. ','! ','? ','; ',' '):
                pos=text.rfind(sep,floor,end)
                if pos>=floor:
                    end=pos+len(sep)
                    break
            original=end
            while end>start+1 and (unicodedata.combining(text[end]) or ord(text[end]) in (8205,65039) or ord(text[end-1])==8205):
                end-=1
            if end==start+1:
                end=original
        yield text[start:end]
        start=end

def keyboard(key,expanded=False):
    def btn(label,op):
        return B(text=label,callback_data='export:'+op+':'+key)
    if not expanded:
        return K(inline_keyboard=[[btn('💾 Сохранить ответ','open')]])
    return K(inline_keyboard=[[btn('📕 PDF','pdf'),btn('📘 Word','docx'),btn('📄 TXT','txt')],[btn('▴ Свернуть','close')]])

def parse_callback(data):
    match=re.fullmatch('export:(open|close|pdf|docx|txt):([0-9a-f]{32})',data or '')
    return match.groups() if match else (None,None)

def make_file(fmt,body):
    if fmt not in FORMATS or not body.strip():
        raise ValueError('format')
    if fmt=='txt':
        return body.encode('utf-8')
    # Remove XML-disallowed controls from Office/PDF only. Never clean_fence() an answer.
    clean=''.join(c for c in body if c in ('\t','\n','\r') or ord(c)>=32 and ord(c) not in (65534,65535))
    out=io.BytesIO()
    if fmt=='pdf':
        pdf(clean,out)
    else:
        from docx import Document
        doc=Document()
        code=False
        for line in clean.split('\n'):
            if line.strip().startswith('```'):
                code=not code
                doc.add_paragraph(line,style='No Spacing')
            elif not code and line.startswith(('# ','## ','### ')):
                title=line.split(' ',1)
                doc.add_heading(title[1],level=len(title[0]))
            else:
                p=doc.add_paragraph(style='No Spacing' if code else 'Normal')
                r=p.add_run(line)
                if code:
                    r.font.name='Courier New'
        doc.save(out)
    return out.getvalue()

async def retry(call,*args,**kwargs):
    for attempt in range(4):
        try:
            return await call(*args,**kwargs)
        except TelegramRetryAfter as e:
            if attempt==3 or e.retry_after>120:
                raise
            await asyncio.sleep(e.retry_after+0.35)

class Replies:
    def __init__(self,pool):
        self.pool=pool
        self.exporting=set()
        self.lock=asyncio.Lock()
        self.next_cleanup=0

    async def install(self):
        async with self.pool.acquire() as conn,conn.transaction():
            await conn.execute('SELECT pg_advisory_xact_lock(38720262)')
            await conn.execute(SCHEMA)
        await self.cleanup()

    async def cleanup(self):
        if time.monotonic()>=self.next_cleanup:
            await self.pool.execute("DELETE FROM nh_exports WHERE created_at <= now() - interval '7 days'")
            self.next_cleanup=time.monotonic()+3600

    async def clear(self,uid,model=None):
        async with self.pool.acquire() as conn,conn.transaction():
            for table in ('nh_turns','nh_exports'):
                if model is None:
                    await conn.execute('DELETE FROM '+table+' WHERE uid=$1',uid)
                else:
                    await conn.execute('DELETE FROM '+table+' WHERE uid=$1 AND model=$2',uid,model)

    async def send(self,m,uid,model,text):
        body=public(text).replace(chr(0),'')
        if not body.strip():
            raise Notice('Модель не вернула текст.')
        key=secrets.token_hex(16)
        try:
            await self.pool.execute('INSERT INTO nh_exports(token,uid,model,body) VALUES($1,$2,$3,$4)',key,uid,model,body)
        except Exception as exc:
            logging.error('export cache: %s',type(exc).__name__)
            key=None
        parts=[p for p in split_text(body) if p.strip()]
        for i,part in enumerate(parts,1):
            if i>1:
                await asyncio.sleep(1.1)
            label=f'· {i}/{len(parts)} ·\n\n' if len(parts)>1 else ''
            kb=keyboard(key) if key and i==len(parts) else None
            await retry(m.answer,label+part,parse_mode=None,link_preview_options=LinkPreviewOptions(is_disabled=True),reply_markup=kb)
        if not key:
            await m.answer('Ответ показан в чате, но сохранить его для экспорта сейчас не удалось.')

    async def download(self,m,uid,fmt,body):
        if uid in self.exporting:
            raise Notice('Предыдущий файл ещё создаётся.')
        self.exporting.add(uid)
        try:
            async with self.lock:
                raw=await asyncio.to_thread(make_file,fmt,body)
            await retry(m.answer_document,BufferedInputFile(raw,filename='NeuroHub-answer.'+fmt),caption='💾 Ответ · '+('Word' if fmt=='docx' else fmt.upper()),request_timeout=120)
        except Exception as exc:
            logging.warning('export %s: %s',fmt,type(exc).__name__)
            raise Notice('Не удалось отправить документ. Попробуйте ещё раз или выберите TXT.') from None
        finally:
            self.exporting.discard(uid)

    async def latest(self,m,uid,model,fmt):
        if fmt not in FORMATS:
            raise Notice('Укажите формат: /save pdf, /save word или /save txt.')
        body=await self.pool.fetchval('SELECT body FROM nh_exports WHERE uid=$1 AND model=$2 AND '+TTL+' ORDER BY created_at DESC LIMIT 1',uid,model)
        if not body:
            # Compatibility for short pre-upgrade answers only. Never export a cut-off prefix.
            body=await self.pool.fetchval('SELECT answer FROM nh_turns WHERE uid=$1 AND model=$2 AND '+TTL+' ORDER BY id DESC LIMIT 1',uid,model)
            if not body or len(body)>=5000 or body.startswith('[Файл:'):
                raise Notice('Нет сохранённого полного ответа у этой модели. Отправьте новый вопрос.')
            body=public(body)
        await self.download(m,uid,fmt,body)

    async def callback(self,event,uid):
        op,key=parse_callback(event.data)
        m=event.message
        if not op or uid!=event.from_user.id or uid!=m.chat.id:
            return await event.answer('Недоступно',show_alert=True)
        try:
            field='body' if op in FORMATS else 'token'
            value=await self.pool.fetchval('SELECT '+field+' FROM nh_exports WHERE uid=$1 AND token=$2 AND '+TTL,uid,key)
            if not value:
                return await event.answer('Ответ удалён или срок хранения истёк.',show_alert=True)
            if op in ('open','close'):
                await event.answer()
                try:
                    await m.edit_reply_markup(reply_markup=keyboard(key,op=='open'))
                except TelegramBadRequest as err:
                    if 'message is not modified' not in str(err).lower():
                        raise
                return
            if uid in self.exporting:
                return await event.answer('Файл уже создаётся.')
            await event.answer('Готовлю документ…')
            await self.download(m,uid,op,value)
        except Notice as exc:
            await m.answer(str(exc))
        except Exception as exc:
            logging.warning('export callback: %s',type(exc).__name__)
            with suppress(TelegramAPIError):
                await m.answer('Не удалось открыть экспорт. Попробуйте позже.')
