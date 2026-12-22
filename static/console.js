const joints = [["base", "底座"], ["shoulder", "肩部"], ["elbow", "肘部"],
  ["pitch", "腕俯仰"], ["roll", "腕旋转"], ["gripper", "夹爪"]];
const $ = (id) => document.getElementById(id);
let state = {};
let token = "";
let plan = null;
let online = false;
let owns = false;
let arming = false;
let busy = false;
let polling = false;
let beating = false;
let version = 0;
let stopVersion = 0;
let poseNames = "";
let trackNames = "";
const operator = crypto.randomUUID?.() ??
  Array.from(crypto.getRandomValues(new Uint8Array(16)), (item) => item.toString(16).padStart(2, "0")).join("");
const axisNodes = joints.map(([id, label]) => {
  $("joint").add(new Option(label, id));
  const section = document.createElement("section");
  section.className = "axis";
  const heading = document.createElement("h3");
  heading.textContent = label;
  const reading = document.createElement("p");
  const gauge = document.createElement("meter");
  gauge.setAttribute("aria-label", label + "行程");
  section.append(heading, reading, gauge);
  $("axes").append(section);
  return [reading, gauge];
});

function notice(text, failed = false) {
  $("notice").textContent = text;
  $("notice").classList.toggle("error", failed);
}

async function request(path, values, timeout = 5000) {
  const options = {cache: "no-store", signal: AbortSignal.timeout(timeout)};
  if (values) {
    options.method = "POST";
    options.headers = {"Content-Type": "application/json", "X-Arm-Token": token};
    options.body = JSON.stringify({operator, ...values});
  }
  const response = await fetch(new URL(`.${path}`, import.meta.url), options);
  const result = await response.json();
  if (!response.ok || !result.ok) throw new Error(result.error || "请求未完成。");
  return result;
}

async function refresh() {
  if (polling) return;
  polling = true;
  const current = version;
  try {
    const result = await request("/api/status", undefined, 2000);
    if (current !== version) return;
    token = result.token;
    state = result.state;
    online = true;
    if (!state.armed && !arming) owns = false;
    if (state.stopped || !state.connected) showPlan(null);
    render();
  } catch {
    if (current === version) {
      online = false;
      if (owns || arming) stop();
      render();
    }
  } finally {
    polling = false;
  }
}

function render() {
  const idle = online && state.connected && !state.moving && !state.stopped && !state.message && !state.recording;
  const ready = idle && !busy;
  $("connection").textContent = online ? "本机服务在线" : "本机服务离线";
  $("device").textContent = state.hosted ? "云端仿真" : (state.device || (state.hardware ? "实机待连接" : "设备待连接"));
  $("motion").textContent = state.stopped ? "急停锁存" : state.moving ? "执行中" :
    state.recording ? "录制中" : state.armed ? "已使能" : "只读";
  $("control-state").textContent = state.stopped ? "急停锁存" : state.armed ? (owns ? "已使能" : "另一标签页已使能") : "未使能";
  $("source").textContent = state.key_set ? "DeepSeek" : "本地规则";
  $("hardware-controls").hidden = !state.hardware;
  $("provider-settings").hidden = $("pose-form").hidden = $("record-form").hidden = Boolean(state.hosted);
  $("demo-pose").hidden = Boolean(state.hardware);
  $("connect").disabled = !online || state.connected || busy;
  $("disconnect").disabled = !online || !state.connected || busy;
  $("arm").disabled = !ready || Boolean(state.armed) || !$("confirm").checked;
  $("reset").disabled = !online || !state.connected || !state.stopped || busy;
  $("generate").disabled = $("manual").disabled = $("teach").disabled = !ready || (state.armed && !owns);
  $("execute").disabled = !ready || !owns || !plan;
  $("record-start").disabled = !ready || !state.hardware || state.armed;
  $("record-save").disabled = !online || busy || !state.recording;
  $("play-preview").disabled = !ready || !state.recordings?.length || (state.armed && !owns);
  axisNodes.forEach(([reading, gauge], index) => {
    const value = state.position?.[index];
    const range = state.limits?.[index];
    reading.textContent = value === undefined ? "—" : (value * 360 / 4096).toFixed(1) + "° · " + value;
    gauge.hidden = !range || value === undefined;
    if (range) {
      gauge.min = range[0];
      gauge.max = range[1];
      gauge.value = value ?? range[0];
      reading.classList.toggle("error", value < range[0] || value > range[1]);
    }
  });
  const keys = JSON.stringify(state.poses || []);
  if (keys !== poseNames) {
    poseNames = keys;
    $("presets").replaceChildren(...(state.poses || []).map((name) => {
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.text = "移动到" + name;
      button.textContent = name;
      return button;
    }));
  }
  const tracks = JSON.stringify(state.recordings || []);
  if (tracks !== trackNames) {
    trackNames = tracks;
    const previous = $("tracks").value;
    const listed = state.recordings || [];
    $("tracks").replaceChildren(...(listed.length ? listed.map((name) => new Option(name, name)) : [new Option("暂无录制", "")]));
    if (listed.includes(previous)) $("tracks").value = previous;
  }
  $("control-state").title = state.message || "";
  $("motion").title = state.message || "";
  $("control-state").classList.toggle("alarm", Boolean(state.message));
  $("device-error").textContent = state.message || "";
  $("device-error").hidden = !state.message;
  draw();
}

