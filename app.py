"""Local educational queue server; Python standard library only."""
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit

SERVICES = {'consultation': 'Консультация', 'submit': 'Подача документов', 'collect': 'Получение документов'}
ROOT = Path(__file__).parent


class QueueError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class Queue:
    def __init__(self, path):
        self.path = str(path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript('''
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS tickets (
                    id INTEGER PRIMARY KEY, day TEXT NOT NULL, number INTEGER NOT NULL,
                    code TEXT NOT NULL UNIQUE, service TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'waiting'
                        CHECK(status IN ('waiting','serving','done','skipped')),
                    counter INTEGER, created_at TEXT NOT NULL, finished_at TEXT,
                    UNIQUE(day,number));
                CREATE UNIQUE INDEX IF NOT EXISTS active_counter
                    ON tickets(counter) WHERE status='serving';
            ''')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def issue(self, service):
        if service not in SERVICES:
            raise QueueError('Выберите услугу из списка')
        now = datetime.now(timezone.utc)
        day = now.strftime('%Y-%m-%d')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute("SELECT COUNT(*) FROM tickets WHERE status='waiting'").fetchone()[0] >= 100:
                raise QueueError('Очередь заполнена. Обратитесь к администратору', 409)
            number = db.execute('SELECT COALESCE(MAX(number),0)+1 FROM tickets WHERE day=?', (day,)).fetchone()[0]
            code = f'{now:%Y%m%d}-{number:03d}'
            cur = db.execute('INSERT INTO tickets(day,number,code,service,created_at) VALUES(?,?,?,?,?)',
                             (day, number, code, service, now.isoformat()))
            return dict(db.execute('SELECT * FROM tickets WHERE id=?', (cur.lastrowid,)).fetchone())

    @staticmethod
    def counter(value):
        if type(value) is not int or value not in (1, 2):
            raise QueueError('Допустимы окна 1 и 2')
        return value

    def next(self, counter):
        counter = self.counter(counter)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute("SELECT id FROM tickets WHERE status='serving' AND counter=?", (counter,)).fetchone():
                raise QueueError('Сначала завершите обслуживание текущего талона', 409)
            row = db.execute("SELECT * FROM tickets WHERE status='waiting' ORDER BY id LIMIT 1").fetchone()
            if row is None:
                raise QueueError('Ожидающих посетителей нет', 409)
            db.execute("UPDATE tickets SET status='serving', counter=? WHERE id=?", (counter, row['id']))
            return dict(db.execute('SELECT * FROM tickets WHERE id=?', (row['id'],)).fetchone())

    def finish(self, counter, status):
        counter = self.counter(counter)
        if status not in ('done', 'skipped'):
            raise QueueError('Недопустимое состояние')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            cur = db.execute("UPDATE tickets SET status=?,finished_at=? WHERE status='serving' AND counter=?",
                             (status, datetime.now(timezone.utc).isoformat(), counter))
            if cur.rowcount != 1:
                raise QueueError('В этом окне нет текущего талона', 409)
        return {'ok': True}

    def state(self):
        with self.connect() as db:
            tickets = [dict(r) for r in db.execute("SELECT * FROM tickets WHERE status IN ('waiting','serving') ORDER BY id")]
            done = db.execute("SELECT COUNT(*) FROM tickets WHERE status='done' AND day=?",
                              (datetime.now(timezone.utc).strftime('%Y-%m-%d'),)).fetchone()[0]
        return {'tickets': tickets, 'services': SERVICES, 'completed_today': done}


def make_server(host='127.0.0.1', port=8086, database='data/queue.db', password=None):
    password = password or os.environ.get('OPERATOR_PASSWORD', '')
    if len(password) < 12:
        raise ValueError('Set OPERATOR_PASSWORD with at least 12 characters')
    queue = Queue(database)
    sessions = {}
    lock = Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            print('%s %s' % (self.log_date_time_string(), fmt % args), flush=True)

        def send(self, status, payload, content_type='application/json; charset=utf-8', cookie=None):
            data = json.dumps(payload, ensure_ascii=False).encode() if not isinstance(payload, bytes) else payload
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; frame-ancestors 'none'")
            if cookie:
                self.send_header('Set-Cookie', cookie)
            self.end_headers()
            self.wfile.write(data)

        def token(self):
            try:
                cookie = SimpleCookie(self.headers.get('Cookie', ''))
                return cookie['session'].value if 'session' in cookie else ''
            except Exception:
                return ''

        def authenticated(self):
            with lock:
                now = time.monotonic()
                expired = [key for key, end in sessions.items() if end <= now]
                for key in expired:
                    del sessions[key]
                return self.token() in sessions

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == '/health':
                return self.send(200, {'status': 'ok'})
            if path == '/api/state':
                state = queue.state()
                state['authenticated'] = self.authenticated()
                return self.send(200, state)
            names = {'/': ('index.html', 'text/html; charset=utf-8'),
                     '/operator': ('index.html', 'text/html; charset=utf-8'),
                     '/board': ('index.html', 'text/html; charset=utf-8'),
                     '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
                     '/style.css': ('style.css', 'text/css; charset=utf-8')}
            if path not in names:
                return self.send(404, {'error': 'Страница не найдена'})
            filename, mime = names[path]
            self.send(200, (ROOT / 'static' / filename).read_bytes(), mime)

        def do_POST(self):
            try:
                origin = self.headers.get('Origin')
                if origin and urlsplit(origin).netloc != self.headers.get('Host'):
                    raise QueueError('Недопустимый источник запроса', 403)
                if self.headers.get_content_type() != 'application/json':
                    raise QueueError('Требуется JSON', 415)
                length = int(self.headers.get('Content-Length', '0'))
                if length < 1 or length > 4096:
                    raise QueueError('Недопустимый размер запроса')
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise QueueError('Ожидается объект JSON')
                path = urlsplit(self.path).path
                if path == '/api/login':
                    candidate = data.get('password', '')
                    if not isinstance(candidate, str) or not secrets.compare_digest(candidate.encode(), password.encode()):
                        raise QueueError('Неверный пароль', 401)
                    token = secrets.token_urlsafe(32)
                    with lock:
                        if len(sessions) > 1000:
                            sessions.clear()
                        sessions[token] = time.monotonic() + 8 * 3600
                    return self.send(200, {'ok': True}, cookie=f'session={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=28800')
                if path == '/api/tickets':
                    return self.send(201, queue.issue(data.get('service')))
                if not self.authenticated():
                    raise QueueError('Войдите как оператор', 401)
                if path == '/api/next':
                    return self.send(200, queue.next(data.get('counter')))
                if path == '/api/finish':
                    return self.send(200, queue.finish(data.get('counter'), data.get('status')))
                if path == '/api/logout':
                    with lock:
                        sessions.pop(self.token(), None)
                    return self.send(200, {'ok': True}, cookie='session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0')
                raise QueueError('Неизвестная операция', 404)
            except QueueError as error:
                self.send(error.status, {'error': str(error)})
            except (ValueError, TypeError, json.JSONDecodeError):
                self.send(400, {'error': 'Некорректные данные'})
            except sqlite3.Error:
                self.send(503, {'error': 'База данных временно недоступна'})

    return ThreadingHTTPServer((host, port), Handler)


if __name__ == '__main__':
    server = make_server(os.environ.get('HOST', '127.0.0.1'), int(os.environ.get('PORT', '8086')),
                         os.environ.get('DATABASE', 'data/queue.db'))
    print(f'Queue server on {server.server_address}', flush=True)
    server.serve_forever()
