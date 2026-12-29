/* LearnEnglish — IELTS Reading 7.5+ Active Recall Frontend */

"use strict";

const $ = (sel) => document.querySelector(sel);

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

function btn(cls, text, onClick) {
  const b = el("button", cls, text);
  b.type = "button";
  if (onClick) b.addEventListener("click", onClick);
  return b;
}

/* ── Theme ─────────────────────────────────────────────────────── */

const themeBtn = $("#themeBtn");

function applyTheme(t) {
  document.documentElement.dataset.theme = t;
  themeBtn.textContent = t === "dark" ? "☾" : "☀";
  localStorage.setItem("theme", t);
}

applyTheme(localStorage.getItem("theme")
  || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"));
themeBtn.addEventListener("click", () =>
  applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark"));

/* ── API helpers ───────────────────────────────────────────────── */

async function api(path, method = "GET", body) {
  const opts = { method };
  if (body !== undefined) {
    opts.headers = { "Content-Type": "application/json" };
    opts.body = JSON.stringify(body);
  }
  const resp = await fetch(path, opts);
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({}));
    throw new Error(err.error || `HTTP ${resp.status}`);
  }
  return resp.json();
}

const prewarmCache = new Set();
function prewarm(key, url) {
  if (!key || prewarmCache.has(key)) return;
  if (prewarmCache.size > 400) prewarmCache.clear();
  prewarmCache.add(key);
  fetch(url).catch(() => {});
}

/* ── TTS (Server Neural MP3 + Local Cache + Smart Offline Fallback) ── */

let currentAudio = null;
let speakSeq = 0;
let speakTimer = null;

const NOVELTY_VOICES =
  /\b(albert|bad news|bahh|bells|boing|bubbles|cellos|fred|good news|jester|junior|kathy|organ|ralph|superstar|trinoids|whisper|wobble|zarvox)\b/i;

function pickEnglishVoice() {
  if (typeof speechSynthesis === "undefined") return null;
  const voices = (speechSynthesis.getVoices() || [])
    .filter((v) => /^en([-_]|$)/i.test(v.lang) && !NOVELTY_VOICES.test(v.name));
  if (!voices.length) return null;
  const score = (v) =>
    (/natural|neural|online/i.test(v.name) ? 50 : 0)
    + (/google us english/i.test(v.name) ? 40 : 0)
    + (/premium|enhanced|siri/i.test(v.name) ? 30 : 0)
    + (/ava|andrew|jenny|aria|samantha|allison|alex|zira|daniel/i.test(v.name) ? 20 : 0)
    + (/^en[-_]us$/i.test(v.lang) ? 10 : 0);
  return voices.sort((a, b) => score(b) - score(a))[0];
}

if (typeof speechSynthesis !== "undefined") speechSynthesis.getVoices();

function stopSpeech() {
  speakSeq++;
  if (speakTimer) { clearTimeout(speakTimer); speakTimer = null; }
  if (currentAudio) {
    currentAudio.onerror = null;
    currentAudio.pause();
    currentAudio = null;
  }
  if (typeof speechSynthesis !== "undefined"
      && (speechSynthesis.speaking || speechSynthesis.pending)) {
    speechSynthesis.cancel();
  }
}

function speakOfflineFallback(text, seq) {
  if (typeof speechSynthesis === "undefined") return;
  if (navigator.userActivation && !navigator.userActivation.hasBeenActive) return;
  const run = () => {
    if (seq !== speakSeq) return;
    const u = new SpeechSynthesisUtterance(text);
    const voice = pickEnglishVoice();
    u.voice = voice || null;
    u.lang = voice ? voice.lang : "en-US";
    u.rate = 0.95;
    speechSynthesis.speak(u);
  };
  if (speechSynthesis.speaking || speechSynthesis.pending) {
    speechSynthesis.cancel();
    speakTimer = setTimeout(run, 35);
  } else {
    run();
  }
}

function preloadTts(text) {
  const norm = (text || "").trim().replace(/\s+/g, " ");
  if (norm) prewarm(`tts:${norm}`, `/api/tts?text=${encodeURIComponent(norm)}`);
}

