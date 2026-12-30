"use strict";
const $ = (sel, root = document) => root.querySelector(sel);
const panel = $("#panel");
const COLORS = { T01: "#1f5fbf", T02: "#b85a00", T03: "#a3173f" };
const NAMES = { T01: "CCTV", T02: "비상벨", T03: "파출소" };
const MARKER_ZOOM = 15;          // 이보다 멀리서 보면 시설 대신 구역 점수를 보여준다
const SEND_EVERY = 10_000;       // 요구사항: 위치는 10초마다 전달
const ROUTER = "https://routing.openstreetmap.de/routed-foot/route/v1/foot/";

const state = { me: null, sample: false, categories: [], tab: "around", pos: null, gps: null,
  picking: false, dest: null, reportAt: null, sendTimer: null, sent: null, pollTimer: null,
  hidden: new Set() };

const esc = v => String(v ?? "").replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const meters = m => m < 1000 ? `${m}m` : `${(m / 1000).toFixed(1)}km`;

async function api(method, path, body) {
  let res;
  try {
    res = await fetch(path, { method, body: body && JSON.stringify(body) });
  } catch {
    throw new Error("서버에 연결할 수 없습니다.");
  }
  const data = await res.json();
  if (res.status === 401 && state.me) {   // 로그인이 만료되었거나 다른 기기에서 로그아웃시킨 경우
    stopSending();
    state.me = null;
  }
  if (!res.ok) throw Object.assign(new Error(data.error), { status: res.status });
  return data;
}

let toastTimer;
function toast(message) {
  const box = $("#toast");
  box.textContent = message;
  if (box.matches(":popover-open")) box.hidePopover();   // 열려 있는 시트보다 위에 다시 띄운다
  box.showPopover();
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => box.hidePopover(), 4000);
}
const guard = fn => async (...args) => {
  try { await fn(...args); } catch (err) { toast(err.message); }
};

// ---------- 지도 ----------
const map = L.map("map", { preferCanvas: true }).setView([37.4018, 126.9228], 16);
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19, attribution: "&copy; OpenStreetMap contributors",
}).addTo(map);
const layers = {};
for (const name of ["areas", "infra", "tab", "me"]) layers[name] = L.layerGroup().addTo(map);

function pin(cls, label, size = 26) {
  return L.divIcon({ className: "", iconSize: [size, size],
    html: `<div class="pin ${cls}" style="width:${size}px;height:${size}px">${esc(label)}</div>` });
}

let drawId = 0;
const drawMap = guard(async () => {
  const id = ++drawId;
  const b = map.getBounds();
  const box = `s=${b.getSouth()}&w=${b.getWest()}&n=${b.getNorth()}&e=${b.getEast()}`;
  const zoom = map.getZoom();
  const note = $("#mapnote");
  if (zoom < 11) {
    layers.areas.clearLayers();
    layers.infra.clearLayers();
    note.textContent = "지도를 확대하면 구역별 안전점수가 보입니다.";
    note.hidden = false;
    return;
  }
  const near = zoom >= MARKER_ZOOM;
  const data = await api("GET", `/api/${near ? "infra" : "areas"}?${box}`);
  if (id !== drawId) return;     // 그사이 지도를 또 움직였으면 버린다
  layers.areas.clearLayers();
  layers.infra.clearLayers();
  note.hidden = near && !data.truncated;
  if (near) {
    note.textContent = "시설이 많아 일부만 표시했습니다. 더 확대해 주세요.";
    for (const [type, lat, lng] of data.items) {
      if (state.hidden.has(type)) continue;
      const marker = type === "T03"
        ? L.marker([lat, lng], { icon: pin("T03", "경", 28), keyboard: false })
        : L.circleMarker([lat, lng], { radius: type === "T02" ? 7 : 5, color: "#fff", weight: 1.5,
            fillColor: COLORS[type], fillOpacity: 1, bubblingMouseEvents: false });
      marker.bindTooltip(NAMES[type]).addTo(layers.infra);
    }
  } else {
    const low = data.items.some(([, , score]) => score === null);
    note.textContent = "색이 진할수록 방범 시설 점수가 높은 구역입니다. "
      + (low ? "회색 점선은 데이터가 부족해 점수가 없는 구역입니다." : "확대하면 시설이 보입니다.");
    for (const [lat, lng, score] of data.items) {
      L.rectangle([[lat, lng], [lat + 0.01, lng + 0.01]], score === null
        ? { color: "#6b7570", weight: 1, dashArray: "3 4", fillOpacity: 0.08 }
        : { color: "#0a6b4f", weight: 1, fillOpacity: 0.05 + 0.6 * score / 100 })
        .bindTooltip(score === null ? "데이터 부족" : `구역 점수 ${score}점`).addTo(layers.areas);
    }
  }
});
map.on("moveend", drawMap);
new ResizeObserver(() => map.invalidateSize()).observe($("#map"));

