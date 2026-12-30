"use strict";
// 회원 화면: 로그인, 가입, 계정 찾기, 내 정보. ($, api, esc, state, toast 등은 app.js에 있다)

const LOGO = `<svg class="logo" viewBox="0 0 48 48" aria-hidden="true"><path fill="#0a6b4f" d="M24 3 42 9v14c0 11-7.5 18.5-18 22C13.5 41.5 6 34 6 23V9z"/>
  <path fill="none" stroke="#fff" stroke-width="4" stroke-linecap="round" stroke-linejoin="round" d="m15.5 24 6 6 11-12"/></svg>`;
const TERMS = [["terms", "이용약관", true], ["privacy", "개인정보 수집·이용", true], ["location", "위치정보 제공", false]];

// ---------- 공통 부품 ----------
const sheet = () => $("#sheet");
let countdown;
function closeSheet() {
  clearInterval(countdown);
  if (sheet().open) sheet().close();
}

/** 전체 화면 시트를 그린다. back이 있으면 뒤로 가기, 없으면 닫기 버튼이 나온다. */
function screen(title, html, { back, step, total } = {}) {
  clearInterval(countdown);
  sheet().innerHTML = `<header><button type="button" class="icon" id="sheetBack" aria-label="${back ? "뒤로" : "닫기"}">${back ? "‹" : "×"}</button>
    <span>${esc(title)}</span></header>
    ${step ? `<div class="progress" role="progressbar" aria-label="가입 단계" aria-valuemin="1" aria-valuemax="${total}" aria-valuenow="${step}"><i style="width:${step / total * 100}%"></i></div>` : ""}
    <div class="body">${html}</div>`;
  $("#sheetBack").onclick = back || closeSheet;
  for (const b of sheet().querySelectorAll("[data-show]")) {
    b.onclick = () => {
      const input = $(`[name="${b.dataset.show}"]`, sheet());
      const show = input.type === "password";
      input.type = show ? "text" : "password";
      b.textContent = show ? "숨기기" : "보기";
      b.setAttribute("aria-pressed", show);
    };
  }
  for (const b of sheet().querySelectorAll("[data-doc]")) b.onclick = () => showDoc(b.dataset.doc);
  if (!sheet().open) sheet().showModal();
  sheet().scrollTop = 0;
  $(".body input:not([type=checkbox])", sheet())?.focus();
}

/** 시트 안의 폼을 처리한다. 오류는 버튼 위에 바로 보여준다. */
function sheetForm(fn, selector = "form") {
  const form = $(selector, sheet());
  form.noValidate = true;
  form.onsubmit = async event => {
    event.preventDefault();
    const button = $("button.primary, button.danger", form), error = $(".error", form);
    error.textContent = "";
    const empty = [...form.elements].find(e => e.required && (e.type === "checkbox" ? !e.checked : !e.value.trim()));
    if (empty) {
      error.textContent = empty.dataset.need || `${empty.dataset.label}을(를) 입력해 주세요.`;
      return empty.focus();
    }
    button.disabled = true;
    try { await fn(Object.fromEntries(new FormData(form)), form); }
    catch (err) { error.textContent = err.message; }
    finally { button.disabled = false; }
  };
}

const field = (name, label, { type = "text", hint = "", value = "", required = true, attrs = "" } = {}) => `
  <div class="field"><label for="f-${name}">${label}${required ? "" : ` <small>선택</small>`}</label>
    <div class="input"><input id="f-${name}" name="${name}" type="${type}" value="${esc(value)}" data-label="${label}"
      ${required ? "required" : ""} aria-describedby="h-${name}" ${attrs}>
      ${type === "password" ? `<button type="button" data-show="${name}" aria-pressed="false" aria-label="${label} 보기">보기</button>` : ""}</div>
    <p class="hint" id="h-${name}">${hint}</p></div>`;
const submit = (label, cls = "primary") => `<p class="error" role="alert"></p><button class="${cls} wide">${label}</button>`;
const hint = (name, message, kind = "") => {
  const p = $(`#h-${name}`, sheet());
  if (p) { p.textContent = message; p.className = `hint ${kind}`; }
};
const newPassword = (label = "비밀번호") => field("password", label, { type: "password", hint: "8자 이상, 영문과 숫자(또는 기호)를 함께",
  attrs: 'autocomplete="new-password" maxlength="64"' }) + field("again", `${label} 확인`, { type: "password",
  attrs: 'autocomplete="new-password" maxlength="64"' });

