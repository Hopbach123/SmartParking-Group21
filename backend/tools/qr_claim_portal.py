"""Public-demo claim adapter: fixed loopback upstream, exact routes, no access logs."""
import argparse
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
from uuid import UUID

ASSETS = Path(__file__).parent / 'qr_claim_assets'
CLAIM = '/api/v3-ext/qr-rfid/v1/claim'

def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate key')
        result[key] = value
    return result

class Portal(ThreadingHTTPServer):
    daemon_threads = True
    def __init__(self, address=('127.0.0.1', 58005), upstream_port=58004):
        if address[0] != '127.0.0.1':
            raise ValueError('Portal must remain loopback-only')
        self.upstream_port = upstream_port
        super().__init__(address, Handler)

class Handler(BaseHTTPRequestHandler):
    server_version = 'SmartParkingClaim'
    sys_version = ''
    def setup(self):
        super().setup()
        self.connection.settimeout(8)
    def log_message(self, *args):
        pass  # Paths, fragments and request bodies must not be logged.
    def reply(self, status, body, content_type='application/json; charset=utf-8'):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
        self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)
    def error(self, status, code):
        self.reply(status, {'error': {'code': code}})
    def do_GET(self):
        assets = {'/': ('index.html', 'text/html; charset=utf-8'), '/claim.js': ('claim.js', 'text/javascript; charset=utf-8'), '/claim.css': ('claim.css', 'text/css; charset=utf-8')}
        asset = assets.get(self.path)
        if asset is None:
            self.error(404, 'NOT_FOUND')
            return
        self.reply(200, (ASSETS / asset[0]).read_bytes(), asset[1])
    def do_POST(self):
        if self.path != CLAIM:
            self.error(404, 'NOT_FOUND')
            return
        origin = urlsplit(self.headers.get('Origin', ''))
        if origin.scheme not in ('http', 'https') or origin.netloc != self.headers.get('Host') or origin.path or origin.query or origin.fragment:
            self.error(403, 'ORIGIN_DENIED')
            return
        if self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length', [])) != 1:
            self.error(400, 'INVALID_LENGTH')
            return
        try:
            length = int(self.headers['Content-Length'])
        except (ValueError, TypeError):
            self.error(400, 'INVALID_LENGTH')
            return
        if not 1 <= length <= 1024:
            self.error(413, 'BODY_TOO_LARGE')
            return
        if self.headers.get('Content-Type', '').split(';')[0].strip().lower() != 'application/json':
            self.error(415, 'JSON_REQUIRED')
            return
        try:
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError('short body')
            data = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_pairs)
            if not isinstance(data, dict) or set(data) != {'enrollment_id', 'token'}:
                raise ValueError('shape')
            if not isinstance(data['enrollment_id'], str) or str(UUID(data['enrollment_id'])) != data['enrollment_id']:
                raise ValueError('id')
            if not isinstance(data['token'], str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}', data['token']):
                raise ValueError('token')
        except (ValueError, UnicodeError, TimeoutError):
            self.error(422, 'INVALID_CLAIM')
            return
        connection = HTTPConnection('127.0.0.1', self.server.upstream_port, timeout=8)
        try:
            # Deliberately do not forward Host, Origin, Cookie, Authorization or
            # client-controlled target/header fields. Only this anonymous API.
            connection.request('POST', CLAIM, body=json.dumps(data), headers={'Content-Type': 'application/json'})
            response = connection.getresponse()
            content = response.read(8193)
            if len(content) > 8192:
                raise ValueError('upstream response too large')
            value = json.loads(content)
            if response.status == 200 and value.get('state') == 'CLAIMED' and value.get('enrollment_id') == data['enrollment_id']:
                self.reply(200, {'state': 'CLAIMED', 'enrollment_id': data['enrollment_id']})
            elif response.status in (409, 422):
                self.error(response.status, 'CLAIM_USED_EXPIRED_OR_INVALID')
            elif response.status == 429:
                self.error(429, 'RATE_LIMITED')
            else:
                self.error(503, 'CLAIM_SERVICE_UNAVAILABLE')
        except (OSError, ValueError):
            self.error(503, 'CLAIM_SERVICE_UNAVAILABLE')
        finally:
            connection.close()
    def do_HEAD(self): self.error(405, 'METHOD_NOT_ALLOWED')
    def do_OPTIONS(self): self.error(405, 'METHOD_NOT_ALLOWED')
    def do_PUT(self): self.error(405, 'METHOD_NOT_ALLOWED')
    def do_PATCH(self): self.error(405, 'METHOD_NOT_ALLOWED')
    def do_DELETE(self): self.error(405, 'METHOD_NOT_ALLOWED')
    def do_CONNECT(self): self.error(405, 'METHOD_NOT_ALLOWED')

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=58005)
    parser.add_argument('--upstream-port', type=int, default=58004)
    args = parser.parse_args()
    if not all(1024 <= port <= 65535 for port in (args.port, args.upstream_port)):
        parser.error('Invalid port')
    with Portal(('127.0.0.1', args.port), upstream_port=args.upstream_port) as server:
        print('Claim-only portal ready on loopback port ' + str(args.port), flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
