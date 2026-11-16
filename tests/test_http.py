"""HTTP protocol checks without network sockets (sandbox denies socket creation)."""
import io
import json
import tempfile
import unittest
from types import SimpleNamespace

from dispatcher.server import make_handler
from dispatcher.store import Store


class MemorySocket:
    def __init__(self, raw):
        self.input = io.BytesIO(raw)
        self.output = io.BytesIO()

    def makefile(self, *args, **kwargs):
        return self.input

    def sendall(self, data):
        self.output.write(data)


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(self.tmp.name + '/http.sqlite', 'demo')
        self.handler = make_handler(self.store)
        self.handler.log_message = lambda *args: None

    def tearDown(self):
        self.tmp.cleanup()

    def send(self, path, body=None, origin=None, content_type='application/json', host='127.0.0.1:8000', headers=None):
        method = 'GET' if body is None else 'POST'
        encoded = b'' if body is None else body if isinstance(body,bytes) else json.dumps(body).encode()
        fields = {'Host':host,'Content-Type':content_type,'Content-Length':str(len(encoded)), **(headers or {})}
        if origin:fields['Origin'] = origin
        req = f'{method} {path} HTTP/1.0\r\n' + ''.join(f'{k}: {v}\r\n' for k,v in fields.items()) + '\r\n'
        sock = MemorySocket(req.encode() + encoded)
        self.handler(sock,('127.0.0.1',5000),SimpleNamespace(server_port=8000))
        head,raw = sock.output.getvalue().split(b'\r\n\r\n',1)
        status=int(head.split(b' ')[1])
        return status, head, raw

    def test_full_http_workflow(self):
        status,head,raw=self.send('/')
        self.assertEqual(status,200)
        self.assertIn(b'Content-Security-Policy:',head)
        self.assertIn('Радар'.encode(),raw)
        for asset in ('/app.js','/style.css'):
            self.assertEqual(self.send(asset)[0],200)
        p={'author':'author-1','site':'Склад-1','text':'Ошибка 99 при проведении Z-123.'}
        status,_,raw=self.send('/api/tickets',p,headers={'Idempotency-Key':'http-command'})
        self.assertEqual(status,201);tid=json.loads(raw)['ticket_id']
        state=json.loads(self.send('/api/state')[2]);t=next(t for t in state['tickets'] if t['id']==tid)
        offer=t['offers'][0];aid=offer['agent_id']
        self.assertEqual(self.send(f'/api/offers/{offer["id"]}/accept',{'agent_id':aid})[0],200)
        self.assertEqual(self.send(f'/api/tickets/{tid}/start',{'actor':aid})[0],200)
        self.assertEqual(self.send(f'/api/tickets/{tid}/resolve',{'actor':aid,'reason':'Исправлено'})[0],200)
        snap=json.loads(self.send('/api/state')[2])
        self.assertEqual(snap['tickets'][0]['state'],'resolved')
        self.assertTrue(any(n['type']=='resolved' and n['state']=='delivered' for n in snap['notifications']))

    def test_cross_origin_and_host_validation(self):
        self.assertEqual(self.send('/api/reset',{'confirmation':'СБРОСИТЬ'},origin='https://evil.example')[0],403)
        self.assertEqual(self.send('/api/reset',{'confirmation':'СБРОСИТЬ'},host='evil.example')[0],403)

    def test_invalid_json_validation_and_no_traversal(self):
        self.assertEqual(self.send('/api/tickets',b'{bad}')[0],422)
        self.assertEqual(self.send('/api/tickets',[])[0],422)
        self.assertEqual(self.send('/api/tickets',{'text':'missing fields'})[0],422)
        self.assertEqual(self.send('/api/tickets',b'{}',content_type='text/plain')[0],422)
        self.assertEqual(self.send('/../dispatcher/store.py')[0],404)
        self.assertEqual(self.send('/.env')[0],404)

    def test_api_failure_preserves_ticket(self):
        self.store.analyzer.mode='live'
        status,_,raw=self.send('/api/tickets',{'author':'X','site':'Y','text':'Что-то сломалось'})
        self.assertEqual(status,201)
        snap=json.loads(self.send('/api/state')[2])
        self.assertEqual(snap['tickets'][0]['state'],'needs_review')


if __name__=='__main__':unittest.main()
