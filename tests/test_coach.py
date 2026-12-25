import json

import httpx2 as httpx
import pytest
from google import genai
from google.genai import types

from baymax import cli
from baymax.coach import BEST_MODEL, LIGHT_MODEL, Coach, Profile, Review
from baymax.errors import CoachError, CredentialError
from baymax.prep import Plan
from baymax.sample import SampleClient

MATCHES = SampleClient().recent_matches("", 3)


class FakeGemini:
    """Responde no formato da API do Gemini e guarda os pedidos recebidos."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []
        self.models = []

    def __call__(self, request):
        model, _, method = request.url.path.rpartition("/")[2].partition(":")
        self.models.append(model)
        self.requests.append(json.loads(request.content))
        reply = self.replies.pop(0)
        if isinstance(reply, httpx.Response):
            return reply
        text, reason = reply

        def chunk(part, finish=None):
            candidate = {"content": {"role": "model", "parts": [{"text": part}]}}
            return {"candidates": [{**candidate, **({"finishReason": finish} if finish else {})}]}

        if method == "generateContent":
            return httpx.Response(200, json=chunk(text, reason))
        half = len(text) // 2
        chunks = [chunk(text[:half]), chunk(text[half:], reason)]
        sse = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks)
        return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})


def failure(code, message="x"):
    error = {"code": code, "message": message, "status": "ERRO"}
    return httpx.Response(code, json={"error": error})


def coach(fake):
    http = httpx.Client(transport=httpx.MockTransport(fake))
    options = types.HttpOptions(httpx_client=http)
    return Coach(genai.Client(api_key="teste", http_options=options))


def point(title, *evidence, **extra):
    return {"titulo": title, "explicacao": "Texto.", "evidencias": list(evidence), **extra}


REVIEW = {
    "titulo": "Título.",
    "resumo": "Resumo.",
    "acertos": [point("Real", "kda", "inventado"), point("Sem base", "inventado")],
    "erros": [point("Farm", "farm", como_corrigir="Treine.")],
    "foco": "Farm.",
}
PROFILE = {
    "resumo": "Resumo.",
    "padroes": [point("Mortes", "mortes")],
    "metas": [{"metrica": "cs_por_minuto", "alvo": 7.5, "como_treinar": "Treine."}],
}


def test_review_drops_evidence_that_does_not_exist():
    fake = FakeGemini((json.dumps(REVIEW), "STOP"))
    review = coach(fake).review(MATCHES[0])
    assert [(p.titulo, p.evidencias) for p in review.acertos] == [("Real", ["kda"])]
    [request] = fake.requests
    assert "[kda]" in request["contents"][0]["parts"][0]["text"]
    assert "Baymax" in request["systemInstruction"]["parts"][0]["text"]
    assert request["generationConfig"]["responseMimeType"] == "application/json"
    assert "acertos" in request["generationConfig"]["responseJsonSchema"]["properties"]


@pytest.mark.parametrize("model", [Review, Profile, Plan])
def test_schemas_only_use_what_gemini_accepts(model):
    """O Gemini não aceita outros campos ao lado de `$ref`."""

    def check(node):
        if isinstance(node, dict):
            assert "$ref" not in node or len(node) == 1
            assert not node.keys() & {"const", "pattern", "exclusiveMinimum"}
        for child in node.values() if isinstance(node, dict) else node:
            if isinstance(child, (dict, list)):
                check(child)

    check(model.model_json_schema())


def test_review_that_did_not_finish_is_an_error():
    fake = FakeGemini(
        (json.dumps(REVIEW), "MAX_TOKENS"), ('{"resumo"', "STOP"), ("", "SAFETY")
    )
    for _ in range(3):
        with pytest.raises(CoachError):
            coach(fake).review(MATCHES[0])


def test_profile_goals_only_use_measurable_metrics():
    fake = FakeGemini((json.dumps(PROFILE), "STOP"))
    assert coach(fake).profile(MATCHES).metas[0].metrica == "cs_por_minuto"
    assert "cs_por_minuto" in json.dumps(fake.requests[0]["generationConfig"])


def test_another_model_answers_when_the_quota_is_over():
    fake = FakeGemini(failure(429), (json.dumps(REVIEW), "STOP"), failure(503), ("Oi.", "STOP"))
    assert coach(fake).review(MATCHES[0]).foco == "Farm."
    assert "".join(coach(fake).chat(MATCHES).ask("olá")) == "Oi."
    assert fake.models == [BEST_MODEL, LIGHT_MODEL, LIGHT_MODEL, BEST_MODEL]


def test_quota_message_wins_over_a_passing_failure():
    fake = FakeGemini(failure(429), failure(503))
    with pytest.raises(CoachError, match="cota gratuita"):
        coach(fake).review(MATCHES[0])


def test_bad_or_missing_key_is_explained(monkeypatch):
    fake = FakeGemini(failure(400, "API key not valid. Please pass a valid API key."))
    with pytest.raises(CredentialError, match="GEMINI_API_KEY"):
        coach(fake).review(MATCHES[0])
    assert len(fake.requests) == 1
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(CredentialError, match="aistudio.google.com"):
        Coach()


def test_chat_keeps_the_conversation():
    fake = FakeGemini(("Respeite o combo.", "STOP"), ("Ok.", "STOP"))
    chat = coach(fake).chat(MATCHES, "Tocha (1 de ouro)")
    assert "".join(chat.ask("Como jogo contra Syndra?")) == "Respeite o combo."
    assert "".join(chat.ask("E no late?")) == "Ok."
    contents = fake.requests[1]["contents"]
    assert [m["role"] for m in contents] == ["user", "model", "user"]
    assert contents[1]["parts"][0]["text"] == "Respeite o combo."
    system = fake.requests[0]["systemInstruction"]["parts"][0]["text"]
    assert MATCHES[2].title in system
    assert "Tocha" in system


def test_chat_forgets_a_turn_that_failed():
    fake = FakeGemini(failure(429), failure(429), ("Oi.", "STOP"))
    chat = coach(fake).chat(MATCHES)
    with pytest.raises(CoachError, match="cota gratuita"):
        list(chat.ask("primeira"))
    list(chat.ask("segunda"))
    assert [m["parts"][0]["text"] for m in fake.requests[2]["contents"]] == ["segunda"]


def test_commands_end_to_end(monkeypatch, capsys):
    fake = FakeGemini(
        (json.dumps(REVIEW), "STOP"), (json.dumps(PROFILE), "STOP"), ("Oi!", "STOP")
    )
    monkeypatch.setattr(cli, "Coach", lambda: coach(fake))
    answers = iter(["olá", "sair"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    for command in ("analisar", "perfil", "chat"):
        assert cli.main([command, "--exemplo"]) == 0
    output = capsys.readouterr().out
    assert "Como corrigir: Treine." in output
    assert "Abater 7,5 tropas por minuto (sua média é " in output
    assert "Baymax: Oi!" in output


def test_player_is_required(capsys):
    assert cli.main(["analisar"]) == 1
    assert "--exemplo" in capsys.readouterr().err
