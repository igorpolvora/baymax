// Telas do Baymax. O estado fica em `S`; cada mudança redesenha a tela atual.

const ROUTINGS = [
  ["americas", "Brasil e Américas"], ["europe", "Europa, Turquia e Rússia"],
  ["asia", "Coreia e Japão"], ["sea", "Oceania e Sudeste Asiático"],
];
const NAV = [["conversa", "Conversa"], ["preparar", "Preparar"], ["partida", "Partida"], ["progresso", "Progresso"]];
const PHASES = [["Até 14 min", 0, 14], ["14 a 25 min", 14, 25], ["Depois de 25", 25, 1e9]];
const BARS = {
  mortes: { nome: "Mortes", fim: "mortes", dica: "Quanto menor a barra, melhor." },
  visao_por_minuto: { nome: "Visão", fim: "de visão por minuto", dica: "O placar de visão sobe quando você revela o mapa com sentinelas." },
  cs_por_minuto: { nome: "Tropas", fim: "tropas abatidas por minuto", dica: "Abater tropas dá ouro. É o que os jogadores chamam de farm." },
};

const S = {
  game: null, player: null, account: load("conta"), focus: load("foco"),
  login: load("conta") ?? { jogador: "", regiao: "americas" },
  busy: {}, error: {}, profile: null,
  match: null, moment: 0,
  bar: "mortes", barIndex: null,
  log: [], draft: "", mood: "oi", chatId: crypto.randomUUID?.() ?? String(Math.random()).slice(2) + Date.now(),
  prep: { campeao: "", oponente: "", posicao: "MIDDLE" }, plan: null,
  tab: "build", path: 0, buy: 3, situation: 0, phase: 0,
};

/* ---------- utilitários ---------- */

function load(key) {
  try { return JSON.parse(localStorage.getItem("baymax." + key)); } catch { return null; }
}
function save(key, value) {
  try { localStorage.setItem("baymax." + key, JSON.stringify(value)); } catch { /* modo privado */ }
}

class Html { constructor(text) { this.text = text; } }
function show(value) {
  if (value === null || value === undefined || value === false) return "";
  if (Array.isArray(value)) return value.map(show).join("");
  if (value instanceof Html) return value.text;
  return String(value).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
}
// Todo valor interpolado é escapado, a não ser que também venha de `h`.
function h(parts, ...values) {
  return new Html(parts.reduce((text, part, i) => text + show(values[i - 1]) + part));
}

const num = (value, digits = 0) =>
  value.toLocaleString("pt-BR", { minimumFractionDigits: digits, maximumFractionDigits: digits });
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
const clock = (ms) => `${Math.floor(ms / 60000)}:${String(Math.floor(ms / 1000) % 60).padStart(2, "0")}`;
const safeUrl = (url) => (/^https?:\/\//.test(url) ? url : "#");
// Mortes e sentinelas são contagens: em uma partida, "5" lê melhor que "5,0".
const metric = (key, value) =>
  num(value, Number.isInteger(value) && !key.includes("minuto") ? 0 : S.game.metricas[key].casas) + S.game.metricas[key].sufixo;

async function post(path, body = {}) {
  let response;
  try {
    response = await fetch(path, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...S.account, ...body }),
    });
  } catch { throw new Error("Não consegui falar com o servidor do Baymax. Ele ainda está rodando?"); }
  if (response.ok) return response;
  const detail = await response.json().catch(() => ({}));
  throw new Error(detail.erro ?? "Algo deu errado. Tente de novo.");
}

// Executa uma tarefa por vez para cada nome e guarda o erro para a tela mostrar.
async function run(name, task) {
  if (S.busy[name]) return;
  S.busy[name] = true;
  S.error[name] = null;
  draw();
  try { await task(); } catch (error) { S.error[name] = error.message; }
  S.busy[name] = false;
  draw();
}

/* ---------- peças ---------- */

const bot = (mood = "oi") => h`<div class="bob"><img class="bot ${mood}" src="baymax.webp" alt=""></div>`;
const champ = (c, size, enemy) =>
  c && h`<img class="champ ${enemy ? "enemy" : ""}" src="${c.imagem}" alt="${c.nome}" width="${size}" height="${size}">`;
const duo = (mine, enemy, size) =>
  h`<div class="row duo">${champ(mine, size)}${enemy && h`<span>contra</span>`}${champ(enemy, size, true)}</div>`;
const icon = (x, size, kind = "") =>
  h`<img class="icon ${kind}" src="${x.imagem}" alt="" width="${size}" height="${size}">`;
const mark = (good) => h`<i class="dotmark ${good ? "good" : ""}" aria-hidden="true"></i>`;
const typing = (label) => h`<div class="typing" role="status" aria-label="${label}"><i></i><i></i><i></i></div>`;
const failure = (name) => S.error[name] && h`<p class="note" role="alert">${S.error[name]}</p>`;
const pill = (action, value, on, text) =>
  h`<button class="pill" data-do="${action}" data-value="${value}" aria-pressed="${on}">${text}</button>`;

function map(pins, label, zone) {
  return h`<div class="map" role="img" aria-label="${label}"><img src="${S.game.mapa}" alt="">
    ${zone && h`<svg aria-hidden="true" viewBox="0 0 100 100"><path d="M8 8 L20 4 L94 4 L96 80 L90 90 Z" fill="#E4572E" fill-opacity=".34" stroke="#FFB59E" stroke-width=".7" stroke-dasharray="2 1.6"/></svg>`}
    ${pins.map((p) => h`<span class="pin ${p.tipo} ${p.n ? "" : "solo"}" style="left:${p.x}%;top:${p.y}%">${p.n}</span>`)}</div>`;
}
const baseNote = (blue) => (blue ? "Sua base fica embaixo, à esquerda." : "Sua base fica em cima, à direita.");

