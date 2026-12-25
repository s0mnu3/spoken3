import { AudioEngine } from "./audio.js";
import { SessionSocket } from "./ws-client.js";

const $ = (id) => document.getElementById(id);

const state = {
  config: null,
  selectedEngine: "deepseek",
  selectedScenario: "casual_chat",
  selectedDifficulty: "intermediate",
  selectedCoach: "deepseek",
  continuous: true,
  blindMode: false,

  // Active session state
  inSession: false,
  nativeAudio: false,
  sessionState: "idle", // connecting | listening | thinking | speaking | paused
  micPaused: false,
  wasPausedBeforeSheet: false,

  // Conversation messages: [{ id, role, text, final }]
  messages: [],
  interimUserId: null,

  // Active sheet targets
  repeatTargetText: "",
  polishTargetText: "",
  polishData: null,
};

const audio = new AudioEngine();
let socket = null;
let toastTimer = null;

/* ==================== INITIALIZATION ==================== */

async function init() {
  registerServiceWorker();
  bindEvents();
  await loadConfig();
}

function registerServiceWorker() {
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
}

async function loadConfig() {
  try {
    const resp = await fetch("/api/config");
    const data = await resp.json();
    state.config = data;

    // Pick first configured engine automatically (prefer gemini -> qwen -> deepseek)
    const order = ["gemini", "qwen", "deepseek"];
    const firstReady = order.find((k) => data.engines?.[k]?.configured);
    state.selectedEngine = firstReady || "gemini";

    // Pick default coach (prefer deepseek -> qwen -> gemini)
    const coachOrder = ["deepseek", "qwen", "gemini"];
    const firstCoach = coachOrder.find((k) => data.engines?.[k]?.configured);
    state.selectedCoach = firstCoach || "deepseek";

    renderLobby();
  } catch (err) {
    showToast("加载配置失败，请确认后端已启动");
  }
}

function renderLobby() {
  const { engines, scenarios, difficulties } = state.config;

  // Engines
  const engineWrap = $("engine-cards");
  engineWrap.innerHTML = "";
  for (const key of ["gemini", "qwen", "deepseek"]) {
    const eng = engines[key];
    if (!eng) continue;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `engine-card ${state.selectedEngine === key ? "active" : ""}`;
    btn.innerHTML = `
      <div class="eng-name">
        <span class="eng-status-dot ${eng.configured ? "ok" : "missing"}"></span>
        <span>${eng.label}</span>
      </div>
      <div class="eng-tag">${eng.configured ? eng.tag : "未配置 Key"}</div>
    `;
    btn.onclick = () => {
      state.selectedEngine = key;
      renderLobby();
    };
    engineWrap.appendChild(btn);
  }

  // Difficulties
  const diffWrap = $("difficulty-pills");
  diffWrap.innerHTML = "";
  for (const d of difficulties) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `pill ${state.selectedDifficulty === d.id ? "active" : ""}`;
    btn.textContent = d.label;
    btn.onclick = () => {
      state.selectedDifficulty = d.id;
      renderLobby();
    };
    diffWrap.appendChild(btn);
  }

  // Scenarios
  const scWrap = $("scenario-grid");
  scWrap.innerHTML = "";
  for (const s of scenarios) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `scenario-card ${state.selectedScenario === s.id ? "active" : ""}`;
    btn.innerHTML = `
      <span class="scenario-icon">${s.icon}</span>
      <div>
        <div class="scenario-name">${s.title}</div>
        <div class="scenario-sub">${s.subtitle}</div>
      </div>
    `;
    btn.onclick = () => {
      state.selectedScenario = s.id;
      renderLobby();
    };
    scWrap.appendChild(btn);
  }

  // Coach pills
  document.querySelectorAll("#coach-pills .pill").forEach((el) => {
    el.classList.toggle("active", el.dataset.coach === state.selectedCoach);
  });
  $("sheet-coach-select").value = state.selectedCoach;
}

/* ==================== UI EVENT BINDING ==================== */

