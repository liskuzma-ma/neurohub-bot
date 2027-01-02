import io, json, os, zipfile, unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock,patch
import media,projects,project_reader
from provider import Notice, Usage

def archive(files):
    raw=io.BytesIO()
    with zipfile.ZipFile(raw,'w',zipfile.ZIP_DEFLATED) as z:
        for name,data in files:
            z.writestr(name,data)
    return raw.getvalue()

class Stream:
    def __init__(self,data):
        self.data=data
    async def iter_chunked(self,n):
        for i in range(0,len(self.data),7):
            yield self.data[i:i+7]

class Response:
    def __init__(self,body='Готово',reason='stop',status=200,done=True):
        self.status=status
        self.headers={'Content-Type':'text/event-stream'}
        rows=[{'choices':[{'delta':{'content':body},'finish_reason':reason}]},{'choices':[],'usage':{'prompt_tokens':12,'completion_tokens':9}}]
        data=': keepalive\r\n\r\n'+''.join('data: '+json.dumps(row,ensure_ascii=False)+'\r\n\r\n' for row in rows)
        if done:
            data+='data: [DONE]\n\n'
        self.content=Stream(data.encode())
    async def __aenter__(self):
        return self
    async def __aexit__(self,*exc):
        return False

class Http:
    def __init__(self,*responses):
        self.responses=list(responses)
        self.calls=[]
    def post(self,url,**kw):
        self.calls.append(kw['json'])
        return self.responses.pop(0)

def large(prompt='Проверь весь проект'):
    return projects.Input(prompt,[{'index':1,'project':[['a.py','BEGIN\n'+'a=123\n'*40000],['b.py','MIDDLE'],['c.py','END_MARKER']]}],[])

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
        http=Http(Response())
        client=media.Client(http,'fake',4096)
        with patch.dict(os.environ,{'ZIP_CONTEXT_KIB':'1024'}):
            await client.chat('gpt-6-luna',{},[],req,'off',Usage())
        self.assertEqual(len(http.calls),1)
        data=http.calls[0]['messages'][-1]['content']
        self.assertEqual(len(data),2)
        self.assertIn('END_MARKER',data[1]['text'])
        self.assertIn('root/src/f0.py',data[1]['text'])
        self.assertNotIn('DUMMY_PRIVATE',str(data))
        self.assertNotIn('DUMMY_DEPENDENCY',str(data))

    async def test_old_limits_do_not_split_zip(self):
        for auto in ('0','1'):
            http=Http(Response('Проверка 🐍'))
            client=media.Client(http,'fake',4096)
            usage=Usage()
            req=large()
            with patch.dict(os.environ,{'ZIP_CONTEXT_KIB':'1024','PROJECT_BLOCK_KIB':'32','PROJECT_MAX_BLOCKS':'1','PROJECT_AUTO_REVIEW':auto}):
                result=await client.chat(projects.ASTRA,{},[],req,'off',usage)
            self.assertEqual(result,'Проверка 🐍')
            self.assertEqual(len(http.calls),1)
            payload=http.calls[0]
            self.assertTrue(payload['stream'])
            self.assertEqual(payload['reasoning_effort'],'high')
            text=payload['messages'][-1]['content'][1]['text']
            for path,s in req.docs[0]['project']:
                self.assertIn('===== Файл: '+path+' =====\n'+s,text)
            self.assertEqual((usage.input,usage.output),(12,9))

    async def test_oversize_no_sampling(self):
        http=Http()
        client=media.Client(http,'fake',4096)
        with patch.dict(os.environ,{'ZIP_CONTEXT_KIB':'64'}):
            with self.assertRaisesRegex(Notice,'единого запроса'):
                await client.chat(projects.ASTRA,{},[],large(),'off',Usage())
        self.assertFalse(http.calls)

    async def test_explicit_filter(self):
        data,info=projects.prepare(large('@files b.py\nПроверь'))
        self.assertIn('MIDDLE',data[1]['text'])
        self.assertNotIn('BEGIN',data[1]['text'])
        self.assertIn('1 из 3',info)

    def test_paths(self):
        for path in ('../secret.py','/server.py','a/../../extra.py'):
            with self.assertRaises(project_reader.ProjectError):
                project_reader.load(archive([(path,'x')]))
        self.assertTrue(projects.matches('root/src/main.py','src/'))
        self.assertFalse(projects.matches('root/src2/main.py','src/'))

    async def test_length_only(self):
        http=Http(Response('Первая','length'),Response('Вторая'))
        client=media.Client(http,'fake',4096)
        u=Usage()
        with patch.dict(os.environ,{'ZIP_CONTINUATIONS':'1','ZIP_CONTEXT_KIB':'1024'}):
            answer=await client.chat(projects.ASTRA,{'effort':'medium'},[],large(),'off',u)
        self.assertIn('Первая',answer)
        self.assertIn('Вторая',answer)
        self.assertEqual(len(http.calls),2)
        self.assertEqual(http.calls[1]['reasoning_effort'],'medium')
        self.assertEqual(u.input,24)

    async def test_broken_sse_keeps_partial(self):
        http=Http(Response('Уже получено',None,200,False))
        client=media.Client(http,'fake',4096)
        result=await client.chat(projects.ASTRA,{},[],large('@files b.py\nПроверь'),'off',Usage())
        self.assertIn('Уже получено',result)
        self.assertIn('только часть',result)
        self.assertEqual(len(http.calls),1)

    async def test_no_retry_504(self):
        http=Http(Response(status=504))
        client=media.Client(http,'fake',4096)
        with self.assertRaisesRegex(Notice,'504'):
            await client.chat(projects.ASTRA,{},[],large('@files b.py\nПроверь'),'off',Usage())
        self.assertEqual(len(http.calls),1)