function speak(text, requireActivation = false) {
  const norm = (text || "").trim().replace(/\s+/g, " ");
  if (!norm) return;
  if (requireActivation && navigator.userActivation && !navigator.userActivation.hasBeenActive) {
    preloadTts(norm);
    return;
  }
  stopSpeech();
  const seq = speakSeq;

  const audio = new Audio(`/api/tts?text=${encodeURIComponent(norm)}`);
  currentAudio = audio;
  let fellBack = false;
  const fallback = () => {
    if (fellBack || seq !== speakSeq) return;
    fellBack = true;
    currentAudio = null;
    speakOfflineFallback(norm, seq);
  };
  audio.onerror = fallback;
  audio.play().catch((err) => { if (err?.name !== "NotAllowedError") fallback(); });
}

function speakBtn(text, small = false) {
  const b = btn(small ? "speak small" : "speak", "🔊", () => speak(text));
  b.title = "朗读";
  b.setAttribute("aria-label", "朗读");
  return b;
}

/* ── Tabs ──────────────────────────────────────────────────────── */

let mode = "recite";

function setMode(next) {
  if (next === mode) return;
  stopSpeech();
  mode = next;
  document.querySelectorAll(".tab").forEach((t) => {
    const active = t.dataset.mode === next;
    t.classList.toggle("active", active);
    t.setAttribute("aria-selected", String(active));
  });
  document.querySelectorAll(".view").forEach((v) => (v.hidden = true));
  $(`#view-${next}`).hidden = false;

  if (next === "recite") loadReciteSession();
  else if (next === "add") $("#addWord").focus();
  else if (next === "words") loadWordsView();
}

document.querySelectorAll(".tab").forEach((t) =>
  t.addEventListener("click", () => setMode(t.dataset.mode)));
document.querySelector('.tab[data-mode="recite"]').classList.add("active");

/* ── Sentence highlight helper ─────────────────────────────────── */

const PH_SRC = "(?:\\.{2,}|…|\\bsb\\.?|\\bsth\\.?|\\boneself\\b|\\bone's\\b)";
const PH_EDGE_RE = new RegExp(`^(?:\\s*${PH_SRC}\\s*)+|(?:\\s*${PH_SRC}\\s*)+$`, "gi");
const PH_SPLIT_RE = new RegExp(`\\s*${PH_SRC}\\s*`, "i");
const STOP_RE = /^(?:the|and|for|from|with|into|onto|upon|over|out|off|not|are|was|were)$/i;

function splitWordMatches(sentence, word) {
  const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/\s+/g, "\\s+");
  const trimmed = word.replace(PH_EDGE_RE, "").trim() || word.trim();
  const parts = trimmed.split(PH_SPLIT_RE).filter(Boolean);
  const gap = "(?:\\s+\\S+){1,5}\\s+";
  const left = /^[A-Za-z0-9]/.test(trimmed) ? "(?<![A-Za-z0-9])" : "";
  const right = /[A-Za-z0-9]$/.test(trimmed) ? "(?![A-Za-z0-9])" : "";
  const exactPat = parts.map(esc).join(gap);
  let matches = exactPat ? [...sentence.matchAll(new RegExp(`${left}${exactPat}${right}`, "gi"))] : [];

  if (!matches.length && parts.length) {
    let idx = 0;
    const flexWord = (w) => {
      const i = idx++;
      if (i === 0 && /^be$/i.test(w)) return "(?:be|am|is|are|was|were|been|being)";
      if (w.length >= 3 && /^[A-Za-z]+$/.test(w) && !STOP_RE.test(w)) {
        const stem = w.replace(/(?:e|y)$/i, "");
        if (stem.length >= 3) return `${esc(stem)}[A-Za-z]{0,4}`;
      }
      return esc(w);
    };
    const flexPat = parts.map((p) => p.trim().split(/\s+/).map(flexWord).join("\\s+")).join(gap);
    matches = [...sentence.matchAll(new RegExp(`${left}${flexPat}(?![A-Za-z0-9])`, "gi"))];
  }
  if (!matches.length) return null;

  const segments = [];
  let cursor = 0;
  for (const m of matches) {
    if (m.index > cursor) segments.push({ text: sentence.slice(cursor, m.index), matched: false });
    segments.push({ text: m[0], matched: true });
    cursor = m.index + m[0].length;
  }
  if (cursor < sentence.length) segments.push({ text: sentence.slice(cursor), matched: false });
  return segments;
}