function watchPassword() {
  const pw = $("[name=password]", sheet()), again = $("[name=again]", sheet());
  const check = () => {
    const ok = pw.value.length >= 8 && /[A-Za-z]/.test(pw.value) && /[^A-Za-z]/.test(pw.value);
    hint("password", ok ? "사용할 수 있는 형식입니다." : "8자 이상, 영문과 숫자(또는 기호)를 함께", ok ? "good" : "");
    const same = pw.value === again.value;
    hint("again", !again.value ? "" : same ? "비밀번호가 같습니다." : "비밀번호가 서로 다릅니다.", same ? "good" : "bad");
  };
  pw.oninput = again.oninput = check;
}
function samePassword(f) {
  if (f.password !== f.again) throw new Error("비밀번호가 서로 다릅니다.");
}
function watchId() {
  const input = $("[name=id]", sheet());
  input.onchange = async () => {
    if (!input.value.trim()) return;
    try {
      const { id, available } = await api("POST", "/api/id-check", { id: input.value });
      input.value = id;
      hint("id", available ? "사용할 수 있는 아이디입니다." : "이미 사용 중인 아이디입니다.", available ? "good" : "bad");
    } catch (err) { hint("id", err.message, "bad"); }
  };
}
/** 19990131 → 1999-01-31 */
function birthDate(value) {
  const d = value.replace(/\D/g, "");
  if (d.length !== 8) throw new Error("생년월일을 8자리 숫자로 입력해 주세요. 예: 19990131");
  return `${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6)}`;
}
const ID_FIELD = { hint: "영문으로 시작하는 4~20자", attrs: 'maxlength="20" autocapitalize="none" autocomplete="username" spellcheck="false"' };
const BIRTH_FIELD = { hint: "8자리 숫자. 예: 19990131", attrs: 'inputmode="numeric" maxlength="10" autocomplete="bday"' };

async function showDoc(id) {
  const dialog = $("#doc");
  const html = new DOMParser().parseFromString(await (await fetch("/terms.html")).text(), "text/html");
  dialog.innerHTML = `<header><button type="button" class="icon" aria-label="닫기">×</button><span>약관</span></header>
    <div class="body">${html.getElementById(id).innerHTML}</div>`;
  $("button", dialog).onclick = () => dialog.close();
  dialog.showModal();
  dialog.scrollTop = 0;
}

/** 이메일 인증 (가입, 아이디 찾기, 비밀번호 재설정, 이메일 변경이 함께 쓴다) */
function verifyEmail({ title, intro, purpose, withId, back, step, total, done, email = "", id = "" }) {
  const ask = () => {
    screen(title, `<h1>${intro}</h1><form>
      ${withId ? field("id", "아이디", { value: id, attrs: ID_FIELD.attrs }) : ""}
      ${field("email", "이메일", { type: "email", value: email, attrs: 'autocomplete="email" maxlength="100" inputmode="email"' })}
      ${submit("인증번호 받기")}</form>`, { back, step, total });
    sheetForm(async f => {
      ({ email } = f);
      id = f.id ?? id;
      enter(await api("POST", "/api/verify/send", { purpose, email, id }));
    });
  };
  const enter = ({ verifyId, minutes, devMail }) => {
    screen(title, `<h1>인증번호 6자리를 입력해 주세요</h1><p class="muted"><b>${esc(email)}</b>(으)로 보냈습니다.</p>
      ${devMail ? `<p class="sample">메일 서버가 아직 연결되지 않아, 인증번호는 서버를 실행한 창에 표시됩니다.</p>` : ""}
      <form>${field("code", "인증번호", { attrs: 'class="code" inputmode="numeric" autocomplete="one-time-code" maxlength="6"' })}
      ${submit("확인")}</form>
      <div class="links"><button type="button" id="resend">인증번호 다시 받기</button></div>
      <p class="muted">메일이 없으면 스팸함을 확인해 주세요.${withId ? " 아이디와 이메일이 가입 정보와 다르면 메일이 가지 않습니다." : ""}</p>`,
      { back: ask, step, total });
    const until = Date.now() + minutes * 60_000;
    const tick = () => {
      const left = Math.max(0, Math.round((until - Date.now()) / 1000));
      hint("code", left ? `남은 시간 ${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}` : "시간이 지났습니다. 인증번호를 다시 받아 주세요.", left ? "" : "bad");
    };
    tick();
    countdown = setInterval(tick, 1000);
    $("#resend").onclick = async () => {
      try {
        enter(await api("POST", "/api/verify/send", { purpose, email, id }));
        toast("인증번호를 다시 보냈습니다.");
      } catch (err) { $(".error", sheet()).textContent = err.message; }
    };
    sheetForm(async f => done({ verifyId, email, id, ...await api("POST", "/api/verify/check", { verifyId, code: f.code }) }));
  };
  ask();
}

