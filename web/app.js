"use strict";

const $ = selector => document.querySelector(selector);
const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const glyphs = {
  chevron:"m6 9 6 6 6-6",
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
const desktopToken=desktop?(new URLSearchParams(location.hash.slice(1)).get("token")||cached("iptv-token")||""):"";
cached("iptv-token",desktopToken||null);
if(location.hash && location.hash!=="#main")history.replaceState(null,"",location.pathname+location.search);
$("#phone-open").hidden=!desktop;
const state = {
  scenario:"initial", player:"just", operation:"",
  step:0, reached:0, devices:[], device:null, catalog:null, launcher:"", launcherInfo:null, launcherError:"", apps:new Set(),
  options:{cleanup:true, animations:true, voice:true, phone:true}, operatorTools:false, scanError:"", catalogError:"",
  scanned:false, scanning:false, connecting:false, mode:"edit", error:"", job:null, messages:[], result:null, pollError:"",setupPrompt:""
};
const steps = ["Подключение","Оптимизация","Лаунчер","Приложения"];
const scenarios = {
  initial:{title:"Начальная установка", route:[0,1,2,3], action:"Применить"},
  launcher:{title:"Смена лаунчера", route:[0,2], action:"Сменить лаунчер"},
  apps:{title:"Установка приложений", route:[0,3], action:"Установить приложения"}
};
const players={just:"Just Player",vimu:"ViMu Media Player"};
function route(){return scenarios[state.scenario].route;}
const titles = ["Подключение приставки","Настройка системы","Домашний экран","Установка приложений"];
const intros = [
  "Подключите DV8235 или DV9135 к компьютеру по USB или через одну локальную сеть.",
  "Выберите, какие службы отключить и как быстро будут сменяться экраны.",
  "Выберите лаунчер, который мастер назначит домашним экраном Android.",
  "Отметьте приложения для установки на выбранную приставку."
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
  "ru.mts.mtstw2":"Кинотеатр KION для Android TV · отдельная копия",
  "com.brouken.player":"Видеоплеер для Android TV",
  "com.alphainventor.filemanager":"Файлы и накопители", "ru.vk.store.tv":"Магазин приложений", "ru.kinopoisk.tv":"Фильмы и сериалы",
  "su.happ.proxyutility":"Сетевой клиент", "free.zona":"Видеокаталог", "ru.geckolab.aniblast":"Аниме", "com.vk.tv":"Видео",
  "tv.okko.androidtv":"Онлайн-кинотеатр", "ru.yourok.torrserve":"Клиент для подключения к серверу TorrServe",
  "top.rootu.lampa":"Каталог фильмов и сериалов для ТВ"
};
let scanId = 0, launcherRequest=0, jobTimer, galleryLauncher=null, galleryIndex=0;
let checkingJob=false, workspaceReady=false, phoneBusy=false;
async function api(url, data, asBlob=false) {
  const headers=desktop?{"X-Toolkit-Token":desktopToken}:{};
  if (data !== undefined) headers["Content-Type"]="application/json";
  let res;
  try{res=await fetch(url,{method:data === undefined?"GET":"POST",headers,body:data === undefined?undefined:JSON.stringify(data),cache:"no-store"});}
  catch{throw new Error(desktop?"Нет связи с приложением на компьютере.":"Не удалось связаться с ПК. Проверьте Wi-Fi и откройте новый адрес из окна «Открыть на телефоне».");}
  if(asBlob&&res.ok)return res.blob();
  const json = await res.json().catch(() => ({}));
  if (!res.ok) {
    let message=json.error || `Ошибка запроса (${res.status}).`;
    if(desktop && (res.status===403 || res.status===401))message="Откройте iptv-toolkit.exe ещё раз для доступа к этой сессии.";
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
  if(!device || state.scenario==="apps")return;
  try {
    const info=await readLauncherInfo(device);
    if(request!==launcherRequest)return;
    state.launcherInfo=info;preselectHome();
  } catch(e) {if(request!==launcherRequest)return;state.launcherError=e.message;}
  if(state.mode==="edit" && state.step===2)render();
}
function selectTarget(item) {
  if(item?.id===state.device?.id && item?.serial===state.device?.serial && item?.model===state.device?.model)return;
  state.device=item;state.launcher="";state.operatorTools=false;state.reached=0;state.launcherInfo=null;++launcherRequest;renderNav();
}
function canNext() {
  if(state.step===0)return Boolean(state.device);
  if(state.step===3 && state.scenario==="apps")return Boolean(state.device && state.apps.size && state.catalog);
  return state.step<2 || Boolean(state.launcherInfo && selectedLauncher() && state.catalog);
}
function topStatus() {
  const count=state.devices.filter(x=>x.state==="device" && x.compatible).length;
  const running=state.mode==="running";
  $(".device-status").classList.toggle("online",running||count>0);
  $("#top-status").textContent=running?"Настройка · выполняется":count>0?"ADB подключён":state.scanned?"ADB · ожидание":"ADB · поиск";
}
function renderNav() {
  $("#step-list").innerHTML=route().map((i,n)=>{
    const active=state.mode==="edit" && state.step===i, complete=state.mode==="done" || i<state.step;
    return `<li class="${active?"active":complete?"completed":""}"><button type="button" data-step="${i}" ${active?'aria-current="step"':""} ${state.mode!=="edit" || i>state.reached || active?"disabled":""}><span class="step-digit">${complete?icon("check"):String(n+1).padStart(2,"0")}</span><span>${steps[i]}</span></button></li>`;
  }).join("");
}
function artwork() {
  return `<figure class="equipment"><img src="/media/receiver.webp" alt="" width="620" height="306"><figcaption><span id="equipment-model">${esc(state.device?.model||"DV8235 / DV9135")}</span><span>Android TV</span></figcaption></figure>`;
}
function summary() {
  const done=state.mode==="done"&&state.result;
  const launcher=done?state.result.launcher:selectedLauncher()?.name;
  const removed=done?state.result.removedLauncher:willRemove();
  const action=state.operation||state.scenario;
  const actions=modelOptions().filter(([key])=>key==="operatorTools"?state.operatorTools:state.options[key]).map(([key,,label])=>key==="animations"?"Анимации 0,25×":label);
  const target=`<div><dt>Приставка</dt><dd>${esc(state.device?.model||"Не выбрана")}<small>${esc(displayAddress(state.device?.id||""))}</small>${state.device?.serial!==state.device?.id?`<small>S/N ${esc(state.device?.serial)}</small>`:""}</dd></div>`;
  const appCount=`<div><dt>${done?"Проверено приложений":"Выбрано приложений"}</dt><dd>${done?esc(state.result.apps):state.apps.size}</dd></div>`;
  if(action==="lampa")return `<dl class="summary">${target}<div><dt>Плеер Lampa</dt><dd>${players[state.player]}</dd></div><div><dt>TorrServer</dt><dd>${esc(state.result?.serverVersion)}</dd></div>${appCount}</dl>`;
  if(action==="apps")return `<dl class="summary">${target}${appCount}</dl>`;
  const home=`<div><dt>Лаунчер</dt><dd>${esc(launcher||"—")}${!done&&selectedLauncher()?.installedOnly?`<small class="summary-note">С приставки · без установки APK</small>`:""}</dd></div>`;
  if(action==="launcher")return `<dl class="summary">${target}${home}${removed?`<div><dt>${done?"Удалённый лаунчер":"Будет удалён"}</dt><dd>${esc(removed)}</dd></div>`:""}</dl>`;
  return `<dl class="summary">${target}${home}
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
function displayAddress(id) { return id.replace(/:5555$/, ""); }
function deviceList() {
  if (state.scanError) return `<div class="empty-state"><span class="empty-icon">${icon("info")}</span><strong>Поиск недоступен</strong><p>${esc(state.scanError)}</p></div>`;
  if (!state.devices.length) return `<div class="empty-state"><span class="empty-icon">${icon("search")}</span><strong>${state.scanned && !state.lanSearching?"Приставки пока не найдены":"Ищем приставки…"}</strong><p>Для поиска по Wi-Fi включите отладку по сети на ТВ. Список обновляется автоматически.</p>${button("guide","Как включить отладку","text-action")}</div>`;
  return state.devices.map(item=>{
    const ready=item.state==="device" && item.compatible && Boolean(item.serial);
    const found=item.state==="discovered" || item.state==="pairing", picked=ready && state.device?.id===item.id && state.device.serial===item.serial;
    const network=item.connection==="network";
    const status=ready?"Готова к настройке":item.state==="pairing"?"Ввести код сопряжения с ТВ":found?"Обнаружена в сети":item.state==="unauthorized"?"Подтвердите доступ на ТВ":item.state==="offline"?"Нет связи":"Поддерживаются DV8235 и DV9135";
    return `<button type="button" class="device-row ${picked?"selected":""}" data-device="${esc(item.id)}" ${ready?`aria-pressed="${picked}"`:""} ${ready||found?"":"disabled"}>
      <span class="device-icon">${icon("tv")}</span><span class="device-text"><strong>${esc(deviceTitle(item))}</strong><span class="device-address">${network?"Сеть":"USB"} · ${esc(network?displayAddress(item.id):item.id)}</span><small>${esc(status)}</small></span>
      <span class="${found?"connection-arrow":"radio-dot"}" aria-hidden="true">${found?icon("link"):picked?'<b></b>':""}</span></button>`;
  }).join("");
}
function connection() {
  return `<fieldset class="scenario-choice"><legend>Что сделать?</legend>${Object.entries(scenarios).map(([key,s])=>`<label><input type="radio" name="scenario" value="${key}" ${state.scenario===key?"checked":""}>${s.title}</label>`).join("")}${state.scenario==="apps"?'<p class="option-hint">Выберите приставку, на которую нужно установить приложения.</p>':""}</fieldset>
    <div class="panel-heading"><h2>Выберите устройство</h2><button type="button" data-action="scan" class="icon-button" title="Найти снова" aria-label="Найти снова">${icon("refresh")}</button></div>
    <div id="devices-list" class="devices-list" aria-label="Обнаруженные устройства">${deviceList()}</div>
    <details class="manual"><summary>${icon("link")}Подключить по IP<span class="expand">${icon("plus")}</span></summary>
    <form id="ip-form"><label for="ip-address">IP-адрес приставки</label><div class="form-line"><input id="ip-address" name="address" type="text" placeholder="192.168.1.25" required autocomplete="off" spellcheck="false" aria-describedby="ip-hint"><button type="submit" class="secondary">Подключить</button></div><small id="ip-hint" class="option-hint">Если порт отличается от стандартного, добавьте его через двоеточие.</small></form></details>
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
  return `<details class="lampa-setup"><summary><img src="/media/apps/top.rootu.lampa.png" width="44" height="44" alt=""><span class="lampa-title"><strong>Настройка Lampa</strong><small>Jackett, TorrServer и выбор плеера</small></span>${icon("chevron")}</summary>
    <div class="lampa-options"><p>Поиск через Jackett на jac.red. Воспроизведение через локальный TorrServer и выбранный плеер.</p>
    <fieldset class="player-choice"><legend>Плеер для Lampa</legend>
    <label><input type="radio" name="player" value="just" ${state.player==="just"?"checked":""}><span><strong>Just Player</strong><small>Бесплатный. Выбор звуковой дорожки, субтитров и автоподстройка частоты кадров.</small></span></label>
    <label><input type="radio" name="player" value="vimu" ${state.player==="vimu"?"checked":""}><span><strong>ViMu Media Player</strong><small>Для медиатеки по SMB и многоканального звука через ресивер. Если плеера нет, мастер откроет Google Play на ТВ. Плеер платный.</small></span></label></fieldset>
    <button class="secondary" type="button" data-action="lampa" ${state.device?"":"disabled"}>Настроить Lampa ${icon("arrow")}</button>
    <p class="option-hint">${state.device?"Для первого запуска нужен интернет.":"Сначала выберите приставку."}</p></div></details>
    <div class="panel-heading"><h2>Каталог приложений</h2><button class="text-action" type="button" data-action="toggle-apps">${state.apps.size===state.catalog.apps.length?"Снять выбор":"Выбрать все"}</button></div>
    <div class="app-list">${state.catalog.apps.map(app=>`
      <label class="app-row">
        <input type="checkbox" name="app" value="${esc(app.package)}" ${state.apps.has(app.package)?"checked":""}>
        <span class="box-check">${icon("check")}</span>
        ${app.icon?.startsWith("/media/apps/")?`<img class="app-icon" src="${esc(app.icon)}" alt="" width="32" height="32">`:""}
        <span class="app-info"><strong>${esc(app.name)}</strong><small>${esc(appDescriptions[app.package]||"")}</small></span>
        <span class="app-version">${esc(app.version)}</span>
      </label>`).join("")}</div>`;
}
function defaultApps() {
  return new Set(state.scenario==="apps"?[]:(state.catalog?.apps||[]).filter(app=>app.defaultSelected!==false).map(app=>app.package));
}
function catalogFailure() {
  return `<div class="empty-state"><strong>Каталог недоступен</strong><p>${esc(state.catalogError || "Загружаем файлы комплекта…")}</p>${button("catalog","Загрузить каталог")}</div>`;
}
function controls() {
  const last=state.step===route().at(-1);
  const label=last?scenarios[state.scenario].action:state.scenario==="apps"?"Выбрать приложения":"Продолжить";
  return `<div class="panel-actions">${state.step>0?button("back","Назад","back-button","back"):`<span class="step-counter">Шаг 1 из ${route().length}</span>`}
    <button class="primary" data-action="${last?"apply":"next"}" type="button" ${canNext()?"":"disabled"}>${label}${icon("arrow")}</button></div>`;
}
function logPanel() {
  const last=state.messages.at(-1), done=state.mode==="done", failed=state.mode==="error";
  return `<div class="lead final-lead ${done?"is-complete":""}"><div class="finish-art" aria-hidden="true"><span class="finish-orbit"></span><span class="finish-sign">${icon(done?"check":failed?"info":"layers")}</span></div>
    <div class="lead-copy"><h1 id="page-title" tabindex="-1">${done?({lampa:"Lampa настроена",apps:"Приложения установлены",launcher:"Домашний экран готов"}[state.operation]||"Приставка готова"):failed?"Настройка прервана":"Идёт настройка"}</h1>
    <p>${done?(state.operation==="lampa"?"Откройте карточку фильма в Lampa и выберите «Торренты».":"Выбранные действия выполнены."):failed?"Откройте журнал, чтобы увидеть, на каком действии остановился мастер.":"Оставьте приставку подключённой до конца установки."}</p></div></div>
    <div class="work final-work"><div class="panel-heading"><h2>${done?"Результат настройки":"Ход настройки"}</h2></div>
    ${state.mode==="running" && state.setupPrompt?`<section class="setup-prompt" role="status"><h3>Завершите настройку на телевизоре</h3><p>${esc(state.setupPrompt)}</p></section>`:""}
    ${state.mode==="running"&&state.setupPrompt&&last===state.setupPrompt?"":`<div class="job-status">${icon(done?"check":failed?"info":"plug")}<strong>${esc(failed?state.error:done?"Настройка завершена":last||"Подготавливаем установку…")}</strong></div>`}
    ${state.pollError?`<p class="error-line" role="alert">${esc(state.pollError)}</p>`:""}
    ${done?summary():""}
    <details id="job-log" class="manual log"><summary>${icon("note")}Журнал операций<span class="expand">${icon("plus")}</span></summary><ol>${state.messages.map(m=>`<li>${esc(m)}</li>`).join("")}</ol></details>
    <div class="panel-actions">${done?button("restart","Выбрать другое действие","secondary","arrow"):failed?button("edit","Вернуться к выбору","secondary","back"):''}</div></div>`;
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
function goto(step) { state.error="";state.step=step;state.reached=Math.max(step,state.reached);render(true);if(step===0)scan();if(step===2)loadLauncherInfo(); }
function phoneBusyState(busy) {
  phoneBusy=busy;
  for(const id of ["#phone-refresh","#phone-stop","#phone-address"])$(id).disabled=busy;
}
function clearPhoneLink() {
  $("#phone-details").hidden=true;$("#phone-qr").replaceChildren();$("#phone-url").textContent="";
}
async function startPhone(address) {
  if(!desktop || phoneBusy)return;
  clearPhoneLink();phoneBusyState(true);
  $("#phone-status").textContent="Открываем доступ в локальной сети…";
  try{
    const data=await api("/api/phone/start",address?{address}:{});
    const url=new URL(data.url);
    if(url.protocol!=="http:" || !data.qr?.startsWith("data:image/png;base64,"))throw new Error("Не удалось получить ссылку для подключения.");
    const addresses=Array.isArray(data.addresses)?data.addresses:[];
    $("#phone-network").hidden=addresses.length<2;
    $("#phone-address").replaceChildren(...addresses.map(value=>new Option(value,value,false,value===(data.address||url.hostname))));
    const qr=new Image();qr.alt="QR-код для подключения к мастеру";qr.src=data.qr;
    $("#phone-qr").replaceChildren(qr);$("#phone-url").textContent=url.origin+"/";
    $("#phone-details").hidden=false;$("#phone-status").textContent="";
    $("#phone-refresh span:last-child").textContent="Обновить ссылку";
  }catch(e){
    $("#phone-network").hidden=true;
    $("#phone-status").textContent=e.message+" Проверьте подключение ПК к локальной сети и повторите попытку.";
    $("#phone-refresh span:last-child").textContent="Повторить";
  }finally{phoneBusyState(false);}
}
async function stopPhone() {
  if(!desktop || phoneBusy)return;
  phoneBusyState(true);
  try{
    await api("/api/phone/stop",{});clearPhoneLink();$("#phone-network").hidden=true;
    $("#phone-status").textContent="Доступ с телефона отключён.";
    $("#phone-refresh span:last-child").textContent="Включить доступ";
    phoneBusyState(false);$("#phone-stop").disabled=true;
  }catch(e){$("#phone-status").textContent=e.message;phoneBusyState(false);}
}
function updateDiscovery() {
  topStatus();
  const list=$("#devices-list"); if(!list) return;
  const model=$("#equipment-model");if(model)model.textContent=state.device?.model||"DV8235 / DV9135";
  const html=deviceList();
  if(list.dataset.markup!==html){
    const active=list.contains(document.activeElement)?document.activeElement?.dataset.device:undefined;
    list.innerHTML=html;list.dataset.markup=html;
    if(active!==undefined)(list.querySelector(`[data-device="${CSS.escape(active)}"]:enabled`)||$('[data-action="scan"]'))?.focus({preventScroll:true});
  }
  const next=$('[data-action="next"]');if(next)next.disabled=!canNext();
}
async function scan(refresh=false) {
  if (state.scanning || state.mode!=="edit" || state.step!==0) return;
  state.scanning=true;const scanVersion=++scanId;
  const scanButton=$('[data-action="scan"]');if(scanButton)scanButton.classList.add("busy-icon");
  try {
    const data=await api(refresh?"/api/devices?refresh=1":"/api/devices");
    if(scanVersion!==scanId || state.step!==0 || state.mode!=="edit")return;
    state.devices=Array.isArray(data.devices)?data.devices:[];state.lanSearching=Boolean(data.searching);state.scanError="";
    if (state.device && !state.devices.some(x=>x.id===state.device.id && x.serial===state.device.serial && x.model===state.device.model && x.compatible && x.state==="device")){selectTarget(null);notice("Подключение потеряно. Выберите приставку снова.");}
    const connected=state.devices.find(x=>x.id===state.pendingAddress && x.compatible && x.serial && x.state==="device");
    if(connected){selectTarget(connected);state.pendingAddress="";notice("Выбрана приставка "+deviceTitle(connected));}
  } catch (e) {if(state.step===0 && state.mode==="edit"){state.devices=[];selectTarget(null);state.scanError=e.message;}}
  finally {state.scanning=false;state.scanned=true;scanButton?.classList.remove("busy-icon");updateDiscovery();}
}
async function connect(address) {
  if(state.connecting)return;
  state.connecting=true;state.pendingAddress=address.trim();const status=$("#connect-status");
  if(status)status.textContent="Подключаемся…";
  try {
    const data=await api("/api/connect",{address:address.trim()});
    if(state.pendingAddress!==address.trim())return;
    state.pendingAddress=data.address;
    if(status)status.textContent=data.message || "Проверьте запрос отладки на телевизоре.";
    await scan();
  } catch(e) {state.pendingAddress="";if(status)status.textContent=e.message;}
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
function getPlan(scenario) {
  const plan={scenario, device:state.device.id, model:state.device.model, serial:state.device.serial};
  if(scenario==="lampa")return {...plan, player:state.player};
  if(scenario==="apps")return {...plan, apps:[...state.apps]};
  Object.assign(plan,{launcher:state.launcher, previousLauncher:state.launcherInfo.current, previousRemovable:state.launcherInfo.removable});
  return scenario==="launcher"?plan:{...plan, apps:[...state.apps], ...state.options, operatorTools:isDV8235()&&state.operatorTools};
}
async function apply(scenario=state.scenario) {
  if(state.mode!=="edit")return;
  if(!state.device){state.reached=0;goto(0);state.error="Выберите приставку для настройки.";render(true);return;}
  const withHome=scenario==="initial"||scenario==="launcher";
  if(withHome && (!selectedLauncher()||!state.catalog||!state.launcherInfo)){goto(2);return;}
  state.operation=scenario;
  if(scenario==="lampa")state.scenario="apps";
  state.mode="submitting";state.error="";state.messages=[];state.result=null;state.pollError="";state.setupPrompt="";render(true);
  try{
    if(withHome){
      const reviewed=state.launcherInfo;
      const actual=await readLauncherInfo(state.device);
      state.launcherInfo=actual;
      if(actual.current!==reviewed.current || actual.removable!==reviewed.removable || !selectedLauncher()){
        state.mode="edit";state.step=2;state.reached=2;state.launcher="";preselectHome();
        state.error="Домашний экран приставки изменился. Проверьте выбор лаунчера ещё раз.";render(true);notice(state.error);return;
      }
    }
    const data=await api("/api/apply",getPlan(scenario));
    if(!data.id)throw new Error("Сервер не вернул номер операции.");
    state.job=String(data.id);state.mode="running";cached("iptv-job",JSON.stringify({id:state.job,device:state.device,launcher:state.launcher,apps:[...state.apps],options:state.options,operatorTools:state.operatorTools,scenario,player:state.player}));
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
$("#guide").addEventListener("click",e=>{if(e.target===$("#guide")){const rect=$("#guide").getBoundingClientRect();if(e.clientX<rect.left||e.clientX>rect.right||e.clientY<rect.top||e.clientY>rect.bottom)$("#guide").close();}});
document.addEventListener("click",e=>{
  const el=e.target.closest("button");if(!el||el.disabled)return;
  if(el.dataset.gallery!==undefined){galleryLauncher=launcherChoices()[Number(el.dataset.gallery)];galleryIndex=0;showPhoto();return;}
  if(el.dataset.step!==undefined)return goto(Number(el.dataset.step));
  if(el.dataset.device!==undefined){
    const item=state.devices.find(row=>row.id===el.dataset.device);if(!item)return;
    if(item.state==="pairing"){
      const dialog=$("#pair-dialog");dialog.dataset.address=item.id;
      $("#pair-form").reset();$("#pair-status").textContent=displayAddress(item.id);dialog.showModal();return;
    }
    if(item.state==="discovered")return connect(item.id);
    if(item.state==="device" && item.compatible && item.serial){state.pendingAddress="";selectTarget(item);updateDiscovery();notice("Выбрана приставка "+deviceTitle(item));}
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
    case "scan":scan(true);break;
    case "next":if(canNext())goto(route()[route().indexOf(state.step)+1]);break;
    case "back":goto(route()[route().indexOf(state.step)-1]);break;
    case "catalog":loadCatalog();break;
    case "launcher-info":loadLauncherInfo();break;
    case "toggle-apps":state.apps=state.apps.size===state.catalog.apps.length?new Set():new Set(state.catalog.apps.map(x=>x.package));render();$('[data-action="toggle-apps"]').focus({preventScroll:true});break;
    case "apply":apply();break;
    case "lampa":apply("lampa");break;
    case "edit":case "restart":state.mode="edit";state.operation="";state.job=null;state.reached=0;state.launcher="";state.launcherInfo=null;goto(0);break;
  }
});
document.addEventListener("change",e=>{
  const el=e.target;
  if(el.name==="player")state.player=el.value;
  if(el.name==="scenario"){
    state.scenario=el.value;state.operation="";state.apps=defaultApps();state.reached=0;state.launcher="";state.launcherInfo=null;++launcherRequest;
    render();document.querySelector('input[name="scenario"]:checked').focus({preventScroll:true});
  }
  if(el.name==="guide-model")setGuideModel(el.value);
  if(el.name==="opt"){
    if(el.value==="operatorTools")state.operatorTools=isDV8235()&&el.checked;
    else state.options[el.value]=el.checked;
  }
  if(el.name==="launcher"){state.launcher=el.value;$("#launcher-effect").innerHTML=launcherEffect();$(".panel-actions .primary").disabled=!canNext();}
  if(el.name==="app"){
    if(el.checked)state.apps.add(el.value);else state.apps.delete(el.value);
    $(".lead .summary").outerHTML=summary();
    $(".panel-actions .primary").disabled=!canNext();
    $('[data-action="toggle-apps"]').textContent=state.apps.size===state.catalog.apps.length?"Снять выбор":"Выбрать все";
  }
});
document.addEventListener("submit",e=>{if(e.target.id==="ip-form"){e.preventDefault();connect($("#ip-address").value);}});
$("#pair-close").addEventListener("click",()=>$("#pair-dialog").close());
$("#pair-form").addEventListener("submit",async e=>{
  e.preventDefault();
  const submit=e.target.querySelector("button"), dialog=$("#pair-dialog");
  if(submit.disabled)return;
  submit.disabled=true;
  const code=$("#pair-code").value;$("#pair-code").value="";
  try{
    const result=await api("/api/pair",{address:dialog.dataset.address,code});
    dialog.close();if($("#connect-status"))$("#connect-status").textContent=result.message;scan();
  }catch(error){$("#pair-status").textContent=error.message;}
  finally{submit.disabled=false;}
});
function restoreJob(job) {
  if(!job?.id || !job.device?.id || !job.options || !Array.isArray(job.apps))return false;
  cached("iptv-job",JSON.stringify(job));
  const scenario=job.scenario==="lampa"?"apps":job.scenario||"initial";
  if(!Object.hasOwn(scenarios,scenario))return false;
  const last=scenarios[scenario].route.at(-1);
  Object.assign(state,{scenario,operation:job.scenario||"initial",player:job.player||"just",job:job.id,device:job.device,launcher:job.launcher,apps:new Set(job.apps),options:job.options,operatorTools:job.device.model==="DV8235"&&job.operatorTools===true,step:last,reached:last,mode:"running",setupPrompt:"",messages:[],pollError:"",result:null});
  render();pollJob();return true;
}
async function findActiveJob() {
  if(checkingJob)return false;
  checkingJob=true;
  try{
    const active=await api("/api/active-job");
    if(!active.id || !active.plan || state.mode==="submitting" || (state.mode==="running" && state.job===active.id))return false;
    const {device,model,serial,launcher,apps,cleanup,animations,voice,phone,operatorTools,scenario,player}=active.plan;
    return restoreJob({id:active.id,device:{id:device,model,serial,compatible:true,state:"device"},launcher,apps,options:{cleanup,animations,voice,phone},operatorTools,scenario,player});
  }catch{return false;}
  finally{checkingJob=false;}
}
async function openWorkspace() {
  render();
  if(!await findActiveJob()){
    let restored=false;
    try {restored=restoreJob(JSON.parse(cached("iptv-job")||"null"));}catch{cached("iptv-job",null);}
    if(!restored)scan();
  }
  workspaceReady=true;loadCatalog();
}
openWorkspace();
function showUpdate(info) {
  if(info.phase==="disabled")return;
  const ready=info.phase==="ready";
  $("#update-open").hidden=false;
  $("#update-open").textContent=ready?"Обновление готово":`Версия ${info.current} · Обновления`;
  if($("#update-status").textContent!==info.message)$("#update-status").textContent=info.message;
  $("#update-check").hidden=ready;
  $("#update-check").disabled=["checking","downloading"].includes(info.phase);
  $("#update-restart").hidden=!ready;
  $("#update-restart").disabled=state.mode==="running" || state.mode==="submitting";
}
async function pollUpdate() {
  try { showUpdate(await api("/api/update")); }
  catch(e) { if($("#update-dialog").open)$("#update-status").textContent=e.message; }
}
async function updateAction(action, data={}) {
  try {
    const info=await api("/api/update/"+action,data);
    if(info.restarting)$("#update-status").textContent="Перезапускаем мастер…";
    else showUpdate(info);
  } catch(e) { $("#update-status").textContent=e.message; }
}
if(desktop){
  pollUpdate();
  setInterval(()=>{if(!document.hidden)pollUpdate();},8000);
  $("#update-open").addEventListener("click",()=>{$("#update-dialog").showModal();pollUpdate();});
  $("#update-close").addEventListener("click",()=>$("#update-dialog").close());
  $("#update-check").addEventListener("click",()=>updateAction("check"));
  $("#update-restart").addEventListener("click",()=>updateAction("restart"));
}
setInterval(()=>{
  if(!document.hidden && workspaceReady && state.mode==="edit"){findActiveJob();scan();}
},4500);
