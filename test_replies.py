import io,unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from docx import Document
from pypdf import PdfReader
from replies import split_text,keyboard,parse_callback,make_file,Replies

class ReplyTests(unittest.IsolatedAsyncioTestCase):
    def test_parts(self):
        for s in ['Текст', 'Абзац.\n\n'*3555, '🚀'*8000,'x'*50001, '    x=1\n'*1800]:
            chunks=list(split_text(s))
            self.assertEqual(''.join(chunks),s)
            self.assertTrue(all(len(c.encode('utf-16-le'))<=7600 for c in chunks))

    def test_callbacks(self):
        token='2a'*16
        for opened in (False,True):
            for row in keyboard(token,opened).inline_keyboard:
                for b in row:
                    self.assertLessEqual(len(b.callback_data.encode()),64)
                    self.assertEqual(parse_callback(b.callback_data)[1],token)
        self.assertEqual(parse_callback('export:py:'+token),(None,None))

    def test_document(self):
        text='Первая часть\n'+'Середина текста. '*950+'\nПоследняя часть'
        self.assertEqual(make_file('txt',text).decode(),text)
        doc=Document(io.BytesIO(make_file('docx',text)))
        self.assertEqual(doc.paragraphs[-1].text,'Последняя часть')
        pdf=PdfReader(io.BytesIO(make_file('pdf',text)))
        self.assertIn('Последняя часть',pdf.pages[-1].extract_text())

    async def test_long_chat(self):
        pool=AsyncMock()
        msg=SimpleNamespace(answer=AsyncMock(),answer_document=AsyncMock())
        s='Блок текста. '*1500
        with patch('replies.asyncio.sleep',new_callable=AsyncMock):
            await Replies(pool).send(msg,7,'model',s)
        calls=msg.answer.await_args_list
        self.assertGreater(len(calls),3)
        self.assertTrue(all(c.kwargs['reply_markup'] is None for c in calls[:-1]))
        self.assertIsNotNone(calls[-1].kwargs['reply_markup'])
        self.assertEqual(pool.execute.await_args.args[-1],s)
        msg.answer_document.assert_not_awaited()

    async def test_expired(self):
        pool=AsyncMock()
        pool.fetchval.return_value=None
        m=SimpleNamespace(chat=SimpleNamespace(id=12),answer_document=AsyncMock())
        e=SimpleNamespace(from_user=SimpleNamespace(id=12),message=m,data='export:txt:'+'a'*32,answer=AsyncMock())
        await Replies(pool).callback(e,12)
        self.assertEqual(pool.fetchval.await_args.args[1],12)
        m.answer_document.assert_not_awaited()
        self.assertTrue(e.answer.await_args.kwargs['show_alert'])
