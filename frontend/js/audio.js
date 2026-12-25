/**
 * Mobile-friendly audio engine:
 * - Native PCM16 16kHz microphone capture (AudioWorklet) for Gemini Live & Qwen Realtime
 * - Gapless 24kHz PCM16 Web Audio playback queue with instant barge-in flush
 * - Streaming MP3 playback queue for DeepSeek + edge-tts and shadowing/polish audio
 * - Browser SpeechRecognition (en-US) wrapper for DeepSeek continuous mode
 * - Android WakeLock management
 */

export function arrayBufferToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  const chunkSize = 0x8000;
  for (let i = 0; i < bytes.length; i += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunkSize));
  }
  return btoa(binary);
}

export function base64ToUint8Array(b64) {
  const binary = atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}

export class AudioEngine {
  constructor() {
    this.playCtx = null;
    this.nextPlayTime = 0;
    this.activeSources = new Set();

    // Mic capture (native PCM mode)
    this.micStream = null;
    this.micCtx = null;
    this.workletNode = null;
    this.micMuted = false;

    // MP3 queue (DeepSeek & /api/tts)
    this.mp3Queue = [];
    this.playingMp3 = false;
    this.currentAudioEl = null;
    this.onMp3Drain = null;

    // Standalone one-shot audio (polish / repeat preview)
    this.previewAudioEl = null;

    // SpeechRecognition (DeepSeek mode)
    this.recognition = null;
    this.recognitionActive = false;
    this.recognitionShouldRun = false;

    // Screen Wake Lock
    this.wakeLock = null;
  }

  async ensurePlayContext() {
    if (!this.playCtx) {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      this.playCtx = new AudioCtx();
    }
    if (this.playCtx.state === "suspended") {
      await this.playCtx.resume();
    }
    return this.playCtx;
  }

  async requestWakeLock() {
    try {
      if ("wakeLock" in navigator && !this.wakeLock) {
        this.wakeLock = await navigator.wakeLock.request("screen");
        this.wakeLock.addEventListener("release", () => {
          this.wakeLock = null;
        });
      }
    } catch {
      // Ignore if browser/OS denies wakeLock
    }
  }

  async releaseWakeLock() {
    try {
      if (this.wakeLock) {
        await this.wakeLock.release();
        this.wakeLock = null;
      }
    } catch {
      this.wakeLock = null;
    }
  }

  /* ==================== NATIVE MIC CAPTURE (16kHz PCM16) ==================== */

  async startPcmCapture(onBase64Chunk) {
    this.stopPcmCapture();

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw new Error(
        "当前浏览器无法访问麦克风。请确认通过 HTTPS 地址打开（Android 局域网必须用 https://）。"
      );
    }