// ---------- 로그인 ----------
function openLogin(id = "", notice = "") {
  screen("로그인", `<div class="brand">${LOGO}<h1>방범앱</h1><p class="muted">더 밝은 길로, 함께 안전하게</p></div>
    ${notice ? `<p class="notice">${esc(notice)}</p>` : ""}
    <form>${field("id", "아이디 또는 이메일", { value: id, attrs: 'autocomplete="username" autocapitalize="none" spellcheck="false" maxlength="100"' })}
      ${field("password", "비밀번호", { type: "password", attrs: 'autocomplete="current-password" maxlength="100"' })}
      <label class="check"><input type="checkbox" name="keep">로그인 유지 <small class="muted">(30일, 내 기기에서만)</small></label>
      ${submit("로그인")}</form>
    <div class="links"><button type="button" id="findId">아이디 찾기</button><button type="button" id="findPw">비밀번호 찾기</button></div>
    <button type="button" class="wide" id="join">회원가입</button>`);
  $("#findId").onclick = openFindId;
  $("#findPw").onclick = () => openReset();
  $("#join").onclick = openSignup;
  if (id) $("[name=password]", sheet()).focus();
  sheetForm(async f => signedIn((await api("POST", "/api/login", { ...f, keep: f.keep === "on" })).user));
}
async function signedIn(user) {
  state.me = user;
  closeSheet();
  await openTab(state.tab);
  toast(`${user.name}님, 반갑습니다.`);
}

function openFindId() {
  verifyEmail({ title: "아이디 찾기", intro: "가입할 때 쓴 이메일을 입력해 주세요", purpose: "find", back: () => openLogin(),
    done: ({ accounts, email }) => showAccounts("아이디 찾기", accounts, email) });
}
function showAccounts(title, accounts, email) {
  screen(title, accounts.length ? `<h1>${esc(email)}로 가입한 아이디입니다</h1>
      <ul class="cards">${accounts.map(a => `<li><b>${esc(a.id)}</b><span class="muted">${esc(a.joined)} 가입</span></li>`).join("")}</ul>
      <button class="primary wide" id="toLogin">로그인하기</button><button class="wide" id="toReset">비밀번호 찾기</button>`
    : `<h1>이 이메일로 가입한 계정이 없습니다</h1><p class="muted">${esc(email)}</p><button class="primary wide" id="toJoin">회원가입</button>`,
    { back: () => openLogin() });
  if (accounts.length) {
    $("#toLogin").onclick = () => openLogin(accounts[0].id);
    $("#toReset").onclick = () => openReset(accounts[0].id, email);
  } else $("#toJoin").onclick = openSignup;
}

function openReset(id = "", email = "") {
  verifyEmail({ title: "비밀번호 찾기", intro: "아이디와 이메일을 입력해 주세요", purpose: "reset", withId: true, id, email,
    back: () => openLogin(), done: ({ verifyId }) => {
      screen("비밀번호 찾기", `<h1>새 비밀번호를 정해 주세요</h1><p class="muted">바꾸면 모든 기기에서 로그아웃됩니다.</p>
        <form>${newPassword("새 비밀번호")}${submit("비밀번호 바꾸기")}</form>`, { back: () => openLogin() });
      watchPassword();
      sheetForm(async f => {
        samePassword(f);
        const done = await api("POST", "/api/password/reset", { verifyId, password: f.password });
        openLogin(done.id, "비밀번호를 바꿨습니다. 새 비밀번호로 로그인해 주세요.");
      });
    } });
}

