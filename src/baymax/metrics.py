"""Transforma o JSON da Riot em fatos numerados, sem IA.

Todo número que o jogador vê sai daqui. O modelo só recebe esses fatos e os cita
pelo ID, então não tem como inventar uma estatística que apareça como evidência.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

SUMMONERS_RIFT = 11
BOT_QUEUES = {830, 840, 850, 870, 880, 890}
MIN_SECONDS = 300
MINUTE = 60_000
ROLES = {
    "TOP": "topo",
    "JUNGLE": "selva",
    "MIDDLE": "meio",
    "BOTTOM": "atirador",
    "UTILITY": "suporte",
}
MONSTERS = {
    "DRAGON": "dragão",
    "BARON_NASHOR": "Barão",
    "RIFTHERALD": "Arauto",
    "HORDE": "larvas do Vazio",
    "ATAKHAN": "Atakhan",
}
# O mapa vai de 0 a cerca de 14.800 nos dois eixos, com a base azul em (0, 0).
RIVER_SUM = 14_800
RIVER_MARGIN = 2_000


@dataclass(frozen=True)
class Fact:
    id: str
    text: str


@dataclass
class Match:
    id: str
    played_at: datetime
    champion: str
    opponent: str | None
    role: str
    win: bool
    minutes: float
    version: str
    stats: dict[str, float]
    facts: list[Fact] = field(default_factory=list)

    @property
    def title(self) -> str:
        versus = f" contra {self.opponent}" if self.opponent else ""
        result = "vitória" if self.win else "derrota"
        return f"{self.champion} ({self.role}){versus}: {result} em {self.minutes:.0f} min"


@dataclass(frozen=True)
class Metric:
    label: str
    digits: int = 1
    suffix: str = ""

    def format(self, value: float) -> str:
        return number(value, self.digits) + self.suffix


# As metas de treino só podem usar estas métricas, porque o Baymax consegue medi-las.
METRICS = {
    "cs_por_minuto": Metric("CS por minuto"),
    "mortes": Metric("Mortes por partida"),
    "mortes_antes_dos_15": Metric("Mortes antes dos 15 min"),
    "participacao_em_abates": Metric("Participação em abates", 0, "%"),
    "fatia_do_dano": Metric("Fatia do dano do time", 0, "%"),
    "visao_por_minuto": Metric("Placar de visão por minuto", 2),
    "sentinelas_de_controle": Metric("Sentinelas de controle compradas"),
    "ouro_aos_10": Metric("Diferença de ouro para o oponente direto aos 10 min", 0),
}


def number(value: float, digits: int = 1) -> str:
    return f"{value:,.{digits}f}".translate(str.maketrans(",.", ".,"))


def signed(value: float) -> str:
    return ("+" if value > 0 else "") + number(value, 0)


def clock(ms: int) -> str:
    return f"{ms // MINUTE}:{ms % MINUTE // 1000:02d}"


def is_reviewable(match: dict[str, Any], puuid: str) -> bool:
    info = match["info"]
    return (
        info["mapId"] == SUMMONERS_RIFT
        and info["gameType"] == "MATCHED_GAME"
        and info["queueId"] not in BOT_QUEUES
        and info["gameDuration"] >= MIN_SECONDS
        and any(
            p["puuid"] == puuid and not p["gameEndedInEarlySurrender"] for p in info["participants"]
        )
    )


def summarize(match: dict[str, Any], timeline: dict[str, Any], puuid: str) -> Match:
    info = match["info"]
    players = {p["participantId"]: p for p in info["participants"]}
    me = next(p for p in players.values() if p["puuid"] == puuid)
    team = [p for p in players.values() if p["teamId"] == me["teamId"]]
    opponent = next(
        (
            p
            for p in players.values()
            if p["teamId"] != me["teamId"] and p["teamPosition"] == me["teamPosition"] != ""
        ),
        None,
    )
    minutes = info["gameDuration"] / 60
    frames = timeline["info"]["frames"]
    events = [event for frame in frames for event in frame["events"]]
    facts: list[Fact] = []

    def add(fact_id: str, text: str) -> None:
        facts.append(Fact(fact_id, text))

    def compare(mine: str, get: Callable[[dict[str, Any]], str]) -> str:
        return f"{mine} ({opponent['championName']}: {get(opponent)})" if opponent else mine

    cs = _cs(me) / minutes
    vision = me["visionScore"] / minutes
    team_kills = sum(p["kills"] for p in team)
    participation = _percent(me["kills"] + me["assists"], team_kills)
    damage_share = _percent(
        me["totalDamageDealtToChampions"], sum(p["totalDamageDealtToChampions"] for p in team)
    )
    deaths = [
        e for e in events if e["type"] == "CHAMPION_KILL" and e["victimId"] == me["participantId"]
    ]
    early_deaths = sum(e["timestamp"] < 15 * MINUTE for e in deaths)

    stats: dict[str, float] = {
        "cs_por_minuto": cs,
        "mortes": me["deaths"],
        "mortes_antes_dos_15": early_deaths,
        "participacao_em_abates": participation,
        "fatia_do_dano": damage_share,
        "visao_por_minuto": vision,
        "sentinelas_de_controle": me["visionWardsBoughtInGame"],
    }

    add("kda", compare(f"KDA {_kda(me)}", _kda))
    add(
        "farm",
        compare(f"{number(cs)} CS por minuto", lambda p: number(_cs(p) / minutes)),
    )
    add(
        "participacao",
        f"Participou de {participation:.0f}% dos {team_kills} abates do time",
    )
    add(
        "dano",
        compare(
            f"{number(me['totalDamageDealtToChampions'], 0)} de dano a campeões, "
            f"{damage_share:.0f}% do time",
            lambda p: number(p["totalDamageDealtToChampions"], 0),
        ),
    )
    add(
        "visao",
        compare(
            f"{number(vision, 2)} de placar de visão por minuto",
            lambda p: number(p["visionScore"] / minutes, 2),
        ),
    )
    add(
        "sentinelas",
        compare(
            f"{me['visionWardsBoughtInGame']} sentinelas de controle compradas, "
            f"{me['wardsPlaced']} sentinelas colocadas e {me['wardsKilled']} destruídas",
            lambda p: f"{p['visionWardsBoughtInGame']}, {p['wardsPlaced']} e {p['wardsKilled']}",
        ),
    )

    if opponent:
        for minute in (10, 15, 20):
            frame = _frame_at(frames, minute)
            if frame is None:
                continue
            mine = frame["participantFrames"][str(me["participantId"])]
            theirs = frame["participantFrames"][str(opponent["participantId"])]
            gold = mine["totalGold"] - theirs["totalGold"]
            stats[f"ouro_aos_{minute}"] = gold
            add(
                f"rota_{minute}",
                f"Aos {minute} min, contra {opponent['championName']}: "
                f"{signed(gold)} de ouro, {signed(mine['xp'] - theirs['xp'])} de experiência, "
                f"{signed(_frame_cs(mine) - _frame_cs(theirs))} de CS",
            )

    objectives = [e for e in events if e["type"] == "ELITE_MONSTER_KILL"]
    if objectives:
        ours = [e for e in objectives if e.get("killerTeamId") == me["teamId"]]
        # Os times são 100 e 200; 300 é neutro, como o Arauto que some sem ser morto.
        lost = [e for e in objectives if e.get("killerTeamId") == 300 - me["teamId"]]
        present = sum(_took_part(e, me["participantId"]) for e in ours)
        add(
            "objetivos",
            f"Seu time fez {_count_monsters(ours)}; o inimigo, {_count_monsters(lost)}. "
            f"Você participou de {present} dos {len(ours)} do seu time",
        )
    else:
        lost = []

    for index, event in enumerate(deaths, start=1):
        add(f"morte_{index}", _describe_death(event, me, players, lost))

    return Match(
        id=match["metadata"]["matchId"],
        played_at=datetime.fromtimestamp(info["gameCreation"] / 1000, tz=UTC),
        champion=me["championName"],
        opponent=opponent["championName"] if opponent else None,
        role=ROLES.get(me["teamPosition"], "posição indefinida"),
        win=me["win"],
        minutes=minutes,
        version=".".join(info["gameVersion"].split(".")[:2]),
        stats=stats,
        facts=facts,
    )


def average(matches: list[Match], metric: str) -> float | None:
    values = [m.stats[metric] for m in matches if metric in m.stats]
    return sum(values) / len(values) if values else None


def profile_facts(matches: list[Match]) -> list[Fact]:
    """Padrões de várias partidas: médias, vitória contra derrota, campeões e posições."""
    wins = [m for m in matches if m.win]
    losses = [m for m in matches if not m.win]
    facts = [
        Fact("resultado", f"{_plural(len(wins), 'vitória')} em {_plural(len(matches), 'partida')}")
    ]
    for key, metric in METRICS.items():
        overall = average(matches, key)
        if overall is None:
            continue
        text = f"{metric.label}: {metric.format(overall)} em média"
        in_wins, in_losses = average(wins, key), average(losses, key)
        if in_wins is not None and in_losses is not None:
            text += (
                f" ({metric.format(in_wins)} nas vitórias, {metric.format(in_losses)} nas derrotas)"
            )
        facts.append(Fact(key, text))
    champions = len({m.champion for m in matches})
    facts.append(Fact("campeoes", f"Campeões diferentes jogados: {champions}"))
    for prefix, get in (("campeao", lambda m: m.champion), ("posicao", lambda m: m.role)):
        for index, (name, games) in enumerate(Counter(map(get, matches)).most_common(5), start=1):
            won = sum(m.win for m in matches if get(m) == name)
            facts.append(
                Fact(
                    f"{prefix}_{index}",
                    f"{name}: {_plural(games, 'partida')}, {_plural(won, 'vitória')}",
                )
            )
    return facts


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def _cs(player: dict[str, Any]) -> int:
    return player["totalMinionsKilled"] + player["neutralMinionsKilled"]


def _frame_cs(frame: dict[str, Any]) -> int:
    return frame["minionsKilled"] + frame["jungleMinionsKilled"]


def _kda(player: dict[str, Any]) -> str:
    return f"{player['kills']}/{player['deaths']}/{player['assists']}"


def _percent(part: float, whole: float) -> float:
    return 100 * part / whole if whole else 0


def _frame_at(frames: list[dict[str, Any]], minute: int) -> dict[str, Any] | None:
    frame = min(frames, key=lambda f: abs(f["timestamp"] - minute * MINUTE), default=None)
    if frame is None or abs(frame["timestamp"] - minute * MINUTE) > MINUTE / 2:
        return None
    return frame


def _took_part(event: dict[str, Any], participant_id: int) -> bool:
    return participant_id in (event.get("killerId"), *event.get("assistingParticipantIds", []))


def _monster(event: dict[str, Any]) -> str:
    return MONSTERS.get(event["monsterType"], event["monsterType"])


def _count_monsters(events: list[dict[str, Any]]) -> str:
    counts = Counter(map(_monster, events))
    return ", ".join(f"{total}x {name}" for name, total in counts.items()) or "nenhum objetivo"


def _describe_death(
    event: dict[str, Any],
    me: dict[str, Any],
    players: dict[int, dict[str, Any]],
    lost_objectives: list[dict[str, Any]],
) -> str:
    killer = players.get(event.get("killerId", 0))
    text = f"Morte aos {clock(event['timestamp'])}"
    if position := event.get("position"):
        text += f" {_map_side(position, me['teamId'])}"
    if killer:
        text += f", para {killer['championName']}"
        helpers = len(event.get("assistingParticipantIds", []))
        if helpers:
            text += f" com {helpers} assistência{'s' if helpers > 1 else ''}"
        else:
            text += " sozinho"
    else:
        text += ", para torre, tropa ou monstro"
    followed = next(
        (e for e in lost_objectives if 0 <= e["timestamp"] - event["timestamp"] <= MINUTE), None
    )
    if followed:
        seconds = (followed["timestamp"] - event["timestamp"]) // 1000
        text += f"; o inimigo fez {_monster(followed)} {seconds} s depois"
    return text


def _map_side(position: dict[str, int], team_id: int) -> str:
    offset = position["x"] + position["y"] - RIVER_SUM
    if abs(offset) <= RIVER_MARGIN:
        return "perto do rio"
    blue_side = offset < 0
    return "no seu lado do mapa" if blue_side == (team_id == 100) else "no lado inimigo do mapa"
