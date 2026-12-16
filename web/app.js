const $ = id => document.getElementById(id);
const modeName = { drama: "短剧剪辑", novel: "小说推文" };
const planningPresets = {
  drama: [
    {
      id: "conflict", label: "爆点前置", summary: "冲突开场 → 旁白补因果 → 原声推进 → 留悬念",
      direction: "开头选一个真实、有信息量的冲突或对白。随后用简短旁白交代人物和冲突起因，再回到当前事件。关键对白留原声，旁白负责补信息和转场，避免复述原对白。在下一步选择前结束，保留能从素材中成立的悬念。",
    },
    {
      id: "chronology", label: "顺叙解说", summary: "交代人物和目标 → 按因果推进 → 呈现阶段结果",
      direction: "按事件发生顺序组织。开头交代主角和当下目标，保留让局势发生变化的关键事件。旁白解释原因与结果，转折处保留原声。结尾给一个阶段结果，可以在现有素材支持时带出下一步。",
    },
    {
      id: "reveal", label: "反转留扣", summary: "提出疑问 → 逐步铺线索 → 卡在揭晓前",
      direction: "用可验证的反常行为或矛盾对白提出一个具体问题。按观众能理解的顺序给出线索和人物反应，避免提前说出答案。在揭晓前的有效节点结束。素材没有反转时，改用尚未解决的真实冲突，禁止编造。",
    },
    {
      id: "dialogue", label: "原声名场面", summary: "关键对白开场 → 保留完整对话 → 少量旁白串联",
      direction: "以有戏剧张力的原声对白为主，保留问答、停顿和足以理解局势的上下文。仅在需要交代时间地点、人物关系或跨场转场时加入短旁白。选段按一轮完整对话组织，避免割裂和重复。",
    },
  ],
  novel: [
    {
      id: "hook", label: "高概念钩子", summary: "一句话抛设定 → 画面给线索 → 留下一个问题",
      direction: "从原文提炼一个有辨识度的设定、反常事件或选择，用一句口播把它说清楚。用两三个可以画出来的动作或物件逐步交代线索。以原文确实提出的问题收尾，避开直接揭晓答案。",
    },
    {
      id: "first-person", label: "主角第一人称", summary: "以主角口吻开场 → 推进目标和选择 → 留在决定时刻",
      direction: "旁白用第一人称，只讲主角当时知道、看到或能合理感受到的内容。开头交代眼下的处境，选能改变目标或关系的事件推进，把抽象心情写成动作和画面。在需要做决定的地方收尾。",
    },
    {
      id: "emotion", label: "情感递进", summary: "建立人物关系 → 突出关系变化 → 用细节收尾",
      direction: "选一条人物关系作为主线，用一个具体动作或道具开场。中段围绕靠近、误会或分离等原文中的变化组织镜头，让口播短一些，给人物反应留空间。结尾用一个能回应开头的细节落点，不强行制造反转。",
    },
    {
      id: "trailer", label: "预告式推文", summary: "中心问题 → 氛围画面与原文短句 → 推文收尾",
      direction: "抽取一个中心问题和两到三处关键意象。用短口播、原文中有辨识度的一句和留白来组织预告，保留关键答案。结尾用一句自然引导收住，不虚构书名、作者、发布日期或推广信息。",
    },
  ],
};
const customPlanning = {
  id: "custom", label: "自定义", summary: "自行指定开场、节奏、原声占比和结尾。",
};
let project, selected, dragged, subtitleAsset, exportUrl;
let studioSettings = {};
let voiceLibrary = [];
let activeSubtitle;
const emotionOptions = [["", "跟随参考音频"], ["calm", "平静"], ["happy", "开心"], ["angry", "生气"],
  ["sad", "悲伤"], ["afraid", "害怕"], ["disgusted", "厌恶"], ["melancholic", "忧郁"], ["surprised", "惊讶"]];
let saves = Promise.resolve();
let saveTimer, noticeTimer;
let busy = false;
let maskObserver;
const defaultMask = { enabled: false, top: 76, height: 16 };

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function options(select, entries, value) {
  select.replaceChildren(...entries.map(([key, label]) => new Option(label, key)));
  select.value = value || "";
  return select;
}

