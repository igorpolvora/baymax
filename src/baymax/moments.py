"""Os momentos que a tela da partida mostra no gráfico e no mapa."""

from __future__ import annotations

from typing import Any

from .coach import Mistake, Point, Review
from .metrics import Fact, Match

MAX_BAD, MAX_GOOD = 3, 2


def moments(match: Match, review: Review | None) -> list[dict[str, Any]]:
    """Momentos da análise do Gemini ou, sem ela, os fatos de maior peso da partida."""
    if review is None:
        timed = sorted(
            (f for f in match.facts if f.at is not None), key=lambda f: f.weight, reverse=True
        )
        chosen = [f for f in timed if not f.good][:MAX_BAD] + [f for f in timed if f.good][
            :MAX_GOOD
        ]
        found = [_moment(fact.good, fact.title, fact.text, "", [], fact) for fact in chosen]
    else:
        facts = {fact.id: fact for fact in match.facts}
        points: list[tuple[bool, Point]] = [(True, p) for p in review.acertos]
        points += [(False, p) for p in review.erros]
        found = []
        for good, point in points:
            evidence = [facts[e] for e in point.evidencias]
            timed_fact = next((f for f in evidence if f.at is not None), None)
            advice = point.como_corrigir if isinstance(point, Mistake) else ""
            proof = [f.text for f in evidence]
            found.append(_moment(good, point.titulo, point.explicacao, advice, proof, timed_fact))
    # `ordem` guarda a importância; a tela mostra em ordem de tempo.
    ranked = [{**moment, "ordem": order} for order, moment in enumerate(found)]
    return sorted(ranked, key=lambda m: (m["ms"] is None, m["ms"] or 0))


def _moment(
    good: bool, title: str, text: str, advice: str, proof: list[str], fact: Fact | None
) -> dict[str, Any]:
    return {
        "repetir": good,
        "titulo": title,
        "texto": text,
        "proxima": advice,
        "provas": proof,
        "ms": fact.at if fact else None,
        "x": fact.x if fact else None,
        "y": fact.y if fact else None,
    }
