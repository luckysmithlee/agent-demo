// Agent 运行面板前端：SSE 事件流 → 归约 → 按键复用 DOM 渲染。
//
// 归约规则与服务端 state.py 的 RunState.apply 一致。刷新页面时浏览器建立新的
// EventSource，服务端从头重放事件，界面据此恢复现场，所以刷新不会丢失运行。

const TERMINAL = new Set(["completed", "cancelled", "failed"]);
const ACTIVE = new Set(["running", "waiting_approval", "cancelling"]);

const RUN_LABEL = { running: "运行中", waiting_approval: "等待审批", cancelling: "取消中", completed: "已完成", cancelled: "已取消", failed: "失败" };
const RUN_TONE = { running: "accent", waiting_approval: "warn", cancelling: "warn", completed: "ok", cancelled: "danger", failed: "danger" };
const CALL_LABEL = { running: "运行中", waiting_approval: "等待审批", success: "成功", error: "出错", rejected: "已拒绝", cancelled: "已取消" };
const CALL_TONE = { running: "accent", waiting_approval: "warn", success: "ok", error: "danger", rejected: "danger", cancelled: "danger" };
const STEP_LABEL = { pending: "待处理", running: "进行中", in_progress: "进行中", done: "完成", skipped: "已跳过" };

function initialState() {
  return {
    run_id: null,
    task: "",
    status: "idle",
    started_at: 0,
    ended_at: null,
    plan: [],
    todo: [],
    messages: [],
    tool_calls: [],
    artifacts: [],
    cost: { input_tokens: 0, output_tokens: 0, usd: 0 },
    pending_approval: null,
    error: null,
  };
}

function byId(items, id) {
  return items.find((item) => item.id === id);
}

// 与服务端 RunState.apply 相同的归约规则：按事件顺序把事件折叠进状态。
function reduce(state, ev) {
  switch (ev.type) {
    case "run_started":
      state.run_id = ev.run_id;
      state.task = ev.task;
      state.started_at = ev.ts;
      state.status = "running";
      state.ended_at = null;
      state.error = null;
      state.plan = ev.plan.map((step) => ({ ...step }));
      state.todo = ev.todo.map((item) => ({ ...item }));
      break;
    case "plan_updated":
      byId(state.plan, ev.step_id).status = ev.status;
      break;
    case "todo_updated":
      byId(state.todo, ev.todo_id).status = ev.status;
      break;
    case "message_start":
      state.messages.push({ id: ev.message_id, role: ev.role, text: "", streaming: true });
      break;
    case "message_delta":
      byId(state.messages, ev.message_id).text += ev.text;
      break;
    case "message_end":
      byId(state.messages, ev.message_id).streaming = false;
      break;
    case "tool_call_start":
      state.tool_calls.push({ id: ev.tool_call_id, name: ev.name, args: ev.args, risk: ev.risk, status: "running", output: "", duration_ms: null, wait_ms: 0, edited: false });
      break;
    case "tool_call_delta":
      byId(state.tool_calls, ev.tool_call_id).output += ev.text;
      break;
    case "tool_call_end": {
      const call = byId(state.tool_calls, ev.tool_call_id);
      call.status = ev.status;
      call.duration_ms = ev.duration_ms;
      call.wait_ms = ev.wait_ms || 0;
      break;
    }
    case "approval_requested":
      byId(state.tool_calls, ev.tool_call_id).status = "waiting_approval";
      state.pending_approval = { tool_call_id: ev.tool_call_id, name: ev.name, args: ev.args, reason: ev.reason };
      state.status = "waiting_approval";
      break;
    case "approval_resolved": {
      const call = byId(state.tool_calls, ev.tool_call_id);
      if (ev.decision === "approved") {
        call.status = "running";
        if (ev.edited) {
          call.args = ev.args; // Edit Action：时间线展示最终执行的参数
          call.edited = true;
        }
      } else {
        call.status = "rejected";
      }
      state.pending_approval = null;
      if (state.status === "waiting_approval") state.status = "running";
      break;
    }
    case "artifact_created":
      state.artifacts = state.artifacts.filter((a) => a.name !== ev.name);
      state.artifacts.push({ name: ev.name, size: ev.size, mime: ev.mime, url: ev.url });
      break;
    case "cost_updated":
      state.cost = { input_tokens: ev.input_tokens, output_tokens: ev.output_tokens, usd: ev.usd };
      break;
    case "cancel_requested":
      if (!TERMINAL.has(state.status)) state.status = "cancelling";
      break;
    case "run_completed":
      state.status = "completed";
      state.ended_at = ev.ts;
      break;
    case "run_cancelled":
      state.status = "cancelled";
      state.ended_at = ev.ts;
      closeOpenItems(state);
      break;
    case "run_failed":
      state.status = "failed";
      state.ended_at = ev.ts;
      state.error = ev.error;
      closeOpenItems(state);
      break;
  }
}

