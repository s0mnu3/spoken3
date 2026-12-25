# 开发日志 (Development Log)

> 本文档用于持续记录英语口语练习项目的产品功能需求、选型决策、技术架构与开发进展。

---

## 2026-12-25 — 需求定稿与技术架构规划

### 1. 已拍板的产品核心设定
- **使用定位**：个人自用。
- **目标平台**：**Android 手机端优先** — 首期采用 **移动端优先 Web / PWA**（添加到手机主屏幕全屏使用），前端静态资源与后端解耦，后续视需要可通过 Capacitor 一键封装为 Android APK。
- **练习语种**：**仅英语（English Only）**（专注美式/英式日常与职场英语口语、跟读发音与地道表达优化）。
- **三大可选 AI 引擎**：
  1. **Gemini**（Google `gemini-live-1` 原生实时语音多模态 + `gemini-helium` 文本辅助）
  2. **通义千问（Qwen）**（阿里云百炼 `Qwen-Omni Realtime` 原生实时语音多模态 + `qwen-plus` 文本辅助）
  3. **DeepSeek**（`deepseek-chat` 对话引擎 + 旁路英语私教润色引擎）

---

### 2. 核心功能规格（MVP + 完整体验）

#### 2.1 场景化对话模拟（Roleplay）
- 内置常用英语口语场景模板：
  - 日常闲聊（Casual Small Talk）
  - 咖啡馆/餐厅点单（Coffee Shop & Dining）
  - 英文面试（Job Interview）
  - 职场会议/工作汇报（Tech / Work Standup）
  - 旅游出行/酒店问路（Travel & Hotel）
- 支持**自定义场景**：自由填写场景描述、AI 角色身份、对话难度（初级/中级/地道进阶）。

#### 2.2 沉浸式持续对话模式（Hands-Free Continuous Mode）
- 开启持续对话模式后，进入全屏沉浸对话页，**无需每轮手动点击录音或发送**。
- 自动检测开口与停顿（VAD）、自动播报 AI 回复、支持开口自然打断（Barge-in），开启屏幕常亮（Wake Lock）。
- 同步展示**实时双边英文字幕**（用户与 AI 的每一轮对话气泡）。

#### 2.3 对话中单手快捷交互（Android 竖屏拇指操作区）
- **底部常驻操作栏**：
  - `暂停 / 继续`：一键静音或恢复持续收音（随时停下来思考或跟读）。
  - `复读跟读（Repeat / Shadow）`：默认针对 AI 上一句；也可直接点击对话流中的**任意一句 AI 发言**触发：
    - **正常速 / 0.75x 慢速重播**：清晰听清连读、弱读与重音，反复跟读。
    - **跟读纠音模式**（在 Gemini / 通义千问原生语音引擎下）：向当前会话发送即时指令，让 AI 放慢重复该句，并在用户跟读后直接听原声给出简短发音点评。
  - `优化表达（Polish）`：默认针对自己刚说的上一句；也可直接点击对话流中的**任意一段自己的发言**触发：
    - 弹出**底部抽屉（Bottom Sheet）**，不打断主对话上下文（自动暂停收音，关闭抽屉可恢复）。
    - 由私教引擎（默认 **DeepSeek**，可在设置中切换为 **通义千问 / Gemini**）理解真实意图，返回结构化反馈：
      1. **语义理解确认**（确认你想表达的意思）
      2. **更地道口语表达（Natural / Native）**
      3. **更标准/得体表达（Standard / Polished）**
      4. **简明中文点拨**（指出语法、用词或中式英语问题）
    - 每条优化句均支持 **一键朗读（1.0x / 0.75x）** 方便立刻跟读吸收。

---

### 3. 技术栈与系统架构设计

> 环境调研结果：当前本机已安装 **Python 3.14.9** 与 `pip`、`git`，未安装 Node.js。因此采用 **Python 后端 + 零构建现代前端（ES Modules + PWA）**，无需额外装 Node 环境即可直接运行，同时完全兼容未来 Capacitor 打包 Android APK。

