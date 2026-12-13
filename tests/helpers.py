"""Dados FICTÍCIOS para testes. Nada aqui representa partidas reais."""
from api.base import FootballProvider, Match, ProviderError
from database.storage import Storage


def make_match(fid=1, status="2H", minute=40, gh=1, ga=0, league=100, kickoff="2030-01-01T15:00:00+00:00"):
    return Match(fid, league, "Liga Fictícia", "Time Alfa", "Time Beta", 10, 20, kickoff, status, minute, gh, ga)


GOOD_STATS = {"home_possession": 65.0, "home_shots_on_target": 6.0, "away_possession": 35.0,
              "home_shots": 12.0, "away_shots": 3.0, "home_corners": 5.0, "away_corners": 1.0}


class FakeProvider(FootballProvider):
    name = "Provedor Fictício"

    def __init__(self, live=None, stats=None, scheduled=None, form=None, fail=None):
        self.live, self.stats, self.scheduled = live or [], stats or {}, scheduled or []
        self.form, self.fail = form, fail
        self.calls = 0

    async def fixtures_by_date(self, day):
        self.calls += 1
        if self.fail:
            raise self.fail
        return self.scheduled

    async def live_fixtures(self):
        self.calls += 1
        if self.fail:
            raise self.fail
        return self.live

    async def get_fixture(self, fixture_id):
        return next((m for m in self.live + self.scheduled if m.fixture_id == fixture_id), None)

    async def fixture_stats(self, match):
        return self.stats.get(match.fixture_id, {})

    async def team_form(self, team_id, last=5):
        return self.form


class FakeSender:
    def __init__(self, fail_times=0):
        self.sent, self.fail_times = [], fail_times

    async def __call__(self, chat_id, text):
        if self.fail_times > 0:
            self.fail_times -= 1
            raise ConnectionError("falha temporária simulada")
        self.sent.append((chat_id, text))


def mem_storage() -> Storage:
    return Storage(":memory:")
