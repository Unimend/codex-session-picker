"use strict";
const $ = (id) => document.getElementById(id);
// The random fragment is never included in HTTP request URLs.
const secret = location.hash.slice(1) || sessionStorage.getItem("picker");
if (secret) sessionStorage.setItem("picker", secret);
history.replaceState(null, "", location.pathname);
let pending = Promise.resolve();
async function request(op, extra) {
  const response = await fetch("/api", {
    method: "POST",
    credentials: "omit",
    headers: { "Content-Type": "application/json", "X-Picker": secret || "" },
    body: JSON.stringify({ op, ...extra }),
  });
  if (!response.ok) throw new Error("本地连接不可用，请重新启动工具。");
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let tail = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    const lines = (tail + value).split("\n");
    tail = lines.pop();
    for (const line of lines) if (line) receive(JSON.parse(line));
  }
  if (tail) receive(JSON.parse(tail));
}
function post(op, extra = {}) {
  pending = pending
    .then(() => request(op, extra))
    .catch(() =>
      receive({
        kind: "error",
        message: "本机服务未连接，请从启动窗口重新打开。",
      }),
    );
}
setInterval(() => {
  if (!busy) post("ping");
}, 45000);
$("refresh").onclick = () => {
  pending.then(() => location.reload());
};
let projects = [],
  area = "every",
  rows = [],
  chosen = new Set(),
  visible = [],
  tab = "all",
  flags = {},
  busy = "",
  unsaved = 0;
