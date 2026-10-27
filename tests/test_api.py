"""Offline ASGI contract and adversarial HTTP boundary checks."""
import asyncio
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from personal_dev_agent.__main__ import main
from personal_dev_agent.agent.service import AgentService
from personal_dev_agent.config import ConfigurationError, Settings, load_settings
from personal_dev_agent.web.api import Router, result
from personal_dev_agent.web.asgi import Application, WebSettings, create_app
from personal_dev_agent.web.auth import OwnerAuth


class ApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.settings = Settings(workspace=Path(self.temp.name))
        self.service = AgentService(self.settings)
        self.auth = OwnerAuth('test-secret-' * 4)
        self.origin = 'https://agent.example'
        self.router = Router(origin=self.origin, auth=self.auth, service=self.service)
        self.app = Application(self.router, WebSettings(self.origin, body_timeout=.15, request_timeout=.4))
        self.cookie = 'agent_session=' + self.auth.login('test-secret-' * 4)

    async def asyncTearDown(self):
        self.app.close()
        # All blocking test operations are explicitly released in their own finally blocks.
        for _ in range(100):
            if not self.app._operations and not self.router.browser_jobs._active:
                break
            await asyncio.sleep(.01)
        self.assertFalse(self.app._operations, 'API operation failed to stop')
        self.assertFalse(self.router.browser_jobs._active, 'Browser job failed to stop')
        self.temp.cleanup()

    async def call(self, method='GET', path='/api/session', payload=None, *, headers=None,
                   events=None, receive=None, scope_changes=None, authenticated=True):
        body = b'' if payload is None else json.dumps(payload).encode()
        defaults = [(b'host', b'agent.example')]
        if authenticated:
            defaults.append((b'cookie', self.cookie.encode()))
        if method not in {'GET', 'HEAD'}:
            defaults.append((b'origin', self.origin.encode()))
        if payload is not None:
            defaults.extend([(b'content-type', b'application/json'), (b'content-length', str(len(body)).encode())])
        if headers is not None:
            defaults = headers
        scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'method': method,
                 'path': path, 'raw_path': path.encode(), 'query_string': b'',
                 'scheme': 'https', 'headers': defaults}
        scope.update(scope_changes or {})
        if receive is None:
            queue = asyncio.Queue()
            for event in events if events is not None else [{'type': 'http.request', 'body': body}]:
                queue.put_nowait(event)
            receive = queue.get
        sent = []
        async def send(event):
            sent.append(event)
        await self.app(scope, receive, send)
        return sent

    def response(self, sent):
        self.assertEqual([event['type'] for event in sent], ['http.response.start', 'http.response.body'])
        return sent[0]['status'], dict(sent[0]['headers']), json.loads(sent[1]['body'])

    async def test_login_session_logout_secure_cookie_and_security_headers(self):
        status, _, data = self.response(await self.call(authenticated=False))
        self.assertEqual((status, data['code']), (401, 'authentication_required'))
        status, headers, data = self.response(await self.call('POST', '/api/login',
            {'secret': 'test-secret-' * 4}, authenticated=False))
        self.assertEqual(status, 200)
        for flag in (b'HttpOnly', b'SameSite=Strict', b'Secure', b'Path=/'):
            self.assertIn(flag, headers[b'set-cookie'])
        self.assertEqual(headers[b'cache-control'], b'no-store')
        self.assertEqual(headers[b'x-content-type-options'], b'nosniff')
        self.assertEqual(headers[b'x-frame-options'], b'DENY')
        self.assertEqual(headers[b'referrer-policy'], b'no-referrer')
        self.assertIn(b"frame-ancestors 'none'", headers[b'content-security-policy'])
        self.assertIn(b'max-age=', headers[b'strict-transport-security'])
        self.cookie = headers[b'set-cookie'].split(b';')[0].decode()
        self.assertEqual(self.response(await self.call())[0], 200)
        status, headers, _ = self.response(await self.call('POST', '/api/logout'))
        self.assertEqual(status, 200)
        self.assertIn(b'Max-Age=0; Secure', headers[b'set-cookie'])
        self.assertEqual(self.response(await self.call())[0], 401)

    async def test_host_scheme_origin_fetch_metadata_and_forwarding_fail_closed(self):
        cases = [
            ([(b'host', b'evil.example')], {}),
            ([(b'host', b'agent.example')], {'scheme': 'http'}),
            ([(b'host', b'agent.example'), (b'x-forwarded-proto', b'https'),
              (b'x-forwarded-host', b'agent.example')], {'scheme': 'http'}),
            ([(b'host', b'agent.example'), (b'origin', b'https://evil.example')], {}),
            ([(b'host', b'agent.example'), (b'origin', b'null')], {}),
            ([(b'host', b'agent.example'), (b'sec-fetch-site', b'cross-site')], {}),
            ([(b'host', b'agent.example'), (b'sec-fetch-site', b'same-site')], {}),
        ]
        for headers, changes in cases:
            with self.subTest(headers=headers):
                status, _, data = self.response(await self.call('POST', '/api/login',
                    {'secret': 'test-secret-' * 4}, headers=headers, scope_changes=changes))
                self.assertEqual(status, 403)
                self.assertIn(data['code'], {'origin_rejected', 'origin_required'})
        # A valid session cannot replace CSRF origin validation on a mutation.
        headers = [(b'host', b'agent.example'), (b'cookie', self.cookie.encode())]
        self.assertEqual(self.response(await self.call('POST', '/api/logout', headers=headers))[0], 403)
        # HTTPS metadata comes only from the ASGI server, not a header interpreted here.
        self.assertEqual(self.response(await self.call(headers=headers + [(b'x-forwarded-host', b'evil.example')]))[0], 200)

    async def test_ambiguous_headers_encoding_and_body_limits_rejected_before_read(self):
        base = [(b'host', b'agent.example'), (b'origin', self.origin.encode())]
        cases = [
            ([(b'host', b'agent.example')], 400),
            ([(b'content-length', b'1'), (b'content-length', b'1')], 400),
            ([(b'cookie', b'x=y'), (b'cookie', self.cookie.encode())], 400),
            ([(b'content-length', b'-1')], 400),
            ([(b'content-length', b' 1')], 400),
            ([(b'content-length', b'999999999')], 400),
            ([(b'transfer-encoding', b'chunked')], 400),
            ([(b'content-encoding', b'gzip')], 400),
            ([(b'content-length', b'4097')], 413),
            ([(b'x-large', b'x' * 32769)], 431),
            ([(b'x-test', b'a\r\nb')], 400),
        ]
        async def unread():
            self.fail('Rejected request body must not be read')
        for extra, expected in cases:
            with self.subTest(extra=extra[0][0]):
                status, _, data = self.response(await self.call('POST', '/api/login',
                    headers=base + extra, receive=unread))
                self.assertEqual(status, expected)
                self.assertIn('code', data)
        self.assertEqual(self.response(await self.call('POST', '/api/chat', headers=base +
            [(b'cookie', self.cookie.encode()), (b'content-length', b'16385')], receive=unread))[0], 413)

    async def test_streamed_size_mismatch_invalid_json_and_types(self):
        base = [(b'host', b'agent.example'), (b'origin', self.origin.encode()),
                (b'cookie', self.cookie.encode()), (b'content-type', b'application/json')]
        events = [{'type': 'http.request', 'body': b'x' * 10000, 'more_body': True},
                  {'type': 'http.request', 'body': b'y' * 7000}]
        self.assertEqual(self.response(await self.call('POST', '/api/chat', headers=base, events=events))[0], 413)
        for body in (b'{', b'[]', b'null', b'{"message":"a","message":"b"}',
                     b'{"message":NaN}', b'\xff', b'[' * 2000):
            with self.subTest(body=body[:20]):
                self.assertEqual(self.response(await self.call('POST', '/api/chat', headers=base,
                    events=[{'type': 'http.request', 'body': body}]))[0], 400)
        for length in (1, 100):
            self.assertEqual(self.response(await self.call('POST', '/api/chat', headers=base +
                [(b'content-length', str(length).encode())], events=[{'type': 'http.request', 'body': b'{}'}]))[0], 400)
        for payload in ({'message': 'hi', 'owner_id': 'other'}, {'message': 4},
                        {'message': 'hi', 'request_id': []}, {'message': 'hi', 'conversation_id': {}}):
            self.assertEqual(self.response(await self.call('POST', '/api/chat', payload))[0], 400)
        self.assertEqual(self.service.store.history(), [])

    async def test_slow_trickle_has_absolute_body_deadline_and_disconnect_does_not_submit(self):
        calls = 0
        async def trickle():
            nonlocal calls
            calls += 1
            await asyncio.sleep(.03)
            return {'type': 'http.request', 'body': b' ', 'more_body': True}
        start = time.monotonic()
        status, _, data = self.response(await self.call('POST', '/api/chat', receive=trickle))
        self.assertEqual((status, data['code']), (408, 'body_timeout'))
        self.assertLess(time.monotonic() - start, 1)
        self.assertGreater(calls, 1)
        sent = await self.call('POST', '/api/chat', events=[{'type': 'http.disconnect'}])
        self.assertEqual(sent, [])
        self.assertEqual(self.service.store.history(), [])

    async def test_logout_during_body_receipt_is_rechecked_before_dispatch(self):
        received = False
        async def revoked_body():
            nonlocal received
            if received:
                await asyncio.Event().wait()
            received = True
            self.auth.logout(self.cookie)
            return {'type': 'http.request', 'body': b'{"message":"private"}'}
        status, _, data = self.response(await self.call('POST', '/api/chat', receive=revoked_body))
        self.assertEqual((status, data['code']), (401, 'authentication_required'))
        self.assertEqual(self.service.store.history(), [])

    async def test_body_admission_is_bounded_and_releases_on_cancellation(self):
        entered = 0
        async def waiting_body():
            nonlocal entered
            entered += 1
            await asyncio.Event().wait()
        tasks = [asyncio.create_task(self.call(receive=waiting_body)) for _ in range(8)]
        try:
            while entered < 8:
                await asyncio.sleep(0)
            self.assertEqual(self.response(await self.call())[0], 429)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        self.assertEqual(self.response(await self.call())[0], 200)

    async def test_dispatch_timeout_keeps_capacity_until_work_exits(self):
        release = threading.Event()
        seen = []
        def blocked(request, body, cancel):
            seen.append(cancel)
            release.wait(3)
            return result(200, {'ok': True})
        try:
            with patch.object(self.router, 'handle', side_effect=blocked):
                replies = await asyncio.gather(*(self.call() for _ in range(4)))
                self.assertTrue(all(self.response(reply)[0] == 504 for reply in replies))
                self.assertEqual(len(seen), 4)
                self.assertTrue(all(cancel.is_set() for cancel in seen))
                self.assertEqual(self.response(await self.call())[0], 429)
        finally:
            release.set()
        for _ in range(100):
            if not self.app._operations:
                break
            await asyncio.sleep(.01)
        self.assertEqual(self.response(await self.call())[0], 200)

    async def test_disconnect_and_task_cancellation_signal_dispatch(self):
        for task_cancellation in (False, True):
            started = threading.Event()
            release = threading.Event()
            cancels = []
            def blocked(request, body, cancel):
                cancels.append(cancel)
                started.set()
                release.wait(3)
                return result(200, {})
            count = 0
            async def receiver():
                nonlocal count
                count += 1
                if count == 1:
                    return {'type': 'http.request', 'body': b''}
                while not started.is_set():
                    await asyncio.sleep(.005)
                if task_cancellation:
                    await asyncio.Event().wait()
                return {'type': 'http.disconnect'}
            try:
                with patch.object(self.router, 'handle', side_effect=blocked):
                    task = asyncio.create_task(self.call(receive=receiver))
                    if task_cancellation:
                        while not started.is_set():
                            await asyncio.sleep(.005)
                        task.cancel()
                        with self.assertRaises(asyncio.CancelledError):
                            await task
                    else:
                        self.assertEqual(await task, [])
                    self.assertTrue(cancels[0].is_set())
            finally:
                release.set()
            while self.app._operations:
                await asyncio.sleep(.01)

    async def test_real_chat_retry_history_evidence_and_delete(self):
        # The real offline process may take longer to start on Windows.
        self.app.settings = WebSettings(self.origin, request_timeout=15)
        payload = {'message': 'hello', 'request_id': 'asgi-stable'}
        status, _, original = self.response(await self.call('POST', '/api/chat', payload))
        self.assertEqual(status, 200)
        status, _, retry = self.response(await self.call('POST', '/api/chat', payload))
        self.assertEqual((status, retry['job_id']), (200, original['job_id']))
        self.assertEqual(self.response(await self.call('POST', '/api/chat',
            {'message': 'changed', 'request_id': 'asgi-stable'}))[0], 409)
        self.assertEqual(len(self.response(await self.call(path='/api/conversations'))[2]), 1)
        self.assertEqual(self.response(await self.call(path='/api/jobs/' + original['job_id']))[0], 200)
        path = '/api/conversations/' + original['conversation_id']
        self.assertEqual(self.response(await self.call('DELETE', path))[0], 200)
        self.assertEqual(self.response(await self.call(path=path))[0], 404)

    async def test_accepted_browser_job_survives_a_lost_http_response(self):
        # HTTP cancellation belongs to dispatch; an accepted job has its own event.
        with patch.object(self.app, '_send', side_effect=OSError('Disconnected')):
            self.assertEqual(await self.call('POST', '/api/jobs',
                {'message': 'keep accepted job', 'request_id': 'lost-response'}), [])
        record = None
        for _ in range(300):
            record = self.service.store.find_request('lost-response')
            if record and record['status'] not in {'queued', 'running'}:
                break
            await asyncio.sleep(.01)
        self.assertEqual(record['status'], 'completed')
        status, _, lookup = self.response(await self.call(path='/api/requests/lost-response'))
        self.assertEqual((status, lookup['id']), (200, record['id']))

    async def test_unknown_methods_paths_and_errors_remain_structured_and_safe(self):
        for path, changes in [('/api//session', {}), ('/api/session/', {}),
                              ('/api/session', {'query_string': b'secret=private'}),
                              ('/api/session', {'raw_path': b'/api/%73ession'}),
                              ('/api/session', {'root_path': '/mount'})]:
            status, _, data = self.response(await self.call(path=path, scope_changes=changes))
            self.assertEqual(status, 400)
            self.assertNotIn('private', json.dumps(data))
        status, headers, data = self.response(await self.call('PUT', '/api/chat'))
        self.assertEqual(status, 405)
        self.assertEqual(headers[b'allow'], b'POST')
        self.assertEqual(self.response(await self.call(path='/api/connectors/github', authenticated=False))[0], 401)
        self.assertEqual(self.response(await self.call(path='/api/connectors/github'))[0], 404)
        with patch.object(self.service.store, 'history', side_effect=RuntimeError('secret-database-path')):
            status, _, data = self.response(await self.call(path='/api/conversations'))
        self.assertEqual(status, 500)
        self.assertEqual(data['code'], 'internal_error')
        self.assertNotIn('secret', json.dumps(data))

    async def test_lifespan_shutdown_and_websocket_rejection(self):
        events = asyncio.Queue()
        for name in ('lifespan.startup', 'lifespan.shutdown'):
            events.put_nowait({'type': name})
        messages = []
        async def send(event):
            messages.append(event)
        await self.app({'type': 'lifespan'}, events.get, send)
        self.assertEqual([m['type'] for m in messages], ['lifespan.startup.complete', 'lifespan.shutdown.complete'])
        self.assertEqual(self.response(await self.call())[0], 503)
        messages.clear()
        await self.app({'type': 'websocket'}, events.get, send)
        self.assertEqual(messages, [{'type': 'websocket.close', 'code': 1008}])


