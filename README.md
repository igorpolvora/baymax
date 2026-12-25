# Baymax

Coach de League of Legends, em site e no terminal. Ele lê suas partidas pela API da Riot, calcula as
métricas e usa o Gemini, na cota gratuita, para explicar o que elas mostram.

| Comando | O que faz |
| --- | --- |
| `baymax site` | Abre o site: conversa, preparação da próxima partida, análise e progresso |
| `baymax analisar "Nome#BR1"` | Análise pós-jogo: acertos, erros, como corrigir e o foco da próxima partida |
| `baymax perfil "Nome#BR1"` | Padrões das últimas partidas e metas de treino |
| `baymax chat "Nome#BR1"` | Conversa sobre matchup, build e macro, com seu histórico |

## Instalação

Precisa de Python 3.11 ou mais novo e do [uv](https://docs.astral.sh/uv/).

```
git clone https://github.com/igorpolvora/baymax
cd baymax
uv sync
```

Para ver o site e as métricas com partidas fictícias, sem nenhuma chave (o que depende do
Gemini fica indisponível):

```
uv run baymax site --exemplo
uv run baymax analisar --exemplo --sem-ia
uv run baymax perfil --exemplo --sem-ia
```

## Chaves

1. **Riot:** gere uma em <https://developer.riotgames.com/>. A chave de desenvolvimento vence
   em 24 horas. Copie `.env.example` para `.env` e preencha `RIOT_API_KEY`.
2. **Gemini:** crie uma grátis em <https://aistudio.google.com/apikey> e preencha
   `GEMINI_API_KEY` no `.env`. O Google exige 18 anos ou mais.

`--exemplo` sem `--sem-ia` testa o Gemini sem precisar da chave da Riot.

O Baymax usa o Gemini 3.8 Flash nas análises e nos planos e o 3.5 Flash-Lite no chat. Se a cota de
um acaba, o outro responde. O Google não publica os limites gratuitos; saiba como ver os seus em
<https://aistudio.google.com/docs/rate-limits>. Análises e planos ficam guardados e não gastam a cota de
novo.

## Site

```
uv run baymax site
```

Abra <http://localhost:8000> e informe seu Riot ID. Para usar no celular, na mesma rede Wi-Fi,
rode `uv run baymax site --rede` e abra `http://IP-DO-COMPUTADOR:8000`. Com `--rede`, qualquer
pessoa na mesma rede consegue usar o site com as suas chaves. O site não tem login, então não o
publique na internet assim.

Em "Preparar", escolha seu campeão, o oponente e a posição. As builds vêm de partidas ranqueadas
recentes: o Baymax começa pelas suas e segue por quem jogou com você, então a amostra fica perto do
seu nível. Enquanto o site está aberto, ele junta até 1.500 partidas por versão do jogo, a cerca de
20 por minuto. Com um campeão pouco jogado, a primeira busca pode achar poucas partidas, e a tela
avisa. O plano é refeito quando sai uma versão nova. As dicas são escritas por uma IA e podem errar.

## Opções

- `--porta 8080`: muda a porta do site (padrão: 8000).
- `--partida BR1_123`: analisa uma partida específica em vez da última.
- `--partidas 15`: quantas partidas o perfil e o chat leem, de 1 a 20 (padrão: 10).
- `--regiao europe`: `americas` (padrão, inclui o Brasil), `europe`, `asia` ou `sea`.
- `--sem-ia`: mostra só as métricas, em `analisar` e `perfil`.

## Como funciona

- `riot.py` baixa partidas e timelines e guarda uma cópia em `~/.cache/baymax`.
- `metrics.py` calcula os fatos, sem IA. Entram só partidas de Summoner's Rift contra outros
  jogadores, sem remake.
- `coach.py` envia os fatos ao Gemini. Na análise e no perfil, cada ponto precisa citar fatos
  que existem; o que não tiver base é descartado, e os números exibidos como evidência vêm do
  cálculo, não do modelo. No chat não há essa checagem.
- `gamedata.py` lê campeões, itens, runas e imagens do Data Dragon, da Riot, e confere de hora em
  hora se saiu uma versão nova.
- `builds.py` junta partidas ranqueadas e vê o que os jogadores compraram com cada campeão.
- `prep.py` monta o plano da partida e descarta o que não existe na versão atual.
- `web.py` e `site/` são o servidor e as telas.
- `sample.py` inventa as partidas do modo `--exemplo`.

O Gemini recebe campeões, métricas e datas das partidas e o que você escreve no chat, sem o Riot ID
de ninguém. Na cota gratuita, o Google
[pode usar essas conversas para melhorar os produtos dele](https://aistudio.google.com/docs/terms),
e revisores humanos podem lê-las. Não escreva nada pessoal no chat. Os mesmos termos não permitem
oferecer a menores de 18 anos um aplicativo que use essa API.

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
