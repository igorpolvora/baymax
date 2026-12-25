import json

import anthropic
import httpx2 as httpx
import pytest

from baymax import cli
from baymax.coach import Coach
from baymax.errors import CoachError
from baymax.sample import SampleClient

MATCHES = SampleClient().recent_matches("", 3)


class FakeClaude:
    """Responde no formato da Messages API e guarda os pedidos recebidos."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []

    def __call__(self, request):
        body = json.loads(request.content)
        self.requests.append(body)
        reply = self.replies.pop(0)
        if isinstance(reply, httpx.Response):
            return reply
        text, stop_reason = reply
        message = {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": body["model"],
            "content": [{"type": "text", "text": text}],
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
        if not body.get("stream"):
            return httpx.Response(200, json=message)
        events = [
            {"type": "message_start", "message": {**message, "content": [], "stop_reason": None}},
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            },
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": text},
            },
            {"type": "content_block_stop", "index": 0},
            {
                "type": "message_delta",
                "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                "usage": {"output_tokens": 1},
            },
            {"type": "message_stop"},
        ]
        sse = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
        return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})


def coach(fake):
    http = anthropic.DefaultHttpxClient(transport=httpx.MockTransport(fake))
    return Coach(anthropic.Anthropic(api_key="teste", http_client=http, max_retries=0))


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
    fake = FakeClaude((json.dumps(REVIEW), "end_turn"))
    review = coach(fake).review(MATCHES[0])
    assert [(p.titulo, p.evidencias) for p in review.acertos] == [("Real", ["kda"])]
    [request] = fake.requests
    assert "[kda]" in request["messages"][0]["content"]
    assert request["output_config"]["effort"] == "medium"
    assert request["output_config"]["format"]["type"] == "json_schema"


def test_review_that_did_not_finish_is_an_error():
    fake = FakeClaude(
        (json.dumps(REVIEW), "schema_enforcement_failed"), ('{"resumo"', "max_tokens")
    )
    for _ in range(2):
        with pytest.raises(CoachError):
            coach(fake).review(MATCHES[0])


def test_profile_goals_only_use_measurable_metrics():
    fake = FakeClaude((json.dumps(PROFILE), "end_turn"))
    assert coach(fake).profile(MATCHES).metas[0].metrica == "cs_por_minuto"
    assert "cs_por_minuto" in json.dumps(fake.requests[0]["output_config"]["format"])


def test_chat_keeps_the_conversation_and_resumes_pauses():
    fake = FakeClaude(("Pesquisando. ", "pause_turn"), ("Pronto.", "end_turn"), ("Ok.", "end_turn"))
    chat = coach(fake).chat(MATCHES)
    printed = []
    printed += chat.ask("Como jogo contra Syndra?")
    printed += chat.ask("E no late?")
    assert "".join(printed) == "Pesquisando. Pronto.Ok."
    roles = [m["role"] for m in fake.requests[2]["messages"]]
    assert roles == ["user", "assistant", "assistant", "user"]
    assert MATCHES[2].title in fake.requests[0]["system"]


def test_chat_forgets_a_turn_that_failed():
    error = {"type": "error", "error": {"type": "rate_limit_error", "message": "x"}}
    fake = FakeClaude(httpx.Response(429, json=error), ("Oi.", "end_turn"))
    chat = coach(fake).chat(MATCHES)
    with pytest.raises(CoachError, match="Limite de uso"):
        list(chat.ask("primeira"))
    list(chat.ask("segunda"))
    assert [m["content"] for m in fake.requests[1]["messages"]] == ["segunda"]


def test_commands_end_to_end(monkeypatch, capsys):
    fake = FakeClaude(
        (json.dumps(REVIEW), "end_turn"), (json.dumps(PROFILE), "end_turn"), ("Oi!", "end_turn")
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
