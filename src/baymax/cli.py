"""Linha de comando do Baymax."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import find_dotenv, load_dotenv

from .coach import Chat, Coach, CoachError, Point, Profile, Review
from .metrics import METRICS, Fact, Match, average, profile_facts
from .riot import REGIONS, RiotClient, RiotError
from .sample import SampleClient

CACHE_DIR = Path.home() / ".cache" / "baymax"
EXIT_WORDS = {"sair", "exit", "quit"}


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")  # o console do Windows pode usar outra
    load_dotenv(find_dotenv(usecwd=True))
    args = _parser().parse_args(argv)
    try:
        args.run(args)
    except (RiotError, CoachError) as error:
        print(f"\n{error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print()
        return 130
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="baymax", description="Coach de League of Legends.")
    commands = parser.add_subparsers(required=True, metavar="comando")

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("jogador", nargs="?", help='Riot ID entre aspas, como "Fulano#BR1"')
    common.add_argument("--regiao", choices=REGIONS, default="americas", help="padrão: americas")
    common.add_argument("--exemplo", action="store_true", help="usa partidas fictícias")

    review = commands.add_parser("analisar", parents=[common], help="análise pós-jogo")
    review.add_argument("--partida", help="ID da partida (BR1_123); padrão: a última")
    review.add_argument("--sem-ia", action="store_true", help="mostra só as métricas")
    review.set_defaults(run=_review)

    profile = commands.add_parser("perfil", parents=[common], help="padrões e metas de treino")
    profile.add_argument("--partidas", type=_count, default=10, help="de 1 a 20; padrão: 10")
    profile.add_argument("--sem-ia", action="store_true", help="mostra só as métricas")
    profile.set_defaults(run=_profile)

    chat = commands.add_parser("chat", parents=[common], help="conversa com o coach")
    chat.add_argument("--partidas", type=_count, default=10, help="de 1 a 20; padrão: 10")
    chat.set_defaults(run=_chat)
    return parser


def _count(text: str) -> int:
    value = int(text)
    if not 1 <= value <= 20:
        raise argparse.ArgumentTypeError("escolha de 1 a 20 partidas")
    return value


def _source(args: argparse.Namespace) -> RiotClient | SampleClient:
    if args.exemplo:
        print("Usando partidas fictícias de exemplo.\n")
        return SampleClient()
    if not args.jogador:
        raise RiotError('Informe o jogador, como "Fulano#BR1", ou use --exemplo.')
    key = os.environ.get("RIOT_API_KEY")
    if not key:
        raise RiotError(
            "Defina RIOT_API_KEY no arquivo .env (gere a chave em "
            "https://developer.riotgames.com/) ou use --exemplo."
        )
    return RiotClient(key, region=args.regiao, cache_dir=CACHE_DIR)


def _review(args: argparse.Namespace) -> None:
    source = _source(args)
    if args.partida:
        match = source.match(args.jogador, args.partida)
    else:
        match = source.recent_matches(args.jogador, 1)[0]
    print(f"{match.title}\n{match.id}, versão {match.version}, {match.played_at:%d/%m/%Y}\n")
    if args.sem_ia:
        _print_facts(match.facts)
        return
    print("Analisando...\n", flush=True)
    _print_review(Coach().review(match), match)


def _profile(args: argparse.Namespace) -> None:
    matches = _source(args).recent_matches(args.jogador, args.partidas)
    print(f"Perfil com base em {len(matches)} partidas\n")
    if args.sem_ia:
        _print_facts(profile_facts(matches))
        return
    print("Analisando...\n", flush=True)
    _print_profile(Coach().profile(matches), matches)


def _chat(args: argparse.Namespace) -> None:
    matches = _source(args).recent_matches(args.jogador, args.partidas)
    chat = Coach().chat(matches)
    print(f"Li suas últimas {len(matches)} partidas. Pergunte à vontade, ou digite sair.")
    while True:
        try:
            question = input("\nVocê: ").strip()
        except EOFError:
            print()
            return
        if question.lower() in EXIT_WORDS:
            return
        if question:
            _answer(chat, question)


def _answer(chat: Chat, question: str) -> None:
    print("\nBaymax: ", end="", flush=True)
    try:
        sources = chat.ask(question, lambda text: print(text, end="", flush=True))
    except CoachError as error:
        print(f"\n{error}")
        return
    print()
    if sources:
        print("\nFontes:")
        for title, url in sources:
            print(f"  {title}: {url}")


def _print_facts(facts: list[Fact]) -> None:
    for fact in facts:
        print(f"- {fact.text}")


def _print_points(title: str, points: list[Point], facts: list[Fact]) -> None:
    if not points:
        return
    texts = {fact.id: fact.text for fact in facts}
    print(f"\n{title}")
    for index, point in enumerate(points, start=1):
        print(f"\n{index}. {point.titulo}\n   {point.explicacao}")
        if fix := getattr(point, "como_corrigir", None):
            print(f"   Como corrigir: {fix}")
        for evidence in point.evidencias:
            print(f"   - {texts[evidence]}")


def _print_review(review: Review, match: Match) -> None:
    print(review.resumo)
    _print_points("ACERTOS", review.acertos, match.facts)
    _print_points("ERROS", review.erros, match.facts)
    print(f"\nFOCO DA PRÓXIMA PARTIDA\n{review.foco}")


def _print_profile(profile: Profile, matches: list[Match]) -> None:
    print(profile.resumo)
    _print_points("PADRÕES", profile.padroes, profile_facts(matches))
    if profile.metas:
        print("\nMETAS DE TREINO")
    for goal in profile.metas:
        metric = METRICS[goal.metrica]
        current = metric.format(average(matches, goal.metrica))
        print(f"\n- {metric.label}: de {current} para {metric.format(goal.alvo)}")
        print(f"  {goal.como_treinar}")
