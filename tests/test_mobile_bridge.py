"""Offline bridge tests. No account, network or student files are used."""
import hashlib
import io
import json
import threading
import unittest
from unittest.mock import MagicMock, patch

import mobile_bridge as bridge


PAPER = "/api/papers/" + "1" * 32
IMAGE = PAPER + "/pages/" + "a" * 32
SITE = "https://test-room.user123.chatgpt.site"
AUTH = "mock-test-bearer-value"
TOKEN = "T" * 40
TASK_ID = "9" * 32


def response(status, body=b"", **headers):
    obj = MagicMock()
    obj.__enter__.return_value = obj
    obj.status = status
    obj.getheader.side_effect = headers.get
    obj.read.side_effect = io.BytesIO(body).read
    return obj


def take_response(method="GET", path=PAPER, content_type="", raw=b"", **headers):
    attrs = {"X-Task-Id": TASK_ID, "X-Task-Method": method, "X-Task-Path": path,
             "X-Task-Type": content_type, "Content-Length": str(len(raw))}
    return response(200, raw, **{**attrs, **headers})


class RouteTests(unittest.TestCase):
    def test_only_paper_actions_are_forwarded(self):
        routes = {
            "GET": ["/api/health", "/api/status", "/api/papers", PAPER, IMAGE, IMAGE + "?thumb"],
            "PATCH": [PAPER],
            "DELETE": [PAPER],
            "POST": ["/api/upload", "/api/period", *(PAPER + "/" + action for action in (
                "pages", "analyze", "cancel", "copy", "export/report", "export/original",
                "export/variant", "export/key", "export/all",
            ))],
        }
        for method, paths in routes.items():
            for path in paths:
                with self.subTest(method=method, path=path):
                    self.assertTrue(bridge.allowed(method, path))

    def test_no_arbitrary_targets_or_local_management(self):
        for path in (
            "/", "/static/app.js", "/api/quit", "/api/papers/", "/api/papers/../quit",
            "/api/papers/%2e%2e/quit", PAPER + "/pages/" + ("0" * 31), PAPER + "/unknown",
            "http://127.0.0.1/api/status", "//example.invalid/api/papers", "/api/status\n",
            "/api/papers#x", "/api/papers?next=abc", IMAGE + "?thumb&next=/", None, {},
        ):
            for method in ("GET", "PATCH", "POST", "DELETE"):
                with self.subTest(method=method, path=path):
                    self.assertFalse(bridge.allowed(method, path))
        for method in ("TRACE", "GET ", "CONNECT", None, []):
            self.assertFalse(bridge.allowed(method, PAPER))
        self.assertFalse(bridge.allowed("GET", PAPER + "/analyze"))
        self.assertFalse(bridge.allowed("POST", IMAGE))


