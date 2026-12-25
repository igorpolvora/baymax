"""Preparação para a próxima partida: build, confronto, micro e macro.

O Baymax junta partidas ranqueadas recentes com o campeão, e o Gemini monta o plano só com
itens, runas e habilidades que existem nos dados oficiais da Riot. Runas, feitiços e ordem
das habilidades são os mais usados nas partidas. Nomes, preços e imagens vêm dos dados
oficiais, nunca do modelo.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from .builds import ENOUGH_GAMES, Sample, describe
from .coach import BEST_MODEL, Coach
from .errors import CoachError
from .gamedata import GameData
from .metrics import ROLES, Match

SKILLS = Literal["P", "Q", "W", "E", "R"]
# Pontos do mapa em porcentagem, vistos do lado azul (base embaixo, à esquerda).
PLACES = {
    "sua_base": (9, 91),
    "rota_do_topo": (14, 14),
    "rota_do_meio": (50, 50),
    "rota_de_baixo": (87, 87),
    "sua_metade_do_meio": (41, 59),
    "metade_inimiga_do_meio": (60, 41),
    "rio_de_cima": (40, 40),
    "rio_de_baixo": (58, 59),
    "entrada_do_rio_no_topo": (29, 35),
    "covil_do_dragao": (67, 70),
    "covil_do_barao": (33, 29.5),
    "sua_selva_de_cima": (27, 47),
    "sua_selva_de_baixo": (51, 73),
    "selva_inimiga_de_cima": (48, 27),
    "selva_inimiga_de_baixo": (73, 52),
}

PLAN_TASK = """\
Monte o plano do jogador para a partida que vai começar, a partir das partidas \
ranqueadas e dos dados oficiais. Use só IDs que aparecem nos dados oficiais. Não invente \
taxas nem números. A amostra de partidas é pequena: serve para ver o que os jogadores \
compram, não para dizer o que ganha mais. Seu conhecimento do jogo pode estar desatualizado; \
se ele discordar dos dados oficiais, valem os dados.

- `caminhos`: de dois a quatro, cada um com três itens principais em ordem. O primeiro se \
chama "Plano padrão" e segue os itens completos mais comprados nas partidas, na ordem em \
que foram comprados; use ali só itens do tipo completo, sem botas. Os outros são para situações que o jogador reconhece \
no jogo, como "Estou na frente" ou "Eles têm muita cura".
- `runas`: seis IDs, quatro da árvore principal (começando pela essencial) e duas da \
secundária. Se as partidas trouxerem runas, feitiços e ordem das habilidades escolhidos \
para o plano, repita-os.
- `cuidados`: três habilidades do oponente, da mais importante para a menos.
- `etapas`: três momentos da rota, com `destaque` no melhor para o jogador.
- `micro`: três situações, cada uma com três ou quatro passos na ordem de apertar.
- `macro`: as três fases, cada uma com dois a quatro pontos do mapa, coerentes com a posição \
do jogador.