function bindEvents() {
  $("toggle-continuous").addEventListener("change", (e) => {
    state.continuous = e.target.checked;
  });

  document.querySelectorAll("#coach-pills .pill").forEach((el) => {
    el.addEventListener("click", () => {
      state.selectedCoach = el.dataset.coach;
      $("sheet-coach-select").value = state.selectedCoach;
      renderLobby();
    });
  });

  $("btn-start-session").addEventListener("click", startSession);
  $("btn-end-session").addEventListener("click", endSession);

  $("btn-main-mic").addEventListener("click", handleMainMicTap);
  $("btn-quick-repeat").addEventListener("click", () => {
    const lastAi = [...state.messages].reverse().find((m) => m.role === "assistant" && m.text.trim());
    if (!lastAi) {
      showToast("还没有可复读的 AI 发言");
      return;
    }
    openRepeatSheet(lastAi.text);
  });

  $("btn-quick-polish").addEventListener("click", () => {
    const lastUser = [...state.messages].reverse().find((m) => m.role === "user" && m.text.trim());
    if (!lastUser) {
      showToast("你还没有发言，先说一句英语试试吧");
      return;
    }
    openPolishSheet(lastUser.text);
  });

  $("btn-toggle-blind").addEventListener("click", () => {
    state.blindMode = !state.blindMode;
    $("transcript-list").classList.toggle("blind-mode", state.blindMode);
    $("btn-toggle-blind").classList.toggle("active", state.blindMode);
    showToast(state.blindMode ? "已开启盲听模式（点击 AI 气泡可查看字幕）" : "已关闭盲听模式");
  });

  $("btn-toggle-text-bar").addEventListener("click", () => {
    $("text-input-bar").classList.toggle("hidden");
    if (!$("text-input-bar").classList.contains("hidden")) {
      $("text-message-input").focus();
    }
  });

  $("btn-send-text").addEventListener("click", sendTypedMessage);
  $("text-message-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      sendTypedMessage();
    }
  });

  // Repeat sheet actions
  $("btn-close-repeat").addEventListener("click", closeRepeatSheet);
  $("repeat-sheet-backdrop").addEventListener("click", (e) => {
    if (e.target === $("repeat-sheet-backdrop")) closeRepeatSheet();
  });
  $("btn-repeat-normal").addEventListener("click", () => {
    playTtsSentence(state.repeatTargetText, 1.0);
  });
  $("btn-repeat-slow").addEventListener("click", () => {
    playTtsSentence(state.repeatTargetText, 0.76);
  });
  $("btn-repeat-shadow-ai").addEventListener("click", () => {
    const target = state.repeatTargetText;
    closeRepeatSheet(true); // resume mic right away so AI can listen to user shadowing
    if (socket && target) {
      audio.flushPlayback();
      socket.send({
        type: "repeat_shadow",
        text: target,
        slow: true,
        with_feedback: true,
      });
      showToast("AI 正在慢速重读，读完后请直接跟读");
    }
  });

  // Polish sheet actions
  $("btn-close-polish").addEventListener("click", closePolishSheet);
  $("polish-sheet-backdrop").addEventListener("click", (e) => {
    if (e.target === $("polish-sheet-backdrop")) closePolishSheet();
  });
  $("sheet-coach-select").addEventListener("change", (e) => {
    state.selectedCoach = e.target.value;
    if (state.polishTargetText) {
      fetchPolish(state.polishTargetText);
    }
  });

  document.querySelectorAll(".mini-play-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (!state.polishData) return;
      const key = btn.dataset.target;
      const speed = parseFloat(btn.dataset.speed || "1.0");
      const text = state.polishData?.[key]?.en;
      if (text) playTtsSentence(text, speed);
    });
  });

  // Help modal
  $("btn-open-tips").addEventListener("click", () => $("tips-backdrop").classList.remove("hidden"));
  $("btn-close-tips").addEventListener("click", () => $("tips-backdrop").classList.add("hidden"));
  $("tips-backdrop").addEventListener("click", (e) => {
    if (e.target === $("tips-backdrop")) $("tips-backdrop").classList.add("hidden");
  });
}

/* ==================== SESSION LIFECYCLE ==================== */