for (const button of document.querySelectorAll("#filters button")) {
  button.onclick = () => {
    const type = button.dataset.type;
    const show = state.hidden.delete(type);
    if (!show) state.hidden.add(type);
    button.setAttribute("aria-pressed", show);
    drawMap();
  };
}

function setPos(lat, lng) {
  state.pos = [lat, lng];
  layers.me.clearLayers();
  L.marker(state.pos, { icon: pin("me", "나"), title: "내 위치", zIndexOffset: 1000 }).addTo(layers.me);
  if (state.tab === "route") showEnds();
}
function stopGps() {
  if (state.gps !== null) navigator.geolocation.clearWatch(state.gps);
  state.gps = null;
}
function setPicking(on) {
  state.picking = on;
  $("#pick").setAttribute("aria-pressed", on);
}
$("#gps").onclick = () => {
  if (!navigator.geolocation) return toast("이 브라우저는 위치 기능을 지원하지 않습니다.");
  setPicking(false);
  stopGps();
  let first = true;
  state.gps = navigator.geolocation.watchPosition(p => {
    setPos(p.coords.latitude, p.coords.longitude);
    if (first) {
      first = false;
      map.setView(state.pos, 16);
      if (state.tab === "around") guard(showArea)(...state.pos);
    }
  }, () => { stopGps(); toast("위치를 가져오지 못했습니다. ‘위치 직접 지정’을 이용해 주세요."); },
  { enableHighAccuracy: true, timeout: 15000 });
};
$("#pick").onclick = () => {
  setPicking(!state.picking);
  if (state.picking) toast("지도에서 내 위치를 눌러 주세요.");
};

map.on("click", guard(async ({ latlng }) => {
  const { lat, lng } = latlng.wrap();
  if (state.picking) {
    setPicking(false);
    stopGps();
    setPos(lat, lng);
    if (state.tab === "around") await showArea(lat, lng);
  } else if (state.tab === "around") {
    await showArea(lat, lng);
  } else if (state.tab === "route") {
    state.dest = [lat, lng];
    showEnds();
  } else if (state.tab === "report" && $("#reportForm")) {
    setReportAt([lat, lng]);
  }
}));

// ---------- 탭 ----------
const TABS = { around: viewAround, route: viewRoute, report: viewReport, family: viewFamily,
  account: viewAccount };
function openTab(tab) {
  state.tab = document.body.dataset.tab = tab;
  clearInterval(state.pollTimer);
  layers.tab.clearLayers();
  for (const b of document.querySelectorAll("nav button")) {
    if (b.dataset.tab === tab) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  }
  panel.scrollTop = 0;
  return guard(TABS[tab])();
}
for (const b of document.querySelectorAll("nav button")) b.onclick = () => openTab(b.dataset.tab);

const sampleNote = () => state.sample
  ? `<p class="sample">지금 보이는 시설은 무작위로 만든 가상 데이터입니다. 실제 이동에 참고하지 마세요.</p>` : "";
