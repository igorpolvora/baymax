# Baymax

Coach de League of Legends no terminal. Ele lê suas partidas pela API da Riot, calcula as
métricas e usa o Claude para explicar o que elas mostram.

| Comando | O que faz |
| --- | --- |
| `baymax analisar "Nome#BR1"` | Análise pós-jogo: acertos, erros, como corrigir e o foco da próxima partida |
| `baymax perfil "Nome#BR1"` | Padrões das últimas partidas e metas de treino |
| `baymax chat "Nome#BR1"` | Conversa sobre matchup, build e macro, com seu histórico e busca na web |

## Instalação

Precisa de Python 3.11 ou mais novo e do [uv](https://docs.astral.sh/uv/).

```
git clone https://github.com/igorpolvora/baymax
cd baymax
uv sync
```

Para ver as métricas com partidas fictícias, sem nenhuma chave:

```
uv run baymax analisar --exemplo --sem-ia
uv run baymax perfil --exemplo --sem-ia
```

## Chaves

1. **Riot:** gere uma em <https://developer.riotgames.com/>. A chave de desenvolvimento vence
   em 24 horas. Copie `.env.example` para `.env` e preencha `RIOT_API_KEY`.
2. **Claude:** rode `ant auth login` ([como instalar o `ant`](https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart))
   ou defina `ANTHROPIC_API_KEY` no `.env`. O uso é cobrado na sua conta da API.

`--exemplo` sem `--sem-ia` testa o Claude sem precisar da chave da Riot.

## Opções

- `--partida BR1_123`: analisa uma partida específica em vez da última.
- `--partidas 15`: quantas partidas o perfil e o chat leem, de 1 a 20 (padrão: 10).
- `--regiao europe`: `americas` (padrão, inclui o Brasil), `europe`, `asia` ou `sea`.
- `--sem-ia`: mostra só as métricas, em `analisar` e `perfil`.

## Como funciona

- `riot.py` baixa partidas e timelines e guarda uma cópia em `~/.cache/baymax`.
- `metrics.py` calcula os fatos, sem IA. Entram só partidas de Summoner's Rift contra outros
  jogadores, sem remake.
- `coach.py` envia os fatos ao Claude. Na análise e no perfil, cada ponto precisa citar fatos
  que existem; o que não tiver base é descartado, e os números exibidos como evidência vêm do
  cálculo, não do modelo. No chat não há essa checagem.
- `sample.py` inventa as partidas do modo `--exemplo`.

O Claude recebe campeões, métricas e datas das partidas, sem o Riot ID de ninguém. O modelo
usado, Claude Opus 5.6, exige retenção de dados por 30 dias na Anthropic.

O Baymax não dá nota nem estima MMR, porque a
[política da Riot](https://support-developer.riotgames.com/hc/en-us/articles/22698698001939-League-of-Legends)
proíbe alternativas ao ranking oficial.

## Testes

```
uv run pytest
```

---

Baymax não é endossado pela Riot Games e não reflete as opiniões da Riot Games nem de ninguém
envolvido oficialmente na produção ou gestão das propriedades da Riot Games.
