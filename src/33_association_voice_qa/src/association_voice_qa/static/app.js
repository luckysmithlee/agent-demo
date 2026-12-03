"use strict";

const byId = (id) => document.getElementById(id);
const ui = Object.fromEntries([
  "connection", "notice", "notice-text", "reconnect", "turn-count", "transcript", "welcome", "messages",
  "composer", "question", "audio-file", "file-preview", "file-name", "remove-file", "choose-file", "send",
  "approval", "approval-action", "approval-file", "approval-destination", "approve", "reject", "tool-status",
  "tools-empty", "tool-list", "interrupt",
].map((id) => [id, byId(id)]));
const prompts = [...document.querySelectorAll(".prompt")];
const sessionKey = "association-voice-qa-session";
const json = { headers: { "Content-Type": "application/json" } };
const statuses = {
  pending_approval: "待授权", running: "进行中", completed: "已完成", failed: "失败",
  cancelled: "已打断", rejected: "已拒绝", queued: "等待调用",
};
const toolNames = {
  transcribe_audio: "录音转写", query_activities: "查询活动", query_venues: "查询场地", query_policy: "查询制度",
};
const terminalMessages = {
  pending_approval: "等待你决定是否将录音发送给转写服务。",
  running: "正在处理本轮问题。",
  cancelled: "本轮已打断。",
  rejected: "已拒绝转写，本轮结束。",
  failed: "本轮执行失败。",
};

let session = null;
let connected = false;
let busy = false;
let notice = "";
let pollTimer;
// 提交或重连时让较早的轮询失效，避免迟到的响应恢复已打断的状态。
let revision = 0;
let renderedSession;
let selectedFile = null;
const renderedTurns = new Map();

const latest = () => session?.turns.at(-1);
const active = () => ["pending_approval", "running"].includes(latest()?.status);
const sessionPath = (id) => `/api/sessions/${encodeURIComponent(id)}`;

function create(tag, className, text) {
  const element = document.createElement(tag);
  element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function updateText(element, text) {
  if (element.textContent !== text) element.textContent = text;
}

function statusTag(element, status, fallback) {
  element.className = `tag tag-${status ?? "idle"}`;
  updateText(element, statuses[status] ?? fallback);
}

function renderTurn(turn) {
  const article = create("article", "turn");
  const question = create("div", "message question-message");
  const hasAudio = Boolean(turn.approval || turn.transcript || turn.tools.some((tool) => tool.name === "transcribe_audio"));
  question.append(create("p", "message-label", hasAudio ? "你的录音" : "你"));
  question.append(create("p", "message-body", turn.input));
  if (turn.transcript) question.append(create("p", "speech-text", `转写文字：${turn.transcript}`));
  const reply = create("div", "message reply-message");
  const message = turn.answer || turn.error || terminalMessages[turn.status];
  if (message) {
    reply.append(create("p", "message-label", "协会助手"));
    reply.append(create("p", turn.status === "failed" ? "message-body failed" : "message-body", message));
  }
  article.append(question, reply);
  return article;
}

function renderConversation() {
  if (renderedSession !== session?.id) {
    ui.messages.replaceChildren();
    renderedTurns.clear();
    renderedSession = session?.id;
  }
  const turns = session?.turns ?? [];
  ui.welcome.hidden = turns.length > 0;
  ui["turn-count"].hidden = turns.length === 0;
  updateText(ui["turn-count"], `${turns.length} 轮`);
  const transcript = ui.transcript;
  const nearBottom = transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight < 45;
  for (const turn of turns) {
    const shown = renderedTurns.get(turn.id);
    const signature = JSON.stringify([turn.status, turn.input, turn.transcript, turn.answer, turn.error]);
    if (shown?.signature === signature) continue;
    const element = renderTurn(turn);
    if (shown) shown.element.replaceWith(element);
    else ui.messages.append(element);
    renderedTurns.set(turn.id, { element, signature });
  }
  if (nearBottom) transcript.scrollTop = transcript.scrollHeight;
}

function renderTools(turn) {
  statusTag(ui["tool-status"], turn?.status, "待提问");
  const tools = turn?.tools ?? [];
  ui["tools-empty"].hidden = tools.length > 0;
  updateText(ui["tools-empty"], turn ? "本轮没有调用查询工具。" : "开始提问后，这里会显示查询进度。");
  ui["tool-list"].replaceChildren(...tools.map((tool) => {
    const row = create("li", "tool-row");
    const heading = create("div", "tool-heading");
    const status = create("span", "tag");
    statusTag(status, tool.status, "未知状态");
    heading.append(create("strong", "", toolNames[tool.name] ?? tool.name), status);
    row.append(heading);
    if (tool.detail) row.append(create("p", "tool-detail muted", tool.detail));
    return row;
  }));
}

function render() {
  const turn = latest();
  const canSend = connected && !busy && !active();
  const connectionState = connected ? "connected" : busy ? "connecting" : "offline";
  ui.connection.dataset.state = connectionState;
  updateText(ui.connection, { connected: "服务已连接", connecting: "连接中", offline: "连接中断" }[connectionState]);
  ui.notice.hidden = !notice;
  ui.reconnect.hidden = connected;
  ui.reconnect.disabled = busy;
  updateText(ui["notice-text"], notice);
  ui.question.disabled = !canSend || Boolean(selectedFile);
  ui["choose-file"].disabled = !canSend;
  ui["remove-file"].disabled = !canSend;
  ui["file-preview"].hidden = !selectedFile;
  updateText(ui["file-name"], selectedFile?.name ?? "");
  ui.send.disabled = !canSend || !(selectedFile || ui.question.value.trim());
  updateText(ui.send, selectedFile ? "提交录音" : "发送问题");
  for (const prompt of prompts) prompt.disabled = !canSend;

  const approval = turn?.status === "pending_approval" ? turn.approval : null;
  ui.approval.hidden = !approval;
  if (approval) {
    updateText(ui["approval-action"], approval.action);
    const size = approval.size >= 1_000_000 ? `${(approval.size / 1_000_000).toFixed(1)} MB` : `${Math.ceil(approval.size / 1000)} KB`;
    updateText(ui["approval-file"], `${approval.filename} · ${size}`);
    updateText(ui["approval-destination"], approval.destination);
  }
  ui.approve.disabled = ui.reject.disabled = ui.interrupt.disabled = !connected || busy;
  ui.interrupt.hidden = !active();
  renderConversation();
  renderTools(turn);
}

class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

async function request(path, init) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 10_000);
  try {
    const response = await fetch(path, { ...init, cache: "no-store", signal: controller.signal });
    const body = await response.json().catch(() => null);
    if (!response.ok) throw new ApiError(body?.error || "服务未能处理本次请求。", response.status);
    if (!body?.id || !Array.isArray(body.turns)) throw new Error("服务响应无效。请重新连接。");
    return body;
  } catch (error) {
    if (error instanceof TypeError || error.name === "AbortError") {
      throw new Error("网络中断或服务响应超时。重新连接后可查看本轮状态。");
    }
    throw error;
  } finally {
    clearTimeout(timeout);
  }
}