const loginPrompt = why => {
  panel.innerHTML = `<h1>로그인이 필요합니다</h1><p>${why}</p>
    <div class="row"><button class="primary" id="goLogin">로그인</button>
    <button id="goJoin">회원가입</button></div>`;
  $("#goLogin").onclick = () => openLogin();
  $("#goJoin").onclick = openSignup;
};

// ---------- 주변: 안전점수 ----------
async function viewAround() {
  if (state.pos) return showArea(...state.pos);
  panel.innerHTML = `${sampleNote()}<h1>이 주변에는 방범 시설이 얼마나 있을까요?</h1>
    <p>지도에서 궁금한 곳을 누르면 주변 안전점수와 가까운 방범 시설을 알려 드립니다.</p>
    <p class="muted">점수는 누른 곳 둘레의 CCTV, 비상벨, 파출소 수로 계산합니다.</p>`;
}

function lowDataNote({ region, minRate }) {
  const why = !region.name ? "어느 시군구인지 확인할 수 없는 곳입니다."
    : region.rate === null ? `${esc(region.name)}의 전체 CCTV 수를 확인할 수 없습니다.`
    : `${esc(region.name)}의 CCTV는 약 ${Math.floor(region.rate * 100)}%만 공개되어 있습니다.`;
  return `<p class="score nodata">데이터 부족</p>
    <p>${why} ${minRate * 100}% 이상 공개된 지역만 점수를 보여 드립니다. 위험한 곳이라는 뜻은 아닙니다.</p>`;
}

async function showArea(lat, lng) {
  const a = await api("GET", `/api/area?lat=${lat}&lng=${lng}`);
  if (state.tab !== "around") return;
  layers.tab.clearLayers();
  L.circle([lat, lng], { radius: a.radius, color: "#17251f", weight: 2, dashArray: "6 5", fill: false, interactive: false }).addTo(layers.tab);
  L.circleMarker([lat, lng], { radius: 6, color: "#17251f", weight: 3, fillColor: "#fff",
    fillOpacity: 1, interactive: false }).addTo(layers.tab);
  const empty = a.types.every(t => !t.count);
  const low = a.score === null;
  panel.innerHTML = `${sampleNote()}<h1>주변 ${a.radius}m 안전점수</h1>
    ${low ? lowDataNote(a) : `<p class="score">${a.score}<small>점 / ${a.maxScore}점</small></p>
    <p class="muted">${empty ? "등록된 시설이 없습니다. 데이터가 없는 지역일 수 있습니다."
      : a.rank ? `이곳이 속한 1km 구역은 시설이 등록된 ${a.totalAreas.toLocaleString()}곳 중 ${a.rank.toLocaleString()}위` : ""}</p>`}
    <table><thead><tr><th>시설</th><th>${low ? "공개된 개수" : "개수"}</th>${low ? "" : "<th>점수</th>"}</tr></thead><tbody>
    ${a.types.map(t => `<tr><td><i class="dot ${t.type}"></i>${esc(t.name)}</td><td>${t.count}</td>
      ${low ? "" : `<td>${t.score.toFixed(1)}</td>`}</tr>`).join("")}</tbody></table>
    <p class="muted">${low ? "실제 시설은 이보다 많을 수 있습니다." : `같은 시설이 몰려 있으면 하나가 더하는 점수는 줄어듭니다.
      시설이 갖춰진 정도를 나타내며 범죄가 적다는 뜻은 아닙니다.`}</p>
    <h2>누른 곳에서 가장 가까운 시설</h2>
    ${a.nearest.length ? `<div class="row">${a.nearest.map((n, i) => `<button data-i="${i}">
      <i class="dot ${n.type}"></i>${esc(n.name)} ${meters(n.distance)}</button>`).join("")}</div>
      <p class="muted">거리는 직선거리입니다.</p>`
      : `<p class="muted">가까운 곳에 등록된 시설이 없습니다.</p>`}`;
  for (const b of panel.querySelectorAll("[data-i]")) {
    b.onclick = () => { const n = a.nearest[b.dataset.i]; map.setView([n.lat, n.lng], 17); };
  }
}

