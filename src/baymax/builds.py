"""O que jogadores de verdade compraram com um campeão, pela API da Riot.

A Riot não publica builds recomendadas. O Baymax parte do jogador e segue de partida em
partida ranqueada por quem jogou com ele, juntando o que cada um comprou. Assim a amostra
fica perto do nível do jogador e cresce enquanto o site está aberto.
"""

from __future__ import annotations

import json
import random
import threading
import time
from collections import Counter
from collections.abc import Callable, Hashable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

from .errors import RiotError, RiotLimitError, RiotRequestError
from .gamedata import GameData
from .riot import PARALLEL_DOWNLOADS, RiotClient

TARGET_GAMES = 12
ENOUGH_GAMES = 5
MATCHES_PER_PLAYER = 5
# Uma chave de desenvolvimento faz 100 chamadas a cada dois minutos. Uma busca usa cerca
# de um terço, e a coleta em segundo plano, uns 40%.
SEARCH_CALLS = 30
STEP_SECONDS = 3
IDLE_SECONDS = 600
MAX_WAIT_SECONDS = 40
MAX_MATCHES = 1_500
VERSIONS_LOADED = 2
DETAILED_GAMES = 8
STARTING_MS = 90_000
SAME_SHOP_MS = 40_000
SKILL_KEYS = {1: "Q", 2: "W", 3: "E"}


@dataclass(frozen=True)
class Game:
    match_id: str
    participant: int
    puuid: str
    version: str
    opponent: str | None
    win: bool
    runes: tuple[int, ...]
    spells: tuple[str, ...]
    items: tuple[int, ...]


@dataclass(frozen=True)
class Shopping:
    """A ordem das compras e das habilidades em uma partida."""

    start: tuple[int, ...]
    first_back: tuple[int, ...]
    items: tuple[int, ...]
    skills: tuple[str, ...]


@dataclass(frozen=True)
class Sample:
    games: list[Game]
    shopping: list[tuple[Game, Shopping]]
    runes: list[int]
    spells: list[str]
    skills: list[str]


class Pool:
    """As partidas vistas, em um arquivo por versão do jogo: uma linha de JSON por partida."""

    def __init__(self, folder: Path):
        self._folder = folder
        self._lock = threading.Lock()
        self._matches: dict[str, dict[str, Any]] = {}
        files = sorted(folder.glob("*.jsonl"), key=lambda f: _version_key(f.stem))
        for file in files[-VERSIONS_LOADED:]:
            for line in file.read_text(encoding="utf-8").splitlines():
                try:
                    match = json.loads(line)
                except ValueError:
                    continue  # linha cortada por um desligamento no meio da escrita
                self._matches[match["id"]] = match

    def __contains__(self, match_id: str) -> bool:
        return match_id in self._matches

    def count(self, version: str) -> int:
        return sum(m["versao"] == version for m in self._all())

    def add(self, raw: dict[str, Any]) -> None:
        info, match_id = raw["info"], raw["metadata"]["matchId"]
        players = [
            {
                "puuid": p["puuid"],
                "n": p["participantId"],
                "campeao": p["championName"],
                "posicao": p["teamPosition"],
                "time": p["teamId"],
                "venceu": p["win"],
                "runas": [s["perk"] for style in p["perks"]["styles"] for s in style["selections"]],
                "feiticos": [p["summoner1Id"], p["summoner2Id"]],
                "itens": [p[f"item{slot}"] for slot in range(7) if p[f"item{slot}"]],
            }
            for p in info["participants"]
            if not p["gameEndedInEarlySurrender"]
        ]
        version = short_version(info["gameVersion"])
        match = {"id": match_id, "versao": version, "jogadores": players}
        with self._lock:
            if match_id in self._matches:
                return
            self._matches[match_id] = match
            self._folder.mkdir(parents=True, exist_ok=True)
            with (self._folder / f"{version}.jsonl").open("a", encoding="utf-8") as file:
                file.write(json.dumps(match, ensure_ascii=False) + "\n")

    def players(self, champion: str | None = None, role: str | None = None) -> list[str]:
        """Quem apareceu nas partidas, das mais recentes para as mais antigas."""
        return list(
            dict.fromkeys(
                p["puuid"]
                for match in reversed(self._all())
                for p in match["jogadores"]
                if (champion is None or _same(p["campeao"], champion))
                and (role is None or p["posicao"] == role)
            )
        )

    def games(self, data: GameData, champion: str, role: str) -> list[Game]:
        spells = {int(s["chave"]): s["id"] for s in data.spells.values()}
        games = []
        for match in self._all():
            for me in match["jogadores"]:
                if not _same(me["campeao"], champion) or me["posicao"] != role:
                    continue
                rival = next(
                    (
                        data.champion(p["campeao"])
                        for p in match["jogadores"]
                        if p["time"] != me["time"] and p["posicao"] == role
                    ),
                    None,
                )
                games.append(
                    Game(
                        match_id=match["id"],
                        participant=me["n"],
                        puuid=me["puuid"],
                        version=match["versao"],
                        opponent=rival["id"] if rival else None,
                        win=me["venceu"],
                        runes=tuple(r for r in me["runas"] if r in data.runes),
                        spells=tuple(sorted(spells[s] for s in me["feiticos"] if s in spells)),
                        items=tuple(me["itens"]),
                    )
                )
        return games

    def _all(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._matches.values())