function saveSnapshot(snapshot) {
  session = snapshot;
  connected = true;
  try { sessionStorage.setItem(sessionKey, snapshot.id); } catch { /* 存储受限时仍可在当前页面对话。 */ }
}

function storedSession() {
  try { return sessionStorage.getItem(sessionKey); } catch { return null; }
}

function showError(error) {
  notice = error.message;
  if (!(error instanceof ApiError) || error.status === 404) connected = false;
}

function schedulePoll() {
  clearTimeout(pollTimer);
  if (!connected || busy || latest()?.status !== "running") return;
  const token = revision;
  pollTimer = setTimeout(async () => {
    try {
      const snapshot = await request(sessionPath(session.id));
      if (token !== revision) return;
      saveSnapshot(snapshot);
    } catch (error) {
      if (token !== revision) return;
      showError(error);
      connected = false;
    }
    render();
    schedulePoll();
  }, 400);
}

async function connect() {
  if (busy) return;
  ++revision;
  busy = true;
  notice = "";
  render();
  schedulePoll();
  try {
    const id = session?.id ?? storedSession();
    let snapshot;
    if (id) {
      try {
        snapshot = await request(sessionPath(id));
      } catch (error) {
        if (error.status !== 404) throw error;
        notice = "上一会话已失效，已开启新对话。";
      }
    }
    saveSnapshot(snapshot ?? await request("/api/sessions", { ...json, method: "POST", body: "{}" }));
  } catch (error) {
    showError(error);
    connected = false;
  } finally {
    busy = false;
    render();
    schedulePoll();
  }
}

async function post(suffix, init, after) {
  if (!connected || busy) return;
  const base = sessionPath(session.id);
  ++revision;
  busy = true;
  notice = "";
  render();
  schedulePoll();
  let success = false;
  try {
    saveSnapshot(await request(`${base}${suffix}`, { ...init, method: "POST" }));
    success = true;
    after?.();
  } catch (error) {
    showError(error);
    if (error.status === 409) {
      try { saveSnapshot(await request(base)); } catch (syncError) { showError(syncError); }
    }
  } finally {
    busy = false;
    render();
    schedulePoll();
  }
  if (success) {
    if (latest()?.status === "pending_approval") ui.approve.focus();
    else if (active()) ui.interrupt.focus({ preventScroll: true });
    else ui.question.focus({ preventScroll: true });
  }
}

function setFile(file) {
  selectedFile = file;
  if (!file) ui["audio-file"].value = "";
  render();
}

ui.composer.addEventListener("submit", (event) => {
  event.preventDefault();
  if (active()) return;
  const file = selectedFile;
  const text = ui.question.value.trim();
  if (file) {
    post("/turns", {
      headers: { "Content-Type": "application/octet-stream", "X-Audio-Name": encodeURIComponent(file.name) },
      body: file,
    }, () => setFile(null));
  } else if (text) {
    post("/turns", { ...json, body: JSON.stringify({ text }) }, () => { ui.question.value = ""; });
  }
});

ui.question.addEventListener("input", () => { ui.send.disabled = !ui.question.value.trim(); });
ui.question.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
    event.preventDefault();
    if (!ui.send.disabled) ui.composer.requestSubmit();
  }
});
for (const prompt of prompts) {
  prompt.addEventListener("click", () => {
    ui.question.value = prompt.dataset.prompt;
    setFile(null);
    ui.question.focus();
  });
}
ui["choose-file"].addEventListener("click", () => ui["audio-file"].click());
ui["remove-file"].addEventListener("click", () => setFile(null));
ui["audio-file"].addEventListener("change", () => {
  const file = ui["audio-file"].files[0];
  if (!file) return;
  if (file.size === 0 || file.size > 25_000_000) {
    notice = "录音文件须大于 0 字节且不超过 25 MB。";
    setFile(null);
    return;
  }
  notice = "";
  setFile(file);
});
for (const [button, action] of [[ui.approve, "approve"], [ui.reject, "reject"], [ui.interrupt, "cancel"]]) {
  button.addEventListener("click", () => {
    if (active()) post(`/turns/${encodeURIComponent(latest().id)}/${action}`, { ...json, body: "{}" });
  });
}
ui.reconnect.addEventListener("click", connect);
window.addEventListener("offline", connect);
window.addEventListener("online", () => { if (!connected) connect(); });
connect();