// ---------- 안심 경로 ----------
async function viewRoute() {
  panel.innerHTML = `${sampleNote()}<h1>안심 경로 찾기</h1>
    <div class="row" id="places"></div>
    <p id="ends"></p>
    <div class="row"><button class="primary" id="find">경로 찾기</button><button id="savePlace">도착지 저장</button></div>
    <p class="muted">경로 50m 안의 시설 수를 1km당으로 바꿔 점수를 비교합니다. 최단 경로보다 1.5배 넘게 먼 길은
      제외합니다. 길 정보를 얻기 위해 출발지와 도착지 좌표가 OpenStreetMap 경로 서버로 전송됩니다.</p>
    <div id="routes"></div>`;
  $("#find").onclick = guard(findRoute);
  $("#savePlace").onclick = () => state.me ? openSavePlace(state.dest) : openLogin("", "자주 가는 곳을 저장하려면 로그인해 주세요.");
  showEnds();
  await showPlaces();
}

async function showPlaces() {
  const box = $("#places");
  if (!box) return;
  const { items } = state.me ? await api("GET", "/api/places") : { items: [] };
  box.innerHTML = items.map((p, i) => `<button data-place="${i}">${esc(p.name)}</button>`).join("");
  for (const b of box.querySelectorAll("[data-place]")) {
    b.onclick = () => {
      const p = items[b.dataset.place];
      state.dest = [p.lat, p.lng];
      showEnds();
      map.setView(state.dest, 15);
    };
  }
}

function showEnds() {
  layers.tab.clearLayers();
  $("#routes").innerHTML = "";
  if (state.dest) L.marker(state.dest, { icon: pin("dest", "도착", 34), title: "도착지" }).addTo(layers.tab);
  $("#ends").textContent = !state.pos ? "먼저 지도 위의 ‘내 위치’ 또는 ‘위치 직접 지정’으로 출발지를 정해 주세요."
    : !state.dest ? "지도에서 도착지를 눌러 주세요." : "출발지와 도착지를 정했습니다.";
  $("#find").disabled = !(state.pos && state.dest);
  $("#savePlace").hidden = !state.dest;
}

async function osrm(points, alternatives) {
  const path = points.map(([lat, lng]) => `${lng.toFixed(6)},${lat.toFixed(6)}`).join(";");
  const res = await fetch(`${ROUTER}${path}?overview=full&geometries=geojson&alternatives=${alternatives}`);
  if (!res.ok) throw new Error("경로 서버 오류");
  return (await res.json()).routes.map(r => r.geometry.coordinates.map(([lng, lat]) => [lat, lng]));
}

async function findRoute() {
  const { pos, dest } = state;
  const button = $("#find");
  button.disabled = true;
  button.textContent = "찾는 중…";
  try {
    const { vias } = await api("GET",
      `/api/route/vias?lat1=${pos[0]}&lng1=${pos[1]}&lat2=${dest[0]}&lng2=${dest[1]}`);
    // 기본 경로는 필수, 거점을 거치는 후보는 실패해도 나머지로 비교한다
    const [base, ...others] = await Promise.allSettled(
      [osrm([pos, dest], 3), ...vias.map(v => osrm([pos, v, dest], false))]);
    if (base.status === "rejected") throw new Error("길 정보를 가져오지 못했습니다. 잠시 후 다시 시도해 주세요.");
    const all = [...base.value, ...others.flatMap(o => o.value ?? [])];
    const paths = [...new Map(all.filter(p => p.length > 1).map(p => [JSON.stringify(p), p])).values()].slice(0, 8);
    if (!paths.length) throw new Error("걸어갈 수 있는 경로가 없습니다.");
    const result = await api("POST", "/api/route/score", { routes: paths });
    if (state.tab === "route" && state.pos === pos && state.dest === dest) showRoutes(paths, result);
  } finally {
    if (button.isConnected) {
      button.textContent = "경로 찾기";
      button.disabled = !(state.pos && state.dest);
    }
  }
}