// ---------- 회원가입 (약관 → 이메일 → 계정 → 개인정보) ----------
function openSignup() {
  const draft = {}, total = 4;
  const terms = () => {
    screen("회원가입", `<h1>약관에 동의해 주세요</h1><form>
      <label class="check all"><input type="checkbox" id="all"><b>전체 동의</b></label>
      ${TERMS.map(([id, name, must]) => `<div class="agree"><label class="check"><input type="checkbox" name="${id}" ${draft.agree?.[id] ? "checked" : ""}
        ${must ? `required data-need="필수 약관에 동의해 주세요."` : ""}><span>${must ? "[필수]" : "[선택]"} ${name}</span></label>
        <button type="button" data-doc="${id}" aria-label="${name} 내용 보기">보기</button></div>`).join("")}
      <p class="muted">위치정보 제공은 보호자에게 위치를 보낼 때만 필요하며 나중에 바꿀 수 있습니다.</p>
      <p class="muted">만 14세 미만은 보호자가 자신의 ‘보호’ 화면에서 계정을 만들어 줘야 합니다.</p>
      ${submit("다음")}</form>`, { back: () => openLogin(), step: 1, total });
    const all = $("#all"), boxes = [...sheet().querySelectorAll(".agree input")];
    const sync = () => { all.checked = boxes.every(b => b.checked); };
    all.onchange = () => boxes.forEach(b => { b.checked = all.checked; });
    boxes.forEach(b => { b.onchange = sync; });
    sync();
    sheetForm(async f => {
      draft.agree = Object.fromEntries(TERMS.map(([id]) => [id, f[id] === "on"]));
      email();
    });
  };
  const email = () => verifyEmail({ title: "회원가입", intro: "이메일을 인증해 주세요", purpose: "signup", back: terms, step: 2, total,
    email: draft.email, done: ({ verifyId, email, accounts }) => {
      if (accounts.length) return showAccounts("이미 가입된 이메일", accounts, email);
      Object.assign(draft, { verifyId, email });
      account();
    } });
  const account = () => {
    screen("회원가입", `<h1>로그인 정보를 정해 주세요</h1><form>${field("id", "아이디", { ...ID_FIELD, value: draft.id })}
      ${newPassword()}${submit("다음")}</form>`, { back: email, step: 3, total });
    watchId();
    watchPassword();
    sheetForm(async f => {
      samePassword(f);
      const { id, available } = await api("POST", "/api/id-check", { id: f.id });
      if (!available) throw new Error("이미 사용 중인 아이디입니다.");
      Object.assign(draft, { id, password: f.password });
      profile();
    });
  };
  const profile = () => {
    screen("회원가입", `<h1>본인 정보를 입력해 주세요</h1><form>
      ${field("name", "이름", { value: draft.name, attrs: 'autocomplete="name" maxlength="20"' })}
      ${field("birth", "생년월일", { ...BIRTH_FIELD, value: draft.birth })}
      ${field("phone", "휴대전화", { type: "tel", required: false, value: draft.phone, attrs: 'autocomplete="tel" maxlength="13" placeholder="010-0000-0000"' })}
      ${submit("가입하기")}</form>`, { back: account, step: 4, total });
    sheetForm(async f => {
      Object.assign(draft, f);
      const { user } = await api("POST", "/api/signup", { ...draft, birth: birthDate(f.birth) });
      state.me = user;
      openTab(state.tab);
      screen("가입 완료", `<div class="brand">${LOGO}<h1>${esc(user.name)}님, 환영합니다</h1>
        <p class="muted">비상 연락처를 등록해 두면 보호 화면에서 바로 전화할 수 있습니다.</p></div>
        <button class="primary wide" id="addContact">비상 연락처 등록</button><button class="wide" id="later">나중에 하기</button>`);
      $("#addContact").onclick = openContacts;
      $("#later").onclick = closeSheet;
    });
  };
  terms();
}

// ---------- 내 정보 ----------
const row = (id, label, value = "") => `<li><button type="button" class="menu" id="${id}"><span>${label}</span>
  <span class="value">${esc(value)}</span></button></li>`;
