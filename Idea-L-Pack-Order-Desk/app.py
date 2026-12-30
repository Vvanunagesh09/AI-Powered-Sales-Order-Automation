"""Stateless Flask entrypoint for Vercel. Browser carries its own demo register."""
import base64, json, os, sqlite3, tempfile, time, threading
from pathlib import Path
from contextlib import closing
from collections import deque
from flask import Flask, request, jsonify, send_file
from itsdangerous import URLSafeSerializer, BadData
import ai_check, report, review, store
from local_server import Workspace, SAMPLE, HERE, process

app = Flask(__name__, static_folder='public', static_url_path='')
app.config['MAX_CONTENT_LENGTH'] = 2_000_000
calls = deque()
lock = threading.Lock()

@app.after_request
def headers(resp):
    resp.headers.update({'Cache-Control':'no-store','X-Content-Type-Options':'nosniff',
        'Content-Security-Policy':"default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'"})
    return resp

@app.get('/')
def home():
    return send_file(HERE/'web'/'index.html')

@app.get('/demo.json')
def demo():
    return send_file(SAMPLE,as_attachment=True)

def restore(path, snapshot):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(store.SCHEMA)
        db.execute(review.SCHEMA)
        db.executemany('INSERT INTO draft_lines VALUES (?,?,?,?,?,?,?,?)',snapshot.get('drafts',[]))
        db.executemany('INSERT INTO corrections VALUES (?,?,?,?,?,?,?,?,?)',snapshot.get('notes',[]))

def snapshot(path):
    with closing(sqlite3.connect(path)) as db:
        return dict(drafts=db.execute('SELECT * FROM draft_lines').fetchall(),
                    notes=db.execute('SELECT * FROM corrections').fetchall())

def sign(key):
    return URLSafeSerializer(key,salt='order-desk-groq-v1')

def check_message(m):
    for field in ('message_id','sender','subject','body'):
        if not isinstance(m.get(field,''),str) or len(m.get(field,''))>5000:
            raise ValueError('Check email fields and limit each to 5,000 characters.')

def live(form,key):
    if not key:
        return jsonify(error='Groq is not configured.'),403
    m=form['message']
    check_message(m)
    with lock:
        now=time.monotonic()
        while calls and calls[0]<now-60:
            calls.popleft()
        if len(calls)>=90:
            return jsonify(error='Demo request limit reached. Wait a minute and retry.'),429
        calls.append(now)
    from extractor import extract
    result=ai_check.ask_live(m,extract(m),'groq',fast=True)
    return jsonify(ticket=sign(key).dumps([review.fingerprint({k:m.get(k,"") for k in ("message_id","sender","subject","body")}),result]),fatal=result['fatal'],ok=not result['error'],retry_after=result.get('retry_after'))

def attach_ai(w,key,tickets,strict=True):
    if not key:
        w.run('replay' if w.is_sample else 'off')
        return
    w.ai_mode='groq'
    for r,m in zip(process(w.data),w.data['inbox']):
        if r['status']=='DUPLICATE':
            continue
        p=r['position']
        token=tickets.get(str(p))
        if not token:
            w.ai_outputs[p]=dict(output=None,error='No live response',fallback=True)
            continue
        try:
            fingerprint,result=sign(key).loads(token)
        except BadData:
            if strict:
                raise
            w.ai_outputs[p]=dict(output=None,error='Saved AI reply expired',fallback=True)   # e.g. the key was replaced
            continue
        if fingerprint!=review.fingerprint({k:m.get(k,"") for k in ("message_id","sender","subject","body")}):
            raise ValueError('Email changed. Please process again.')
        if result.get("error"):
            result.update(fallback=True,output=None)
        w.ai_outputs[p]=result
    w.refresh()