function showRoutes(paths, { results, safest, shortest, lowData }) {
  showEnds();
  const same = safest === shortest;
  if (!same) L.polyline(paths[shortest], { color: "#5d6662", weight: 5, dashArray: "2 9" }).addTo(layers.tab);
  const line = L.polyline(paths[safest], { color: "#0a6b4f", weight: 7, opacity: .9 }).addTo(layers.tab);
  map.fitBounds(line.getBounds(), { padding: [40, 60] });
  const s = results[safest], q = results[shortest];
  const rows = [["거리", r => meters(r.length)], ["예상 시간", r => `${Math.ceil(r.length / 67)}분`],
    ["CCTV", r => r.counts.T01], ["비상벨", r => r.counts.T02], ["파출소", r => r.counts.T03],
    ["시설 점수", r => r.score]];
  $("#routes").innerHTML = `<h2>${same ? "최단 경로의 시설 점수가 가장 높습니다"
      : `${meters(s.length - q.length)} 더 걷고 시설이 많은 길로 갑니다`}</h2>
    ${lowData.length ? `<p class="sample">${lowData.map(esc).join(", ")}: CCTV 공개 데이터가 부족합니다.
      공개된 시설만으로 비교한 결과이니 참고만 하세요.</p>` : ""}
    <table><thead><tr><th></th><th>안심 경로 (초록)</th>${same ? "" : "<th>최단 경로 (점선)</th>"}</tr></thead>
    <tbody>${rows.map(([name, f]) => `<tr><th>${name}</th><td>${f(s)}</td>${same ? "" : `<td>${f(q)}</td>`}</tr>`).join("")}
    </tbody></table><p class="muted">후보 ${results.length}개를 비교했습니다. 시설 수에 따른 점수이며 안전을 보장하지 않습니다.</p>`;
  $("#routes").scrollIntoView({ block: "start" });
}

// ---------- 제보 ----------
async function viewReport() {
  const { items } = await api("GET", "/api/reports");
  if (state.tab !== "report") return;
  const admin = state.me?.isAdmin;
  panel.innerHTML = `<h1>위험 요소 제보</h1>
    <div class="row"><button class="primary" id="newReport">제보 작성</button></div>
    <ul>${items.map((r, i) => `<li><button class="link" data-i="${i}">${esc(r.title)}</button>
      <p><span class="status ${esc(r.status)}">${esc(r.status)}</span>
      <span class="muted">${esc(r.category)} · ${esc(r.date.slice(0, 16))}${r.mine ? " · 내 제보" : ""}${r.author ? ` · ${esc(r.author)}` : ""}</span></p>
      <p>${esc(r.content)}</p>
      ${admin || (r.mine && r.status === "대기") ? `<div class="row">
        ${r.mine && r.status === "대기" ? `<button data-edit="${i}">수정</button>` : ""}
        <button data-delete="${i}">삭제</button></div>` : ""}
      ${admin ? `<label>처리 상태<select data-report="${r.id}">${["대기", "진행", "완료"].map(s =>
        `<option ${s === r.status ? "selected" : ""}>${s}</option>`).join("")}</select></label>` : ""}</li>`).join("")
      || "<li>아직 제보가 없습니다.</li>"}</ul>`;
  layers.tab.clearLayers();
  for (const r of items) {
    L.marker([r.lat, r.lng], { icon: pin("report", "!"), title: r.title })
      .bindTooltip(`${esc(r.title)} (${esc(r.status)})`).addTo(layers.tab);
  }
  $("#newReport").onclick = () => state.me ? reportForm() : loginPrompt("제보하려면 로그인해 주세요.");
  for (const b of panel.querySelectorAll("[data-i]")) {
    b.onclick = () => { const r = items[b.dataset.i]; map.setView([r.lat, r.lng], 17); };
  }
  for (const b of panel.querySelectorAll("[data-edit]")) b.onclick = () => reportForm(items[b.dataset.edit]);
  for (const b of panel.querySelectorAll("[data-delete]")) {
    b.onclick = guard(async () => {
      const r = items[b.dataset.delete];
      if (!confirm(`‘${r.title}’ 제보를 삭제할까요?`)) return;
      try {
        await api("DELETE", "/api/reports", { id: r.id });
        toast("제보를 삭제했습니다.");
      } finally { await viewReport(); }
    });
  }
  for (const s of panel.querySelectorAll("[data-report]")) {
    s.onchange = guard(async () => {
      try {
        const { mail } = await api("PATCH", "/api/reports", { id: +s.dataset.report, status: s.value });
        toast(mail === "queued" ? "상태를 바꾸고 제보자에게 메일을 보내는 중입니다."
          : mail === "off" ? "상태를 바꿨습니다. 알림을 받지 않는 회원이라 메일은 보내지 않았습니다."
          : "상태를 바꿨습니다. 메일 설정이 없어 알림은 보내지 않았습니다.");
      } finally { await viewReport(); }
    });
  }
}