function appendHighlighted(targetEl, prefix, sentence, word) {
  targetEl.replaceChildren();
  if (prefix) targetEl.append(document.createTextNode(prefix));
  const segments = splitWordMatches(sentence, word);
  if (!segments) return targetEl.append(document.createTextNode(sentence));
  for (const seg of segments) {
    targetEl.append(seg.matched ? el("span", "ctx-target", seg.text) : document.createTextNode(seg.text));
  }
}

/* ── Recite view ───────────────────────────────────────────────── */

const reciteCard = $("#reciteCard");

const recite = {
  date: "",
  queue: [],
  idx: 0,
  batchStart: 0,
  review: false,
  reviewAvailable: false,
  unseenCount: 0,
  extraBatch: 20,
  counts: { easy: 0, hard: 0, forgot: 0 },
  busy: false,
  stage: "front",   // front | back | done
  entry: null,
  example: "",
  synonyms: [],
  nuance: "",
  el: null,
};

function applySession(s) {
  Object.assign(recite, {
    date: s.date ?? recite.date,
    queue: s.queue ?? recite.queue,
    idx: s.idx,
    batchStart: s.batch_start ?? recite.batchStart,
    review: s.review ?? recite.review,
    reviewAvailable: Boolean(s.review_available),
    unseenCount: s.unseen_count ?? recite.unseenCount,
    extraBatch: s.extra_batch ?? recite.extraBatch,
    counts: s.counts || recite.counts,
  });
}

function renderRecite() {
  if (!recite.queue.length) renderReciteEmpty();
  else if (recite.idx >= recite.queue.length) renderDone();
  else renderCard();
}

function showReciteLoading() {
  const box = el("div", "loading");
  box.append(el("div", "bar"), el("div", "", "加载中…"));
  reciteCard.replaceChildren(box);
}

async function loadReciteSession() {
  showReciteLoading();
  try {
    const s = await api("/api/recite/session");
    applySession(s);
    recite.busy = false;
    if (mode === "recite") renderRecite();
  } catch {
    if (mode === "recite") {
      reciteCard.replaceChildren(el("div", "hint", "加载失败，请检查后端是否运行且数据目录已就绪。"));
    }
  }
}

async function loadExtraNewWords() {
  if (recite.busy) return;
  recite.busy = true;
  showReciteLoading();
  try {
    applySession(await api("/api/recite/extra", "POST", { date: recite.date }));
    renderRecite();
  } catch {
    await loadReciteSession();
  } finally {
    recite.busy = false;
  }
}

function makeExtraNewBtn(primary = false) {
  const n = Math.min(recite.extraBatch || 20, recite.unseenCount || 0);
  return btn(`btn ${primary ? "primary" : "ghost"}`, `再学 ${n} 个新词 →`, loadExtraNewWords);
}

function renderReciteEmpty() {
  recite.stage = "done";
  const box = el("div", "hint");
  box.append(
    el("span", "big", recite.review ? "全部通关" : "今日暂无待背单词"),
    document.createTextNode(recite.review ? "今天的不熟悉词已全部过完" : "可以在「记录」中添加生词，或明天继续复习"),
  );
  if (recite.unseenCount > 0) {
    const actions = el("div", "done-actions");
    actions.append(makeExtraNewBtn(true));
    box.append(actions);
  }
  reciteCard.replaceChildren(box);
}