function showPlan(value) {
  plan = value;
  $("review").hidden = !plan;
  if (!plan) return;
  $("review-title").textContent = plan.label + " · " + plan.source;
  $("execute").textContent = "执行" + plan.label;
  const changes = joints.flatMap(([, name], index) => {
    const change = (plan.target[index] - plan.start[index]) * 360 / 4096;
    if (!change) return [];
    const item = document.createElement("li");
    item.textContent = name + " " + (change > 0 ? "+" : "") + change.toFixed(1) + "°" +
      (plan.automatic.includes(index) ? "（自动估算）" : "");
    return [item];
  });
  if (plan.segments) {
    const item = document.createElement("li");
    item.textContent = "共 " + plan.segments + " 个轨迹点";
    changes.unshift(item);
  }
  $("changes").replaceChildren(...changes);
}

async function operation(path, values, message, update, timeout) {
  if (busy || !online) return;
  busy = true;
  version++;
  const safety = stopVersion;
  render();
  try {
    const result = await request(path, values, timeout);
    if (safety !== stopVersion) return;
    state = result.state;
    if (update) update(result.result);
    if (message) notice(message);
  } catch (error) {
    notice(error.message, true);
  } finally {
    busy = false;
    render();
  }
}

async function stop() {
  stopVersion++;
  version++;
  owns = false;
  arming = false;
  $("confirm").checked = false;
  showPlan(null);
  render();
  try {
    const result = await request("/api/stop", {});
    state = result.state;
    notice(state.message || "已请求卸力。", true);
  } catch {
    notice("卸力请求未获确认，请在现场确认机械臂状态。", true);
  }
  render();
}

async function heartbeat() {
  if (!owns || !state.armed || beating) return;
  beating = true;
  try {
    await request("/api/heartbeat", {}, 700);
  } catch {
    if (owns) stop();
  } finally {
    beating = false;
  }
}