function reportForm(old) {
  panel.innerHTML = `<h1>${old ? "제보 수정" : "제보 작성"}</h1><form id="reportForm">
    <p id="reportAt"></p>
    <label>카테고리<select name="category">${state.categories.map(c => `<option ${c === old?.category ? "selected" : ""}>${esc(c)}</option>`).join("")}</select></label>
    <label>제목<input name="title" maxlength="50" value="${esc(old?.title)}" required></label>
    <label>내용<textarea name="content" rows="3" maxlength="2000" required>${esc(old?.content)}</textarea></label>
    <p class="muted">제목, 내용, 위치는 모든 이용자에게 공개됩니다.</p>
    <div class="row"><button class="primary">${old ? "저장" : "제보하기"}</button><button type="button" id="cancel">취소</button></div></form>`;
  setReportAt(old ? [old.lat, old.lng] : state.pos);
  panel.scrollTop = 0;
  $("#cancel").onclick = () => openTab("report");
  onSubmit("#reportForm", async f => {
    if (!state.reportAt) throw new Error("지도에서 제보할 위치를 눌러 주세요.");
    const [lat, lng] = state.reportAt;
    await api(old ? "PUT" : "POST", "/api/reports", { ...f, lat, lng, id: old?.id });
    await openTab("report");
    toast(old ? "제보를 수정했습니다." : "제보를 접수했습니다.");
  });
}
function setReportAt(at) {
  state.reportAt = at;
  layers.tab.clearLayers();
  if (at) L.marker(at, { icon: pin("report", "!", 30), title: "제보 위치" }).addTo(layers.tab);
  $("#reportAt").textContent = at ? `위치: ${at[0].toFixed(5)}, ${at[1].toFixed(5)} (지도를 눌러 변경)`
    : "지도에서 제보할 위치를 눌러 주세요.";
}

function onSubmit(selector, fn) {
  const form = $(selector);
  form.onsubmit = guard(async event => {
    event.preventDefault();
    const button = $("button:not([type=button])", form);
    button.disabled = true;
    try { await fn(Object.fromEntries(new FormData(form))); } finally { button.disabled = false; }
  });
}