function renderCard() {
  const entry = recite.queue[recite.idx];
  Object.assign(recite, {
    entry,
    stage: "front",
    example: "",
    synonyms: Array.isArray(entry.synonyms) ? entry.synonyms : [],
    nuance: entry.nuance || "",
  });

  const bStart = recite.review ? 0 : Math.min(recite.batchStart || 0, recite.idx);
  const meta = el("div", "meta");
  meta.append(el("span", "", `${recite.idx - bStart + 1} / ${recite.queue.length - bStart}`));
  const pills = el("span", "pills");
  if (bStart > 0 && !recite.review) pills.append(el("span", "pill", "加餐"));
  if (entry.quiz === "context") pills.append(el("span", "pill", "语境盲读"));
  pills.append(el("span", "pill", `S${entry.section}`));
  meta.append(pills);

  const stage = el("div", "stage");
  const head = el("div", "head");
  head.append(el("h2", "word", entry.word), speakBtn(entry.word));
  const contextBox = el("div", "context-sentence");
  const meaning = el("div", "meaning");
  const paraphraseBox = el("div", "paraphrase-box");
  const exampleRow = el("div", "example-row");

  if (entry.quiz === "context") {
    head.hidden = true;
    contextBox.textContent = "加载雅思语境例句中…";
  } else {
    contextBox.hidden = true;
    speak(entry.word, true);
  }

  stage.append(head, contextBox, meaning, paraphraseBox, exampleRow);
  recite.el = { head, contextBox, meaning, paraphraseBox, exampleRow };

  const actions = el("div", "actions");
  actions.append(btn("btn primary",
    entry.quiz === "context" ? "核对释义与同义替换" : "查看释义与同义替换", flipCard));

  const kbdHint = el("div", "kbd-hint", entry.quiz === "context"
    ? "先在心中读懂高亮词在句中的含义与逻辑 · 空格 / Enter 翻面"
    : "先主动回忆词义（不依赖例句）· 空格 / Enter 翻面");

  reciteCard.replaceChildren(meta, stage, actions, kbdHint);

  fetchCardContext(entry);
  const nextWord = recite.queue[recite.idx + 1]?.word;
  if (nextWord) {
    preloadTts(nextWord);
    prewarm(`ctx:${nextWord.toLowerCase()}`, `/api/recite/example?word=${encodeURIComponent(nextWord)}`);
  }
}

function fetchCardContext(entry) {
  const fallbackHead = () => {
    if (entry.quiz === "context") {
      recite.el.contextBox.hidden = true;
      recite.el.head.hidden = false;
    }
  };
  api(`/api/recite/example?word=${encodeURIComponent(entry.word)}`)
    .then((data) => {
      if (recite.entry !== entry) return;
      recite.example = data.example || "";
      if (data.synonyms?.length) recite.synonyms = data.synonyms;
      if (data.nuance) recite.nuance = data.nuance;
      if (recite.example) preloadTts(recite.example);

      if (entry.quiz === "context") {
        if (recite.example) {
          appendHighlighted(recite.el.contextBox, "", recite.example, entry.word);
          recite.el.contextBox.append(speakBtn(recite.example, true));
        } else {
          fallbackHead();
        }
      }
      if (recite.stage === "back") renderBackDetails();
    })
    .catch(() => { if (recite.entry === entry) fallbackHead(); });
}

function renderBackDetails() {
  const { paraphraseBox, exampleRow } = recite.el;
  paraphraseBox.replaceChildren();
  if (recite.synonyms.length) {
    const synList = el("div", "syn-list");
    recite.synonyms.forEach((syn) => synList.append(el("span", "syn-chip", `↔ ${syn}`)));
    paraphraseBox.append(synList);
  }
  if (recite.nuance) paraphraseBox.append(el("div", "nuance-note", recite.nuance));

  exampleRow.replaceChildren();
  if (recite.example && recite.entry.quiz !== "context") {
    const exSpan = el("span", "example");
    appendHighlighted(exSpan, "eg. ", recite.example, recite.entry.word);
    exampleRow.append(exSpan, speakBtn(recite.example, true));
  }
}

function flipCard() {
  if (recite.stage !== "front") return;
  recite.stage = "back";
  recite.el.head.hidden = false;
  recite.el.meaning.textContent = recite.entry.translation;
  renderBackDetails();

  const rateBtn = (rating, label, key) => {
    const b = btn(`btn rate rate-${rating}`, null, () => submitRating(rating));
    b.append(document.createTextNode(label), el("span", "keycap", key));
    return b;
  };
  reciteCard.querySelector(".actions").replaceChildren(
    rateBtn("forgot", "不认识", "1"),
    rateBtn("hard", "犹豫", "2"),
    rateBtn("easy", "秒懂", "3"),
  );
  reciteCard.querySelector(".kbd-hint").textContent =
    "1 / ← 不认识 · 2 / 空格 犹豫 · 3 / Enter 秒懂";
  speak(recite.example || recite.entry.word, true);
}

async function submitRating(rating) {
  if (recite.stage !== "back" || recite.busy) return;
  recite.busy = true;
  try {
    applySession(await api("/api/recite/answer", "POST", {
      word: recite.queue[recite.idx].word, rating, idx: recite.idx,
    }));
    renderRecite();
  } catch {
    await loadReciteSession();
  } finally {
    recite.busy = false;
  }
}