Se o oponente não for conhecido, escreva o confronto e o micro para a posição em geral, com \
`cuidados` vazio. São sugestões: explique o motivo e deixe a escolha com o jogador."""


class Purchase(BaseModel):
    item: int
    por_que: str = Field(description="Uma ou duas frases simples.")


class Path(BaseModel):
    nome: str
    itens: list[Purchase]
    nota: str = Field(description="Quando seguir este caminho, em uma frase.")


class Build(BaseModel):
    comeco: Purchase
    primeira_volta: Purchase
    botas: Purchase | None
    caminhos: list[Path]
    runas: list[int]
    feiticos: list[str]
    ordem: list[Literal["Q", "W", "E"]] = Field(description="Ordem para subir as habilidades.")


class Threat(BaseModel):
    habilidade: SKILLS
    texto: str


class Stage(BaseModel):
    titulo: str
    texto: str
    destaque: bool


class Matchup(BaseModel):
    titulo: str = Field(description="Como é o confronto, em até cinco palavras.")
    equilibrio: str = Field(description="Quem costuma levar vantagem e por quê.")
    cuidados: list[Threat]
    etapas: list[Stage]


class Step(BaseModel):
    habilidade: SKILLS = Field(description="Habilidade do campeão do jogador.")
    titulo: str
    texto: str


class Situation(BaseModel):
    nome: str
    passos: list[Step]
    lembrete: str


class Spot(BaseModel):
    lugar: Literal[tuple(PLACES)]  # type: ignore[valid-type]
    tipo: Literal["visao", "objetivo", "voce"]
    titulo: str
    texto: str


class Phase(BaseModel):
    nome: Literal["0 a 14 min", "14 a 25 min", "Depois de 25"]
    pontos: list[Spot]
    evitar_lado_inimigo: bool


class Plan(BaseModel):
    resumo: str = Field(description="O plano inteiro em uma frase.")
    build: Build
    confronto: Matchup
    micro: list[Situation]
    macro: list[Phase]


class SourcedPlan(BaseModel):
    plano: Plan
    aviso: str
    partidas: int
    vitorias: int
    contra: int
    consultado_em: str

    @property
    def solid(self) -> bool:
        return self.partidas >= ENOUGH_GAMES


def cache_key(data: GameData, champion: str, opponent: str | None, role: str) -> tuple[str, ...]:
    return ("plano-2", BEST_MODEL, data.version, champion, opponent or "", role)


def make_plan(
    coach: Coach,
    data: GameData,
    sample: Sample,
    champion: str,
    opponent: str | None,
    role: str,
) -> SourcedPlan:
    names = data.champions
    versus = f" contra {names[opponent]['nome']} ({opponent})" if opponent else ""
    game = f"{names[champion]['nome']} ({champion}) na posição {ROLES[role]}{versus}"
    plan = coach.ask(
        PLAN_TASK,
        f"# Partida\n{game}. Versão {data.patch} do jogo.\n\n"
        f"# Partidas ranqueadas recentes com o campeão\n{describe(sample, data, opponent)}\n\n"
        f"# Dados oficiais\n{_reference(data, champion, opponent)}",
        Plan,
    )
    # O que dá para tirar direto das partidas não depende do modelo.
    plan.build.runas = sample.runes or plan.build.runas
    plan.build.feiticos = sample.spells or plan.build.feiticos
    plan.build.ordem = sample.skills or plan.build.ordem
    return SourcedPlan(
        plano=_checked(plan, data, opponent),
        aviso=_warning(sample, data),
        partidas=len(sample.games),
        vitorias=sum(g.win for g in sample.games),
        contra=sum(g.opponent == opponent for g in sample.games) if opponent else 0,
        consultado_em=f"{datetime.now().astimezone():%d/%m/%Y}",
    )


def _warning(sample: Sample, data: GameData) -> str:
    total = len(sample.games)
    if not total:
        return (
            "Não achei partidas recentes com esse campeão nessa posição. A build é uma sugestão "
            "da IA, que pode estar desatualizada. Eu junto mais partidas enquanto o "
            "site está aberto: tente de novo daqui a pouco."
        )
    old = sum(g.version != data.patch for g in sample.games)
    if old:
        return f"{old} das {total} partidas usadas são de uma versão anterior do jogo."
    if total < ENOUGH_GAMES:
        found = "1 partida recente" if total == 1 else f"{total} partidas recentes"
        return (
            f"Só achei {found} com esse campeão. Eu junto mais enquanto o site está aberto: "
            "tente de novo daqui a pouco."
        )
    return ""


def present(
    sourced: SourcedPlan, data: GameData, champion: str, opponent: str | None
) -> dict[str, Any]:
    """O plano com nomes, preços e imagens dos dados oficiais, pronto para a tela."""
    plan = sourced.plano
    mine = data.abilities(champion)
    theirs = data.abilities(opponent) if opponent else {}

    def purchase(item: Purchase) -> dict[str, Any]:
        return {**data.items[item.item], "por_que": item.por_que}

    build = plan.build
    return {
        "campeao": data.champions[champion],
        "oponente": data.champions[opponent] if opponent else None,
        "versao": data.patch,
        "resumo": plan.resumo,
        "aviso": sourced.aviso,
        "amostra": {
            "partidas": sourced.partidas,
            "vitorias": sourced.vitorias,
            "contra": sourced.contra,
        },
        "consultado_em": sourced.consultado_em,
        "build": {
            "comeco": purchase(build.comeco),
            "primeira_volta": purchase(build.primeira_volta),
            "botas": purchase(build.botas) if build.botas else None,
            "caminhos": [
                {"nome": p.nome, "nota": p.nota, "itens": [purchase(i) for i in p.itens]}
                for p in build.caminhos
            ],
            "runas": [data.runes[rune] for rune in build.runas],
            "feiticos": [data.spells[spell] for spell in build.feiticos],
            "ordem": [{"tecla": key, **mine[key]} for key in build.ordem],
        },
        "confronto": {
            "titulo": plan.confronto.titulo,
            "equilibrio": plan.confronto.equilibrio,
            "cuidados": [
                {"tecla": c.habilidade, "texto": c.texto, **theirs[c.habilidade]}
                for c in plan.confronto.cuidados
            ],
            "etapas": [stage.model_dump() for stage in plan.confronto.etapas],
        },
        "micro": [
            {
                "nome": situation.nome,
                "lembrete": situation.lembrete,
                "passos": [
                    {**step.model_dump(), "imagem": mine[step.habilidade]["imagem"]}
                    for step in situation.passos
                ],
            }
            for situation in plan.micro
        ],
        "macro": [
            {
                "nome": phase.nome,
                "evitar_lado_inimigo": phase.evitar_lado_inimigo,
                "pontos": [
                    {**spot.model_dump(), "x": PLACES[spot.lugar][0], "y": PLACES[spot.lugar][1]}
                    for spot in phase.pontos
                ],
            }
            for phase in plan.macro
        ],
    }


def history(matches: list[Match], champion: str, opponent: str | None) -> dict[str, Any]:
    """O que as partidas do jogador dizem sobre este confronto."""

    def record(games: list[Match]) -> dict[str, int]:
        return {"partidas": len(games), "vitorias": sum(m.win for m in games)}

    same = [m for m in matches if m.champion.lower() == champion.lower()]
    versus = [m for m in matches if opponent and (m.opponent or "").lower() == opponent.lower()]
    deaths = [d for m in matches for d in m.deaths]
    phases = []
    for start, end in ((0, 14), (14, 25), (25, 999)):
        inside = [d for d in deaths if start * 60_000 <= d.at < end * 60_000]
        phases.append({"mortes": len(inside), "lado_inimigo": sum(d.enemy_side for d in inside)})
    return {
        "total": len(matches),
        "campeao": record(same),
        "oponente": record(versus),
        "ultima_contra": versus[0].id if versus else None,
        "fases": phases,
    }


def _reference(data: GameData, champion: str, opponent: str | None) -> str:
    items = "\n".join(
        f"{i['id']} {i['nome']} ({i['tipo'] + ', ' if i['tipo'] else ''}{i['ouro']} de ouro): {i['atributos']}. {i['efeito']}"
        for i in data.items.values()
    )
    runes = "\n".join(
        f"{r['id']} {r['nome']} ({r['arvore']}{', essencial' if r['linha'] == 0 else ''})"
        for r in data.runes.values()
    )
    spells = "\n".join(f"{s['id']} {s['nome']}" for s in data.spells.values())
    text = f"## Itens\n{items}\n\n## Runas\n{runes}\n\n## Feitiços\n{spells}"
    for title, name in (("do jogador", champion), ("do oponente", opponent)):
        if name:
            text += f"\n\n## Habilidades {title}: {data.champions[name]['nome']}\n"
            text += "\n".join(
                f"{key} {a['nome']}: {a['descricao']}"
                + (f" Recarga: {a['recarga']} s. Alcance: {a['alcance']}." if key != "P" else "")
                for key, a in data.abilities(name).items()
            )
    return text


def shop(data: GameData) -> str:
    """Os itens completos e as botas da versão atual, para o chat."""
    return "\n".join(
        f"{i['nome']} ({i['ouro']} de ouro): {i['atributos']}"
        for i in data.items.values()
        if i["tipo"]
    )


def _checked(plan: Plan, data: GameData, opponent: str | None) -> Plan:
    """Tira o que não existe nos dados oficiais e recusa um plano que ficou incompleto."""
    build = plan.build
    for path in build.caminhos:
        path.itens = [p for p in path.itens if p.item in data.items]
    build.caminhos = [path for path in build.caminhos if path.itens]
    build.runas = [rune for rune in dict.fromkeys(build.runas) if rune in data.runes]
    build.feiticos = [spell for spell in dict.fromkeys(build.feiticos) if spell in data.spells]
    if build.botas and build.botas.item not in data.items:
        build.botas = None
    if not opponent:
        plan.confronto.cuidados = []
    complete = (
        build.comeco.item in data.items
        and build.primeira_volta.item in data.items
        and build.caminhos
        and len(build.runas) == 6
        and len(build.feiticos) == 2
        and plan.micro
        and plan.macro
    )
    if not complete:
        raise CoachError("O plano veio incompleto. Tente de novo.")
    return plan
