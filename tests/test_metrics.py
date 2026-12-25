from baymax.metrics import average, is_reviewable, number, profile_facts, summarize
from baymax.sample import PUUID, SampleClient, build


def _with_events(*events):
    """Partida de exemplo em que só acontecem os eventos informados."""
    match, timeline = build(1)
    for frame in timeline["info"]["frames"]:
        frame["events"] = []
    timeline["info"]["frames"][0]["events"] = list(events)
    return match, timeline


def _kill(timestamp, killer=8, victim=3, helpers=(), x=11_000, y=11_000):
    return {
        "type": "CHAMPION_KILL",
        "timestamp": timestamp,
        "killerId": killer,
        "victimId": victim,
        "assistingParticipantIds": list(helpers),
        "position": {"x": x, "y": y},
    }


def _facts(match, timeline):
    return {f.id: f.text for f in summarize(match, timeline, PUUID).facts}


def test_numbers_use_brazilian_format():
    assert number(12345.6) == "12.345,6"


def test_lane_comparison_uses_the_same_position():
    match, timeline = _with_events()
    frame = timeline["info"]["frames"][10]["participantFrames"]
    frame["3"] = {"totalGold": 4000, "xp": 5000, "minionsKilled": 80, "jungleMinionsKilled": 4}
    frame["8"] = {"totalGold": 3500, "xp": 5200, "minionsKilled": 70, "jungleMinionsKilled": 0}
    summary = summarize(match, timeline, PUUID)
    facts = {f.id: f.text for f in summary.facts}
    assert summary.opponent == "Syndra"
    assert facts["rota_10"] == (
        "Aos 10 min, contra Syndra: +500 de ouro, -200 de experiência, +14 de CS"
    )


def test_death_is_linked_to_objective_lost_right_after():
    dragon = {
        "type": "ELITE_MONSTER_KILL",
        "timestamp": 760_000,
        "monsterType": "DRAGON",
        "killerId": 7,
        "killerTeamId": 200,
    }
    facts = _facts(*_with_events(_kill(720_000, helpers=[7]), dragon))
    assert facts["morte_1"] == (
        "Morte aos 12:00 no lado inimigo do mapa, para Syndra com 1 assistência; "
        "nenhuma sentinela sua nos 2 minutos anteriores; "
        "o inimigo fez dragão 40 s depois"
    )


def test_map_side_depends_on_the_team():
    match, timeline = _with_events(_kill(720_000))
    for player in match["info"]["participants"]:
        player["teamId"] = 300 - player["teamId"]
    assert "no seu lado do mapa" in _facts(match, timeline)["morte_1"]


def test_death_without_a_champion_killer():
    assert "torre, tropa ou monstro" in _facts(*_with_events(_kill(60_000, killer=0)))["morte_1"]


def test_missing_opponent_is_not_compared():
    match, timeline = _with_events()
    match["info"]["participants"][7]["teamPosition"] = ""
    summary = summarize(match, timeline, PUUID)
    assert summary.opponent is None
    assert "ouro_aos_10" not in summary.stats


def test_only_real_summoners_rift_games_are_reviewable():
    for key, value in [("mapId", 12), ("queueId", 870), ("gameDuration", 200)]:
        match, _ = build(1)
        assert is_reviewable(match, PUUID)
        match["info"][key] = value
        assert not is_reviewable(match, PUUID)
    remake, _ = build(1)
    remake["info"]["participants"][2]["gameEndedInEarlySurrender"] = True
    assert not is_reviewable(remake, PUUID)


def test_profile_separates_wins_from_losses():
    matches = SampleClient().recent_matches("", 2)
    matches[0].win, matches[1].win = True, False
    matches[0].stats["mortes"], matches[1].stats["mortes"] = 2, 8
    facts = {f.id: f.text for f in profile_facts(matches)}
    assert average(matches, "mortes") == 5
    assert facts["mortes"] == (
        "Mortes por partida: 5,0 em média (2,0 nas vitórias, 8,0 nas derrotas)"
    )


def test_objective_that_despawned_belongs_to_nobody():
    herald = {
        "type": "ELITE_MONSTER_KILL",
        "timestamp": 730_000,
        "monsterType": "RIFTHERALD",
        "killerId": 0,
        "killerTeamId": 300,
    }
    facts = _facts(*_with_events(_kill(720_000), herald))
    assert "o inimigo, nenhum objetivo" in facts["objetivos"]
    assert "Arauto" not in facts["morte_1"]


def test_profile_counts_different_champions():
    matches = SampleClient().recent_matches("", 2)
    matches[0].champion = "Zed"
    facts = {f.id: f.text for f in profile_facts(matches)}
    assert facts["campeoes"] == "Campeões diferentes jogados: 2"
    assert facts["campeao_1"].startswith("Zed: 1 partida, ")
