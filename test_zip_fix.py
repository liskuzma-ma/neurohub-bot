"""NeuroHub 1.1.4: offline ZIP regression tests. No live API calls."""
import io
import os
import unittest
import zipfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import main
import media
import projects
from provider import PlusVibe, Usage, Notice


class FixTests(unittest.IsolatedAsyncioTestCase):
    async def test_tree_retry(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            z.writestr('app/main.py', 'print(2)')
        raw = buf.getvalue()
        bot = SimpleNamespace(download=AsyncMock(side_effect=[TimeoutError(), io.BytesIO(raw)]))
        msg = SimpleNamespace(
            photo=None,
            document=SimpleNamespace(file_name='project.zip', file_size=len(raw)),
            bot=bot,
        )
        with patch('projects.asyncio.sleep', new_callable=AsyncMock):
            images, docs = await projects.load_zip([msg], media)
        self.assertEqual(bot.download.await_count, 2)
        client = main.Client(None, 'fake', output=4096)
        client.project = True
        with patch.object(PlusVibe, 'request', new_callable=AsyncMock) as http:
            result = await client.chat(
                'gpt-6-luna', {}, [], media.content('@tree', images, docs), 'off', Usage()
            )
            http.assert_not_awaited()
            self.assertIn('app/main.py', result)
            self.assertIn(projects.VERSION, result)

    async def test_paid_call_not_repeated(self):
        client = main.DeveloperClient(None, 'fake', output=4096)
        client.project = True
        req = projects.Input('Проверь', [{'project': [['a.py', 'x=1']]}], [])
        with patch.dict(os.environ, {'PROJECT_MODEL_TIMEOUT': '333'}), patch.object(
            PlusVibe, 'request', new_callable=AsyncMock, side_effect=TimeoutError()
        ) as http:
            with self.assertRaisesRegex(Notice, 'анализ проекта моделью'):
                await client.chat('gpt-6-luna', {}, [], req, 'off', Usage())
            self.assertEqual(http.await_count, 1)
            self.assertEqual(http.await_args.kwargs['timeout'], 333)
            self.assertNotIn('max_tokens', http.await_args.kwargs['payload'])
