"""Local, authenticated, single-recipient SDS bridge for TETRA PULSE."""
import collections
import hashlib
import hmac
import json
import os
from pathlib import Path
import threading
import time
import urllib.request
import websocket

CONFIG = json.loads((Path(os.environ.get('PULSE_CONFIG_DIR', '/etc/tetra-pulse-addon')) / 'messenger.json').read_text())
ALLOWED = frozenset(CONFIG['allowed'])
SALT = bytes.fromhex(CONFIG['salt'])
HASH = bytes.fromhex(CONFIG['hash'])
LOCK = threading.Lock()
HISTORY = collections.deque(maxlen=50)
ATTEMPTS = collections.deque()
SENDS = collections.deque()
URL = 'http://127.0.0.1:8080/api/snapshot'
WS = 'ws://127.0.0.1:8080/ws'
MAX_BYTES = 140


def password_ok(password):
    if not isinstance(password, str) or not 1 <= len(password) <= 128:
        return False
    try:
        candidate = hashlib.scrypt(password.encode('utf-8'), salt=SALT, n=16384, r=8, p=1, dklen=32)
    except (ValueError, UnicodeError):
        return False
    return hmac.compare_digest(candidate, HASH)


def send_one(dest, message):
    if type(dest) is not int or dest not in ALLOWED or not 1 <= dest < 16777215:
        raise ValueError('ISSI nicht fuer den Versand freigegeben.')
    if not isinstance(message, str) or not message.strip() or any(ord(c) < 32 or ord(c) == 127 for c in message):
        raise ValueError('Bitte eine einzeilige Nachricht eingeben.')
    if len(message.encode('utf-8')) > MAX_BYTES:
        raise ValueError('Nachricht zu lang (maximal 140 UTF-8-Bytes).')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(URL, timeout=4) as response:
        snapshot = json.loads(response.read(4_000_001))
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get('ms'), list):
        raise RuntimeError('Teilnehmerliste nicht verfuegbar.')
    if not any(isinstance(r, dict) and type(r.get('issi')) is int and r['issi'] == dest for r in snapshot['ms']):
        raise ValueError('Funkgeraet ist nicht mehr angemeldet.')
    ws = websocket.create_connection(WS, timeout=4, http_no_proxy=['127.0.0.1'])
    try:
        ws.send(json.dumps({'type': 'sds', 'dest_issi': dest, 'message': message}, ensure_ascii=False))
        # The Nexus command has no correlated delivery receipt. Never retry automatically.
    finally:
        try:
            ws.close(timeout=1)
        except Exception:
            pass
    record = {'issi': dest, 'message': message, 'time': time.time(), 'state': 'Auftrag uebermittelt'}
    HISTORY.appendleft(record)
    return record


def install_handler(cls):
    previous = getattr(cls, 'do_POST', None)
    def respond(self, status, data):
        raw = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Connection', 'close')
        self.end_headers()
        self.close_connection = True
        self.wfile.write(raw)

    def do_post(self):
        if self.path != '/api/pulse-sds':
            if previous is not None:
                return previous(self)
            return self.send_error(404)
        if not CONFIG.get('enabled', False):
            return respond(self, 403, {'error': 'SDS messenger is disabled.'})
        host = self.headers.get('Host', '')
        origin = self.headers.get('Origin', '')
        if not host or origin not in ('http://' + host, 'https://' + host) or self.headers.get('X-Pulse-SDS') != '1' or self.headers.get('Sec-Fetch-Site') not in (None, 'same-origin'):
            return respond(self, 403, {'error': 'Nur Anfragen aus dem eigenen Dashboard sind erlaubt.'})
        if self.headers.get_content_type() != 'application/json' or self.headers.get('Transfer-Encoding'):
            return respond(self, 415, {'error': 'Ungueltige Anfrage.'})
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 1 <= size <= 4096:
                raise ValueError
            self.connection.settimeout(8)
            req = json.loads(self.rfile.read(size))
            if not isinstance(req, dict):
                raise ValueError
        except (ValueError, OSError):
            return respond(self, 400, {'error': 'Ungueltige Anfrage.'})
        # Serialize sends and limit password guesses globally, even for multiple clients.
        with LOCK:
            now = time.monotonic()
            while ATTEMPTS and now - ATTEMPTS[0] >= 60:
                ATTEMPTS.popleft()
            if len(ATTEMPTS) >= 8:
                return respond(self, 429, {'error': 'Zu viele falsche Passwoerter. Bitte eine Minute warten.'})
            if not password_ok(req.get('password')):
                ATTEMPTS.append(now)
                return respond(self, 401, {'error': 'Messenger-Passwort falsch.'})
            action = req.get('action')
            if action == 'history':
                return respond(self, 200, {'history': list(HISTORY)})
            if action != 'send':
                return respond(self, 400, {'error': 'Unbekannte Aktion.'})
            while SENDS and now - SENDS[0] >= 60:
                SENDS.popleft()
            if len(SENDS) >= 10 or (SENDS and now - SENDS[-1] < 3):
                return respond(self, 429, {'error': 'Bitte ein paar Sekunden zwischen Nachrichten warten.'})
            SENDS.append(now)
            try:
                record = send_one(req.get('issi'), req.get('message'))
            except ValueError as exc:
                return respond(self, 400, {'error': str(exc)})
            except Exception:
                return respond(self, 502, {'error': 'Nexus-Anfrage fehlgeschlagen oder Status unklar. Nicht automatisch erneut senden; Funkgeraet pruefen.'})
            return respond(self, 200, {'record': record, 'history': list(HISTORY)})
    cls.do_POST = do_post
    return cls
