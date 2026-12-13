import asyncio
import unittest

from api.base import ProviderError, RateLimitReached
from api.football_api import ApiFootballProvider

FIXTURE = {"fixture": {"id": 7, "date": "2030-01-01T15:00:00+00:00", "status": {"short": "1H", "elapsed": 12}},
           "league": {"id": 5, "name": "Liga Fictícia"},
           "teams": {"home": {"id": 1, "name": "Alfa"}, "away": {"id": 2, "name": "Beta"}},
           "goals": {"home": 0, "away": 1}}


def provider(responses, **kw):
    calls = []

    async def transport(url, params, headers):
        calls.append((url, params, headers))
        item = responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    kw.setdefault("backoff", 0)
    return ApiFootballProvider("CHAVE_FALSA", transport=transport, **kw), calls


def run(c):
    return asyncio.run(c)


class ApiTests(unittest.TestCase):
    def test_live_fixtures_parsed_and_key_sent_in_header_only(self):
        p, calls = provider([(200, {"errors": [], "response": [FIXTURE]})])
        matches = run(p.live_fixtures())
        self.assertEqual(matches[0].home, "Alfa")
        self.assertTrue(matches[0].is_live)
        self.assertEqual(calls[0][1], {"live": "all"})
        self.assertEqual(calls[0][2]["x-apisports-key"], "CHAVE_FALSA")
        self.assertNotIn("CHAVE_FALSA", calls[0][0])

    def test_retries_temporary_failures(self):
        p, calls = provider([ProviderError("rede"), (503, {}), (200, {"response": [FIXTURE]})])
        self.assertEqual(len(run(p.live_fixtures())), 1)
        self.assertEqual(len(calls), 3)

    def test_gives_up_after_retries(self):
        p, _ = provider([(500, {})] * 3)
        with self.assertRaises(ProviderError):
            run(p.live_fixtures())

    def test_429_and_api_error_payloads(self):
        p, _ = provider([(429, {})])
        with self.assertRaises(RateLimitReached):
            run(p.live_fixtures())
        p, _ = provider([(200, {"errors": {"requests": "rate limit reached"}, "response": []})])
        with self.assertRaises(RateLimitReached):
            run(p.live_fixtures())
        p, _ = provider([(200, {"errors": {"token": "invalid"}, "response": []})])
        with self.assertRaises(ProviderError):
            run(p.live_fixtures())

    def test_invalid_response_shape(self):
        p, _ = provider([(200, {"foo": 1})])
        with self.assertRaises(ProviderError):
            run(p.live_fixtures())

    def test_daily_limit_blocks_requests_without_calling_api(self):
        p, calls = provider([(200, {"response": []})] * 3, daily_limit=1)
        run(p.live_fixtures())
        with self.assertRaises(RateLimitReached):
            run(p.live_fixtures())
        self.assertEqual(len(calls), 1)

    def test_team_form_ignores_unfinished_games(self):
        finished = {"fixture": {"status": {"short": "FT"}}, "goals": {"home": 3, "away": 1},
                    "teams": {"home": {"id": 1}, "away": {"id": 2}}}
        unfinished = {"fixture": {"status": {"short": "NS"}}, "goals": {"home": None, "away": None},
                      "teams": {"home": {"id": 1}, "away": {"id": 2}}}
        p, _ = provider([(200, {"response": [finished, unfinished]})])
        form = run(p.team_form(1))
        self.assertEqual(form, {"games": 1, "goals_for_avg": 3.0, "goals_against_avg": 1.0})
        p, _ = provider([(200, {"response": [unfinished]})])
        self.assertIsNone(run(p.team_form(1)))


if __name__ == "__main__":
    unittest.main()