async function api(path, payload, upload = false) {
  const headers = upload ? { "X-Filename": encodeURIComponent(payload.name) } : { "Content-Type": "application/json" };
  const response = await fetch(path, payload === undefined ? {} : {
    method: "POST", headers, body: upload ? payload : JSON.stringify(payload),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "请求失败");
  return data;
}

const projectPath = () => "/api/projects/" + project.id;
const currentShot = () => project?.shots.find(shot => shot.id === selected);
const mediaById = id => project.assets.find(asset => asset.id === id);
const assetUrl = asset => "/media/" + asset.file;
const readError = error => notify(error.message, true);

function notify(text, persistent = false) {
  clearTimeout(noticeTimer);
  $("notice").textContent = text;
  $("notice").hidden = !text;
  if (!persistent && text) noticeTimer = setTimeout(() => notify(""), 3800);
}

function saveNow() {
  clearTimeout(saveTimer);
  saveTimer = undefined;
  if (!project) return Promise.resolve();
  const path = projectPath();
  const data = structuredClone({
    name: project.name, source: project.source, shots: project.shots, music_id: project.music_id,
    planning_preset: project.planning_preset, planning_note: project.planning_note,
    subtitle_mask: project.subtitle_mask, plot_context: project.plot_context,
    narration_ratio: project.narration_ratio, mute_original_during_voice: project.mute_original_during_voice,
  });
  $("save-state").textContent = "保存中…";
  const task = saves.catch(() => {}).then(() => api(path, data));
  saves = task;
  task.then(() => { $("save-state").textContent = "已保存"; }, error => {
    $("save-state").textContent = "保存失败";
    readError(error);
  });
  return task;
}
function later() {
  clearTimeout(saveTimer);
  $("save-state").textContent = "待保存";
  saveTimer = setTimeout(() => saveNow().catch(() => {}), 350);
}

function renderProject() {
  $("empty").hidden = !!project;
  $("studio").hidden = !project;
  $("export").disabled = !project || busy;
  if (!project) return;
  $("mode").textContent = modeName[project.mode];
  $("project-name").value = project.name;
  $("source-label").hidden = project.mode !== "novel";
  $("source").value = project.source;
  $("plot-context-label").hidden = project.mode !== "drama";
  $("plot-context").value = project.plot_context ?? "";
  renderPlanning();
  renderMaskControls();
  renderAssets();
  renderShots();
  renderInspector();
  renderPreview();
}

function selectedPlanningPreset() {
  const presets = planningPresets[project.mode];
  if (project.planning_preset === customPlanning.id) return customPlanning;
  return presets.find(preset => preset.id === project.planning_preset) ?? presets[0];
}

function renderPlanning() {
  const chosen = selectedPlanningPreset();
  const choices = [...planningPresets[project.mode], customPlanning];
  options($("planning-mode"), choices.map(preset => [preset.id, preset.label]), chosen.id);
  $("planning-summary").textContent = chosen.summary;
  $("planning-note-title").textContent = chosen.id === customPlanning.id ? "自定义编剧方向" : "补充要求";
  $("note").value = project.planning_note ?? "";
  $("ratio-label").hidden = project.mode !== "drama";
  $("narration-ratio").value = project.narration_ratio ?? "";
  $("mute-original").checked = Boolean(project.mute_original_during_voice);
}

function renderAssets() {
  const assets = $("assets");
  assets.replaceChildren();
  if (!project.assets.length) {
    assets.append(element("p", project.mode === "drama" ? "导入原片，再为每集挂载 SRT 字幕。" : "导入参考图、视频或配乐。", "empty-msg"));
  }
  for (const asset of [...project.assets].reverse()) {
    const row = element("div", "", "asset");
    const title = element("span", asset.name, "asset-title");
    title.title = asset.name;
    if (asset.kind === "image") {
      const link = element("a", "", "asset-preview");
      link.href = assetUrl(asset);
      link.target = "_blank";
      link.rel = "noopener";
      link.setAttribute("aria-label", "查看图片 " + asset.name);
      const thumbnail = element("img");
      thumbnail.src = link.href;
      thumbnail.loading = "lazy";
      thumbnail.alt = "";
      link.append(thumbnail);
      row.append(link);
    }
    row.append(title);
    if (asset.generated) {
      row.classList.add("generated-asset");
      row.append(closeButton("移除素材 " + asset.name, "asset-remove", () => removeGeneratedAsset(asset)));
    }
    if (asset.kind !== "audio") {
      const use = element("button", "用于当前分镜", "quiet");
      use.onclick = () => {
        const shot = currentShot();
        if (!shot) {
          notify("请先添加或选中一个分镜。");
          return;
        }
        assignShotAsset(shot, asset.id);
      };
      row.append(use);
    }
    if (asset.kind === "video" || asset.kind === "audio") {
      const button = element("button", asset.srt ? "导入 SRT" : "加 SRT", "quiet");
      button.onclick = () => { subtitleAsset = asset.id; $("srt").click(); };
      row.append(button);
      if (asset.has_audio) {
        const recognize = element("button", "本地转写", "quiet");
        recognize.onclick = () => job("asr", { asset_id: asset.id });
        row.append(recognize);
      }
      if (asset.srt) {
        const review = element("button", "编辑字幕", "quiet");
        review.onclick = () => showSubtitle(asset, asset.srt, asset.srt_estimated);
        row.append(review);
      }
    }
    assets.append(row);
  }
  options($("music"), [["", "无"], ...project.assets.filter(a => a.kind === "audio").map(a => [a.id, a.name])], project.music_id);
}

function closeButton(label, className, onClick) {
  const button = element("button", "×", "icon-close " + className);
  button.type = "button";
  button.setAttribute("aria-label", label);
  button.title = label;
  button.onclick = onClick;
  return button;
}

async function removeGeneratedAsset(asset) {
  const owner = project;
  const position = owner.assets.indexOf(asset);
  if (position < 0) return;

  const path = projectPath();
  const pendingSave = saveNow();
  const affected = owner.shots.filter(shot => shot.asset_id === asset.id)
    .map(shot => ({ shot, start: shot.start, end: shot.end }));
  owner.assets.splice(position, 1);
  for (const { shot } of affected) Object.assign(shot, { asset_id: "", start: 0, end: 0 });

  const deletion = pendingSave.then(() => api(path + "/remove-asset", { id: asset.id }));
  saves = deletion;
  renderAssets(); renderShots(); renderInspector(); renderPreview();

  try {
    await deletion;
    notify(affected.length ? "素材已移除，请为相关分镜选择新画面。" : "素材已移除。");
  } catch (error) {
    owner.assets.splice(position, 0, asset);
    for (const { shot, start, end } of affected) {
      if (!shot.asset_id) Object.assign(shot, { asset_id: asset.id, start, end });
    }
    if (project === owner) { renderAssets(); renderShots(); renderInspector(); renderPreview(); }
    readError(error);
  }
}

function reorder(from, to) {
  if (from === to || from < 0 || to < 0 || to >= project.shots.length) return;
  const [shot] = project.shots.splice(from, 1);
  project.shots.splice(to, 0, shot);
  later();
  renderShots();
}

function renderShots() {
  const container = $("shots");
  const total = project.shots.reduce((sum, shot) => sum + Number(shot.duration || 0), 0);
  $("total").textContent = project.shots.length + " 镜 · 预计 " + total.toFixed(1) + " 秒";
  container.replaceChildren();
  if (!project.shots.length) container.append(element("p", "添加一个镜头，或使用文本模型生成脚本。", "empty-msg"));
  project.shots.forEach((shot, i) => {
    const button = element("button", "", "clip" + (shot.id === selected ? " active" : ""));
    button.type = "button";
    button.draggable = true;
    button.setAttribute("aria-pressed", shot.id === selected);
    button.append(element("strong", shot.title || "镜头 " + (i + 1)),
      element("span", Number(shot.duration).toFixed(1) + " 秒 · " + (mediaById(shot.asset_id)?.name || "待选素材")));
    button.onclick = () => { selected = shot.id; renderShots(); renderInspector(); renderPreview(); };
    button.ondragstart = e => { dragged = i; e.dataTransfer.setData("text/plain", String(i)); };
    button.ondragend = () => { dragged = undefined; };
    button.ondragover = e => { if (dragged !== undefined) e.preventDefault(); };
    button.ondrop = e => { e.preventDefault(); if (dragged !== undefined) reorder(dragged, i); dragged = undefined; };
    const card = element("div", "", "clip-card");
    const remove = closeButton("删除分镜 " + (shot.title || (i + 1)), "clip-remove", () => deleteShot(shot.id));
    card.append(button, remove);
    container.append(card);
  });
}

function input(label, value, onInput, kind = "text") {
  const wrapper = element("label", label);
  const node = element(kind === "area" ? "textarea" : "input");
  if (kind === "area") node.rows = 3;
  else node.type = kind;
  if (kind === "number") { node.step = "0.001"; node.min = "0"; }
  node.value = value ?? "";
  node.oninput = () => onInput(kind === "number" ? node.valueAsNumber : node.value);
  wrapper.append(node);
  return wrapper;
}
function selectField(label, entries, value, change) {
  const wrapper = element("label", label);
  const select = options(element("select"), entries, value);
  select.onchange = () => change(select.value);
  wrapper.append(select);
  return wrapper;
}

function assignShotAsset(shot, id) {
  if ((shot.asset_id || "") === id) return;
  const asset = mediaById(id);
  shot.asset_id = id;
  shot.start = 0;
  shot.end = asset?.kind === "video" ? asset.duration : 0;
  if (shot.audio === "original" && shot.end) {
    shot.duration = Math.min(180, Math.max(.3, Math.floor(shot.end * 10) / 10));
  }
  later();
  renderShots();
  renderInspector();
  renderPreview();
}

function renderInspector() {
  const pane = $("inspector");
  const shot = currentShot();
  $("delete-shot").hidden = !shot;
  pane.replaceChildren();
  if (!shot) {
    pane.append(element("p", "选择分镜后可编辑旁白、画面和入出点。", "empty-msg"));
    return;
  }
  const edit = (key, value) => {
    if (typeof value === "number" && !Number.isFinite(value)) return;
    shot[key] = value;
    later();
    if (key === "duration" || key === "title") renderShots();
  };
  pane.append(
    selectField("画面素材", [["", "请选择"], ...project.assets.filter(a => a.kind !== "audio").map(a => [a.id, a.name])],
      shot.asset_id, id => assignShotAsset(shot, id)),
    input("镜头名称", shot.title, value => edit("title", value)),
    input("旁白", shot.narration, value => edit("narration", value), "area"),
    selectField("音频模式", [["voice", "旁白"], ["original", "原声"], ["mixed", "原声和旁白"]],
      shot.audio, value => edit("audio", value)));
  if (mediaById(shot.asset_id)?.kind === "video") {
    const row = element("div", "", "row");
    row.append(input("入点（秒）", shot.start, value => edit("start", value), "number"),
      input("出点（秒）", shot.end, value => edit("end", value), "number"));
    row.onchange = () => renderPreview();
    pane.append(row);
  }
  pane.append(input("镜头时长（秒）", shot.duration, value => edit("duration", value), "number"));
  if (shot.evidence) pane.append(element("p", "字幕依据 · " + shot.evidence, "evidence"));
  if (studioSettings.tts_engine === "index") {
    const audio = element("details");
    const override = shot.voice_options;
    audio.append(element("summary", override ? "本镜配音 · 自定义" : "本镜配音 · 使用默认设置"));
    const toggle = element("button", override ? "恢复默认配音" : "为本镜自定义");
    toggle.onclick = () => {
      if (shot.voice_options) delete shot.voice_options;
      else shot.voice_options = readVoiceOptions(studioSettings);
      later();
      renderInspector();
      const detail = $("inspector").querySelector("details");
      if (detail) detail.open = true;
    };
    audio.append(toggle);
    if (override) {
      const changeVoice = (key, value) => {
        if (typeof value === "number" && !Number.isFinite(value)) return;
        override[key] = value;
        later();
      };
      audio.append(selectField("参考音频", voiceChoices(), override.reference_id, value => changeVoice("reference_id", value)),
        selectField("情绪", emotionOptions, override.emotion, value => changeVoice("emotion", value)),
        input("情绪强度（0–1）", override.emotion_strength, value => changeVoice("emotion_strength", value), "number"),
        input("语速（倍）", override.speech_speed, value => changeVoice("speech_speed", value), "number"));
    }
    pane.append(audio);
  }
  if (!shot.narration?.trim()) {
    const narrate = element("button", "给本镜补写旁白", "quiet");
    narrate.disabled = busy;
    narrate.onclick = () => job("narrate", { shot_id: shot.id, note: planningDirection() });
    pane.append(narrate);
  }
  pane.append(input("画面提示词", shot.prompt, value => edit("prompt", value), "area"));
  let ref = mediaById(shot.asset_id)?.kind === "image" ? shot.asset_id : "";
  const images = project.assets.filter(a => a.kind === "image").map(a => [a.id, a.name]);
  pane.append(selectField("参考图", [["", "无，使用文字生成"], ...images], ref, value => { ref = value; }));
  let seconds = "5";
  pane.append(selectField("生成视频时长", [["5", "5 秒"], ["10", "10 秒"]], seconds, value => { seconds = value; }));
  const tools = element("div", "", "row");
  for (const [action, label] of [["image", "豆包生图"], ["video", "豆包生视频"]]) {
    const button = element("button", label, "accent");
    button.disabled = busy;
    button.onclick = () => job(action, { shot_id: shot.id, reference: ref, seconds });
    tools.append(button);
  }
  const move = element("div", "", "row");
  move.style.marginTop = "8px";
  for (const [step, label] of [[-1, "← 前移"], [1, "后移 →"]]) {
    const button = element("button", label);
    button.onclick = () => {
      const index = project.shots.indexOf(shot);
      reorder(index, index + step);
    };
    move.append(button);
  }
  pane.append(tools, move);
}

function renderMaskControls() {
  const mask = project.subtitle_mask ?? defaultMask;
  $("mask-enabled").checked = mask.enabled;
  $("mask-region").hidden = !mask.enabled;
  $("mask-top").value = mask.top;
  $("mask-height").value = mask.height;
}

function updateMask() {
  const top = $("mask-top").valueAsNumber;
  const height = $("mask-height").valueAsNumber;
  if (!Number.isInteger(top) || !Number.isInteger(height) || top < 0 || top > 95 ||
      height < 5 || height > 35 || top + height > 100) {
    renderMaskControls();
    notify("遮挡起点和高度之和不能超过 100%，高度须在 5% 到 35% 之间。", true);
    return;
  }
  project.subtitle_mask = { enabled: $("mask-enabled").checked, top, height };
  renderMaskControls();
  renderPreview();
  later();
}

function renderPreview(result) {
  maskObserver?.disconnect();
  const screen = $("screen");
  const shot = currentShot();
  const asset = !result && shot ? mediaById(shot.asset_id) : null;
  screen.replaceChildren();
  $("preview-title").textContent = result ? "成片预览" : "镜头预览";
  $("return-shot").hidden = !result;
  $("download").hidden = !exportUrl;
  if (exportUrl) $("download").href = exportUrl + "?download";
  $("preview-note").textContent = result ? "" : (asset?.name || "");
  if (!result && !asset) {
    screen.append(element("p", shot ? "选择一个图片或视频素材" : "选择分镜查看画面", "empty-msg"));
    return;
  }
  if (asset?.kind === "image") {
    const image = element("img");
    image.src = assetUrl(asset);
    image.alt = asset.name;
    screen.append(image);
    return;
  }
  const video = element("video");
  video.controls = true;
  video.playsInline = true;
  video.src = result || assetUrl(asset);
  if (shot && !result) {
    const start = Number(shot.start || 0);
    const end = Number(shot.end || asset.duration);
    video.onloadedmetadata = () => { video.currentTime = start; };
    video.ontimeupdate = () => { if (!video.seeking && video.currentTime >= end) video.pause(); };
    video.onplay = () => { if (video.currentTime < start || video.currentTime >= end) video.currentTime = start; };
    video.onerror = () => { $("preview-note").textContent = "浏览器无法预览此编码，仍可尝试导出。"; };
  }
  screen.append(video);
  const mask = project.subtitle_mask ?? defaultMask;
  if (mask.enabled && !result && asset?.kind === "video") {
    const overlay = element("div", "", "preview-mask");
    overlay.hidden = true;
    overlay.setAttribute("aria-hidden", "true");
    screen.append(overlay);
    const position = () => {
      if (!video.videoWidth || !video.videoHeight) return;
      const scale = Math.min(video.clientWidth / video.videoWidth, video.clientHeight / video.videoHeight);
      const width = video.videoWidth * scale;
      const height = video.videoHeight * scale;
      overlay.style.left = ((video.clientWidth - width) / 2) + "px";
      overlay.style.width = width + "px";
      overlay.style.top = ((video.clientHeight - height) / 2 + height * mask.top / 100) + "px";
      overlay.style.height = height * mask.height / 100 + "px";
      overlay.hidden = false;
    };
    video.addEventListener("loadedmetadata", position);
    maskObserver = new ResizeObserver(position);
    maskObserver.observe(video);
  }
}

async function job(action, extra = {}) {
  if (busy) return;
  busy = true;
  $("plan").disabled = $("export").disabled = $("project-list").disabled = $("new-project").disabled = true;
  renderInspector();
  try {
    await saveNow();
    const path = projectPath();
    let result = await api(path + "/jobs", { action, ...extra });
    while (["queued", "running"].includes(result.state)) {
      notify(result.message, true);
      await new Promise(resolve => setTimeout(resolve, 850));
      result = await api("/api/jobs/" + result.id);
    }
    if (result.state === "failed") throw new Error(result.message);
    if (action === "plan") {
      if (project.shots.length && !window.confirm("用新脚本替换当前分镜？")) { notify("已保留现有分镜"); return; }
      project.shots = result.shots;
      selected = result.shots[0]?.id;
      await saveNow();
      renderShots(); renderPreview();
      notify("分镜已生成");
    } else if (action === "narrate") {
      const additions = new Map(result.narration.map(row => [row.id, row]));
      let count = 0;
      for (const shot of project.shots) {
        const addition = additions.get(shot.id);
        if (addition && !shot.narration?.trim()) {
          shot.narration = addition.narration;
          shot.audio = addition.audio;
          count++;
        }
      }
      await saveNow();
      renderShots();
      notify(count ? "已补写 " + count + " 个镜头的旁白，导出时会自动配音并生成字幕。" : "对应镜头已经有旁白。");
    } else if (action === "asr") {
      notify("");
      showSubtitle(mediaById(extra.asset_id), result.srt, result.estimated);
    } else if (action === "export") {
      exportUrl = result.url;
      renderPreview(result.url);
      notify("成片已导出");
    } else {
      project.assets.push(result.asset);
      renderAssets();
      notify("素材已生成。可在左侧「素材库」查看并用于当前分镜。");
    }
  } catch (error) { readError(error); }
  finally {
    busy = false;
    $("plan").disabled = $("export").disabled = $("project-list").disabled = $("new-project").disabled = false;
    renderInspector();
  }
}

async function listProjects() {
  const items = await api("/api/projects");
  options($("project-list"), [["", "选择项目"], ...items.map(p => [p.id, p.name])], project?.id);
  return items;
}
async function open(id) {
  if (project) await saveNow();
  project = id ? await api("/api/projects/" + id) : undefined;
  selected = project?.shots[0]?.id;
  exportUrl = undefined;
  renderProject();
}
function createDialog(mode = "drama") {
  if (busy) return;
  $("new-mode").value = mode;
  $("new-name").value = "";
  $("create-dialog").showModal();
  $("new-name").focus();
}
document.querySelectorAll("[data-create]").forEach(button => { button.onclick = () => createDialog(button.dataset.create); });
$("new-project").onclick = () => createDialog();
$("cancel-create").onclick = () => $("create-dialog").close();
$("create-form").onsubmit = async event => {
  event.preventDefault();
  try {
    const created = await api("/api/projects", { name: $("new-name").value, mode: $("new-mode").value });
    await open(created.id);
    $("create-dialog").close();
    await listProjects();
  } catch (error) { readError(error); }
};
$("project-list").onchange = event => open(event.target.value).then(listProjects).catch(readError);
$("project-name").oninput = event => { project.name = event.target.value; later(); };
$("project-name").onchange = () => saveNow().then(listProjects).catch(readError);
$("source").oninput = event => { project.source = event.target.value; later(); };
$("plot-context").oninput = event => { project.plot_context = event.target.value; later(); };
$("music").onchange = event => { project.music_id = event.target.value; later(); };
$("upload").onclick = () => $("files").click();
$("files").onchange = async event => {
  const current = project;
  const path = projectPath();
  const files = [...event.target.files];
  event.target.value = "";
  const errors = [];
  for (const file of files) {
    try {
      notify("正在导入 " + file.name, true);
      current.assets.push(await api(path + "/media", file, true));
    } catch (error) { errors.push(file.name + " · " + error.message); }
  }
  if (project === current) { renderAssets(); renderInspector(); }
  notify(errors.length ? errors.join("\n") : "素材已导入", errors.length > 0);
};
$("srt").onchange = async event => {
  const file = event.target.files[0];
  event.target.value = "";
  if (!file) return;
  const current = project;
  const id = subtitleAsset;
  try {
    const bytes = await file.arrayBuffer();
    const prefix = new Uint8Array(bytes);
    let encoding = prefix[0] === 0xff && prefix[1] === 0xfe ? "utf-16le" : prefix[0] === 0xfe && prefix[1] === 0xff ? "utf-16be" : "utf-8";
    let text;
    try { text = new TextDecoder(encoding, { fatal: true }).decode(bytes); }
    catch { text = new TextDecoder("gb18030").decode(bytes); }
    await api("/api/projects/" + current.id + "/subtitle", { id, text });
    const asset = current.assets.find(a => a.id === id);
    if (asset) asset.srt = text;
    if (project === current) renderAssets();
    notify("已挂载原片字幕");
  } catch (error) { readError(error); }
};
$("add-shot").onclick = () => {
  const shot = { id: crypto.randomUUID().replaceAll("-", ""), title: "镜头 " + (project.shots.length + 1), audio: "voice", duration: 4, start: 0, end: 0 };
  project.shots.push(shot); selected = shot.id;
  later(); renderShots(); renderInspector(); renderPreview();
};
function deleteShot(id) {
  const index = project.shots.findIndex(shot => shot.id === id);
  if (index < 0) return;
  project.shots.splice(index, 1);
  if (selected === id) selected = (project.shots[index] ?? project.shots[index - 1])?.id;
  renderShots();
  renderInspector();
  renderPreview();
  saveNow().then(() => notify("分镜已删除。")).catch(() => {});
}
$("delete-shot").onclick = () => deleteShot(selected);
$("return-shot").onclick = () => renderPreview();
$("export").onclick = () => job("export");
function showSubtitle(asset, text, estimated) {
  activeSubtitle = { project, asset, estimated: Boolean(estimated) };
  $("subtitle-content").value = text;
  $("subtitle-info").textContent = asset.name + (estimated ? " · 部分时间轴根据停顿估算，剪辑前请检查。" : "");
  $("subtitle-error").textContent = "";
  $("subtitle-dialog").showModal();
}
$("subtitle-close").onclick = () => $("subtitle-dialog").close();
$("subtitle-apply").onclick = async () => {
  const { project: owner, asset, estimated } = activeSubtitle;
  const text = $("subtitle-content").value;
  try {
    await api("/api/projects/" + owner.id + "/subtitle", { id: asset.id, text, estimated });
    asset.srt = text;
    asset.srt_estimated = estimated;
    if (project === owner) renderAssets();
    $("subtitle-dialog").close();
    notify("已保存字幕");
  } catch (error) { $("subtitle-error").textContent = error.message; }
};
$("subtitle-download").onclick = () => {
  const url = URL.createObjectURL(new Blob([$("subtitle-content").value], { type: "text/plain;charset=utf-8" }));
  const link = element("a");
  link.href = url;
  link.download = activeSubtitle.asset.name.replace(/\.[^.]+$/, "") + ".srt";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};

const settingsForm = $("settings-form");
const field = name => settingsForm.elements.namedItem(name);
const voiceChoices = () => [["", "请选择参考音频"], ...voiceLibrary.map(item => [item.id, item.name])];

function readVoiceOptions(value) {
  const { reference_id, emotion, emotion_strength, speech_speed } = value;
  return { reference_id, emotion, emotion_strength: Number(emotion_strength), speech_speed: Number(speech_speed) };
}
function formSettings() {
  const values = Object.fromEntries(new FormData(settingsForm));
  return { ...values, ...readVoiceOptions(values), source_captions: field("source_captions").checked,
    clear_key: field("clear_key").checked };
}
function showSettingsMessage(text) {
  $("settings-message").textContent = text;
  $("settings-message").hidden = !text;
}
function renderReferenceAudio() {
  const audio = $("voice-reference");
  const ref = voiceLibrary.find(item => item.id === field("reference_id").value);
  audio.hidden = !ref;
  if (ref) {
    audio.src = "/voices/" + ref.file;
  } else {
    audio.removeAttribute("src");
    audio.load();
  }
}
function renderSettingsPanels() {
  const isIndex = field("tts_engine").value === "index";
  $("index-options").hidden = !isIndex;
  $("edge-voice-label").hidden = isIndex;
  $("asr-model-label").hidden = field("asr_engine").value !== "compatible";
}
$("settings-open").onclick = async () => {
  try {
    [studioSettings, voiceLibrary] = await Promise.all([api("/api/settings"), api("/api/voices")]);
    options(field("emotion"), emotionOptions, studioSettings.emotion);
    options(field("reference_id"), voiceChoices(), studioSettings.reference_id);
    for (const [key, value] of Object.entries(studioSettings)) {
      const control = field(key);
      if (!control) continue;
      if (control.type === "checkbox") control.checked = Boolean(value);
      else control.value = value;
    }
    field("llm_api_key").value = "";
    field("llm_api_key").placeholder = studioSettings.llm_key_set ? "已保存，留空保留现有 Key" : "输入 API Key";
    field("clear_key").checked = false;
    $("voice-result").hidden = true;
    $("settings-status").textContent = "";
    showSettingsMessage("");
    renderSettingsPanels();
    renderReferenceAudio();
    $("settings-dialog").showModal();
  } catch (error) { readError(error); }
};
$("settings-close").onclick = () => $("settings-dialog").close();
document.querySelectorAll("[data-pane]").forEach(button => {
  button.onclick = () => {
    document.querySelectorAll("[data-pane]").forEach(tab => {
      tab.setAttribute("aria-pressed", tab === button);
      $("settings-" + tab.dataset.pane).hidden = tab !== button;
    });
  };
});
field("tts_engine").onchange = renderSettingsPanels;
field("asr_engine").onchange = renderSettingsPanels;
field("reference_id").onchange = renderReferenceAudio;
settingsForm.onsubmit = async event => {
  event.preventDefault();
  try {
    studioSettings = await api("/api/settings", formSettings());
    $("settings-dialog").close();
    if (project) renderInspector();
    notify("设置已保存");
  } catch (error) { showSettingsMessage(error.message); }
};
$("voice-upload").onclick = () => $("voice-files").click();
$("voice-files").onchange = async event => {
  const files = [...event.target.files];
  event.target.value = "";
  const errors = [];
  let last;
  for (const file of files) {
    showSettingsMessage("正在导入 " + file.name);
    try {
      last = await api("/api/voices", file, true);
      voiceLibrary.unshift(last);
    } catch (error) { errors.push(file.name + " · " + error.message); }
  }
  if (last) options(field("reference_id"), voiceChoices(), last.id);
  renderReferenceAudio();
  showSettingsMessage(errors.length ? errors.join(" / ") : "参考音频已加入音频库，保存设置可将所选音频设为默认。");
};
$("settings-check").onclick = async () => {
  const status = $("settings-status");
  status.textContent = "正在检测已保存的地址…";
  try {
    const data = await api("/api/settings/status");
    status.textContent = "IndexTTS " + (data.index_url ? "已连接" : "未响应") +
      " · 字幕服务 " + (data.asr_url ? "已连接" : "未响应");
  } catch (error) { status.textContent = error.message; }
};
$("voice-try").onclick = async () => {
  const button = $("voice-try");
  button.disabled = true;
  try {
    const values = formSettings();
    let result = await api("/api/settings/preview", { engine: values.tts_engine,
      voice: values.voice, index_url: values.index_url, text: $("voice-sample").value, voice_options: readVoiceOptions(values) });
    while (["queued", "running"].includes(result.state)) {
      showSettingsMessage(result.message);
      await new Promise(resolve => setTimeout(resolve, 850));
      result = await api("/api/jobs/" + result.id);
    }
    if (result.state === "failed") throw new Error(result.message);
    $("voice-result").src = result.url;
    $("voice-result").hidden = false;
    showSettingsMessage("试听已生成。");
  } catch (error) { showSettingsMessage(error.message); }
  finally { button.disabled = false; }
};

$("planning-mode").onchange = event => {
  project.planning_preset = event.target.value;
  renderPlanning();
  later();
};
$("note").oninput = event => {
  project.planning_note = event.target.value;
  later();
};
function planningDirection() {
  const preset = selectedPlanningPreset();
  const custom = $("note").value.trim();
  return [preset.direction, custom && "用户要求：" + custom].filter(Boolean).join("\n");
}
$("narration-ratio").oninput = event => {
  const control = event.target;
  if (!control.validity.valid) return;
  project.narration_ratio = control.value === "" ? null : control.valueAsNumber;
  later();
};
$("mute-original").onchange = event => {
  project.mute_original_during_voice = event.target.checked;
  later();
};
$("narrate").onclick = () => job("narrate", { note: planningDirection() });
$("mask-enabled").onchange = updateMask;
$("mask-top").onchange = updateMask;
$("mask-height").onchange = updateMask;
$("plan").onclick = () => {
  if (project.mode === "drama" && !$("narration-ratio").reportValidity()) return;
  const preset = selectedPlanningPreset();
  const custom = $("note").value.trim();
  if (preset.id === customPlanning.id && !custom) {
    notify("请先填写自定义编剧方向。");
    $("note").focus();
    return;
  }
  const note = planningDirection();
  job("plan", { target: $("target").valueAsNumber, note });
};
window.addEventListener("beforeunload", event => {
  if (saveTimer) { event.preventDefault(); event.returnValue = ""; }
});
(async () => {
  renderProject();
  const [items, values, references] = await Promise.all([listProjects(), api("/api/settings"), api("/api/voices")]);
  studioSettings = values;
  voiceLibrary = references;
  if (items.length) { await open(items[0].id); $("project-list").value = project.id; }
})().catch(readError);