function closeOpenItems(state) {
  state.pending_approval = null;
  for (const call of state.tool_calls) {
    if (call.status === "running" || call.status === "waiting_approval") call.status = "cancelled";
  }
  for (const message of state.messages) message.streaming = false;
}

// ---------- 状态与渲染 ----------

let state = initialState();
let source = null; // 当前运行的 EventSource
let connected = false;
let editing = false; // 是否处于 Edit Action 编辑状态
let notice = ""; // 请求错误等提示
let noticeIsError = false;
let renderQueued = false;

const $ = (id) => document.getElementById(id);

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

// 流式事件每帧只渲染一次，避免每个 delta 都重绘
function queueRender() {
  if (renderQueued) return;
  renderQueued = true;
  requestAnimationFrame(() => {
    renderQueued = false;
    render();
  });
}

// 按 key 复用 DOM 节点：key 序列不变时只更新内容，流式更新不会整块重建。
// key 必须是非空字符串。各面板的占位提示（.empty）没有 data-id，如果条目也没有 key，
// undefined === undefined 会让占位节点被误认为条目，随后对它调用 update 会抛错并中断后续渲染。
function syncList(container, items, keyOf, build, update) {
  const same =
    container.children.length === items.length &&
    items.every((item, i) => {
      const key = keyOf(item);
      if (typeof key !== "string" || !key) throw new Error("syncList：条目缺少 key");
      return container.children[i].dataset.id === key;
    });
  if (!same) {
    container.replaceChildren(...items.map((item, i) => {
      const node = build(item, i);
      node.dataset.id = keyOf(item);
      return node;
    }));
  }
  items.forEach((item, i) => update(container.children[i], item));
}

function render() {
  renderTask();
  renderPlan();
  renderTodo();
  renderMessages();
  renderTimeline();
  renderArtifacts();
  renderCost();
  renderBar();
}

function elapsed() {
  const end = state.ended_at ?? Date.now();
  return ((end - state.started_at) / 1000).toFixed(1) + "s";
}

function renderTask() {
  const box = $("task");
  if (!state.run_id) {
    box.replaceChildren(el("div", "empty", "暂无任务。在下方输入一个新任务开始运行。"));
    return;
  }
  const done = state.todo.filter((t) => t.status === "done").length;
  const pill = el("span", "badge", RUN_LABEL[state.status] || state.status);
  pill.dataset.tone = RUN_TONE[state.status] || "";
  box.replaceChildren(
    pill,
    el("div", "task-title", state.task),
    el("div", "task-meta", `进度 ${done}/${state.todo.length} · 用时 ${elapsed()}`),
    el("div", "task-meta", ACTIVE.has(state.status) ? "worker 运行中" : "worker 已停止"),
  );
}

const buildStep = () => el("li", "step");
const updateStep = (li, step) => {
  li.dataset.status = step.status;
  const badge = STEP_LABEL[step.status] || step.status;
  li.replaceChildren(el("span", "dot"), el("span", "title", step.title), el("span", "badge", badge));
};

function renderPlan() {
  const box = $("plan");
  syncList(box, state.plan, (step) => step.id, buildStep, updateStep);
  if (!state.plan.length) box.replaceChildren(el("div", "empty", "开始任务后显示计划步骤。"));
}

const CHECK = { done: "✓", skipped: "–", in_progress: "●", running: "●" };
const updateTodo = (li, item) => {
  li.dataset.status = item.status;
  li.replaceChildren(el("span", "check", CHECK[item.status] || "○"), el("span", "title", item.title), el("span", "badge", STEP_LABEL[item.status] || item.status));
};

function renderTodo() {
  const box = $("todo");
  syncList(box, state.todo, (item) => item.id, buildStep, updateTodo);
  if (!state.todo.length) box.replaceChildren(el("div", "empty", "开始任务后显示待办清单。"));
}

function renderMessages() {
  const box = $("messages");
  const stick = box.scrollTop + box.clientHeight >= box.scrollHeight - 40;
  const build = () => {
    const node = el("article", "msg");
    node.append(el("div", "msg-head", "助手"), el("pre", "msg-body"));
    return node;
  };
  syncList(box, state.messages, (m) => m.id, build, (node, m) => {
    node.classList.toggle("streaming", !!m.streaming);
    node.children[1].textContent = m.text;
  });
  if (!state.messages.length) box.replaceChildren(el("div", "empty", "开始任务后，助手的输出会显示在这里。"));
  if (stick) box.scrollTop = box.scrollHeight; // 用户停在底部时才自动跟随，避免打断向上翻阅
}

