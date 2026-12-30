import unittest
import json
from unittest.mock import AsyncMock
from catalog import LUNA, M4, FLASH, TEXT, IMAGE, BANANA, NAMES, options, settings, web_mode
from provider import Usage, Notice, PlusVibe, image_body
from ui import prefs

class Tests(unittest.IsolatedAsyncioTestCase):
    def test_options(self):
        self.assertEqual(len(TEXT),6)
        for model in (M4,FLASH):
            self.assertNotIn('effort',options(model))
        self.assertIn('minimal',options(LUNA)['effort'])
        self.assertNotIn('minimal',options('gpt-6.2-sol')['effort'])
        self.assertEqual(len(options(BANANA)['aspect_ratio']),15)
        for model in NAMES:
            for row in prefs(model,{})[1].inline_keyboard:
                for b in row:
                    self.assertLessEqual(len(b.callback_data.encode()),64)

    def test_image(self):
        cfg = settings(IMAGE,{})
        self.assertEqual(image_body(IMAGE,cfg,'test')['opts']['resolution'],'1K')
        with self.assertRaises(Notice):
            image_body(IMAGE,cfg|{'aspect_ratio':'21:9','resolution':'4K'},'test')

    def test_mode(self):
        self.assertEqual(web_mode('Без поиска объясни это','auto'),'off')
        self.assertEqual(web_mode('найди в интернете','auto'),'on')
        self.assertEqual(web_mode('цены','auto'),'auto')
        self.assertEqual(web_mode('тест','on','off'),'off')

    async def test_no_web(self):
        api = PlusVibe(None,'fake')
        api.request = AsyncMock(return_value={'choices':[{'message':{'content':'ok'}}]})
        answer = await api.chat(M4,settings(M4,{}),[],'hi','off',Usage())
        self.assertEqual(answer,'ok')
        body = api.request.await_args.kwargs['payload']
        self.assertNotIn('tools',body)
        self.assertNotIn('reasoning_effort',body)

    async def test_web(self):
        api = PlusVibe(None,'fake')
        fn = {'name':'lookup_public_sources','arguments':json.dumps({'query':'погода','region':'ru'})}
        api.request = AsyncMock(side_effect=[
            {'choices':[{'message':{'tool_calls':[{'id':'c1','function':fn}]}}]},
            {'results':[{'title':'result','url':'https://example.org/','snippet':'data'}]},
            {'choices':[{'message':{'content':'Текст [1]'}}]}])
        u = Usage()
        reply = await api.chat(LUNA,settings(LUNA,{}),[],'погода','auto',u)
        self.assertTrue(u.web)
        self.assertIn('https://example.org/',reply)
        self.assertEqual(api.request.await_count,3)
        self.assertEqual(api.request.await_args_list[1].args[0],'/api/search')

    async def test_result(self):
        api = PlusVibe(None,'fake')
        api.request = AsyncMock(return_value={'status':'success','resultUrls':['https://example.org/a.png']})
        self.assertEqual(await api.result('job'),'https://example.org/a.png')
