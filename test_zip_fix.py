import io,os,unittest,zipfile
from types import SimpleNamespace
from unittest.mock import AsyncMock,patch,Mock
import main,media,projects
from provider import Usage,Notice

class FixTests(unittest.IsolatedAsyncioTestCase):
    async def test_tree_retry(self):
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w') as z:
            z.writestr('app/main.py','print(2)')
        raw=buf.getvalue()
        bot=SimpleNamespace(download=AsyncMock(side_effect=[TimeoutError(),io.BytesIO(raw)]))
        msg=SimpleNamespace(photo=None,document=SimpleNamespace(file_name='project.zip',file_size=len(raw)),bot=bot)
        with patch('projects.asyncio.sleep',new_callable=AsyncMock):
            images,docs=await projects.load_zip([msg],media)
        self.assertEqual(bot.download.await_count,2)
        session=Mock()
        client=main.Client(session,'fake',output=4096)
        client.project=True
        result=await client.chat('gpt-6-luna',{},[],media.content('@tree',images,docs),'off',Usage())
        session.post.assert_not_called()
        self.assertIn('app/main.py',result)
        self.assertIn(projects.VERSION,result)

    async def test_paid_call_not_repeated(self):
        session=Mock()
        session.post.side_effect=TimeoutError()
        client=main.DeveloperClient(session,'fake',output=4096)
        client.project=True
        req=projects.Input('Проверь',[{'project':[['a.py','x=1']]}],[])
        with patch.dict(os.environ,{'PROJECT_MODEL_TIMEOUT':'333'}):
            with self.assertRaisesRegex(Notice,'анализ проекта моделью'):
                await client.chat('gpt-6-luna',{},[],req,'off',Usage())
        self.assertEqual(session.post.call_count,1)
        self.assertEqual(session.post.call_args.kwargs['timeout'].sock_read,333)
        self.assertNotIn('max_tokens',session.post.call_args.kwargs['json'])

    def test_astra_reference(self):
        client=main.DeveloperClient(None,'fake',output=4096)
        payload=projects.make_payload(client,projects.ASTRA,{'effort':'default'},[])
        self.assertEqual(payload['max_completion_tokens'],128000)
        self.assertNotIn('max_tokens',payload)
        self.assertTrue(payload['stream'])
        self.assertEqual(payload['reasoning_effort'],'high')