// 用户手动展开/收起过的调用记住其状态（toggle 事件不冒泡，用捕获阶段监听）；
// 代码自动展开时带有 data-auto 标记，不记作用户操作
$("timeline").addEventListener(
  "toggle",
  (e) => {
    if (!e.target.classList.contains("call")) return;
    if (e.target.dataset.auto) {
      delete e.target.dataset.auto;
      return;
    }
    e.target.dataset.user = e.target.open ? "1" : "0";
  },
  true,
);

let timelineCount = 0;

function renderTimeline() {
  const box = $("timeline");
  // 重建前记住用户手动设置过的展开状态；最新的运行中调用默认展开，完成后自动折叠
  const userOpen = {};
  for (const node of box.children) {
    if (node.dataset.id && node.dataset.user) userOpen[node.dataset.id] = node.dataset.user;
  }
  const build = (call, index) => {
    const node = el("details", "call");
    const summary = el("summary");
    summary.append(el("span", "call-name"), el("span", "badge"), el("span", "call-dur"));
    node.append(summary, el("pre", "call-args"), el("pre", "call-output"));
    const live = call.status === "running" || call.status === "waiting_approval";
    const user = userOpen[call.id];
    if (user) {
      node.dataset.user = user;
      node.open = user === "1";
    } else if (live && index === state.tool_calls.length - 1) {
      node.dataset.auto = "1";
      node.open = true;
    }
    return node;
  };
  syncList(box, state.tool_calls, (call) => call.id, build, (node, call) => {
    node.dataset.status = call.status;
    const [name, badge, dur] = node.firstElementChild.children;
    name.textContent = call.name;
    badge.textContent = (call.edited ? "已编辑 · " : "") + (CALL_LABEL[call.status] || call.status);
    badge.dataset.tone = CALL_TONE[call.status] || "";
    const wait = call.wait_ms > 0 ? `等待 ${fmtDuration(call.wait_ms)} · ` : "";
    dur.textContent = call.duration_ms != null ? wait + fmtDuration(call.duration_ms) : "…";
    node.children[1].textContent = "args  " + JSON.stringify(call.args, null, 2);
    node.children[2].textContent = call.output;
  });
  if (!state.tool_calls.length) box.replaceChildren(el("div", "empty", "工具调用会实时出现在这里。"));
  if (state.tool_calls.length > timelineCount) box.scrollTop = box.scrollHeight; // 新调用出现时跟到最新
  timelineCount = state.tool_calls.length;
}

function renderArtifacts() {
  const box = $("artifacts");
  const build = (a) => {
    const link = el("a", "artifact");
    link.download = a.name;
    link.href = a.url;
    link.append(el("span", "name"), el("span", "size"));
    return link;
  };
  // 产物条目没有 id 字段，用文件名作 key：同名产物会覆盖，名称在列表内唯一
  syncList(box, state.artifacts, (a) => a.name, build, (link, a) => {
    link.children[0].textContent = "↓ " + a.name;
    link.children[1].textContent = fmtSize(a.size);
  });
  if (!state.artifacts.length) box.replaceChildren(el("div", "empty", "写入被批准后，产物会出现在这里。"));
}

function renderCost() {
  $("cost").replaceChildren(
    el("div", "usd", "$" + state.cost.usd.toFixed(6)),
    el("div", "label", "输入 tokens"),
    el("div", "value", fmtInt(state.cost.input_tokens)),
    el("div", "label", "输出 tokens"),
    el("div", "value", fmtInt(state.cost.output_tokens)),
  );
}

function renderBar() {
  const pending = state.pending_approval;
  const active = ACTIVE.has(state.status);
  $("btn-cancel").disabled = !active || state.status === "cancelling";
  $("btn-approve").disabled = $("btn-reject").disabled = $("btn-edit").disabled = !pending;
  $("btn-approve").textContent = editing ? "批准修改" : "Approve";
  $("btn-edit").textContent = editing ? "取消编辑" : "Edit Action";
  $("approval-panel").hidden = !(pending && editing);
  if (pending && editing) $("approval-title").textContent = `${pending.name}（${pending.reason}）`;

  const status = $("bar-status");
  status.textContent = barText();
  status.classList.toggle("pending", !!pending && !notice);
  status.classList.toggle("error", noticeIsError);

  $("task-input").disabled = active;
  $("btn-start").disabled = active;
}

