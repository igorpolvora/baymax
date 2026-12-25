"""Acesso à API da Riot: conta, lista de partidas, partida e timeline."""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx2 as httpx

from .errors import RiotError, RiotLimitError, RiotRequestError
from .metrics import Match, is_reviewable, summarize

REGIONS = ("americas", "europe", "asia", "sea")
MAX_IDS_PER_PAGE = 100
MAX_ATTEMPTS = 4
PARALLEL_DOWNLOADS = 6
SOLO_QUEUE = 420


def parse_riot_id(text: str) -> tuple[str, str]:
    name, sep, tag = text.rpartition("#")
    if not sep or not name.strip() or not tag.strip():
        raise RiotError("Use o Riot ID completo, no formato Nome#TAG (por exemplo, Fulano#BR1).")
    return name.strip(), tag.strip()


class RiotClient:
    def __init__(
        self,
        api_key: str,
        region: str = "americas",
        cache_dir: Path | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep=time.sleep,
        wait: bool = True,
    ):
        self._http = httpx.Client(
            headers={"X-Riot-Token": api_key}, timeout=20, transport=transport
        )
        self._region = region
        self._cache_dir = cache_dir
        self._sleep = sleep
        self._attempts = MAX_ATTEMPTS if wait else 1

    def recent_matches(self, riot_id: str, count: int) -> list[Match]:
        """As últimas `count` partidas analisáveis, da mais nova para a mais antiga."""
        puuid = self.puuid(riot_id)
        ids = self._get(
            self._region,
            f"/lol/match/v5/matches/by-puuid/{puuid}/ids",
            params={"start": 0, "count": min(MAX_IDS_PER_PAGE, count * 3)},
        )
        matches: list[Match] = []
        with ThreadPoolExecutor(PARALLEL_DOWNLOADS) as pool:
            while ids and len(matches) < count:
                missing = count - len(matches)
                batch, ids = ids[:missing], ids[missing:]
                found = pool.map(lambda match_id: self._summary(match_id, puuid), batch)
                matches += [match for match in found if match]
        if not matches:
            raise RiotError(
                "Não achei partidas recentes em Summoner's Rift para esse jogador. "
                "ARAM, Arena, partidas contra bots e remakes ficam de fora."
            )
        return matches

    def match(self, riot_id: str, match_id: str) -> Match:
        puuid = self.puuid(riot_id)
        raw = self._match(match_id, puuid)
        if puuid not in raw["metadata"]["participants"]:
            raise RiotError(f"{riot_id} não jogou a partida {match_id}.")
        if not is_reviewable(raw, puuid):
            raise RiotError(
                f"A partida {match_id} não pode ser analisada: só vale Summoner's Rift "
                "contra outros jogadores, sem remake."
            )
        return summarize(raw, self.timeline(match_id, puuid), puuid)

    def ranked_ids(self, puuid: str, count: int) -> list[str]:
        """As últimas partidas ranqueadas solo de alguém."""
        return self._get(
            self._region,
            f"/lol/match/v5/matches/by-puuid/{puuid}/ids",
            params={"queue": SOLO_QUEUE, "start": 0, "count": count},
        )

    def raw_match(self, match_id: str) -> dict[str, Any]:
        """Uma partida como a Riot a entrega, sem guardar cópia em disco."""
        return self._get(self._region, f"/lol/match/v5/matches/{match_id}")

    def _summary(self, match_id: str, puuid: str) -> Match | None:
        raw = self._match(match_id, puuid)
        if not is_reviewable(raw, puuid):
            return None
        return summarize(raw, self.timeline(match_id, puuid), puuid)

    def puuid(self, riot_id: str) -> str:
        name, tag = parse_riot_id(riot_id)
        # A account-v1 não existe na rota "sea"; as contas são globais.
        region = "asia" if self._region == "sea" else self._region
        path = f"/riot/account/v1/accounts/by-riot-id/{quote(name, safe='')}/{quote(tag, safe='')}"
        return self._get(region, path, not_found=f"Não achei o jogador {name}#{tag}.")["puuid"]

    def _match(self, match_id: str, puuid: str) -> dict[str, Any]:
        return self._cached(match_id, "", puuid)

    def timeline(self, match_id: str, puuid: str) -> dict[str, Any]:
        return self._cached(match_id, "/timeline", puuid)

    def _cached(self, match_id: str, suffix: str, puuid: str) -> dict[str, Any]:
        if not match_id.replace("_", "").isalnum():
            raise RiotError(f"ID de partida inválido: {match_id}")
        path = None
        if self._cache_dir:
            path = self._cache_dir / f"{match_id}{suffix.replace('/', '-')}.json"
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                # O PUUID muda de uma chave de API para outra, então um arquivo
                # baixado com outra chave não serve.
                if puuid in data["metadata"]["participants"]:
                    return data
            except (OSError, ValueError, KeyError):
                pass
        data = self._get(
            self._region,
            f"/lol/match/v5/matches/{match_id}{suffix}",
            not_found=f"Não achei a partida {match_id}. Confira o ID e a região.",
        )
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data), encoding="utf-8")
        return data

    def _get(
        self,
        region: str,
        path: str,
        params: dict[str, Any] | None = None,
        not_found: str = "A Riot não encontrou esse recurso.",
    ) -> Any:
        url = f"https://{region}.api.riotgames.com{path}"
        for attempt in range(1, self._attempts + 1):
            try:
                response = self._http.get(url, params=params)
            except httpx.HTTPError as error:
                raise RiotError(f"Não consegui falar com a API da Riot: {error}") from error
            retryable = response.status_code == 429 or response.status_code >= 500
            if not retryable or attempt == self._attempts:
                break
            self._sleep(float(response.headers.get("Retry-After", 2**attempt)))
        if response.status_code == 404:
            raise RiotRequestError(not_found)
        if response.status_code in (401, 403):
            raise RiotError(
                "A Riot recusou a chave de API. Se você acabou de gerar a chave, espere um minuto e "
                "tente de novo. Chaves de desenvolvimento vencem em 24 horas: gere outra em "
                "https://developer.riotgames.com/ e atualize RIOT_API_KEY."
            )
        if response.status_code == 429:
            raise RiotLimitError(
                "Limite de chamadas da Riot atingido. Espere dois minutos e tente de novo.",
                float(response.headers.get("Retry-After", 120)),
            )
        if response.is_error:
            raise RiotRequestError(f"A API da Riot respondeu com erro {response.status_code}.")
        return response.json()
