import os, unittest, json, base64, io, zipfile
from pathlib import Path
from unittest.mock import patch
from app import app, calls, SAMPLE, HERE

class Hosted(unittest.TestCase):
    def setUp(self):
        self.c=app.test_client()
        env=patch.dict(os.environ, GROQ_API_KEY='')
        env.start()
        self.addCleanup(env.stop)
        calls.clear()
        self.payload={'source':{'sample':True}}

    def run_batch(self):
        r=self.c.post('/api/process',json=self.payload)
        self.assertEqual(r.status_code,200)
        return r.get_json()

    def test_routes(self):
        for url in ['/','/app.js','/style.css','/demo.json']:
            with self.c.get(url) as response:
                self.assertEqual(response.status_code,200)
        for url in ['/app.py','/DISCLOSURE.md','/ai/raw_ai_output.json','/outputs/orders.xlsx']:
            self.assertEqual(self.c.get(url).status_code,404)

    def test_replay_and_rerun(self):
        a=self.run_batch()
        self.assertEqual(a['state']['responses'],16)
        self.assertEqual(a['state']['summary']['ready_value_usd'],'521.00')
        self.payload['snapshot']=a['snapshot']
        b=self.run_batch()
        self.assertEqual(b['state']['registered']['new_orders'],0)
        self.assertEqual(a['files']['draft_orders.csv'],b['files']['draft_orders.csv'])
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(b['files']['orders.xlsx']))) as z:
            self.assertIsNone(z.testzip())

    def test_new_inboxes(self):
        for name,amount in [('PackFlow-Stress-60.json','6278.92'),('PackFlow-Practice-02.json','219.65')]:
            self.payload={'source':{'content':(HERE/'tests'/'fixtures'/name).read_text(encoding='utf8')}}
            a=self.run_batch()
            self.assertEqual(a['state']['summary']['ready_value_usd'],amount)
            self.assertEqual(a['state']['mode'],'off')

    def test_groq(self):
        os.environ['GROQ_API_KEY']='dummy-key-test'
        data=json.loads(SAMPLE.read_bytes())
        data['inbox']=data['inbox'][:1]
        self.payload={'source':{'content':json.dumps(data)}}
        example=json.loads((HERE/'ai/raw_ai_output.json').read_text(encoding='utf8'))['results'][0]['output']
        with patch('ai_check.post',return_value={'choices':[{'message':{'content':json.dumps(example)}}]}) as post:
            r=self.c.post('/api/extract',json={'message':data['inbox'][0]})
            self.assertNotIn(b'dummy-key-test',r.data)
            self.assertNotIn('approved_prices',str(post.call_args.args[1]))
            self.payload['tickets']={'1':r.json['ticket']}
            state=self.run_batch()['state']
            self.assertEqual(state['summary']['ready_value_usd'],'127.00')
            self.assertEqual(state['responses'],1)
            self.assertEqual(state['mode'],'groq')
            data['inbox'][0]['body']='changed'
            self.payload['source']['content']=json.dumps(data)
            self.assertEqual(self.c.post('/api/process',json=self.payload).status_code,400)

    def test_missing_response_uses_rules(self):
        os.environ['GROQ_API_KEY']='dummy'
        result=self.run_batch()['state']
        self.assertEqual(result['summary']['ready_orders'],5)
        self.assertEqual(result['failures'],16)

    def test_limits_and_origin(self):
        self.assertEqual(self.c.post('/api/upload',json={'source':{'content':'oops'}}).status_code,400)
        self.assertEqual(self.c.post('/api/process',json=self.payload,headers={'Sec-Fetch-Site':'cross-site'}).status_code,403)
        self.assertEqual(self.c.post('/api/extract',json={}).status_code,403)
        self.assertEqual(self.c.post('/api/upload',json={'source':{'content':'a'*250001}}).status_code,400)



class SavedRunExcel(unittest.TestCase):
    def test_saved_run_exports_every_message(self):
        web=app.test_client()
        state=web.post('/api/process',json={'source':{'sample':True},'method':'rules'}).json['state']
        state['messages'][0]['body']='=1+1 <b>&'
        state['messages'][0]['drafts'][0]['line_total_usd']='1</v><x>'
        made=web.post('/api/excel',json={'messages':state['messages']}).json['file']
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(made))) as z:
            sheet=z.read('xl/worksheets/sheet1.xml').decode()
        for m in state['messages']:
            self.assertIn(m['message_id'],sheet)
        self.assertNotIn('<b>&',sheet)
        self.assertNotIn('<x>',sheet)
        self.assertEqual(web.post('/api/excel',json={'messages':[{}]}).status_code,400)