document.addEventListener("click", (event) => {
  const example = event.target.closest("[data-text]");
  if (example) {
    $("instruction").value = example.dataset.text;
    $("instruction").dispatchEvent(new Event("input"));
  }
});
$("instruction").addEventListener("input", () => { showPlan(null); render(); });
$("command-form").addEventListener("submit", (event) => {
  event.preventDefault();
  if ($("generate").disabled) return;
  showPlan(null);
  notice("正在生成动作…");
  const text = $("instruction").value;
  operation("/api/plan", {text}, "", (result) => {
    if ($("instruction").value !== text) {
      notice("目标文字已更改，请重新生成。");
      return;
    }
    showPlan(result);
    notice("请检查预计关节变化，再启用并执行。");
  }, 20_000);
});
$("manual-form").addEventListener("submit", (event) => {
  event.preventDefault();
  if ($("manual").disabled) return;
  showPlan(null);
  operation("/api/manual", {axis: $("joint").value, degrees: Number($("degrees").value)}, "请检查微调目标。", showPlan);
});
$("key-form").addEventListener("submit", (event) => {
  event.preventDefault();
  operation("/api/key", {key: $("key").value}, "已保存本次 DeepSeek 密钥。", () => { $("key").value = ""; });
});
$("pose-form").addEventListener("submit", (event) => {
  event.preventDefault();
  operation("/api/teach", {name: $("pose").value}, "已保存当前姿态。", () => { $("pose").value = ""; });
});
$("record-form").addEventListener("submit", (event) => {
  event.preventDefault();
  if ($("record-start").disabled) return;
  showPlan(null);
  operation("/api/record/start", {name: $("record-name").value}, "正在录制当前位置。");
});
$("record-save").addEventListener("click", () => operation("/api/record/save", {}, "录制已保存。"));
$("play-form").addEventListener("submit", (event) => {
  event.preventDefault();
  if ($("play-preview").disabled) return;
  showPlan(null);
  operation("/api/record/preview", {name: $("tracks").value}, "请确认回放轨迹的活动空间。", showPlan);
});
$("confirm").addEventListener("change", render);
$("arm").addEventListener("click", async () => {
  if ($("arm").disabled) return;
  arming = true;
  await operation("/api/arm", {confirmed: $("confirm").checked}, "已启用动作。", () => { owns = true; });
  arming = false;
  if (owns) heartbeat();
});
$("execute").addEventListener("click", () => {
  if ($("execute").disabled) return;
  const id = plan.id;
  operation("/api/execute", {plan_id: id}, "动作已提交，查看实时关节读数。", () => showPlan(null));
});
$("connect").addEventListener("click", () => operation("/api/connect", {}, "已读取从臂。"));
$("disconnect").addEventListener("click", () => operation("/api/disconnect", {}, "已断开串口。", () => {
  owns = false;
  showPlan(null);
}));
$("reset").addEventListener("click", () => operation("/api/reset", {}, "已复位，当前仍为只读。"));
$("stop").addEventListener("click", stop);
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !event.repeat) stop();
});
const onLeave = () => { if (owns || arming) stop(); };
window.addEventListener("blur", onLeave);
window.addEventListener("pagehide", onLeave);
document.addEventListener("visibilitychange", () => { if (document.hidden) onLeave(); });

const streams = {};
async function loadCameras() {
  try {
    const cameras = (await navigator.mediaDevices.enumerateDevices()).filter((device) => device.kind === "videoinput");
    for (const slot of ["top", "wrist"]) {
      const select = $("select-" + slot);
      const previous = streams[slot]?.getVideoTracks()[0].getSettings().deviceId || select.value;
      select.replaceChildren(new Option("默认摄像头", ""), ...cameras.map((device, index) =>
        new Option(device.label || ("摄像头 " + (index + 1)), device.deviceId)));
      if (cameras.some((device) => device.deviceId === previous)) select.value = previous;
    }
  } catch {
    $("camera-notice").textContent = "浏览器暂时无法枚举摄像头。";
  }
}
for (const slot of ["top", "wrist"]) {
  const button = $("camera-" + slot);
  button.addEventListener("click", async () => {
    const video = $("video-" + slot);
    if (streams[slot]) {
      streams[slot].getTracks().forEach((track) => track.stop());
      delete streams[slot];
      video.srcObject = null;
      button.textContent = "打开";
      return;
    }
    button.disabled = true;
    try {
      const selection = $("select-" + slot).value;
      const stream = await navigator.mediaDevices.getUserMedia({
        video: selection ? {deviceId: {exact: selection}} : true, audio: false,
      });
      streams[slot] = stream;
      video.srcObject = stream;
      await video.play();
      button.textContent = "关闭";
      $("camera-notice").textContent = "画面只在本机页面预览。";
      await loadCameras();
    } catch {
      streams[slot]?.getTracks().forEach((track) => track.stop());
      delete streams[slot];
      video.srcObject = null;
      $("camera-notice").textContent = "摄像头打开失败，请检查浏览器权限或设备占用。";
    } finally {
      button.disabled = false;
    }
  });
}
if (navigator.mediaDevices) loadCameras();