function matchTitle(m) {
  const versus = m.oponente ? ` contra ${m.oponente.nome}` : "";
  const [k, d, a] = m.kda;
  return `${m.vitoria ? "Vitória" : "Derrota"} em ${num(m.minutos)} min, de ${m.campeao.nome}${versus} (${m.posicao}), com ${plural(k, "abate", "abates")}, ${plural(d, "morte", "mortes")} e ${plural(a, "assistência", "assistências")}.`;
}

/* ---------- telas ---------- */

function hello() {
  const account = S.login;
  const items = [
    ["Eu olho a partida inteira", "E mostro o que arrumar e o que repetir."],
    ["Eu acompanho o seu progresso", "Suas últimas 20 partidas viram metas de treino."],
    ["Eu preparo você para a próxima", "Build, confronto, micro e macro antes de começar."],
  ];
  return h`<main class="hello">
    <div class="stage">${bot()}</div>
    <div class="text stack">
      <div class="stack" style="gap:10px"><h1>Oi, eu sou o Baymax</h1>
        <p style="font-size:20px">Seu coach de League of Legends. Eu olho a partida com você e mostro o que treinar para a próxima ficar mais fácil.</p></div>
      <ul class="stack" style="gap:16px">${items.map(([a, b]) => h`<li>${mark(true)}<div><strong>${a}</strong><span class="muted">${b}</span></div></li>`)}</ul>
      <form data-submit="entrar" class="stack" style="gap:14px">
        ${S.game?.exemplo ? h`<p class="pale">Modo de exemplo: as partidas são inventadas.</p>` : h`<div class="fields">
          <label class="field">Riot ID<input name="jogador" value="${account.jogador}" placeholder="Nome#BR1" required maxlength="40" pattern=".*\\S.*#.*\\S.*" title="Escreva o nome e a tag, como Fulano#BR1" autocomplete="off" spellcheck="false"></label>
          <label class="field">Região<select name="regiao">${ROUTINGS.map(([v, t]) => h`<option value="${v}" ${v === account.regiao ? new Html("selected") : ""}>${t}</option>`)}</select></label></div>`}
        <button class="btn main big" ${S.busy.player || !S.game ? new Html("disabled") : ""}>${S.busy.player ? "Lendo suas partidas..." : "Começar a conversar"}</button>
        ${S.busy.player && h`<p class="muted small" role="status">Na primeira vez, leva alguns segundos.</p>`}
        ${failure("player")}${failure("game")}
        <p class="muted small">Eu nunca peço sua senha. O Baymax não é endossado pela Riot Games.</p>
      </form>
    </div></main>`;
}

function shell(route, content) {
  return h`<header class="top">
      <a class="brand" href="#conversa"><span class="face"><img src="baymax.webp" alt=""></span>Baymax</a>
      <nav class="nav" aria-label="Telas">${NAV.map(([id, name]) => h`<a href="#${id}" ${id === route ? new Html('aria-current="page"') : ""}>${name}</a>`)}</nav>
      <div class="row me"><span class="id muted">${S.player.jogador}</span>
        <button data-do="refresh" ${S.busy.player ? new Html("disabled") : ""}>${S.busy.player ? "Atualizando..." : "Atualizar"}</button>
        ${S.game.exemplo ? h`<span class="badge">Dados de exemplo</span>` : h`<button data-do="leave">Trocar conta</button>`}</div>
    </header>${failure("player")}${content}`;
}

function momentCard(m, match) {
  return h`<article class="card chatcard stack">
    <div class="withicon">${mark(m.repetir)}<span class="muted" style="font-weight:600">${m.repetir ? "Para repetir" : "Para arrumar"}${m.ms !== null && `, aos ${clock(m.ms)}`}</span></div>
    <div class="row" style="gap:16px 22px;align-items:flex-start"><div class="stack" style="flex:1 1 260px;gap:8px"><h2>${m.titulo}</h2><p>${m.texto}</p>
      ${m.proxima && h`<div class="note"><strong>Na próxima</strong>${m.proxima}</div>`}</div>
      ${m.x !== null && h`<div style="width:160px">${map([{ x: m.x, y: m.y, tipo: m.repetir ? "repetir" : "arrumar" }], "Lugar do momento no mapa")}</div>`}</div>
  </article>`;
}

function bubble(m) {
  return h`<div class="bubble ${m.mine ? "mine" : ""}">${m.text ? m.text.split(/\n{2,}/).map((p) => h`<p>${p}</p>`) : typing("Baymax está escrevendo")}
    ${m.fontes?.length ? h`<div class="sources"><span class="muted">Fontes:</span>${m.fontes.map((f) => h`<a href="${safeUrl(f.url)}" target="_blank" rel="noopener noreferrer">${f.titulo}</a>`)}</div>` : ""}</div>`;
}