@app.post('/api/<action>')
def dispatch(action):
    if request.mimetype!='application/json' or request.headers.get('Sec-Fetch-Site')=='cross-site':
        return jsonify(error='Use the order desk to upload JSON.'),403
    try:
        form=request.get_json()
        key=os.getenv('GROQ_API_KEY','').strip()
        if action=='extract':
            return live(form,key)
        if action=='excel':                 # export a saved run again, exactly as it was saved
            return jsonify(file=base64.b64encode(report.excel_bytes(form['messages'])).decode('ascii'))
        if action not in ('sample','upload','process','correct'):
            return jsonify(error='Unknown operation'),404
        with tempfile.TemporaryDirectory() as tmp:
            w=Workspace(Path(tmp))
            source=form.get('source',{})
            sample=action=='sample' or source.get('sample') is True
            raw=SAMPLE.read_bytes() if sample else source['content'].encode('utf8')
            if len(raw)>250000:
                raise ValueError('Use a JSON file up to 250 KB.')
            w.open(raw,SAMPLE.name if sample else str(source.get('name','orders.json'))[:120])
            if len(w.data['inbox'])>100:
                raise ValueError('The hosted demo accepts up to 100 emails.')
            for m in w.data['inbox']:
                check_message(m)
            if action in ('upload','sample'):
                state=w.state()
                state['unique']=[r['position'] for r in process(w.data) if r['status']!='DUPLICATE']
                return jsonify(state)
            restore(w.db,form.get('snapshot',{}))
            method=form.get('method','auto')
            if method=='rules':
                w.run('off')
            elif method in ('ai','auto','switched'):
                if method!='auto' and not key:
                    w.run('off')
                else:
                    attach_ai(w,key,form.get('tickets',{}),strict=action=='correct')
            else:
                raise ValueError('Unknown processing method.')
            status=w.correct(form['change']) if action=='correct' else None
            state=w.state()
            state['method']=method
            errors = [str(e.get("error")) for e in w.ai_outputs.values() if e.get("error")]
            if errors and method!='switched':
                code = next((e for e in errors if e != "No live response"), errors[0])
                state["groq_error"] = {
                    "HTTP 401": "Groq rejected the key. Check the saved key and restart.",
                    "HTTP 403": "Groq denied access. Check account and model permissions.",
                    "HTTP 429": "Groq limit reached. Results are complete using Python rules. To finish the AI check, wait and click Process with AI again. Only the missing emails are sent.",
                    "URLError": "Could not connect to Groq. Check the network connection.",
                    "TimeoutError": "Groq timed out. Click Process with AI again to send only the missing emails.",
                    "No live response": "Some emails have no Groq reply. Click Process with AI again to send only those."
                }.get(code, "Groq verification failed (" + code[:45] + "). Check Email Processing.")
            files={name:base64.b64encode(w.download(name)).decode('ascii') for name in ('orders.xlsx','order_log.csv','draft_orders.csv')}
            reply=json.dumps(dict(state=state,status=status,snapshot=snapshot(w.db),files=files),default=str)
            if len(reply.encode())>4000000:
                raise ValueError('Result too large. Split this synthetic dataset.')
            return app.response_class(reply,mimetype='application/json')
    except (BadData,sqlite3.Error,KeyError,AttributeError,TypeError,ArithmeticError,RecursionError,IndexError):
        return jsonify(error='Invalid data or expired session. Clear this tab and upload again.'),400
    except ValueError as exc:
        return jsonify(error=str(exc)[:250]),400

def load_local_key(path=None):
    """Local launch only. Never load the private file on Vercel."""
    if os.getenv("VERCEL") or os.getenv("GROQ_API_KEY", "").strip():
        return
    if path is None:
        path = Path(__file__).with_name("api_key.txt")
        if not path.exists():
            path.touch()
    if not path.is_file():
        return
    key = path.read_text(encoding="utf-8-sig").strip()
    if not key:
        return
    if not key.startswith("gsk_") or not key.isascii() or not key.isprintable() or " " in key:
        raise ValueError("api_key.txt must contain only the Groq key on one line, without quotes or a variable name.")
    os.environ["GROQ_API_KEY"] = key

if __name__=='__main__':
    try:
        load_local_key()
    except (ValueError,OSError):
        print("Local key unavailable or invalid. Starting without live Groq.")
    print("Groq key loaded. Authentication will be checked during processing." if os.getenv("GROQ_API_KEY","").strip() else "Running without a live Groq key.")
    app.run(host='127.0.0.1',port=8000,debug=False)

