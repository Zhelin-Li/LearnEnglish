/* LearnEnglish — IELTS Reading 7.5+ Active Recall Frontend */

"use strict";

const $ = (sel) => document.querySelector(sel);

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

/* ── Theme ─────────────────────────────────────────────────────── */

const themeBtn = $("#themeBtn");

function applyTheme(mode) {
  document.documentElement.dataset.theme = mode;
  themeBtn.textContent = mode === "dark" ? "☾" : "☀";
  localStorage.setItem("theme", mode);
}

{
  const saved = localStorage.getItem("theme");
  const prefersDark = matchMedia("(prefers-color-scheme: dark)").matches;
  applyTheme(saved || (prefersDark ? "dark" : "light"));
}

themeBtn.addEventListener("click", () => {
  applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
});

/* ── TTS (Server Neural MP3 + Local Cache + Smart Offline Fallback) ── */

let currentAudio = null;
let speakSeq = 0;
let speakTimer = null;
const preloadedTts = new Set();
const preloadedCtx = new Set();

const NOVELTY_VOICES =
  /\b(albert|bad news|bahh|bells|boing|bubbles|cellos|fred|good news|jester|junior|kathy|organ|ralph|superstar|trinoids|whisper|wobble|zarvox)\b/i;

function pickEnglishVoice() {
  if (typeof speechSynthesis === "undefined") return null;
  const voices = speechSynthesis.getVoices() || [];
  const english = voices.filter(
    (v) => /^en([-_]|$)/i.test(v.lang) && !NOVELTY_VOICES.test(v.name),
  );
  if (!english.length) return null;
  const score = (v) => {
    let s = 0;
    if (/natural|neural|online/i.test(v.name)) s += 50;
    if (/google us english/i.test(v.name)) s += 40;
    if (/premium|enhanced|siri/i.test(v.name)) s += 30;
    if (/ava|andrew|jenny|aria|samantha|allison|alex|zira|daniel/i.test(v.name)) s += 20;
    if (/^en[-_]us$/i.test(v.lang)) s += 10;
    return s;
  };
  return english.sort((a, b) => score(b) - score(a))[0];
}

if (typeof speechSynthesis !== "undefined") {
  speechSynthesis.getVoices();
}

