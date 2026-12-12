import unittest

import requests

from rutracker import RutrackerClient, RutrackerError, RutrackerTopicUnavailable


class FakeResponse:
    def __init__(self, *, status_code: int = 200, text: str = "", content: bytes = b"") -> None:
        self.status_code = status_code
        self.text = text
        self.content = content or text.encode("utf-8")

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            error = requests.HTTPError(f"HTTP {self.status_code}")
            error.response = self
            raise error


class SequenceSession:
    def __init__(self, responses: list[FakeResponse]) -> None:
        self.responses = list(responses)
        self.get_calls = 0
        self.get_kwargs = []
        self.post_calls = 0
        self.cookies = {}

    def get(self, *args, **kwargs) -> FakeResponse:
        self.get_calls += 1
        self.get_kwargs.append(kwargs)
        return self.responses.pop(0)

    def post(self, *args, **kwargs) -> FakeResponse:
        self.post_calls += 1
        return self.responses.pop(0)


class RutrackerBackoffTests(unittest.TestCase):
    def _client(self, session: SequenceSession) -> RutrackerClient:
        client = RutrackerClient(
            "user",
            "pass",
            backoff_base_seconds=10,
            backoff_max_seconds=30,
        )
        client._session = session
        client._logged_in = True
        return client

    def test_direct_login_logs_safe_challenge_summary_and_reuses_it_during_cooldown(self):
        response = FakeResponse(status_code=403, text="<title>Just a moment...</title> captcha private-body")
        response.history = [FakeResponse(status_code=302)]
        session = SequenceSession([response])
        session.cookies["other"] = "private-cookie"
        client = self._client(session)
        with self.assertLogs("tg_torrent_drop", level="INFO") as logs:
            with self.assertRaisesRegex(RutrackerError, "HTTP 403"):
                client.login()
            result = client.diagnose()
        self.assertEqual(session.post_calls, 1)
        self.assertEqual(session.get_calls, 0)
        self.assertEqual(result["login_info"], {
            "status": 403, "page": "blocked", "challenge": True, "captcha": True, "redirects": 1,
        })
        self.assertEqual(result["cooldown_reason"], "HTTP 403")
        self.assertGreater(result["cooldown_seconds"], 0)
        text = "\n".join(logs.output)
        self.assertIn("status=403 page=blocked challenge=True captcha=True redirects=1", text)
        self.assertIn("reason=HTTP 403 seconds=", text)
        self.assertNotIn("private-", text + str(result))

    def test_diagnostics_separate_homepage_from_failed_login(self):
        client = self._client(SequenceSession([FakeResponse(), FakeResponse(status_code=403)]))
        result = client.diagnose()
        self.assertEqual(result["http_status"], 200)
        self.assertEqual(result["login_info"]["status"], 403)
        self.assertFalse(result["login_ok"])
        self.assertEqual(result["cooldown_reason"], "HTTP 403")

    def test_direct_login_success_after_cooldown_clears_previous_error(self):
        session = SequenceSession([FakeResponse(), FakeResponse(text="logout")])
        client = self._client(session)
        client._last_login_info = {"status": 403}
        session.cookies["bb_session"] = "private-cookie"
        result = client.diagnose()
        self.assertTrue(result["login_ok"])
        self.assertEqual(result["login_info"]["status"], 200)
        self.assertEqual(result["login_info"]["page"], "normal")
        self.assertEqual(result["cooldown_seconds"], 0)
        self.assertNotIn("private-cookie", str(result))

    def test_search_sets_cooldown_after_http_503(self) -> None:
        session = SequenceSession([FakeResponse(status_code=503, text="busy")])
        client = self._client(session)

        with self.assertRaisesRegex(RutrackerError, "отложен"):
            client.search("movie")

        self.assertEqual(session.get_calls, 1)
        self.assertEqual(client._cooldown_reason, "HTTP 503")
        self.assertGreater(client._cooldown_remaining_seconds(), 0)

    def test_search_uses_active_cooldown_without_http_request(self) -> None:
        session = SequenceSession([FakeResponse(status_code=503, text="busy")])
        client = self._client(session)

        with self.assertRaises(RutrackerError):
            client.search("movie")

        with self.assertRaisesRegex(RutrackerError, "временно на паузе"):
            client.search("movie")

        self.assertEqual(session.get_calls, 1)

    def test_backoff_doubles_after_repeated_failures(self) -> None:
        session = SequenceSession([
            FakeResponse(status_code=503, text="busy"),
            FakeResponse(status_code=503, text="busy"),
        ])
        client = self._client(session)

        with self.assertRaises(RutrackerError):
            client.search("movie")

        client._cooldown_until = 0

        with self.assertRaises(RutrackerError):
            client.search("movie")

        self.assertEqual(client._backoff_current_seconds, 20)

    def test_successful_search_clears_previous_backoff(self) -> None:
        session = SequenceSession([FakeResponse(text="<html><body><table></table></body></html>")])
        client = self._client(session)
        client._backoff_current_seconds = 10
        client._cooldown_reason = "HTTP 503"
        client._cooldown_until = 0

        self.assertEqual(client.search("movie"), [])

        self.assertEqual(client._backoff_current_seconds, 0)
        self.assertEqual(client._cooldown_reason, "")

    def test_search_can_limit_torrent_age_with_tm_parameter(self) -> None:
        session = SequenceSession([FakeResponse(text="<html><body><table></table></body></html>")])
        client = self._client(session)

        client.search("movie", torrent_age_days=32)

        self.assertEqual(session.get_kwargs[0]["params"], {"nm": "movie", "tm": "32"})

    def test_search_ignores_unsupported_torrent_age_value(self) -> None:
        session = SequenceSession([FakeResponse(text="<html><body><table></table></body></html>")])
        client = self._client(session)

        client.search("movie", torrent_age_days=99)

        self.assertEqual(session.get_kwargs[0]["params"], {"nm": "movie"})

    def test_diagnostics_reports_active_cooldown_without_http_request(self) -> None:
        session = SequenceSession([])
        client = self._client(session)
        client._set_backoff("капча")

        result = client.diagnose()

        self.assertIn("временно на паузе", result["error"])
        self.assertEqual(session.get_calls, 0)

    def test_get_topic_title_404_raises_unavailable_without_backoff(self) -> None:
        session = SequenceSession([FakeResponse(status_code=404, text="not found")])
        client = self._client(session)

        with self.assertRaises(RutrackerTopicUnavailable):
            client.get_topic_title("123")

        self.assertEqual(client._cooldown_remaining_seconds(), 0)

    def test_get_topic_title_deleted_page_raises_unavailable_without_backoff(self) -> None:
        session = SequenceSession([FakeResponse(text="<html><body>Такой темы не существует</body></html>")])
        client = self._client(session)

        with self.assertRaises(RutrackerTopicUnavailable):
            client.get_topic_title("123")

        self.assertEqual(client._cooldown_remaining_seconds(), 0)


if __name__ == "__main__":
    unittest.main()
