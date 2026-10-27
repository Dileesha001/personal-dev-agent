"""Explicit optional integration: real ASGI server, TLS and persistent API jobs."""
from datetime import datetime, timedelta, timezone
from http.client import HTTPSConnection
import ipaddress
import json
from pathlib import Path
import socket
import ssl
import tempfile
import threading
import time
import unittest

from personal_dev_agent.agent.service import AgentService
from personal_dev_agent.config import Settings
from personal_dev_agent.web.api import Router
from personal_dev_agent.web.asgi import Application, WebSettings
from personal_dev_agent.web.auth import OwnerAuth


class ApiHttpsIntegrationTests(unittest.TestCase):
    def test_real_https_login_durable_chat_retry_origin_and_logout(self):
        try:
            import uvicorn
            from cryptography import x509
            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import ec
            from cryptography.x509.oid import NameOID
        except ImportError:
            self.skipTest('Requires locked web and github extras for runtime and test certificate generation')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            key = ec.generate_private_key(ec.SECP256R1())
            name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'Local API integration')])
            now = datetime.now(timezone.utc)
            certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(days=1))
                .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]), critical=False)
                .sign(key, hashes.SHA256()))
            cert_path, key_path = root / 'local-cert.pem', root / 'local-key.pem'
            cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
            key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
            listener = socket.socket()
            listener.bind(('127.0.0.1', 0))
            port = listener.getsockname()[1]
            origin = f'https://127.0.0.1:{port}'
            settings = Settings(workspace=root)
            service = AgentService(settings)
            app = Application(Router(origin=origin, auth=OwnerAuth('integration-secret-' * 3), service=service),
                              WebSettings(origin, request_timeout=15))
            config = uvicorn.Config(app, log_level='error', access_log=False, proxy_headers=False,
                lifespan='on', ssl_certfile=str(cert_path), ssl_keyfile=str(key_path),
                limit_concurrency=16, timeout_graceful_shutdown=5)
            server = uvicorn.Server(config)
            thread = threading.Thread(target=server.run, kwargs={'sockets': [listener]}, daemon=True)
            context = ssl.create_default_context(cafile=str(cert_path))
            thread.start()
            cookie = None
            def exchange(method, path, payload=None, *, request_origin=origin):
                connection = HTTPSConnection('127.0.0.1', port, context=context, timeout=20)
                headers = {'Content-Type': 'application/json'}
                if method != 'GET':
                    headers['Origin'] = request_origin
                if cookie:
                    headers['Cookie'] = cookie
                try:
                    connection.request(method, path, None if payload is None else json.dumps(payload), headers)
                    response = connection.getresponse()
                    return response.status, {k.lower(): v for k, v in response.getheaders()}, response.read()
                finally:
                    connection.close()
            try:
                deadline = time.monotonic() + 10
                while not server.started and thread.is_alive() and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertTrue(server.started, 'TLS runtime failed to start')
                self.assertEqual(exchange('GET', '/api/conversations')[0], 401)
                self.assertEqual(exchange('GET', '/')[0], 200)
                status, headers, _ = exchange('POST', '/api/login', {'secret': 'integration-secret-' * 3})
                self.assertEqual(status, 200)
                self.assertIn('; Secure', headers['set-cookie'])
                self.assertIn('strict-transport-security', headers)
                cookie = headers['set-cookie'].split(';')[0]
                payload = {'message': 'hello from HTTPS', 'request_id': 'https-stable'}
                status, _, body = exchange('POST', '/api/chat', payload)
                self.assertEqual(status, 200, body)
                first = json.loads(body)
                self.assertIn('offline mock', first['reply'])
                status, _, body = exchange('POST', '/api/chat', payload)
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body)['job_id'], first['job_id'])
                path = '/api/conversations/' + first['conversation_id']
                self.assertEqual(exchange('DELETE', path, request_origin='https://evil.example')[0], 403)
                self.assertEqual(exchange('GET', path)[0], 200)
                self.assertEqual(exchange('DELETE', path)[0], 200)
                self.assertEqual(exchange('GET', '/api/jobs/' + first['job_id'])[0], 404)
                self.assertEqual(exchange('POST', '/api/logout')[0], 200)
                self.assertEqual(exchange('GET', '/api/session')[0], 401)
            finally:
                server.should_exit = True
                thread.join(10)
                app.close()
                listener.close()
                self.assertFalse(thread.is_alive(), 'TLS runtime did not shut down')
