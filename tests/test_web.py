import json
from importlib.resources import files

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient
from test_coach import REVIEW, FakeGemini, coach, point

from baymax.builds import Game, Sample, Shopping
from baymax.coach import Review
from baymax.gamedata import GameDataSource
from baymax.metrics import Match
from baymax.moments import moments
from baymax.sample import SampleClient
from baymax.web import Site, create_app

PLAYER = {"jogador": "Fulano#BR1"}
PLAN = {**PLAYER, "campeao": "Ahri", "oponente": "Syndra", "posicao": "MIDDLE"}


def plan_json():
    return json.loads(files("baymax").joinpath("plano_exemplo.json").read_text(encoding="utf-8"))


def sample_games(count):
    build = plan_json()["plano"]["build"]
    spells = ("SummonerDot", "SummonerFlash")
    items = (build["caminhos"][0]["itens"][0]["item"],)
    games = [
        Game(f"BR1_{i}", 1, "p", "16.24", "Syndra", i % 2 == 0, tuple(build["runas"]), spells, items)
        for i in range(count)
    ]
    shopping = [(g, Shopping((), (), items, ("W", "Q", "E"))) for g in games]
    if not games:
        return Sample([], [], [], [], [])
    return Sample(games, shopping, build["runas"], list(spells), ["W", "Q", "E"])


class FakeDataDragon:
    def __init__(self):
        self.version = "16.24.1"
        plan = plan_json()["plano"]["build"]
        self.items = {
            p["item"]
            for p in (
                plan["comeco"],
                plan["primeira_volta"],
                plan["botas"],
                *(i for path in plan["caminhos"] for i in path["itens"]),
            )
        }
        self.runes = plan["runas"]

    def __call__(self, request):
        name = request.url.path.rpartition("/")[2].removesuffix(".json")
        return httpx.Response(200, json=getattr(self, f"_{name}")())

    def _versions(self):
        return [self.version]

    def _champion(self):
        return {
            "data": {
                c: {"id": c, "name": c, "image": {"full": f"{c}.png"}}
                for c in ("Ahri", "Syndra", "Fiddlesticks")
            }
        }

    def _item(self):
        def item(name="Item", purchasable=True, **extra):
            return {
                "name": name,
                "description": "<stats><attention>90</attention> de Mana</stats><br>Efeito",
                "gold": {"total": 100, "purchasable": purchasable},
                "maps": {"11": True},
                "image": {"full": "x.png"},
                **extra,
            }

        return {
            "data": {
                **{str(i): item() for i in self.items},
                "7000": item(purchasable=False),
                "323003": item(),
            }
        }

    def _runesReforged(self):
        runes = [{"id": r, "name": str(r), "icon": "x.png"} for r in self.runes]
        return [{"name": "Dominação", "slots": [{"runes": runes}]}]

    def _summoner(self):
        return {
            "data": {
                s: {"id": s, "name": s, "key": key, "image": {"full": "x.png"}, "modes": ["CLASSIC"]}
                for s, key in (("SummonerFlash", "4"), ("SummonerDot", "14"))
            }
        }

    def _ability(self, champion):
        spell = {
            "name": "Habilidade",
            "description": "Texto",
            "image": {"full": "x.png"},
            "cooldownBurn": "7",
            "rangeBurn": "970",
        }
        return {"data": {champion: {"passive": spell, "spells": [spell] * 4}}}

    def _Ahri(self):
        return self._ability("Ahri")

    def _Syndra(self):
        return self._ability("Syndra")


@pytest.fixture
def dragon():
    return FakeDataDragon()


@pytest.fixture
def open_site(tmp_path, dragon, monkeypatch):
    """Um site com partidas de exemplo, mas que usa o Gemini (falso) para as análises."""
    monkeypatch.setattr("baymax.web.RiotClient", lambda *args, **kwargs: SampleClient())
    monkeypatch.setenv("RIOT_API_KEY", "chave")

    def build(*replies, sample=False, games=6):
        found = sample_games(games)
        monkeypatch.setattr("baymax.web.Site.builds", lambda *args: found)
        fake = FakeGemini(*replies)
        data = GameDataSource(transport=httpx.MockTransport(dragon))
        site = Site(tmp_path, sample=sample, coach=coach(fake), gamedata=data, collect=False)
        return TestClient(create_app(site)), fake

    return build


def test_player_has_matches_and_goals(open_site):
    client, _ = open_site()
    body = client.post("/api/jogador", json=PLAYER).json()
    assert len(body["partidas"]) == 20
    assert body["partidas"][0]["oponente"]["nome"] == "Syndra"
    assert body["partidas"][0]["analise"] is None
    assert body["metas"][0]["titulo"].startswith("Morrer no máximo")


def test_review_is_paid_only_once(open_site):
    client, fake = open_site((json.dumps(REVIEW), "STOP"))
    request = {**PLAYER, "partida": "EXEMPLO_1"}
    first = client.post("/api/analise", json=request).json()
    assert client.post("/api/analise", json=request).json() == first
    assert first["analise"]["titulo"] == "Título."
    assert first["momentos"][0]["proxima"] == ""
    assert len(fake.requests) == 1
    assert client.post("/api/jogador", json=PLAYER).json()["partidas"][0]["analise"]


