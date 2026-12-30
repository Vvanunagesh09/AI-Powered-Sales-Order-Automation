from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError
import json,os,base64
from app import app,SAMPLE,calls,HERE

class Fallback(TestCase):
    def setUp(self):
        calls.clear()
        self.c=app.test_client()
        self.msg=json.loads(SAMPLE.read_bytes())['inbox']
        self.example=json.loads((HERE/'ai/raw_ai_output.json').read_text('utf8'))['results'][0]['output']
        env=patch.dict(os.environ,GROQ_API_KEY='test-only')
        env.start()
        self.addCleanup(env.stop)

    def ticket(self,i):
        return self.c.post('/api/extract',json={'message':self.msg[i-1]}).json['ticket']

    def batch(self,tickets):
        return self.c.post('/api/process',json={'source':{'sample':True},'tickets':tickets}).json

    def test_outages(self):
        for reason in [401,429,503,TimeoutError(),ConnectionError()]:
            with self.subTest(reason=reason):
                exc=HTTPError('',reason,'',{},None) if isinstance(reason,int) else reason
                with patch('ai_check.post',side_effect=exc) as post:
                    result=self.batch({'1':self.ticket(1)})
                    self.assertEqual(post.call_count,1)
                s=result['state']
                self.assertEqual(s['summary']['ready_value_usd'],'521.00')
                self.assertEqual(s['failures'],16)
                self.assertIn(b'Python rules',base64.b64decode(result['files']['order_log.csv']))
                for k,count in dict(READY=5,REVIEW=10,IGNORE=1,DUPLICATE=1).items():
                    self.assertEqual(sum(m['status']==k for m in s['messages']),count)

    def test_mixed(self):
        with patch('ai_check.post',return_value={'choices':[{'message':{'content':json.dumps(self.example)}}]}):
            s=self.batch({'1':self.ticket(1)})['state']
        self.assertEqual((s['responses'],s['failures']),(1,15))
        self.assertEqual(s['messages'][0]['ai_check'],'AGREE')

    def test_conflict(self):
        self.example['po_reference']='OTHER'
        with patch('ai_check.post',return_value={'choices':[{'message':{'content':json.dumps(self.example)}}]}):
            s=self.batch({'1':self.ticket(1)})['state']
        self.assertEqual(s['messages'][0]['status'],'REVIEW')

    def test_rules_bypasses_configured_ai(self):
        with patch('app.attach_ai',side_effect=AssertionError('AI called')):
            s=self.c.post('/api/process',json={'source':{'sample':True},'method':'rules'}).json['state']
        self.assertEqual(s['mode'],'off')
        self.assertEqual(s['responses'],0)
        self.assertEqual(s['summary']['ready_value_usd'],'521.00')

    def test_switch_preserves_disagreement(self):
        self.example['po_reference']='OTHER'
        with patch('ai_check.post',return_value={'choices':[{'message':{'content':json.dumps(self.example)}}]}):
            s=self.c.post('/api/process',json={'source':{'sample':True},'method':'switched','tickets':{'1':self.ticket(1)}}).json['state']
        self.assertEqual(s['messages'][0]['status'],'REVIEW')
        self.assertEqual(s['failures'],15)
        self.assertNotIn('groq_error',s)
