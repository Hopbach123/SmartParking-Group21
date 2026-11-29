"""Claim portal HTTP isolation checks; fake upstream, no DB or public tunnel."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import threading
import unittest
import httpx

spec = importlib.util.spec_from_file_location('qr_claim_portal', Path(__file__).resolve().parents[1] / 'tools/qr_claim_portal.py')
portal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(portal)

class Upstream(BaseHTTPRequestHandler):
    calls = []
    status = 200
    def log_message(self, *args): pass
    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.__class__.calls.append((self.path, dict(self.headers), data))
        self.send_response(self.__class__.status)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(json.dumps({'state':'CLAIMED','enrollment_id':data['enrollment_id'],'private_field':'must_not_escape'}).encode())

class PortalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.upstream = ThreadingHTTPServer(('127.0.0.1',0), Upstream)
        cls.server = portal.Portal(('127.0.0.1',0), cls.upstream.server_port)
        for server in (cls.upstream, cls.server): threading.Thread(target=server.serve_forever, daemon=True).start()
        cls.origin = 'http://127.0.0.1:' + str(cls.server.server_port)
    @classmethod
    def tearDownClass(cls):
        for server in (cls.server, cls.upstream): server.shutdown(); server.server_close()
    def setUp(self):
        Upstream.calls.clear(); Upstream.status = 200
        self.client = httpx.Client(base_url=self.origin, trust_env=False)
        self.addCleanup(self.client.close)
        self.payload = {'enrollment_id':'12345678-1234-4234-8234-123456789abc','token':'a'*43}
    def post(self, **kwargs):
        return self.client.post(portal.CLAIM, headers={'Origin':self.origin}, json=kwargs or self.payload)
    def test_assets_and_privacy_headers(self):
        for url in ('/','/claim.js','/claim.css'):
            r = self.client.get(url); self.assertEqual(r.status_code,200)
            self.assertEqual(r.headers['Cache-Control'],'no-store')
            self.assertEqual(r.headers['Referrer-Policy'],'no-referrer')
            self.assertIn("frame-ancestors 'none'",r.headers['Content-Security-Policy'])
        self.assertIn('fragment.slice(7)',self.client.get('/claim.js').text)
        self.assertIn('history.replaceState',self.client.get('/claim.js').text)
    def test_exact_routes_only(self):
        for path in ('/api/v3/auth/login','/api/v3-ext/qr-rfid/v1/status','/api/v3/entry/scan','/ws/v3/parking','/../api/v3/auth/login','/%2e%2e/api/v3/auth/login','/api/v3-ext/qr-rfid/v1/claim?extra=1','//api/v3/auth/login','/claim.js?x=1'):
            self.assertNotEqual(self.client.get(path).status_code,200)
            self.assertEqual(self.client.post(path,json=self.payload).status_code,404)
        self.assertEqual(Upstream.calls,[])
    def test_only_anonymous_claim_forwarded(self):
        r = self.client.post(portal.CLAIM,headers={'Origin':self.origin,'Authorization':'Bearer test-only','Cookie':'test-only=yes','X-Forwarded-For':'fake'},json=self.payload)
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.json(),{'state':'CLAIMED','enrollment_id':self.payload['enrollment_id']})
        path,headers,data=Upstream.calls[0]; self.assertEqual(path,portal.CLAIM); self.assertEqual(data,self.payload)
        lower={k.lower() for k in headers};self.assertTrue({'authorization','cookie','origin','x-forwarded-for'}.isdisjoint(lower))
    def test_cross_origin_and_missing_origin_rejected(self):
        for origin in ('https://attacker.example','null',''):
            r=self.client.post(portal.CLAIM,headers={'Origin':origin},json=self.payload);self.assertEqual(r.status_code,403)
        self.assertEqual(Upstream.calls,[])
    def test_payload_and_size_rejected(self):
        for data in ({**self.payload,'card_id':'123'}, {**self.payload,'token':'short'}, {**self.payload,'enrollment_id':'bad'}):
            self.assertEqual(self.post(**data).status_code,422)
        r=self.client.post(portal.CLAIM,headers={'Origin':self.origin,'Content-Type':'application/json'},content=b'x'*1025);self.assertEqual(r.status_code,413)
        self.assertEqual(Upstream.calls,[])
    def test_duplicate_json_key_rejected(self):
        raw=json.dumps(self.payload)[:-1]+',"token":"'+'b'*43+'"}'
        r=self.client.post(portal.CLAIM,headers={'Origin':self.origin,'Content-Type':'application/json'},content=raw);self.assertEqual(r.status_code,422);self.assertEqual(Upstream.calls,[])
    def test_used_expired_rate_and_unavailable(self):
        for status,expected in ((409,409),(422,422),(429,429),(500,503),(302,503)):
            Upstream.status=status;self.assertEqual(self.post().status_code,expected)
    def test_other_methods_denied(self):
        for method in ('PATCH','PUT','DELETE','OPTIONS','HEAD'):
            self.assertEqual(self.client.request(method,portal.CLAIM).status_code,405)
        self.assertEqual(Upstream.calls,[])

if __name__ == '__main__': unittest.main()