def test_plan_uses_real_games_and_is_cached_per_version(open_site, dragon):
    plan = plan_json()["plano"]
    plan["build"]["caminhos"][0]["itens"].append({"item": 7000, "por_que": "Não existe à venda."})
    plan["build"]["runas"] = [1]
    answer = (json.dumps(plan), "STOP")
    client, fake = open_site(answer)
    body = client.post("/api/plano", json=PLAN).json()
    assert len(body["build"]["caminhos"][0]["itens"]) == 3
    assert body["build"]["comeco"]["atributos"] == "90 de Mana"
    assert len(body["build"]["runas"]) == 6
    assert [a["tecla"] for a in body["build"]["ordem"]] == ["W", "Q", "E"]
    assert body["amostra"] == {"partidas": 6, "vitorias": 3, "contra": 6}
    assert body["aviso"] == ""
    assert body["macro"][0]["pontos"][0]["x"] == 40
    assert body["historico"]["oponente"]["partidas"] == 20
    prompt = fake.requests[0]["contents"][0]["parts"][0]["text"]
    assert "Todas as partidas: 6 partida(s), 3 vitória(s)" in prompt
    assert "323003" not in prompt
    client.post("/api/plano", json=PLAN)
    assert len(fake.requests) == 1

    dragon.version = "17.1.1"
    client, fake = open_site(answer)
    body = client.post("/api/plano", json=PLAN).json()
    assert body["versao"] == "17.1"
    assert "versão anterior" in body["aviso"]
    assert len(fake.requests) == 1


def test_weak_plan_is_redone_when_there_are_more_games(open_site, tmp_path, monkeypatch):
    answer = (json.dumps(plan_json()["plano"]), "STOP")
    client, fake = open_site(answer, answer, answer, games=0)
    for _ in range(2):
        assert "Não achei partidas" in client.post("/api/plano", json=PLAN).json()["aviso"]
    assert len(fake.requests) == 1
    [saved] = (tmp_path / "ia").iterdir()
    old = {**json.loads(saved.read_text(encoding="utf-8")), "consultado_em": "01/01/2026"}
    saved.write_text(json.dumps(old), encoding="utf-8")
    client.post("/api/plano", json=PLAN)
    assert len(fake.requests) == 2
    monkeypatch.setattr("baymax.web.Site.enough_games", lambda *args: True)
    client.post("/api/plano", json=PLAN)
    assert len(fake.requests) == 3


def test_incomplete_plan_is_not_cached(open_site):
    plan = plan_json()["plano"]
    client, _ = open_site(
        (json.dumps({**plan, "micro": []}), "STOP"), (json.dumps(plan), "STOP")
    )
    failed = client.post("/api/plano", json=PLAN)
    assert failed.status_code == 502
    assert "incompleto" in failed.json()["erro"]
    assert client.post("/api/plano", json=PLAN).status_code == 200


def test_sample_plan_needs_no_gemini(open_site):
    client, fake = open_site(sample=True)
    assert client.post("/api/plano", json=PLAN).json()["build"]["runas"]
    assert not fake.requests


def test_chat_streams_and_remembers(open_site):
    client, fake = open_site(("Oi!", "STOP"), ("De novo.", "STOP"))
    request = {**PLAYER, "conversa": "conversa-1"}
    lines = client.post("/api/chat", json={**request, "mensagem": "olá"}).text.splitlines()
    assert "".join(json.loads(line)["texto"] for line in lines) == "Oi!"
    client.post("/api/chat", json={**request, "mensagem": "e aí?"})
    assert len(fake.requests[1]["contents"]) == 3


def test_missing_riot_key_is_explained(open_site, monkeypatch):
    client, _ = open_site()
    monkeypatch.delenv("RIOT_API_KEY")
    response = client.post("/api/jogador", json=PLAYER)
    assert response.status_code == 502
    assert "RIOT_API_KEY" in response.json()["erro"]


def test_site_files_are_served(open_site):
    client, _ = open_site()
    assert "Baymax" in client.get("/").text
    assert client.get("/site.js").status_code == 200


def test_champion_name_with_different_case(dragon):
    data = GameDataSource(transport=httpx.MockTransport(dragon)).current()
    assert data.champion("FiddleSticks")["id"] == "Fiddlesticks"


def test_moments_follow_the_clock_and_keep_the_importance():
    match: Match = SampleClient().match("", "")
    timed = [f.id for f in match.facts if f.at is not None]
    late, early = timed[-1], min(timed, key=lambda i: next(f.at for f in match.facts if f.id == i))
    review = Review.model_validate(
        {
            **REVIEW,
            "acertos": [],
            "erros": [
                point("Tarde", late, como_corrigir="A"),
                point("Farm", "farm", como_corrigir="B"),
                point("Cedo", early, como_corrigir="C"),
            ],
        }
    )
    found = moments(match, review)
    assert [m["titulo"] for m in found][-1] == "Farm"
    assert found[-1]["ms"] is None
    assert next(m for m in found if m["titulo"] == "Tarde")["ordem"] == 0


def test_moments_without_review_use_the_heaviest_facts():
    found = moments(SampleClient().match("", ""), None)
    assert 0 < len(found) <= 5
    assert found == sorted(found, key=lambda m: m["ms"])