class BridgeTests(unittest.TestCase):
    def setUp(self):
        # Replace both transports for the entire test, including failing paths.
        self.local = self.enterContext(patch.object(bridge.http, "HTTPConnection"))
        self.remote = self.enterContext(patch.object(bridge.http, "HTTPSConnection"))
        self.proxies = self.enterContext(patch.object(bridge, "getproxies", return_value={}))
        self.bypass = self.enterContext(patch.object(bridge, "proxy_bypass", return_value=False))
        self.relay = bridge._Relay(SITE, AUTH)

    def test_connect_tunnel_targets_only_the_paired_origin(self):
        self.proxies.return_value = {"https": "http://proxy.test:3128"}
        self.remote.return_value.getresponse.return_value = response(204)
        self.assertIsNone(self.relay.take())
        self.remote.assert_called_once_with("proxy.test", 3128, timeout=45)
        tunnel = self.remote.return_value.set_tunnel
        tunnel.assert_called_once_with("test-room.user123.chatgpt.site", 443)
        self.assertNotIn(AUTH, str(tunnel.call_args))
        self.assertNotIn("X-Study-Client", str(tunnel.call_args))
        self.local.assert_not_called()

    def test_system_proxy_exclusions_are_respected(self):
        self.proxies.return_value = {"https": "http://proxy.test:3128"}
        self.bypass.return_value = True
        self.relay._connection()
        self.remote.assert_called_once_with("test-room.user123.chatgpt.site", timeout=45)
        self.remote.return_value.set_tunnel.assert_not_called()

    def test_reject_untrusted_sites_or_secrets_before_any_connections(self):
        for target in (
            "http://test.chatgpt.site", "https://chatgpt.site", "https://testchatgpt.site",
            SITE + ".invalid", SITE + "@example.invalid", SITE + ":123", SITE + "/relay",
            SITE + "#fragment", SITE + "?query", "https://a..chatgpt.site",
            "https://not-mine.invalid/path.chatgpt.site", "https://-bad.chatgpt.site",
        ):
            with self.subTest(target=target), self.assertRaises(ValueError):
                bridge.run(target, AUTH)
        with self.assertRaises(ValueError):
            bridge.run(SITE, AUTH + "\r\nInjected: x")
        with self.assertRaises(ValueError):
            bridge.run(SITE, AUTH, port="1234")
        self.assertEqual(bridge._Relay("https://demo.chatgpt.site/", AUTH).host, "demo.chatgpt.site")
        self.remote.assert_not_called()
        self.local.assert_not_called()

    def test_local_token_requires_app_and_never_leaves_loopback(self):
        h = response(200, b'{"app":"PaperStudy"}')
        index = response(200, f'<meta name="token" content="{TOKEN}">'.encode())
        self.local.return_value.getresponse.side_effect = [response(200, b'{"app":"other"}'), h, index]
        self.assertIsNone(bridge._token(17736))
        self.assertEqual(bridge._token(17736), TOKEN)
        self.local.assert_called_with("127.0.0.1", 17736, timeout=5)
        self.remote.assert_not_called()

    def test_upload_and_error_bytes_pass_through_with_credentials_separated(self):
        kind = "multipart/form-data; boundary=----WebKitFormBoundary41"
        contents = b"\x00\xff\r\n\x13"
        error = '{"error":"页数过多"}'.encode()
        self.remote.return_value.getresponse.side_effect = [
            take_response("POST", "/api/upload", kind, contents, Cookie="example",
                          **{"X-PaperStudy": "spoof", "X-Ignored": "unsafe"}),
            response(204),
        ]
        self.local.return_value.getresponse.return_value = response(
            409, error, **{"Content-Type": "application/json", "Set-Cookie": TOKEN})
        task = self.relay.take()
        bridge._process(self.relay, 17001, TOKEN, task, threading.Event())
        self.local.assert_called_once_with("127.0.0.1", 17001, timeout=420)
        self.local.return_value.request.assert_called_once_with(
            "POST", "/api/upload", body=contents, headers={"X-PaperStudy": TOKEN, "Content-Type": kind})
        self.remote.assert_called_with("test-room.user123.chatgpt.site", timeout=45)
        take, result = self.remote.return_value.request.call_args_list
        expected = {"OAI-Sites-Authorization": "Bearer " + AUTH,
                    "X-Study-Client": hashlib.sha256(("zhijuan-relay-auth-v1|" + AUTH).encode()).hexdigest()}
        self.assertEqual(take.args, ("GET", "/relay/take"))
        self.assertEqual(take.kwargs["headers"], expected)
        self.assertEqual(result.args, ("POST", "/relay/result/" + TASK_ID))
        self.assertEqual(result.kwargs["headers"], {
            **expected, "Content-Type": "application/json", "X-Task-Status": "409"})
        self.assertEqual(result.kwargs["body"], error)
        self.assertNotIn(TOKEN, str(self.remote.mock_calls))
        self.assertNotIn(AUTH, str(self.local.mock_calls))

    def test_local_content_types_and_token_redaction(self):
        for mime, body, code in (
            ("image/jpeg", b"\xff\xd8\xff", 200), ("application/pdf", b"%PDF", 200),
            ("application/zip", b"PK", 200), ("application/json; charset=utf-8", b"{}", 200),
            ("application/json", TOKEN.encode(), 502), ("text/html", b"untrusted", 502),
        ):
            with self.subTest(mime=mime):
                self.local.return_value.getresponse.return_value = response(
                    200, body, **{"Content-Type": mime})
                task = bridge._Task(TASK_ID, "GET", IMAGE, "", b"")
                result = bridge._forward(17000, TOKEN, task)
                self.assertEqual(result[0], code)
                if code == 200:
                    self.assertEqual(result[1:], (mime, body))
                self.assertNotIn(TOKEN.encode(), result[2])

    def test_untrusted_task_metadata_blocks_local_requests(self):
        for res in (
            take_response("POST", "/api/quit", "application/json", b"{}"),
            take_response("GET", "/"),
            take_response("PATCH", PAPER, "application/json\r\nX-evil: x", b"{}"),
            take_response("POST", "/api/upload", "text/plain", b"{}"),
            take_response("POST", "/api/upload", "multipart/form-data; boundary=x", b"",
                          **{"Content-Length": str(bridge._MAX_UPLOAD + 1)}),
        ):
            self.remote.return_value.getresponse.return_value = res
            code, mime, raw = bridge._forward(17000, TOKEN, self.relay.take())
            self.assertIn(code, (400, 403, 413, 415))
            self.assertEqual(mime, "application/json")
            self.assertIn("error", json.loads(raw))
        self.remote.return_value.getresponse.return_value = take_response(**{"X-Task-Id": "../take"})
        with self.assertRaises(ValueError):
            self.relay.take()
        self.local.assert_not_called()

    def test_no_redirects_and_idle_auth_or_expiry(self):
        self.remote.return_value.getresponse.side_effect = [
            response(302, Location="https://example.invalid"), response(204),
            response(401), response(410)]
        with self.assertRaises(ValueError):
            self.relay.take()
        self.assertEqual(self.remote.call_count, 1)
        self.assertIsNone(self.relay.take())
        with self.assertRaises(bridge._AuthError):
            self.relay.take()
        self.relay.submit(TASK_ID, (200, "application/json", AUTH.encode()))
        result = self.remote.return_value.request.call_args
        self.assertNotIn(AUTH.encode(), result.kwargs["body"])
        self.assertEqual(result.kwargs["headers"]["X-Task-Status"], "502")

    def test_result_retry_never_repeats_local_mutation(self):
        self.remote.return_value.getresponse.side_effect = [
            response(429), response(409), TimeoutError(), response(200)]
        self.local.return_value.getresponse.return_value = response(
            200, b"{}", **{"Content-Type": "application/json"})
        task = bridge._Task(TASK_ID, "DELETE", PAPER, "", b"")
        stop = threading.Event()
        with patch.object(stop, "wait", return_value=False) as pause:
            bridge._process(self.relay, 17001, TOKEN, task, stop)
        self.local.assert_called_once()
        self.assertEqual(self.remote.call_count, 4)
        self.assertEqual([c.args[0] for c in pause.call_args_list], [1, 2, 4])

    def test_transient_disconnects_back_off_and_then_stop_locally(self):
        events = []
        self.remote.return_value.getresponse.side_effect = [
            response(409), response(429), TimeoutError(), response(204)]
        with patch.object(bridge, "_token", return_value=TOKEN), \
                patch.object(bridge, "_alive", side_effect=[True] * 4 + [False]), \
                patch.object(threading.Event, "wait", return_value=False) as delay:
            bridge.run(SITE, AUTH, event_callback=events.append)
        self.assertEqual(events, ["offline", "offline", "offline", "online", "stopped"])
        self.assertEqual([c.args[0] for c in delay.call_args_list], [1, 2, 4])

    def test_up_to_four_concurrent_unique_tasks(self):
        events = []
        started = []
        release = threading.Event()
        def perform(relay, port, token, task, stop):
            started.append(task.id)
            if len(started) == 4:
                release.set()
            self.assertTrue(release.wait(3))

        def take():
            n = next(sequence)
            if n == 6:
                self.assertTrue(release.is_set())
                raise bridge._AuthError()
            return bridge._Task(str(n) * 32, "GET", PAPER, "", b"")

        sequence = iter([1, 1, 2, 3, 4, 5, 6])
        with patch.object(bridge, "_token", return_value=TOKEN), \
                patch.object(bridge, "_alive", return_value=True), \
                patch.object(bridge._Relay, "take", side_effect=take), \
                patch.object(bridge, "_process", side_effect=perform):
            bridge.run(SITE, AUTH, event_callback=events.append)
        self.assertCountEqual(started, [str(i) * 32 for i in range(1, 6)])
        self.assertEqual(events, ["online"] * 6 + ["unauthorized"])
