"""Dados e imagens oficiais do jogo, do Data Dragon da Riot."""

from __future__ import annotations

import html
import re
import threading
import time
from functools import cached_property
from typing import Any

import httpx2 as httpx

from .errors import RiotError

HOST = "https://ddragon.leagueoflegends.com"
LANGUAGE = "pt_BR"
VERSION_TTL = 3600
# Itens de outros modos repetem os do Rift com IDs mais longos.
MAX_ITEM_ID = 9_999
# Abaixo disso, um item sem evolução é inicial, poção ou sentinela.
FINISHED_ITEM_GOLD = 2_000


def plain(text: str) -> str:
    text = re.sub(r"<br\s*/?>|</li>", " ", text)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    return re.sub(r"\s+", " ", text).strip()


class GameData:
    """Os dados de uma versão do jogo, baixados quando usados pela primeira vez."""

    def __init__(self, http: httpx.Client, version: str):
        self._http = http
        self.version = version
        self._details: dict[str, dict[str, Any]] = {}

    @property
    def patch(self) -> str:
        return ".".join(self.version.split(".")[:2])

    @property
    def map_image(self) -> str:
        return self._image("map", "map11.png")

    @cached_property
    def champions(self) -> dict[str, dict[str, str]]:
        """Campeões por ID, com nome e imagem."""
        return {
            champion["id"]: {
                "id": champion["id"],
                "nome": champion["name"],
                "imagem": self._image("champion", champion["image"]["full"]),
            }
            for champion in self._data("champion")["data"].values()
        }

    @cached_property
    def _champion_ids(self) -> dict[str, str]:
        return {champion_id.lower(): champion_id for champion_id in self.champions}

    def champion(self, name: str) -> dict[str, str] | None:
        """Aceita o nome da API de partidas, que às vezes muda a caixa (FiddleSticks)."""
        return self.champions.get(self._champion_ids.get(name.lower(), ""))

    @cached_property
    def items(self) -> dict[int, dict[str, Any]]:
        """Itens que podem ser comprados em Summoner's Rift."""
        items = {}
        for key, item in self._data("item")["data"].items():
            if (
                int(key) > MAX_ITEM_ID
                or not item["maps"].get("11")
                or not item["gold"]["purchasable"]
                or not item.get("inStore", True)
                or item.get("requiredChampion")
            ):
                continue
            stats = re.search(r"<stats>(.*?)</stats>", item["description"], re.DOTALL)
            parts = re.split(r"<br\s*/?>", stats.group(1)) if stats else []
            items[int(key)] = {
                "id": int(key),
                "nome": plain(item["name"]),
                "ouro": item["gold"]["total"],
                "imagem": self._image("item", item["image"]["full"]),
                "tipo": _item_kind(item),
                "atributos": ", ".join(filter(None, map(plain, parts))),
                "efeito": plain(
                    re.sub(r"<stats>.*?</stats>", "", item["description"], flags=re.DOTALL)
                ),
            }
        return items

    @cached_property
    def runes(self) -> dict[int, dict[str, Any]]:
        return {
            rune["id"]: {
                "id": rune["id"],
                "nome": rune["name"],
                "arvore": tree["name"],
                "linha": row,
                "imagem": f"{HOST}/cdn/img/{rune['icon']}",
            }
            for tree in self._data("runesReforged")
            for row, slot in enumerate(tree["slots"])
            for rune in slot["runes"]
        }

    @cached_property
    def spells(self) -> dict[str, dict[str, str]]:
        return {
            spell["id"]: {
                "id": spell["id"],
                "chave": spell["key"],
                "nome": spell["name"],
                "imagem": self._image("spell", spell["image"]["full"]),
            }
            for spell in self._data("summoner")["data"].values()
            if "CLASSIC" in spell["modes"]
        }

    def abilities(self, champion_id: str) -> dict[str, dict[str, str]]:
        """Habilidades P, Q, W, E e R, com descrição, recarga e alcance."""
        if champion_id not in self._details:
            data = self._data(f"champion/{champion_id}")["data"][champion_id]
            passive = data["passive"]
            abilities = {
                "P": {
                    "nome": passive["name"],
                    "descricao": plain(passive["description"]),
                    "imagem": self._image("passive", passive["image"]["full"]),
                }
            }
            for key, spell in zip("QWER", data["spells"], strict=False):
                abilities[key] = {
                    "nome": spell["name"],
                    "descricao": plain(spell["description"]),
                    "recarga": spell["cooldownBurn"],
                    "alcance": spell["rangeBurn"],
                    "imagem": self._image("spell", spell["image"]["full"]),
                }
            self._details[champion_id] = abilities
        return self._details[champion_id]

    def _image(self, kind: str, name: str) -> str:
        return f"{HOST}/cdn/{self.version}/img/{kind}/{name}"

    def _data(self, name: str) -> Any:
        return fetch(self._http, f"/cdn/{self.version}/data/{LANGUAGE}/{name}.json")


def _item_kind(item: dict[str, Any]) -> str:
    if "Boots" in item.get("tags", []) and item.get("from"):
        return "botas"
    finished = not item.get("into") and item["gold"]["total"] >= FINISHED_ITEM_GOLD
    return "completo" if finished else ""


class GameDataSource:
    """Entrega sempre a versão atual do jogo, conferindo de hora em hora."""

    def __init__(self, transport: httpx.BaseTransport | None = None, clock=time.monotonic):
        self._http = httpx.Client(timeout=20, transport=transport)
        self._clock = clock
        self._lock = threading.Lock()
        self._current: GameData | None = None
        self._checked_at = 0.0

    def current(self) -> GameData:
        with self._lock:
            now = self._clock()
            if self._current is None or now - self._checked_at > VERSION_TTL:
                try:
                    version = fetch(self._http, "/api/versions.json")[0]
                except RiotError:
                    if self._current is None:
                        raise
                else:
                    if self._current is None or self._current.version != version:
                        self._current = GameData(self._http, version)
                self._checked_at = now
            return self._current


def fetch(http: httpx.Client, path: str) -> Any:
    try:
        response = http.get(HOST + path)
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError) as error:
        raise RiotError(
            "Não consegui baixar os dados do jogo da Riot. Confira sua conexão e tente de novo."
        ) from error