const txt = (s) =>
  String(s ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const size = (n) =>
  n >= 1e9
    ? (n / 1e9).toFixed(2) + " GB"
    : n >= 1e6
      ? (n / 1e6).toFixed(1) + " MB"
      : Math.ceil(n / 1e3) + " KB";
const selected = () => rows.filter((x) => chosen.has(x.id));
const folderIcon =
  '<svg width="16" height="16" viewBox="0 0 20 20"><path d="M2 16V4h6l2 2h7v3M2 16l3-7h14l-3 7Z"/></svg>';
const matchesTab = (x) =>
  tab === "any" ||
  (tab === "all"
    ? !x.archive
    : tab === "archive"
      ? x.archive
      : x.split || x.parent);
const region = (x) =>
  area === "pick"
    ? chosen.has(x.id)
    : area === "base"
      ? !x.project
      : area === "projects"
        ? !!x.project
        : area === "every" || x.project === area;
function sides() {
  const line = (key, title, count, folder = false) =>
    '<button class="' +
    (key === area ? "on " : "") +
    (count ? "" : "zero") +
    '" data-key="' +
    txt(key) +
    '" title="' +
    txt(title) +
    '" aria-pressed="' +
    (key === area) +
    '">' +
    (folder ? folderIcon : "") +
    "<span>" +
    txt(title) +
    "</span><b>" +
    count +
    "</b></button>";
  $("sources").innerHTML =
    line(
      "projects",
      "全部项目",
      rows.filter((x) => x.project && matchesTab(x)).length,
    ) +
    line(
      "base",
      "未分项目",
      rows.filter((x) => !x.project && matchesTab(x)).length,
    ) +
    line("every", "全部对话", rows.filter(matchesTab).length) +
    line("pick", "已选择", chosen.size);
  $("groupCount").textContent = "项目  ·  " + projects.length;
  $("groupTip").textContent = {
    all: "未归档",
    archive: "已归档",
    any: "含归档",
    split: "分段 / 分支",
  }[tab];
  $("folders").innerHTML = projects
    .map((p) =>
      line(
        p.key,
        p.name,
        rows.filter((x) => x.project === p.key && matchesTab(x)).length,
        true,
      ),
    )
    .join("");
}
document.querySelector("aside").onclick = (e) => {
  const target = e.target.closest("button[data-key]");
  if (!target) return;
  area = target.dataset.key;
  $("q").value = "";
  $("month").value = "";
  setTab(area === "pick" ? "any" : tab);
  render(true);
};
function setTab(t) {
  tab = t;
  for (let b of $("filters").children)
    b.classList.toggle("on", b.dataset.tab === tab);
}
function render(reset = false) {
  sides();
  const label =
    {
      projects: "全部项目",
      base: "未分项目",
      pick: "已选择",
      every: "全部对话",
    }[area] ||
    projects.find((p) => p.key === area)?.name ||
    "项目";

  const s = $("q").value.trim().toLowerCase(),
    m = $("month").value,
    t = $("sort").value;
  visible = rows.filter(
    (x) =>
      region(x) &&
      matchesTab(x) &&
      x.created.startsWith(m) &&
      [x.id, x.title, x.folder, x.group, x.model]
        .join(" ")
        .toLowerCase()
        .includes(s),
  );
  visible.sort((a, b) =>
    t === "size"
      ? b.bytes - a.bytes
      : t === "old"
        ? a.created.localeCompare(b.created)
        : b[t].localeCompare(a[t]),
  );
  $("list").innerHTML =
    visible
      .map(
        (x) =>
          '<label class="row ' +
          (chosen.has(x.id) ? "checked" : "") +
          '" title="' +
          txt(x.title + " · " + x.id) +
          '"><input type="checkbox" value="' +
          x.id +
          '" ' +
          (chosen.has(x.id) ? "checked " : "") +
          (!x.valid ? "disabled" : "") +
          '><div><div class="title">' +
          (!x.valid ? '<i class="tag">缺少文件</i>' : "") +
          (x.fallback ? '<span class="tag">日志提取</span>' : "") +
          (x.archive ? '<span class="tag">归档</span>' : "") +
          (x.split ? '<span class="tag">分段</span>' : "") +
          (x.parent ? '<span class="tag">分支</span>' : "") +
          (x.bytes > 1e9 ? '<span class="tag">大文件</span>' : "") +
          txt(x.title) +
          '</div><div class="desc">' +
          (x.group ? "<b>" + txt(x.group) + "</b>　·　" : "") +
          txt(
            x.created.slice(0, 10) +
              " 创建" +
              (x.group ? "" : "　·　" + x.folder),
          ) +
          '</div></div><span class="muted model">' +
          txt(
            x.model
              .replace(/^gpt-/, "GPT-")
              .replace("-astra", " Astra")
              .replace("-sol", " Sol"),
          ) +
          '</span><span class="muted" title="' +
          txt(x.mtime) +
          '">' +
          txt(x.mtime.slice(0, 10)) +
          '</span><span class="muted ' +
          (x.bytes > 1e9 ? "big" : "") +
          '">' +
          size(x.bytes) +
          "</span></label>",
      )
      .join("") ||
    '<div id="empty">' +
      (area === "pick" && !chosen.size
        ? "尚未勾选对话，请先从左侧选择项目。"
        : !rows.some(region)
          ? "此范围暂无本地对话。"
          : "没有符合条件的对话，请检查归档、搜索或月份筛选。") +
      "</div>";
  if (reset) $("list").scrollTop = 0;
  $("scope").textContent = label + "  ·  " + visible.length + " 条";
  $("scope").title = label;

  let n = visible.filter((x) => chosen.has(x.id)).length,
    cap = visible.filter((x) => x.valid).length;
  $("all").disabled = !cap;
  $("all").checked = !!cap && n === cap;
  $("all").indeterminate = n > 0 && n < cap;
  $("next").disabled = $("clear").disabled = !chosen.size;
  $("count").textContent =
    "已选 " +
    chosen.size +
    " / " +
    rows.length +
    " 条" +
    (chosen.size
      ? "　·　原文件 " + size(selected().reduce((n, r) => n + r.bytes, 0))
      : "");
}
function save() {
  unsaved++;
  $("status").textContent = "正在保存勾选…";
  post("save", { ids: [...chosen] });
  render();
}
$("list").onchange = (e) => {
  let el = e.target;
  el.checked ? chosen.add(el.value) : chosen.delete(el.value);
  save();
};
$("all").onchange = (e) => {
  visible
    .filter((x) => x.valid)
    .forEach((x) =>
      e.target.checked ? chosen.add(x.id) : chosen.delete(x.id),
    );
  save();
};
$("clear").onclick = () => {
  chosen.clear();
  save();
};
$("filters").onclick = (e) => {
  if (!e.target.dataset.tab) return;
  setTab(e.target.dataset.tab);
  render(true);
};
$("q").oninput = $("month").onchange = $("sort").onchange = () => render(true);
function review() {
  let raw = $("raw").checked,
    sel = selected();
  $("ok").disabled = false;
  $("scan").disabled = false;
  $("reviewTitle").textContent = "核对已选的 " + chosen.size + " 条对话";
  $("review").innerHTML = sel
    .map(
      (x) =>
        "<div><b>" +
        txt((x.group ? "[" + x.group + "] " : "") + x.title) +
        (x.fallback ? "（从日志提取）" : "") +
        "</b>" +
        (x.parent
          ? "<p>源自「" +
            txt(
              rows.find((p) => p.id === x.parent)?.title || "原会话不在本清单",
            ) +
            "」" +
            (chosen.has(x.parent) ? "（也已勾选）" : "（未勾选）") +
            "，分支文字可能含早期问答。</p>"
          : "") +
        (flags[x.id]
          ? "<p>" + txt(flags[x.id].join(" · ") || "未匹配到预设特征") + "</p>"
          : "") +
        "</div>",
    )
    .join("");
  $("note").textContent =
    (sel.some((x) => x.fallback)
      ? "部分文字从日志提取，可能不完整或包含环境信息。"
      : "") +
    (raw && sel.some((x) => x.parent) ? "分支续聊可能依赖原会话。" : "") +
    (raw && sel.some((x) => x.split)
      ? "分段记录可能缺少早期原始日志，请一并保留文字备份。"
      : "") +
    (raw && sel.some((x) => x.archive)
      ? "已归档记录可能不会在 Orca 中显示。"
      : "") +
    "检查仅提示常见凭据、邮箱、图片和工具输出，无法识别全部敏感内容，也不会自动脱敏。";
}
function reset() {
  flags = {};
  $("ok").checked = false;
  $("export").disabled = true;
  $("progress").textContent = "";
  review();
}
$("next").onclick = () => {
  reset();
  $("confirm").showModal();
};
$("raw").onchange = $("textMode").onchange = reset;
$("ok").onchange = () => ($("export").disabled = !$("ok").checked);
$("back").onclick = () => $("confirm").close();
$("confirm").oncancel = (e) => {
  if (busy) e.preventDefault();
};
function lock(op) {
  busy = op;
  for (let id of ["ok", "scan", "raw", "textMode", "back"])
    $(id).disabled = !!op;
  $("export").disabled = !!op || !$("ok").checked;
}
for (let op of ["scan", "export"])
  $(op).onclick = () => {
    if (op === "export" && !$("ok").checked) return;
    lock(op);
    $("progress").textContent = "正在准备…";
    post(op, {
      ids: [...chosen],
      raw: $("raw").checked,
      confirmed: $("ok").checked,
    });
  };
$("close").onclick = () => $("done").close();
$("reveal").onclick = () => post("show");
function receive(v) {
  switch (v.kind) {
    case "load":
      projects = v.projects;
      rows = v.rows;
      $("warning").hidden = !v.warnings.length;
      $("warning").textContent = v.warnings.join(" ");
      chosen = new Set(
        v.saved.filter((i) => rows.some((x) => x.id === i && x.valid)),
      );
      $("meta").textContent =
        projects.length +
        " 个项目　·　" +
        rows.filter((r) => r.project && !r.archive).length +
        " 条项目对话，另有 " +
        rows.filter((r) => r.project && r.archive).length +
        " 条已归档　·　未分项目 " +
        rows.filter((r) => !r.project).length +
        " 条（含归档）";
      for (let m of [...new Set(rows.map((x) => x.created.slice(0, 7)))]
        .filter(Boolean)
        .sort()
        .reverse())
        $("month").add(new Option(m, m));
      $("status").textContent = chosen.size
        ? "已恢复本机的勾选记录"
        : "只导出勾选项，选择自动保存在本机";
      render();
      break;
    case "save":
      if (--unsaved === 0)
        $("status").textContent = "勾选已保存在本机，尚未更改原始对话";
      break;
    case "progress":
      $("progress").textContent =
        (busy === "scan" ? "正在检查" : "正在打包并校验") +
        "　" +
        v.index +
        " / " +
        v.total +
        "　" +
        rows.find((x) => x.id === v.id).title.slice(0, 19);
      break;
    case "flags":
      flags[v.id] = v.flags;
      review();
      break;
    case "scanned":
      lock("");
      $("ok").checked = false;
      $("export").disabled = true;
      $("progress").textContent = "检查完成，请逐条核对上方提示。";
      break;
    case "exported":
      lock("");
      $("confirm").close();
      $("filename").textContent = v.name + "　·　共 " + chosen.size + " 条。";
      $("done").showModal();
      break;
    case "error":
      $("warning").hidden = false;
      $("warning").textContent = v.message;
      lock("");
      $($("confirm").open ? "progress" : "status").textContent = v.message;
      break;
  }
}
post("load");
