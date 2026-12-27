// ReleaseLane workbench. One file, no build step. All dynamic text passes through esc().

const KIND = { removed: "제거", deprecated: "폐기 예정", datatype: "타입 변경", unit: "단위 변경", unit_spelling: "단위 표기 변경", allowed: "허용값 변경", api_removed: "API 제거" };
const IMPACT = { loud: "읽기 실패", silent: "무음 변경", none: "영향 없음" };
const STAGE = { build: "빌드", unit: "단위 테스트", contract: "계약 정적 검사", start: "기동", service: "응답", behaviour: "동작 일치", degraded: "값 없음 처리" };
const ERROR = { not_found: "신호 없음", no_value: "값 없음", type_mismatch: "타입 불일치", api_unavailable: "API 미제공", wrong_value: "값 불일치", invented_value: "없는 값을 지어냄", no_response: "응답 없음" };
const RELEASE = { pending: "대기", starting: "기동 중", active: "운영 중", rolled_back: "자동 복구됨", failed: "복구 실패", refused: "거부", superseded: "교체됨", interrupted: "중단됨" };
const ARM = { blind: "변경 분석 없이 1회", oneshot: "변경 분석 포함 1회", loop: "실행 결과를 되돌려 최대 3회" };

const S = {
  meta: null, lanes: [], laneId: null, lane: null, view: "bench", tab: "patch",
  source: null, patch: null, files: null, file: null, hit: null, showAnswer: false,
  envs: new Set(), run: null, runKind: null, job: null, sel: null, stageLog: null, error: null,
  bench: null, recordedRelease: null, key: null, lastRelease: null, policy: "lane", experiments: null, ledger: null, contract: null, fleet: null, custom: {},
};

const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const short = (d) => (d || "").replace("sha256:", "").slice(0, 12);
const slug = (s) => String(s).replace(/[^A-Za-z0-9_.-]/g, "_");
const val = (v) => (v === null || v === undefined ? "없음" : typeof v === "object" ? JSON.stringify(v) : String(v));
const envLabel = (id) => id.replace("vss", "VSS ").replace("+kdb", " · Databroker ");
const when = (iso) => { const d = new Date(typeof iso === "number" ? iso * 1000 : iso); return isNaN(d) ? "" : d.toLocaleString("ko-KR", { hour12: false }); };

function session() {
  try {
    let id = localStorage.getItem("lane-session");
    if (!/^[a-f0-9]{16}$/.test(id || "")) {
      id = [...crypto.getRandomValues(new Uint8Array(8))].map((b) => b.toString(16).padStart(2, "0")).join("");
      localStorage.setItem("lane-session", id);
    }
    return id;
  } catch { return (S._sid ||= [...crypto.getRandomValues(new Uint8Array(8))].map((b) => b.toString(16).padStart(2, "0")).join("")); }
}

// --- data access: a live server, or files recorded from one -------------------------------------

const api = {
  live: false, base: "",
  async json(url, options) {
    const response = await fetch(url, options);
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.error?.message || body.detail || `요청 실패 (HTTP ${response.status})`);
    return body;
  },
  get(path) { return this.json(`${this.base}api/${path}`, { headers: { "x-lane-session": session() } }); },
  post(path, body) {
    const headers = { "content-type": "application/json", "x-lane-session": session() };
    const token = sessionStorage.getItem("lane-token");
    if (token) headers.authorization = `Bearer ${token}`;
    return this.json(`${this.base}api/${path}`, { method: "POST", headers, body: JSON.stringify(body || {}) });
  },
  file(path) { return this.json(`data/${path}.json`); },
  async start() {
    const wanted = new URLSearchParams(location.search).get("api");
    if (wanted && /^https:\/\/[a-z0-9.-]+\/?$/i.test(wanted)) this.base = wanted.replace(/\/?$/, "/");
    try { S.meta = await this.get("meta"); this.live = true; } catch { this.base = ""; S.meta = await this.file("meta"); this.live = false; }
  },
  lanes() { return this.live ? this.get("lanes") : this.file("lanes"); },
  lane(id) { return this.live ? this.get(`lanes/${encodeURIComponent(id)}`) : this.file(`lanes/${slug(id)}`); },
  preview(id, source) { return this.live ? this.post(`lanes/${encodeURIComponent(id)}/preview`, { source }) : this.file(`patches/${slug(id)}/${slug(source.id || "none")}`); },
  experiments() { return this.live ? this.get("experiments") : this.file("experiments"); },
  ledger() { return this.live ? this.get("ledger") : this.file("ledger"); },
  contract(from, to) { return this.live ? this.get(`contracts/diff?from=${from}&to=${to}&limit=500`) : this.file(`contracts/${from}-${to}`); },
  fleet(vss, broker) { return this.live ? this.get(`fleet?vss=${vss}&broker=${broker}`) : this.file(`fleet/${vss}-${broker}`); },
};

// --- rendering -----------------------------------------------------------------------------------

const root = document.getElementById("root");
let drawQueued = false;
function draw() {
  if (drawQueued) return;
  drawQueued = true;
  requestAnimationFrame(() => {
    drawQueued = false;
    const keep = document.activeElement?.id, edit = document.querySelector("textarea.edit");
    if (edit && S.files && S.file) S.files[S.file] = edit.value;
    root.className = S.view === "bench" ? "shell" : "";
    root.innerHTML = S.view === "bench" ? bench() : S.view === "experiments" ? experimentsPage() : ledgerPage();
    document.querySelectorAll(".views button").forEach((b) => b.classList.toggle("on", b.dataset.view === S.view));
    if (keep) document.getElementById(keep)?.focus();
  });
}

function header() {
  const mode = document.getElementById("mode");
  mode.className = "mode" + (api.live ? "" : " recorded");
  mode.innerHTML = api.live
    ? `<i></i>실시간 실행 · ${S.meta.mode === "local" ? "로컬 모드(직접 편집 가능)" : "공개 모드(준비된 수정안만 실행)"} · ${S.meta.runtime === "docker" ? "Docker 컨테이너" : "프로세스"}`
    : `<i></i>기록 재생 · ${esc(when(S.meta.recorded_at))} 실행분`;
  const notice = document.getElementById("notice");
  notice.hidden = api.live;
  if (!api.live) notice.textContent = "이 페이지는 실행 서버 없이 열렸습니다. 보이는 결과는 모두 저장된 실행 기록이며, 버전 조합을 바꾸면 그 조합의 기록을 보여 줍니다. 직접 실행하려면 저장소의 README에 있는 Docker 명령으로 서버를 띄우세요.";
  document.getElementById("toolchain").textContent = `VSS ${S.meta.contracts.map((c) => c.version).join(" · ")} / KUKSA Databroker ${S.meta.brokers.map((b) => b.version).join(" · ")} / v${S.meta.version}${/^[0-9a-f]{7}/.test(S.meta.revision || "") ? ` (${S.meta.revision.slice(0, 7)})` : ""}`;
}

