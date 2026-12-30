import unittest, tempfile, os
from pathlib import Path
from unittest.mock import patch
from app import load_local_key

class KeyFile(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ, GROQ_API_KEY='', VERCEL='')
        env.start()
        self.addCleanup(env.stop)
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/'test.txt'

    def test_optional(self):
        load_local_key(self.path)
        self.assertFalse(os.environ['GROQ_API_KEY'])

    def test_local(self):
        self.path.write_text('gsk_'+'test',encoding='utf-8-sig')
        load_local_key(self.path)
        self.assertEqual(os.environ['GROQ_API_KEY'],'gsk_'+'test')

    def test_vercel(self):
        self.path.write_text('invalid')
        os.environ['VERCEL']='1'
        load_local_key(self.path)
        self.assertFalse(os.environ['GROQ_API_KEY'])

    def test_invalid(self):
        self.path.write_text('invalid')
        with self.assertRaises(ValueError):
            load_local_key(self.path)

    def test_sibling_file(self):
        with patch('app.__file__',str(self.path.parent/'app.py')):
            load_local_key()
            keyfile=self.path.parent/'api_key.txt'
            self.assertEqual(keyfile.read_bytes(),b'')
            keyfile.write_text('gsk_'+'dummy')
            load_local_key()
            self.assertEqual(os.environ['GROQ_API_KEY'],'gsk_'+'dummy')