function stopSpeech() {
  if (speakTimer) {
    clearTimeout(speakTimer);
    speakTimer = null;
  }
  if (currentAudio) {
    currentAudio.onended = null;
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
    if (voice) {
      u.voice = voice;
      u.lang = voice.lang;
    } else {
      u.lang = "en-US";
    }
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

function preloadCardContext(word) {
  const norm = (word || "").trim();
  if (!norm || preloadedCtx.has(norm.toLowerCase())) return;
  if (preloadedCtx.size > 200) preloadedCtx.clear();
  preloadedCtx.add(norm.toLowerCase());
  fetch(`/api/recite/example?word=${encodeURIComponent(norm)}`).catch(() => {});
}

function preloadTts(text) {
  const norm = (text || "").trim().replace(/\s+/g, " ");
  if (!norm || preloadedTts.has(norm)) return;
  if (preloadedTts.size > 200) preloadedTts.clear();
  preloadedTts.add(norm);
  fetch(`/api/tts?text=${encodeURIComponent(norm)}`).catch(() => {});
}

function speak(text, requireActivation = false) {
  const norm = (text || "").trim().replace(/\s+/g, " ");
  if (!norm) return;
  if (requireActivation && navigator.userActivation
      && !navigator.userActivation.hasBeenActive) {
    preloadTts(norm);
    return;
  }

  const seq = ++speakSeq;
  stopSpeech();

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
  audio.play().catch((err) => {
    if (err && err.name === "NotAllowedError") return;
    fallback();
  });
}

function speakBtn(text) {
  const b = el("button", "speak", "🔊");
  b.type = "button";
  b.title = "朗读";
  b.setAttribute("aria-label", "朗读");
  b.addEventListener("click", () => speak(text));
  return b;
}

/* ── Tabs ──────────────────────────────────────────────────────── */

let mode = "recite";

function setMode(next) {
  if (next === mode) return;
  stopCardTimer();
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

/* ── API helpers ───────────────────────────────────────────────── */

async function api(path, options) {
  const resp = await fetch(path, options);
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(body.error || `HTTP ${resp.status}`);
  }
  return resp.json();
}

const post = (path, body) =>
  api(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

const put = (path, body) =>
  api(path, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

/* ── Sentence highlight helper ─────────────────────────────────── */

function splitWordMatches(sentence, word) {
  const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/\s+/g, "\\s+");
  const PH = "(?:\\.{2,}|…|\\bsb\\.?|\\bsth\\.?|\\boneself\\b|\\bone's\\b)";
  const trimmed = word
    .replace(new RegExp(`^(?:\\s*${PH}\\s*)+|(?:\\s*${PH}\\s*)+$`, "gi"), "")
    .trim() || word.trim();
  const parts = trimmed.split(new RegExp(`\\s*${PH}\\s*`, "i")).filter(Boolean);
  const gap = "(?:\\s+\\S+){1,5}\\s+";
  const left = /^[A-Za-z0-9]/.test(trimmed) ? "(?<![A-Za-z0-9])" : "";
  const right = /[A-Za-z0-9]$/.test(trimmed) ? "(?![A-Za-z0-9])" : "";
  const exactPat = parts.map(esc).join(gap);
  let matches = exactPat
    ? [...sentence.matchAll(new RegExp(`${left}${exactPat}${right}`, "gi"))]
    : [];

  if (!matches.length && parts.length) {
    const STOP = /^(?:the|and|for|from|with|into|onto|upon|over|out|off|not|are|was|were)$/i;
    const flexWord = (w, idx) => {
      if (idx === 0 && /^be$/i.test(w)) return "(?:be|am|is|are|was|were|been|being)";
      if (w.length >= 3 && /^[A-Za-z]+$/.test(w) && !STOP.test(w)) {
        const stem = w.replace(/(?:e|y)$/i, "");
        if (stem.length >= 3) return `${esc(stem)}[A-Za-z]{0,4}`;
      }
      return esc(w);
    };
    let tokenIdx = 0;
    const flexPat = parts
      .map((p) => p.trim().split(/\s+/).map((w) => flexWord(w, tokenIdx++)).join("\\s+"))
      .join(gap);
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

function appendHighlighted(targetEl, prefix, sentence, word, cls = "ctx-target") {
  targetEl.replaceChildren();
  if (prefix) targetEl.append(document.createTextNode(prefix));
  const segments = splitWordMatches(sentence, word);
  if (!segments) {
    targetEl.append(document.createTextNode(sentence));
    return;
  }
  for (const seg of segments) {
    targetEl.append(seg.matched ? el("span", cls, seg.text) : document.createTextNode(seg.text));
  }
}

/* ── Recite view (Active Recall + Context Blind-Read) ──────────── */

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
  missed: 0,
  counts: { easy: 0, hard: 0, forgot: 0 },
  busy: false,
  reload: false,
  stage: "front",   // front → back
  entry: null,
  example: "",
  synonyms: [],
  nuance: "",
  cardStartMs: 0,
  timerHandle: null,
  el: null,
};

function stopCardTimer() {
  if (recite.timerHandle) {
    clearInterval(recite.timerHandle);
    recite.timerHandle = null;
  }
}

function updateTimerBadge(badge) {
  const sec = (performance.now() - recite.cardStartMs) / 1000;
  badge.textContent = `${sec.toFixed(1)}s`;
  badge.className = "pill timer " + (sec < 1.5 ? "fast" : sec < 3.0 ? "slow" : "late");
}

async function loadReciteSession() {
  stopCardTimer();
  showReciteLoading();
  try {
    const s = await api("/api/recite/session");
    Object.assign(recite, {
      date: s.date || "",
      queue: s.queue,
      idx: s.idx,
      batchStart: s.batch_start ?? 0,
      review: s.review,
      reviewAvailable: Boolean(s.review_available),
      unseenCount: s.unseen_count ?? 0,
      extraBatch: s.extra_batch ?? 20,
      missed: s.missed,
      counts: s.counts || { easy: 0, hard: 0, forgot: 0 },
      busy: false,
      reload: false,
    });
    if (!recite.queue.length) return renderReciteEmpty();
    if (recite.idx >= recite.queue.length) return renderDone();
    renderCard();
  } catch {
    reciteCard.replaceChildren(el("div", "hint", "加载失败，请检查后端是否运行且数据目录已就绪。"));
  }
}

function showReciteLoading() {
  reciteCard.replaceChildren();
  const box = el("div", "loading");
  box.append(el("div", "bar"), el("div", "", "加载中…"));
  reciteCard.append(box);
}

async function loadExtraNewWords() {
  if (recite.busy) return;
  recite.busy = true;
  showReciteLoading();
  try {
    const s = await post("/api/recite/extra", { date: recite.date });
    Object.assign(recite, {
      date: s.date || recite.date,
      queue: s.queue,
      idx: s.idx,
      batchStart: s.batch_start ?? 0,
      review: s.review,
      reviewAvailable: Boolean(s.review_available),
      unseenCount: s.unseen_count ?? 0,
      extraBatch: s.extra_batch ?? 20,
      missed: s.missed,
      counts: s.counts || recite.counts,
      reload: false,
    });
    if (!recite.queue.length) return renderReciteEmpty();
    if (recite.idx >= recite.queue.length) return renderDone();
    renderCard();
  } catch {
    await loadReciteSession();
  } finally {
    recite.busy = false;
  }
}

function makeExtraNewBtn(primary = false) {
  const n = Math.min(recite.extraBatch || 20, recite.unseenCount || 0);
  const btn = el("button", `btn ${primary ? "primary" : "ghost"}`, `再学 ${n} 个新词 →`);
  btn.type = "button";
  btn.addEventListener("click", loadExtraNewWords);
  return btn;
}

function renderReciteEmpty() {
  stopCardTimer();
  recite.stage = "done";
  reciteCard.replaceChildren();
  const box = el("div", "hint");
  if (recite.review) {
    box.append(el("span", "big", "全部通关"));
    box.append(document.createTextNode("今天的不熟悉词已全部过完"));
  } else {
    box.append(el("span", "big", "今日暂无待背单词"));
    box.append(document.createTextNode("可以在「记录」中添加生词，或明天继续复习"));
  }
  if (recite.unseenCount > 0) {
    const actions = el("div", "done-actions");
    actions.append(makeExtraNewBtn(true));
    box.append(actions);
  }
  reciteCard.append(box);
}

function renderCard() {
  stopCardTimer();
  const entry = recite.queue[recite.idx];
  recite.entry = entry;
  recite.stage = "front";
  recite.example = "";
  recite.synonyms = Array.isArray(entry.synonyms) ? entry.synonyms : [];
  recite.nuance = entry.nuance || "";
  recite.cardStartMs = performance.now();
  reciteCard.replaceChildren();

  // meta row
  const bStart = recite.review ? 0 : Math.min(recite.batchStart || 0, recite.idx);
  const meta = el("div", "meta");
  meta.append(el("span", "", `${recite.idx - bStart + 1} / ${recite.queue.length - bStart}`));
  const pills = el("span", "pills");
  const timerPill = el("span", "pill timer fast", "0.0s");
  pills.append(timerPill);
  if (bStart > 0 && !recite.review) pills.append(el("span", "pill", "加餐"));
  if (entry.quiz === "context") pills.append(el("span", "pill", "语境盲读"));
  pills.append(el("span", "pill", `S${entry.section}`));
  meta.append(pills);
  reciteCard.append(meta);

  recite.timerHandle = setInterval(() => updateTimerBadge(timerPill), 100);

  // stage
  const stage = el("div", "stage");
  const head = el("div", "head");
  const contextBox = el("div", "context-sentence");
  const meaning = el("div", "meaning");
  const paraphraseBox = el("div", "paraphrase-box");
  const exampleRow = el("div", "example-row");

  if (entry.quiz === "context") {
    head.hidden = true;
    head.append(el("h2", "word", entry.word), speakBtn(entry.word));
    contextBox.textContent = "加载雅思语境例句中…";
    stage.append(head, contextBox, meaning, paraphraseBox, exampleRow);
  } else {
    head.append(el("h2", "word", entry.word), speakBtn(entry.word));
    contextBox.hidden = true;
    stage.append(head, contextBox, meaning, paraphraseBox, exampleRow);
    speak(entry.word, true);
  }

  recite.el = { head, contextBox, meaning, paraphraseBox, exampleRow, timerPill };
  reciteCard.append(stage);

  // actions
  const actions = el("div", "actions");
  const flipBtn = el("button", "btn primary",
    entry.quiz === "context" ? "核对释义与同义替换" : "查看释义与同义替换");
  flipBtn.type = "button";
  flipBtn.addEventListener("click", flipCard);
  actions.append(flipBtn);
  reciteCard.append(actions);

  reciteCard.append(el("div", "kbd-hint",
    entry.quiz === "context"
      ? "先在心中读懂高亮词在句中的含义与逻辑 · 空格 / Enter 翻面"
      : "1.5 秒内主动回忆词义（不依赖例句）· 空格 / Enter 翻面"));

  fetchCardContext(entry);
  const nextWord = recite.queue[recite.idx + 1]?.word;
  preloadTts(nextWord);
  preloadCardContext(nextWord);
}

function fetchCardContext(entry) {
  const wordAtFetch = entry.word;
  api(`/api/recite/example?word=${encodeURIComponent(entry.word)}`)
    .then((data) => {
      if (recite.entry?.word !== wordAtFetch) return;
      recite.example = data.example || "";
      if (Array.isArray(data.synonyms) && data.synonyms.length) {
        recite.synonyms = data.synonyms;
      }
      if (data.nuance) recite.nuance = data.nuance;
      if (recite.example) preloadTts(recite.example);

      if (entry.quiz === "context" && recite.stage === "front") {
        if (recite.example) {
          appendHighlighted(recite.el.contextBox, "", recite.example, entry.word);
          const spk = speakBtn(recite.example);
          spk.classList.add("small");
          recite.el.contextBox.append(spk);
        } else {
          // Offline / no example fallback: reveal bare word
          recite.el.contextBox.hidden = true;
          recite.el.head.hidden = false;
        }
      } else if (recite.stage === "back") {
        renderBackDetails();
      }
    })
    .catch(() => {
      if (recite.entry?.word !== wordAtFetch) return;
      if (entry.quiz === "context" && recite.stage === "front") {
        recite.el.contextBox.hidden = true;
        recite.el.head.hidden = false;
      }
    });
}

function renderBackDetails() {
  const { paraphraseBox, exampleRow } = recite.el;
  paraphraseBox.replaceChildren();

  if (recite.synonyms.length) {
    const synList = el("div", "syn-list");
    for (const syn of recite.synonyms) {
      synList.append(el("span", "syn-chip", `↔ ${syn}`));
    }
    paraphraseBox.append(synList);
  }
  if (recite.nuance) {
    paraphraseBox.append(el("div", "nuance-note", recite.nuance));
  }

  exampleRow.replaceChildren();
  if (recite.example && recite.entry.quiz !== "context") {
    const exSpan = el("span", "example");
    appendHighlighted(exSpan, "eg. ", recite.example, recite.entry.word, "ctx-target");
    const spk = speakBtn(recite.example);
    spk.classList.add("small");
    exampleRow.append(exSpan, spk);
  }
}

function flipCard() {
  if (recite.stage !== "front") return;
  recite.stage = "back";
  stopCardTimer();
  updateTimerBadge(recite.el.timerPill);

  const entry = recite.entry;
  recite.el.head.hidden = false;
  recite.el.meaning.textContent = entry.translation;
  renderBackDetails();

  const actions = reciteCard.querySelector(".actions");
  actions.replaceChildren(
    makeRateBtn("forgot", "不认识", "1"),
    makeRateBtn("hard", "犹豫", "2"),
    makeRateBtn("easy", "秒懂", "3"),
  );
  reciteCard.querySelector(".kbd-hint").textContent =
    "1 / ← 不认识 · 2 / 空格 犹豫 · 3 / Enter 秒懂";

  if (recite.example) speak(recite.example, true);
  else speak(entry.word, true);
}

function makeRateBtn(rating, label, keyText) {
  const btn = el("button", `btn rate rate-${rating}`);
  btn.type = "button";
  btn.append(document.createTextNode(label), el("span", "keycap", keyText));
  btn.addEventListener("click", () => submitRating(rating));
  return btn;
}

async function submitRating(rating) {
  if (recite.stage !== "back" || recite.busy) return;
  recite.busy = true;
  const entry = recite.queue[recite.idx];
  try {
    const r = await post("/api/recite/answer", {
      word: entry.word,
      rating,
      idx: recite.idx,
    });
    recite.idx = r.idx;
    if (r.batch_start != null) recite.batchStart = r.batch_start;
    recite.missed = r.missed;
    recite.counts = r.counts || recite.counts;
    recite.reviewAvailable = Boolean(r.review_available);
    if (r.unseen_count != null) recite.unseenCount = r.unseen_count;
    if (r.extra_batch != null) recite.extraBatch = r.extra_batch;
    recite.idx < recite.queue.length ? renderCard() : renderDone();
  } catch {
    recite.reload = true;
    await loadReciteSession();
  } finally {
    recite.busy = false;
  }
}

async function resyncSession() {
  if (mode !== "recite" || recite.busy || !recite.date) return;
  try {
    const s = await api("/api/recite/session");
    const sameDay = s.date === recite.date;
    if (sameDay && recite.stage === "back") return;
    if (sameDay && s.review === recite.review
        && s.queue.length === recite.queue.length && s.idx <= recite.idx) {
      return;
    }
    Object.assign(recite, {
      date: s.date || recite.date,
      queue: s.queue,
      idx: s.idx,
      batchStart: s.batch_start ?? 0,
      review: s.review,
      reviewAvailable: Boolean(s.review_available),
      unseenCount: s.unseen_count ?? recite.unseenCount,
      extraBatch: s.extra_batch ?? recite.extraBatch,
      missed: s.missed,
      counts: s.counts || recite.counts,
    });
    if (!s.queue.length) renderReciteEmpty();
    else if (s.idx >= s.queue.length) renderDone();
    else renderCard();
  } catch { /* ignore while restarting */ }
}

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") resyncSession();
});
window.addEventListener("focus", resyncSession);

function renderDone() {
  stopCardTimer();
  recite.stage = "done";
  reciteCard.replaceChildren();
  const box = el("div", "hint");
  const bStart = recite.review ? 0 : Math.min(recite.batchStart || 0, recite.queue.length);
  const batchTotal = Math.max(0, recite.queue.length - bStart);
  const title = recite.review
    ? "语境重刷完成"
    : (bStart > 0 ? "加餐新词完成" : "今日词库完成");
  box.append(el("span", "big", title));
  const c = recite.counts || { easy: 0, hard: 0, forgot: recite.missed };
  box.append(document.createTextNode(
    `共 ${batchTotal} 词 · 秒懂 ${c.easy || 0} · 犹豫 ${c.hard || 0} · 不认识 ${c.forgot || 0}`));
  if (recite.reviewAvailable || recite.unseenCount > 0) {
    const actions = el("div", "done-actions");
    if (recite.reviewAvailable) {
      const retryBtn = el("button", "btn primary", "语境重刷错词 →");
      retryBtn.type = "button";
      retryBtn.addEventListener("click", loadReciteSession);
      actions.append(retryBtn);
    }
    if (recite.unseenCount > 0) {
      actions.append(makeExtraNewBtn(!recite.reviewAvailable));
    }
    box.append(actions);
  }
  reciteCard.append(box);
}

/* ── Recite keyboard shortcuts ─────────────────────────────────── */

document.addEventListener("keydown", (e) => {
  if (e.repeat) return;
  if (mode !== "recite" || !recite.queue.length ||
      recite.idx >= recite.queue.length) return;
  if (recite.stage === "front" && (e.key === " " || e.key === "Enter")) {
    e.preventDefault();
    flipCard();
  } else if (recite.stage === "back") {
    if (e.key === "1" || e.key === "ArrowLeft") {
      e.preventDefault();
      submitRating("forgot");
    } else if (e.key === "2" || e.key === " ") {
      e.preventDefault();
      submitRating("hard");
    } else if (e.key === "3" || e.key === "Enter" || e.key === "ArrowRight") {
      e.preventDefault();
      submitRating("easy");
    }
  }
});

/* ── Add view ──────────────────────────────────────────────────── */

const addWord = $("#addWord");
const addZh = $("#addZh");
const addSyns = $("#addSyns");
const addBtn = $("#addBtn");
const addFeedback = $("#addFeedback");

async function submitWord() {
  const word = addWord.value.trim();
  const translation = addZh.value.trim();
  const synonyms = addSyns.value.trim();
  addFeedback.replaceChildren();

  if (!word || !translation) {
    addFeedback.append(el("div", "err", "请填写英文和释义"));
    return;
  }

  addBtn.disabled = true;
  try {
    const r = await post("/api/words", { word, translation, synonyms });
    if (r.duplicate) {
      addFeedback.append(
        el("div", "dup", "UNFAMILIAR"),
        el("div", "dup-word", r.word),
        el("div", "dup-zh", r.translation),
      );
    } else {
      addFeedback.append(el("div", "ok", `✓ 已记录到 Section ${r.section}`));
      addWord.value = "";
      addZh.value = "";
      addSyns.value = "";
      addWord.focus();
    }
  } catch (e) {
    addFeedback.append(el("div", "err",
      e instanceof TypeError ? "保存失败，请重试。" : e.message));
  } finally {
    addBtn.disabled = false;
  }
}

addBtn.addEventListener("click", submitWord);
[addWord, addZh, addSyns].forEach((i) =>
  i.addEventListener("keydown", (e) => e.key === "Enter" && submitWord()));

/* ── Words view (search, stats, inline edit + paraphrases) ─────── */

const wordsStats = $("#wordsStats");
const wordsSearch = $("#wordsSearch");
const wordsList = $("#wordsList");

const wordsState = {
  items: [],
  stats: null,
  limit: 120,
};

async function loadWordsView() {
  wordsList.replaceChildren(el("div", "hint", "加载词库中…"));
  try {
    const data = await api("/api/words");
    wordsState.items = data.words || [];
    wordsState.stats = data.stats || {};
    wordsState.limit = 120;
    renderWordsStats();
    renderWordsList();
  } catch {
    wordsList.replaceChildren(el("div", "hint", "词库加载失败，请检查后端与数据目录。"));
  }
}

function renderWordsStats() {
  const s = wordsState.stats || {};
  wordsStats.replaceChildren();
  const defs = [
    ["总词数", `${s.total ?? 0}`],
    ["已学习", `${s.learned ?? 0}`],
    ["今日到期", `${s.due ?? 0}`],
  ];
  for (const [label, val] of defs) {
    const box = el("div", "stat-box");
    box.append(
      el("span", "stat-val", val),
      el("span", "stat-lbl", label),
    );
    wordsStats.append(box);
  }
}

function renderWordsList() {
  const q = wordsSearch.value.trim().toLowerCase();
  const filtered = wordsState.items.filter((item) => {
    if (!q) return true;
    const synMatch = (item.synonyms || []).some((s) => s.toLowerCase().includes(q));
    return (
      item.word.toLowerCase().includes(q)
      || item.translation.toLowerCase().includes(q)
      || synMatch
    );
  });

  wordsList.replaceChildren();
  if (!filtered.length) {
    wordsList.append(el("div", "hint", "没有匹配的词条"));
    return;
  }

  const slice = filtered.slice(0, wordsState.limit);
  for (const item of slice) {
    wordsList.append(buildWordRow(item));
  }
  if (filtered.length > slice.length) {
    const more = el("button", "btn ghost", `加载更多（剩余 ${filtered.length - slice.length} 词）`);
    more.type = "button";
    more.addEventListener("click", () => {
      wordsState.limit += 150;
      renderWordsList();
    });
    wordsList.append(more);
  }
}

function buildWordRow(item) {
  const row = el("div", "word-row");
  const main = el("div", "word-row-main");
  const spk = speakBtn(item.word);
  spk.classList.add("small");
  const en = el("span", "word-row-en", item.word);
  const zh = el("span", "word-row-zh", item.translation);
  const meta = el("div", "word-row-meta");
  meta.append(el("span", "pill", `S${item.section}`));
  if (item.interval > 0) meta.append(el("span", "pill", `${item.interval}d`));

  const editBtn = el("button", "mini-btn", "编辑");
  editBtn.type = "button";
  editBtn.addEventListener("click", () => openWordEdit(row, item));
  meta.append(editBtn);

  main.append(en, spk, zh, meta);
  row.append(main);
  if (item.synonyms && item.synonyms.length) {
    row.append(el("div", "word-row-syns", `↔ ${item.synonyms.join(" · ")}`));
  }
  return row;
}

function openWordEdit(row, item) {
  if (row.querySelector(".word-edit-form")) return;
  const main = row.querySelector(".word-row-main");
  const synsLine = row.querySelector(".word-row-syns");
  if (main) main.hidden = true;
  if (synsLine) synsLine.hidden = true;

  const form = el("div", "word-edit-form");
  const wInp = el("input");
  wInp.name = "edit_word";
  wInp.setAttribute("aria-label", "编辑英文单词");
  wInp.value = item.word;
  wInp.spellcheck = false;

  const zInp = el("input");
  zInp.name = "edit_translation";
  zInp.setAttribute("aria-label", "编辑中文释义");
  zInp.value = item.translation;

  const sInp = el("input");
  sInp.name = "edit_synonyms";
  sInp.setAttribute("aria-label", "编辑同义替换");
  sInp.placeholder = "同义替换（逗号分隔）";
  sInp.value = (item.synonyms || []).join(", ");
  sInp.spellcheck = false;

  const saveBtn = el("button", "mini-btn", "保存");
  saveBtn.type = "button";
  const cancelBtn = el("button", "mini-btn", "取消");
  cancelBtn.type = "button";
  const err = el("div", "word-edit-err");

  const closeEdit = () => {
    form.remove();
    if (main) main.hidden = false;
    if (synsLine) synsLine.hidden = false;
  };
  cancelBtn.addEventListener("click", closeEdit);

  const doSave = async () => {
    err.textContent = "";
    saveBtn.disabled = true;
    try {
      const r = await put("/api/words", {
        old_word: item.word,
        word: wInp.value.trim(),
        translation: zInp.value.trim(),
        synonyms: sInp.value.trim(),
      });
      item.word = r.word;
      item.translation = r.translation;
      item.synonyms = r.synonyms || [];
      item.nuance = r.nuance || "";
      row.replaceWith(buildWordRow(item));
    } catch (e) {
      err.textContent = e.message || "保存失败";
      saveBtn.disabled = false;
    }
  };
  saveBtn.addEventListener("click", doSave);
  [wInp, zInp, sInp].forEach((inp) =>
    inp.addEventListener("keydown", (e) => {
      if (e.key === "Enter") doSave();
      else if (e.key === "Escape") closeEdit();
    }));

  form.append(wInp, zInp, sInp, saveBtn, cancelBtn, err);
  row.append(form);
  wInp.focus();
}

wordsSearch.addEventListener("input", () => {
  wordsState.limit = 120;
  renderWordsList();
});

/* ── Boot ──────────────────────────────────────────────────────── */

loadReciteSession();