let resyncing = false;
async function resyncSession() {
  if (resyncing || mode !== "recite" || recite.busy || !recite.date) return;
  resyncing = true;
  try {
    const s = await api("/api/recite/session");
    if (mode !== "recite" || recite.busy) return;
    const sameDay = s.date === recite.date;
    if (sameDay && recite.stage === "back") return;
    if (sameDay && s.review === recite.review
        && s.queue.length === recite.queue.length && s.idx <= recite.idx) return;
    applySession(s);
    renderRecite();
  } catch { /* ignore while restarting */ } finally {
    resyncing = false;
  }
}

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") resyncSession();
});
window.addEventListener("focus", resyncSession);

function renderDone() {
  recite.stage = "done";
  const box = el("div", "hint");
  const bStart = recite.review ? 0 : Math.min(recite.batchStart || 0, recite.queue.length);
  const title = recite.review ? "语境重刷完成" : (bStart > 0 ? "加餐新词完成" : "今日词库完成");
  const c = recite.counts || {};
  box.append(
    el("span", "big", title),
    document.createTextNode(
      `共 ${Math.max(0, recite.queue.length - bStart)} 词 · 秒懂 ${c.easy || 0} · 犹豫 ${c.hard || 0} · 不认识 ${c.forgot || 0}`),
  );
  if (recite.reviewAvailable || recite.unseenCount > 0) {
    const actions = el("div", "done-actions");
    if (recite.reviewAvailable) actions.append(btn("btn primary", "语境重刷错词 →", loadReciteSession));
    if (recite.unseenCount > 0) actions.append(makeExtraNewBtn(!recite.reviewAvailable));
    box.append(actions);
  }
  reciteCard.replaceChildren(box);
}

/* ── Keyboard shortcuts ────────────────────────────────────────── */

const RATE_KEYS = { 1: "forgot", ArrowLeft: "forgot", 2: "hard", " ": "hard", 3: "easy", Enter: "easy", ArrowRight: "easy" };

document.addEventListener("keydown", (e) => {
  if (e.repeat || e.metaKey || e.ctrlKey || e.altKey || e.isComposing
      || mode !== "recite" || recite.idx >= recite.queue.length) return;
  if ((e.key === " " || e.key === "Enter") && e.target.closest?.(".tab, #themeBtn")) return;
  if (recite.stage === "front" && (e.key === " " || e.key === "Enter")) {
    e.preventDefault();
    flipCard();
  } else if (recite.stage === "back" && RATE_KEYS[e.key]) {
    e.preventDefault();
    submitRating(RATE_KEYS[e.key]);
  }
});

/* ── Add view ──────────────────────────────────────────────────── */

const [addWord, addZh, addSyns, addBtn, addFeedback] =
  ["#addWord", "#addZh", "#addSyns", "#addBtn", "#addFeedback"].map($);

async function submitWord() {
  const word = addWord.value.trim();
  const translation = addZh.value.trim();
  addFeedback.replaceChildren();
  if (!word || !translation) return addFeedback.append(el("div", "err", "请填写英文和释义"));

  addBtn.disabled = true;
  try {
    const r = await api("/api/words", "POST", { word, translation, synonyms: addSyns.value.trim() });
    if (r.duplicate) {
      addFeedback.append(
        el("div", "dup", "UNFAMILIAR"),
        el("div", "dup-word", r.word),
        el("div", "dup-zh", r.translation),
      );
    } else {
      addFeedback.append(el("div", "ok", `✓ 已记录到 Section ${r.section}`));
      addWord.value = addZh.value = addSyns.value = "";
      addWord.focus();
    }
  } catch (e) {
    addFeedback.append(el("div", "err", e instanceof TypeError ? "保存失败，请重试。" : e.message));
  } finally {
    addBtn.disabled = false;
  }
}

addBtn.addEventListener("click", submitWord);
[addWord, addZh, addSyns].forEach((i) =>
  i.addEventListener("keydown", (e) => e.key === "Enter" && submitWord()));

/* ── Words view ────────────────────────────────────────────────── */

const [wordsStats, wordsSearch, wordsList] = ["#wordsStats", "#wordsSearch", "#wordsList"].map($);
const wordsState = { items: [], stats: null, limit: 120 };

async function loadWordsView() {
  wordsList.replaceChildren(el("div", "hint", "加载词库中…"));
  try {
    const data = await api("/api/words");
    Object.assign(wordsState, { items: data.words || [], stats: data.stats || {}, limit: 120 });
    renderWordsStats();
    renderWordsList();
  } catch {
    wordsList.replaceChildren(el("div", "hint", "词库加载失败，请检查后端与数据目录。"));
  }
}

