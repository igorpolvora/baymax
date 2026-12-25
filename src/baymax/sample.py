"""Partidas fictícias no formato da API da Riot, para testar o Baymax sem chave."""

from __future__ import annotations

import random
from typing import Any

from .metrics import Match, summarize

PUUID = "exemplo-1"
POSITIONS = ("TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY")
CHAMPIONS = (
    ("Garen", "LeeSin", "Ahri", "Jinx", "Thresh"),
    ("Darius", "Vi", "Syndra", "Caitlyn", "Lulu"),
)
CS_PER_MINUTE = (7.0, 5.5, 7.2, 7.8, 1.2)
MAIN = 3  # Ahri, no meio do time azul


class SampleClient:
    """Tem os mesmos métodos do RiotClient, com dados inventados."""

    def recent_matches(self, riot_id: str, count: int) -> list[Match]:
        return [_summary(seed) for seed in range(1, count + 1)]

    def match(self, riot_id: str, match_id: str) -> Match:
        return _summary(1)


def _summary(seed: int) -> Match:
    match, timeline = build(seed)
    return summarize(match, timeline, PUUID)


def build(seed: int) -> tuple[dict[str, Any], dict[str, Any]]:
    rng = random.Random(seed)
    minutes = rng.randint(24, 36)
    blue_wins = rng.random() < 0.5
    events = _events(rng, minutes, blue_wins)
    kills = [e for e in events if e["type"] == "CHAMPION_KILL"]

    participants = []
    for pid in range(1, 11):
        slot = (pid - 1) % 5
        team = 100 if pid <= 5 else 200
        support = slot == 4
        participants.append(
            {
                "participantId": pid,
                "puuid": PUUID if pid == MAIN else f"exemplo-outro-{pid}",
                "teamId": team,
                "teamPosition": POSITIONS[slot],
                "championName": CHAMPIONS[team // 200][slot],
                "win": blue_wins == (team == 100),
                "gameEndedInEarlySurrender": False,
                "kills": sum(e["killerId"] == pid for e in kills),
                "deaths": sum(e["victimId"] == pid for e in kills),
                "assists": sum(pid in e["assistingParticipantIds"] for e in kills),
                "totalMinionsKilled": round(
                    CS_PER_MINUTE[slot] * minutes * rng.uniform(0.75, 1.05)
                ),
                "neutralMinionsKilled": rng.randint(0, 12),
                "totalDamageDealtToChampions": rng.randint(5_000, 10_000)
                if support
                else rng.randint(12_000, 30_000),
                "visionScore": rng.randint(45, 80) if support else rng.randint(10, 32),
                "visionWardsBoughtInGame": rng.randint(4, 9) if support else rng.randint(0, 3),
                "wardsPlaced": rng.randint(20, 35) if support else rng.randint(5, 13),
                "wardsKilled": rng.randint(0, 8),
            }
        )

    ids = [p["puuid"] for p in participants]
    metadata = {"matchId": f"EXEMPLO_{seed}", "participants": ids}
    match = {
        "metadata": metadata,
        "info": {
            "gameCreation": 1_798_100_000_000 - seed * 86_400_000,
            "gameDuration": minutes * 60,
            "gameType": "MATCHED_GAME",
            "gameVersion": "0.0.1",
            "mapId": 11,
            "queueId": 420,
            "participants": participants,
        },
    }
    timeline = {
        "metadata": metadata,
        "info": {"frameInterval": 60_000, "frames": _frames(rng, minutes, events)},
    }
    return match, timeline


def _events(rng: random.Random, minutes: int, blue_wins: bool) -> list[dict[str, Any]]:
    events = []
    for _ in range(rng.randint(35, 50)):
        blue_kill = rng.random() < (0.6 if blue_wins else 0.4)
        killers, victims = (range(1, 6), range(6, 11)) if blue_kill else (range(6, 11), range(1, 6))
        killer, *helpers = rng.sample(killers, rng.randint(1, 4))
        events.append(
            {
                "type": "CHAMPION_KILL",
                "timestamp": rng.randint(150, minutes * 60 - 10) * 1000,
                "killerId": killer,
                "victimId": rng.choice(victims),
                "assistingParticipantIds": helpers,
                "position": {"x": rng.randint(1_000, 13_800), "y": rng.randint(1_000, 13_800)},
            }
        )
    schedule = [(6, "DRAGON"), (8, "HORDE"), (12, "DRAGON"), (15, "RIFTHERALD"), (18, "DRAGON")]
    schedule += [(23, "BARON_NASHOR")]
    for minute, monster in schedule:
        blue = rng.random() < (0.65 if blue_wins else 0.35)
        killer, *helpers = rng.sample(range(1, 6) if blue else range(6, 11), 3)
        events.append(
            {
                "type": "ELITE_MONSTER_KILL",
                "timestamp": minute * 60_000 + rng.randint(0, 59) * 1000,
                "monsterType": monster,
                "killerId": killer,
                "killerTeamId": 100 if blue else 200,
                "assistingParticipantIds": helpers,
                "position": {"x": 9_866, "y": 4_414}
                if monster == "DRAGON"
                else {"x": 5_007, "y": 10_471},
            }
        )
    for pid in range(1, 11):
        events.append(
            {
                "type": "LEVEL_UP",
                "participantId": pid,
                "level": 6,
                "timestamp": rng.randint(410, 500) * 1000,
            }
        )
        events += [
            {
                "type": "WARD_PLACED",
                "creatorId": pid,
                "wardType": "YELLOW_TRINKET",
                "timestamp": minute * 60_000,
            }
            for minute in range(rng.randint(3, 5), minutes, rng.randint(3, 5))
        ]
    return sorted(events, key=lambda e: e["timestamp"])


def _frames(rng: random.Random, minutes: int, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    pace = {pid: rng.uniform(0.85, 1.15) for pid in range(1, 11)}
    gold = dict.fromkeys(pace, 500)
    golds = [dict(gold)]
    for _ in range(minutes):
        for pid in gold:
            gold[pid] += round(rng.uniform(150, 620) * pace[pid])
        golds.append(dict(gold))
    return [
        {
            "timestamp": minute * 60_000,
            "events": [
                e for e in events if (minute - 1) * 60_000 <= e["timestamp"] < minute * 60_000
            ],
            "participantFrames": {
                str(pid): {
                    "totalGold": golds[minute][pid],
                    "xp": round(480 * minute * pace[pid]),
                    "minionsKilled": round(CS_PER_MINUTE[(pid - 1) % 5] * minute * pace[pid]),
                    "jungleMinionsKilled": 0,
                }
                for pid in pace
            },
        }
        for minute in range(minutes + 1)
    ]