function talk() {
  const last = S.player.partidas[0];
  const main = [...last.momentos].sort((a, b) => a.ordem - b.ordem);
  const fix = main.find((m) => !m.repetir), keep = main.find((m) => m.repetir);
  const rival = last.oponente?.nome;
  const chips = [
    ["preparar", "Vou começar uma partida"],
    ["", "O que eu treino primeiro?"],
    rival && ["", `Como jogar contra ${rival}?`],
    ["", `Que itens eu compro de ${last.campeao.nome}?`],
  ].filter(Boolean);
  return h`<main class="talk stack"><h1 class="sr">Conversa com o Baymax</h1>
    <div class="log stack" aria-live="polite">
      <p class="bubble">Oi! Olhei sua última partida. ${matchTitle(last)}</p>
      ${last.analise && h`<p class="bubble">${last.analise.resumo}</p>`}
      ${S.busy.review === last.id && h`<div class="bubble">${typing("Baymax está analisando a partida")}</div>`}
      ${S.error.review && h`<p class="bubble">Ainda não consegui escrever a análise: ${S.error.review} Enquanto isso, separei o que os números mostram.</p>`}
      ${S.busy.review !== last.id && [fix, keep].map((m) => m && momentCard(m, last))}
      <a class="link" href="#partida">Abrir a partida completa</a>
      <article class="card chatcard stack"><div class="row" style="gap:12px 16px">${champ(last.campeao, 56)}<h2 style="flex:1 1 220px">Vai jogar de novo?</h2></div>
        <p>Eu preparo com você o que comprar e como jogar a rota.</p><div><a class="btn main" href="#preparar">Preparar a partida</a></div></article>
      ${S.log.map(bubble)}
    </div>
    <div class="dock"><div class="row" style="flex-wrap:nowrap;align-items:flex-end;gap:14px"><div class="perch">${bot(S.mood)}</div>
        <div class="chips" role="group" aria-label="Perguntas sugeridas">${chips.map(([route, text]) => h`<button class="pill" data-do="chip" data-value="${text}" data-route="${route}" ${S.busy.chat ? new Html("disabled") : ""}>${text}</button>`)}</div></div>
      <form class="ask" data-submit="ask"><label class="sr" for="pergunta">Mensagem para o Baymax</label>
        <input id="pergunta" name="mensagem" data-input="draft" value="${S.draft}" maxlength="2000" autocomplete="off" placeholder="Pergunte ao Baymax">
        <button aria-label="Enviar" ${S.busy.chat ? new Html("disabled") : ""}><svg aria-hidden="true" width="22" height="22" viewBox="0 0 22 22"><path d="M3 11 L19 3 L14 19 L10.5 12.5 Z" fill="#FFE27A" stroke="#FFE27A" stroke-width="1.5" stroke-linejoin="round"/></svg></button></form>
      <p class="muted" style="margin-top:8px;text-align:center;font-size:14px">O Baymax pode errar. Confira o que for importante.</p></div></main>`;
}

function goldChart(m) {
  const gold = m.ouro;
  if (gold.length < 2) return h`<p class="muted">Não achei um oponente direto nesta partida, então não há comparação de ouro.</p>`;
  const end = gold.length - 1;
  const top = Math.max(500, ...gold), low = Math.min(-500, ...gold);
  const y = (v) => 26 + ((top - v) / (top - low)) * 178;
  const line = "M" + gold.map((v, i) => `${(i / end) * 100} ${y(v).toFixed(1)}`).join(" L");
  const at = (ms) => {
    const minute = Math.min(end, ms / 60000), i = Math.min(end - 1, Math.floor(minute));
    return [(minute / end) * 100, y(gold[i] + (gold[i + 1] - gold[i]) * (minute - i))];
  };
  const spots = [];
  for (const x of m.momentos) {
    let [left, height] = x.ms === null ? [] : at(x.ms);
    // Momentos próximos ficariam um sobre o outro.
    const clash = spots.findLast((s) => s.left !== undefined && left - s.left < 17 && Math.abs(height - s.height) < 46);
    if (clash) height = clash.height < 160 ? clash.height + 46 : clash.height - 46;
    spots.push({ left, height });
  }
  return h`<div class="chart" data-gold>
      <svg role="img" aria-label="Diferença de ouro por minuto. No fim, ${num(gold[end])}." viewBox="0 0 100 230" preserveAspectRatio="none">
        <path d="${line} L100 ${y(0)} L0 ${y(0)} Z" fill="#E9F1F9"/><line x1="0" x2="100" y1="${y(0)}" y2="${y(0)}" stroke="#A3BDD4" vector-effect="non-scaling-stroke"/>
        <path d="${line}" fill="none" stroke="#3F7FB5" stroke-width="3" stroke-linejoin="round" vector-effect="non-scaling-stroke"/></svg>
      <span class="tag" style="top:0">Você na frente</span><span class="tag" style="bottom:0">${m.oponente.nome} na frente</span>
      ${m.momentos.map((x, i) => { if (x.ms === null) return ""; const { left, height } = spots[i];
        return h`<button class="moment ${x.repetir ? "good" : ""}" data-do="moment" data-value="${i}" aria-pressed="${i === S.moment}" aria-label="${x.repetir ? "Para repetir" : "Para arrumar"}, aos ${clock(x.ms)}: ${x.titulo}" style="left:${left}%;top:${height}px">${i + 1}</button>`; })}
    </div><div class="axis" aria-hidden="true"><span>0 min</span><span>${Math.round(end / 2)}</span><span>${end} min</span></div>`;
}