// ---------- 보호: 자녀 위치 ----------
async function viewFamily() {
  if (!state.me) return loginPrompt("보호자를 등록하거나 자녀의 위치를 보려면 로그인해 주세요.");
  await refreshMe();
  if (state.tab !== "family") return;
  const me = state.me;
  if (!me) return loginPrompt("로그인이 만료되었습니다. 다시 로그인해 주세요.");
  const contacts = (await api("GET", "/api/contacts")).items;
  if (state.tab !== "family") return;
  panel.innerHTML = `<h1>긴급 전화</h1><div class="row"><a class="call police" href="tel:112">112 신고</a>
      ${contacts.map(c => `<a class="call" href="${tel(c.phone)}">${esc(c.name)}</a>`).join("")}
      <button id="editContacts">${contacts.length ? "편집" : "비상 연락처 등록"}</button></div>
    <h2>내 위치를 보호자에게 보내기</h2>
    ${me.parentId ? `<p>보호자: ${me.parentAccepted ? `<b>${esc(me.parentName)}</b> (${esc(me.parentId)})`
        : `<b>${esc(me.parentId)}</b> <span class="status">수락 대기 중</span>`}</p>
      <label class="check"><input type="checkbox" id="agree" ${me.locationAgree ? "checked" : ""}>위치 정보 제공에 동의합니다</label>
      <p id="sending" class="muted"></p>
      <div class="row"><button id="send"></button><button id="unlink" ${me.isMinor ? "hidden" : ""}>${me.parentAccepted ? "보호자 해제" : "요청 취소"}</button></div>
      <p class="muted">위치 기록은 24시간 뒤 삭제됩니다. 동의를 철회하거나 보호자를 해제하면 바로 삭제됩니다.</p>`
    : `<form id="parentForm"><label>보호자 아이디<input name="parentId" maxlength="20" autocomplete="off" required></label>
      <p class="muted">상대가 요청을 수락하고 내가 위치 제공에 동의하면 이 회원이 내 위치를 볼 수 있습니다.</p>
      <button class="primary">보호자 요청</button></form>`}
    <div id="requests"></div><h2>내가 보호하는 사람</h2><ul id="children"></ul>
    ${me.isMinor ? "" : `<div class="row"><button id="addChild">만 14세 미만 자녀 계정 만들기</button></div>`}`;
  $("#editContacts").onclick = guard(openContacts);
  if ($("#addChild")) $("#addChild").onclick = openAddChild;
  if (me.parentId) {
    $("#agree").onchange = guard(async e => {
      if (!e.target.checked) stopSending();
      try { await patchMe({ locationAgree: e.target.checked }); } finally { await openTab("family"); }
    });
    $("#unlink").onclick = guard(async () => {
      if (!confirm(me.parentAccepted ? "보호자 등록을 해제할까요?" : "보호자 요청을 취소할까요?")) return;
      stopSending();
      await patchMe({ parentId: null });
      await openTab("family");
    });
    $("#send").onclick = guard(async () => {
      if (state.sendTimer) stopSending(); else await startSending();
      showSending();
    });
    showSending();
  } else {
    onSubmit("#parentForm", async f => { await patchMe(f); await openTab("family"); });
  }
  let first = true;
  const poll = async () => {
    if (state.me?.parentId && !state.me.parentAccepted) {   // 보호자의 응답을 기다리는 중
      await refreshMe();
      if (state.tab === "family" && (state.me?.parentAccepted || !state.me?.parentId)) return openTab("family");
    }
    const { items, requests } = await api("GET", "/api/children");
    if (state.tab !== "family" || !$("#children")) return;
    showRequests(requests);
    showChildren(items, first);
    first = false;
  };
  clearInterval(state.pollTimer);
  state.pollTimer = setInterval(guard(poll), SEND_EVERY);
  await poll();
}

async function refreshMe() {
  state.me = (await api("GET", "/api/me")).user;
}
async function answerChild(id, accept) {
  try { await api("PATCH", "/api/children", { id, accept }); } finally { await openTab("family"); }
}
function showRequests(requests) {
  $("#requests").innerHTML = requests.length ? `<h2>받은 보호 요청</h2><ul>${requests.map((r, i) => `<li>
    <b>${esc(r.name)}</b> (${esc(r.id)})<div class="row"><button class="primary" data-yes="${i}">수락</button>
    <button data-no="${i}">거절</button></div></li>`).join("")}</ul>` : "";
  for (const b of panel.querySelectorAll("[data-yes]")) b.onclick = guard(() => answerChild(requests[b.dataset.yes].id, true));
  for (const b of panel.querySelectorAll("[data-no]")) b.onclick = guard(() => answerChild(requests[b.dataset.no].id, false));
}

