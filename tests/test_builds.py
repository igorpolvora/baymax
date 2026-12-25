import httpx2 as httpx
import pytest
from test_web import FakeDataDragon

from baymax import builds
from baymax.builds import Collector, Pool
from baymax.gamedata import GameDataSource
from baymax.riot import RiotClient

ROLES = ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]


@pytest.fixture
def dragon():
    fake = FakeDataDragon()
    fake.finished = 6655
    real = fake._item

    def items():
        data = real()
        item = next(iter(data["data"].values()))
        finished = {**item, "gold": {"total": 2800, "purchasable": True}}
        data["data"][str(fake.finished)] = finished
        return data

    fake._item = items
    return fake


@pytest.fixture
def data(dragon):
    return GameDataSource(transport=httpx.MockTransport(dragon)).current()


class FakeRiot:
    """Cada jogador tem uma partida, em que joga de Ahri no meio contra Syndra."""

    def __init__(self, runes, finished, limit_after=None):
        self.runes, self.finished = runes, finished
        self.limit_after = limit_after
        self.calls = []

    def __call__(self, request):
        path = request.url.path
        self.calls.append(path)
        if self.limit_after is not None and len(self.calls) > self.limit_after:
            return httpx.Response(429, headers={"Retry-After": "100"})
        name = path.rpartition("/")[2]
        if "by-riot-id" in path:
            return httpx.Response(200, json={"puuid": "J0-2"})
        if name == "ids":
            number = int(path.split("/")[-2][1:].split("-")[0])
            return httpx.Response(200, json=[f"BR1_{number + 1}"])
        if name == "timeline":
            return httpx.Response(200, json=self.timeline(path.split("/")[-2]))
        return httpx.Response(200, json=self.match(name))

    def match(self, match_id):
        number = match_id.removeprefix("BR1_")
        players = [
            {
                "puuid": f"J{number}-{n}",
                "participantId": n + 1,
                "championName": {2: "Ahri", 7: "Syndra"}.get(n, "Fiddlesticks"),
                "teamPosition": ROLES[n % 5],
                "teamId": 100 if n < 5 else 200,
                "win": n < 5,
                "gameEndedInEarlySurrender": False,
                "perks": {"styles": [{"selections": [{"perk": r} for r in self.runes]}]},
                "summoner1Id": 4,
                "summoner2Id": 14,
                **{f"item{slot}": 0 for slot in range(7)},
                "item0": self.finished,
            }
            for n in range(10)
        ]
        return {
            "metadata": {"matchId": match_id, "participants": [p["puuid"] for p in players]},
            "info": {"gameVersion": "16.24.846.9498", "participants": players},
        }

    def timeline(self, match_id):
        def buy(at, item):
            return {
                "type": "ITEM_PURCHASED", "timestamp": at, "itemId": item, "participantId": 3
            }

        def undo(at, item):
            return {
                "type": "ITEM_UNDO", "timestamp": at, "beforeId": item, "afterId": 0,
                "participantId": 3,
            }

        level = {"type": "SKILL_LEVEL_UP", "timestamp": 1, "participantId": 3}
        events = [
            buy(9_000, 1),
            buy(200_000, 2),
            buy(205_000, 3),
            undo(206_000, 3),
            buy(900_000, self.finished),
            *[{**level, "skillSlot": slot} for slot in [1] * 5 + [3] * 5 + [4, 2]],
        ]
        return {
            "metadata": self.match(match_id)["metadata"],
            "info": {"frames": [{"events": events}]},
        }


def collector(tmp_path, fake):
    riot = RiotClient("chave", transport=httpx.MockTransport(fake), wait=False)
    return Collector(riot, tmp_path, "Fulano#BR1")


def test_sample_follows_players_and_reads_the_shopping(tmp_path, dragon, data):
    fake = FakeRiot(dragon.runes, dragon.finished)
    sample = collector(tmp_path, fake).sample(data, "Ahri", "Syndra", "MIDDLE")
    assert len(sample.games) == builds.TARGET_GAMES
    assert sample.runes == dragon.runes
    assert sample.spells == ["SummonerDot", "SummonerFlash"]
    assert sample.skills == ["Q", "E", "W"]
    _, shopping = sample.shopping[0]
    assert shopping.start == (1,)
    assert shopping.first_back == (2,)
    assert shopping.items == (dragon.finished,)
    text = builds.describe(sample, data, "Syndra")
    assert "Contra Syndra: 12 partida(s), 12 vitória(s)" in text


def test_sample_uses_what_it_has_when_the_limit_ends(tmp_path, dragon, data):
    fake = FakeRiot(dragon.runes, dragon.finished, limit_after=5)
    sample = collector(tmp_path, fake).sample(data, "Ahri", None, "MIDDLE")
    assert len(sample.games) == 2
    assert sample.shopping == []


def test_pool_survives_a_restart_and_a_broken_line(tmp_path, dragon, data):
    fake = FakeRiot(dragon.runes, dragon.finished)
    first = collector(tmp_path, fake)
    for _ in range(4):
        first.step()
    [file] = tmp_path.glob("*.jsonl")
    with file.open("a", encoding="utf-8") as lines:
        lines.write('{"id": "BR1_9')
    pool = Pool(tmp_path)
    assert pool.count("16.24") == 2
    assert len(pool.games(data, "Ahri", "MIDDLE")) == 2
    assert pool.games(data, "Ahri", "TOP") == []


def test_background_step_makes_one_call(tmp_path, dragon):
    fake = FakeRiot(dragon.runes, dragon.finished)
    background = collector(tmp_path, fake)
    background.step()  # a primeira também descobre quem é o jogador
    for expected in (3, 4, 5):
        background.step()
        assert len(fake.calls) == expected
