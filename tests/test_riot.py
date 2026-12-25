import httpx2 as httpx
import pytest

from baymax.errors import RiotError
from baymax.riot import RiotClient
from baymax.sample import PUUID, build


class FakeRiot:
    def __init__(self):
        self.requests = []
        self.matches = {f"BR1_{n}": build(n) for n in (1, 2, 3)}
        self.failures = []

    def __call__(self, request):
        self.requests.append(request)
        if self.failures:
            return self.failures.pop(0)
        path = request.url.path
        if "/accounts/" in path:
            return httpx.Response(200, json={"puuid": PUUID})
        if path.endswith("/ids"):
            return httpx.Response(200, json=list(self.matches))
        match_id = path.removesuffix("/timeline").rpartition("/")[2]
        if match_id not in self.matches:
            return httpx.Response(404)
        return httpx.Response(200, json=self.matches[match_id][path.endswith("/timeline")])


@pytest.fixture
def riot():
    return FakeRiot()


def client(riot, **kwargs):
    kwargs.setdefault("sleep", lambda seconds: None)
    return RiotClient("chave", transport=httpx.MockTransport(riot), **kwargs)


def test_skips_matches_that_cannot_be_reviewed(riot):
    riot.matches["BR1_1"][0]["info"]["mapId"] = 12
    [match] = client(riot).recent_matches("Fulano#BR1", 1)
    assert match.id == "EXEMPLO_2"


def test_riot_id_is_escaped_and_key_is_sent(riot):
    client(riot).recent_matches("Olá Mundo/x#BR1", 1)
    request = riot.requests[0]
    assert request.url.raw_path.endswith(b"/by-riot-id/Ol%C3%A1%20Mundo%2Fx/BR1")
    assert request.headers["X-Riot-Token"] == "chave"


def test_sea_uses_asia_for_the_account(riot):
    client(riot, region="sea").recent_matches("Fulano#SG2", 1)
    assert riot.requests[0].url.host == "asia.api.riotgames.com"
    assert riot.requests[1].url.host == "sea.api.riotgames.com"


def test_waits_the_time_asked_on_rate_limit(riot):
    waits = []
    riot.failures = [httpx.Response(429, headers={"Retry-After": "7"})]
    client(riot, sleep=waits.append).recent_matches("Fulano#BR1", 1)
    assert waits == [7]


def test_expired_key_has_a_clear_message(riot):
    riot.failures = [httpx.Response(403)]
    with pytest.raises(RiotError, match="24 horas"):
        client(riot).recent_matches("Fulano#BR1", 1)


@pytest.mark.parametrize("riot_id", ["Fulano", "#BR1", "Fulano#"])
def test_incomplete_riot_id(riot, riot_id):
    with pytest.raises(RiotError, match="Nome#TAG"):
        client(riot).recent_matches(riot_id, 1)


def test_unknown_match(riot):
    with pytest.raises(RiotError, match="Não achei a partida"):
        client(riot).match("Fulano#BR1", "BR1_99")


def test_cache_avoids_downloading_twice(riot, tmp_path):
    client(riot, cache_dir=tmp_path).match("Fulano#BR1", "BR1_1")
    before = len(riot.requests)
    client(riot, cache_dir=tmp_path).match("Fulano#BR1", "BR1_1")
    assert len(riot.requests) == before + 1  # só a conta


def test_cache_from_another_key_is_ignored(riot, tmp_path):
    for name in ("BR1_1.json", "BR1_1-timeline.json"):
        (tmp_path / name).write_text('{"metadata": {"participants": ["outro"]}}')
    assert client(riot, cache_dir=tmp_path).match("Fulano#BR1", "BR1_1").champion == "Ahri"
