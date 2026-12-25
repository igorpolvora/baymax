"""A parte do Baymax que usa o Claude: análise, perfil e chat."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, Literal, TypeVar

import anthropic
from pydantic import BaseModel, Field, ValidationError

from .errors import CoachError, CredentialError
from .metrics import METRICS, Fact, Match, average, profile_facts

MODEL = "claude-opus-5-6"
# Se um filtro de segurança recusar o pedido por engano, a API tenta outro modelo.
FALLBACK: dict[str, Any] = {
    "betas": ["server-side-fallback-2026-07-01"],
    "fallbacks": "default",
}
MAX_PAUSES = 5

PERSONA = """\
Você é o Baymax, coach de League of Legends. Fale em português do Brasil, com o \
vocabulário que jogadores brasileiros usam. Seu tom é acolhedor e leve, bom para a \
família toda: sem bronca, sem palavrão e sem ironia. Use frases curtas e explique em \
poucas palavras os termos que um iniciante não conhece.

Você recebe fatos medidos nas partidas do jogador, cada um com um ID. Baseie o que \
disser sobre o jogador nesses fatos. Eles não mostram tudo: você não viu o replay, \
então não afirme como fato por que uma morte aconteceu ou o que o jogador pensou; \
apresente como hipótese para ele conferir. Leve em conta a posição, já que um suporte \
não farma e um caçador não tem rota. Uma derrota pode ter partida boa, e uma vitória \
pode ter erro importante. Não dê nota, elo nem estimativa de MMR ao jogador."""

REVIEW_TASK = """\
Faça a análise pós-jogo desta partida. Escolha só o que mais pesou no resultado: de um \
a três acertos e de um a três erros, do mais para o menos importante. Em cada ponto, \
cite em `evidencias` os IDs dos fatos que o sustentam. Os fatos citados aparecem ao lado \
do texto, então explique o que eles significam em vez de repetir os números."""

PROFILE_TASK = """\
Monte o perfil deste jogador. Aponte de dois a quatro padrões que aparecem ao longo das \
partidas, citando em `evidencias` os IDs dos fatos que os sustentam. Depois defina de uma \
a três metas de treino, cada uma sobre uma métrica diferente, com um alvo alcançável nas \
próximas dez partidas a partir da média atual. Com poucas partidas, um campeão ou uma \
diferença entre vitórias e derrotas pode ser acaso: diga isso quando for o caso."""

CHAT_TASK = """\
Converse com o jogador e tire dúvidas de matchup, build, macro e treino, usando o \
histórico abaixo quando ajudar. Responda em um ou dois parágrafos curtos, em texto corrido, \
sem Markdown. Campeões, itens e runas mudam a cada patch: pesquise na web antes de recomendar \
build ou matchup que dependa do patch atual, e diga de qual patch é a informação. A versão que \
aparece nas partidas é a numeração interna da API, que pode diferir do nome público do \
patch. Se não conseguir confirmar algo, avise."""


class Point(BaseModel):
    titulo: str
    explicacao: str = Field(description="Uma a três frases.")
    evidencias: list[str] = Field(description="IDs dos fatos que sustentam o ponto.")


class Mistake(Point):
    como_corrigir: str = Field(description="Uma ação concreta para as próximas partidas.")


class Review(BaseModel):
    titulo: str = Field(description="O que marcou a partida, em até oito palavras.")
    resumo: str = Field(description="O que decidiu a partida, em até duas frases.")
    acertos: list[Point]
    erros: list[Mistake]
    foco: str = Field(description="A única coisa para focar na próxima partida.")


class Goal(BaseModel):
    metrica: Literal[tuple(METRICS)]  # type: ignore[valid-type]
    alvo: float
    como_treinar: str


class Profile(BaseModel):
    resumo: str
    padroes: list[Point]
    metas: list[Goal]


Output = TypeVar("Output", bound=BaseModel)


class Coach:
    def __init__(self, client: anthropic.Anthropic | None = None):
        self._client = client or anthropic.Anthropic()

    def review(self, match: Match) -> Review:
        review = self.ask(REVIEW_TASK, _match_text(match), Review)
        known = {fact.id for fact in match.facts}
        review.acertos = _grounded(review.acertos, known)
        review.erros = _grounded(review.erros, known)
        return review

    def profile(self, matches: list[Match]) -> Profile:
        facts = profile_facts(matches)
        content = f"{_facts_text(facts)}\n\nPartidas, da mais nova para a mais antiga:\n"
        content += "\n".join(f"- {m.title}" for m in matches)
        profile = self.ask(PROFILE_TASK, content, Profile)
        profile.padroes = _grounded(profile.padroes, {fact.id for fact in facts})
        profile.metas = [g for g in profile.metas if average(matches, g.metrica) is not None]
        return profile

    def chat(self, matches: list[Match]) -> Conversation:
        history = "\n\n".join(_match_text(match) for match in matches)
        return self.conversation(
            f"{PERSONA}\n\n{CHAT_TASK}\n\n"
            f"# Médias das últimas {len(matches)} partidas\n{_facts_text(profile_facts(matches))}"
            f"\n\n# Partidas, da mais nova para a mais antiga\n\n{history}"
        )

    def conversation(self, system: str) -> Conversation:
        return Conversation(self._client, system)

    def ask(self, task: str, content: str, output: type[Output]) -> Output:
        try:
            response = self._client.beta.messages.parse(
                model=MODEL,
                max_tokens=16_000,
                system=f"{PERSONA}\n\n{task}",
                messages=[{"role": "user", "content": content}],
                output_format=output,
                output_config={"effort": "medium"},
                **FALLBACK,
            )
        except ValidationError as error:
            raise CoachError("O Claude devolveu uma resposta incompleta. Tente de novo.") from error
        except (anthropic.AnthropicError, TypeError) as error:
            raise _friendly(error) from error
        if response.stop_reason != "end_turn" or response.parsed_output is None:
            raise CoachError(
                f"O Claude não concluiu a resposta ({response.stop_reason}). Tente de novo."
            )
        return response.parsed_output


class Conversation:
    """Uma conversa com busca na web."""

    def __init__(self, client: anthropic.Anthropic, system: str):
        self._client = client
        self._system = system
        self._messages: list[dict[str, Any]] = []
        self._container: str | None = None
        self.sources: dict[str, str] = {}

    def ask(self, question: str) -> Iterator[str]:
        """Transmite a resposta. Ao terminar, `sources` tem as fontes dela (URL e título)."""
        # Só guarda o turno se ele terminar bem, para um erro não estragar a conversa.
        messages = [*self._messages, {"role": "user", "content": question}]
        self.sources = {}
        for _ in range(MAX_PAUSES):
            response = yield from self._stream(messages)
            messages.append({"role": "assistant", "content": response.content})
            if response.container:
                self._container = response.container.id
            for block in response.content:
                for citation in getattr(block, "citations", None) or []:
                    if url := getattr(citation, "url", None):
                        self.sources[url] = citation.title or url
            if response.stop_reason != "pause_turn":
                break
        if response.stop_reason == "refusal":
            raise CoachError("O Claude não pôde responder a isso. Tente perguntar de outro jeito.")
        if response.stop_reason != "end_turn":
            raise CoachError(
                f"A resposta foi interrompida ({response.stop_reason}). Tente de novo."
            )
        self._messages = messages

    def _stream(self, messages: list[dict[str, Any]]) -> Iterator[str]:
        extra = {"container": self._container} if self._container else {}
        try:
            with self._client.beta.messages.stream(
                model=MODEL,
                max_tokens=64_000,
                system=self._system,
                messages=messages,
                tools=[{"type": "web_search_20260318", "name": "web_search", "max_uses": 5}],
                output_config={"effort": "medium"},
                cache_control={"type": "ephemeral"},
                **FALLBACK,
                **extra,
            ) as stream:
                yield from stream.text_stream
                return stream.get_final_message()
        except (anthropic.AnthropicError, TypeError) as error:
            raise _friendly(error) from error


def _facts_text(facts: list[Fact]) -> str:
    return "\n".join(f"[{fact.id}] {fact.text}" for fact in facts)


def _match_text(match: Match) -> str:
    return (
        f"{match.title}\nData: {match.played_at:%d/%m/%Y}. Versão {match.version}.\n"
        f"{_facts_text(match.facts)}"
    )


PointType = TypeVar("PointType", bound=Point)


def _grounded(points: list[PointType], known: set[str]) -> list[PointType]:
    """Tira evidências que não existem e os pontos que ficarem sem nenhuma."""
    for point in points:
        point.evidencias = [e for e in dict.fromkeys(point.evidencias) if e in known]
    return [point for point in points if point.evidencias]


def _friendly(error: Exception) -> CoachError:
    if isinstance(error, (anthropic.AuthenticationError, TypeError)):
        # O SDK levanta TypeError quando não encontra credencial nenhuma.
        if isinstance(error, TypeError) and "authentication" not in str(error):
            raise error
        return CredentialError(
            "Falta uma credencial válida do Claude. Rode `ant auth login` ou defina "
            "ANTHROPIC_API_KEY no .env."
        )
    if isinstance(error, anthropic.RateLimitError):
        return CoachError("Limite de uso do Claude atingido. Espere um pouco e tente de novo.")
    if isinstance(error, anthropic.APIStatusError):
        return CoachError(
            f"A API do Claude respondeu com erro {error.status_code}: {error.message}"
        )
    if isinstance(error, anthropic.APIConnectionError):
        return CoachError("Não consegui falar com a API do Claude. Confira sua conexão.")
    return CoachError(f"Falha ao falar com o Claude: {error}")