function draw() {
  const canvas = $("arm-view");
  const dpr = window.devicePixelRatio || 1;
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  if (!width || !height) return;
  if (canvas.width !== Math.round(width * dpr) || canvas.height !== Math.round(height * dpr)) {
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);
  const size = Math.min(width / 500, height / 360);
  const center = [width * .43, height * .73];
  const project = (x, y, z) => [center[0] + (x - .55 * y) * size, center[1] + (.32 * x + .23 * y - z) * size];
  const line = (points, color, stroke, dash = []) => {
    ctx.beginPath();
    for (let index = 0; index < points.length; index++) {
      if (!index) ctx.moveTo(...points[index]); else ctx.lineTo(...points[index]);
    }
    ctx.lineWidth = stroke; ctx.lineCap = "round"; ctx.lineJoin = "round";
    ctx.strokeStyle = color; ctx.setLineDash(dash); ctx.stroke(); ctx.setLineDash([]);
  };
  for (let step = -184; step <= 184; step += 23) {
    line([project(step, -184, 0), project(step, 184, 0)], "#dce9e2", 1);
    line([project(-184, step, 0), project(184, step, 0)], "#dce9e2", 1);
  }
  const circle = (point, radius, fill) => {
    ctx.beginPath(); ctx.arc(point[0], point[1], radius * size, 0, Math.PI * 2);
    ctx.fillStyle = fill; ctx.fill();
  };
  circle(project(0, 0, 0), 27, "#d4e6db");
  circle(project(0, 0, 4), 22, "#aac9b8");
  function pose(raw, ghost) {
    if (!raw) return;
    const angle = raw.map((value) => (value - 2048) * Math.PI / 2048);
    const yaw = angle[0];
    const pitch = [1.2 + angle[1], .9 - angle[2], angle[3] - .1];
    const lengths = [94, 103, 56];
    let [distance, z, bend] = [0, 44, 0];
    const points = [project(0, 0, 4), project(0, 0, z)];
    lengths.forEach((length, index) => {
      bend += pitch[index];
      distance += Math.cos(bend) * length;
      z += Math.sin(bend) * length;
      points.push(project(distance * Math.cos(yaw), distance * Math.sin(yaw), z));
    });
    const color = ghost ? "#c57743" : "#348b77";
    if (ghost) {
      line(points.slice(1), color, 3, [6, 6]);
      points.slice(1).forEach((point) => circle(point, 4, color));
      return;
    }
    line(points, "#205e53", 19 * size);
    line(points, color, 12 * size);
    points.slice(1).forEach((point) => { circle(point, 10, "#235e54"); circle(point, 4, "#abdecb"); });
    const end = points.at(-1);
    const base = points.at(-2);
    const direction = Math.atan2(end[1] - base[1], end[0] - base[0]);
    const gap = (5 + (raw[5] - 900) / 250) * size;
    for (const sign of [-1, 1]) {
      const side = direction + sign * Math.PI / 2 + .4 * angle[4];
      const finger = [end[0] + Math.cos(side) * gap, end[1] + Math.sin(side) * gap];
      line([end, finger, [finger[0] + Math.cos(direction) * 17 * size,
        finger[1] + Math.sin(direction) * 17 * size]], "#205e53", 4 * size);
    }
  }
  pose(plan?.target, true);
  pose(state.position, false);
}

window.addEventListener("resize", draw);
setInterval(refresh, 280);
setInterval(heartbeat, 250);
render();
refresh();