function matchPage() {
  const all = S.player.partidas;
  const m = all.find((x) => x.id === S.match) ?? all[0];
  S.moment = Math.min(S.moment, Math.max(0, m.momentos.length - 1));
  const now = m.momentos[S.moment];
  const averages = S.player.medias;
  const rows = Object.keys(S.game.metricas).filter((k) => k in m.numeros);
  const highlights = ["mortes", "visao_por_minuto", "cs_por_minuto"].map((k) => {
    const diff = m.numeros[k] - averages[k];
    const word = Math.abs(diff) < Math.abs(averages[k]) * 0.05 ? "igual à sua média" : diff > 0 ? "acima da sua média" : "abaixo da sua média";
    return h`<li class="pale"><h3>${BARS[k].nome} ${word}</h3>${metric(k, m.numeros[k])} nesta partida. Sua média é ${metric(k, averages[k])}.</li>`;
  });
  return h`<main class="page">
    <div class="stack" style="gap:10px"><div class="row" style="justify-content:space-between;gap:12px">${duo(m.campeao, m.oponente, 52)}
      <label class="row" style="gap:8px;min-width:0"><span class="sr">Escolher partida</span><select class="pick" data-change="match">${all.map((x, i) => h`<option value="${x.id}" ${x === m ? new Html("selected") : ""}>${i === 0 ? "Última" : new Date(x.data).toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit" })}: ${x.campeao.nome}, ${x.vitoria ? "vitória" : "derrota"}</option>`)}</select></label></div>
      <h1>${m.analise?.titulo ?? (m.vitoria ? "Você venceu esta" : "Esta escapou")}</h1>
      <p class="muted" style="max-width:62ch;font-size:18px">${matchTitle(m)}</p>
      ${m.analise ? h`<p style="max-width:62ch">${m.analise.resumo}</p>` : h`<div><button class="btn main" data-do="review" data-value="${m.id}" ${S.busy.review ? new Html("disabled") : ""}>${S.busy.review === m.id ? "Analisando..." : "Pedir a análise do Baymax"}</button></div>`}${failure("review")}</div>
    <section class="card stack" style="gap:18px" aria-label="Momentos da partida">
      <div class="row" style="justify-content:space-between;gap:4px 24px"><h2>${m.oponente ? `Seu ouro ao lado do ouro de ${m.oponente.nome}` : "Seu ouro"}</h2><p class="muted" id="gold-readout" aria-live="polite">Toque em um número para ver o momento.</p></div>
      ${goldChart(m)}
      <div class="row small" style="gap:6px 22px"><span class="withicon">${mark(true)}Para repetir</span><span class="withicon">${mark(false)}Para arrumar</span></div></section>
    ${now && h`<section class="scene" aria-label="Momento escolhido"><div class="bot-side">${bot(now.repetir ? "festa" : "colo")}</div>
      <div class="words stack"><div class="pale stack" aria-live="polite"><span class="muted" style="font-weight:600">${now.repetir ? "Para repetir" : "Para arrumar"}${now.ms !== null && `, aos ${clock(now.ms)}`}</span><h2>${now.titulo}</h2><p>${now.texto}</p>
          ${now.proxima && h`<div class="note"><strong>Na próxima</strong>${now.proxima}</div>`}${now.provas.map((p) => h`<p class="muted small">${p}</p>`)}</div>
        <div class="row" style="gap:10px"><button class="btn" data-do="moment" data-value="${S.moment - 1}" ${S.moment === 0 ? new Html("disabled") : ""}>Anterior</button><button class="btn main" data-do="moment" data-value="${S.moment + 1}" ${S.moment === m.momentos.length - 1 ? new Html("disabled") : ""}>Próximo momento</button><span class="muted">${S.moment + 1} de ${m.momentos.length}</span></div></div>
      ${now.x !== null && h`<figure>${map([{ x: now.x, y: now.y, tipo: now.repetir ? "repetir" : "arrumar" }], "Lugar do momento no mapa")}<figcaption class="muted small" style="margin-top:8px">${baseNote(m.lado_azul)}</figcaption></figure>`}</section>`}
    ${m.analise && h`<div class="note"><strong>Foco da próxima partida</strong>${m.analise.foco}</div>`}
    <section class="stack" style="gap:16px"><h2>O que mudou em relação ao seu normal</h2><ul class="cells">${highlights}</ul>
      <details><summary>Ver todos os números</summary><table><thead><tr><th scope="col">Número</th><th scope="col">Partida</th><th scope="col">Sua média</th></tr></thead><tbody>
        ${rows.map((k) => h`<tr><th scope="row">${S.game.metricas[k].nome}</th><td><strong>${metric(k, m.numeros[k])}</strong></td><td>${metric(k, averages[k])}</td></tr>`)}</tbody></table></details></section></main>`;
}

const hits = (goal, m) => goal.metrica in m.numeros &&
  (goal.menor_melhor ? m.numeros[goal.metrica] <= goal.alvo : m.numeros[goal.metrica] >= goal.alvo);

function progress() {
  const games = S.player.partidas, wins = games.filter((m) => m.vitoria), losses = games.filter((m) => !m.vitoria);
  const mean = (list, k) => list.reduce((sum, m) => sum + m.numeros[k], 0) / list.length;
  const headline = wins.length > losses.length ? "Você ganha mais do que perde" : wins.length === losses.length ? "Metade vitória, metade aprendizado" : "Fase difícil, bom momento para treinar";
  const goals = S.profile?.metas.length ? S.profile.metas : S.player.metas;
  const recent = games.slice(0, 10).reverse();
  const shown = [...games].reverse();
  const values = shown.map((m) => m.numeros[S.bar]), top = Math.max(...values, 0.1) * 1.05, avg = S.player.medias[S.bar];
  const picked = S.barIndex ?? shown.length - 1, game = shown[picked], ago = shown.length - 1 - picked;
  const deaths = games.flatMap((m) => m.mortes);
  const phases = PHASES.map(([name, a, b]) => { const d = deaths.filter((x) => x.ms >= a * 60000 && x.ms < b * 60000); return { name, n: d.length, enemy: d.filter((x) => x.lado_inimigo).length }; });
  const worst = phases.reduce((a, b) => (b.n > a.n ? b : a));
  const champions = Object.values(Object.groupBy ? Object.groupBy(games, (m) => m.campeao.id) : games.reduce((g, m) => ((g[m.campeao.id] ??= []).push(m), g), {})).sort((a, b) => b.length - a.length);
  const focus = goals.find((g) => g.metrica === S.focus);
  return h`<main class="page" style="gap:36px">
    <div class="row" style="gap:16px 32px"><div class="stack" style="flex:999 1 420px;gap:10px"><h1>${headline}</h1>
      <p class="muted" style="max-width:60ch;font-size:18px">${plural(wins.length, "vitória", "vitórias")} e ${plural(losses.length, "derrota", "derrotas")} nas últimas ${games.length} partidas.${wins.length && losses.length ? ` Você morre ${num(mean(wins, "mortes"), 1)} vezes quando ganha e ${num(mean(losses, "mortes"), 1)} quando perde.` : ""}</p>
      ${S.profile ? h`<p style="max-width:60ch">${S.profile.resumo}</p>` : h`<div><button class="btn main" data-do="profile" ${S.busy.profile ? new Html("disabled") : ""}>${S.busy.profile ? "Montando seu perfil..." : "Pedir o perfil do Baymax"}</button></div>`}${failure("profile")}</div>
      <div style="width:clamp(110px,15vw,180px)">${bot(wins.length >= losses.length ? "festa" : "colo")}</div></div>
    ${S.profile?.padroes.length ? h`<section class="stack" style="gap:16px"><h2>O que se repete nas suas partidas</h2><ul class="cells">${S.profile.padroes.map((p) => h`<li class="pale"><h3>${p.titulo}</h3>${p.explicacao}</li>`)}</ul></section>` : ""}
    <section class="stack" style="gap:16px"><div class="row" style="justify-content:space-between;gap:4px 28px"><h2>Suas metas de treino</h2><p class="muted" aria-live="polite">${focus ? `Foco da próxima partida: ${focus.titulo.toLowerCase()}.` : "Escolha uma meta para a próxima partida."}</p></div>
      <div class="cells">${goals.map((g) => { const done = recent.filter((m) => hits(g, m)).length, target = Math.min(recent.length, Math.max(done + 2, 5)), on = S.focus === g.metrica;
        return h`<article class="card goal stack ${on ? "on" : ""}"><h3>${g.titulo}</h3><p>${g.como_treinar || `Sua média é ${metric(g.metrica, S.player.medias[g.metrica])}.`}</p>
          <div class="marks" role="img" aria-label="${done} de ${recent.length} partidas dentro da meta">${recent.map((m) => h`<i class="${hits(g, m) ? "hit" : ""}"></i>`)}</div>
          <p><strong>${done} das últimas ${recent.length}.</strong> ${done < recent.length ? `Vamos buscar ${target}.` : "Meta cumprida!"}</p>
          <button class="btn ${on ? "main" : ""}" data-do="focus" data-value="${g.metrica}" aria-pressed="${on}">${on ? "Foco da próxima partida" : "Focar nesta meta"}</button></article>`; })}</div></section>
    <section class="card cols" style="gap:32px 56px"><div class="stack" style="flex:2 1 440px;min-width:0;gap:14px">
        <div class="row" style="justify-content:space-between;gap:10px 20px"><h2>Suas últimas ${games.length} partidas</h2><div class="nav" role="group" aria-label="O que mostrar">${Object.entries(BARS).map(([k, b]) => h`<button class="pill" style="border-color:transparent;${k === S.bar ? "" : "background:none"}" data-do="bar" data-value="${k}" aria-pressed="${k === S.bar}">${b.nome}</button>`)}</div></div>
        <p class="muted">${BARS[S.bar].dica}</p>
        <p aria-live="polite" style="min-height:51px;font-weight:600">${ago === 0 ? "Última partida" : `Há ${plural(ago, "partida", "partidas")}`}, de ${game.campeao.nome}: ${game.vitoria ? "vitória" : "derrota"} com ${S.bar === "mortes" ? num(game.numeros.mortes) : metric(S.bar, game.numeros[S.bar])} ${BARS[S.bar].fim}.</p>
        <div class="bars">${shown.map((m, i) => h`<button class="${m.vitoria ? "win" : ""}" data-do="pickbar" data-value="${i}" aria-pressed="${i === picked}" aria-label="${m.campeao.nome}, ${m.vitoria ? "vitória" : "derrota"}: ${metric(S.bar, m.numeros[S.bar])}"><i style="height:${(m.numeros[S.bar] / top) * 100}%"></i></button>`)}<span class="avg" aria-hidden="true" style="bottom:${(avg / top) * 100}%"></span></div>
        <div class="row small" style="gap:6px 20px"><span class="withicon"><i class="key win"></i>Vitória</span><span class="withicon"><i class="key"></i>Derrota</span><span>Linha: média de ${metric(S.bar, avg)}</span><span class="muted">Mais recente à direita</span></div></div>
      <div class="stack" style="flex:1 1 280px;gap:16px"><h2>Quando você mais morre</h2><p class="muted">Suas ${deaths.length} mortes, por momento do jogo:</p>
        ${phases.map((p) => h`<div class="meter"><span>${p.name}</span><i class="${p === worst ? "top-one" : ""}" style="width:${(p.n / Math.max(1, worst.n)) * 100}%"></i><strong>${p.n}</strong></div>`)}
        ${worst.n > 0 && h`<p>Das ${worst.n} mortes nesse momento (${worst.name.toLowerCase()}), ${plural(worst.enemy, "foi", "foram")} no lado inimigo do mapa.</p>`}</div></section>
    <section><h2>Seus campeões</h2><ul class="champs">${champions.slice(0, 8).map((list) => h`<li>${champ(list[0].campeao, 48)}<h3>${list[0].campeao.nome}</h3><span>${plural(list.filter((m) => m.vitoria).length, "vitória", "vitórias")} em ${plural(list.length, "partida", "partidas")}<br><span class="muted small">${num(mean(list, "mortes"), 1)} mortes, ${num(mean(list, "cs_por_minuto"), 1)} tropas e ${num(mean(list, "visao_por_minuto"), 2)} de visão por minuto</span></span></li>`)}</ul>${champions.length > 8 && h`<p class="muted" style="margin-top:12px">E mais ${plural(champions.length - 8, "campeão", "campeões")} com menos partidas.</p>`}</section></main>`;
}

/* ---------- preparar ---------- */

function prepare() {
  const options = (current, empty) => h`<option value="">${empty}</option>${S.game.campeoes.map((c) => h`<option value="${c.id}" ${c.id === current ? new Html("selected") : ""}>${c.nome}</option>`)}`;
  const p = S.plan;
  return h`<main class="page"><div class="row" style="gap:16px 40px"><div class="stack" style="flex:999 1 400px;min-width:0;gap:12px">
        ${p && duo(p.campeao, p.oponente, 72)}<h1>${p ? "Seu plano para a próxima partida" : "Vamos preparar a próxima partida"}</h1>
        <p style="max-width:60ch;font-size:19px">${p ? p.resumo : "Diga quem você vai jogar. Eu pesquiso o que está funcionando na versão atual do jogo e monto um plano."}</p></div>
      <div style="width:clamp(110px,14vw,170px)">${bot(S.busy.plan ? "pensando" : p ? { build: "oi", confronto: "pensando", micro: "festa", macro: "colo" }[S.tab] : "oi")}</div></div>
    <form class="card stack" style="gap:16px" data-submit="plan"><div class="fields">
        <label class="field">Seu campeão<select name="campeao" data-change="prep" required>${options(S.prep.campeao, "Escolha")}</select></label>
        <label class="field">Oponente<select name="oponente" data-change="prep">${options(S.prep.oponente, "Ainda não sei")}</select></label>
        <label class="field">Posição<select name="posicao" data-change="prep">${Object.entries(S.game.posicoes).map(([v, t]) => h`<option value="${v}" ${v === S.prep.posicao ? new Html("selected") : ""}>${t[0].toUpperCase() + t.slice(1)}</option>`)}</select></label></div>
      <div class="row" style="gap:10px 18px"><button class="btn main big" ${S.busy.plan ? new Html("disabled") : ""}>${S.busy.plan ? "Montando o plano..." : p ? "Montar outro plano" : "Montar o plano"}</button>
        ${S.busy.plan && h`<span class="muted" role="status">Estou pesquisando builds. Pode levar um ou dois minutos.</span>`}</div>${failure("plan")}</form>
    ${p && plan(p)}</main>`;
}

function plan(p) {
  const tabs = [["build", "Build"], ["confronto", "Confronto"], ["micro", "Micro"], ["macro", "Macro"]];
  return h`${p.aviso && h`<p class="note"><strong>Atenção</strong>${p.aviso}</p>`}
    <div class="tabs" role="group" aria-label="Partes do plano">${tabs.map(([id, name]) => h`<button data-do="tab" data-value="${id}" aria-pressed="${id === S.tab}">${name}</button>`)}</div>
    ${{ build: planBuild, confronto: planMatchup, micro: planMicro, macro: planMacro }[S.tab](p)}
    <p class="muted small">Versão ${p.versao} do jogo, consulta em ${p.consultado_em}. ${p.fontes.length ? h`Fontes: ${p.fontes.map((f, i) => h`${i ? ", " : ""}<a href="${safeUrl(f.url)}" target="_blank" rel="noopener noreferrer">${f.titulo}</a>`)}. ` : ""}As dicas são do Baymax. Mapa, itens, habilidades e campeões são imagens da Riot Games, que não endossa o Baymax.</p>
    <div><a class="btn main big" href="#conversa">Tirar uma dúvida com o Baymax</a></div>`;
}

function planBuild({ build: b }) {
  const path = b.caminhos[S.path] ?? b.caminhos[0];
  const names = ["Primeiro item", "Segundo item", "Terceiro item"];
  const buys = [["Começo", b.comeco], ["Primeira volta", b.primeira_volta], ...(b.botas ? [["Botas", b.botas]] : []), ...path.itens.map((x, i) => [names[i] ?? `Item ${i + 1}`, x])];
  const index = Math.min(S.buy, buys.length - 1), chosen = buys[index][1];
  const total = [...path.itens, b.botas].reduce((sum, x) => sum + (x?.ouro ?? 0), 0);
  return h`<section class="cols" aria-label="Build"><div class="card wide stack"><h2>O que comprar, em ordem</h2>
      <div class="row" style="gap:8px" role="group" aria-label="Como a partida está indo">${b.caminhos.map((c, i) => pill("path", i, c === path, c.nome))}</div>
      <ol class="buys">${buys.map(([step, x], i) => h`<li><button data-do="buy" data-value="${i}" aria-pressed="${i === index}"><span class="muted small">${step}</span>${icon(x, 64)}<strong>${x.nome}</strong><span class="muted small cost">${num(x.ouro)} de ouro</span></button></li>`)}</ol>
      <div class="pale stack" style="gap:6px" aria-live="polite"><strong style="font-size:19px">${chosen.nome}</strong><p>${chosen.por_que}</p><p class="muted small">${chosen.atributos}</p></div>
      <p>${path.nota} <strong>${num(total)} de ouro</strong> nos itens principais${b.botas ? " com as botas" : ""}.</p></div>
    <div class="card side stack"><h2>Antes de a partida começar</h2><div class="row" style="gap:10px 18px">${b.feiticos.map((x) => h`<span class="withicon">${icon(x, 44)}${x.nome}</span>`)}</div>
      <h3>Runas</h3><ul class="stack" style="gap:8px">${b.runas.map((x, i) => h`<li class="withicon">${icon(x, 44, "rune")}${i ? x.nome : h`<strong>${x.nome}</strong>`}</li>`)}</ul>
      <h3>Habilidades para subir primeiro</h3><div class="row" style="gap:8px;font-weight:700">${b.ordem.map((x, i) => h`${i ? h`<span aria-hidden="true">›</span>` : ""}<span class="withicon" style="gap:6px">${icon(x, 48)}${x.tecla}</span>`)}</div>
      <p class="muted small">A ultimate (R) sobe sempre que puder: níveis 6, 11 e 16.</p></div></section>`;
}

function planMatchup(p) {
  const c = p.confronto, past = p.historico;
  const record = (r) => `${plural(r.partidas, "partida", "partidas")}, com ${plural(r.vitorias, "vitória", "vitórias")}`;
  return h`<section class="cols" aria-label="Confronto">${c.cuidados.length ? h`<div class="card wide"><h2>O que respeitar em ${p.oponente.nome}</h2><ul class="threats">${c.cuidados.map((x) => h`<li>${icon(x, 56)}<div><strong style="display:block;font-size:19px">${x.tecla}, ${x.nome}</strong>${x.texto}</div></li>`)}</ul></div>` : ""}
    <div class="pale side stack"><h2>${c.titulo}</h2><p>${c.equilibrio}</p>
      <p><strong>Você de ${p.campeao.nome}:</strong> ${past.campeao.partidas ? record(past.campeao) : "nenhuma partida"} nas últimas ${past.total}.</p>
      ${p.oponente && h`<p><strong>Você contra ${p.oponente.nome}:</strong> ${past.oponente.partidas ? record(past.oponente) : "nenhuma partida"} nas últimas ${past.total}.</p>`}
      ${past.ultima_contra && h`<a class="link" href="#partida/${past.ultima_contra}">Rever a última</a>`}</div>
    <div class="cells" style="flex:1 1 100%">${c.etapas.map((x) => h`<article class="card ${x.destaque ? "star" : ""}"><h3 style="margin-bottom:6px">${x.titulo}</h3><p>${x.texto}</p></article>`)}</div></section>`;
}

function planMicro(p) {
  const now = p.micro[S.situation] ?? p.micro[0];
  return h`<section class="card stack" style="gap:20px" aria-label="Micro"><div><h2>O que apertar em cada situação</h2><p class="muted">Micro é o controle do seu campeão: a hora e a ordem das habilidades.</p></div>
    <div class="row" style="gap:8px" role="group" aria-label="Situação">${p.micro.map((x, i) => pill("situation", i, x === now, x.nome))}</div>
    <ol class="moves" aria-live="polite">${now.passos.map((x) => h`<li class="pale stack" style="gap:10px;padding:20px"><div class="withicon">${icon(x, 64)}<strong style="font-size:19px;line-height:1.25">${x.titulo}</strong></div><p>${x.texto}</p></li>`)}</ol>
    <div class="note"><strong>Lembre</strong>${now.lembrete}</div></section>`;
}

function planMacro(p) {
  const index = p.macro[S.phase] ? S.phase : 0, now = p.macro[index], past = p.historico.fases[index];
  const pins = now.pontos.map((x, i) => ({ ...x, n: i + 1 }));
  return h`<section class="card cols" style="gap:24px 36px" aria-label="Macro"><figure style="flex:1 1 320px;min-width:0;max-width:500px">${map(pins, `Mapa, ${now.nome}: ${pins.map((x) => `${x.n}, ${x.titulo}`).join("; ")}`, now.evitar_lado_inimigo)}
      <figcaption class="muted small" style="margin-top:8px">Visto do lado azul: sua base fica embaixo, à esquerda. Do lado vermelho, inverta o mapa.</figcaption></figure>
    <div class="stack" style="flex:999 1 340px;min-width:0;gap:18px"><div><h2>Onde estar em cada momento</h2><p class="muted">Macro é o jogo no mapa: para onde ir, quando e com quem.</p></div>
      <div class="row" style="gap:8px" role="group" aria-label="Momento da partida">${p.macro.map((x, i) => pill("phase", i, i === index, x.nome))}</div>
      <ol class="spots stack" style="gap:16px" aria-live="polite">${pins.map((x) => h`<li><span class="pin ${x.tipo}" aria-hidden="true">${x.n}</span><div><strong style="display:block;font-size:19px;line-height:1.3">${x.titulo}</strong>${x.texto}</div></li>`)}</ol>
      ${past?.mortes ? h`<div class="note"><strong>Do seu histórico</strong>${plural(past.mortes, "morte", "mortes")} neste período nas últimas ${p.historico.total} partidas, ${past.lado_inimigo} no lado inimigo do mapa.</div>` : ""}</div></section>`;
}

/* ---------- desenho ---------- */

const PAGES = { conversa: talk, preparar: prepare, partida: matchPage, progresso: progress };
const app = document.getElementById("app");

function route() {
  const [page, id] = decodeURIComponent(location.hash.slice(1)).split("/");
  return { page: PAGES[page] ? page : "conversa", id };
}

function draw() {
  const { page } = route();
  const active = document.activeElement?.closest?.("#app *");
  const again = active && (active.id ? `#${active.id}` : active.name ? `[name="${active.name}"]` : active.dataset.do && `[data-do="${active.dataset.do}"][data-value="${CSS.escape(active.dataset.value ?? "")}"]`);
  const caret = active?.selectionStart, open = !!app.querySelector("details[open]"), scroll = app.querySelector(".chips")?.scrollLeft;
  app.innerHTML = (S.player ? shell(page, PAGES[page]()) : hello()).text;
  if (open) app.querySelector("details")?.setAttribute("open", "");
  if (scroll) app.querySelector(".chips").scrollLeft = scroll;
  const target = again && app.querySelector(again);
  if (target) {
    target.focus({ preventScroll: true });
    if (typeof caret === "number" && target.setSelectionRange) target.setSelectionRange(caret, caret);
  }
}

function toEnd() {
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  scrollTo({ top: document.documentElement.scrollHeight, behavior: calm ? "auto" : "smooth" });
}

/* ---------- ações ---------- */

function loadPlayer(refresh) {
  return run("player", async () => {
    const before = S.player?.partidas[0].id;
    S.player = await (await post(`/api/jogador${refresh ? "?atualizar=true" : ""}`)).json();
    if (!S.game.exemplo) save("conta", S.account);
    const last = S.player.partidas[0];
    if (last.id !== before) {
      S.profile = null;
      S.match = null;
      S.moment = 0;
      S.prep = { campeao: last.campeao.id, oponente: S.game.exemplo ? last.oponente.id : "", posicao: Object.entries(S.game.posicoes).find(([, name]) => name === last.posicao)?.[0] ?? "MIDDLE" };
    }
    if (!last.analise && !S.game.exemplo) setTimeout(() => review(last.id));
  });
}

async function review(id) {
  if (S.busy.review) return;
  S.busy.review = id;
  S.error.review = null;
  draw();
  try {
    const match = await (await post("/api/analise", { partida: id })).json();
    const index = S.player?.partidas.findIndex((m) => m.id === id) ?? -1;
    if (index >= 0) S.player.partidas[index] = match;
    S.moment = 0;
  } catch (error) { S.error.review = error.message; }
  S.busy.review = null;
  draw();
}

function ask(text) {
  text = text.trim();
  if (!text || S.busy.chat) return;
  const answer = { text: "" };
  S.log.push({ mine: true, text }, answer);
  S.draft = "";
  S.mood = "pensando";
  const done = run("chat", async () => {
    try {
      const reader = (await post("/api/chat", { conversa: S.chatId, mensagem: text })).body.pipeThrough(new TextDecoderStream()).getReader();
      let rest = "";
      for (;;) {
        const { value, done: ended } = await reader.read();
        if (ended) break;
        const lines = (rest + value).split("\n");
        rest = lines.pop();
        for (const event of lines.map((l) => JSON.parse(l))) {
          if (event.erro) throw new Error(event.erro);
          if (event.fontes) answer.fontes = event.fontes;
          if (event.texto) answer.text += event.texto;
        }
        // Troca só o balão, para o resto da tela não piscar a cada palavra.
        const log = app.querySelector(".log");
        if (log) log.lastElementChild.outerHTML = bubble(answer).text;
      }
      S.mood = "oi";
    } catch (error) {
      answer.text += `${answer.text ? "\n\n" : ""}${error.message}`;
      S.mood = "colo";
    }
  });
  toEnd();
  done.then(toEnd);
}

const number = (key, reset = {}) => (value) => Object.assign(S, { [key]: Number(value) }, reset);
const ACTIONS = {
  refresh: () => loadPlayer(true),
  leave: () => { S.player = null; S.plan = null; S.profile = null; S.log = []; S.error = {}; location.hash = ""; },
  chip: (value, el) => { if (el.dataset.route) location.hash = el.dataset.route; else ask(value); },
  review: (id) => review(id),
  profile: () => run("profile", async () => { S.profile = await (await post("/api/perfil")).json(); }),
  focus: (value) => { S.focus = S.focus === value ? null : value; save("foco", S.focus); },
  bar: (value) => { S.bar = value; },
  tab: (value) => { S.tab = value; },
  moment: number("moment"), pickbar: number("barIndex"), path: number("path"), buy: number("buy"),
  situation: number("situation"), phase: number("phase"),
};
const SUBMITS = {
  entrar: (form) => {
    if (S.game.exemplo) S.account = { jogador: "exemplo#BR1", regiao: "americas" };
    else S.account = { jogador: form.get("jogador").trim(), regiao: form.get("regiao") };
    loadPlayer();
  },
  ask: (form) => ask(form.get("mensagem")),
  plan: () => run("plan", async () => {
    const { campeao, oponente, posicao } = S.prep;
    S.plan = await (await post("/api/plano", { campeao, oponente: oponente || null, posicao })).json();
    Object.assign(S, { tab: "build", path: 0, buy: 3, situation: 0, phase: 0 });
  }),
};
const CHANGES = {
  match: (el) => { S.match = el.value; S.moment = 0; S.error.review = null; },
  prep: (el) => { S.prep[el.name] = el.value; },
};

app.addEventListener("click", (event) => {
  const el = event.target.closest("[data-do]");
  if (!el || el.disabled) return;
  ACTIONS[el.dataset.do](el.dataset.value, el);
  draw();
});
app.addEventListener("submit", (event) => {
  event.preventDefault();
  SUBMITS[event.target.dataset.submit](new FormData(event.target));
});
app.addEventListener("change", (event) => {
  const change = CHANGES[event.target.dataset.change];
  if (change) { change(event.target); draw(); }
});
// O que está sendo digitado precisa sobreviver a um redesenho da tela.
app.addEventListener("input", (event) => {
  const { name, value, dataset } = event.target;
  if (dataset.input === "draft") S.draft = value;
  if (name in S.login) S.login[name] = value;
});
app.addEventListener("pointermove", (event) => {
  const chart = event.target.closest("[data-gold]");
  if (!chart) return;
  const m = S.player.partidas.find((x) => x.id === S.match) ?? S.player.partidas[0], box = chart.getBoundingClientRect(), end = m.ouro.length - 1;
  const minute = Math.max(0, Math.min(end, Math.round(((event.clientX - box.left) / box.width) * end))), v = m.ouro[minute];
  document.getElementById("gold-readout").textContent = `Minuto ${minute}: ${v === 0 ? "ouro igual" : `${num(Math.abs(v))} de ouro ${v > 0 ? "na frente" : "atrás"}`}`;
});
addEventListener("hashchange", () => {
  const { page, id } = route();
  if (page === "partida" && id) { S.match = id; S.moment = 0; }
  draw();
  scrollTo(0, 0);
});

run("game", async () => {
  const response = await fetch("/api/jogo").catch(() => null);
  if (!response?.ok) throw new Error((await response?.json().catch(() => null))?.erro ?? "Não consegui falar com o servidor do Baymax.");
  S.game = await response.json();
}).then(() => { if (S.game && !S.game.exemplo && S.account) loadPlayer(); });