function barText() {
  if (notice) return notice;
  const conn = connected ? "" : "重连中… ";
  const pending = state.pending_approval;
  if (pending) return `等待审批：${pending.name} · ${pending.reason}`;
  if (!state.run_id) return conn + "输入任务开始运行";
  if (state.status === "completed") return conn + "任务已完成";
  if (state.status === "cancelled") return conn + "任务已取消，worker 已停止";
  if (state.status === "failed") return conn + "任务失败：" + state.error;
  return conn + (RUN_LABEL[state.status] || state.status);
}

function fmtInt(n) {
  return n.toLocaleString("en-US");
}

function fmtDuration(ms) {
  return ms < 1000 ? `${ms}ms` : `${(ms / 1000).toFixed(1)}s`;
}

function fmtSize(bytes) {
  return bytes < 1024 ? `${bytes} B` : `${(bytes / 1024).toFixed(1)} KB`;
}

// ---------- 连接 ----------

// 新建 EventSource 时服务端从头重放事件；EventSource 自动重连时会带上
// Last-Event-ID，服务端只补发缺失的部分。
function connect(runId) {
  if (source) source.close();
  const es = new EventSource(`/api/runs/${runId}/events`);
  source = es;
  es.onopen = () => {
    connected = true;
    renderBar();
  };
  es.onmessage = (e) => {
    reduce(state, JSON.parse(e.data));
    if (!state.pending_approval && editing) editing = false;
    if (TERMINAL.has(state.status)) es.close();
    queueRender();
  };
  es.onerror = () => {
    connected = false;
    if (es.readyState === EventSource.CLOSED) {
      // 非 200 响应不会自动重连：服务端已经没有这次运行
      setNotice(`无法连接到运行 ${runId}，服务端可能已重启`, true);
    } else {
      renderBar();
    }
  };
}

function setNotice(text, isError) {
  notice = text;
  noticeIsError = !!isError;
  renderBar();
}

async function post(url, body) {
  try {
    const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      setNotice(data.error || `请求失败（${res.status}）`, true);
      return null;
    }
    setNotice("", false);
    return data;
  } catch (err) {
    setNotice("请求失败：" + err.message, true);
    return null;
  }
}

// ---------- 操作 ----------

async function approve() {
  const pending = state.pending_approval;
  if (!pending) return;
  const body = { decision: "approve", tool_call_id: pending.tool_call_id };
  if (editing) {
    const parsed = parseEditor();
    if (parsed === undefined) return;
    body.args = parsed;
  }
  await post(`/api/runs/${state.run_id}/approval`, body);
  editing = false;
  renderBar();
}

function reject() {
  const pending = state.pending_approval;
  if (!pending) return;
  editing = false;
  post(`/api/runs/${state.run_id}/approval`, { decision: "reject", tool_call_id: pending.tool_call_id });
}

function cancel() {
  post(`/api/runs/${state.run_id}/cancel`, {});
}

// Edit Action：把编辑器里的 JSON 解析成参数对象，不合法时在编辑器下方提示
function parseEditor() {
  const errorBox = $("approval-error");
  try {
    const value = JSON.parse($("approval-args").value);
    if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("必须是 JSON 对象");
    errorBox.textContent = "";
    return value;
  } catch (err) {
    errorBox.textContent = "参数不是合法的 JSON：" + err.message;
    return undefined;
  }
}

function toggleEdit() {
  editing = !editing;
  if (editing && state.pending_approval) {
    $("approval-args").value = JSON.stringify(state.pending_approval.args, null, 2);
    $("approval-error").textContent = "";
    $("approval-args").focus();
  }
  renderBar();
}

$("btn-approve").addEventListener("click", approve);
$("btn-reject").addEventListener("click", reject);
$("btn-cancel").addEventListener("click", cancel);
$("btn-edit").addEventListener("click", toggleEdit);
$("approval-args").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) approve();
});

$("composer").addEventListener("submit", async (e) => {
  e.preventDefault();
  const task = $("task-input").value.trim();
  if (!task) return;
  const data = await post("/api/runs", { task });
  if (!data) return;
  $("task-input").value = "";
  state = initialState();
  editing = false;
  timelineCount = 0;
  connect(data.run_id);
});

// 页面加载：询问服务端最近一次运行并连接；有运行就重放事件恢复现场
async function boot() {
  try {
    const res = await fetch("/api/runs/current");
    const data = await res.json();
    if (data.run_id) connect(data.run_id);
  } catch (err) {
    setNotice("无法连接服务端：" + err.message, true);
  }
  render();
  setInterval(renderTask, 1000); // 用时每秒刷新
}

boot();