const toggle = (id, label, note, on) => `<li><label class="switch"><span>${label}<small>${note}</small></span>
  <input type="checkbox" role="switch" id="${id}" ${on ? "checked" : ""}></label></li>`;

async function viewAccount() {
  if (!state.me) {
    panel.innerHTML = `<div class="welcome">${LOGO}<h1>로그인하고 더 안전하게</h1>
      <p class="muted">위험 요소 제보, 보호자에게 위치 보내기, 자주 가는 곳 저장을 쓸 수 있습니다.</p>
      <button class="primary wide" id="goLogin">로그인</button><button class="wide" id="goJoin">회원가입</button></div>`;
    $("#goLogin").onclick = () => openLogin();
    $("#goJoin").onclick = openSignup;
    return;
  }
  const me = state.me;
  panel.innerHTML = `<div class="profile"><span class="avatar" aria-hidden="true">${esc([...me.name][0])}</span>
      <div><h1>${esc(me.name)}</h1><p class="muted">${esc(me.id)} · ${esc(me.joined)} 가입</p></div></div>
    ${me.emailVerified || me.isMinor ? "" : `<p class="sample">이메일이 인증되지 않았습니다. 인증하면 이메일로도 로그인할 수 있습니다.</p>`}
    <h2>계정</h2><ul class="menus">${row("mProfile", "개인정보", me.phone || "전화번호 없음")}
      ${me.isMinor ? "" : row("mEmail", "이메일", me.email)}
      ${row("mPassword", "비밀번호 변경", `${me.passwordChanged} 변경`)}
      ${row("mSessions", "로그인된 기기")}</ul>
    <h2>안전</h2><ul class="menus">${row("mContacts", "비상 연락처")}${row("mPlaces", "자주 가는 곳")}
      ${toggle("tLocation", "위치정보 제공", "수락된 보호자에게만 보냅니다", me.locationAgree)}</ul>
    <h2>알림과 약관</h2><ul class="menus">${toggle("tNotify", "제보 처리 결과 메일", "처리 상태가 바뀌면 알려 드립니다", me.notifyAgree)}
      ${TERMS.map(([id, name]) => row(`d-${id}`, name)).join("")}</ul>
    <div class="links"><button type="button" id="logout">로그아웃</button>
      ${me.isAdmin || me.isMinor ? "" : `<button type="button" id="leave">회원 탈퇴</button>`}</div>`;
  const on = { mProfile: openProfile, mEmail: openEmail, mPassword: openPassword, mSessions: openSessions,
    mContacts: openContacts, mPlaces: openPlaces, leave: openWithdraw };
  for (const [id, fn] of Object.entries(on)) if ($(`#${id}`)) $(`#${id}`).onclick = guard(async () => fn());
  for (const [id] of TERMS) $(`#d-${id}`).onclick = guard(() => showDoc(id));
  const bind = (id, key) => {
    $(id).onchange = guard(async e => {
      if (key === "locationAgree" && !e.target.checked) stopSending();
      try { await patchMe({ [key]: e.target.checked }); toast("저장했습니다."); } finally { await openTab("account"); }
    });
  };
  bind("#tLocation", "locationAgree");
  bind("#tNotify", "notifyAgree");
  $("#logout").onclick = guard(async () => {
    await api("POST", "/api/logout", {});
    signedOut("로그아웃했습니다.");
  });
}
function signedOut(message) {
  stopSending();
  state.me = null;
  closeSheet();
  openTab(state.tab);
  toast(message);
}
function saved(message) {
  closeSheet();
  openTab(state.tab);
  toast(message);
}

function openProfile() {
  const me = state.me;
  screen("개인정보", `<form>${field("name", "이름", { value: me.name, attrs: 'autocomplete="name" maxlength="20"' })}
    ${field("phone", "휴대전화", { type: "tel", required: false, value: me.phone, attrs: 'autocomplete="tel" maxlength="13" placeholder="010-0000-0000"' })}
    <dl><dt>아이디</dt><dd>${esc(me.id)}</dd><dt>생년월일</dt><dd>${esc(me.birth)}</dd></dl>
    <p class="muted">아이디와 생년월일은 바꿀 수 없습니다.</p>${submit("저장")}</form>`);
  sheetForm(async f => { await patchMe(f); saved("개인정보를 저장했습니다."); });
}