async function patchMe(body) {
  state.me = (await api("PATCH", "/api/me", body)).user;
}

async function sendPos() {
  const [lat, lng] = state.pos;
  try {
    await api("POST", "/api/location", { lat, lng });
  } catch (err) {
    if (err.status) {            // 보호 해제, 로그아웃 등으로 거부되면 반복 전송을 멈춘다
      stopSending();
      if (state.tab === "family") await openTab("family");
    }
    throw err;
  }
  state.sent = new Date();
  showSending();
}
async function startSending() {
  if (!state.pos) throw new Error("먼저 지도 위의 ‘내 위치’ 또는 ‘위치 직접 지정’으로 위치를 정해 주세요.");
  await sendPos();
  state.sendTimer = setInterval(guard(sendPos), SEND_EVERY);
}
function stopSending() {
  clearInterval(state.sendTimer);
  state.sendTimer = state.sent = null;
}
function showSending() {
  if (!$("#send")) return;
  const on = Boolean(state.sendTimer);
  $("#send").textContent = on ? "위치 보내기 중지" : "위치 보내기 시작";
  $("#send").className = on ? "" : "primary";
  $("#send").disabled = !(state.me.locationAgree && state.me.parentAccepted);
  $("#sending").textContent = on
    ? `10초마다 보내는 중 · 마지막 전송 ${state.sent.toLocaleTimeString("ko-KR")}. 이 화면을 닫으면 멈춥니다.`
    : !state.me.parentAccepted ? "보호자가 수락하면 위치를 보낼 수 있습니다." : "지금은 위치를 보내지 않습니다.";
}

function showChildren(items, focus) {
  layers.tab.clearLayers();
  $("#children").innerHTML = items.map((c, i) => `<li>
    <button class="link" data-i="${i}" ${c.time ? "" : "disabled"}>${esc(c.name)} (${esc(c.id)})</button>
    <p class="muted">${!c.agree ? "위치 제공에 동의하지 않았습니다." : !c.time ? "아직 받은 위치가 없습니다."
      : c.age < 30 ? `실시간 수신 중 · ${esc(c.time)}` : `수신이 끊겼습니다 · 마지막 위치 ${esc(c.time)}`}</p>
    <button data-release="${i}">${c.isMinor ? "계정 삭제" : "보호 해제"}</button></li>`).join("")
    || `<li class="muted">아직 없습니다. 상대가 내 아이디로 보호자 요청을 보내면 위에 나타납니다.</li>`;
  for (const b of panel.querySelectorAll("[data-release]")) {
    b.onclick = guard(async () => {
      const c = items[b.dataset.release];
      if (c.isMinor) return openDeleteChild(c);
      if (confirm(`${c.name}님의 보호를 해제할까요? 위치 기록도 삭제됩니다.`)) await answerChild(c.id, false);
    });
  }
  const located = items.filter(c => c.time);
  for (const c of located) {
    L.polyline(c.trail, { color: "#0a6b4f", weight: 4, opacity: .5 }).addTo(layers.tab);
    L.marker(c.trail[0], { icon: pin("child", c.name.slice(0, 2), 36), title: c.name }).addTo(layers.tab);
  }
  if (focus && located.length) map.setView(located[0].trail[0], 16);
  for (const b of panel.querySelectorAll("#children [data-i]")) {
    b.onclick = () => map.setView(items[b.dataset.i].trail[0], 17);
  }
}

guard(async () => {
  const boot = await api("GET", "/api/me");
  Object.assign(state, { me: boot.user, sample: boot.sampleData, categories: boot.categories });
  drawMap();
  await openTab("around");
})();
