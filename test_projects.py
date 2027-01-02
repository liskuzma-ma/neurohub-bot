import io, json, os, zipfile, unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock,patch
import media,projects,project_reader
from provider import Usage,PlusVibe,Notice

def archive(files):
    raw=io.BytesIO()
    with zipfile.ZipFile(raw,'w',zipfile.ZIP_DEFLATED) as z:
        for name,data in files:
            z.writestr(name,data)
    return raw.getvalue()

def response(text):
    return {'choices':[{'message':{'content':text},'finish_reason':'stop'}],'usage':{'prompt_tokens':4,'completion_tokens':1}}

def large(prompt='Объясни проект'):
    return projects.Input(prompt,[{'index':1,'project':[['src/a.py','x=1\n'*10000],['src/b.py','LAST_MARKER']]}],[])

class ProjectTests(unittest.IsolatedAsyncioTestCase):
    async def test_full_pipeline(self):
        files=[(f'root/src/f{i}.py','value=42\n'*80) for i in range(140)]
        files.extend([('root/.env','DUMMY_PRIVATE'),('root/node_modules/lib/huge.js','DUMMY_DEPENDENCY'),('root/last.txt','END_MARKER')])
        raw=archive(files)
        bot=SimpleNamespace(download=AsyncMock(return_value=io.BytesIO(raw)))
        msg=SimpleNamespace(photo=None,document=SimpleNamespace(file_name='project.zip',file_size=len(raw)),bot=bot)
        images,docs=await media.load([msg],False)
        req=media.content('Объясни проект',images,docs)
        self.assertEqual(len(docs[0]['project']),141)
        self.assertGreater(sum(len(t) for p,t in docs[0]['project']),60000)
        client=media.Client(None,'fake',4096)
        with patch.dict(os.environ,{'PROJECT_BLOCK_KIB':'240'}),patch.object(PlusVibe,'chat',new_callable=AsyncMock,return_value='ok') as chat:
            await client.chat('gpt-6-luna',{},[],req,'off',Usage())
            self.assertEqual(chat.await_count,1)
            payload=chat.await_args.args[3]
            self.assertIn('END_MARKER',payload)
            self.assertIn('root/src/f0.py',payload)
            self.assertNotIn('DUMMY_PRIVATE',payload)
            self.assertNotIn('DUMMY_DEPENDENCY',payload)

    def test_large_single_source_and_unicode(self):
        s='print(123) # Пример 🐍\n'*22000
        files=project_reader.load(archive([('src/big.py',s)]))['project']
        chunks=list(projects.batches(files,32768))
        self.assertGreater(len(chunks),2)
        self.assertTrue(all(len(c.encode())<=32768 for c in chunks))
        self.assertEqual(''.join(json.loads(line)['text'] for block in chunks for line in block.split('\n') if line),s)

    def test_paths(self):
        for path in ('../secret.py','/server.py','a/../../extra.py'):
            with self.assertRaises(project_reader.ProjectError):
                project_reader.load(archive([(path,'x')]))
        self.assertTrue(projects.matches('root/src/main.py','src/'))
        self.assertTrue(projects.matches('root/src/main.py','src/main.py'))
        self.assertFalse(projects.matches('root/src2/main.py','src/'))

    async def test_no_extra_final_request(self):
        client=media.Client(None,'fake',4096)
        for prompt in ('Объясни проект','Обзор: Проверь проект'):
            usage=Usage()
            with patch.dict(os.environ,{'PROJECT_AUTO_REVIEW':'1','PROJECT_BLOCK_KIB':'32','PROJECT_MAX_BLOCKS':'8'}),patch.object(PlusVibe,'request',new_callable=AsyncMock,side_effect=[response('FIRST'),response('SECOND')]) as api:
                answer=await client.chat('gpt-6-luna',{},[],large(prompt),'off',usage)
                self.assertIn('2 из 2',answer)
                self.assertIn('FIRST',answer)
                self.assertIn('SECOND',answer)
                self.assertEqual(api.await_count,2)
                self.assertEqual(usage.input,8)

    async def test_partial_504(self):
        client=media.Client(None,'fake',4096)
        with patch.dict(os.environ,{'PROJECT_AUTO_REVIEW':'1','PROJECT_BLOCK_KIB':'32','PROJECT_MAX_BLOCKS':'8'}),patch.object(PlusVibe,'request',new_callable=AsyncMock,side_effect=[response('KEEP_THIS'),Notice('Код 504')]) as api:
            answer=await client.chat('gpt-6-luna',{},[],large(),'off',Usage())
            self.assertIn('KEEP_THIS',answer)
            self.assertIn('1 из 2',answer)
            self.assertIn('504',answer)
            self.assertEqual(api.await_count,2)

    async def test_single_budget_and_tree(self):
        client=media.Client(None,'fake',4096)
        with patch.dict(os.environ,{'PROJECT_AUTO_REVIEW':'0','PROJECT_BLOCK_KIB':'32','PROJECT_MAX_BLOCKS':'8'}),patch.object(PlusVibe,'request',new_callable=AsyncMock,return_value=response('OK')) as api:
            self.assertIn('src/b.py',await client.chat('gpt-6-luna',{},[],large('@tree'),'off',Usage()))
            api.assert_not_awaited()
            answer=await client.chat('gpt-6-luna',{},[],large('Объясни b.py'),'off',Usage())
            self.assertIn('Частичный разбор',answer)
            self.assertEqual(api.await_count,1)
            self.assertIn('LAST_MARKER',api.await_args.kwargs['payload']['messages'][-1]['content'])
            await client.chat('gpt-6-luna',{},[],large('@files src/b.py\nПроверь этот модуль'),'off',Usage())
            last=api.await_args.kwargs['payload']['messages'][-1]['content']
            self.assertIn('LAST_MARKER',last)
            self.assertNotIn('src/a.py',last)

    async def test_all_failed(self):
        client=media.Client(None,'fake',4096)
        with patch.dict(os.environ,{'PROJECT_AUTO_REVIEW':'1','PROJECT_BLOCK_KIB':'32','PROJECT_MAX_BLOCKS':'8'}),patch.object(PlusVibe,'request',new_callable=AsyncMock,side_effect=Notice('Код 504')) as api:
            with self.assertRaisesRegex(Notice,'504'):
                await client.chat('gpt-6-luna',{},[],large(),'off',Usage())
            self.assertEqual(api.await_count,2)