function openEmail() {
  const me = state.me;
  verifyEmail({ title: "이메일", intro: me.emailVerified ? "새 이메일을 입력해 주세요" : "이메일을 인증해 주세요", purpose: "email",
    email: me.emailVerified ? "" : me.email, done: ({ verifyId, email }) => {
      screen("이메일", `<h1>비밀번호를 한 번 더 확인합니다</h1><p class="muted">${esc(email)}</p>
        <form>${field("password", "비밀번호", { type: "password", attrs: 'autocomplete="current-password"' })}${submit("이메일 저장")}</form>`);
      sheetForm(async f => {
        state.me = (await api("PUT", "/api/email", { verifyId, password: f.password })).user;
        saved("이메일을 저장했습니다.");
      });
    } });
}

function openPassword() {
  screen("비밀번호 변경", `<form>${field("current", "현재 비밀번호", { type: "password", attrs: 'autocomplete="current-password"' })}
    ${newPassword("새 비밀번호")}<p class="muted">바꾸면 다른 기기에서는 로그아웃됩니다.</p>${submit("비밀번호 바꾸기")}</form>`);
  watchPassword();
  sheetForm(async f => {
    samePassword(f);
    await api("PUT", "/api/password", { current: f.current, password: f.password });
    await refreshMe();
    saved("비밀번호를 바꿨습니다.");
  });
}

async function openSessions() {
  const { items } = await api("GET", "/api/sessions");
  screen("로그인된 기기", `<p class="muted">모르는 기기가 있으면 로그아웃하고 비밀번호를 바꿔 주세요.</p>
    <ul class="cards">${items.map(s => `<li><div><b>${esc(s.device)}</b><span class="muted">${s.current ? "지금 쓰는 기기" : `마지막 사용 ${esc(s.lastUsed)}`}</span></div>
      ${s.current ? "" : `<button type="button" data-end="${s.id}">로그아웃</button>`}</li>`).join("")}</ul>
    ${items.length > 1 ? `<button type="button" class="wide" id="endOthers">다른 기기 모두 로그아웃</button>` : ""}`);
  const end = body => guard(async () => { await api("DELETE", "/api/sessions", body); await openSessions(); toast("로그아웃했습니다."); });
  for (const b of sheet().querySelectorAll("[data-end]")) b.onclick = end({ id: +b.dataset.end });
  if ($("#endOthers")) $("#endOthers").onclick = end({ others: true });
}

const tel = phone => `tel:${phone.replace(/\D/g, "")}`;
async function openContacts() {
  const { items } = await api("GET", "/api/contacts");
  screen("비상 연락처", `<p class="muted">‘보호’ 화면에서 바로 전화할 수 있습니다. 5명까지 등록할 수 있습니다.</p>
    <ul class="cards">${items.map(c => `<li><div><b>${esc(c.name)}</b><span class="muted">${esc(c.phone)}</span></div>
      <button type="button" data-del="${c.id}" aria-label="${esc(c.name)} 삭제">삭제</button></li>`).join("")}</ul>
    ${items.length < 5 ? `<h2>연락처 추가</h2><form>${field("name", "이름", { attrs: 'maxlength="20" placeholder="예: 엄마"' })}
      ${field("phone", "전화번호", { type: "tel", attrs: 'maxlength="13" placeholder="010-0000-0000"' })}${submit("추가")}</form>` : ""}`);
  bindList("/api/contacts", openContacts);
}
async function openPlaces() {
  const { items } = await api("GET", "/api/places");
  screen("자주 가는 곳", `<p class="muted">‘안심 경로’에서 도착지로 바로 고를 수 있습니다. 나만 볼 수 있습니다.</p>
    <ul class="cards">${items.map(p => `<li><b>${esc(p.name)}</b><button type="button" data-del="${p.id}" aria-label="${esc(p.name)} 삭제">삭제</button></li>`).join("")
      || `<li class="muted">아직 없습니다. ‘안심 경로’에서 도착지를 누른 뒤 저장할 수 있습니다.</li>`}</ul>`);
  bindList("/api/places", openPlaces);
}
function bindList(path, reopen) {
  for (const b of sheet().querySelectorAll("[data-del]")) {
    b.onclick = guard(async () => { await api("DELETE", path, { id: +b.dataset.del }); await reopen(); if (["family", "route"].includes(state.tab)) openTab(state.tab); });
  }
  if ($("form", sheet())) sheetForm(async f => { await api("POST", path, f); await reopen(); if (state.tab === "family") openTab("family"); });
}
function openSavePlace([lat, lng]) {
  screen("도착지 저장", `<h1>이 장소를 뭐라고 부를까요?</h1><form>${field("name", "이름", { attrs: 'maxlength="20" placeholder="예: 집, 학교, 회사"' })}
    ${submit("저장")}</form>`);
  sheetForm(async f => {
    await api("POST", "/api/places", { ...f, lat, lng });
    closeSheet();
    await showPlaces();
    toast("자주 가는 곳에 저장했습니다.");
  });
}