async function startSession() {
  const engMeta = state.config?.engines?.[state.selectedEngine];
  if (engMeta && !engMeta.configured) {
    showToast(`尚未在 .env 中配置 ${engMeta.label} 的 API Key`);
    return;
  }

  // Unlock browser audio context on direct user gesture (required on mobile Chrome)
  await audio.ensurePlayContext();
  await audio.requestWakeLock();

  state.inSession = true;
  state.messages = [];
  state.micPaused = false;
  state.nativeAudio = Boolean(engMeta?.native_audio);

  const preset = state.config?.scenarios?.find((s) => s.id === state.selectedScenario);
  $("chat-scenario-title").textContent = preset ? `${preset.icon} ${preset.title}` : "英语对话";
  $("chat-engine-badge").textContent = engMeta?.label || state.selectedEngine;
  renderTranscripts();

  // Switch screens
  $("lobby-view").classList.remove("view-active");
  $("chat-view").classList.add("view-active");
  setSessionState("connecting");

  // Setup DeepSeek continuous auto-listen callback when MP3 queue finishes
  audio.onMp3Drain = () => {
    if (!state.inSession || state.nativeAudio) return;
    if (state.continuous && !state.micPaused) {
      setSessionState("listening");
      startDeepSeekListening();
    } else if (!state.continuous) {
      setSessionState("paused");
    }
  };

  socket = new SessionSocket({
    onMessage: handleServerMessage,
    onClose: () => {
      if (state.inSession) {
        showToast("与后端连接已断开");
        setSessionState("paused");
      }
    },
  });

  try {
    await socket.connect();
  } catch (err) {
    showToast(err.message || "连接失败");
    endSession();
    return;
  }

  // For native audio engines (Gemini / Qwen), open mic PCM stream immediately
  if (state.nativeAudio) {
    try {
      await audio.startPcmCapture((b64Chunk) => {
        if (!state.micPaused && socket) {
          socket.send({ type: "audio_chunk", data: b64Chunk });
        }
      });
      if (!state.continuous) {
        state.micPaused = true;
        audio.setMicMuted(true);
      }
    } catch (err) {
      showToast(err.message || "无法启动麦克风");
      endSession();
      return;
    }
  }

  socket.send({
    type: "start",
    engine: state.selectedEngine,
    scenario_id: state.selectedScenario,
    custom_scenario: $("custom-scenario-input").value.trim(),
    difficulty: state.selectedDifficulty,
    continuous: state.continuous,
  });
}

function endSession() {
  state.inSession = false;
  audio.onMp3Drain = null;
  audio.stopAll();
  if (socket) {
    socket.close();
    socket = null;
  }
  closeRepeatSheet(false);
  closePolishSheet(false);
  $("chat-view").classList.remove("view-active");
  $("lobby-view").classList.add("view-active");
}

function handleServerMessage(msg) {
  switch (msg.type) {
    case "ready":
      state.nativeAudio = Boolean(msg.native_audio);
      if (state.nativeAudio && state.continuous) {
        setSessionState("listening");
      }
      break;

    case "status":
      if (!state.micPaused || msg.state === "paused") {
        setSessionState(msg.state);
      }
      break;

    case "transcript":
      upsertTranscript(msg);
      break;

    case "audio_pcm":
      audio.enqueuePcm16(msg.data, msg.sample_rate || 24000);
      break;

    case "audio_mp3":
      // Pause speech recognition while AI speaks in DeepSeek mode to prevent speaker echo
      audio.stopSpeechRecognition();
      audio.enqueueMp3Base64(msg.data);
      break;

    case "interrupted":
      audio.flushPlayback();
      break;

    case "turn_done":
      if (!state.nativeAudio && !audio.isPlayingAudio()) {
        if (state.continuous && !state.micPaused) {
          setSessionState("listening");
          startDeepSeekListening();
        }
      }
      break;

    case "error":
      showToast(msg.message || "发生错误");
      break;
  }
}

/* ==================== DEEPSEEK CONTINUOUS RECOGNITION ==================== */

function startDeepSeekListening() {
  if (!state.inSession || state.nativeAudio || state.micPaused) return;
  if (audio.isPlayingAudio()) return;

  const ok = audio.startSpeechRecognition({
    onInterim: (text) => {
      if (!state.interimUserId) {
        state.interimUserId = `u-${Date.now()}`;
      }
      upsertTranscript({
        id: state.interimUserId,
        role: "user",
        text,
        delta: false,
        final: false,
      });
    },
    onFinal: (text) => {
      const id = state.interimUserId || `u-${Date.now()}`;
      state.interimUserId = null;
      upsertTranscript({
        id,
        role: "user",
        text,
        delta: false,
        final: true,
      });
      if (socket) {
        socket.send({ type: "user_text", text });
      }
    },
    onError: (errMsg) => {
      showToast(errMsg);
      $("text-input-bar").classList.remove("hidden");
    },
  });

  if (ok) {
    setSessionState("listening");
  }
}

/* ==================== MAIN MIC / PAUSE / INTERRUPT BUTTON ==================== */

function handleMainMicTap() {
  if (!state.inSession) return;

  // If AI is currently speaking, tapping main button interrupts immediately & listens
  if (state.sessionState === "speaking" || audio.isPlayingAudio()) {
    audio.flushPlayback();
    socket?.send({ type: "interrupt" });
    setMicPaused(false);
    if (!state.nativeAudio) {
      startDeepSeekListening();
    }
    showToast("已打断，请继续说");
    return;
  }

  // Toggle mic pause / resume
  setMicPaused(!state.micPaused);
}

