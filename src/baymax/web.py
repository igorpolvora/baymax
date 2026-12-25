"""O site do Baymax: uma API pequena e as telas em `site/`."""

from __future__ import annotations

import json
import os
from collections import OrderedDict
from collections.abc import Iterator
from datetime import datetime
from importlib.resources import files
from pathlib import Path
from threading import Lock
from typing import Any, Literal

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import prep
from .builds import Collector, Sample
from .cache import ModelCache
from .coach import BEST_MODEL, Coach, Conversation, Profile, Review
from .errors import BaymaxError, CredentialError, RiotError
from .gamedata import GameData, GameDataSource
from .metrics import METRICS, ROLES, Match, average, default_goals
from .moments import moments
from .riot import RiotClient, parse_riot_id
from .sample import SampleClient

MATCH_COUNT = 20
MAX_PLAYERS = 20
MAX_CHATS = 50


class Player(BaseModel):
    jogador: str = Field(max_length=40)
    regiao: Literal["americas", "europe", "asia", "sea"] = "americas"


class MatchRequest(Player):
    partida: str = Field(max_length=40)


class ChatRequest(Player):
    conversa: str = Field(min_length=8, max_length=64)
    mensagem: str = Field(min_length=1, max_length=2_000)


class PlanRequest(Player):
    campeao: str
    oponente: str | None = None
    posicao: Literal["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]


class Site:
    """O estado do servidor: partidas carregadas, conversas abertas e análises guardadas."""

    def __init__(
        self,
        cache_dir: Path,
        sample: bool = False,
        coach: Coach | None = None,
        gamedata: GameDataSource | None = None,
        collect: bool = True,
    ):
        self.sample = sample
        self.gamedata = gamedata or GameDataSource()
        self.cache = ModelCache(cache_dir / "ia")
        self._cache_dir = cache_dir
        self._coach = coach
        self._players: OrderedDict[tuple[str, str], list[Match]] = OrderedDict()
        self._chats: OrderedDict[tuple[str, str, str], Conversation] = OrderedDict()
        self._collect = collect
        self._collectors: dict[str, Collector] = {}
        self._lock = Lock()

    @property
    def coach(self) -> Coach:
        if self._coach is None:
            self._coach = Coach()
        return self._coach

    def matches(self, player: Player, refresh: bool = False) -> list[Match]:
        key = self._key(player)
        with self._lock:
            known = self._players.get(key)
        if known and not refresh:
            return known
        if self.sample:
            source: RiotClient | SampleClient = SampleClient()
        else:
            api_key = os.environ.get("RIOT_API_KEY")
            if not api_key:
                raise RiotError(
                    "Falta a chave da Riot. Defina RIOT_API_KEY no arquivo .env e reinicie o site."
                )
            source = RiotClient(api_key, region=player.regiao, cache_dir=self._cache_dir)
        matches = source.recent_matches(player.jogador, MATCH_COUNT)
        if not self.sample:
            self._collector(player, api_key)
        with self._lock:
            _remember(self._players, key, matches, MAX_PLAYERS)
            # Uma conversa antiga não conhece as partidas novas.
            if known and known[0].id != matches[0].id:
                for chat in [c for c in self._chats if c[1:] == key]:
                    del self._chats[chat]
        return matches

    def enough_games(self, player: PlanRequest, data: GameData) -> bool:
        collector = self._collectors.get(player.regiao)
        return collector is not None and collector.has_enough(
            data, player.campeao, player.posicao
        )

    def builds(self, player: PlanRequest, data: GameData) -> Sample:
        self.matches(player)
        return self._collectors[player.regiao].sample(
            data, player.campeao, player.oponente, player.posicao
        )

    def plan(self, request: PlanRequest, data: GameData) -> prep.SourcedPlan:
        coach = self.coach  # sem chave, falha antes de gastar chamadas da Riot
        if self.sample:
            sample = Sample([], [], [], [], [])
        else:
            sample = self.builds(request, data)
        return prep.make_plan(
            coach, data, sample, request.campeao, request.oponente, request.posicao
        )

    def _collector(self, player: Player, api_key: str) -> None:
        with self._lock:
            if player.regiao in self._collectors:
                return
            riot = RiotClient(
                api_key, region=player.regiao, cache_dir=self._cache_dir, wait=False
            )
            folder = self._cache_dir / "builds" / player.regiao
            collector = Collector(riot, folder, player.jogador)
            self._collectors[player.regiao] = collector
        if self._collect:
            collector.start(self.gamedata.current)

    def match(self, request: MatchRequest) -> Match:
        for match in self.matches(request):
            if match.id == request.partida:
                return match
        raise RiotError("Essa partida não está entre as últimas que eu carreguei.")

    def review_key(self, player: Player, match: Match) -> tuple[str, ...]:
        return ("analise-2", BEST_MODEL, *self._key(player), match.id)

    def chat(self, request: ChatRequest) -> Conversation:
        matches = self.matches(request)
        key = (request.conversa, *self._key(request))
        items = prep.shop(self.gamedata.current())
        with self._lock:
            chat = self._chats.get(key) or self.coach.chat(matches, items)
            _remember(self._chats, key, chat, MAX_CHATS)
        return chat

    def _key(self, player: Player) -> tuple[str, str]:
        if self.sample:
            return ("exemplo", player.regiao)
        name, tag = parse_riot_id(player.jogador)
        return (f"{name}#{tag}".lower(), player.regiao)


def create_app(site: Site) -> FastAPI:
    app = FastAPI(title="Baymax", docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(BaymaxError)
    def on_error(request: Request, error: BaymaxError) -> JSONResponse:
        return JSONResponse(_error(error), status_code=502)

    @app.get("/api/jogo")
    def game() -> dict[str, Any]:
        data = site.gamedata.current()
        return {
            "exemplo": site.sample,
            "versao": data.patch,
            "mapa": data.map_image,
            "campeoes": sorted(data.champions.values(), key=lambda c: c["nome"]),
            "posicoes": ROLES,
            "metricas": {
                key: {"nome": m.label, "casas": m.digits, "sufixo": m.suffix}
                for key, m in METRICS.items()
            },
        }

    @app.post("/api/jogador")
    def player(request: Player, atualizar: bool = False) -> dict[str, Any]:
        matches = site.matches(request, refresh=atualizar)
        data = site.gamedata.current()
        return {
            "jogador": "Jogador de exemplo" if site.sample else request.jogador,
            "partidas": [
                _match_json(m, data, site.cache.get(site.review_key(request, m), Review))
                for m in matches
            ],
            "medias": {key: average(matches, key) for key in METRICS},
            "metas": [
                _goal(metric, target, "") for metric, target in default_goals(matches).items()
            ],
        }

    @app.post("/api/analise")
    def review(request: MatchRequest) -> dict[str, Any]:
        match = site.match(request)
        result = site.cache.get_or_create(
            site.review_key(request, match), Review, lambda: site.coach.review(match)
        )
        return _match_json(match, site.gamedata.current(), result)

    @app.post("/api/perfil")
    def profile(request: Player) -> dict[str, Any]:
        matches = site.matches(request)
        key = ("perfil-2", BEST_MODEL, request.jogador.lower(), *(m.id for m in matches))
        result = site.cache.get_or_create(key, Profile, lambda: site.coach.profile(matches))
        return {
            "resumo": result.resumo,
            "padroes": [p.model_dump(include={"titulo", "explicacao"}) for p in result.padroes],
            "metas": [_goal(g.metrica, g.alvo, g.como_treinar) for g in result.metas],
        }

    @app.post("/api/plano")
    def plan(request: PlanRequest) -> dict[str, Any]:
        data = site.gamedata.current()
        champion, opponent = request.campeao, request.oponente
        if champion not in data.champions or (opponent and opponent not in data.champions):
            raise RiotError("Não conheço esse campeão nesta versão do jogo.")
        if site.sample and (champion, opponent, request.posicao) == ("Ahri", "Syndra", "MIDDLE"):
            text = files(__package__).joinpath("plano_exemplo.json").read_text(encoding="utf-8")
            sourced = prep.SourcedPlan.model_validate_json(text)
        else:
            # Um plano feito com poucas partidas é refeito quando a amostra cresce, ou em outro dia.
            today = f"{datetime.now().astimezone():%d/%m/%Y}"
            sourced = site.cache.get_or_create(
                prep.cache_key(data, champion, opponent, request.posicao),
                prep.SourcedPlan,
                lambda: site.plan(request, data),
                fresh=lambda p: (
                    p.solid or (p.consultado_em == today and not site.enough_games(request, data))
                ),
            )
        return {
            **prep.present(sourced, data, champion, opponent),
            "historico": prep.history(site.matches(request), champion, opponent),
        }

    @app.post("/api/chat")
    def chat(request: ChatRequest) -> StreamingResponse:
        conversation = site.chat(request)
        return StreamingResponse(
            _chat_lines(conversation, request.mensagem), media_type="application/x-ndjson"
        )

    app.mount("/", StaticFiles(packages=[(__package__, "site")], html=True))
    return app


def _chat_lines(conversation: Conversation, message: str) -> Iterator[str]:
    """Uma linha de JSON por evento: pedaços de texto e, se algo falhar, um erro."""

    def line(event: dict[str, Any]) -> str:
        return json.dumps(event, ensure_ascii=False) + "\n"

    try:
        for text in conversation.ask(message):
            yield line({"texto": text})
    except BaymaxError as error:
        yield line(_error(error))


def _error(error: BaymaxError) -> dict[str, Any]:
    return {"erro": str(error), "credencial": isinstance(error, CredentialError)}


def _goal(metric: str, target: float, how: str) -> dict[str, Any]:
    return {
        "metrica": metric,
        "alvo": target,
        "titulo": METRICS[metric].goal_text(target),
        "como_treinar": how,
        "menor_melhor": METRICS[metric].lower_is_better,
    }


def _match_json(match: Match, data: GameData, review: Review | None) -> dict[str, Any]:
    def champion(name: str | None) -> dict[str, str] | None:
        if name is None:
            return None
        return data.champion(name) or {"id": name, "nome": name, "imagem": ""}

    return {
        "id": match.id,
        "data": match.played_at.isoformat(),
        "campeao": champion(match.champion),
        "oponente": champion(match.opponent),
        "posicao": match.role,
        "vitoria": match.win,
        "minutos": match.minutes,
        "versao": match.version,
        "kda": match.kda,
        "lado_azul": match.blue_side,
        "ouro": match.gold_diff,
        "numeros": match.stats,
        "mortes": [{"ms": d.at, "lado_inimigo": d.enemy_side} for d in match.deaths],
        "momentos": moments(match, review),
        "analise": review.model_dump(include={"titulo", "resumo", "foco"}) if review else None,
    }


def _remember(store: OrderedDict, key: Any, value: Any, limit: int) -> None:
    store[key] = value
    store.move_to_end(key)
    while len(store) > limit:
        store.popitem(last=False)