class WebConfigurationTests(unittest.TestCase):
    def test_secret_is_accepted_without_being_retained_by_core_settings(self):
        settings = load_settings({'AGENT_OWNER_SECRET': 'private-secret-' * 4,
                                  'AGENT_PUBLIC_ORIGIN': 'https://agent.example'})
        self.assertNotIn('private-secret', repr(settings))
        self.assertNotIn('AGENT_OWNER_SECRET', vars(settings))

    def test_factory_validates_before_creating_state(self):
        cases = [{}, {'AGENT_PUBLIC_ORIGIN': 'http://agent.example'},
                 {'AGENT_PUBLIC_ORIGIN': 'https://agent.example', 'AGENT_OWNER_SECRET': 'short'},
                 {'AGENT_PUBLIC_ORIGIN': 'https://agent.example', 'WEB_CONCURRENCY': '2'}]
        for env in cases:
            with self.subTest(env=list(env)), patch.dict(os.environ, env, clear=True), patch(
                    'personal_dev_agent.web.asgi.AgentService') as service:
                with self.assertRaises(ValueError):
                    create_app()
                service.assert_not_called()

    def test_valid_hosted_factory_builds_authenticated_persistent_service(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
                'AGENT_WORKSPACE': directory, 'AGENT_OWNER_SECRET': 'factory-secret-' * 4,
                'AGENT_PUBLIC_ORIGIN': 'https://agent.example'}, clear=True):
            app = create_app()
            try:
                self.assertEqual(app.router.service.store.owner_id, 'local-owner')
                token = app.router.auth.login('factory-secret-' * 4)
                self.assertEqual(app.router.auth.owner('agent_session=' + token), 'local-owner')
                self.assertEqual(app.router.service.store.history(), [])
            finally:
                app.close()

    def test_origin_and_deadlines_are_strict_and_errors_sanitized(self):
        for origin in (None, '', 'http://agent.example', 'https://agent.example/', 'https://a.example/path',
                       'https://user:private@agent.example', 'https://agent.example?private=1',
                       'https://*.example', 'https://UPPER.example', 'https://agent.example:99999'):
            with self.subTest(origin=origin), self.assertRaises(ConfigurationError) as caught:
                WebSettings(origin)
            self.assertNotIn('private', str(caught.exception))
        for value in ('nan', 'inf', '-1', '0', '9999', 'private'):
            with self.subTest(value=value), self.assertRaises(ConfigurationError):
                WebSettings.from_environment({'AGENT_PUBLIC_ORIGIN': 'https://agent.example',
                    'AGENT_HTTP_REQUEST_TIMEOUT_SECONDS': value})
        with self.assertRaises(ConfigurationError):
            WebSettings('https://agent.example', body_timeout=5, request_timeout=1)

    def test_cli_missing_secret_has_safe_error_and_no_traceback(self):
        with patch.dict(os.environ, {}, clear=True), patch('sys.argv', ['personal_dev_agent', '--web']), patch(
                'sys.stderr', new_callable=io.StringIO) as stderr:
            with self.assertRaises(SystemExit) as caught:
                main()
        self.assertEqual(caught.exception.code, 2)
        self.assertIn('AGENT_OWNER_SECRET', stderr.getvalue())
        self.assertNotIn('Traceback', stderr.getvalue())

    def test_documented_preview_environment_starts_on_loopback(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
                'AGENT_WORKSPACE': directory, 'AGENT_OWNER_SECRET': 'preview-secret-' * 4}, clear=True), patch(
                'sys.argv', ['personal_dev_agent', '--web']), patch('sys.stdout', new_callable=io.StringIO), patch(
                'personal_dev_agent.web.server.ThreadingHTTPServer') as server:
            main()
            self.assertEqual(server.call_args.args[0], ('127.0.0.1', 8765))
            server.return_value.__enter__.return_value.serve_forever.assert_called_once()
