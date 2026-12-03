"use strict";

const $ = selector => document.querySelector(selector);
const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const glyphs = {
  arrow:"M4 12h15m-6-6 6 6-6 6", back:"M20 12H5m6-6-6 6 6 6", book:"M3 5c4-1 6 0 9 2 3-2 5-3 9-2v14c-4-1-6 0-9 2-3-2-5-3-9-2zm9 2v14",
  tv:"M3 5h18v13H3zm5 16h8m-4-3v3", plug:"M8 3v5m8-5v5M6 8h12v3a6 6 0 0 1-12 0zm6 9v4",
  refresh:"M20 6v5h-5m5 0a8 8 0 1 0-1.6 6", link:"m10 14 4-4M7 16l-1 1a3 3 0 0 1-4-4l4-4a3 3 0 0 1 4 0m4 6a3 3 0 0 0 4 0l4-4a3 3 0 0 0-4-4l-1 1",
  search:"M16 16l5 5m-3-11a7 7 0 1 1-14 0 7 7 0 0 1 14 0", check:"m4 12 5 5 11-11", close:"m6 6 12 12M18 6 6 18",
  download:"M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4", plus:"M12 5v14M5 12h14", layers:"m3 8 9-5 9 5-9 5zm0 5 9 5 9-5m-18 5 9 5 9-5",
  mic:"M9 10V6a3 3 0 0 1 6 0v4a3 3 0 0 1-6 0zm-4 0a7 7 0 0 0 14 0m-7 7v4m-3 0h6",
  phone:"M7 3h10v18H7zm4 15h2", speed:"m13 2-9 12h7l-1 8 10-13h-8z", menu:"M3 6h18M3 12h18M3 18h18",
  note:"M4 4h16v16H4zm4 5h8m-8 5h5", wifi:"M2 8a16 16 0 0 1 20 0M5 12a11 11 0 0 1 14 0m-11 4a6 6 0 0 1 8 0m-4 4h.01",
  info:"M12 8h.01M12 11v6m9-5a9 9 0 1 1-18 0 9 9 0 0 1 18 0",
};
function icon(name) {
  return `<svg class="icon" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="${glyphs[name] || glyphs.tv}"/></svg>`;
}
document.querySelectorAll("[data-icon]").forEach(node => { node.innerHTML = icon(node.dataset.icon); });
function cached(key, value) {
  try {
    if (value === undefined) return sessionStorage.getItem(key);
    if (value === null) sessionStorage.removeItem(key); else sessionStorage.setItem(key, value);
  } catch { /* The current session also works without storage. */ }
}
const desktop=["localhost","127.0.0.1","[::1]"].includes(location.hostname);
const fragment=new URLSearchParams(location.hash.slice(1));
const ticket=desktop?"":fragment.get("pair");
let token=(desktop?fragment.get("token"):"")||cached("iptv-token")||"";
if (token) cached("iptv-token", token);
if(fragment.has("token")||fragment.has("pair"))history.replaceState(null,"",location.pathname+location.search);
$("#phone-open").hidden=!desktop;
const state = {
  step:0, reached:0, devices:[], device:null, catalog:null, launcher:"", launcherInfo:null, launcherError:"", apps:new Set(),
  options:{cleanup:true, animations:true, voice:true, phone:true}, operatorTools:false, scanError:"", catalogError:"",
  scanned:false, scanning:false, connecting:false, mode:"edit", error:"", job:null, messages:[], result:null, pollError:"",setupPrompt:""
};
const steps = ["Подключение","Оптимизация","Лаунчер","Приложения"];
const titles = ["Подключение приставки","Настройка системы","Домашний экран","Установка приложений"];
const intros = [
  "Подключите DV8235 или DV9135 к компьютеру по USB или через одну локальную сеть.",
  "Выберите, какие службы отключить и как быстро будут сменяться экраны.",
  "Выберите лаунчер, который мастер назначит домашним экраном Android.",
  "Отметьте приложения для установки на приставку. Завершите настройку кнопкой «Применить»."
];
const options = [
  ["cleanup","layers","Очистка системы","Отключить KION и дополнительные компоненты, в том числе Google Cast и YouTube Music, если они установлены."],
  ["animations","speed","Быстрые анимации","Сократить длительность системных переходов до 0,25×."],
  ["voice","mic","Отключить голосовой поиск","Кнопка голосового поиска Google перестанет вызывать помощника."],
  ["phone","phone","Отключить пульт с телефона","Отключить удалённое управление из приложения Google TV."]
];
const operatorOption=["operatorTools","tv","Отключить службы МТС","Отключит операторский ТВ-вход и OEMClient, через который включают отладку. Для обычной очистки можно оставить включёнными."];
const projectivy={package:"com.spocky.projengmenu",name:"Projectivy Launcher",installedOnly:true};
const kionPackage="ru.mts.mtstv";
function isDV8235() {return state.device?.model==="DV8235";}
function modelOptions() {return isDV8235()?[...options,operatorOption]:options;}
const appDescriptions = {
  "com.alphainventor.filemanager":"Файлы и накопители", "ru.vk.store.tv":"Магазин приложений", "ru.kinopoisk.tv":"Фильмы и сериалы",
  "su.happ.proxyutility":"Сетевой клиент", "free.zona":"Видеокаталог", "ru.geckolab.aniblast":"Аниме", "com.vk.tv":"Видео", "tv.okko.androidtv":"Фильмы и сериалы"
};
let scanId = 0, launcherRequest=0, jobTimer, galleryLauncher=null, galleryIndex=0;
let checkingJob=false, workspaceReady=false, phoneTimer, phoneBusy=false;
async function api(url, data, asBlob=false) {
  const pairing=url==="/api/phone/pair", requestToken=token;
  const headers = pairing?{}:{"X-Toolkit-Token":requestToken};
  if (data !== undefined) headers["Content-Type"]="application/json";
  let res;
  try{res=await fetch(url,{method:data === undefined?"GET":"POST",headers,body:data === undefined?undefined:JSON.stringify(data),cache:"no-store"});}
  catch{throw new Error(desktop?"Нет связи с приложением на компьютере.":"Не удалось связаться с ПК. Проверьте Wi-Fi и откройте новый адрес из окна «Открыть на телефоне».");}
  if(asBlob&&res.ok)return res.blob();
  const json = await res.json().catch(() => ({}));
  if (!res.ok) {
    let message=json.error || `Ошибка запроса (${res.status}).`;
    if(!pairing && (res.status===403 || res.status===401)){
      message=desktop?"Откройте iptv-toolkit.exe ещё раз для доступа к этой сессии.":"Доступ с телефона завершён. Откройте на ПК новый код подключения.";
      if(!desktop && token && token===requestToken){
        token="";cached("iptv-token",null);workspaceReady=false;clearTimeout(jobTimer);showPairing(message);
      }
    }
    const error=new Error(message);error.status=res.status;throw error;
  }
  return json;
}
function notice(text) { $("#announce").textContent=text; }
function button(action,label,kind="secondary",glyph="") {
  return `<button type="button" class="${kind}" data-action="${action}">${esc(label)}${glyph?icon(glyph):""}</button>`;
}
function launcherChoices() {
  const bundled=state.catalog?.launchers||[];
  return state.launcherInfo?.installed.includes(projectivy.package)?[projectivy,...bundled]:bundled;
}
function selectedLauncher() { return launcherChoices().find(x=>x.package===state.launcher); }
function launcherName(pkg) {
  if(pkg===kionPackage)return "KION / МТС ТВ";
  if(pkg===projectivy.package)return projectivy.name;
  return state.catalog?.launchers.find(x=>x.package===pkg)?.name || pkg;
}
function willRemove() {
  const old=state.launcherInfo;
  return old?.removable && old.current && state.launcher && old.current!==state.launcher ? launcherName(old.current) : "";
}
function preselectHome() {
  const info=state.launcherInfo;
  if(state.launcher || !info || !state.catalog)return;
  const choices=launcherChoices();
  if(choices.some(x=>x.package===info.current))state.launcher=info.current;
  else if(isDV8235() && info.current===kionPackage){
    const installed=choices.filter(x=>info.installed.includes(x.package));
    if(installed.length===1 && installed[0].installedOnly)state.launcher=projectivy.package;
  }
}
async function readLauncherInfo(device) {
  const info=await api("/api/launcher-state",{device:device.id,serial:device.serial});
  if(typeof info.current!=="string"||typeof info.removable!=="boolean"||!Array.isArray(info.installed))throw new Error("Приставка вернула неполные сведения о домашнем экране.");
  return info;
}
async function loadLauncherInfo() {
  const request=++launcherRequest;
  const device=state.device;
  state.launcherInfo=null;state.launcherError="";
  if(state.step===2)render();
  if(!device)return;
  try {
    const info=await readLauncherInfo(device);
    if(request!==launcherRequest)return;
    state.launcherInfo=info;preselectHome();
  } catch(e) {if(request!==launcherRequest)return;state.launcherError=e.message;}
  if(state.mode==="edit" && state.step===2)render();
}
function selectTarget(item) {
  if(item?.id===state.device?.id && item?.serial===state.device?.serial && item?.model===state.device?.model)return;
  state.device=item;state.launcher="";state.operatorTools=false;state.reached=0;loadLauncherInfo();renderNav();
}
function canNext() { return state.step===0?Boolean(state.device):state.step>=2?Boolean(state.launcherInfo&&selectedLauncher()):true; }
function topStatus() {
  const count=state.devices.filter(x=>x.state==="device" && x.compatible).length;
  const running=state.mode==="running";
  $(".device-status").classList.toggle("online",running||count>0);
  $("#top-status").textContent=running?"Настройка · выполняется":count>0?"ADB подключён":state.scanned?"ADB · ожидание":"ADB · поиск";
}
function renderNav() {
  $("#step-list").innerHTML=steps.map((s,i)=>{
    const active=state.mode==="edit" && state.step===i, complete=state.mode==="done" || i<state.step;
    return `<li class="${active?"active":complete?"completed":""}"><button type="button" data-step="${i}" ${active?'aria-current="step"':""} ${state.mode!=="edit" || i>(state.device?state.reached:0) || active?"disabled":""}><span class="step-digit">${complete?icon("check"):String(i+1).padStart(2,"0")}</span><span>${s}</span></button></li>`;
  }).join("");
}
function artwork() {
  return `<figure class="equipment"><img src="/media/receiver.webp" alt="" width="620" height="306"><figcaption><span id="equipment-model">${esc(state.device?.model||"DV8235 / DV9135")}</span><span>Android TV</span></figcaption></figure>`;
}
function summary() {
  const done=state.mode==="done"&&state.result;
  const launcher=done?state.result.launcher:selectedLauncher()?.name;
  const removed=done?state.result.removedLauncher:willRemove();
  const actions=modelOptions().filter(([key])=>key==="operatorTools"?state.operatorTools:state.options[key]).map(([key,,label])=>key==="animations"?"Анимации 0,25×":label);
  return `<dl class="summary"><div><dt>Приставка</dt><dd>${esc(state.device?.model||"—")}<small>${esc(state.device?.id)}</small>${state.device?.serial!==state.device?.id?`<small>S/N ${esc(state.device?.serial)}</small>`:""}</dd></div><div><dt>Лаунчер</dt><dd>${esc(launcher||"—")}${!done&&selectedLauncher()?.installedOnly?`<small class="summary-note">С приставки · без установки APK</small>`:""}</dd></div>
    ${removed?`<div><dt>${done?"Удалённый лаунчер":"Будет удалён"}</dt><dd>${esc(removed)}</dd></div>`:""}
    ${done?`<div><dt>Проверено отключённых пакетов</dt><dd>${esc(state.result.disabled)}</dd></div>${Number.isInteger(state.result.newlyDisabled)?`<div><dt>Из них отключено впервые за этот запуск</dt><dd>${state.result.newlyDisabled}</dd></div>`:""}`:`<div><dt>Оптимизация</dt><dd>${actions.map(esc).join("<br>")||"Пропустить"}</dd></div>`}
    <div><dt>${done?"Проверено приложений":"Приложения"}</dt><dd>${done?esc(state.result.apps):`${state.apps.size} из ${state.catalog?.apps.length??0}`}</dd></div></dl>`;
}
function hero() {
  return `<div class="lead"><div class="lead-copy"><h1 id="page-title" tabindex="-1">${titles[state.step]}</h1><p>${intros[state.step]}</p></div>${state.step===3?summary():artwork()}</div>`;
}
function deviceTitle(item) {
  return item.model?.replaceAll("_"," ") || (item.state==="device"?"Устройство Android":"ADB-устройство");
}
function deviceList() {
  if (state.scanError) return `<div class="empty-state"><span class="empty-icon">${icon("info")}</span><strong>Поиск недоступен</strong><p>${esc(state.scanError)}</p></div>`;
  if (!state.devices.length) return `<div class="empty-state"><span class="empty-icon">${icon("search")}</span><strong>${state.scanned?"Приставки пока не найдены":"Ищем приставки…"}</strong><p>${state.scanned?'Включите отладку и подтвердите подключение на телеэкране.':'Проверяем USB и устройства в локальной сети.'}</p>${state.scanned?button("guide","Как включить отладку","text-action"):""}</div>`;
  return state.devices.map((item,i)=>{
    const ready=item.state==="device" && item.compatible && Boolean(item.serial);
    const found=item.state==="discovered", picked=ready && state.device?.id===item.id && state.device.serial===item.serial;
    const network=item.id.includes(":") || found;
    const status=ready?"Готова к настройке":found?"Обнаружена в сети":item.state==="unauthorized"?"Подтвердите доступ на ТВ":item.state==="offline"?"Нет связи":"Поддерживаются DV8235 и DV9135";
    return `<button type="button" class="device-row ${picked?"selected":""}" data-device="${i}" ${ready?`aria-pressed="${picked}"`:""} ${ready||found?"":"disabled"}>
      <span class="device-icon">${icon("tv")}</span><span class="device-text"><strong>${esc(deviceTitle(item))}</strong><span class="device-address">${network?"Сеть":"USB"} · ${esc(item.id)}</span><small>${esc(status)}</small></span>
      <span class="${found?"connection-arrow":"radio-dot"}" aria-hidden="true">${found?icon("link"):picked?'<b></b>':""}</span></button>`;
  }).join("");
}
function connection() {
  return `<div class="panel-heading"><h2>Выберите устройство</h2><button type="button" data-action="scan" class="icon-button" title="Найти снова" aria-label="Найти снова">${icon("refresh")}</button></div>
    <div id="devices-list" class="devices-list" aria-label="Обнаруженные устройства">${deviceList()}</div>
    <details class="manual"><summary>${icon("link")}Подключить по IP<span class="expand">${icon("plus")}</span></summary>
    <form id="ip-form"><label for="ip-address">IP-адрес приставки</label><div class="form-line"><input id="ip-address" name="address" type="text" placeholder="192.168.1.25:5555" required autocomplete="off" spellcheck="false"><button type="submit" class="secondary">Подключить</button></div></form></details>
    <p id="connect-status" role="status" class="inline-status"></p>`;
}
function optimizations() {
  return `<div class="panel-heading"><h2>Параметры оптимизации</h2></div><p class="option-hint">Профиль ${esc(state.device?.model)}. Мастер применит только отмеченные параметры.</p><div class="options">${modelOptions().map(([key,glyph,label,help])=>
    `<label class="opt-row"><span class="opt-symbol">${icon(glyph)}</span><span class="opt-text"><strong>${label}</strong><small>${help}</small></span><input type="checkbox" class="switch-input" name="opt" value="${key}" ${(key==="operatorTools"?state.operatorTools:state.options[key])?"checked":""}><span class="switch" aria-hidden="true"></span></label>`
  ).join("")}</div>`;
}
function launchers() {
  if (!state.catalog) return catalogFailure();
  const info=state.launcherInfo;
  if(!info)return `<div class="panel-heading"><h2>Домашний экран приставки</h2></div><div class="empty-state" role="status"><strong>${state.launcherError?"Не удалось прочитать настройки":"Проверяем лаунчеры…"}</strong><p>${esc(state.launcherError||"Запрашиваем текущий домашний экран и список установленных пакетов.")}</p>${state.launcherError?button("launcher-info","Повторить"):""}</div>`;
  const current=info.current?`Android назначил <b>${esc(launcherName(info.current))}</b> домашним экраном.`:"На приставке не определён текущий домашний экран.";
  return `<div class="panel-heading"><h2>Выберите лаунчер</h2></div><p class="option-hint">${current}</p><fieldset class="launcher-grid"><legend class="sr-only">Домашний экран</legend>${launcherChoices().map((x,i)=>{
    const chosen=state.launcher===x.package;
    if(x.installedOnly){
      return `<div class="launcher-card installed-launcher"><label class="launcher-choice"><input type="radio" name="launcher" value="${esc(x.package)}" ${chosen?"checked":""}><span class="launcher-mark mark-0" aria-hidden="true">P</span><span class="launcher-meta"><strong>${esc(x.name)}</strong><small>Установлен на приставке · без установки APK</small></span><span class="radio-dot" aria-hidden="true"><b></b></span></label></div>`;
    }
    const monogram=/simple/i.test(x.name)?"S":/cute/i.test(x.name)?"C":/lite/i.test(x.name)?"L":"tv";
    const images=galleryImages(x);
    const preview=images.length?`<button type="button" class="launcher-photo" data-gallery="${i}" aria-label="Посмотреть фотографии ${esc(x.name)}"><img src="${esc(images[0])}" alt="" loading="lazy"><span>${icon("search")}<b>${images.length}</b></span></button>`:"";
    const status=x.package===info.current?"Текущий":info.installed.includes(x.package)?"Установлен":"";
    return `<div class="launcher-card ${images.length?"has-photo":""}">${preview}<label class="launcher-choice"><input type="radio" name="launcher" value="${esc(x.package)}" ${chosen?"checked":""}>${images.length?"":`<span class="launcher-mark mark-${i%4}" aria-hidden="true">${monogram}</span>`}<span class="launcher-meta"><strong>${esc(x.name)}</strong><small>Версия ${esc(x.version)}${status?` · ${status}`:""}</small></span><span class="radio-dot" aria-hidden="true"><b></b></span></label></div>`;
  }).join("")}</fieldset><p class="panel-note" id="launcher-effect" aria-live="polite">${launcherEffect()}</p>`;
}
function launcherEffect() {
  const old=willRemove();
  if(old)return `${icon("info")}<span>После проверки нового домашнего экрана мастер удалит лаунчер <b>${esc(old)}</b> из профиля владельца.</span>`;
  return `${icon("info")}Если KION мешает назначить выбранный лаунчер, мастер отключит KION при переключении домашнего экрана.`;
}
function apps() {
  if (!state.catalog) return catalogFailure();
  return `<div class="panel-heading"><h2>Выберите приложения</h2><button class="text-action" type="button" data-action="toggle-apps">${state.apps.size===state.catalog.apps.length?"Снять выбор":"Выбрать все"}</button></div>
    <div class="app-list">${state.catalog.apps.map(x=>{
      const store=x.source==="store";
      const description=store?"Через RuStore TV · если магазина нет, мастер установит его. В карточке на телевизоре нажмите «Установить».":appDescriptions[x.package]||"";
      return `<label class="app-row"><input type="checkbox" name="app" value="${esc(x.package)}" ${state.apps.has(x.package)?"checked":""}><span class="box-check">${icon("check")}</span>${x.icon?.startsWith("/media/apps/")?`<img class="app-icon" src="${esc(x.icon)}" alt="" width="32" height="32">`:""}<span class="app-info"><strong>${esc(x.name)}${store?` <span class="store-source">Из магазина на ТВ</span>`:""}</strong><small>${esc(description)}</small></span>${store?"":`<span class="app-version">${esc(x.version)}</span>`}</label>`;
    }).join("")}</div>`;
}
function defaultApps() {
  return new Set((state.catalog?.apps||[]).filter(app=>app.source!=="store").map(app=>app.package));
}
function catalogFailure() {
  return `<div class="empty-state"><strong>Каталог недоступен</strong><p>${esc(state.catalogError || "Загружаем файлы комплекта…")}</p>${button("catalog","Загрузить каталог")}</div>`;
}
function controls() {
  return `<div class="panel-actions">${state.step>0?button("back","Назад","back-button","back"):`<span class="step-counter">Шаг 1 из 4</span>`}
    <button class="primary" data-action="${state.step===3?"apply":"next"}" type="button" ${canNext() && (state.step!==3||state.catalog)?"":"disabled"}>${state.step===3?"Применить":"Продолжить"}${icon("arrow")}</button></div>`;
}
function logPanel() {
  const last=state.messages.at(-1), done=state.mode==="done", failed=state.mode==="error";
  return `<div class="lead final-lead ${done?"is-complete":""}"><div class="finish-art" aria-hidden="true"><span class="finish-orbit"></span><span class="finish-sign">${icon(done?"check":failed?"info":"layers")}</span></div>
    <div class="lead-copy"><h1 id="page-title" tabindex="-1">${done?"Приставка готова":failed?"Настройка прервана":"Идёт настройка"}</h1>
    <p>${done?"Выбранные настройки применены. Домашний экран готов к работе.":failed?"Откройте журнал, чтобы увидеть, на каком действии остановился мастер.":"Оставьте приставку подключённой до конца установки."}</p></div></div>
    <div class="work final-work"><div class="panel-heading"><h2>${done?"Результат настройки":"Ход настройки"}</h2></div>
    ${state.mode==="running" && state.setupPrompt?`<section class="setup-prompt" role="status"><h3>${/okko|окко/i.test(state.setupPrompt)?"Подтвердите установку на телевизоре":"Завершите настройку на телевизоре"}</h3><p>${esc(state.setupPrompt)}</p><p>Мастер продолжит автоматически.</p></section>`:""}
    ${state.mode==="running"&&state.setupPrompt&&last===state.setupPrompt?"":`<div class="job-status">${icon(done?"check":failed?"info":"plug")}<strong>${esc(failed?state.error:done?"Настройка завершена":last||"Подготавливаем установку…")}</strong></div>`}
    ${state.pollError?`<p class="error-line" role="alert">${esc(state.pollError)}</p>`:""}
    ${done?summary():""}
    <details id="job-log" class="manual log"><summary>${icon("note")}Журнал операций<span class="expand">${icon("plus")}</span></summary><ol>${state.messages.map(m=>`<li>${esc(m)}</li>`).join("")}</ol></details>
    <div class="panel-actions">${done?button("restart","Настроить другую приставку","secondary","arrow"):failed?button("edit","Вернуться к выбору","secondary","back"):''}</div></div>`;
}
function render(focus=false) {
  renderNav();
  const logOpen=$("#job-log")?.open, logFocused=document.activeElement===$("#job-log summary");
  $("#workspace").innerHTML=state.mode==="edit"?`${hero()}<div class="work">${[connection,optimizations,launchers,apps][state.step]()}<p class="error-line" role="alert">${esc(state.error)}</p>${controls()}</div>`:logPanel();
  if (logOpen && $("#job-log")) $("#job-log").open=true;
  if (logFocused && !focus) $("#job-log summary")?.focus({preventScroll:true});
  if (focus) {$("#page-title")?.focus({preventScroll:true});window.scrollTo({top:0,behavior:"instant"});}
  topStatus();
}
function goto(step) { state.error="";state.step=step;state.reached=Math.max(step,state.reached);render(true);if(step===0)scan(); }
function phoneBusyState(busy) {
  phoneBusy=busy;
  for(const id of ["#phone-refresh","#phone-stop","#phone-address"])$(id).disabled=busy;
}
function clearPhoneCode() {
  clearTimeout(phoneTimer);$("#phone-details").hidden=true;$("#phone-qr").replaceChildren();
  $("#phone-code").textContent="";$("#phone-url").textContent="";$("#phone-expiry").textContent="";
}
async function startPhone(address) {
  if(!desktop || phoneBusy)return;
  clearPhoneCode();phoneBusyState(true);
  $("#phone-status").textContent="Открываем доступ в локальной сети…";
  try{
    const data=await api("/api/phone/start",address?{address}:{});
    const url=new URL(data.url);
    if(url.protocol!=="http:" || !/^\d{8}$/.test(data.code) || !data.qr?.startsWith("data:image/png;base64,") || !(data.expiresIn>0))throw new Error("Не удалось получить код для подключения.");
    const addresses=Array.isArray(data.addresses)?data.addresses:[];
    $("#phone-network").hidden=addresses.length<2;
    $("#phone-address").replaceChildren(...addresses.map(value=>new Option(value,value,false,value===(data.address||url.hostname))));
    const qr=new Image();qr.alt="QR-код для подключения к мастеру";qr.src=data.qr;
    $("#phone-qr").replaceChildren(qr);$("#phone-url").textContent=url.origin+"/";
    $("#phone-code").textContent=String(data.code).replace(/(\d{4})(\d{4})/,"$1 $2");
    const expires=new Date(Date.now()+data.expiresIn*1000);
    $("#phone-expiry").textContent="Действует до "+expires.toLocaleTimeString("ru-RU",{hour:"2-digit",minute:"2-digit"});
    $("#phone-details").hidden=false;$("#phone-status").textContent="";
    $("#phone-refresh span:last-child").textContent="Обновить код";
    phoneTimer=setTimeout(()=>{clearPhoneCode();$("#phone-status").textContent="Срок действия кода истёк. Обновите код для нового подключения.";},data.expiresIn*1000);
  }catch(e){
    $("#phone-status").textContent=e.message+" Проверьте подключение ПК к локальной сети и повторите попытку.";
    $("#phone-refresh span:last-child").textContent="Повторить";
  }finally{phoneBusyState(false);}
}
async function stopPhone() {
  if(!desktop || phoneBusy)return;
  phoneBusyState(true);
  try{
    await api("/api/phone/stop",{});clearPhoneCode();$("#phone-network").hidden=true;
    $("#phone-status").textContent="Доступ с телефона отключён.";
    $("#phone-refresh span:last-child").textContent="Включить доступ";
    phoneBusyState(false);$("#phone-stop").disabled=true;
  }catch(e){$("#phone-status").textContent=e.message;phoneBusyState(false);}
}
function showPairing(message="") {
  for(const dialog of document.querySelectorAll("dialog[open]"))dialog.close();
  $("#main").hidden=true;$("#pairing").hidden=false;
  $("#guide-open").hidden=true;$(".device-status").hidden=true;
  $("#pair-status").textContent=message;
}
async function pairPhone(payload) {
  const field=$("#pair-code"), submit=$("#pair-form button");
  if(desktop || submit.disabled)return;
  field.disabled=submit.disabled=true;
  $("#pair-status").textContent="Подключаемся к компьютеру…";
  try{
    const data=await api("/api/phone/pair",payload);
    if(typeof data.token!=="string"||!data.token)throw new Error("Компьютер не подтвердил подключение.");
    token=data.token;cached("iptv-token",token);
    field.value="";await openWorkspace();
  }catch(e){showPairing(e.message+" Получите актуальный код на компьютере.");}
  finally{field.disabled=submit.disabled=false;if(!$("#pairing").hidden)field.focus();}
}
function updateDiscovery() {
  topStatus();
  const list=$("#devices-list"); if(!list) return;
  const model=$("#equipment-model");if(model)model.textContent=state.device?.model||"DV8235 / DV9135";
  const html=deviceList();
  if(list.dataset.markup!==html){
    const active=list.contains(document.activeElement)?document.activeElement?.dataset.device:undefined;
    list.innerHTML=html;list.dataset.markup=html;
    if(active!==undefined)list.querySelector(`[data-device="${Number(active)}"]`)?.focus({preventScroll:true});
  }
  const next=$('[data-action="next"]');if(next)next.disabled=!canNext();
}
async function scan() {
  if (state.scanning || state.mode!=="edit" || state.step!==0) return;
  state.scanning=true;const scanVersion=++scanId;
  const scanButton=$('[data-action="scan"]');if(scanButton)scanButton.classList.add("busy-icon");
  try {
    const data=await api("/api/devices");
    if(scanVersion!==scanId || state.step!==0 || state.mode!=="edit")return;
    state.devices=Array.isArray(data.devices)?data.devices:[];state.scanError="";
    if (state.device && !state.devices.some(x=>x.id===state.device.id && x.serial===state.device.serial && x.model===state.device.model && x.compatible && x.state==="device")){selectTarget(null);notice("Подключение потеряно. Выберите приставку снова.");}
  } catch (e) {if(state.step===0 && state.mode==="edit"){state.devices=[];selectTarget(null);state.scanError=e.message;}}
  finally {state.scanning=false;state.scanned=true;scanButton?.classList.remove("busy-icon");updateDiscovery();}
}
async function connect(address) {
  if(state.connecting)return;
  state.connecting=true;const status=$("#connect-status");
  if(status)status.textContent="Подключаемся…";
  try {
    const data=await api("/api/connect",{address:address.trim()});
    if(status)status.textContent=data.message || "Проверьте запрос отладки на телевизоре.";
    await scan();
  } catch(e) {if(status)status.textContent=e.message;}
  finally {state.connecting=false;}
}
async function loadCatalog() {
  try {
    const data=await api("/api/catalog");
    if(!Array.isArray(data.launchers)||!data.launchers.length||!Array.isArray(data.apps))throw new Error("Проверьте файлы каталога в папке комплекта.");
    const firstLoad=!state.catalog && !state.job;
    state.catalog=data;state.catalogError="";if(firstLoad)state.apps=defaultApps();preselectHome();
  } catch(e){state.catalogError=e.message;}
  if(state.step>0||state.mode!=="edit")render();
}
function getPlan() {
  return {device:state.device.id,model:state.device.model,serial:state.device.serial,launcher:state.launcher,previousLauncher:state.launcherInfo.current,previousRemovable:state.launcherInfo.removable,apps:[...state.apps],...state.options,...(isDV8235()?{operatorTools:state.operatorTools}:{})};
}
async function apply() {
  if(state.mode!=="edit")return;
  if(!state.device){state.reached=0;goto(0);state.error="Выберите приставку для настройки.";render(true);return;}
  if(!selectedLauncher()||!state.catalog||!state.launcherInfo){goto(2);return;}
  state.mode="submitting";state.error="";state.messages=[];state.result=null;state.pollError="";state.setupPrompt="";render(true);
  try{
    const reviewed=state.launcherInfo;
    const actual=await readLauncherInfo(state.device);
    state.launcherInfo=actual;
    if(actual.current!==reviewed.current || actual.removable!==reviewed.removable || !selectedLauncher()){
      state.mode="edit";state.step=2;state.reached=2;state.launcher="";preselectHome();
      state.error="Домашний экран приставки изменился. Проверьте выбор лаунчера ещё раз.";render(true);notice(state.error);return;
    }
    const data=await api("/api/apply",getPlan());
    if(!data.id)throw new Error("Сервер не вернул номер операции.");
    state.job=String(data.id);state.mode="running";cached("iptv-job",JSON.stringify({id:state.job,device:state.device,launcher:state.launcher,apps:[...state.apps],options:state.options,operatorTools:state.operatorTools}));
    await pollJob();
  } catch(e){state.mode="error";state.error=e.message;render(true);}
}
async function pollJob() {
  if(!state.job || state.mode!=="running")return;
  clearTimeout(jobTimer);
  try{
    const data=await api("/api/jobs/"+encodeURIComponent(state.job));
    const messages=Array.isArray(data.messages)?data.messages:[];
    const prompt=typeof data.setupPrompt==="string"?data.setupPrompt:"";
    const changed=Boolean(state.pollError)||prompt!==state.setupPrompt||JSON.stringify(messages)!==JSON.stringify(state.messages);
    state.messages=messages;state.pollError="";state.setupPrompt=prompt;
    if(data.status==="done"||data.status==="error"){
      state.mode=data.status;state.result=data.result;state.error=data.error||"Не удалось завершить настройку.";cached("iptv-job",null);
      render(true);notice(data.status==="done"?"Настройка завершена":state.error);return;
    }
    if(changed)render();
  }catch(e){
    if(e.status===404||e.status===403||e.status===401){state.mode="error";state.error=e.message;state.job=null;cached("iptv-job",null);render(true);return;}
    const error=e.message+" Повторяем проверку состояния…";if(error!==state.pollError){state.pollError=error;render();}
  }
  jobTimer=setTimeout(pollJob,1000);
}
function setGuideModel(model) {
  for(const radio of document.querySelectorAll('input[name="guide-model"]'))radio.checked=radio.value===model;
  for(const section of document.querySelectorAll("[data-guide-model]"))section.hidden=section.dataset.guideModel!==model;
}
function showGuide() {
  if(state.device)setGuideModel(state.device.model);
  if(!$("#guide").open)$("#guide").showModal();
}
function galleryImages(launcher) {
  return Array.isArray(launcher?.screenshots)?launcher.screenshots.filter(url=>typeof url==="string"&&url.startsWith("/media/launchers/")):[];
}
function showPhoto(offset=0) {
  const images=galleryImages(galleryLauncher);
  if(!images.length)return;
  galleryIndex=(galleryIndex+offset+images.length)%images.length;
  $("#gallery-title").textContent=galleryLauncher.name;
  $("#gallery-image").src=images[galleryIndex];
  $("#gallery-image").alt=`${galleryLauncher.name}, снимок ${galleryIndex+1}`;
  $("#gallery-count").textContent=`${galleryIndex+1} из ${images.length}`;
  $("#gallery [data-action='gallery-next']").disabled=images.length<2;
  $("#gallery [data-action='gallery-prev']").disabled=images.length<2;
  if(!$("#gallery").open)$("#gallery").showModal();
}
$("#gallery").addEventListener("keydown",event=>{
  if(event.key==="ArrowLeft"||event.key==="ArrowRight"){event.preventDefault();showPhoto(event.key==="ArrowLeft"?-1:1);}
});
$("#guide-open").addEventListener("click",showGuide);
$("#download-oem").addEventListener("click",async event=>{
  if(desktop)return;
  event.preventDefault();
  const link=event.currentTarget,status=$("#download-status");
  if(link.getAttribute("aria-busy")==="true")return;
  link.setAttribute("aria-busy","true");status.textContent="Загружаем APK…";
  try{
    const blob=await api("/files/OEMClient.apk",undefined,true);
    const file=document.createElement("a");file.href=URL.createObjectURL(blob);file.download="OEMClient.apk";
    document.body.append(file);file.click();file.remove();
    setTimeout(()=>URL.revokeObjectURL(file.href),60000);status.textContent="Файл передан браузеру для сохранения.";
  }catch(e){status.textContent=e.message;}
  finally{link.removeAttribute("aria-busy");}
});
$("#phone-open").addEventListener("click",()=>{
  if(!desktop)return;
  $("#phone-dialog").showModal();startPhone();
});
$("#phone-refresh").addEventListener("click",()=>startPhone($("#phone-network").hidden?undefined:$("#phone-address").value));
$("#phone-address").addEventListener("change",()=>startPhone($("#phone-address").value));
$("#phone-stop").addEventListener("click",stopPhone);
$("#pair-form").addEventListener("submit",event=>{
  event.preventDefault();
  const field=$("#pair-code"), code=field.value.replace(/[\s-]/g,"");
  if(!/^\d{8}$/.test(code)){$("#pair-status").textContent="Введите восемь цифр из приложения на компьютере.";field.focus();return;}
  pairPhone({code});
});
$("#guide").addEventListener("click",e=>{if(e.target===$("#guide")){const rect=$("#guide").getBoundingClientRect();if(e.clientX<rect.left||e.clientX>rect.right||e.clientY<rect.top||e.clientY>rect.bottom)$("#guide").close();}});
document.addEventListener("click",e=>{
  const el=e.target.closest("button");if(!el||el.disabled)return;
  if(el.dataset.gallery!==undefined){galleryLauncher=launcherChoices()[Number(el.dataset.gallery)];galleryIndex=0;showPhoto();return;}
  if(el.dataset.step!==undefined)return goto(Number(el.dataset.step));
  if(el.dataset.device!==undefined){
    const item=state.devices[Number(el.dataset.device)];if(!item)return;
    if(item.state==="discovered")return connect(item.id);
    if(item.state==="device" && item.compatible && item.serial){selectTarget(item);updateDiscovery();notice("Выбрана приставка "+deviceTitle(item));}
    return;
  }
  switch(el.dataset.action){
    case "guide":showGuide();break;
    case "guide-done":$("#guide").close();scan();break;
    case "close-guide":$("#guide").close();break;
    case "close-phone":$("#phone-dialog").close();break;
    case "close-gallery":$("#gallery").close();break;
    case "gallery-prev":showPhoto(-1);break;
    case "gallery-next":showPhoto(1);break;
    case "scan":scan();break;
    case "next":if(canNext()&&state.step<3)goto(state.step+1);break;
    case "back":if(state.step>0)goto(state.step-1);break;
    case "catalog":loadCatalog();break;
    case "launcher-info":loadLauncherInfo();break;
    case "toggle-apps":state.apps=state.apps.size===state.catalog.apps.length?new Set():new Set(state.catalog.apps.map(x=>x.package));render();$('[data-action="toggle-apps"]').focus({preventScroll:true});break;
    case "apply":apply();break;
    case "edit":state.mode="edit";state.job=null;state.reached=0;state.launcher="";goto(0);loadLauncherInfo();break;
    case "restart":state.mode="edit";selectTarget(null);state.job=null;state.reached=0;state.apps=defaultApps();goto(0);break;
  }
});
document.addEventListener("change",e=>{
  const el=e.target;
  if(el.name==="guide-model")setGuideModel(el.value);
  if(el.name==="opt"){
    if(el.value==="operatorTools")state.operatorTools=isDV8235()&&el.checked;
    else state.options[el.value]=el.checked;
  }
  if(el.name==="launcher"){state.launcher=el.value;$("#launcher-effect").innerHTML=launcherEffect();const next=$('[data-action="next"]');if(next)next.disabled=!canNext();}
  if(el.name==="app"){
    if(el.checked)state.apps.add(el.value);else state.apps.delete(el.value);
    $(".lead .summary").outerHTML=summary();
    $('[data-action="toggle-apps"]').textContent=state.apps.size===state.catalog.apps.length?"Снять выбор":"Выбрать все";
  }
});
document.addEventListener("submit",e=>{if(e.target.id==="ip-form"){e.preventDefault();connect($("#ip-address").value);}});
function restoreJob(job) {
  if(!job?.id || !job.device?.id || !job.options || !Array.isArray(job.apps))return false;
  cached("iptv-job",JSON.stringify(job));
  Object.assign(state,{job:job.id,device:job.device,launcher:job.launcher,apps:new Set(job.apps),options:job.options,operatorTools:job.device.model==="DV8235"&&job.operatorTools===true,step:3,reached:3,mode:"running",setupPrompt:"",messages:[],pollError:"",result:null});
  render();pollJob();return true;
}
async function findActiveJob() {
  if(checkingJob || !token)return false;
  checkingJob=true;
  try{
    const active=await api("/api/active-job");
    if(!token || !active.id || !active.plan || state.mode==="submitting" || (state.mode==="running" && state.job===active.id))return false;
    const {device,model,serial,launcher,apps,cleanup,animations,voice,phone,operatorTools}=active.plan;
    return restoreJob({id:active.id,device:{id:device,model,serial,compatible:true,state:"device"},launcher,apps,options:{cleanup,animations,voice,phone},operatorTools});
  }catch{return false;}
  finally{checkingJob=false;}
}
async function openWorkspace() {
  $("#pairing").hidden=true;$("#main").hidden=false;$("#guide-open").hidden=false;$(".device-status").hidden=false;
  render();
  if(!await findActiveJob() && (desktop||token)){
    let restored=false;
    try {restored=restoreJob(JSON.parse(cached("iptv-job")||"null"));}catch{cached("iptv-job",null);}
    if(!restored)scan();
  }
  if(desktop||token){workspaceReady=true;loadCatalog();}
}
if(!desktop && (ticket || !token)){
  showPairing();
  if(ticket)pairPhone({ticket});
}else openWorkspace();
setInterval(()=>{
  if(!document.hidden && workspaceReady && state.mode==="edit"){findActiveJob();scan();}
},4500);
