"use strict";
const byId = id => document.getElementById(id);
const sample = byId("sample"), file = byId("file");
const controls = Array.from(byId("settings").elements);
const state = byId("state"), feedback = byId("feedback"), results = byId("results");
const catalog = new Map();
let lastManifest = null;
let objectUrls = [];

function el(tag, text, css) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (css) node.className = css;
  return node;
}

function reset() {
  for (const url of objectUrls) URL.revokeObjectURL(url);
  objectUrls = [];
  lastManifest = null;
  for (const id of ["heads", "attempts", "count"]) byId(id).textContent = "—";
  byId("export").disabled = true;
  byId("input-meta").hidden = true;
  byId("result-tag").textContent = "";
  feedback.textContent = "";
  state.textContent = "待分析";
  state.className = "status muted";
  results.replaceChildren(el("p", "选择镜像并运行分析后，这里会显示候选图像、SHA-256 和字节区间。", "empty"));
}

function objectUrl(blob) {
  const url = URL.createObjectURL(blob);
  objectUrls.push(url);
  return url;
}

function drawRanges(parent, layout, index, count, bytes) {
  const block = el("div", undefined, "ranges");
  const summary = el("div", undefined, "range-top");
  const title = count > 1 ? "物理布局 " + (index + 1) : "物理布局";
  summary.append(el("b", title), el("span", layout.length === 1 ? "连续区间" :
      (layout[0][0] > layout[1][0] ? "尾片位于头片之前" : "顺序双片")));
  const track = el("div", undefined, "track");
  track.setAttribute("aria-hidden", "true");
  layout.forEach(([start, end], i) => {
    const seg = el("i", undefined, i ? "segment next" : "segment");
    seg.style.left = (100 * start / bytes) + "%";
    seg.style.width = (100 * (end - start) / bytes) + "%";
    track.append(seg);
  });
  const text = layout.map(([a,b]) => "[" + a + ", " + b + ")").join(" → ");
  block.append(summary, track, el("div", "重组顺序　" + text + "  B", "extent"));
  parent.append(block);
}

function drawCandidate(parent, candidate, index, encoded, bytes) {
  const binary = Uint8Array.from(atob(encoded), ch => ch.charCodeAt(0));
  const url = objectUrl(new Blob([binary], {type:"image/jpeg"}));
  const card = el("section", undefined, "candidate");
  const top = el("div", undefined, "candidate-top");
  const img = el("img");
  img.src = url;
  img.alt = "恢复候选 " + (index+1) + " 的预览";
  const body = el("div");
  body.append(el("h4", "候选 " + (index+1) + " · " + candidate.bytes.toLocaleString("en-US") + " B"),
              el("div","SHA-256","tiny"), el("code",candidate.sha256,"hash"));
  const download = el("a","下载 JPEG","download");
  download.download = candidate.file;
  download.href = url;
  top.append(img,body,download);
  card.append(top);
  candidate.layouts.forEach((layout,i) => drawRanges(card,layout,i,candidate.layouts.length,bytes));
  parent.append(card);
}

function render(manifest, files, name) {
  lastManifest = {...manifest, input_name: name};
  const groupStatus = {
    none: ["无候选","muted"], unique: ["唯一候选",""], ambiguous: ["多个候选","warn"]
  };
  byId("heads").textContent = manifest.headers.length;
  byId("attempts").textContent = manifest.headers.reduce((n,h) => n + h.attempts,0);
  byId("count").textContent = manifest.headers.reduce((n,h) => n + h.candidates.length,0);
  byId("input-name").textContent = name + " · " + manifest.image_bytes.toLocaleString("en-US") + " B";
  byId("input-hash").textContent = "SHA-256  " + manifest.image_sha256;
  byId("input-meta").hidden = false;
  byId("result-tag").textContent = manifest.mode === "gap" ? "双片段搜索" : "仅连续区间";
  state.textContent = "已完成";
  state.className = "status";
  byId("export").disabled = false;
  results.replaceChildren();
  if (!manifest.headers.length) {
    results.append(el("p","在所选扇区边界上未识别到 JPEG 文件头。","empty"));
    return;
  }
  manifest.headers.forEach((header,i) => {
    const group = el("details",undefined,"header-group");
    group.open = i === 0;
    const summary = el("summary");
    const [status, css] = groupStatus[header.status];
    summary.append("文件头　0x" + header.offset.toString(16).toUpperCase().padStart(8,"0"),
                   el("span",status,"status " + css));
    group.append(summary,el("p","起始偏移 " + header.offset + " B · 检验 " + header.attempts + " 个布局","subnote"));
    if (!header.candidates.length) group.append(el("p","当前参数下没有通过格式与解码检查的完整候选。","invalid"));
    else if (header.status === "ambiguous") group.append(el("p","有多种不同内容通过检查。已保留全部候选供复核。","invalid"));
    header.candidates.forEach((c,j) => drawCandidate(group,c,j,files[c.file],manifest.image_bytes));
    results.append(group);
  });
}

byId("settings").addEventListener("change", event => {
  if (event.target === file && file.files.length) sample.value = "";
  if (event.target === sample) file.value = "";
  byId("upload-label").textContent = file.files[0]?.name || "选择本地镜像";
  reset();
});

byId("settings").addEventListener("submit", async event => {
  event.preventDefault();
  reset();
  const selectedFile = file.files[0], demo = catalog.get(sample.value);
  if (!selectedFile && !demo) {
    feedback.textContent = "请从列表选择演示镜像，或选择一个本地文件。";
    return;
  }
  const query = new URLSearchParams({mode:byId("mode").value,sector:byId("sector").value,limit:byId("limit").value});
  controls.forEach(control => control.disabled = true);
  state.textContent = "分析中";
  const run = byId("run");
  run.textContent = "正在分析…";
  try {
    let input = selectedFile;
    if (!input) {
      const response = await fetch(demo.url);
      if (!response.ok) throw Error("无法读取演示镜像。");
      input = await response.blob();
    }
    if (!input.size || input.size > 16*1024*1024) throw Error("请选择大小在 1 字节至 16 MiB 之间的镜像。");
    const response = await fetch("/api/analyze?" + query, {
      method:"POST",headers:{"Content-Type":"application/octet-stream"},body:input
    });
    const reply = await response.json();
    if (!response.ok) throw Error(reply.error || "分析失败。");
    render(reply.manifest,reply.files,selectedFile?.name || demo.id + ".img");
  } catch (err) {
    state.textContent = "未完成";
    state.className = "status fail";
    feedback.textContent = err.message;
  } finally {
    controls.forEach(control => control.disabled = false);
    run.textContent = "运行分析 →";
  }
});

byId("export").addEventListener("click", () => {
  if (!lastManifest) return;
  const content = JSON.stringify(lastManifest,null,2) + "\n";
  const url = URL.createObjectURL(new Blob([content],{type:"application/json"}));
  const a = el("a");
  a.href = url;
  a.download = "manifest.json";
  a.click();
  setTimeout(() => URL.revokeObjectURL(url),1000);
});

async function loadSamples() {
  const response = await fetch("/api/samples");
  if (!response.ok) throw Error("无法载入演示镜像列表。");
  const {samples} = await response.json();
  for (const entry of samples) {
    catalog.set(entry.id,entry);
    const option = el("option",entry.name + "　/　" + entry.id + ".img");
    option.value = entry.id;
    sample.append(option);
  }
  if (!file.files.length) sample.value = "reverse";
}
loadSamples().catch(error => feedback.textContent = error.message);