class Collector:
    """Junta partidas aos poucos em segundo plano e procura um campeão quando pedem."""

    def __init__(self, riot: RiotClient, folder: Path, riot_id: str):
        self.pool = Pool(folder)
        self._riot = riot
        self._riot_id = riot_id
        self._visited: set[str] = set()
        self._queue: list[str] = []
        self._busy = threading.Lock()

    def start(self, data: Callable[[], GameData]) -> None:
        threading.Thread(target=self._run, args=(data,), daemon=True).start()

    def step(self) -> None:
        """Faz no máximo uma chamada à Riot, para deixar limite de sobra para o jogador."""
        with self._busy:
            if self._queue:
                self._download(self._queue.pop())
            else:
                self._queue = self._new_ids(self._next_player())

    def has_enough(self, data: GameData, champion: str, role: str) -> bool:
        return len(self.pool.games(data, champion, role)) >= ENOUGH_GAMES

    def sample(self, data: GameData, champion: str, opponent: str | None, role: str) -> Sample:
        with self._busy:
            self._search(data, champion, role)
            games = self.pool.games(data, champion, role)
            current = [g for g in games if g.version == data.patch]
            # Logo depois de uma atualização ainda há poucas partidas na versão nova.
            games = current if len(current) >= ENOUGH_GAMES else games
            games.sort(
                key=lambda g: (g.version == data.patch, g.opponent == opponent), reverse=True
            )
            shopping = self._shopping(games[:DETAILED_GAMES], data)
        return Sample(
            games=games,
            shopping=shopping,
            runes=list(_favorite_page([g.runes for g in games if len(g.runes) == 6])),
            spells=list(_most_common(g.spells for g in games if len(g.spells) == 2) or ()),
            skills=list(_most_common(s.skills for _, s in shopping if len(s.skills) == 3) or ()),
        )

    def _run(self, data: Callable[[], GameData]) -> None:
        while True:
            pause = STEP_SECONDS
            try:
                if self.pool.count(data().patch) >= MAX_MATCHES:
                    pause = IDLE_SECONDS
                else:
                    self.step()
            except RiotLimitError as error:
                pause = error.seconds
            except RiotError:
                pause = IDLE_SECONDS  # chave vencida ou sem internet
            time.sleep(pause)

    def _search(self, data: GameData, champion: str, role: str) -> None:
        budget = SEARCH_CALLS
        while budget > 0 and len(self.pool.games(data, champion, role)) < TARGET_GAMES:
            try:
                ids = self._new_ids(self._next_player(champion, role))
                with ThreadPoolExecutor(PARALLEL_DOWNLOADS) as pool:
                    list(pool.map(self._download, ids))
            except RiotLimitError:
                return
            budget -= 1 + len(ids)

    def _next_player(self, champion: str | None = None, role: str | None = None) -> str:
        # Quem já jogou com o campeão provavelmente jogou de novo.
        fans = self.pool.players(champion, role) + self.pool.players(champion) if champion else []
        others = self.pool.players(role=role)
        random.shuffle(others)
        player = next((p for p in fans + others if p not in self._visited), None)
        return player or self._riot.puuid(self._riot_id)

    def _new_ids(self, player: str) -> list[str]:
        self._visited.add(player)
        try:
            ids = self._riot.ranked_ids(player, MATCHES_PER_PLAYER)
        except RiotLimitError:
            self._visited.discard(player)
            raise
        except RiotRequestError:
            return []  # o PUUID muda quando a chave da Riot é de outro aplicativo
        return [match_id for match_id in ids if match_id not in self.pool]

    def _download(self, match_id: str) -> None:
        try:
            self.pool.add(self._riot.raw_match(match_id))
        except RiotRequestError:
            pass  # uma partida que a Riot não entrega não faz falta

    def _shopping(self, games: list[Game], data: GameData) -> list[tuple[Game, Shopping]]:
        found = []
        patience = MAX_WAIT_SECONDS
        for game in games:
            try:
                timeline = self._riot.timeline(game.match_id, game.puuid)
            except RiotLimitError as error:
                patience -= error.seconds
                if patience < 0:
                    break  # segue com as partidas que já vieram
                time.sleep(error.seconds)
                continue
            except RiotError:
                continue
            found.append((game, _shopping(timeline, game.participant, data)))
        return found