#### 3.1 技术选型
- **后端**：Python + **FastAPI** + `uvicorn` + `websockets` + `httpx`
  - Gemini SDK：`google-genai`（`v1beta` Live Interactions WebSocket）
  - 通义千问实时语音：后端 WebSocket 代理直连阿里云百炼 DashScope Realtime（解决浏览器自定义 Auth Header 限制）
  - DeepSeek & 文本私教：`httpx` / OpenAI 兼容协议调用 DeepSeek / 通义千问 / Gemini
  - 英语高质量免费 TTS（用于 DeepSeek 对话模式及慢速跟读/润色范例朗读）：`edge-tts`（微软神经英语语音，支持语速精细调节如 `-25%`）
- **前端**：Mobile-First 响应式 Web / PWA（原生 HTML5 + 现代 CSS3 + 模块化 ES6 JavaScript）
  - 音频采集：`navigator.mediaDevices.getUserMedia`（开启硬件 `echoCancellation`、`noiseSuppression`、`autoGainControl`）+ `AudioWorklet`（16 kHz PCM16 流式输出）
  - 音频播放：Web Audio API 流式 PCM 播放队列（支持打断秒清队列、正常/慢速重放）
  - 移动端增强：`manifest.json`（添加到主屏幕全屏）+ `navigator.wakeLock`（防熄屏）+ 底部安全区适配

#### 3.2 统一抽象架构（3 引擎无缝切换）
```text
Android 浏览器 / PWA (单一统一前端)
   │
   ├── WebSocket (/ws/session?engine=gemini|qwen|deepseek)
   │      ├── GeminiAdapter   ──► Gemini Live API (gemini-live-1, 原生音频进出)
   │      ├── QwenAdapter     ──► 阿里云百炼 Qwen-Omni Realtime (原生音频进出)
   │      └── DeepSeekAdapter ──► VAD/ASR(Web Speech 或后端) + DeepSeek Chat + edge-tts 流式朗读
   │
   ├── POST /api/polish       ──► 私教润色引擎 (默认 DeepSeek，可切 Qwen / Gemini)
   └── POST /api/tts          ──► 英语范例朗读与慢速复读 (edge-tts，支持 0.75x / 1.0x)
```

- **设计亮点**：
  - **API Key 全托管在后端 `.env`**：手机浏览器不接触任何密钥；且本机跑后端时，Gemini 流量可自动复用电脑代理，安卓手机连同局域网即可无感使用。
  - **手机 HTTPS 麦克风权限方案**：开发脚本支持一键生成本机自签名 HTTPS 证书（或直接配合 Cloudflare Tunnel / 内网穿透 / 云端部署），确保 Android Chrome 正常开启麦克风。

---

### 4. 分阶段开发计划（Roadmap）

- **Stage 1：项目骨架 + 手机端 UI + DeepSeek 全流程与私教润色**
  - 初始化 FastAPI 项目结构、`.env.example` 配置、手机竖屏沉浸式 PWA 界面与场景选择页。
  - 实现统一的引擎抽象层、DeepSeek 持续对话模式（自动断句 + `edge-tts` 流式朗读）、跟读复读（正常/慢速）以及 **DeepSeek 表达优化底部抽屉**。
- **Stage 2：接入 Gemini Live (`gemini-live-1`) 原生实时语音引擎**
  - 实现 `GeminiAdapter` 双向实时音频流桥接、实时双边字幕、开口打断清空播放队列、跟读纠音指令。
- **Stage 3：接入通义千问 (`Qwen-Omni Realtime`) 原生实时语音引擎**
  - 实现 `QwenAdapter` 双向实时音频流代理（阿里云百炼 Realtime 协议）、语义 VAD、实时字幕与打断。
- **Stage 4：联调优化与移动端体验打磨**
  - Android 手机真机联调（HTTPS 访问指引、回声消除与静音防自激调优、对话记录本地保存与表达收藏）。
  - 视后续需求接入 Capacitor 封装 Android APK。

---