function setMicPaused(paused) {
  state.micPaused = paused;
  if (state.nativeAudio) {
    audio.setMicMuted(paused);
    socket?.send({ type: "pause_mic", paused });
  } else {
    if (paused) {
      audio.stopSpeechRecognition();
    } else if (!audio.isPlayingAudio()) {
      startDeepSeekListening();
    }
  }
  setSessionState(paused ? "paused" : "listening");
}

function setSessionState(next) {
  state.sessionState = next;
  const dot = $("status-dot");
  const statusText = $("chat-status-text");
  const wave = $("voice-wave");
  const micBtn = $("btn-main-mic");
  const micIcon = $("main-mic-icon");
  const dockHint = $("dock-hint");

  dot.className = `status-dot ${next}`;
  wave.className = `voice-wave ${next}`;
  micBtn.className = `main-mic-btn ${next}`;

  const labels = {
    connecting: "连接中...",
    listening: state.continuous ? "持续聆听中" : "正在收音",
    thinking: "AI 思考中...",
    speaking: "AI 正在回复",
    paused: "已暂停收音",
    idle: "已停止",
  };
  statusText.textContent = labels[next] || next;

  if (next === "paused") {
    micIcon.textContent = "🎙️";
    dockHint.textContent = "收音已暂停 · 点击中间按钮继续对话";
  } else if (next === "speaking") {
    micIcon.textContent = "⏹️";
    dockHint.textContent = state.nativeAudio
      ? "AI 正在说话 · 直接开口或点中间按钮可打断"
      : "AI 正在回复 · 点击中间按钮可随时打断";
  } else if (next === "thinking") {
    micIcon.textContent = "⏳";
    dockHint.textContent = "正在组织地道英语回复...";
  } else if (next === "connecting") {
    micIcon.textContent = "⏳";
    dockHint.textContent = "正在建立语音连接...";
  } else {
    micIcon.textContent = "⏸️";
    dockHint.textContent = state.continuous
      ? "沉浸持续对话中 · 请直接开口说英语"
      : "正在收音 · 说完将自动发送";
  }
}

/* ==================== TRANSCRIPT STREAM ==================== */

function upsertTranscript({ id, role, text, delta, final }) {
  if (!text) return;
  let item = state.messages.find((m) => m.id === id);
  if (!item) {
    item = { id, role, text: "", final: false };
    state.messages.push(item);
  }
  if (delta) {
    item.text += text;
  } else {
    item.text = text;
  }
  item.final = Boolean(final);
  renderTranscripts();
}

function renderTranscripts() {
  const list = $("transcript-list");
  if (state.messages.length === 0) {
    list.innerHTML = `<div class="empty-hint">对话即将开始，点 AI 气泡可复读跟读，点自己气泡可优化表达</div>`;
    return;
  }

  list.innerHTML = "";
  for (const msg of state.messages) {
    const row = document.createElement("div");
    row.className = `msg-row ${msg.role} ${msg.final ? "" : "interim"}`;

    const bubble = document.createElement("div");
    bubble.className = "msg-bubble";

    const textEl = document.createElement("div");
    textEl.className = "msg-text";
    textEl.textContent = msg.text;
    bubble.appendChild(textEl);

    bubble.onclick = () => {
      if (msg.role === "assistant") {
        if (state.blindMode && !bubble.classList.contains("revealed")) {
          bubble.classList.add("revealed");
          return;
        }
        openRepeatSheet(msg.text);
      } else {
        openPolishSheet(msg.text);
      }
    };

    row.appendChild(bubble);

    if (msg.final && msg.text.trim()) {
      const chips = document.createElement("div");
      chips.className = "msg-chips";
      if (msg.role === "assistant") {
        const btnSlow = document.createElement("button");
        btnSlow.className = "chip-btn";
        btnSlow.textContent = "🐢 慢速复读";
        btnSlow.onclick = (e) => {
          e.stopPropagation();
          playTtsSentence(msg.text, 0.76);
        };

        const btnShadow = document.createElement("button");
        btnShadow.className = "chip-btn";
        btnShadow.textContent = "🎯 跟读";
        btnShadow.onclick = (e) => {
          e.stopPropagation();
          openRepeatSheet(msg.text);
        };

        chips.appendChild(btnSlow);
        chips.appendChild(btnShadow);
      } else {
        const btnPolish = document.createElement("button");
        btnPolish.className = "chip-btn polish";
        btnPolish.textContent = "✨ 优化这句话";
        btnPolish.onclick = (e) => {
          e.stopPropagation();
          openPolishSheet(msg.text);
        };
        chips.appendChild(btnPolish);
      }
      row.appendChild(chips);
    }

    list.appendChild(row);
  }

  list.scrollTop = list.scrollHeight;
}