function openWithdraw() {
  screen("회원 탈퇴", `<h1>정말 탈퇴하시겠어요?</h1>
    <ul class="dots"><li>회원 정보, 비상 연락처, 자주 가는 곳, 위치 기록이 바로 삭제되고 되돌릴 수 없습니다.</li>
      <li>보호자 또는 자녀와의 연결이 끊어집니다.</li><li>내가 쓴 제보는 작성자를 알 수 없는 상태로 남습니다.</li></ul>
    <form><label class="check"><input type="checkbox" name="deleteReports">내가 쓴 제보도 모두 삭제</label>
      ${field("password", "비밀번호", { type: "password", attrs: 'autocomplete="current-password"' })}
      <label class="check"><input type="checkbox" name="sure" required data-need="안내를 확인했다고 표시해 주세요.">안내를 확인했습니다</label>
      ${submit("탈퇴하기", "danger")}</form>`);
  sheetForm(async f => {
    await api("DELETE", "/api/me", { password: f.password, deleteReports: f.deleteReports === "on" });
    signedOut("탈퇴했습니다. 이용해 주셔서 감사합니다.");
  });
}

// ---------- 만 14세 미만 자녀 계정 ----------
function openAddChild() {
  screen("자녀 계정 만들기", `<h1>만 14세 미만 자녀의 계정을 만듭니다</h1>
    <p class="muted">만들면 바로 내가 보호자로 연결됩니다. 안내 메일은 내 이메일로 옵니다.</p>
    <form>${field("name", "자녀 이름", { attrs: 'maxlength="20" autocomplete="off"' })}${field("birth", "자녀 생년월일", { ...BIRTH_FIELD, hint: "8자리 숫자. 예: 20160131", attrs: 'inputmode="numeric" maxlength="10" autocomplete="off"' })}
      ${field("id", "자녀 아이디", { ...ID_FIELD, attrs: 'maxlength="20" autocapitalize="none" autocomplete="off" spellcheck="false"' })}${newPassword("자녀 비밀번호")}
      <label class="check"><input type="checkbox" name="consent" required data-need="법정대리인으로서 동의해 주세요."><span>법정대리인으로서 아래 약관과 자녀의 위치정보 제공에 동의합니다</span></label>
      <div class="links">${TERMS.map(([id, name]) => `<button type="button" data-doc="${id}">${name}</button>`).join("")}</div>
      ${submit("계정 만들기")}</form>`);
  watchId();
  watchPassword();
  sheetForm(async f => {
    samePassword(f);
    await api("POST", "/api/children", { ...f, birth: birthDate(f.birth), consent: f.consent === "on" });
    saved(`${f.name}님의 계정을 만들었습니다.`);
  });
}
function openDeleteChild(child) {
  screen("자녀 계정 삭제", `<h1>${esc(child.name)}님의 계정을 삭제할까요?</h1>
    <p class="muted">자녀가 쓴 제보와 위치 기록까지 모두 삭제되고 되돌릴 수 없습니다.</p>
    <form>${field("password", "내 비밀번호", { type: "password", attrs: 'autocomplete="current-password"' })}${submit("계정 삭제", "danger")}</form>`);
  sheetForm(async f => {
    await api("DELETE", "/api/children", { id: child.id, password: f.password });
    saved("자녀 계정을 삭제했습니다.");
  });
}