    this.micStream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
      video: false,
    });

    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    this.micCtx = new AudioCtx();
    if (this.micCtx.state === "suspended") {
      await this.micCtx.resume();
    }

    await this.micCtx.audioWorklet.addModule("/static/js/pcm-processor.js");
    const source = this.micCtx.createMediaStreamSource(this.micStream);
    this.workletNode = new AudioWorkletNode(this.micCtx, "pcm16-downsample-processor");

    this.workletNode.port.onmessage = (event) => {
      if (this.micMuted) return;
      const b64 = arrayBufferToBase64(event.data);
      onBase64Chunk(b64);
    };

    // Connect through silent gain so the worklet stays active without echoing mic to speakers
    const silentGain = this.micCtx.createGain();
    silentGain.gain.value = 0;
    source.connect(this.workletNode);
    this.workletNode.connect(silentGain);
    silentGain.connect(this.micCtx.destination);
  }

  setMicMuted(muted) {
    this.micMuted = muted;
    if (this.micStream) {
      for (const track of this.micStream.getAudioTracks()) {
        track.enabled = !muted;
      }
    }
  }

  stopPcmCapture() {
    if (this.workletNode) {
      try {
        this.workletNode.disconnect();
      } catch {}
      this.workletNode = null;
    }
    if (this.micCtx) {
      try {
        this.micCtx.close();
      } catch {}
      this.micCtx = null;
    }
    if (this.micStream) {
      for (const track of this.micStream.getTracks()) {
        track.stop();
      }
      this.micStream = null;
    }
    this.micMuted = false;
  }

  /* ==================== PCM16 STREAM PLAYBACK (24kHz) ==================== */

  async enqueuePcm16(b64Data, sampleRate = 24000) {
    const ctx = await this.ensurePlayContext();
    const bytes = base64ToUint8Array(b64Data);
    const frameCount = Math.floor(bytes.byteLength / 2);
    if (frameCount <= 0) return;

    const view = new DataView(bytes.buffer, bytes.byteOffset, frameCount * 2);
    const audioBuffer = ctx.createBuffer(1, frameCount, sampleRate);
    const channelData = audioBuffer.getChannelData(0);
    for (let i = 0; i < frameCount; i++) {
      channelData[i] = view.getInt16(i * 2, true) / 32768;
    }

    const src = ctx.createBufferSource();
    src.buffer = audioBuffer;
    src.connect(ctx.destination);

    const now = ctx.currentTime;
    const startAt = Math.max(now + 0.02, this.nextPlayTime);
    src.start(startAt);
    this.nextPlayTime = startAt + audioBuffer.duration;

    this.activeSources.add(src);
    src.onended = () => {
      this.activeSources.delete(src);
    };
  }

  /* ==================== MP3 QUEUE PLAYBACK (DeepSeek) ==================== */

  enqueueMp3Base64(b64Data) {
    if (!b64Data) return;
    const bytes = base64ToUint8Array(b64Data);
    const blob = new Blob([bytes], { type: "audio/mpeg" });
    this.mp3Queue.push(blob);
    if (!this.playingMp3) {
      this._drainMp3Queue();
    }
  }

  async _drainMp3Queue() {
    this.playingMp3 = true;
    while (this.mp3Queue.length > 0) {
      const blob = this.mp3Queue.shift();
      const url = URL.createObjectURL(blob);
      try {
        await new Promise((resolve) => {
          const audio = new Audio(url);
          this.currentAudioEl = audio;
          audio.onended = () => resolve();
          audio.onerror = () => resolve();
          const playPromise = audio.play();
          if (playPromise) {
            playPromise.catch(() => resolve());
          }
        });
      } finally {
        URL.revokeObjectURL(url);
        this.currentAudioEl = null;
      }
    }
    this.playingMp3 = false;
    if (typeof this.onMp3Drain === "function") {
      this.onMp3Drain();
    }
  }

  isPlayingAudio() {
    return this.activeSources.size > 0 || this.playingMp3;
  }

  flushPlayback() {
    for (const src of this.activeSources) {
      try {
        src.stop();
      } catch {}
    }
    this.activeSources.clear();
    if (this.playCtx) {
      this.nextPlayTime = this.playCtx.currentTime;
    }

    this.mp3Queue = [];
    if (this.currentAudioEl) {
      try {
        this.currentAudioEl.pause();
        this.currentAudioEl.currentTime = 0;
      } catch {}
      this.currentAudioEl = null;
    }
    this.playingMp3 = false;
  }

  /* ==================== ONE-SHOT TTS PREVIEW ==================== */

  async playPreviewBlob(blob) {
    this.stopPreview();
    const url = URL.createObjectURL(blob);
    const audio = new Audio(url);
    this.previewAudioEl = audio;
    audio.onended = () => {
      URL.revokeObjectURL(url);
      if (this.previewAudioEl === audio) this.previewAudioEl = null;
    };
    audio.onerror = () => {
      URL.revokeObjectURL(url);
      if (this.previewAudioEl === audio) this.previewAudioEl = null;
    };
    await audio.play();
  }

  stopPreview() {
    if (this.previewAudioEl) {
      try {
        this.previewAudioEl.pause();
      } catch {}
      this.previewAudioEl = null;
    }
  }

  /* ==================== BROWSER SPEECH RECOGNITION (DeepSeek mode) ==================== */

  isSpeechRecognitionSupported() {
    return Boolean(window.SpeechRecognition || window.webkitSpeechRecognition);
  }

  startSpeechRecognition({ onInterim, onFinal, onError }) {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) {
      onError?.("当前浏览器不支持原生英语语音识别，可使用下方键盘输入，或切换至 Gemini / 通义千问原生语音引擎。");
      return false;
    }

    this.stopSpeechRecognition();
    this.recognitionShouldRun = true;

    const rec = new SR();
    rec.lang = "en-US";
    rec.interimResults = true;
    rec.continuous = false;
    rec.maxAlternatives = 1;

    let finalBuffer = "";

    rec.onstart = () => {
      this.recognitionActive = true;
      finalBuffer = "";
    };

    rec.onresult = (event) => {
      let interim = "";
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const res = event.results[i];
        const transcript = res[0]?.transcript || "";
        if (res.isFinal) {
          finalBuffer += (finalBuffer ? " " : "") + transcript.trim();
        } else {
          interim += transcript;
        }
      }
      const preview = (finalBuffer + (interim ? " " + interim : "")).trim();
      if (preview) onInterim?.(preview);
    };

    rec.onerror = (event) => {
      this.recognitionActive = false;
      if (event.error === "no-speech" || event.error === "aborted") {
        return;
      }
      if (event.error === "not-allowed") {
        this.recognitionShouldRun = false;
        onError?.("麦克风权限被拒绝，请在浏览器设置中允许麦克风访问。");
      }
    };

    rec.onend = () => {
      this.recognitionActive = false;
      const text = finalBuffer.trim();
      finalBuffer = "";
      if (text) {
        this.recognitionShouldRun = false;
        onFinal?.(text);
        return;
      }
      // If still supposed to listen (e.g. brief silence timeout), smoothly restart
      if (this.recognitionShouldRun) {
        setTimeout(() => {
          if (this.recognitionShouldRun && !this.recognitionActive) {
            try {
              rec.start();
            } catch {}
          }
        }, 250);
      }
    };

    this.recognition = rec;
    try {
      rec.start();
      return true;
    } catch {
      return false;
    }
  }

  stopSpeechRecognition() {
    this.recognitionShouldRun = false;
    this.recognitionActive = false;
    if (this.recognition) {
      try {
        this.recognition.onend = null;
        this.recognition.onerror = null;
        this.recognition.abort();
      } catch {}
      this.recognition = null;
    }
  }

  stopAll() {
    this.stopPcmCapture();
    this.stopSpeechRecognition();
    this.flushPlayback();
    this.stopPreview();
    this.releaseWakeLock();
  }
}