function sendTypedMessage() {
  const input = $("text-message-input");
  const text = input.value.trim();
  if (!text || !socket) return;
  input.value = "";

  upsertTranscript({
    id: `txt-${Date.now()}`,
    role: "user",
    text,
    delta: false,
    final: true,
  });
  socket.send({ type: "user_text", text });
}

/* ==================== REPEAT & SHADOWING SHEET ==================== */

function openRepeatSheet(text) {
  state.repeatTargetText = text;
  state.wasPausedBeforeSheet = state.micPaused;
  if (state.inSession && !state.micPaused) {
    setMicPaused(true);
  }
  $("repeat-target-text").textContent = text;
  $("repeat-sheet-backdrop").classList.remove("hidden");
}

function closeRepeatSheet(forceResume = null) {
  audio.stopPreview();
  $("repeat-sheet-backdrop").classList.add("hidden");
  if (!state.inSession) return;
  if (forceResume === true) {
    setMicPaused(false);
  } else if (forceResume === null && !state.wasPausedBeforeSheet) {
    setMicPaused(false);
  }
}

async function playTtsSentence(text, speed = 1.0) {
  if (!text) return;
  try {
    const resp = await fetch("/api/tts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, speed }),
    });
    if (!resp.ok) {
      throw new Error("语音合成失败");
    }
    const blob = await resp.blob();
    await audio.playPreviewBlob(blob);
  } catch (err) {
    showToast(err.message || "朗读失败");
  }
}

/* ==================== POLISH / EXPRESSION COACH SHEET ==================== */

function openPolishSheet(userSentence) {
  state.polishTargetText = userSentence;
  state.polishData = null;
  state.wasPausedBeforeSheet = state.micPaused;

  // Pause mic while reading coaching notes so conversation doesn't drift
  if (state.inSession && !state.micPaused) {
    setMicPaused(true);
  }

  $("polish-original-text").textContent = userSentence;
  $("sheet-coach-select").value = state.selectedCoach;
  $("polish-sheet-backdrop").classList.remove("hidden");
  fetchPolish(userSentence);
}

function closePolishSheet(resumeIfNeeded = true) {
  audio.stopPreview();
  $("polish-sheet-backdrop").classList.add("hidden");
  if (resumeIfNeeded && state.inSession && !state.wasPausedBeforeSheet) {
    setMicPaused(false);
  }
}

async function fetchPolish(userSentence) {
  $("polish-loading").classList.remove("hidden");
  $("polish-error").classList.add("hidden");
  $("polish-result").classList.add("hidden");

  const preset = state.config?.scenarios?.find((s) => s.id === state.selectedScenario);
  const context = state.messages
    .filter((m) => m.final && m.text.trim())
    .slice(-8)
    .map((m) => ({ role: m.role, text: m.text }));

  try {
    const resp = await fetch("/api/polish", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        user_sentence: userSentence,
        context,
        scenario_title: preset ? `${preset.title} (${preset.subtitle})` : "",
        provider: state.selectedCoach,
      }),
    });

    if (!resp.ok) {
      const errBody = await resp.json().catch(() => ({}));
      throw new Error(errBody.detail || `请求失败 (${resp.status})`);
    }

    const data = await resp.json();
    state.polishData = data;
    renderPolishResult(data);
  } catch (err) {
    $("polish-error").textContent = `优化失败：${err.message}`;
    $("polish-error").classList.remove("hidden");
  } finally {
    $("polish-loading").classList.add("hidden");
  }
}

function renderPolishResult(data) {
  $("polish-intent-zh").textContent = data.intent_zh || "已理解你的语义";
  $("polish-natural-en").textContent = data.natural?.en || "";
  $("polish-natural-note").textContent = data.natural?.note_zh || "";
  $("polish-standard-en").textContent = data.standard?.en || "";
  $("polish-standard-note").textContent = data.standard?.note_zh || "";

  const ul = $("polish-tips-list");
  ul.innerHTML = "";
  const tips = Array.isArray(data.tips_zh) ? data.tips_zh : [];
  for (const tip of tips) {
    const li = document.createElement("li");
    li.textContent = tip;
    ul.appendChild(li);
  }

  $("polish-result").classList.remove("hidden");
}

/* ==================== TOAST ==================== */

function showToast(msg) {
  const el = $("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), 3200);
}

init();
