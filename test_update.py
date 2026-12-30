import io, json, unittest, zipfile
from types import SimpleNamespace
import media, ui
from catalog import BANANA, IMAGE, NAMES, settings
from formats import render, infer, public, BRAND
from reader import read, Invalid
from main import Albums

class Update(unittest.IsolatedAsyncioTestCase):
    def test_album(self):
        a=Albums()
        for i in [3,2,1,2]:
            a.add((1,'a'),SimpleNamespace(message_id=i))
        self.assertEqual([m.message_id for m in a.take((1,'a'))],[1,2,3])
        self.assertFalse(a.add((1,'a'),SimpleNamespace(message_id=4)))
        self.assertEqual(len(media.content('test',['x','y'],[])),3)

    def test_edit(self):
        for model in [BANANA,IMAGE]:
            body=media.edit_body(model,settings(model,{}),'test',['a','b'])
            self.assertEqual(body['opts']['input_base64'],['a','b'])
            if model==IMAGE:
                self.assertEqual(body['opts']['mode'],'edit')

    def test_brand(self):
        for model in NAMES:
            for s in [ui.menu(model)[0],ui.PRIVACY,ui.FILES,ui.HELP,ui.prefs(model,{})[0]]:
                self.assertFalse(BRAND.search(s))
        self.assertEqual(public('PlusVibeAPI.ru'),'NeuroHub')
        self.assertEqual(infer('Сделай отчёт в Word'),'docx')
        self.assertIsNone(infer('Объясни этот PDF'))

    def test_formats(self):
        for fmt in ['txt','docx','pdf','py','xlsx','zip']:
            text='Пример'
            if fmt=='py':
                text='# Пример'
            if fmt=='zip':
                text=json.dumps({'files':[{'path':'app/main.py','content':'# Пример'}]})
            if fmt=='xlsx':
                text=json.dumps({'sheets':[{'name':'Данные','rows':[['Пример'],['=2+2'],[12]]}]})
            raw=render(fmt,text)
            self.assertIn('Пример',read(raw,'.'+fmt)['text'])

    async def test_worker(self):
        self.assertEqual((await media.decode(b'hello','.txt',False))['text'],'hello')

    def test_traversal(self):
        b=io.BytesIO()
        with zipfile.ZipFile(b,'w') as z:
            z.writestr('../main.py','pass')
        with self.assertRaises(Invalid):
            read(b.getvalue(),'.zip')