function rail() {
  const items = S.lanes.map((l) => `
    <button class="lane-item ${l.id === S.laneId ? "on" : ""}" data-act="lane" data-id="${esc(l.id)}">
      <span class="id">${esc(l.id)}</span><span class="t">${esc(l.app_title)}</span>
      <span class="m"><span class="tag ${l.impact}">${IMPACT[l.impact]}</span>${l.from.vss === l.to.vss ? `Databroker ${esc(l.from.broker)}→${esc(l.to.broker)}` : `VSS ${esc(l.from.vss)}→${esc(l.to.vss)}`}${l.bridge ? " · 양쪽 지원" : ""}</span>
    </button>`).join("");
  const c = S.custom, apps = S.meta.apps || [];
  const app = apps.find((a) => a.name === c.app) || apps[0];
  const later = app ? S.meta.contracts.map((x) => x.version).filter((v, i, all) => i >= all.indexOf(app.home.vss)) : [];
  const custom = api.live && app ? `
    <div class="custom">
      <b class="small">직접 조합</b>
      <label>앱<select id="c-app" data-change="custom">${apps.map((a) => `<option value="${esc(a.name)}" ${a.name === app.name ? "selected" : ""}>${esc(a.title)} (VSS ${esc(a.home.vss)})</option>`).join("")}</select></label>
      <label>새 신호 계약<select id="c-vss" data-change="custom">${later.map((v) => `<option ${v === (c.vss || later.at(-1)) ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></label>
      <label>새 Databroker<select id="c-broker" data-change="custom">${S.meta.brokers.map((b) => `<option ${b.version === (c.broker || "0.7.2") ? "selected" : ""}>${esc(b.version)}</option>`).join("")}</select></label>
      <button class="btn sm" data-act="open-custom">이 조합 열기</button>
    </div>` : "";
  return `<aside class="rail"><h3>준비된 변경 ${S.lanes.length}건</h3>${items}${custom}</aside>`;
}

function bench() {
  if (!S.lane) return rail() + `<section class="work"><p class="loading">${S.error ? `<span class="err">${esc(S.error)}</span>` : "레인을 불러오는 중…"}</p></section>`;
  const l = S.lane.lane, a = S.lane.analysis;
  return rail() + `
  <section class="work">
    <div class="lane-head">
      <h1>${esc(l.app_title)} <span class="muted mono small">${esc(l.app)} · ${l.language === "cpp" ? "C++" : "Python"}</span></h1>
      <span class="route">신호 계약 <b>VSS ${esc(l.from.vss)} → ${esc(l.to.vss)}</b> · 브로커 <b>${esc(l.from.broker)} → ${esc(l.to.broker)}</b></span>
    </div>
    <div class="trap">${esc(l.title)}${l.prepared ? ` — ${esc(l.trap)}` : ""}${l.bridge ? " · 기존 차량과 새 차량에서 모두 동작해야 함" : ""}</div>
    ${track(a)}
    <div class="cols">
      <div class="stack">${impactPanel(a)}</div>
      <div class="panel">
        <div class="tabs" role="tablist">
          ${[["patch", "수정안"], ["verify", "검증"], ["release", "릴리스"]].map(([k, n]) => `<button role="tab" aria-selected="${S.tab === k}" class="${S.tab === k ? "on" : ""}" data-act="tab" data-id="${k}">${n}</button>`).join("")}
        </div>
        <div class="pad stack">${S.error ? `<div class="err">${esc(S.error)}</div>` : ""}${S.tab === "patch" ? patchTab() : S.tab === "verify" ? verifyTab() : releaseTab()}</div>
      </div>
    </div>
  </section>`;
}

function track(a) {
  const run = S.run, g = run?.gate, active = S.bench?.active;
  const of = (impact) => new Set(a.changes.filter((c) => c.impact === impact).map((c) => c.path)).size;
  const silent = of("silent"), loud = of("loud"), paths = new Set(a.changes.map((c) => c.path)).size;
  const steps = [
    ["patch", "1 계약 변경", a.changes.length ? `신호 ${paths}개 (무음 ${silent} · 읽기 실패 ${loud})` : "이 앱과 무관", a.changes.length ? (silent ? "hold" : "fail") : "pass"],
    ["patch", "2 영향 범위", a.files.length ? `파일 ${a.files.length}개` : "수정할 곳 없음", a.files.length ? "info" : "pass"],
    ["patch", "3 수정안", S.patch === null ? "선택 전" : S.patch.patch ? `${S.patch.patch.split("\n").filter((x) => /^[+-][^+-]/.test(x)).length}줄 변경` : "수정 없음", S.patch === null ? "" : "info"],
    ["verify", "4 검증", S.job && !run ? "실행 중" : g ? (g.decision === "approve" ? "배포 가능" : `보류: ${reasonShort(g.reasons[0])}`) : "실행 전", g ? (g.decision === "approve" ? "pass" : "hold") : ""],
    ["release", "5 릴리스", active ? `${RELEASE[active.state]} · ${short(active.artifact)}` : "배포 전", active ? (S.bench.health?.ok ? "pass" : "fail") : ""],
  ];
  return `<div class="track">${steps.map(([tab, n, v, cls]) => `<button class="gate ${cls} ${S.tab === tab ? "on" : ""}" data-act="tab" data-id="${tab}"><div class="n">${n}</div><div class="v">${esc(v)}</div></button>`).join("")}</div>`;
}
const reasonShort = (r) => !r ? "" : ({ build: "빌드 실패", unit: "단위 테스트 실패", contract: "계약 정적 검사", matrix: "버전 조합 실행 실패", undeclared_read: "선언 안 한 신호", not_run: "미실행" }[r.code] || (r.code.startsWith("guard:") ? "수정 범위 위반" : r.code));

function impactPanel(a) {
  const grouped = [];
  for (const c of a.changes) {
    const g = grouped.find((x) => x.path === c.path);
    if (g) { g.kinds.push(c); if (c.impact === "silent" || (c.impact === "loud" && g.impact === "none")) g.impact = c.impact; } else grouped.push({ ...c, kinds: [c] });
  }
  const changes = grouped.map((c) => {
    const b = c.before || {}, n = c.after;
    const rows = n ? [["타입", b.datatype, n.datatype], ["단위", b.unit, n.unit], ["허용값", (b.allowed || []).join(", "), (n.allowed || []).join(", ")]].filter(([, x, y]) => x || y) : [];
    const succ = (c.successors || []).slice(0, 4);
    return `<div class="change">
      <div class="hd"><span class="tag ${c.impact}">${IMPACT[c.impact]}</span>${c.kinds.map((k) => `<span class="tag line">${KIND[k.kind] || esc(k.kind)}</span>`).join("")}</div>
      <div class="path">${esc(c.path)}</div>
      ${c.kinds.map((k) => `<div class="small">${esc(k.detail)}</div>`).join("")}
      ${rows.length ? `<div class="kv"><span class="h"></span><span class="h">VSS ${esc(a.from)}</span><span class="h">VSS ${esc(a.to)}</span>${rows.map(([k, x, y]) => `<span class="k">${k}</span><span>${esc(x || "–")}</span><span class="${x !== y ? "diff" : ""}">${esc(y || "–")}</span>`).join("")}</div>` : ""}
      ${b.description ? `<div class="small muted">${esc(b.description)}</div>` : ""}
      ${c.references?.length ? `<ul class="refs">${c.references.map((r) => `<li><button data-act="ref" data-file="${esc(r.file)}" data-line="${r.line}">${esc(r.file)}:${r.line}</button><code>${esc(r.text)}</code></li>`).join("")}</ul>` : ""}
      ${succ.length ? `<div class="succ"><span class="muted">대체 후보 (자동 추정, 확정 아님)</span><ol>${succ.map((s) => `<li><meter class="bar" min="0" max="1" value="${Math.min(1, s.score).toFixed(2)}"></meter><code>${esc(s.path)}</code> <span class="muted">${esc((s.reasons || []).join(" · "))}</span></li>`).join("")}</ol></div>` : ""}
    </div>`;
  }).join("");
  const explore = S.contract ? contractTable() : "";
  const fleet = S.fleet ? `<table class="t"><tr><th>앱</th><th>영향</th><th>바뀐 신호</th></tr>${S.fleet.apps.map((f) => `<tr><td>${esc(f.title || f.app)}</td><td><span class="tag ${f.impact}">${IMPACT[f.impact]}</span></td><td class="mono small">${esc([...new Set((f.changes || []).map((c) => c.path))].join(", ") || "–")}</td></tr>`).join("")}</table>` : "";
  return `
  <div class="panel">
    <h2>계약 변경과 영향 <span class="r">VSS ${esc(a.from)} → ${esc(a.to)}</span></h2>
    ${changes || `<div class="empty">이 앱이 읽는 신호는 바뀌지 않았습니다. 수정 없이 다시 빌드해 확인하면 됩니다.</div>`}
    <div class="bt pad small muted">바뀌지 않은 신호: ${a.unaffected.length ? a.unaffected.map((p) => `<code>${esc(p)}</code>`).join(", ") : "없음"}${a.unknown?.length ? `<br>정적 분석으로 확정하지 못한 참조: ${a.unknown.map((u) => `<code>${esc(u.file)}:${u.line}</code>`).join(", ")}` : ""}</div>
  </div>
  <div class="panel">
    <h2>같은 변경이 다른 앱에 미치는 영향 <span class="r">VSS ${esc(S.lane.lane.to.vss)} · Databroker ${esc(S.lane.lane.to.broker)}</span></h2>
    <div class="pad">${fleet || `<button class="btn ghost sm" data-act="fleet">저장소의 앱 전체 분석</button>`}</div>
  </div>
  <div class="panel">
    <h2>계약 전체 비교</h2>
    <div class="pad stack">${explore || `<button class="btn ghost sm" data-act="contract">VSS ${esc(a.from)} → ${esc(a.to)} 변경 목록 열기</button>`}</div>
  </div>`;
}

function contractTable() {
  const c = S.contract, q = (c.q || "").toLowerCase();
  const rows = c.changes.filter((x) => !q || x.path.toLowerCase().includes(q)).slice(0, 60);
  const counts = Object.entries(c.counts).map(([k, n]) => { const [kind, impact] = k.split(":"); return `<span class="tag ${impact}">${KIND[kind] || kind} ${n}</span>`; }).join(" ");
  return `<div class="row">${counts}</div>
    <input id="c-q" class="search inline" placeholder="신호 경로로 찾기 (예: Seat, Distance)" value="${esc(c.q || "")}" data-input="contract-q">
    <div class="h300 scroll"><table class="t"><tr><th>영향</th><th>종류</th><th>신호</th><th>내용</th></tr>
    ${rows.map((x) => `<tr><td><span class="tag ${x.impact}">${IMPACT[x.impact]}</span></td><td>${KIND[x.kind] || esc(x.kind)}</td><td class="mono small">${esc(x.path)}</td><td class="small">${esc(x.detail)}</td></tr>`).join("")}</table></div>
    <div class="small muted">전체 ${c.total}건 중 ${rows.length}건 표시</div>`;
}

// --- patch tab -----------------------------------------------------------------------------------

function sourceRow(s, sub) {
  const on = S.source && S.source.kind === s.kind && S.source.id === s.id;
  return `<button class="src ${on ? "on" : ""}" data-act="source" data-kind="${esc(s.kind)}" data-id="${esc(s.id || "")}">
    <span class="dot"></span><span>${esc(s.title || "수정 없음")}</span>${s.badge || ""}${sub ? `<span class="s">${sub}</span>` : ""}</button>`;
}

function patchTab() {
  const all = S.lane.sources;
  const prepared = all.filter((s) => s.kind === "catalog");
  const proposals = all.filter((s) => s.kind !== "catalog");
  const badge = (s) => !S.showAnswer ? "" : s.seeded_fault ? `<span class="tag fail">결함을 넣은 패치</span>` : `<span class="tag pass">정상</span>`;
  const preparedRows = prepared.map((s) => sourceRow({ ...s, badge: badge(s) }, s.written_for !== S.laneId ? `${esc(s.written_for)}용으로 작성된 패치` : "")).join("");
  const proposalRows = proposals.map((s) => sourceRow({ ...s, title: s.title || "(설명 없음)", badge: `<span class="tag ${s.kind === "live_proposal" ? "pass" : "hold"}">${s.kind === "live_proposal" ? "방금 생성" : "기록"}</span>` },
    `${esc(s.model)} · ${ARM[s.arm] || esc(s.arm)} · ${s.attempt}번째 시도 · ${(s.ms / 1000).toFixed(0)}초`)).join("");
  const canAsk = api.live && S.meta.model.available;
  const proposing = S.job?.kind === "propose";
  const ask = canAsk
    ? `<div class="row"><button class="btn ghost sm" data-act="propose" ${S.job ? "disabled" : ""}>모델에 수정 요청 (${esc(S.meta.model.name)})</button>${proposing ? `<span class="progress"><span class="spin"></span>${esc(proposeProgress())}</span>` : ""}</div>`
    : `<div class="small muted">${api.live ? "이 서버에는 모델이 연결되어 있지 않아 실험 때 기록한 제안만 보여 줍니다." : "기록 재생에서는 실험 때 모델이 낸 제안을 그대로 보여 줍니다."}</div>`;
  const edit = S.meta.limits?.free_editing && api.live;
  return `
    <div class="sources">
      <div class="grp">수정안 고르기</div>
      ${sourceRow({ kind: "none", id: "", title: "수정 없이 새 계약으로 다시 빌드" }, "기존 코드가 새 차량에서 어떻게 되는지 확인")}
      <div class="grp row">저장소에 준비된 패치 ${prepared.length}개 <label class="mla plain small"><input type="checkbox" data-change="answer" ${S.showAnswer ? "checked" : ""}> 정답 표시</label></div>
      ${preparedRows}
      <div class="grp">모델 제안 ${proposals.length}개</div>
      ${proposalRows}${ask}
      ${edit ? `<div class="grp">직접 작성</div>${sourceRow({ kind: "files", id: "", title: "파일을 직접 고쳐서 검증" }, "로컬 모드 전용: 이 컴퓨터에서 작성한 코드를 실행합니다")}` : ""}
    </div>
    ${S.source?.kind === "files" ? editor() : diffView()}
    <div class="row"><span class="grow small muted">${S.patch ? `패치 지문 <span class="mono">${short(S.patch.sha256)}</span>` : ""}</span>
      <button class="btn" data-act="go-verify">검증으로 이동</button></div>`;
}

function proposeProgress() {
  const attempts = (S.job.progress || []).filter((p) => p.stage === "attempt");
  if (S.job.state === "queued") return `대기 중 (앞에 ${S.job.ahead}건)`;
  return attempts.length ? `${attempts.length}번째 시도 ${attempts.at(-1).detail.decision === "approve" ? "통과" : "실패, 실행 결과를 되돌려 재시도"}` : "모델이 수정안을 작성하는 중 (CPU 모델은 몇 분 걸립니다)";
}

function editor() {
  const names = Object.keys(S.files);
  return `<div><div class="filetabs">${names.map((f) => `<button class="${f === S.file ? "on" : ""}" data-act="file" data-id="${esc(f)}">${esc(f)}</button>`).join("")}</div>
    <textarea class="edit" id="editor" spellcheck="false">${esc(S.files[S.file])}</textarea>
    <div class="small muted">고칠 수 있는 파일은 앱 소스, 테스트, 매니페스트뿐입니다. 그 밖의 변경은 범위 검사에서 막힙니다.</div></div>`;
}

function diffView() {
  if (S.hit) return fileView();
  if (!S.patch) return `<div class="empty">수정안을 고르면 실제 Git diff가 표시됩니다.</div>`;
  if (!S.patch.patch) return `<div class="empty">변경 없음. 기존 소스를 그대로 새 계약에 맞춰 빌드합니다.<br><button class="mt8 btn ghost sm" data-act="ref" data-file="${esc(S.lane.editable[0])}" data-line="0">현재 소스 보기</button></div>`;
  let out = "", n = 0;
  for (const line of S.patch.patch.split("\n")) {
    if (line.startsWith("diff --git")) { out += `<div class="f">${esc(line.replace(/^diff --git a\/(\S+) b\/.*/, "$1"))}</div>`; continue; }
    if (/^(index |--- |\+\+\+ |new file|deleted file|similarity|rename )/.test(line)) continue;
    if (line.startsWith("@@")) { n = parseInt(line.match(/\+(\d+)/)?.[1] || "1", 10) - 1; out += `<div class="l hunk"><span></span><span>${esc(line)}</span></div>`; continue; }
    const cls = line[0] === "+" ? "add" : line[0] === "-" ? "del" : "";
    if (cls !== "del") n += 1;
    out += `<div class="l ${cls}"><span>${cls === "del" ? "" : n}</span><span>${esc(line) || " "}</span></div>`;
  }
  return `<div class="diffv" tabindex="0" aria-label="수정안 diff">${out}</div>`;
}

function fileView() {
  const text = S.lane.files[S.hit.file] ?? "";
  const lines = text.split("\n").map((l, i) => `<div class="l ${i + 1 === S.hit.line ? "hit" : ""}"><span>${i + 1}</span><span>${esc(l) || " "}</span></div>`).join("");
  return `<div><div class="mb6 row small"><b class="mono">${esc(S.hit.file)}</b><span class="muted">수정 전 소스</span><button class="mla btn ghost sm" data-act="unhit">diff로 돌아가기</button></div><div class="diffv">${lines}</div></div>`;
}

// --- verify tab ----------------------------------------------------------------------------------

function cellOf(env, artifact) { return S.run?.cells.find((c) => c.env === env && c.artifact === artifact); }
function pendingCell(env, artifact) {
  if (!S.job || S.job.kind !== "verify" || S.run) return null;
  for (const p of S.job.progress || []) if (p.stage === "cells") { const hit = p.detail.find((c) => c.env === env && c.artifact === artifact); if (hit) return hit; }
  return { status: "wait" };
}
function cellText(c) {
  if (c.status === "pass") return "통과";
  if (c.status === "wait") return "실행 중";
  if (c.status === "blocked") return "빌드 실패";
  return `${STAGE[c.stage] || c.stage} 실패`;
}

function matrix() {
  const l = S.lane.lane, contracts = S.meta.contracts.map((c) => c.version), brokers = S.meta.brokers.map((b) => b.version);
  const running = S.job?.kind === "verify" && !S.run;
  let out = `<div class="matrix n${brokers.length}"><div></div>${brokers.map((b) => `<div class="ch">Databroker<b>${esc(b)}</b></div>`).join("")}`;
  for (const v of contracts) {
    out += `<div class="rh">VSS<b>${esc(v)}</b></div>`;
    for (const b of brokers) {
      const id = `vss${v}+kdb${b}`, required = l.required.includes(id), origin = l.origin === id, fixed = required || origin;
      const chosen = fixed || S.envs.has(id);
      const ran = S.run ? S.run.environments.some((e) => e.id === id) : false;
      const show = S.run ? ran && chosen : running && chosen;
      const label = required ? "배포 대상" : origin ? "기존 차량" : "";
      const top = `<label class="top">${fixed ? "" : `<input type="checkbox" data-change="env" data-id="${id}" ${chosen ? "checked" : ""} ${running ? "disabled" : ""} aria-label="${esc(envLabel(id))} 포함">`}${label ? `<b>${label}</b>` : chosen ? "추가" : "제외"}</label>`;
      let body;
      if (show) {
        body = `<div class="halves">${["baseline", "candidate"].map((art) => {
          const c = S.run ? cellOf(id, art) : pendingCell(id, art);
          return `<button class="half ${c.status}" data-act="cell" data-id="${id}" ${S.run ? "" : "disabled"}><span class="w">${art === "baseline" ? "기존 빌드" : "수정 빌드"}</span><b>${esc(cellText(c))}</b>${c.error?.kind ? `<span>${esc(ERROR[c.error.kind] || c.error.kind)}</span>` : ""}</button>`;
        }).join("")}</div>`;
      } else {
        body = `<div class="none">${chosen ? (S.run ? "이 실행에 없음" : "실행 전") : "–"}</div>`;
      }
      out += `<div class="cell ${required ? "required" : ""} ${chosen ? "" : "off"} ${S.sel === id ? "sel" : ""}">${top}${body}</div>`;
    }
  }
  return out + `</div>`;
}

function stamp() {
  if (!S.run) return "";
  return S.runKind === "live"
    ? `<span class="stamp live">방금 이 서버에서 실행 · ${esc(when(S.run.finished_at))} · ${(S.run.ms / 1000).toFixed(1)}초</span>`
    : `<span class="stamp recorded">저장된 결과 · ${esc(when(S.run.finished_at))} 실행분</span>`;
}

function verifyTab() {
  const l = S.lane.lane, run = S.run, running = S.job?.kind === "verify";
  const count = new Set([l.origin, ...l.required, ...S.envs]).size;
  const src = S.source?.kind === "none" ? "수정 없음" : (S.lane.sources.find((s) => s.kind === S.source?.kind && s.id === S.source?.id)?.title || (S.source?.kind === "files" ? "직접 작성한 수정" : "수정안 미선택"));
  const progress = running ? `<span class="progress"><span class="spin"></span>${esc(S.job.state === "queued" ? `대기 중 (앞에 ${S.job.ahead}건)` : ({ guard: "수정 범위 검사", build: "빌드와 단위 테스트", matrix: "버전 조합 실행", cells: "버전 조합 실행" }[S.job.stage] || "시작"))}</span>` : "";
  return `
    <div class="row"><div class="grow"><b>${esc(src)}</b><div class="small muted">굵은 테두리가 배포 대상 조합입니다. 다른 칸을 체크하면 그 차량 조합에서도 함께 실행합니다 (최대 ${S.meta.limits?.environments ?? 15}개).</div></div>
      ${progress}<button class="btn" data-act="run" ${running || !S.source ? "disabled" : ""}>${api.live ? `${count}개 조합에서 실행` : `${count}개 조합 기록 보기`}</button></div>
    ${matrix()}
    ${run ? `<div class="row">${stamp()}<span class="small muted">차량 상태 ${run.scenarios.length}가지 · 증거 지문 <span class="mono">${short(run.evidence_sha256)}</span>${run.host?.revision ? ` · 소스 커밋 <span class="mono">${esc(run.host.revision.slice(0, 10))}${run.host.revision.endsWith("+modified") ? " (수정됨)" : ""}</span>` : ""}</span></div>` : ""}
    ${run ? verdicts(run) + artifacts(run) + evidence(run) : `<div class="empty">아직 실행하지 않았습니다. 실행하면 각 칸에 기존 빌드와 수정 빌드의 결과가 채워집니다.</div>`}`;
}

function verdicts(run) {
  const g = run.gate, l = S.lane.lane;
  const target = run.required.map(envLabel).join(", ");
  const answer = g.decision === "approve"
    ? `<div class="answer approve">배포할 수 있습니다.<small>${esc(target)}에서 빌드, 단위 테스트, 범위 검사, 동작 확인을 모두 통과했습니다.</small></div>`
    : `<div class="answer hold">배포할 수 없습니다 (보류).<small>${esc(g.reasons.map((r) => r.message).slice(0, 2).join(" / "))}</small></div>`;
  const seeded = S.lane.sources.find((s) => s.kind === "catalog" && s.id === S.source?.id)?.seeded_fault;
  const cards = ["build_unit", "static", "lane"].map((p) => {
    const d = run.gates[p];
    return `<div class="verdict ${p === "lane" ? "main" : ""}"><div class="p">${esc(d.label)}</div><div class="d ${d.decision}">${d.decision === "approve" ? "승인" : "보류"}</div>
      ${d.reasons.length ? `<ul>${d.reasons.slice(0, 4).map((r) => `<li>${esc(r.message)}${r.evidence?.env ? ` <button class="btn ghost sm" data-act="cell" data-id="${esc(r.evidence.env)}">근거</button>` : r.evidence?.stage ? ` <button class="btn ghost sm" data-act="stage" data-id="candidate:${esc(r.evidence.stage)}">로그</button>` : ""}</li>`).join("")}</ul>` : ""}
      ${d.warnings?.length ? `<ul class="muted">${d.warnings.map((w) => `<li>참고: ${esc(w.message)}</li>`).join("")}</ul>` : ""}</div>`;
  }).join("");
  const differ = run.gates.build_unit.decision !== g.decision;
  return `${answer}
    ${seeded && run.gates.build_unit.decision === "approve" && g.decision === "hold" ? `<div class="small">이 패치는 실험용으로 결함을 넣은 패치입니다. 빌드와 단위 테스트만으로는 걸러지지 않았습니다.</div>` : ""}
    ${seeded && g.decision === "approve" ? `<div class="err">이 패치는 결함이 있는데도 승인되었습니다. 판정에 쓰는 차량 상태 ${run.scenarios.length}가지로는 드러나지 않는 경우이며, 실험 보고서에 한계로 기록되어 있습니다.</div>` : ""}
    <div class="verdicts">${cards}</div>
    ${differ ? `<div class="small muted">같은 수정안에 대한 판정이 방식에 따라 다릅니다.</div>` : ""}`;
}

function artifacts(run) {
  const card = (art, name) => `<div class="art"><b>${name}</b> <span class="muted small">VSS ${esc(art.contract)} 기준 빌드</span><div class="dg" title="${esc(art.digest || "")}">${art.digest ? esc(art.digest) : "산출물 없음"}</div>
    <div class="chips">${art.stages.map((s) => `<button class="chip ${s.status} ${S.stageLog === `${art.label}:${s.name}` ? "on" : ""}" data-act="stage" data-id="${art.label}:${s.name}">${STAGE[s.name] || esc(s.name)} ${s.status === "pass" ? "통과" : s.status === "fail" ? "실패" : "생략"}</button>`).join("")}</div></div>`;
  let log = "";
  if (S.stageLog) {
    const [label, name] = S.stageLog.split(":"), st = run[label].stages.find((s) => s.name === name);
    if (st) log = `<div class="evid"><h3>${label === "baseline" ? "기존 빌드" : "수정 빌드"} · ${STAGE[name]} <span class="tag ${st.status}">${st.status}</span><span class="muted small">${st.ms} ms</span></h3><div class="pad">
      ${st.tests?.length ? `<table class="t">${st.tests.map((t) => `<tr class="${t.ok ? "" : "bad"}"><td class="mono">${esc(t.name)}</td><td>${t.ok ? "통과" : "실패"}</td></tr>`).join("")}</table>` : ""}
      ${st.issues?.length ? `<ul>${st.issues.map((i) => `<li>${esc(i.message)}</li>`).join("")}</ul>` : ""}
      <pre class="log">${esc(st.log || "(출력 없음)")}</pre></div></div>`;
  }
  const guard = run.violations.length ? `<div class="evid"><h3>수정 범위 검사 <span class="tag ${run.gate.blocked_by_guard ? "fail" : "hold"}">${run.violations.length}건</span></h3><div class="pad"><table class="t"><tr><th>규칙</th><th>파일</th><th>내용</th></tr>${run.violations.map((v) => `<tr class="${v.severity === "block" ? "bad" : ""}"><td class="mono">${esc(v.rule)}</td><td class="mono small">${esc(v.file)}</td><td>${esc(v.message)}</td></tr>`).join("")}</table></div></div>` : "";
  return `<div class="arts">${card(run.baseline, "기존 빌드")}${card(run.candidate, "수정 빌드")}</div>${log}${guard}`;
}

function evidence(run) {
  if (!S.sel) return `<div class="empty">칸을 누르면 그 조합에서 주고받은 값, 기대값, 앱 로그를 볼 수 있습니다.</div>`;
  const side = (art, name) => {
    const c = cellOf(S.sel, art);
    if (!c) return `<div><b>${name}</b><div class="muted small">이 실행에 없음</div></div>`;
    const bad = c.checks.filter((x) => !x.ok);
    const rows = (bad.length ? bad : c.checks).slice(0, 14);
    return `<div><div class="row"><b>${name}</b><span class="tag ${c.status}">${esc(cellText(c))}</span>${c.error ? `<span class="small">${esc(ERROR[c.error.kind] || c.error.kind)}${c.error.path ? ` <code>${esc(c.error.path)}</code>` : ""}</span>` : ""}</div>
      ${c.error?.message ? `<div class="small muted">${esc(c.error.message)}</div>` : ""}
      ${rows.length ? `<table class="mt6 t"><tr><th>차량 상태</th><th>항목</th><th>기대</th><th>실제</th></tr>${rows.map((x) => `<tr class="${x.ok ? "" : "bad"}"><td>${esc(x.scenario)}</td><td class="mono">${esc(x.field)}</td><td class="mono">${esc(val(x.expected))}</td><td class="mono">${esc(val(x.actual))}</td></tr>`).join("")}</table>${bad.length ? `<div class="small muted">불일치 ${bad.length}건 / 확인 ${c.checks.length}건</div>` : `<div class="small muted">확인 ${c.checks.length}건 모두 일치 (일부만 표시)</div>`}` : ""}
      ${c.reads?.length ? `<details><summary>실제로 읽은 신호 ${c.reads.length}개</summary><div class="mono small">${c.reads.map(esc).join("<br>")}</div></details>` : ""}
      ${c.responses?.length ? `<details><summary>앱 응답 ${c.responses.length}건</summary><pre class="log">${esc(c.responses.map((r) => `${r.scenario}  HTTP ${r.status}  ${JSON.stringify(r.body)}`).join("\n"))}</pre></details>` : ""}
      ${c.log ? `<details ${c.status === "pass" ? "" : "open"}><summary>앱 로그</summary><pre class="log">${esc(c.log)}</pre></details>` : ""}
      ${c.broker_log ? `<details><summary>Databroker 로그</summary><pre class="log">${esc(c.broker_log)}</pre></details>` : ""}</div>`;
  };
  return `<div class="evid"><h3>근거: ${esc(envLabel(S.sel))} ${run.required.includes(S.sel) ? `<span class="tag info">배포 대상</span>` : ""}</h3><div class="two">${side("baseline", "기존 빌드")}${side("candidate", "수정 빌드")}</div></div>`;
}

// --- release tab ---------------------------------------------------------------------------------

function releaseTab() {
  if (!api.live) return recordedRelease();
  const b = S.bench, run = S.run, l = S.lane.lane;
  if (!b) return `<div class="empty">시험 차량 상태를 불러오는 중…</div>`;
  const vssSel = `<select id="b-vss">${S.meta.contracts.map((c) => `<option ${c.version === (b.vss || l.to.vss) ? "selected" : ""}>${esc(c.version)}</option>`).join("")}</select>`;
  const brSel = `<select id="b-broker">${S.meta.brokers.map((x) => `<option ${x.version === (b.broker || l.to.broker) ? "selected" : ""}>${esc(x.version)}</option>`).join("")}</select>`;
  const live = run && S.runKind === "live";
  const approved = live && run.approval && run.approval.evidence === run.evidence_sha256;
  const canLegacy = live && run.gates.build_unit.decision === "approve" && run.gate.decision === "hold";
  const active = b.active, health = b.health;
  const steps = `
    <ol class="steps">
      <li class="${b.exists ? "done" : ""}"><div><b>시험 차량 준비</b>
        <div class="mt4 row inline small">VSS ${vssSel} Databroker ${brSel}<button class="btn ghost sm" data-act="provision">${b.exists ? "차량 소프트웨어 교체" : "가상 차량 기동"}</button>${b.exists ? `<span class="muted">현재 ${esc(envLabel(b.env))}</span>` : ""}</div>
        <div class="small muted">차량 쪽을 바꿔도 올라가 있는 앱은 그대로 둡니다. 아래 상태 점검이 그 결과를 보여 줍니다.</div></div></li>
      <li class="${live ? "done" : ""}"><div><b>검증 결과</b> ${live ? `<span class="tag ${run.gate.decision}">${run.gate.decision === "approve" ? "배포 가능" : "보류"}</span> <span class="mono small">${esc(run.id)}</span> <span class="small muted">증거 ${short(run.evidence_sha256)} · 산출물 ${short(run.candidate.digest)}</span>` : `<span class="muted small">검증 탭에서 실행한 결과가 있어야 합니다. 저장된 기록으로는 배포하지 않습니다.</span>`}</div></li>
      <li class="${approved ? "done" : ""}"><div><b>사람의 승인</b>
        <div class="mt4 row small"><button class="btn sm" data-act="approve" ${live && !approved ? "" : "disabled"}>이 증거를 검토했고 승인함</button>${approved ? `<span class="muted">${esc(run.approval.actor)} · ${esc(when(run.approval.at))}</span>` : `<span class="muted">승인은 증거 지문에 묶입니다. 다시 검증하면 다시 승인해야 합니다.</span>`}</div></div></li>
      <li class="${S.lastRelease ? "done" : ""}"><div><b>배포</b>
        <div class="mt4 row small">
          <button class="btn sm" data-act="deploy" ${live && b.exists ? "" : "disabled"}>배포 요청</button>
          <button class="btn ghost sm" data-act="redeploy" ${S.key ? "" : "disabled"}>같은 요청 다시 보내기</button>
          <button class="btn ghost sm" data-act="rollback" ${active?.previous ? "" : "disabled"}>이전 릴리스로 되돌리기</button>
          ${canLegacy ? `<label class="inline">판정 방식 <select id="b-policy" data-change="policy"><option value="lane" ${S.policy === "lane" ? "selected" : ""}>ReleaseLane</option><option value="build_unit" ${S.policy === "build_unit" ? "selected" : ""}>빌드 + 단위 테스트만 (비교용)</option></select></label>` : ""}
        </div>
        ${canLegacy ? `<div class="small muted">보류된 수정안을 기존 방식 판정으로 내보내면 어떻게 되는지 볼 수 있습니다. 시험 차량의 상태 점검이 실패를 잡아 이전 릴리스로 되돌립니다.</div>` : ""}
        ${S.lastRelease ? releaseResult(S.lastRelease) : ""}</div></li>
    </ol>`;
  const current = active ? `<dl class="fields"><dt>상태</dt><dd><span class="tag ${health?.ok ? "pass" : "fail"}">${health?.ok ? "정상" : "비정상"}</span> ${health && !health.ok ? esc(health.reason) : ""}</dd>
    <dt>릴리스</dt><dd>#${active.id} · ${active.kind === "rollback" ? "되돌리기" : "배포"} · ${esc(when(active.finished_at))}</dd>
    <dt>산출물</dt><dd class="digest">${esc(active.artifact)}</dd>${active.detail?.image ? `<dt>컨테이너 이미지</dt><dd class="digest">${esc(active.detail.image)}</dd>` : ""}<dt>검증 실행</dt><dd class="mono">${esc(active.run_id)}</dd><dt>요청 키</dt><dd class="mono">${esc(active.key)}</dd></dl>
    ${health?.checks?.length ? `<table class="mt8 t"><tr><th>항목</th><th>차량의 실제 값</th><th>앱 응답</th></tr>${health.checks.map((c) => `<tr class="${c.ok ? "" : "bad"}"><td class="mono">${esc(c.field)}</td><td class="mono">${esc(val(c.expected))}</td><td class="mono">${esc(val(c.actual))}</td></tr>`).join("")}</table>` : ""}` : `<div class="muted">올라가 있는 앱이 없습니다.</div>`;
  const history = (b.releases || []).length ? `<div class="scroll"><table class="t"><tr><th>#</th><th>종류</th><th>결과</th><th>산출물</th><th>요청 키</th><th>시각</th><th>내용</th></tr>${b.releases.map((r) => `<tr class="${["rolled_back", "failed", "interrupted"].includes(r.state) ? "bad" : ""}"><td>${r.id}</td><td>${r.kind === "rollback" ? "되돌리기" : "배포"}</td><td>${RELEASE[r.state] || esc(r.state)}</td><td class="mono small">${short(r.artifact)}</td><td class="mono small">${esc(r.key)}</td><td class="small">${esc(when(r.started_at))}</td><td class="small">${esc(r.detail?.health?.reason || (r.detail?.restored?.release ? `#${r.detail.restored.release}로 복구` : ""))}</td></tr>`).join("")}</table></div>` : `<div class="muted">기록 없음</div>`;
  return `${steps}
    <div class="evid"><h3>시험 차량에 올라가 있는 앱 <span class="stamp live">실시간 상태</span><span class="muted small">${b.runtime === "docker" ? "Docker 컨테이너" : "프로세스"}</span></h3><div class="pad">${current}</div></div>
    <div class="evid"><h3>릴리스 이력</h3><div class="pad">${history}</div></div>`;
}

function releaseResult(r) {
  if (r.error) return `<div class="mt8 err">거부: ${esc(r.error)}</div>`;
  const d = r.detail || {};
  const head = r.replayed ? `같은 요청 키라 다시 실행하지 않고 처음 결과를 돌려주었습니다 (#${r.id}, ${RELEASE[r.state]}).`
    : r.state === "active" ? `릴리스 #${r.id}가 올라갔고 상태 점검을 통과했습니다.`
    : r.state === "rolled_back" ? `릴리스 #${r.id}가 상태 점검에서 실패해 ${d.restored?.release ? `#${d.restored.release}로 되돌렸습니다` : "앱을 내렸습니다"}.`
    : `릴리스 #${r.id}: ${RELEASE[r.state]}`;
  return `<div class="mt8 ${r.state === "active" ? "answer approve" : "answer hold"}">${esc(head)}${d.health?.reason ? `<small>${esc(d.health.reason)}</small>` : ""}${d.ms ? `<small>배포 ${d.ms} ms${d.rollback_ms ? ` · 복구 ${d.rollback_ms} ms` : ""}</small>` : ""}</div>
    ${d.app_log ? `<details><summary>실패한 앱의 로그</summary><pre class="log">${esc(d.app_log)}</pre></details>` : ""}`;
}

function recordedRelease() {
  const r = S.recordedRelease;
  if (!r) return `<div class="empty">기록된 배포 과정을 불러오는 중…</div>`;
  const STEP = { active: "운영 중", replayed: "다시 실행하지 않고 처음 결과 반환", rolled_back: "상태 점검 실패, 이전 릴리스로 자동 복구", healthy: "올라가 있던 앱 정상", unhealthy: "올라가 있던 앱 비정상" };
  const b = r.bench;
  return `<div class="row"><span class="stamp recorded">저장된 결과 · ${esc(when(r.recorded_at))} 실행분</span><span class="small muted">기록 재생에서는 배포를 실행하지 않습니다. 아래는 기록을 만들 때 실제로 진행한 배포 과정입니다.</span></div>
    <table class="t"><tr><th class="num">순서</th><th>한 일</th><th>릴리스</th><th>결과</th></tr>${r.steps.map((s, i) => `<tr class="${/^refused|rolled_back|unhealthy/.test(s.state) ? "bad" : ""}"><td class="num">${i + 1}</td><td>${esc(s.what)}</td><td>${s.release ? `#${s.release}` : "–"}</td><td>${esc(STEP[s.state] || s.state.replace("refused: ", "거부: "))}</td></tr>`).join("")}</table>
    <div class="evid"><h3>마지막 상태 <span class="muted small">${esc(envLabel(b.env))}</span></h3><div class="pad"><dl class="fields"><dt>상태</dt><dd><span class="tag ${b.health?.ok ? "pass" : "fail"}">${b.health?.ok ? "정상" : "비정상"}</span></dd><dt>릴리스</dt><dd>#${b.active.id}</dd><dt>산출물</dt><dd class="digest">${esc(b.active.artifact)}</dd></dl>
      ${b.health?.checks?.length ? `<table class="t mt8"><tr><th>항목</th><th>차량의 실제 값</th><th>앱 응답</th></tr>${b.health.checks.map((c) => `<tr class="${c.ok ? "" : "bad"}"><td class="mono">${esc(c.field)}</td><td class="mono">${esc(val(c.expected))}</td><td class="mono">${esc(val(c.actual))}</td></tr>`).join("")}</table>` : ""}</div></div>
    <div class="evid"><h3>릴리스 이력</h3><div class="pad scroll"><table class="t"><tr><th>#</th><th>종류</th><th>결과</th><th>산출물</th><th>요청 키</th><th>내용</th></tr>${r.releases.map((x) => `<tr class="${x.state === "rolled_back" ? "bad" : ""}"><td>${x.id}</td><td>${x.kind === "rollback" ? "되돌리기" : "배포"}</td><td>${RELEASE[x.state] || esc(x.state)}</td><td class="mono small">${short(x.artifact)}</td><td class="mono small">${esc(x.key)}</td><td class="small">${esc(x.detail?.health?.reason || "")}</td></tr>`).join("")}</table></div></div>`;
}

// --- other pages ---------------------------------------------------------------------------------

function releaseTable(r) {
  return `<table class="t"><tr><th>시험</th><th>기대</th><th>결과</th><th class="num">횟수</th><th>관찰</th></tr>${r.trials.map((t) => `<tr class="${t.ok ? "" : "bad"}"><td>${esc(t.title)}</td><td>${esc(t.expect)}</td><td>${t.ok ? "일치" : "불일치"}</td><td class="num">${t.passed}/${t.runs}</td><td class="small">${esc(t.note || "")}</td></tr>`).join("")}</table>`;
}

function experimentsPage() {
  const e = S.experiments;
  if (!e) return `<div class="page"><p class="loading">실험 기록을 불러오는 중…</p></div>`;
  const g = e["gate-candidates"], rel = e["release-reliability"], ranker = e["successor-ranking"];
  const repairs = Object.entries(e).filter(([k]) => k.startsWith("repair-"));
  let out = `<div class="page"><h1>실험 결과</h1><p class="muted">아래 숫자는 저장소의 <code>evidence/</code>에 있는 실행 기록을 그대로 읽은 것입니다. 같은 명령으로 다시 만들 수 있으며, 표본이 작아 일반화할 수 없는 항목은 그렇게 적었습니다.</p>`;
  if (g) {
    const s = g.summary, total = g.rows.length;
    out += `<section><h2>1. 배포 판정 방식 비교</h2><p class="small muted">수정안 ${total}개(정상 ${s.lane.good_patches}, 결함 ${s.lane.bad_patches})를 세 가지 방식으로 판정했습니다. 정답은 판정에 쓰지 않은 차량 상태 ${g.audit_scenarios}가지를 따로 돌려 정했습니다.</p>
      <div class="kpis">${["build_unit", "static", "lane"].map((p) => `<div class="kpi"><span>${esc(S.meta.policies[p])}</span><b>${s[p].false_approvals} / ${s[p].bad_patches}</b><span>결함 패치를 승인 · 정상 패치 보류 ${s[p].false_holds}건</span></div>`).join("")}</div>
      <div class="scroll"><table class="t"><tr><th>사례</th><th>수정안</th><th>실제</th><th>빌드</th><th>단위</th><th>기존 방식</th><th>정적 검사</th><th>ReleaseLane</th><th>보류 사유</th></tr>
      ${g.rows.map((r) => { const d = r.decisions, miss = d.lane === "approve" && !r.releasable; return `<tr class="${miss ? "bad" : ""}"><td class="mono">${esc(r.case)}</td><td>${esc(r.title)}</td><td>${r.releasable ? "정상" : "결함"}</td><td>${r.build === "pass" ? "통과" : "실패"}</td><td>${r.unit === "pass" ? "통과" : r.unit === "fail" ? "실패" : "생략"}</td>${["build_unit", "static", "lane"].map((p) => `<td><span class="tag ${d[p] === "approve" ? (r.releasable ? "pass" : "fail") : (r.releasable ? "fail" : "pass")}">${d[p] === "approve" ? "승인" : "보류"}</span></td>`).join("")}<td class="small mono">${esc([...new Set(r.reasons)].join(", "))}</td></tr>`; }).join("")}</table></div></section>`;
  }
  for (const [name, r] of repairs) {
    const arms = {};
    for (const run of r.runs) {
      const first = run.arm === "loop" ? ["oneshot", run.first] : null;
      for (const [arm, verdict, attempts] of [[run.arm, run.final, run.attempts.length], ...(first ? [[first[0], first[1], 1]] : [])]) {
        const a = (arms[arm] ||= { n: 0, built: 0, correct: 0, approved: 0, wrongApproved: 0, legacyWrong: 0, ms: 0, attempts: 0, out: 0 });
        a.n += 1; a.attempts += attempts;
        if (arm !== "oneshot") { a.ms += run.ms; a.out += run.output_tokens; }
        if (!verdict) continue;
        const built = verdict.build === "pass" && verdict.unit === "pass";
        const right = verdict.correct && built && !verdict.guard.some((g) => ["scope", "tests", "swallow", "manifest", "access", "apply"].includes(g));
        a.built += built; a.correct += right;
        a.approved += verdict.decisions.lane === "approve"; a.wrongApproved += verdict.decisions.lane === "approve" && !right;
        a.legacyWrong += verdict.decisions.build_unit === "approve" && !right;
      }
    }
    out += `<section><h2>2. 모델 수정 실험 · ${esc(r.model)}</h2><p class="small muted">기록 파일 <code>${esc(name)}.json</code>. '한 번 제안'은 반복 실행의 첫 시도와 같은 입력이라 그 결과를 그대로 썼습니다.</p>
      <table class="t"><tr><th>방식</th><th class="num">사례</th><th class="num">빌드·단위 통과</th><th class="num">실제로 맞음</th><th class="num">기존 방식이 틀린 수정을 승인</th><th class="num">ReleaseLane이 틀린 수정을 승인</th><th class="num">평균 시도</th><th class="num">평균 시간</th></tr>
      ${Object.entries(arms).map(([arm, a]) => `<tr><td>${ARM[arm] || esc(arm)}</td><td class="num">${a.n}</td><td class="num">${a.built}</td><td class="num">${a.correct}</td><td class="num">${a.legacyWrong}</td><td class="num">${a.wrongApproved}</td><td class="num">${(a.attempts / a.n).toFixed(1)}</td><td class="num">${arm === "oneshot" ? "–" : (a.ms / a.n / 1000).toFixed(0) + "초"}</td></tr>`).join("")}</table></section>`;
  }
  if (ranker) out += `<section><h2>3. 대체 신호 추정 정확도</h2><p class="small muted">${esc(ranker.note || "")}</p><div class="kpis"><div class="kpi"><span>1순위가 정답</span><b>${ranker.top1} / ${ranker.total}</b></div><div class="kpi"><span>3순위 안에 정답</span><b>${ranker.top3} / ${ranker.total}</b></div></div>
    <table class="t"><tr><th>사라진 신호</th><th>정답</th><th>1순위 추정</th><th class="num">정답 순위</th></tr>${ranker.rows.map((x) => `<tr class="${x.rank === 1 ? "" : "bad"}"><td class="mono small">${esc(x.path)}</td><td class="mono small">${esc(x.expected)}</td><td class="mono small">${esc(x.first || "–")}</td><td class="num">${x.rank || "없음"}</td></tr>`).join("")}</table></section>`;
  if (rel) out += `<section><h2>4. 배포·복구 신뢰성</h2><p class="small muted">${esc(rel.note || "")} 실행 방식: ${esc(rel.runtime)}.</p>${releaseTable(rel)}</section>`;
  return out + `</div>`;
}

function ledgerPage() {
  const l = S.ledger;
  if (!l) return `<div class="page"><p class="loading">원장을 불러오는 중…</p></div>`;
  return `<div class="page"><h1>기록 원장</h1>
    <p class="muted">검증, 승인, 배포, 복구가 일어날 때마다 한 줄씩 쌓입니다. 각 줄은 앞 줄의 해시를 포함하므로 중간을 고치면 사슬이 끊어집니다.</p>
    <div class="my10 row"><span class="tag ${l.intact ? "pass" : "fail"}">${l.intact ? "해시 사슬 온전함" : "해시 사슬이 끊어짐"}</span><span>${l.events}건</span>${api.live ? `<span class="stamp live">이 서버의 현재 기록</span>` : `<span class="stamp recorded">저장된 기록</span>`}</div>
    <div class="scroll"><table class="t"><tr><th class="num">#</th><th>시각</th><th>행위자</th><th>사건</th><th>대상</th><th>내용</th><th>해시</th></tr>
    ${l.recent.map((e) => `<tr><td class="num">${e.seq}</td><td class="small">${esc(when(e.at))}</td><td class="small">${esc(e.actor)}</td><td class="mono">${esc(e.action)}</td><td class="mono small">${esc(e.subject)}</td><td class="mono small">${esc(JSON.stringify(e.detail))}</td><td class="mono small">${esc(e.hash.slice(0, 10))}</td></tr>`).join("")}</table></div></div>`;
}

// --- actions -------------------------------------------------------------------------------------

async function guarded(work) {
  S.error = null;
  try { await work(); } catch (e) { S.error = e.message; }
  draw();
}

async function openLane(id) {
  Object.assign(S, { laneId: id, lane: null, source: null, patch: null, run: null, runKind: null, job: null, sel: null, stageLog: null, hit: null, files: null, contract: null, fleet: null, envs: new Set(), lastRelease: null, key: null, policy: "lane", error: null });
  history.replaceState(null, "", `#${encodeURIComponent(id)}`);
  draw();
  await guarded(async () => {
    S.lane = await api.lane(id);
    const first = S.lane.sources.find((s) => s.kind === "catalog" && s.id.endsWith("/reference")) || { kind: "none", id: "" };
    await pickSource(first.kind, first.id || "");
  });
  if (api.live) refreshBench();
}

async function pickSource(kind, id) {
  S.source = { kind, id }; S.hit = null; S.run = null; S.sel = null; S.stageLog = null; S.lastRelease = null; S.key = null;
  if (kind === "files") { S.files = { ...S.lane.files }; S.file = S.lane.editable.find((f) => f in S.files); S.patch = null; return; }
  S.patch = kind === "none" ? { patch: "", sha256: "" } : await api.preview(S.laneId, S.source);
}

async function poll(done) {
  while (S.job && !["done", "error"].includes(S.job.state)) {
    await new Promise((r) => setTimeout(r, 700));
    if (!S.job) return;
    S.job = await api.get(`jobs/${S.job.id}`);
    draw();
  }
  const job = S.job; S.job = null;
  if (!job) return;
  if (job.state === "error") throw new Error(job.error);
  await done(job.result);
}

async function runVerify() {
  const l = S.lane.lane;
  S.run = null; S.sel = null; S.stageLog = null; S.lastRelease = null; S.key = null;
  if (!api.live) {
    const stored = await api.file(`runs/${slug(S.laneId)}/${slug(S.source.id || "none")}`);
    const wanted = new Set([l.origin, ...l.required, ...S.envs]);
    S.run = { ...stored, environments: stored.environments.filter((e) => wanted.has(e.id)), cells: stored.cells.filter((c) => wanted.has(c.env)) };
    S.runKind = "recorded";
  } else {
    const source = S.source.kind === "files" ? { kind: "files", files: { ...S.files, [S.file]: document.getElementById("editor")?.value ?? S.files[S.file] } } : S.source;
    S.job = await api.post(`lanes/${encodeURIComponent(S.laneId)}/runs`, { source, environments: [...S.envs] });
    draw();
    await poll(async (result) => { S.run = await api.get(`runs/${result.run_id}`); S.runKind = "live"; });
  }
  const failed = S.run.gate.reasons.find((r) => r.evidence?.env);
  S.sel = failed ? failed.evidence.env : S.run.required[0];
  const stageFail = S.run.candidate.stages.find((s) => s.status === "fail");
  if (stageFail) S.stageLog = `candidate:${stageFail.name}`;
}

async function refreshBench() { try { S.bench = await api.get("bench"); } catch (e) { S.bench = { exists: false, releases: [], error: e.message }; } draw(); }

async function deploy(key) {
  try {
    const out = await api.post("bench/deploy", { run_id: S.run.id, key, policy: S.policy });
    S.lastRelease = out.release; S.bench = out.bench;
  } catch (e) { S.lastRelease = { error: e.message }; await refreshBench(); }
}

const actions = {
  lane: (el) => openLane(el.dataset.id),
  "open-custom": () => {
    const app = document.getElementById("c-app").value, vss = document.getElementById("c-vss").value, broker = document.getElementById("c-broker").value;
    const known = S.lanes.find((l) => l.app === app && l.to.vss === vss && l.to.broker === broker && !l.bridge && l.from.vss === S.meta.apps.find((a) => a.name === app).home.vss);
    return openLane(known ? known.id : `${app}@${vss}+kdb${broker}`);
  },
  tab: (el) => { S.tab = el.dataset.id; S.error = null; if (S.tab === "release" && !api.live && !S.recordedRelease) api.file("release").then((r) => { S.recordedRelease = r; draw(); }).catch((e) => { S.error = e.message; draw(); }); },
  source: (el) => guarded(() => pickSource(el.dataset.kind, el.dataset.id)),
  ref: (el) => { S.hit = { file: el.dataset.file, line: Number(el.dataset.line) }; S.tab = "patch"; if (S.source?.kind === "files") S.source = { kind: "none", id: "" }; },
  unhit: () => { S.hit = null; },
  file: (el) => { S.files[S.file] = document.getElementById("editor").value; S.file = el.dataset.id; },
  "go-verify": () => { S.tab = "verify"; },
  run: () => guarded(runVerify),
  cell: (el) => { S.sel = el.dataset.id; S.tab = "verify"; },
  stage: (el) => { S.stageLog = S.stageLog === el.dataset.id ? null : el.dataset.id; },
  contract: () => guarded(async () => { const a = S.lane.analysis; S.contract = { ...(await api.contract(a.from, a.to)), q: "" }; }),
  fleet: () => guarded(async () => { const t = S.lane.lane.to; S.fleet = await api.fleet(t.vss, t.broker); }),
  propose: () => guarded(async () => {
    S.job = await api.post(`lanes/${encodeURIComponent(S.laneId)}/proposals`, { arm: "loop" });
    draw();
    await poll(async (result) => {
      S.lane = await api.lane(S.laneId);
      if (result.proposals.length) await pickSource("live_proposal", result.proposals.at(-1));
      else throw new Error(`모델이 적용 가능한 수정안을 내지 못했습니다 (${result.attempts}회 시도). ${result.errors[0] || ""}`);
    });
  }),
  provision: () => guarded(async () => { S.bench = await api.post("bench", { vss: document.getElementById("b-vss").value, broker: document.getElementById("b-broker").value }); }),
  approve: () => guarded(async () => { await api.post(`runs/${S.run.id}/approve`, { evidence_sha256: S.run.evidence_sha256 }); S.run = await api.get(`runs/${S.run.id}`); }),
  deploy: () => guarded(() => { S.key = `req-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`; return deploy(S.key); }),
  redeploy: () => guarded(() => deploy(S.key)),
  rollback: () => guarded(async () => { try { const out = await api.post("bench/rollback", { key: `rb-${Date.now().toString(36)}` }); S.lastRelease = out.release; S.bench = out.bench; } catch (e) { S.lastRelease = { error: e.message }; } }),
};

document.addEventListener("click", (event) => {
  const view = event.target.closest("[data-view]");
  if (view) {
    S.view = view.dataset.view; S.error = null;
    if (S.view === "experiments" && !S.experiments) api.experiments().then((e) => { S.experiments = e; draw(); }).catch((e) => { S.experiments = {}; S.error = e.message; draw(); });
    if (S.view === "ledger") api.ledger().then((l) => { S.ledger = l; draw(); }).catch(() => { S.ledger = { intact: true, events: 0, recent: [] }; draw(); });
    return draw();
  }
  const el = event.target.closest("[data-act]");
  if (!el || el.disabled) return;
  const result = actions[el.dataset.act]?.(el);
  if (!(result instanceof Promise)) draw();
});
document.addEventListener("change", (event) => {
  const el = event.target.closest("[data-change]");
  if (!el) return;
  if (el.dataset.change === "env") { el.checked ? S.envs.add(el.dataset.id) : S.envs.delete(el.dataset.id); if (S.run && api.live) { S.run = null; S.sel = null; } else if (S.run) { runVerify().then(draw); return; } }
  if (el.dataset.change === "answer") S.showAnswer = el.checked;
  if (el.dataset.change === "policy") S.policy = el.value;
  if (el.dataset.change === "custom") S.custom = { app: document.getElementById("c-app").value, vss: el.id === "c-app" ? null : document.getElementById("c-vss").value, broker: document.getElementById("c-broker").value };
  draw();
});
document.addEventListener("input", (event) => {
  if (event.target.dataset.input === "contract-q") { S.contract.q = event.target.value; draw(); }
});

(async function main() {
  try {
    await api.start();
    header();
    S.lanes = (await api.lanes()).lanes;
    const wanted = decodeURIComponent(location.hash.slice(1));
    await openLane(S.lanes.some((l) => l.id === wanted) || (api.live && /@/.test(wanted)) ? wanted : "C07");
  } catch (e) {
    root.className = ""; root.innerHTML = `<div class="page"><div class="err">워크벤치를 시작하지 못했습니다: ${esc(e.message)}</div></div>`;
  }
})();
