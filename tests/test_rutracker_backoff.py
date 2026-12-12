import unittest

import requests

from rutracker import RutrackerClient, RutrackerError, RutrackerTopicUnavailable


LOGIN_URL = "https://rutracker.org/forum/login.php"
INDEX_URL = "https://rutracker.org/forum/index.php"
FORM = """
<form method="post" action="login.php">
    <input name="login_username"><input name="login_password" type="password">
</form>"""
SIGNED_IN = '<a href="login.php?logout=1">Выход</a>'


class FakeResponse:
    def __init__(self, *, status_code=200, text="", content=b"", headers=None, cookies=None) -> None:
        self.headers = headers or {}
        self.cookies = cookies or {}
        self.encoding = "utf-8"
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
        self.get_urls = []
        self.post_calls = 0
        self.cookies = {}

    def get(self, *args, **kwargs) -> FakeResponse:
        self.get_calls += 1
        self.get_kwargs.append(kwargs)
        self.get_urls.append(args[0])
        return self._next_response()

    def post(self, *args, **kwargs) -> FakeResponse:
        self.post_calls += 1
        self.post_url = args[0]
        self.post_kwargs = kwargs
        self.cookies_at_post = dict(self.cookies)
        return self._next_response()

    def _next_response(self):
        resp = self.responses.pop(0)
        if isinstance(resp, Exception):
            raise resp
        self.cookies.update(resp.cookies)
        return resp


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
        response = FakeResponse(status_code=403, text="<title>Just a moment...</title> cap_code private-body")
        response.history = [FakeResponse(status_code=302)]
        session = SequenceSession([FakeResponse(text=FORM), response])
        session.cookies["other"] = "private-cookie"
        client = self._client(session)
        with self.assertLogs("tg_torrent_drop", level="INFO") as logs:
            with self.assertRaisesRegex(RutrackerError, "HTTP 403"):
                client.login()
            result = client.diagnose()
        self.assertEqual(session.post_calls, 1)
        self.assertEqual(session.get_calls, 1)
        self.assertEqual(result["login_info"], {
            "stage": "submit", "challenge_source": "html",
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
        session = SequenceSession([
            FakeResponse(), FakeResponse(text=FORM), FakeResponse(text=SIGNED_IN, cookies={"bb_session": "new"}),
        ])
        client = self._client(session)
        client._last_login_info = {"status": 403}
        session.cookies["bb_session"] = "private-cookie"
        result = client.diagnose()
        self.assertTrue(result["login_ok"])
        self.assertEqual(result["login_info"]["status"], 200)
        self.assertEqual(result["login_info"]["page"], "normal")
        self.assertEqual(result["cooldown_seconds"], 0)
        self.assertNotIn("private-cookie", str(result))

    def test_form_submission_is_scoped_and_preserves_session_and_fields(self):
        form = FORM.replace("</form>", """
            <input type="hidden" name="token" value="private-token">
            <input type="hidden" name="login_password" value="not-the-password">
            <input type="submit" name="login" value="Войти">
            <a href="/captcha-faq">captcha</a>
        </form>""")
        session = SequenceSession([
            FakeResponse(text=form, cookies={"guest": "private-guest"}),
            FakeResponse(status_code=302, cookies={"bb_session": "private-session"},
                         headers={"Location": "index.php"}),
            FakeResponse(text=SIGNED_IN),
        ])
        client = self._client(session)
        session.cookies["bb_session"] = "private-old"
        with self.assertLogs("tg_torrent_drop", level="INFO") as logs:
            client.login()
        self.assertTrue(client._logged_in)
        self.assertEqual(session.get_urls, [LOGIN_URL, INDEX_URL])
        self.assertEqual(session.post_url, LOGIN_URL)
        self.assertEqual(session.cookies_at_post, {"guest": "private-guest"})
        self.assertEqual(session.post_kwargs["data"], {
            "token": "private-token", "login_username": "user", "login_password": "pass", "login": "Войти",
        })
        self.assertFalse(session.post_kwargs["allow_redirects"])
        self.assertEqual(client._last_login_info["stage"], "verify")
        self.assertEqual(client._last_login_info["redirects"], 1)
        self.assertNotIn("private-", str(logs.output) + str(client._last_login_info))

    def test_form_declared_charset_is_used_for_cyrillic(self):
        session = SequenceSession([
            FakeResponse(text=FORM.replace("<form ", '<form accept-charset="windows-1251" ')),
            FakeResponse(text=SIGNED_IN, cookies={"bb_session": "new"}),
        ])
        client = self._client(session)
        client._username = "Иван"
        client.login()
        data = session.post_kwargs["data"]
        self.assertEqual(data["login_username"], "Иван".encode("cp1251"))
        self.assertEqual(data["login"], "Вход".encode("cp1251"))

    def test_challenge_header_stops_even_http_200_before_post(self):
        for status in (200, 403, 503):
            with self.subTest(status=status):
                session = SequenceSession([FakeResponse(
                    status_code=status, text=FORM, headers={"Cf-Mitigated": "challenge"},
                )])
                client = self._client(session)
                with self.assertRaisesRegex(RutrackerError, "проверка браузера"):
                    client.login()
                report = client.diagnose()
                self.assertEqual(session.post_calls, 0)
                self.assertEqual(session.get_calls, 1)
                self.assertFalse(report["login_ok"])
                self.assertEqual(report["login_info"]["stage"], "form")
                self.assertEqual(report["login_info"]["page"], "blocked")
                self.assertEqual(report["login_info"]["challenge_source"], "header")

    def test_index_challenge_stops_diagnostics_before_form(self):
        session = SequenceSession([FakeResponse(headers={"cf-mitigated": "challenge"})])
        result = self._client(session).diagnose()
        self.assertEqual(result["page_type"], "blocked")
        self.assertEqual(result["login_info"]["stage"], "index")
        self.assertEqual(session.post_calls, 0)

    def test_verification_challenge_overrides_new_session_cookie(self):
        session = SequenceSession([
            FakeResponse(), FakeResponse(text=FORM),
            FakeResponse(status_code=302, cookies={"bb_session": "new"}),
            FakeResponse(status_code=403, headers={"cf-mitigated": "challenge"}),
        ])
        client = self._client(session)
        report = client.diagnose()
        self.assertFalse(report["login_ok"])
        self.assertFalse(client._logged_in)
        self.assertEqual(report["login_info"]["stage"], "verify")
        self.assertEqual(report["login_info"]["challenge_source"], "header")
        self.assertEqual(report["cooldown_reason"], "HTTP 403")
        self.assertEqual(session.post_calls, 1)

    def test_missing_or_untrusted_form_never_receives_password(self):
        for body in ("maintenance", FORM.replace("login.php", "https://other.invalid/login.php"),
                     FORM.replace("login.php", "other.php"), FORM.replace("post", "get")):
            with self.subTest(body=body):
                session = SequenceSession([FakeResponse(text=body)])
                client = self._client(session)
                with self.assertRaisesRegex(RutrackerError, "стандартная форма"):
                    client.login()
                self.assertEqual(session.post_calls, 0)
                self.assertFalse(client._logged_in)
                self.assertTrue(client.cooldown_active)

    def test_do_not_replay_post_on_307_or_308(self):
        for code in (307, 308):
            session = SequenceSession([
                FakeResponse(text=FORM),
                FakeResponse(status_code=code, headers={"Location": "https://other.invalid/"}),
            ])
            with self.assertRaises(RutrackerError):
                self._client(session).login()
            self.assertFalse(session.post_kwargs["allow_redirects"])
            self.assertEqual(session.post_calls, 1)
            self.assertEqual(session.get_calls, 1)

    def test_captcha_before_post_and_after_post_with_cookie(self):
        captcha = FakeResponse(text=FORM + '<input name="cap_code">', cookies={"bb_session": "guest"})
        for prefix in ([], [FakeResponse(text=FORM)]):
            session = SequenceSession([FakeResponse(), *prefix, captcha])
            result = self._client(session).diagnose()
            self.assertTrue(result["captcha"])
            self.assertFalse(result["login_ok"])
            self.assertEqual(session.post_calls, len(prefix))
            self.assertEqual(result["cooldown_reason"], "капча")

    def test_old_cookie_or_guest_cookie_does_not_prove_authentication(self):
        for body, reason in ((FORM, "сессия не подтверждена"),
                             (FORM + "Неверный пароль", "неверные данные входа")):
            session = SequenceSession([
                FakeResponse(), FakeResponse(text=FORM), FakeResponse(text=body, cookies={"bb_session": "guest"}),
            ])
            session.cookies["bb_session"] = "stale"
            client = self._client(session)
            result = client.diagnose()
            self.assertFalse(result["login_ok"])
            self.assertFalse(client._logged_in)
            self.assertEqual(result["cooldown_reason"], reason)
            self.assertNotIn("bb_session", session.cookies_at_post)

    def test_diagnostics_reuse_verified_session_without_new_login(self):
        session = SequenceSession([FakeResponse(text=SIGNED_IN)])
        session.cookies["bb_session"] = "private"
        result = self._client(session).diagnose()
        self.assertTrue(result["login_ok"])
        self.assertEqual(result["login_info"]["stage"], "index")
        self.assertEqual(session.post_calls, 0)

    def test_expired_session_retries_once_and_does_not_report_false_empty_results(self):
        for response in (FORM, "<table></table>"):
            session = SequenceSession([
                FakeResponse(text=FORM), FakeResponse(text=FORM),
                FakeResponse(text=SIGNED_IN, cookies={"bb_session": "new"}), FakeResponse(text=response),
            ])
            session.cookies["bb_session"] = "expired"
            client = self._client(session)
            if response == FORM:
                with self.assertRaisesRegex(RutrackerError, "снова запросил вход"):
                    client.search("movie")
                self.assertFalse(client._logged_in)
                self.assertTrue(client.cooldown_active)
            else:
                self.assertEqual(client.search("movie"), [])
                self.assertTrue(client._logged_in)
            self.assertEqual(session.post_calls, 1)
            self.assertNotIn("bb_session", session.cookies_at_post)

    def test_network_failure_does_not_expose_request_or_old_success(self):
        session = SequenceSession([FakeResponse(text=FORM), requests.Timeout("private-url")])
        client = self._client(session)
        with self.assertRaises(RutrackerError) as error:
            client.login()
        self.assertNotIn("private-", str(error.exception))
        self.assertFalse(client._logged_in)
        self.assertEqual(client.diagnose()["login_info"], {})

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
