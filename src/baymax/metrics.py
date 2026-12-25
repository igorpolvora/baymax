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
OWN_SIDE, RIVER, ENEMY_SIDE = "no seu lado do mapa", "perto do rio", "no lado inimigo do mapa"
MONSTER_WEIGHT = {"DRAGON": 2, "RIFTHERALD": 2, "BARON_NASHOR": 3, "ATAKHAN": 3}


@dataclass(frozen=True)
class Fact:
    id: str
    text: str
    # Só os fatos com hora marcada têm os campos abaixo. A posição é a porcentagem do
    # mapa, com (0, 0) no canto superior esquerdo, como em uma imagem.
    title: str = ""
    at: int | None = None
    x: float | None = None
    y: float | None = None
    good: bool = False
    weight: int = 0


@dataclass(frozen=True)
class Death:
    at: int
    enemy_side: bool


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
    kda: tuple[int, int, int] = (0, 0, 0)
    blue_side: bool = True
    gold_diff: list[int] = field(default_factory=list)
    deaths: list[Death] = field(default_factory=list)

    @property
    def title(self) -> str:
        versus = f" contra {self.opponent}" if self.opponent else ""
        result = "vitória" if self.win else "derrota"
        return f"{self.champion} ({self.role}){versus}: {result} em {self.minutes:.0f} min"


@dataclass(frozen=True)
class Metric:
    label: str
    goal: str
    digits: int = 1
    suffix: str = ""
    lower_is_better: bool = False

    def format(self, value: float) -> str:
        return number(value, self.digits) + self.suffix

    def goal_text(self, target: float) -> str:
        digits = 0 if float(target).is_integer() else self.digits
        return self.goal.format(number(target, digits) + self.suffix)


# As metas de treino só podem usar estas métricas, porque o Baymax consegue medi-las.
METRICS = {
    "cs_por_minuto": Metric("CS por minuto", "Abater {} tropas por minuto"),
    "mortes": Metric("Mortes por partida", "Morrer no máximo {} vezes", lower_is_better=True),
    "mortes_antes_dos_15": Metric(
        "Mortes antes dos 15 min",
        "Morrer no máximo {} vezes até os 15 minutos",
        lower_is_better=True,
    ),
    "participacao_em_abates": Metric(
        "Participação em abates", "Participar de {} dos abates do time", 0, "%"
    ),
    "fatia_do_dano": Metric("Fatia do dano do time", "Causar {} do dano do time", 0, "%"),
    "visao_por_minuto": Metric("Placar de visão por minuto", "Chegar a {} de visão por minuto", 2),
    "sentinelas_de_controle": Metric(
        "Sentinelas de controle compradas", "Comprar {} sentinelas de controle"
    ),
    "ouro_aos_10": Metric(
        "Diferença de ouro para o oponente direto aos 10 min",
        "Chegar aos 10 minutos com {} de ouro de diferença",
        0,
    ),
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

    levels = _level_six(events, me, opponent)
    if levels:
        facts.append(levels)
    facts += _solo_kills(events, me, players)
    facts += _team_objectives(objectives, me)
    wards = [
        e["timestamp"]
        for e in events
        if e["type"] == "WARD_PLACED" and e.get("creatorId") == me["participantId"]
    ]
    for index, event in enumerate(deaths, start=1):
        facts.append(_death_fact(index, event, me, players, lost, wards))

    gold_diff = []
    if opponent:
        mine, theirs = str(me["participantId"]), str(opponent["participantId"])
        gold_diff = [
            f["participantFrames"][mine]["totalGold"] - f["participantFrames"][theirs]["totalGold"]
            for f in frames
        ]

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
        kda=(me["kills"], me["deaths"], me["assists"]),
        blue_side=me["teamId"] == 100,
        gold_diff=gold_diff,
        deaths=[Death(e["timestamp"], _side(e, me["teamId"]) == ENEMY_SIDE) for e in deaths],
    )


def default_goals(matches: list[Match]) -> dict[str, float]:
    """Metas a partir das médias, para quando não há uma análise do Gemini."""
    goals: dict[str, float] = {}
    if deaths := average(matches, "mortes"):
        goals["mortes"] = max(3, round(deaths * 0.8))
    if vision := average(matches, "visao_por_minuto"):
        goals["visao_por_minuto"] = round(vision * 1.15, 2)
    # Suporte não disputa tropas, então a meta de farm não vale para quem joga mais disso.
    supports = sum(m.role == ROLES["UTILITY"] for m in matches)
    farm = average(matches, "cs_por_minuto")
    if farm and supports <= len(matches) / 2:
        goals["cs_por_minuto"] = round(farm * 1.1, 1)
    return goals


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