function renderWordsStats() {
  const s = wordsState.stats || {};
  wordsStats.replaceChildren(...[
    ["总词数", s.total ?? 0], ["已学习", s.learned ?? 0], ["今日到期", s.due ?? 0],
  ].map(([label, val]) => {
    const box = el("div", "stat-box");
    box.append(el("span", "stat-val", `${val}`), el("span", "stat-lbl", label));
    return box;
  }));
}

function renderWordsList() {
  const q = wordsSearch.value.trim().toLowerCase();
  const filtered = q ? wordsState.items.filter((item) =>
    item.word.toLowerCase().includes(q)
    || item.translation.toLowerCase().includes(q)
    || (item.synonyms || []).some((s) => s.toLowerCase().includes(q)),
  ) : wordsState.items;

  wordsList.replaceChildren();
  if (!filtered.length) return wordsList.append(el("div", "hint", "没有匹配的词条"));

  const slice = filtered.slice(0, wordsState.limit);
  slice.forEach((item) => wordsList.append(buildWordRow(item)));
  if (filtered.length > slice.length) {
    wordsList.append(btn("btn ghost", `加载更多（剩余 ${filtered.length - slice.length} 词）`, () => {
      wordsState.limit += 150;
      renderWordsList();
    }));
  }
}

function buildWordRow(item) {
  const row = el("div", "word-row");
  const main = el("div", "word-row-main");
  const meta = el("div", "word-row-meta");
  meta.append(el("span", "pill", `S${item.section}`));
  if (item.interval > 0) meta.append(el("span", "pill", `${item.interval}d`));
  meta.append(btn("mini-btn", "编辑", () => openWordEdit(row, item)));

  main.append(el("span", "word-row-en", item.word), speakBtn(item.word, true), el("span", "word-row-zh", item.translation), meta);
  row.append(main);
  if (item.synonyms?.length) row.append(el("div", "word-row-syns", `↔ ${item.synonyms.join(" · ")}`));
  return row;
}

function openWordEdit(row, item) {
  if (row.querySelector(".word-edit-form")) return;
  const toggleStatic = (hide) =>
    [".word-row-main", ".word-row-syns"].forEach((s) => { const n = row.querySelector(s); if (n) n.hidden = hide; });
  toggleStatic(true);

  const mkInp = (name, label, value, placeholder = "", spell = true) => {
    const i = el("input");
    i.name = name;
    i.setAttribute("aria-label", label);
    i.value = value;
    if (placeholder) i.placeholder = placeholder;
    if (!spell) i.spellcheck = false;
    return i;
  };
  const wInp = mkInp("edit_word", "编辑英文单词", item.word, "", false);
  const zInp = mkInp("edit_translation", "编辑中文释义", item.translation);
  const sInp = mkInp("edit_synonyms", "编辑同义替换", (item.synonyms || []).join(", "), "同义替换（逗号分隔）", false);
  const err = el("div", "word-edit-err");
  const form = el("div", "word-edit-form");

  const close = () => { form.remove(); toggleStatic(false); };
  const saveBtn = btn("mini-btn", "保存", async () => {
    err.textContent = "";
    saveBtn.disabled = true;
    try {
      const r = await api("/api/words", "PUT", {
        old_word: item.word, word: wInp.value.trim(), translation: zInp.value.trim(), synonyms: sInp.value.trim(),
      });
      Object.assign(item, { word: r.word, translation: r.translation, synonyms: r.synonyms || [], nuance: r.nuance || "" });
      row.replaceWith(buildWordRow(item));
    } catch (e) {
      err.textContent = e.message || "保存失败";
      saveBtn.disabled = false;
    }
  });
  [wInp, zInp, sInp].forEach((i) => i.addEventListener("keydown", (e) => {
    if (e.key === "Enter") saveBtn.click();
    else if (e.key === "Escape") close();
  }));

  form.append(wInp, zInp, sInp, saveBtn, btn("mini-btn", "取消", close), err);
  row.append(form);
  wInp.focus();
}

wordsSearch.addEventListener("input", () => { wordsState.limit = 120; renderWordsList(); });

/* ── Boot ──────────────────────────────────────────────────────── */

loadReciteSession();
