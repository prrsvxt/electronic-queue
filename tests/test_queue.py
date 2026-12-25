import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from app import Queue, QueueError, make_server


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'queue.db'
        self.q = Queue(self.path)

    def tearDown(self):
        self.temp.cleanup()

    def test_issue_unique_numbers(self):
        tickets = [self.q.issue('submit') for _ in range(3)]
        self.assertEqual([t['number'] for t in tickets], [1, 2, 3])
        self.assertEqual(len({t['code'] for t in tickets}), 3)

    def test_fifo_and_finish(self):
        first = self.q.issue('collect')
        self.q.issue('submit')
        self.assertEqual(self.q.next(1)['id'], first['id'])
        self.q.finish(1, 'done')
        self.assertEqual(self.q.state()['completed_today'], 1)
        self.assertEqual(self.q.next(1)['number'], 2)

    def test_busy_window_rejected(self):
        self.q.issue('submit'); self.q.issue('submit'); self.q.next(1)
        with self.assertRaises(QueueError):
            self.q.next(1)
        self.assertEqual(self.q.next(2)['number'], 2)

    def test_empty_queue_rejected(self):
        with self.assertRaises(QueueError):
            self.q.next(1)

    def test_validation(self):
        for service in ['invalid', '', None]:
            with self.assertRaises(QueueError): self.q.issue(service)
        for counter in [0, 3, True, '1']:
            with self.assertRaises(QueueError): self.q.next(counter)
        with self.assertRaises(QueueError): self.q.finish(1, 'waiting')

    def test_skip_and_double_finish(self):
        self.q.issue('submit'); self.q.next(1); self.q.finish(1, 'skipped')
        self.assertEqual(self.q.state()['tickets'], [])
        with self.assertRaises(QueueError): self.q.finish(1, 'done')

    def test_restart_persistence(self):
        ticket = self.q.issue('collect')
        self.assertEqual(Queue(self.path).state()['tickets'][0]['code'], ticket['code'])

    def test_concurrent_issue(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            tickets = list(pool.map(lambda _: self.q.issue('submit'), range(24)))
        self.assertEqual(sorted(t['number'] for t in tickets), list(range(1, 25)))

    def test_concurrent_call(self):
        self.q.issue('submit'); self.q.issue('collect')
        with ThreadPoolExecutor(max_workers=2) as pool:
            tickets = list(pool.map(self.q.next, [1, 2]))
        self.assertEqual(len({t['id'] for t in tickets}), 2)

    def test_queue_capacity(self):
        for _ in range(100): self.q.issue('consultation')
        with self.assertRaises(QueueError): self.q.issue('collect')


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.server = make_server(port=0, database=Path(self.temp.name) / 'test.db', password='test-password-only')
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(); self.temp.cleanup()

    def request(self, path, data=None, cookie=None, origin=None, raw=None):
        headers = {'Content-Type': 'application/json'}
        if cookie: headers['Cookie'] = cookie
        if origin: headers['Origin'] = origin
        body = raw if raw is not None else (json.dumps(data).encode() if data is not None else None)
        try:
            response = urllib.request.urlopen(urllib.request.Request(self.base + path, body, headers), timeout=3)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            return response.status, response.headers, json.loads(response.read())

    def test_health_and_access_control(self):
        self.assertEqual(self.request('/health')[0], 200)
        self.assertEqual(self.request('/api/next', {'counter': 1})[0], 401)
        self.assertEqual(self.request('/api/login', {'password': 'wrong'})[0], 401)

    def test_operator_session_lifecycle(self):
        status, headers, _ = self.request('/api/login', {'password': 'test-password-only'})
        self.assertEqual(status, 200)
        cookie = headers['Set-Cookie'].split(';')[0]
        self.assertIn('HttpOnly', headers['Set-Cookie'])
        self.assertEqual(self.request('/api/tickets', {'service': 'submit'})[0], 201)
        self.assertEqual(self.request('/api/next', {'counter': 1}, cookie)[0], 200)
        self.assertEqual(self.request('/api/finish', {'counter': 1, 'status': 'done'}, cookie)[0], 200)
        self.assertEqual(self.request('/api/logout', {}, cookie)[0], 200)
        self.assertEqual(self.request('/api/next', {'counter': 1}, cookie)[0], 401)

    def test_origin_and_invalid_json(self):
        self.assertEqual(self.request('/api/tickets', {'service': 'submit'}, origin='http://untrusted.invalid')[0], 403)
        self.assertEqual(self.request('/api/tickets', raw=b'{invalid')[0], 400)
        self.assertEqual(self.request('/api/tickets', raw=b'[]')[0], 400)


if __name__ == '__main__':
    unittest.main()