### 5. 首版代码落地与本地验证进展（2026-12-25 完成）
- **Python 环境**：已在项目根目录创建独立虚拟环境 `.venv`（Python 3.14.9），完成 `fastapi`、`uvicorn`、`websockets`、`httpx`、`google-genai 3.12.0`、`edge-tts`、`cryptography` 安装。
- **后端核心已实现**：
  - [backend/config.py](file:///d:/github/spoken/backend/config.py)：6 个英语口语场景预设（含自定义场景）、3 档难度 Prompt 构造、三引擎 Key 状态检测与代理配置。
  - [backend/engines/gemini_live.py](file:///d:/github/spoken/backend/engines/gemini_live.py)：接入 `gemini-live-1`（`v1beta` Live Interactions WebSocket），支持 16kHz PCM 上传、24kHz PCM 流式播报、实时双边字幕、开口打断与即时跟读纠音指令。
  - [backend/engines/qwen_realtime.py](file:///d:/github/spoken/backend/engines/qwen_realtime.py)：接入阿里云百炼 `Qwen-Omni Realtime` 双向 WebSocket 代理，支持服务端 VAD、实时双边字幕、打断与跟读指令。
  - [backend/engines/deepseek_voice.py](file:///d:/github/spoken/backend/engines/deepseek_voice.py)：DeepSeek 流式对话 + 逐句并行 `edge-tts` 英语合成 + 跟读纠音闭环。
  - [backend/coach.py](file:///d:/github/spoken/backend/coach.py)：旁路英语表达优化引擎（默认 DeepSeek，支持切换通义千问 / Gemini），输出「语义理解 + 地道口语版 + 标准得体版 + 中文点拨」。
  - [backend/tts.py](file:///d:/github/spoken/backend/tts.py) & [backend/cert_utils.py](file:///d:/github/spoken/backend/cert_utils.py) & [run.py](file:///d:/github/spoken/run.py)：英文原速/慢速朗读、局域网自签名 HTTPS 证书自动生成与一键启动。
- **手机端 PWA 前端已实现**：
  - [frontend/index.html](file:///d:/github/spoken/frontend/index.html)、[frontend/styles.css](file:///d:/github/spoken/frontend/styles.css)、[frontend/js/app.js](file:///d:/github/spoken/frontend/js/app.js)、[frontend/js/audio.js](file:///d:/github/spoken/frontend/js/audio.js)、[frontend/js/pcm-processor.js](file:///d:/github/spoken/frontend/js/pcm-processor.js)、[frontend/js/ws-client.js](file:///d:/github/spoken/frontend/js/ws-client.js)、[frontend/manifest.json](file:///d:/github/spoken/frontend/manifest.json)、[frontend/sw.js](file:///d:/github/spoken/frontend/sw.js)。
  - 支持竖屏单手拇指操作栏（复读跟读 / 暂停继续与打断 / 一键优化表达）、气泡点击交互、盲听模糊字幕、防熄屏 Wake Lock 及文字备用输入。
- **本地烟雾测试结果**：
  - [x] 自签名局域网 HTTPS 证书生成通过
  - [x] 全部静态资源、PWA 清单与 `/api/config` 接口返回 `200 OK`
  - [x] `/api/tts` 英语神经语音合成（0.8x 慢速）实测通过（返回 28.6 KB 音频）
- **实测联调进展（2026-12-25）**：
  - [x] **DeepSeek 私教润色（`/api/polish`）**：实测通过，可准确理解中式英语原意并返回地道口语版、标准得体版及中文点拨。
  - [x] **DeepSeek 持续语音引擎**：实测通过，流式文本回复 + 逐句并行 `edge-tts` MP3 合成无报错。
  - [x] **Gemini 私教润色（`gemini-helium`）**：实测通过。
  - [x] **Gemini Live 原生实时语音（`gemini-live-1`）**：实测握手、实时 24 kHz PCM 音频流与字幕返回成功；并在联调中定位修复了 `output.transcript.delta` 分片累加与 `output.transcript.start` 角色（`user`/`model`）按 `transcript_id` 持久化映射的问题。
  - [ ] **通义千问 Omni Realtime**：暂未填 Key，代码已预留，后续填入 `DASHSCOPE_API_KEY` 即可直接启用。
  - [ ] **Android 手机真机联调**：待启动 `run.py` 后由手机打开局域网 HTTPS 地址体验持续对话、跟读与润色。

