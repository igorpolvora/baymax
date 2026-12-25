"""A parte do Baymax que usa o Gemini: análise, perfil e chat."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from typing import Any, Literal, TypeVar

import httpx2 as httpx
from google import genai
from google.genai import errors, types
from pydantic import BaseModel, Field, ValidationError

from .errors import CoachError, CredentialError
from .metrics import METRICS, Fact, Match, average, profile_facts

# Na cota gratuita cada modelo tem um limite diário próprio. O primeiro é melhor e tem
# poucos pedidos por dia; o segundo tem bem mais. Se um falhar, o outro responde.
BEST_MODEL = "gemini-3.8-flash"
LIGHT_MODEL = "gemini-3.5-flash-lite"
ANALYSIS_MODELS = (BEST_MODEL, LIGHT_MODEL)
CHAT_MODELS = (LIGHT_MODEL, BEST_MODEL)
TIMEOUT_MS = 180_000
# Limite atingido, modelo indisponível para a conta ou servidor sobrecarregado.
TRY_ANOTHER_MODEL = {404, 429, 500, 503, 504}
BLOCKED = {
    types.FinishReason.SAFETY,
    types.FinishReason.BLOCKLIST,
    types.FinishReason.PROHIBITED_CONTENT,
    types.FinishReason.RECITATION,
}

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
sem Markdown. Você não tem acesso à internet, e campeões, itens e runas mudam a cada \
atualização. Se houver uma lista de itens abaixo, ela é da versão atual: recomende só itens \
dela. Não cite taxas de vitória nem mudanças recentes do jogo que não estejam aqui, e avise \
quando não tiver certeza. Para uma build completa, sugira a tela Preparar do site, que usa \
partidas ranqueadas recentes."""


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
    def __init__(self, client: genai.Client | None = None):
        self._client = client or _client()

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

    def chat(self, matches: list[Match], items: str = "") -> Conversation:
        history = "\n\n".join(_match_text(match) for match in matches)
        system = (
            f"{PERSONA}\n\n{CHAT_TASK}\n\n"
            f"# Médias das últimas {len(matches)} partidas\n{_facts_text(profile_facts(matches))}"
            f"\n\n# Partidas, da mais nova para a mais antiga\n\n{history}"
        )
        if items:
            system += f"\n\n# Itens da versão atual\n{items}"
        return Conversation(self._client, system)

    def ask(self, task: str, content: str, output: type[Output]) -> Output:
        config = types.GenerateContentConfig(
            system_instruction=f"{PERSONA}\n\n{task}",
            response_mime_type="application/json",
            response_json_schema=output.model_json_schema(),
        )
        response = _first_that_works(
            ANALYSIS_MODELS,
            lambda model: self._client.models.generate_content(
                model=model, contents=content, config=config
            ),
        )
        _check_finished(response)
        try:
            return output.model_validate_json(response.text or "")
        except ValidationError as error:
            raise CoachError("O Gemini devolveu uma resposta incompleta. Tente de novo.") from error


class Conversation:
    def __init__(self, client: genai.Client, system: str):
        self._client = client
        self._config = types.GenerateContentConfig(system_instruction=system)
        self._messages: list[types.ContentDict] = []

    def ask(self, question: str) -> Iterator[str]:
        """Transmite a resposta aos pedaços."""
        # Só guarda o turno se ele terminar bem, para um erro não estragar a conversa.
        messages = [*self._messages, _message("user", question)]

        def start(model: str) -> tuple[Any, Iterator[Any]]:
            stream = self._client.models.generate_content_stream(
                model=model, contents=messages, config=self._config
            )
            # O pedido só é feito ao ler o primeiro pedaço.
            return next(stream, None), stream

        chunk, stream = _first_that_works(CHAT_MODELS, start)
        answer, last = "", chunk
        while chunk is not None:
            last = chunk
            if chunk.text:
                answer += chunk.text
                yield chunk.text
            try:
                chunk = next(stream, None)
            except (errors.APIError, httpx.HTTPError) as error:
                raise _friendly(error) from error
        _check_finished(last)
        if not answer:
            raise CoachError("O Gemini devolveu uma resposta vazia. Tente de novo.")
        self._messages = [*messages, _message("model", answer)]


def _client() -> genai.Client:
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise CredentialError(
            "Falta a chave do Gemini. Crie uma grátis em https://aistudio.google.com/apikey, "
            "defina GEMINI_API_KEY no arquivo .env e reinicie o Baymax."
        )
    return genai.Client(api_key=key, http_options=types.HttpOptions(timeout=TIMEOUT_MS))


Reply = TypeVar("Reply")


def _first_that_works(models: tuple[str, ...], call: Callable[[str], Reply]) -> Reply:
    failure: errors.APIError | None = None
    for model in models:
        try:
            return call(model)
        except errors.APIError as error:
            if error.code not in TRY_ANOTHER_MODEL:
                raise _friendly(error) from error
            # O limite diz mais ao jogador do que uma falha passageira do outro modelo.
            if failure is None or error.code == 429:
                failure = error
        except httpx.HTTPError as error:
            raise _friendly(error) from error
    raise _friendly(failure) from failure


def _check_finished(response: types.GenerateContentResponse | None) -> None:
    candidate = response.candidates[0] if response and response.candidates else None
    reason = candidate.finish_reason if candidate else None
    if reason == types.FinishReason.STOP:
        return
    if response and response.prompt_feedback or reason in BLOCKED:
        raise CoachError("O Gemini não pôde responder a isso. Tente perguntar de outro jeito.")
    raise CoachError("A resposta do Gemini foi interrompida. Tente de novo.")


def _message(role: str, text: str) -> types.ContentDict:
    return {"role": role, "parts": [{"text": text}]}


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


def _friendly(error: Exception | None) -> CoachError:
    if isinstance(error, httpx.HTTPError):
        return CoachError("Não consegui falar com a API do Gemini. Confira sua conexão.")
    if not isinstance(error, errors.APIError):
        return CoachError(f"Falha ao falar com o Gemini: {error}")
    # Uma chave errada volta como 400, igual a um pedido malformado.
    if error.code in (401, 403) or "API key" in (error.message or ""):
        return CredentialError(
            "O Google recusou a chave do Gemini. Confira GEMINI_API_KEY no arquivo .env e "
            "reinicie o Baymax."
        )
    if error.code == 429:
        return CoachError(
            "A cota gratuita do Gemini acabou por enquanto. Espere um minuto e tente de novo; "
            "se continuar, o limite do dia acabou e volta amanhã."
        )
    return CoachError(f"A API do Gemini respondeu com erro {error.code}: {error.message}")