def _place(event: dict[str, Any]) -> dict[str, float]:
    position = event.get("position")
    if not position:
        return {}
    return {
        "x": round(100 * position["x"] / RIVER_SUM, 1),
        "y": round(100 - 100 * position["y"] / RIVER_SUM, 1),
    }


def _side(event: dict[str, Any], team_id: int) -> str:
    position = event.get("position")
    if not position:
        return ""
    offset = position["x"] + position["y"] - RIVER_SUM
    if abs(offset) <= RIVER_MARGIN:
        return RIVER
    return OWN_SIDE if (offset < 0) == (team_id == 100) else ENEMY_SIDE


def _level_six(
    events: list[dict[str, Any]], me: dict[str, Any], opponent: dict[str, Any] | None
) -> Fact | None:
    times = {
        e["participantId"]: e["timestamp"]
        for e in events
        if e["type"] == "LEVEL_UP" and e.get("level") == 6
    }
    mine = times.get(me["participantId"])
    theirs = times.get(opponent["participantId"]) if opponent else None
    if mine is None or theirs is None:
        return None
    first = mine < theirs
    return Fact(
        "nivel_6",
        f"Nível 6 aos {clock(mine)}; {opponent['championName']} chegou aos {clock(theirs)}",
        title="Nível 6 antes do oponente" if first else "Nível 6 depois do oponente",
        at=mine,
        good=first,
        weight=1,
    )


def _solo_kills(
    events: list[dict[str, Any]], me: dict[str, Any], players: dict[int, dict[str, Any]]
) -> list[Fact]:
    kills = [
        e
        for e in events
        if e["type"] == "CHAMPION_KILL"
        and e.get("killerId") == me["participantId"]
        and not e.get("assistingParticipantIds")
    ]
    facts = []
    for index, event in enumerate(kills, start=1):
        victim = players[event["victimId"]]["championName"]
        where = _side(event, me["teamId"])
        facts.append(
            Fact(
                f"abate_{index}",
                f"Abate sem ajuda aos {clock(event['timestamp'])} em {victim} {where}".strip(),
                title=f"Abate sem ajuda em {victim}",
                at=event["timestamp"],
                good=True,
                weight=3,
                **_place(event),
            )
        )
    return facts


def _team_objectives(objectives: list[dict[str, Any]], me: dict[str, Any]) -> list[Fact]:
    mine = [
        e
        for e in objectives
        if e["monsterType"] in MONSTER_WEIGHT and _took_part(e, me["participantId"])
    ]
    return [
        Fact(
            f"objetivo_{index}",
            f"Participou do objetivo {_monster(event)} aos {clock(event['timestamp'])}",
            title=f"Presente no objetivo: {_monster(event)}",
            at=event["timestamp"],
            good=True,
            weight=MONSTER_WEIGHT[event["monsterType"]],
            **_place(event),
        )
        for index, event in enumerate(mine, start=1)
    ]


def _death_fact(
    index: int,
    event: dict[str, Any],
    me: dict[str, Any],
    players: dict[int, dict[str, Any]],
    lost_objectives: list[dict[str, Any]],
    wards: list[int],
) -> Fact:
    at = event["timestamp"]
    killer = players.get(event.get("killerId", 0))
    where = _side(event, me["teamId"])
    title = f"Morte {where or 'no mapa'}"
    text = f"Morte aos {clock(at)} {where}".strip()
    if killer:
        text += f", para {killer['championName']}"
        helpers = len(event.get("assistingParticipantIds", []))
        if helpers:
            text += f" com {helpers} assistência{'s' if helpers > 1 else ''}"
        else:
            text += " sozinho"
    else:
        text += ", para torre, tropa ou monstro"
    unseen = not any(at - 2 * MINUTE <= ward <= at for ward in wards)
    if unseen:
        text += "; nenhuma sentinela sua nos 2 minutos anteriores"
    followed = next((e for e in lost_objectives if 0 <= e["timestamp"] - at <= MINUTE), None)
    if followed:
        monster = _monster(followed)
        title = f"Morte logo antes do objetivo: {monster}"
        text += f"; o inimigo fez {monster} {(followed['timestamp'] - at) // 1000} s depois"
    return Fact(
        f"morte_{index}",
        text,
        title=title,
        at=at,
        weight=1 + unseen + 2 * bool(followed),
        **_place(event),
    )