def describe(sample: Sample, data: GameData, opponent: str | None) -> str:
    """A amostra em texto, com IDs e nomes, para o modelo montar o plano."""
    if not sample.games:
        return "Nenhuma partida encontrada."

    def names(ids: Iterable[int]) -> str:
        return ", ".join(f"{i} {data.items[i]['nome']}" for i in ids if i in data.items) or "nada"

    games = sample.games
    lines = [f"Todas as partidas: {_record(games)}."]
    if opponent:
        faced = [g for g in games if g.opponent == opponent]
        lines.append(f"Contra {data.champions[opponent]['nome']}: {_record(faced)}.")
    lines.append("\nItens completos e botas no fim das partidas:")
    counts = Counter(i for g in games for i in set(g.items) if _is_core(i, data))
    for item, _ in counts.most_common(14):
        lines.append(f"- {names([item])}: {_record([g for g in games if item in g.items])}")
    runes = ", ".join(f"{r} {data.runes[r]['nome']}" for r in sample.runes)
    lines.append(f"\nRunas escolhidas para o plano: {runes or 'nenhuma'}")
    lines.append(f"Feitiços escolhidos para o plano: {', '.join(sample.spells) or 'nenhum'}")
    lines.append(f"Ordem das habilidades escolhida: {', '.join(sample.skills) or 'nenhuma'}")
    lines.append("\nCompras em ordem, partida por partida:")
    for game, shop in sample.shopping:
        rival = data.champions[game.opponent]["nome"] if game.opponent else "desconhecido"
        lines.append(
            f"- {'Vitória' if game.win else 'Derrota'} contra {rival}. "
            f"Começo: {names(shop.start)}. Primeira volta: {names(shop.first_back)}. "
            f"Botas e itens completos: {names(shop.items)}."
        )
    return "\n".join(lines)


def _shopping(timeline: dict[str, Any], me: int, data: GameData) -> Shopping:
    events = [
        e
        for frame in timeline["info"]["frames"]
        for e in frame["events"]
        if e.get("participantId") == me
    ]
    bought: list[tuple[int, int]] = []
    for event in events:
        if event["type"] == "ITEM_PURCHASED":
            bought.append((event["timestamp"], event["itemId"]))
        elif event["type"] == "ITEM_UNDO" and event["beforeId"]:
            # Desfaz a compra mais recente desse item; desfazer uma venda não muda nada aqui.
            index = next(
                (i for i in reversed(range(len(bought))) if bought[i][1] == event["beforeId"]), None
            )
            if index is not None:
                del bought[index]
    later = [(at, item) for at, item in bought if at > STARTING_MS]
    first_back = [item for at, item in later if at - later[0][0] <= SAME_SHOP_MS]
    levels: Counter[int] = Counter()
    skills = []
    for event in events:
        if event["type"] == "SKILL_LEVEL_UP" and event["skillSlot"] in SKILL_KEYS:
            levels[event["skillSlot"]] += 1
            if levels[event["skillSlot"]] == 5:
                skills.append(SKILL_KEYS[event["skillSlot"]])
    # Em partidas curtas a última habilidade não chega ao máximo, mas só resta uma.
    if len(skills) == 2:
        skills += [key for key in SKILL_KEYS.values() if key not in skills]
    return Shopping(
        start=tuple(item for at, item in bought if at <= STARTING_MS),
        first_back=tuple(first_back),
        items=tuple(dict.fromkeys(item for _, item in bought if _is_core(item, data))),
        skills=tuple(skills),
    )


def _is_core(item: int, data: GameData) -> bool:
    return item in data.items and data.items[item]["tipo"] != ""


def _favorite_page(pages: list[tuple[int, ...]]) -> tuple[int, ...]:
    """A página inteira mais usada entre as que têm a runa essencial mais usada."""
    keystone = _most_common(page[0] for page in pages)
    return _most_common(page for page in pages if page[0] == keystone) or ()


Value = TypeVar("Value", bound=Hashable)


def _most_common(values: Iterable[Value]) -> Value | None:
    return next((value for value, _ in Counter(values).most_common(1)), None)


def _record(games: list[Game]) -> str:
    return f"{len(games)} partida(s), {sum(g.win for g in games)} vitória(s)"


def _same(name: str, champion: str) -> bool:
    # A API de partidas às vezes muda a caixa do nome (FiddleSticks).
    return name.lower() == champion.lower()


def short_version(version: str) -> str:
    return ".".join(version.split(".")[:2])


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))
