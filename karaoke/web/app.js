import {showOutro, ttmlToLrc, parseLyrics, cue, wordProgress, renderWords, paintWords, setCover, showCaptionPair, applyScene, backgroundSnapshot} from "./lyrics.js";

const byId = id => document.getElementById(id);
const audio = byId("audio");
const clip = byId("clip");
const seek = byId("seek");
const ui = byId("lyrics");
const offline = window.rrmOffline;
const packEntries = new Map();
const packClips = new Map();
const scene = {backgrounds:[], names:[], durations:[], clock:Date.now(), intro:"Any Karaoke Locally", side:"right", logo:""};
let language = "ru";
let clipTarget = null;
const queue = [];
const state = {
  track: {title: "Late Lights", artist: "AKL Demo", audio: offline?.audio || "/demo.wav", demo: true,
          instrumental: true, vocals: true},
  lines: [], offset: 0, job: null, operation: null, revision: 0,
  localAudio: null, localVideo: null, activeLine: -1, activeWord: -1, waiting: true,
  lastStageSync: 0, lyricRevision: 0, youtube: null, youtubeVersion: 0,
  youtubeId: "", scrubbing: false, lyricsRequest: 0, automaticLyricsStarted: false,
  videoMode: "", youtubePlaying: false, youtubeMatchesTrack: false,
  youtubePreview: null, previewLines: [], selectedVideo: null, blockedYouTubeId: "", firstLyric: Infinity,
};
const demoTrack = {...state.track, duration:12};
const channel = offline ? {postMessage() {}} : new BroadcastChannel("rrm-stage");
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");
channel.onmessage = event => {
  if (event.data === "ready") updateLyrics(true);
};
let ytScript;
let savedTracks = [];
let prefetchedLyrics;

function status(text) {
  byId("status").dataset.source=text;
  byId("status").title = byId("status").textContent = uiText(text);
}

function clock(value) {
  if (!Number.isFinite(value)) return "0:00";
  const seconds = Math.max(0, Math.floor(value));
  return Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
}

async function readJson(path, options) {
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "Request failed.");
  return result;
}

function post(path, data, signal) {
  return readJson(path, {method: "POST", headers: {"Content-Type": "application/json", "X-Karaoke": "1"},
                         body: JSON.stringify(data), signal});
}

async function job(path, data) {
  if (state.operation) throw new Error("Дождитесь окончания задачи.");
  state.operation = path;
  try {
    const {job: ident} = await post(path, data);
    state.job = ident;
    byId("cancel").hidden = false;
    byId("cancelSearch").hidden = path !== "/api/youtube/search";
    for (;;) {
      const result = await readJson("/api/job/" + ident);
      if (result.state === "ready") return result.result;
      if (result.state === "cancelled") throw new Error("Задача отменена.");
      if (result.state === "error") throw new Error(result.error);
      const progress = Number.isFinite(result.percent) ? ` · ${result.percent}%` : "";
      const elapsed = Number.isFinite(result.elapsed) ? ` · ${clock(result.elapsed)} elapsed` : "";
      const estimate = Number.isFinite(result.eta) ? ` · about ${clock(result.eta)} left` : "";
      const current = result.song ? `[${result.song}/${result.total}] ` : "";
      status(current + (result.stage || "Working…") + progress + elapsed + estimate);
      if (path === "/api/packs/build") byId("packStatus").textContent = current + result.stage + progress;
      await new Promise(resolve => setTimeout(resolve, 750));
    }
  } finally {
    state.job = state.operation = null;
    byId("cancel").hidden = true;
    byId("cancelSearch").hidden = true;
  }
}

function title() {
  byId("saveClip").hidden = !!offline || !state.track.key;
  const empty = !state.track.audio;
  document.querySelector(".track-title").style.visibility = empty ? "hidden" : "";
  for (const id of ["previous","forward","play","seek","localVideo","lyricFile","findLyrics"])
    byId(id).disabled = empty;
  for (const id of ["earlier","later","offset"]) byId(id).disabled = empty && state.videoMode !== "youtube";
  byId("trackTitle").textContent = state.track.title;
  byId("trackArtist").textContent = empty ? "" : state.track.artist || uiText("Неизвестный исполнитель");
  byId("introTitle").textContent = state.track.title;
  byId("introArtist").textContent = state.track.artist || "";
  byId("mode").textContent = empty ? uiText("СТОП") : state.track.demo ? "DEMO" : "AUDIO";
  byId("mixMode").hidden = empty;
  const clipId = state.track.clipId || (state.track.is_clip && state.track.video);
  const youtubeId = preferredYouTubeId();
  const blocked = youtubeId && state.blockedYouTubeId === youtubeId;
  const videoButton = byId("videoMode");
  videoButton.hidden = !(state.videoMode || state.localVideo || (youtubeId && !blocked));
  videoButton.textContent = uiText(state.videoMode ? "Караоке" : clipId || state.localVideo ? "Клип" : "Источник");
  byId("separate").disabled = !!offline || !!state.track.demo || !(state.localAudio || state.track.key);
}

function preferredYouTubeId() {
  const ident = state.youtubeId || state.track.clipId || state.track.video || "";
  return /^[A-Za-z0-9_-]{11}$/.test(ident) ? ident : "";
}

function showArtwork() {
  byId("art").hidden = false;
  clip.hidden = true;
  clip.pause();
  setVideoMode("");
}

function setVideoMode(mode) {
  state.videoMode = mode;
  document.querySelector(".deck").classList.toggle("video-mode", Boolean(mode));
  document.querySelector(".deck").classList.toggle("youtube-mode", mode === "youtube");
  for (const id of ["previewStageLyrics", "youtubeCaption"]) byId(id).hidden = true;
  restoreOffset();
  title();
}

function showLocalClip() {
  clip.hidden = false;
  byId("art").hidden = true;
  setVideoMode("local");
  syncLocalVideo(true);
  updateLyrics(true);
}

function closeYouTube() {
  state.youtubeVersion++;
  if (state.youtube) {
    state.youtube.destroy();
    state.youtube = null;
  }
  state.youtubePlaying = false;
  state.youtubeMatchesTrack = false;
  state.youtubePreview = null;
  state.previewLines = [];
  const visual = byId("previewFrame");
  byId("youtube")?.remove();
  const element = document.createElement("div");
  element.id = "youtube";
  element.hidden = true;
  visual.append(element);
  byId("clip").controls = false;
  setVideoMode("");
}

function clearVideo() {
  closeYouTube();
  if (state.localVideo?.startsWith("blob:")) URL.revokeObjectURL(state.localVideo);
  state.localVideo = null;
  state.youtubeId = "";
  state.blockedYouTubeId = "";
  clip.removeAttribute("src");
  clip.load();
  showArtwork();
}

function setTrack(track, local = null) {
  if (!clipTarget?.source) byId("clipDialog").close();
  byId("songDialog").close();
  coverBusy(false);
  state.coverRequest = (state.coverRequest || 0) + 1;
  audio.pause();
  audio.removeAttribute("src");
  audio.load();
  if (state.localAudio) URL.revokeObjectURL(state.track.audio);
  state.revision++;
  state.track = track;
  state.lines = [];
  state.scrubbing = false;
  state.pendingAssets = new Map();
  state.waiting = true;
  state.localAudio = local;
  state.lyricsRequest++;
  state.automaticLyricsStarted = false;
  lyricsStatus("");
  clearVideo();
  loadMixer();
  setLyrics([]);
  restoreOffset();
  displayCover(track.cover);
  if (!offline && !track.demo && track.key && !track.cover) changeCover("auto");
  renderCatalog();
  renderQueue();
  title();
  updateTransport(true);
  if (!track.audio) return;
  if (track.localClip) loadLocalClip(track.localClip);
  if (track.demo) { loadDemoLyrics(); return; }
  if (track.localLyrics) {
    state.automaticLyricsStarted = true;
    const request = ++state.lyricsRequest;
    fetch(track.localLyrics).then(response => {
      if (!response.ok) throw Error("Текст из пака недоступен.");
      return response.text();
    }).then(text => {
      if (request === state.lyricsRequest) applyTimedLyrics({text, provider: "RRM Pack"});
    }).catch(error => { if (request === state.lyricsRequest) lyricsStatus(error.message); });
  } else startAutomaticLyrics(track.duration);
}

const faderIds = ["master", "mixOriginal", "mixBacking", "mixVoice"];
let fadeLevel = 1;
let fadeAnimation = 0;

function loadMixer(originalOnly = false) {
  const song = state.track;
  const split = !originalOnly && Boolean(window.AudioContext && song.instrumental && song.vocals);
  state.multichannel = split;
  if (song.audio) audio.src = split && !offline ? "/mix/" + trackId(song) + ".wav" : song.audio;
  byId("mixOriginal").disabled = !song.audio;
  for (const id of channelIds) muted.delete(id);
  byId("mixBacking").disabled = !split;
  byId("mixVoice").disabled = !split;
  byId("mixOriginal").value = split ? 0 : 100;
  byId("mixBacking").value = 100;
  byId("mixVoice").value = 0;
  if (sourceNode) connectSource();
  applyMixer();
}

const muted = new Set();
const channelIds = faderIds.slice(1);
const paths = [];
const meters = new Map();
const scope = byId("scope").getContext("2d");
let context, meterTimer, fadeBus, sourceNode, splitter;

function drawMeters(reset = false) {
  scope.clearRect(0, 0, 270, 32);
  for (const [id, {node, data, element}] of meters) {
    let peak = 0;
    if (!reset) {
      node.getByteTimeDomainData(data);
      for (const value of data) peak = Math.max(peak, Math.abs(value - 128) / 128);
    }
    const percent = peak ? Math.max(0, 100 + 40 * Math.log10(peak)) : 0;
    element.style.setProperty("--level", (100 - percent).toFixed(1) + "%");
  }
  const master = meters.get("master");
  if (master && !reset) master.node.getByteFrequencyData(master.data);
  scope.fillStyle = "#9cf5ff";
  for (let i = 0; i < 30; i++) {
    const value = master && !reset ? master.data[Math.round(Math.pow(135, i/29))] : 0;
    for (let line = 0; line <= value / 34; line++) scope.fillRect(i*9, 29-line*4, 7, 3);
  }
}

// One decoder, one seek operation. Never pass discrete stem pairs through
// the browser's automatic 5.1 speaker downmix.
function connectSource() {
  sourceNode.disconnect();
  if (state.multichannel) sourceNode.connect(splitter);
  else {
    sourceNode.connect(paths[0].gain);
    sourceNode.connect(paths[0].level);
  }
}

function prepareOutput() {
  if (!window.AudioContext) return;
  if (!context) {
    context = new AudioContext();
    function meter(id, output) {
      const node = context.createAnalyser();
      node.fftSize = 512;
      if (output) node.connect(output);
      meters.set(id, {node, data: new Uint8Array(512), element: document.querySelector("." + id + " .meter div")});
      return node;
    }
    fadeBus = context.createGain();
    fadeBus.connect(meter("master", context.destination));
    sourceNode = context.createMediaElementSource(audio);
    splitter = context.createChannelSplitter(6);
    channelIds.forEach((id, i) => {
      const stereo = context.createChannelMerger(2);
      splitter.connect(stereo, 2*i, 0);
      splitter.connect(stereo, 2*i+1, 1);
      const gain = context.createGain();
      const level = context.createGain();
      stereo.connect(gain).connect(fadeBus);
      stereo.connect(level).connect(meter(id));
      paths.push({gain, level});
    });
    connectSource();
    audio.volume = 1;
    applyMixGain();
  }
  context.resume().catch(() => status("Аудиовыход недоступен"));
}
function playAudio() {
  prepareOutput();
  return audio.play();
}
audio.addEventListener("play", () => {
  prepareOutput();
  if (!meterTimer) meterTimer = setInterval(drawMeters, 60);
});
audio.addEventListener("pause", () => {
  clearInterval(meterTimer);
  meterTimer = null;
  drawMeters(true);
});
drawMeters(true);

function applyMixer() {
  for (const id of faderIds) {
    const slider = byId(id);
    const toggle = document.querySelector('[data-mute="' + id + '"]');
    const on = !slider.disabled && !muted.has(id);
    byId(id + "Value").textContent = slider.disabled ? "—" : slider.value + "%";
    toggle.disabled = slider.disabled;
    toggle.textContent = on ? "ON" : "OFF";
    toggle.setAttribute("aria-pressed", String(on));
  }
  const videoEnabled = !muted.has("mixVideo");
  byId("mixVideoValue").textContent = byId("mixVideo").value + "%";
  const toggle = document.querySelector('[data-mute="mixVideo"]');
  toggle.textContent = videoEnabled ? "ON" : "OFF";
  toggle.setAttribute("aria-pressed", String(videoEnabled));
  applyMixGain(true);
}

for (const toggle of document.querySelectorAll("[data-mute]")) {
  const id = toggle.dataset.mute;
  toggle.onclick = () => {
    if (muted.has(id)) muted.delete(id); else muted.add(id);
    applyMixer();
  };
}

function applyMixGain(updateMode = false) {
  const [master, original, backing, voice] = faderIds.map(id =>
    muted.has(id) || byId(id).disabled ? 0 : Number(byId(id).value) / 100);
  clip.volume = master * fadeLevel * Number(byId("mixVideo").value) / 100;
  clip.muted = muted.has("mixVideo") || !clip.volume;
  state.youtube?.setVolume?.(clip.muted ? 0 : clip.volume * 100);
  // The portion common to both stems is available in the original without
  // model artifacts. At B=1 this is (1-V)*backing + V*original.
  const shared = Math.min(backing, voice);
  const scale = master * fadeLevel / Math.max(1, original + Math.max(backing, voice));
  const mix = [original + shared, backing - shared, voice - shared];
  const levels = [original, backing, voice];
  if (!paths.length) audio.volume = window.AudioContext ? 1 : scale * original;
  paths.forEach(({gain,level}, i) => {
    const now = context.currentTime;
    for (const [node, value] of [[gain, mix[i]], [level, levels[i]]]) {
      node.gain.cancelScheduledValues(now);
      if (audio.paused || !updateMode) node.gain.setValueAtTime(value*scale, now);
      else node.gain.setTargetAtTime(value*scale, now, .006);
    }
  });
  if (updateMode) byId("mixMode").textContent = uiText(!master || !(original || backing || voice) ? "MUTE" :
    original && !backing && !voice ? "ОРИГИНАЛ" : backing && !original && !voice ? "КАРАОКЕ" :
    voice && !backing && !original ? "ВОКАЛ" : "МИКС");
}

function fadeSongIn() {
  // The mixer clock keeps running while the audience window has focus.
  if (fadeBus) {
    const now = context.currentTime;
    fadeBus.gain.cancelScheduledValues(now);
    fadeBus.gain.setValueAtTime(0, now);
    fadeBus.gain.linearRampToValueAtTime(1, now + .45);
    return;
  }
  cancelAnimationFrame(fadeAnimation);
  fadeLevel = 0;
  applyMixGain();
  const start = performance.now();
  function tick(now) {
    fadeLevel = Math.max(0, Math.min(1, (now - start) / 450));
    applyMixGain();
    if (fadeLevel < 1 && !audio.paused) fadeAnimation = requestAnimationFrame(tick);
  }
  fadeAnimation = requestAnimationFrame(tick);
}

for (const id of [...faderIds, "mixVideo"]) byId(id).addEventListener("input", applyMixer);

function setLyrics(lines) {
  byId("lyricCredit").hidden = true;
  state.lines = lines;
  state.firstLyric = lines.find(line => line.text)?.time ?? Infinity;
  state.lyricRevision++;
  state.activeLine = state.activeWord = -1;
  byId("lyricsType").textContent = uiText(lines.some(line => line.words.length) ? "ПО СЛОВАМ" :
    lines.length ? "ПО СТРОКАМ" : "БЕЗ ТЕКСТА");
  const elements = lines.map(line => {
    if (!line.text) {
      const empty = document.createElement("div");
      empty.hidden = true;
      return empty;
    }
    const element = document.createElement("button");
    element.className = "line";
    element.type = "button";
    element.onclick = () => seekTo(line.time + state.offset);
    element.dir = "auto";
    renderWords(element, line);
    return element;
  });
  ui.classList.toggle("has-lyrics", lines.length > 0);
  ui.replaceChildren(...elements);
  if (!lines.length) {
    const hint = document.createElement("p");
    hint.className = "lyrics-empty";
    hint.textContent = state.track.audio ? "Найдите текст или откройте LRC / SRT." : "Выберите песню в каталоге или запустите следующую из очереди.";
    ui.append(hint);
  }
  ui.scrollTop = 0;
  updateLyrics(true);
}

function lyricsStatus(text) {
  const label = byId("lyricsStatus");
  label.dataset.source=text;
  label.hidden = !text;
  label.title = label.textContent = uiText(text);
}

function timedLyricsQuery(track, duration) {
  if (!track.title?.trim() || !track.artist?.trim() || !Number.isFinite(duration) || duration < 1 || duration > 900) return null;
  return {title: track.title.trim(), artist: track.artist.trim(), video:track.video || track.id || "", duration};
}

async function automaticLyrics(query, signal) {
  let fallback;
  for (const provider of ["unison","lrcmux","lyricsplus","lrclib","lrcred"]) {
    if (signal?.aborted) throw new DOMException("Aborted","AbortError");
    try {
      const {results}=await post("/api/lyrics/search",{...query,provider},signal);
      for (const item of results) {
        try {
          if (item.duration && Math.abs(item.duration-query.duration)>8) continue;
          const text=item.ttml ? ttmlToLrc(item.ttml) : item.text;
          const lines=parseLyrics(text);
          if (!lines.some(line=>line.text)) continue;
          const result={...item,text};
          if (lines.some(line=>line.words?.length>1)) return result;
          fallback ??= result;
        } catch { continue; }
      }
    } catch (error) { if (signal?.aborted) throw error; }
    if (fallback && provider==="lyricsplus") break;
  }
  if (fallback) return fallback;
  throw new Error(uiText("Текст не найден."));
}

function prefetchLyrics(track) {
  const query = timedLyricsQuery(track, track.duration);
  if (!query) return;
  const previous = prefetchedLyrics;
  if (previous?.id === track.id) return;
  previous?.controller.abort();
  const controller = new AbortController();
  const result = automaticLyrics(query, controller.signal).then(data => ({data}), error => ({error}));
  prefetchedLyrics = {id: track.id, query, result, controller};
}

async function startAutomaticLyrics(duration) {
  if (offline || state.track.demo || state.automaticLyricsStarted || state.lines.length) return;
  const query = timedLyricsQuery(state.track, duration);
  if (!query) return;
  state.automaticLyricsStarted = true;
  const request = ++state.lyricsRequest;
  const prefetched = prefetchedLyrics;
  lyricsStatus("Поиск текста…");
  try {
    let result;
    if (prefetched?.id === state.track.video && prefetched?.query.title === query.title &&
        prefetched.query.artist === query.artist && Math.round(prefetched.query.duration) === Math.round(query.duration)) {
      prefetchedLyrics = null;
      const {data, error} = await prefetched.result;
      if (error) throw error;
      result = data;
    } else result = await automaticLyrics(query);
    if (request !== state.lyricsRequest) return;
    applyTimedLyrics(result);
  } catch (error) {
    if (request === state.lyricsRequest) lyricsStatus(error.message + " Уточните данные через «Найти текст».");
  }
}

function applyTimedLyrics(result) {
  const lines = parseLyrics(result.text);
  if (!lines.some(line => line.text)) throw new Error("Строки с таймкодами не найдены.");
  setLyrics(lines);
  byId("lyricCredit").hidden = !/^\[by:lrc\.red\]/im.test(result.text);
  lyricsStatus("Текст · " + result.provider);
}

function updateLyrics(force = false) {
  const youtube = state.videoMode === "youtube";
  const preview = youtube && !state.youtubeMatchesTrack;
  const lines = preview ? state.previewLines : state.lines;
  const playhead = youtube ? state.youtube?.getCurrentTime?.() : audio.currentTime;
  if (!Number.isFinite(playhead)) return;
  const time = playhead - state.offset;
  const {active, index, word, next, nextTime, countdown} = cue(lines, time);
  const introEnd = Math.min(3.2, Math.max(.15, state.firstLyric + state.offset - .45));
  const intro = Boolean(state.track.audio) && !youtube && playhead < introEnd && !active && !countdown;
  const playing = youtube ? state.youtubePlaying : !audio.paused && !audio.seeking && !state.waiting;
  byId("previewIntro").classList.toggle("is-showing", intro);
  const frame=byId("previewFrame");
  const remaining = state.track.audio && !preview ? (youtube ? state.youtube?.getDuration?.() : audio.duration) - playhead : Infinity;
  const outro = Number.isFinite(remaining) && remaining >= 0 && remaining <= 5;
  showOutro(frame, outro, remaining, state.track);
  applyScene(frame,scene,!state.videoMode || outro);
  const background=backgroundSnapshot(frame);
  const panel=byId(youtube ? "youtubeCaption" : "previewStageLyrics");
  const motion=playing && !force;
  showCaptionPair(panel,{active,next,time,nextTime,intro,countdown,motion,fit:!youtube});
  const old = state.activeLine;
  const changed = old !== index;
  const line = preview ? null : ui.children[index];
  if (changed && !preview) {
    if (old >= 0) {
      const previousLine = ui.children[old];
      previousLine?.classList.remove("current");
      previousLine?.removeAttribute("aria-current");
      if (previousLine) paintWords(previousLine, -1, 0, true);
      ui.children[old + 1]?.classList.remove("is-next");
    }
    if (line) {
      line.classList.add("current");
      line.setAttribute("aria-current", "true");
      ui.children[index + 1]?.classList.add("is-next");
      const top = ui.scrollTop + line.getBoundingClientRect().top - ui.getBoundingClientRect().top;
      ui.scrollTo({top: Math.max(0, top - ui.clientHeight * .29),
        behavior: force || audio.seeking || reduceMotion.matches ? "instant" : "smooth"});
    } else if (time < (state.lines[0]?.time ?? 0)) ui.scrollTop = 0;
  }
  if (line) paintWords(line, word, wordProgress(active, word, time, nextTime), changed || word !== state.activeWord);
  const now = performance.now();
  if (!offline && (force || changed || state.countdown !== countdown || (playing && now - state.lastStageSync >= 240))) {
    const labels = preview ? state.youtubePreview : state.track;
    channel.postMessage({title: labels?.title || (youtube ? "YouTube" : ""), artist: labels?.artist, active, index,
                         cover: labels?.cover, next, nextTime, time, playing, intro, mediaTime: playhead,
                         scene, countdown, background, motion, outro, remaining, embedded:youtube,
                         video: state.videoMode === "local" ? state.localVideo : null,
                         rate: youtube ? state.youtube?.getPlaybackRate?.() || 1 : audio.playbackRate,
                         revision: preview ? -state.youtubeVersion : state.lyricRevision, hasLyrics: lines.length > 0});
    state.lastStageSync = now;
  }
  state.countdown = countdown;
  if (!preview) {
    state.activeLine = index;
    state.activeWord = word;
  }
}

function updateTransport(force = false) {
  const end = Number.isFinite(audio.duration) ? audio.duration : 0;
  if (!state.scrubbing) seek.value = audio.currentTime;
  seek.max = end || 1;
  byId("elapsed").textContent = clock(audio.currentTime);
  byId("total").textContent = clock(end);
  byId("play").textContent = audio.paused ? "▶" : "❚❚";
  byId("play").setAttribute("aria-label", uiText(audio.paused ? "Воспроизвести" : "Пауза"));
  byId("play").setAttribute("aria-pressed", String(!audio.paused));
  byId("runLight").textContent = audio.paused ? audio.currentTime ? "Ⅱ" : "■" : "▶";
  updateLyrics(force);
}

function syncLocalVideo(force) {
  if (clip.hidden || !state.localVideo || clip.readyState < 1) return;
  if (Math.abs(audio.currentTime - clip.currentTime) > (force ? .03 : .26) &&
      audio.currentTime < clip.duration) clip.currentTime = audio.currentTime;
  if (audio.paused || audio.seeking || state.waiting) clip.pause();
  else if (clip.paused && audio.currentTime < clip.duration) clip.play().catch(() => {});
}

function seekTo(position) {
  if (Number.isFinite(audio.duration)) {
    audio.currentTime = Math.max(0, Math.min(audio.duration, position));
    updateTransport(true);
    syncLocalVideo(true);
  }
}

function youtubeId(raw) {
  const url = new URL(raw);
  if (url.protocol !== "https:" || !["www.youtube.com", "youtube.com", "m.youtube.com",
      "music.youtube.com", "youtu.be"].includes(url.host)) throw new Error("Вставьте HTTPS-ссылку на ролик YouTube.");
  const parts = url.pathname.split("/");
  const id = url.host === "youtu.be" ? parts[1] : url.pathname === "/watch" ?
    url.searchParams.get("v") : ["shorts", "live"].includes(parts[1]) ? parts[2] : "";
  if (!id || !/^[A-Za-z0-9_-]{11}$/.test(id)) throw new Error("Нужна ссылка на один ролик YouTube.");
  return id;
}

function iframeApi() {
  if (window.YT?.Player) return Promise.resolve(window.YT);
  if (!ytScript) {
    ytScript = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      const timer = setTimeout(() => failed(), 9000);
      function failed() {
        clearTimeout(timer);
        script.remove();
        reject(new Error("Плеер YouTube недоступен."));
      }
      window.onYouTubeIframeAPIReady = () => {
        clearTimeout(timer);
        resolve(window.YT);
      };
      script.src = "https://www.youtube.com/iframe_api";
      script.onerror = failed;
      document.head.append(script);
    }).catch(error => { ytScript = null; throw error; });
  }
  return ytScript;
}

const youtubeErrors = {
  2: "Неверная ссылка YouTube.",
  5: "Не удалось воспроизвести встроенное видео.",
  100: "Это видео закрыто или недоступно.",
  101: "Владелец запретил встроенное воспроизведение.",
  150: "Владелец запретил встроенное воспроизведение.",
  153: "YouTube не получил идентификатор приложения.",
};

function youtubeFrame(ident) {
  const url = new URL("https://www.youtube.com/embed/" + ident);
  url.search = new URLSearchParams({enablejsapi: "1", origin: location.origin, playsinline: "1"});
  const frame = document.createElement("iframe");
  frame.id = "youtube";
  frame.title = "YouTube video player";
  frame.referrerPolicy = "strict-origin-when-cross-origin";
  frame.allow = "autoplay; encrypted-media; picture-in-picture; fullscreen";
  frame.allowFullscreen = true;
  frame.src = url;
  return frame;
}

async function openYouTube(ident) {
  const resumeAudio = !audio.paused;
  closeYouTube();
  state.youtubeId = ident;
  state.youtubeMatchesTrack = ident === state.track.video || ident === state.track.clipId;
  state.youtubePreview = !state.youtubeMatchesTrack && state.selectedVideo?.id === ident ? state.selectedVideo : null;
  audio.pause();
  showArtwork();
  title();
  const version = state.youtubeVersion;
  let timeout;
  function fallback(message, code) {
    if (version !== state.youtubeVersion) return;
    clearTimeout(timeout);
    if (code === 101 || code === 150) state.blockedYouTubeId = ident;
    closeYouTube();
    if (state.localVideo) showLocalClip();
    else showArtwork();
    updateLyrics(true);
    if (resumeAudio) playAudio().catch(() => {});
    status(`${message}${Number.isInteger(code) ? ` (YouTube ${code})` : ""}`);
  }
  if (state.youtubePreview && prefetchedLyrics?.id === ident) {
    prefetchedLyrics.result.then(({data}) => {
      if (version !== state.youtubeVersion || !data) return;
      state.previewLines = parseLyrics(data.text);
      updateLyrics(true);
    });
  }
  try {
    status("Загрузка плеера YouTube…");
    const api = await iframeApi();
    if (version !== state.youtubeVersion) return;
    const target = youtubeFrame(ident);
    byId("youtube").replaceWith(target);
    byId("art").hidden = true;
    setVideoMode("youtube");
    timeout = setTimeout(() => fallback("Время ожидания YouTube истекло."), 12000);
    state.youtube = new api.Player(target, {
      events: {
        onReady: event => {
          if (version !== state.youtubeVersion) return;
          clearTimeout(timeout);
          applyMixGain();
          status("Клип готов. Нажмите ▶ на видео.");
        },
        onStateChange: event => {
          if (version !== state.youtubeVersion) return;
          if (event.data === api.PlayerState.ENDED && state.youtubeMatchesTrack) {
              byId("stop").click();
              return;
            }
            state.youtubePlaying = event.data === api.PlayerState.PLAYING;
          updateLyrics(true);
        },
        onPlaybackRateChange: () => { if (version === state.youtubeVersion) updateLyrics(true); },
        onError: event => fallback(youtubeErrors[event.data] || "Не удалось воспроизвести клип.", event.data),
      },
    });
  } catch (error) {
    fallback(error.message);
  }
}

function handler(id, event, callback) {
  byId(id).addEventListener(event, async e => {
    try { await callback(e); }
    catch (error) {
      status(error.message);
      if (byId("sourceDialog").open) byId("sourceStatus").textContent = error.message;
      if (!byId("packsView").hidden) byId("packStatus").textContent = error.message;
    }
  });
}

handler("play", "click", async () => {
  if (state.youtube || state.videoMode === "youtube") {
    closeYouTube();
    if (state.localVideo) showLocalClip();
    else showArtwork();
  }
  if (audio.paused) await playAudio(); else audio.pause();
});
handler("previous", "click", () => seekTo(audio.currentTime - 10));
handler("forward", "click", () => seekTo(audio.currentTime + 10));
handler("seek", "input", () => {
  state.scrubbing = true;
  seekTo(Number(seek.value));
});
handler("seek", "change", () => { state.scrubbing = false; });
for (const event of ["loadedmetadata", "play", "playing", "waiting", "pause", "ended", "seeking", "seeked", "ratechange", "timeupdate"])
  audio.addEventListener(event, () => {
    if (event === "playing" && audio.currentTime < .08) fadeSongIn();
    if (event === "pause") {
      if (fadeBus) {
        fadeBus.gain.cancelScheduledValues(context.currentTime);
        fadeBus.gain.value = 1;
      }
      cancelAnimationFrame(fadeAnimation);
      fadeLevel = 1;
      applyMixGain();
    }
    if (event === "loadedmetadata") {
      if (state.multichannel && byId("status").textContent === uiText("Синхронизация дорожек…")) status("Дорожки готовы");
      startAutomaticLyrics(audio.duration);
      if (!state.track.duration && Number.isFinite(audio.duration)) state.track.duration = audio.duration;
    }
    if (event === "playing") state.waiting = false;
    if (["waiting", "pause", "ended"].includes(event)) state.waiting = true;
    updateTransport(event !== "timeupdate");
    syncLocalVideo(event === "seeked");
  });
audio.addEventListener("error", () => {
  if (!audio.getAttribute("src") || !audio.error) return;
  if (state.multichannel && !offline) {
    audio.pause();
    loadMixer(true);
    status("Не удалось синхронизировать дорожки. Доступен оригинал. Проверьте FFmpeg и свободное место.");
  } else status("Не удалось воспроизвести аудио.");
});
clip.addEventListener("loadedmetadata", () => syncLocalVideo(true));
clip.addEventListener("error", () => { showArtwork(); status("Не удалось воспроизвести видео."); });
setInterval(() => {
  if (state.videoMode === "youtube" ? state.youtubePlaying : !audio.paused && !state.waiting) updateLyrics();
}, 34);
const sceneVideo=byId("previewFrame").querySelector(".scene-background");
sceneVideo.addEventListener("playing",()=>updateLyrics(true));
setInterval(()=>{
  if (!sceneVideo.hidden && !sceneVideo.timelineKey && (audio.paused || state.waiting)) updateLyrics(true);
},500);
handler("stage", "click", () => {
  const stage = window.open("/stage", "RRM-Stage", "popup,width=1000,height=650");
  if (!stage) status("Разрешите открытие окна сцены.");
});

function showWorkspace(packs) {
  document.querySelector(".deck").hidden = packs;
  byId("packsView").hidden = !packs;
  byId("deskTab").setAttribute("aria-pressed", String(!packs));
  byId("packTab").setAttribute("aria-pressed", String(packs));
  if (!packs && state.activeLine >= 0) {
    const line = ui.children[state.activeLine];
    if (line) ui.scrollTop += line.getBoundingClientRect().top - ui.getBoundingClientRect().top - ui.clientHeight * .29;
  }
  if (packs && !offline) refreshPackHistory().catch(() => {});
}

async function refreshPackHistory() {
  const packs = await readJson("/api/packs");
  byId("packHistory").hidden = !packs.length;
  byId("packDownloads").replaceChildren(...packs.map(pack => {
    const row = document.createElement("li");
    const link = document.createElement("a");
    link.href = pack.path;
    link.textContent = `${pack.name} · ${pack.songs} песен`;
    link.download = pack.name + ".zip";
    row.append(link);
    return row;
  }));
}

function addToPack(source, label) {
  if (state.operation === "/api/packs/build") throw Error("Пак уже собирается.");
  if (!packEntries.has(source) && packEntries.size >= 100) throw Error("В пак помещается до 100 треков.");
  packEntries.set(source, label.slice(0, 512));
  byId("packExport").hidden = true;
  renderPack();
  remember();
}

function renderPack() {
  byId("packCount").textContent = packEntries.size;
  byId("packRows").replaceChildren(...Array.from(packEntries, ([source, label]) => {
    const row = document.createElement("li");
    const caption = document.createElement("span");
    caption.textContent = label;
    const pick = document.createElement("button");
    pick.type = "button";
    pick.textContent = packClips.has(source) ? uiText("Клип")+" ✓" : uiText("Выбрать клип");
    pick.title = packClips.get(source)?.label || "Выбрать видео для ZIP";
    pick.onclick = () => openClipPicker(source, label);
    const remove = document.createElement("button");
    remove.type = "button";
    remove.textContent = uiText("Удалить");
    remove.onclick = () => {
      if (state.operation === "/api/packs/build") return;
      packEntries.delete(source);
      packClips.delete(source);
      byId("packExport").hidden = true;
      renderPack();
      remember();
    };
    row.append(caption, pick, remove);
    return row;
  }));
}

const recent = [];
const favorites = [];
const offsets = new Map();
let listMode = "queue", filterMode = "all";
let saveChain = Promise.resolve(), restored = false;
const darkScheme = matchMedia("(prefers-color-scheme: dark)");
let theme = "light";
try { theme = localStorage.getItem("akl-theme") || theme; } catch {}
function setTheme(value) {
  theme = ["light","dark","system"].includes(value) ? value : "light";
  const dark = theme === "dark" || (theme === "system" && darkScheme.matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  byId("appTheme").value = theme;
  try { localStorage.setItem("akl-theme", theme); } catch {}
}
darkScheme.addEventListener("change", () => { if (theme === "system") setTheme(theme); });
setTheme(theme);
function remember() {
  if (offline || !restored) return;
  const snapshot = {queue: [...queue], history: [...recent], favorites: [...favorites],
    offsets: [...offsets], pack: [...packEntries], packClips:[...packClips], name: byId("packName").value,
    scene:{...scene}, language, theme};
  saveChain = saveChain.then(() => post("/api/session", snapshot))
    .catch(() => status("Не удалось сохранить очередь и черновик пака."));
}
function restoreSession(data) {
  const asset = value => typeof value === "string" && /^\/scene\/[a-f0-9]{64}\.(png|jpe?g|webp|mp4|webm)$/.test(value);
  setTheme(data.theme || theme);
  const choice = data.scene || {};
  scene.clock=Date.now();
  scene.intro = typeof choice.intro === "string" ? choice.intro.slice(0,70) : scene.intro;
  scene.logo = asset(choice.logo) ? choice.logo : "";
  scene.side = choice.side === "left" ? "left" : "right";
  if (Array.isArray(choice.backgrounds)) choice.backgrounds.slice(0,30).forEach((value,i)=>{
    if (asset(value)) {
      scene.backgrounds.push(value);
      scene.names.push(String(choice.names?.[i] || value.slice(-12)).slice(0,200));
      scene.durations.push(Number.isFinite(choice.durations?.[i]) ? choice.durations[i] : null);
    }
  });
  language = ["en","tr"].includes(data.language) ? data.language : "ru";
  setLanguage(language);
  for (const [key, list] of [["queue",queue],["favorites",favorites],["history",recent]]) {
    if (Array.isArray(data[key])) list.push(...data[key].filter(id => typeof id === "string" && id.length < 80).slice(0,500));
  }
  if (Array.isArray(data.pack)) for (const pair of data.pack.slice(0,100)) {
    if (Array.isArray(pair) && pair.length === 2 && pair.every(s => typeof s === "string")) packEntries.set(...pair);
  }
  if (Array.isArray(data.packClips)) for (const pair of data.packClips.slice(0,100)) {
    if (Array.isArray(pair) && packEntries.has(pair[0]) && typeof pair[1]?.url === "string")
      packClips.set(...pair);
  }
  if (Array.isArray(data.offsets)) for (const pair of data.offsets) {
    if (Array.isArray(pair) && typeof pair[0] === "string" && Number.isFinite(pair[1]) && Math.abs(pair[1]) <= 30)
      offsets.set(...pair);
  }
  if (typeof data.name === "string") byId("packName").value = data.name;
  updateSceneTiming().catch(()=>{});
  renderPack();
  renderCatalog();
  renderQueue();
  restored = true;
}

const trackId = track => track.demo ? "demo" : track.key;
const tracks = () => [...savedTracks, demoTrack];
function loadSaved(track) {
  setTrack({...track});
  status(state.multichannel ? "Синхронизация дорожек…" : "Оригинал готов");
}

function rowButton(text, callback, title = text) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = text;
  button.title = title;
  button.setAttribute("aria-label", title);
  button.onclick = callback;
  return button;
}

function songRow(track, number, catalog) {
  const row = document.createElement("tr");
  if (trackId(state.track) === trackId(track)) row.className = "selected";
  row.insertCell().textContent = String(number).padStart(2, "0");
  const song = rowButton(track.title, () => loadSaved(track), [track.title, track.pack].filter(Boolean).join(" · "));
  song.className = "song-name";
  row.insertCell().append(song);
  const artist = row.insertCell();
  artist.title = artist.textContent = track.artist || "—";
  row.insertCell().textContent = track.duration ? clock(track.duration) : "—";
  if (catalog) {
    row.insertCell().textContent = track.instrumental && track.vocals ? "●" : "—";
    row.insertCell().textContent = track.localClip ? "▣" : track.is_clip ? "YT" : "—";
  }
  row.insertCell();
  return row;
}
function enqueue(id, position = queue.length) {
  if (queue.length >= 500) return status("В очереди уже 500 песен.");
  queue.splice(position, 0, id);
  switchList("queue");
  byId("queueRows").children[position]?.scrollIntoView({block:"nearest"});
  remember();
}
const dropPanel = document.querySelector(".queue-panel");
const songDragType = "application/x-rrm-song";
let marker;
function clearDrop() {
  marker?.classList.remove("insert-before","insert-after");
  marker = null;
  dropPanel.classList.remove("drop-ready");
}
function dropPosition(event) {
  clearDrop();
  dropPanel.classList.add("drop-ready");
  if (listMode !== "queue") return queue.length;
  marker = event.target.closest("#queueRows tr");
  if (!marker) return queue.length;
  const rect = marker.getBoundingClientRect();
  const after = event.clientY >= rect.top + rect.height / 2;
  marker.classList.add(after ? "insert-after" : "insert-before");
  return marker.sectionRowIndex + Number(after);
}
dropPanel.addEventListener("dragover", event => {
  if (!event.dataTransfer.types.includes(songDragType)) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = "copy";
  dropPosition(event);
});
dropPanel.addEventListener("dragleave", event => {
  if (!dropPanel.contains(event.relatedTarget)) clearDrop();
});
dropPanel.addEventListener("drop", event => {
  const id = event.dataTransfer.getData(songDragType);
  if (!id) return;
  event.preventDefault();
  const position = dropPosition(event);
  clearDrop();
  if (tracks().some(track => trackId(track) === id)) enqueue(id, position);
});
function favorite(id) {
  const index = favorites.indexOf(id);
  if (index >= 0) favorites.splice(index, 1);
  else if (favorites.length < 500) favorites.push(id);
  else return status("В избранном уже 500 песен.");
  renderCatalog();
  renderQueue();
  remember();
}
function renderCatalog() {
  const filter = byId("catalogFilter").value.trim().toLowerCase();
  const rows = tracks().filter(track => String(filterMode === "all" ?
    [track.title,track.artist,track.pack].join(" ") : track[filterMode] || "").toLowerCase().includes(filter));
  byId("catalogCount").textContent = rows.length;
  byId("catalogEmpty").hidden = !!rows.length;
  byId("catalogRows").replaceChildren(...rows.map((track,index) => {
    const row = songRow(track, index + 1, true);
    const id = trackId(track);
    row.draggable = true;
    row.ondragstart = event => {
      event.dataTransfer.setData(songDragType,id);
      event.dataTransfer.effectAllowed = "copy";
      if (listMode !== "queue") switchList("queue");
    };
    row.ondragend = clearDrop;
    const star = rowButton(favorites.includes(id) ? "★" : "☆", () => favorite(id), favorites.includes(id) ? "Убрать из избранного" : "В избранное");
    if (favorites.includes(id)) star.className = "starred";
    const actions = row.lastElementChild;
    if (track.key && !track.demo) actions.append(rowButton("✎",async()=>{
      const dialog=byId("catalogEdit"),target=byId("targetPack");
      let remembered;
      try { remembered=await readJson("/api/catalog/packs"); } catch(e){status(e.message);return;}
      const packs=[...new Set([...remembered,...savedTracks.map(t=>t.pack).filter(Boolean)])].filter(name=>name!==track.pack);
      target.replaceChildren(...packs.map(name=>new Option(name,name)));
      target.hidden=!packs.length;
      dialog.querySelector('[value="move"]').disabled=!packs.length;
      byId("editSongName").textContent=track.title;
      dialog.returnValue="";
      dialog.onclose=async()=>{
        const action=dialog.returnValue;
        if (!["remove","move"].includes(action)) return;
        try {
          await post("/api/catalog/edit",{key:track.key,action,pack:target.value});
          if(action==="remove"){
            if(trackId(state.track)===id) byId("stop").click();
            for(const list of [queue,favorites,recent]) for(let i=list.length-1;i>=0;i--) if(list[i]===id) list.splice(i,1);
            remember();
          }
          await refreshCatalog();
        } catch(e){status(e.message);}
      };
      dialog.showModal();
    },"Редактировать"));
    actions.append(star, rowButton("＋", () => enqueue(id), "В очередь"));
    if (!track.demo) actions.append(rowButton("Пак", () => {
      try {
        addToPack(track.key, [track.artist, track.title].filter(Boolean).join(" — "));
        status("В паке: " + packEntries.size + " · " + track.title);
      } catch (error) { status(error.message); }
    }, "В пак"));
    return row;
  }));
}

function renderQueue() {
  const library = new Map(tracks().map(track => [trackId(track), track]));
  const lists = {queue, history: recent, favorites};
  for (const [name, ids] of Object.entries(lists)) byId(name + "Count").textContent = ids.length;
  byId("nextSong").disabled = !queue.length;
  byId("queueActions").textContent = uiText(listMode === "queue" ? "Порядок" : "Действия");
  const list = lists[listMode];
  byId("queueEmpty").textContent = uiText({queue:"Перетащите сюда песню из каталога или нажмите «＋».",
    history:"Здесь появятся исполненные песни.", favorites:"Отметьте песню звёздочкой в каталоге."}[listMode]);
  byId("queueEmpty").hidden = !!list.length;
  byId("queueRows").replaceChildren(...list.map((id,index) => {
    const track = library.get(id);
    const row = songRow(track || {title:"Файл недоступен",key:id}, index+1, false);
    if (!track) row.querySelector("button").disabled = true;
    const actions = row.lastElementChild;
    function move(step) {
      list.splice(index,1);
      if (step) list.splice(index+step,0,id);
      renderQueue();
      remember();
    }
    if (listMode === "queue") {
      const up = rowButton("▲", () => move(-1), "Выше");
      const down = rowButton("▼", () => move(1), "Ниже");
      up.disabled = index === 0;
      down.disabled = index === list.length-1;
      actions.append(up,down,rowButton("✕", () => move(0), "Убрать"));
    } else {
      if (track) actions.append(rowButton("＋", () => enqueue(id), "В очередь"));
      actions.append(rowButton("✕", () => listMode === "favorites" ? favorite(id) : move(0), "Убрать"));
    }
    return row;
  }));
}
function switchList(mode) {
  listMode = mode;
  for (const button of document.querySelectorAll("[data-list]"))
    button.setAttribute("aria-pressed", String(mode === button.dataset.list));
  renderQueue();
}
for (const button of document.querySelectorAll("[data-list]"))
  button.onclick = () => switchList(button.dataset.list);
for (const button of document.querySelectorAll("[data-filter]")) button.onclick = () => {
  filterMode = button.dataset.filter;
  for (const other of document.querySelectorAll("[data-filter]")) other.setAttribute("aria-pressed", String(button === other));
  renderCatalog();
};
audio.addEventListener("playing", () => {
  const id = trackId(state.track);
  if (!id || recent[0] === id) return;
  recent.unshift(id);
  if (recent.length > 100) recent.pop();
  renderQueue();
  remember();
});
async function refreshCatalog() {
  savedTracks = await readJson("/api/library");
  renderCatalog();
  renderQueue();
}

handler("nextSong", "click", async () => {
  if (!queue.length) return;
  const track = tracks().find(item => trackId(item) === queue[0]);
  if (!track) throw Error("Песня недоступна. Уберите её из очереди.");
  loadSaved(track);
  const revision = state.revision;
  await playAudio();
  if (state.revision !== revision) return;
  if (queue[0] === trackId(track)) queue.shift();
  renderQueue();
  remember();
});
audio.addEventListener("ended", () => { if (audio.ended) byId("stop").click(); });
handler("stop", "click", () => {
  setTrack({title:"", artist:""});
  clearInterval(meterTimer);
  meterTimer = null;
  drawMeters(true);
  byId("library").value = "";
  status("Песня не выбрана");
});
handler("expand", "click", () => document.fullscreenElement ? document.exitFullscreen() : byId("visual").requestFullscreen());
handler("offset", "click", () => setOffset(0));
handler("packName", "input", () => { byId("packExport").hidden = true; remember(); });
const interfaceLabels = new Map([
  ["Тема","Theme","Tema"],["Светлая","Light","Açık"],["Тёмная","Dark","Koyu"],["Как в системе","System","Sistem"],
  ["МИНУС","Backing","Altyapı"],["МИНУСОВКА","Backing","Altyapı"],["КАРАОКЕ","Backing","Altyapı"],["ОРИГИНАЛ","Original","Orijinal"],["ВОКАЛ","Vocals","Vokal"],["МИКС","Mix","Miks"],["Текст не найден.","No lyrics found.","Şarkı sözü bulunamadı."],
  ["Пульт","Console","Konsol"],["Паки","Packs","Paketler"],
  ["＋ Добавить песню","＋ Add song","＋ Şarkı ekle"],["Второй экран","Second screen","İkinci ekran"],
  ["Настройки","Settings","Ayarlar"],["Суфлёр","Lyrics","Şarkı sözleri"],
  ["Найти текст","Find lyrics","Şarkı sözü bul"],["Текст из файла","Import lyrics","Söz dosyası"],
  ["Оригинал","Original","Orijinal"],["Минус","Instrumental","Enstrümantal"],["Вокал","Vocals","Vokal"],
  ["Мастер","Master","Ana ses"],["Видео","Video","Video"],["Предпросмотр","Preview","Önizleme"],
  ["＋ Видео","＋ Video","＋ Video"],["↓ Скачать","↓ Download","↓ İndir"],
  ["Каталог","Library","Katalog"],["Очередь","Queue","Sıra"],["История","History","Geçmiş"],["Избранное","Favorites","Favoriler"],
  ["Готово","Ready","Hazır"],["Отмена","Cancel","İptal"],["Обработка","Processing","İşleme"],
  ["Создание пака","Build a pack","Paket oluştur"],["Импорт ZIP","Import ZIP","ZIP içe aktar"],
  ["Название пака","Pack name","Paket adı"],["Ссылки на YouTube","YouTube links","YouTube bağlantıları"],
  ["Добавить ссылки","Add links","Bağlantıları ekle"],["Найти песню","Find song","Şarkı bul"],
  ["Добавить плейлист","Add playlist","Çalma listesi ekle"],["Состав пака","Pack contents","Paket içeriği"],
  ["Готовые ZIP","Saved ZIP files","Hazır ZIP dosyaları"],["Собрать пак","Build pack","Paketi oluştur"],
  ["Скачать ZIP","Download ZIP","ZIP indir"],["Закрыть","Close","Kapat"],
  ["Поиск на YouTube","Search YouTube","YouTube'da ara"],["Добавить песню","Add song","Şarkı ekle"],
  ["Выбрать аудиофайл","Choose audio file","Ses dosyası seç"],["Ссылка YouTube","YouTube link","YouTube bağlantısı"],
  ["Найти","Search","Ara"],["Загрузить аудио","Download audio","Sesi indir"],["Сохранённые песни","Saved songs","Kayıtlı şarkılar"],
  ["Настройки AKL","AKL Settings","AKL Ayarları"],["Подпись на заставке песни","Song intro label","Şarkı açılış yazısı"],
  ["Фон сцены","Stage background","Sahne arka planı"],["Фото","Photo","Fotoğraf"],["Добавить видео","Add video","Video ekle"],
  ["Вернуть стандартный фон","Restore default background","Varsayılan arka plan"],
  ["Логотип","Logo","Logo"],["Загрузить логотип","Upload logo","Logo yükle"],["Убрать логотип","Remove logo","Logoyu kaldır"],
  ["Верхний правый угол","Top right","Sağ üst"],["Верхний левый угол","Top left","Sol üst"],
  ["Обновления и ускорение","Updates and acceleration","Güncellemeler ve hızlandırma"],
  ["Проверить обновления","Check for updates","Güncellemeleri denetle"],
  ["Обновить yt-dlp и FFmpeg","Update yt-dlp and FFmpeg","yt-dlp ve FFmpeg'i güncelle"],
  ["Установить NVIDIA CUDA","Install NVIDIA CUDA","NVIDIA CUDA kur"],
  ["Установить и проверить DirectML","Install and verify DirectML","DirectML kur ve doğrula"],
  ["Номер адаптера DirectML","DirectML adapter number","DirectML bağdaştırıcı numarası"],
  ["Установить новую версию AKL","Install new AKL version","Yeni AKL sürümünü kur"],
  ["Запустите новую версию из этой папки.","Launch the new version from this folder.","Yeni sürümü bu klasörden başlatın."],
  ["GitHub-репозиторий не настроен.","GitHub repository is not configured.","GitHub deposu yapılandırılmadı."],
  ["Установлена актуальная версия.","Up to date.","Sürüm güncel."],
  ["Доступна новая версия.","New version available.","Yeni sürüm mevcut."],
  ["У релиза нет проверяемого ZIP.","The release has no verifiable ZIP.","Sürümde doğrulanabilir ZIP yok."],
  ["Не удалось проверить релиз.","Could not check the release.","Sürüm denetlenemedi."],
  ["NVIDIA CUDA · нужна установка","NVIDIA CUDA · installation needed","NVIDIA CUDA · kurulum gerekli"],
  ["DirectML · нужна установка","DirectML · installation needed","DirectML · kurulum gerekli"],
  ["DirectML проверен и готов к работе.","DirectML is verified and ready.","DirectML doğrulandı ve kullanıma hazır."],
  ["Проверка…","Checking…","Denetleniyor…"],
  ["Установка…","Installing…","Kuruluyor…"],
  ["Установка завершена. Перезапустите AKL.","Installation complete. Restart AKL.","Kurulum tamamlandı. AKL'yi yeniden başlatın."],
  ["СТОП","STOP","DUR"],["Поиск…","Searching…","Aranıyor…"],
  ["Выберите песню.","Select a song.","Bir şarkı seçin."],
  ["Выберите запись.","Select a match.","Bir eşleşme seçin."],
  ["Подходящих таймкодов нет.","No matching timed lyrics.","Eşleşen zamanlı söz bulunamadı."],
  ["Введите название песни.","Enter a song title.","Şarkı adını girin."],
  ["Ничего не найдено. Измените запрос.","No results. Try a different query.","Sonuç bulunamadı. Başka bir arama deneyin."],
  ["Поиск текста…","Looking up lyrics…","Şarkı sözleri aranıyor…"],
  ["Поиск записи…","Looking up the track…","Parça aranıyor…"],
  ["Поиск обложек…","Searching for artwork…","Kapaklar aranıyor…"],
  ["Обложки не найдены.","No artwork found.","Kapak bulunamadı."],
  ["Нажмите на нужную обложку.","Select an artwork.","Bir kapak seçin."],
  ["Нажмите на нужное видео.","Select a video.","Bir video seçin."],
  ["Дождитесь окончания задачи.","Wait for the current task to finish.","Mevcut işlemin tamamlanmasını bekleyin."],
  ["Задача отменена.","Task canceled.","İşlem iptal edildi."],
  ["Читаем плейлист…","Reading playlist…","Çalma listesi okunuyor…"],
  ["Проверяем и импортируем ZIP…","Checking and importing ZIP…","ZIP doğrulanıyor ve içe aktarılıyor…"],
  ["Дорожки готовы","Stems ready","Ses kanalları hazır"],
  ["Синхронизация дорожек…","Syncing audio stems…","Ses kanalları eşitleniyor…"],
  ["Режим работы","Workspace","Çalışma alanı"],
  ["Микшер и воспроизведение","Mixer and playback","Mikser ve oynatma"],
  ["Текст с таймкодами","Timed lyrics","Zamanlı şarkı sözleri"],
  ["Оригинал · включить звук","Original sound toggle","Orijinal sesi aç veya kapat"],
  ["Минус · включить звук","Instrumental sound toggle","Enstrümantal sesi aç veya kapat"],
  ["Вокал · включить звук","Vocals sound toggle","Vokal sesini aç veya kapat"],
  ["Видео · звук","Video sound toggle","Video sesini aç veya kapat"],
  ["Мастер · включить звук","Master sound toggle","Ana sesi aç veya kapat"],
  ["Для чистой подсказки оставьте минус на 100% и оригинал на 0%. Поднимайте вокал от 0 до 100%.","For a clean guide vocal, keep Instrumental at 100% and Original at 0%. Raise Vocals to taste.","Temiz rehber vokal için Enstrümantal %100, Orijinal %0 olmalı. Vokal seviyesini artırın."],
  ["Текст раньше","Lyrics earlier","Sözleri öne al"],["Текст позже","Lyrics later","Sözleri geciktir"],
  ["Сбросить сдвиг","Reset offset","Gecikmeyi sıfırla"],["Изменить обложку","Change artwork","Kapağı değiştir"],
  ["Позиция","Playback position","Oynatma konumu"],
  ["Назад на 10 секунд","Back 10 seconds","10 saniye geri"],["Вперёд на 10 секунд","Forward 10 seconds","10 saniye ileri"],
  ["Воспроизвести","Play","Oynat"],["Пауза","Pause","Duraklat"],["Стоп","Stop","Durdur"],
  ["Следующая песня в очереди","Next song in queue","Sıradaki şarkı"],
  ["Следующая песня","Next song","Sonraki şarkı"],["Предпросмотр второго экрана","Stage preview","Sahne önizlemesi"],
  ["Скачать клип для выбранной песни","Download video for this song","Bu şarkının klibini indir"],
  ["Увеличить предпросмотр","Expand preview","Önizlemeyi büyüt"],
  ["Поиск по каталогу","Search library","Katalogda ara"],["Поиск песен","Search songs","Şarkı ara"],
  ["Очередь выступлений","Performance queue","Performans sırası"],
  ["По одной ссылке на строку","One link per line","Her satıra bir bağlantı"],
  ["Ссылка на плейлист","Playlist link","Çalma listesi bağlantısı"],
  ["Поиск клипов на YouTube","Search YouTube videos","YouTube klipleri ara"],
  ["Исполнитель и название песни","Artist and song title","Sanatçı ve şarkı adı"],
  ["Название или исполнитель","Title or artist","Şarkı adı veya sanatçı"],
  ["Положение логотипа","Logo position","Logo konumu"],
  ["Закрыть превью","Close preview","Önizlemeyi kapat"],
  ["Apple Music или Spotify","Apple Music or Spotify","Apple Music veya Spotify"],
  ["Пример ссылки Spotify","Example Spotify link","Spotify bağlantı örneği"],
  ["Источник текста","Lyrics provider","Şarkı sözü kaynağı"],
  ["Ссылка на песню в Unison или YouTube","Unison or YouTube song link","Unison veya YouTube şarkı bağlantısı"],
  ["Сохранить шрифт Satoshi для офлайна","Save Satoshi for offline use","Satoshi'yi çevrimdışı kullanım için kaydet"],
  ["Шрифт сохранён. Перезапустите AKL.","Font saved. Restart AKL.","Yazı tipi kaydedildi. AKL'yi yeniden başlatın."],
  ["Downloading the Satoshi font","Downloading Satoshi…","Satoshi indiriliyor…"],
  ["Неизвестный исполнитель","Unknown artist","Bilinmeyen sanatçı"],
  ["Действия","Actions","İşlemler"],
  ["Перетащите сюда песню из каталога или нажмите «＋».","Drag a song here or click ＋.","Bir şarkıyı buraya sürükleyin veya ＋ düğmesine basın."],
  ["Здесь появятся исполненные песни.","Played songs appear here.","Çalınan şarkılar burada görünür."],
  ["Отметьте песню звёздочкой в каталоге.","Star a song in the library.","Katalogda bir şarkıyı yıldızlayın."],
  ["Выбрано","Selected","Seçildi"],
  ["Поиск на YouTube…","Searching YouTube…","YouTube'da aranıyor…"],
  ["Выберите песню","Select a song","Şarkı seçin"],
  ["Компоненты для импорта установлены.","Import components are installed.","İçe aktarma bileşenleri kurulu."],
  ["Не установлено","Missing","Kurulu değil"],
  ["Обложка сохранена для этой песни.","Artwork saved for this song.","Bu şarkının kapağı kaydedildi."],
  ["Сохраняем обложку…","Saving artwork…","Kapak kaydediliyor…"],
  ["Ищем обложку…","Looking up artwork…","Kapak aranıyor…"],
  ["Для Vimeo и Dailymotion просмотр доступен на сайте.","Preview Vimeo and Dailymotion on their website.","Vimeo ve Dailymotion önizlemesini kendi sitelerinde açın."],
  ["Найдите клип или вставьте ссылку ниже.","Search for a video or paste a link below.","Klip arayın veya aşağıya bağlantı yapıştırın."],
  ["Видео скачается при сборке ZIP. Клип в каталоге останется прежним.","The selected video will be downloaded for this ZIP.","Seçilen video bu ZIP için indirilecek."],
  ["Не найдено на YouTube","No YouTube match","YouTube'da bulunamadı"],
  ["Добавлено","Added","Eklenen"],
  ["доступная часть Spotify","public Spotify preview","Spotify herkese açık önizlemesi"],
  ["Добавьте песни и подтвердите разрешение на перенос материалов.","Add songs and confirm your permission to transfer the media.","Şarkı ekleyin ve medyayı aktarma izninizi onaylayın."],
  ["По словам","Word timed","Kelime zamanlı"],
  ["По строкам","Line timed","Satır zamanlı"],
  ["Строк","Lines","Satır"],
  ["Поиск текста","Find lyrics","Şarkı sözü ara"],["Песня","Song","Şarkı"],["Исполнитель","Artist","Sanatçı"],
  ["Название песни","Song title","Şarkı adı"],["Время","Time","Süre"],["Порядок","Order","Sıra"],
  ["Сдвиг текста","Lyrics offset","Söz gecikmesi"],["Разделить вокал","Separate vocals","Vokali ayır"],
  ["КАРАОКЕ","KARAOKE","KARAOKE"],["Караоке","Karaoke","Karaoke"],["Источник","Source","Kaynak"],
  ["Клип","Video","Klip"],["Все","All","Tümü"],["Название","Title","Ad"],["Добавить","Add","Ekle"],
  ["Совпадений нет","No matches","Sonuç bulunamadı"],["ПО СЛОВАМ","WORD SYNC","KELİME ZAMANLI"],
  ["ПО СТРОКАМ","LINE SYNC","SATIR ZAMANLI"],["БЕЗ ТЕКСТА","NO LYRICS","SÖZ YOK"],
  ["У меня есть разрешение на скачивание и перенос этих материалов.","I have permission to download and transfer this media.","Bu medyayı indirme ve aktarma iznim var."],
  ["Ссылка на YouTube, Vimeo или Dailymotion","YouTube, Vimeo or Dailymotion link","YouTube, Vimeo veya Dailymotion bağlantısı"],
  ["▶ Превью по ссылке","▶ Preview link","▶ Bağlantıyı önizle"],
  ["AKL сохранит MP4 со звуком до 720p. Громкость регулируется ползунком «Видео».","AKL saves MP4 with sound, up to 720p. Use the Video fader for volume.","AKL videoyu sesli MP4 olarak en fazla 720p kaydeder. Ses için Video sürgüsünü kullanın."],
  ["Заменить сохранённое видео этой песни.","Replace the saved video for this song.","Bu şarkının kayıtlı videosunu değiştir."],
  ["Сервис и правообладатель разрешают мне скачать и использовать этот клип.","The service and rights holder permit me to download and use this video.","Hizmet ve hak sahibi bu videoyu indirmeme ve kullanmama izin veriyor."],
  ["Скачать и прикрепить","Download and attach","İndir ve ekle"],["Выбрать для пака","Use for pack","Paket için seç"],
  ["Вернуть исходное видео","Restore original video","Orijinal videoyu geri yükle"],
  ["Настройки песни","Song settings","Şarkı ayarları"],["Выбрать обложку","Choose artwork","Kapak seç"],
  ["Из YouTube","From YouTube","YouTube'dan"],["Поиск обложки альбома","Find album artwork","Albüm kapağı ara"],
  ["Найти варианты","Find artwork","Seçenekleri bul"],["Открыть клип","Open video","Klibi aç"],["В пак","Add to pack","Pakete ekle"],
  ["У меня есть разрешение на скачивание этого аудио с YouTube.","I have permission to download this audio from YouTube.","Bu sesi YouTube'dan indirme iznim var."],
  ["Настройка YouTube","YouTube setup","YouTube kurulumu"],["Запустите","Run","Çalıştırın"],
  ["в папке приложения и заново откройте это окно.","from the app folder and reopen this window.","ve bu pencereyi yeniden açın."],
  ["Открыть на сайте ↗","Open on website ↗","Sitesinde aç ↗"],
  ["Ссылка на песню для AMLL (необязательно)","Track link for AMLL (optional)","AMLL şarkı bağlantısı (isteğe bağlı)"],
  ["Оставьте ссылку пустой для поиска в AMLL по названию и исполнителю. Если вставить ссылку, поиск идёт только по ID песни. Длительность не сверяется. Найденный текст заменит текущий.","Leave the link empty to search AMLL by title and artist. A link searches by track ID. Check the recording before replacing the current lyrics.","AMLL'de şarkı ve sanatçı adına göre aramak için bağlantıyı boş bırakın. Bağlantı girilirse parça kimliğiyle aranır. Sözleri değiştirmeden önce kaydı kontrol edin."],
  ["Пример ссылки · Винтаж — Ева","Sample link · Vintazh — Eva","Örnek bağlantı · Vintazh — Eva"],
  ["Удалить","Remove","Kaldır"],
  ["По словам · AMLL","Word timing · AMLL","Kelime zamanlaması · AMLL"],
  ["По строкам · LRCLIB","Search · LRCLIB","Ara · LRCLIB"],
  ["Выбрать клип","Choose video","Klip seç"],["Найти на YouTube","Search YouTube","YouTube'da ara"],
  ["Превью по ссылке","Preview link","Bağlantıyı önizle"],["Выбрать","Select","Seç"]
].map(([ru,en,tr])=>[ru,[en,tr]]));
const translatedNodes=[];
const translatedAttrs=[];
let localeScanned=false;
function uiText(source) {
  if (language==="ru") return source;
  return interfaceLabels.get(source)?.[language==="tr" ? 1 : 0] || source;
}
function setLanguage(lang) {
  if (!localeScanned) {
    const walker=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);
    for (let node=walker.nextNode(); node; node=walker.nextNode()) {
      if (node.parentElement.closest("script,style")) continue;
      const source=node.textContent.trim();
      if (interfaceLabels.has(source)) translatedNodes.push([node,source]);
    }
    for (const elem of document.querySelectorAll("[title],[aria-label],[placeholder]")) {
      for (const attr of ["title","aria-label","placeholder"]) {
        const source=elem.getAttribute(attr);
        if (interfaceLabels.has(source)) translatedAttrs.push([elem,attr,source]);
      }
    }
    localeScanned=true;
  }
  for (const [node, ru] of translatedNodes) {
    if (node.parentNode) node.textContent=lang==="ru" ? ru : interfaceLabels.get(ru)[lang==="tr" ? 1 : 0];
  }
  document.documentElement.lang=lang;
  applyMixGain(true);
  if (byId("status").dataset.source) status(byId("status").dataset.source);
  if (byId("lyricsStatus").dataset.source) lyricsStatus(byId("lyricsStatus").dataset.source);
  for (const [elem,attr,source] of translatedAttrs) elem.setAttribute(attr,uiText(source));
  renderPack();
  renderQueue();
  title();
  if (!offline) refreshDeviceOptions().catch(() => {});
}
async function updateSceneTiming() {
  if (offline || !scene.backgrounds.some((url,index)=>/\.(mp4|webm)$/.test(url) && !scene.durations[index])) return;
  const signature=scene.backgrounds.join("|");
  const {durations}=await post("/api/scene/timing",{urls:scene.backgrounds});
  if (scene.backgrounds.join("|")!==signature || !durations.every(Boolean)) return;
  scene.durations=durations;
  sceneChanged(true);
}
function sceneChanged(restart=false) {
  if (restart) scene.clock=Date.now();
  updateLyrics(true);
  remember();
  renderSceneList();
}
function renderSceneList() {
  byId("sceneList").replaceChildren(...scene.backgrounds.map((url, index) => {
    const row = document.createElement("li");
    row.textContent = scene.names[index] || url;
    for (const [label, delta, accessible] of [["↑",-1,"Выше"],["↓",1,"Ниже"],["×",0,"Удалить"]]) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = label;
      button.setAttribute("aria-label", accessible);
      button.disabled = !!delta && !scene.backgrounds[index+delta];
      button.onclick = () => {
        for (const list of [scene.backgrounds, scene.names, scene.durations]) {
          const value = list.splice(index, 1)[0];
          if (delta) list.splice(index+delta, 0, value);
        }
        sceneChanged(true);
      };
      row.append(button);
    }
    return row;
  }));
}
handler("openSettings","click",()=>{
  byId("introText").value=scene.intro;
  byId("sceneSide").value=scene.side;
  byId("appLanguage").value=language;
  renderSceneList();
  byId("settingsDialog").showModal();
});
handler("introText","change",e=>{scene.intro=e.target.value;sceneChanged();});
handler("sceneSide","change",e=>{scene.side=e.target.value;sceneChanged();});
handler("appTheme","change",e=>{setTheme(e.target.value);remember();});
handler("appLanguage","change",e=>{language=e.target.value;setLanguage(language);remember();});
handler("resetScene","click",()=>{scene.backgrounds=[];scene.names=[];scene.durations=[];sceneChanged(true);});
handler("clearLogo","click",()=>{scene.logo="";sceneChanged();});
if (!offline) fetch("/api/youtube-browser").then(r=>r.json()).then(data=>{byId("youtubeBrowser").value=data.browser || "";}).catch(()=>{});
handler("youtubeBrowser","change",async e=>{
  try { await post("/api/youtube-browser",{browser:e.target.value}); }
  catch(error) { byId("settingsStatus").textContent=error.message; }
});
for (const id of ["scenePhoto","sceneMovies","sceneLogo"]) handler(id,"change",async e=>{
  const files=[...e.target.files];
  e.target.value="";
  if (!files.length) return;
  const controls=["scenePhoto","sceneMovies","sceneLogo","resetScene","clearLogo"];
  controls.forEach(key=>byId(key).disabled=true);
  const message=byId("settingsStatus");
  try {
    if (files.length + (id==="sceneMovies" && scene.backgrounds.every(url=>/\.(mp4|webm)$/.test(url)) ? scene.backgrounds.length : 0)>30)
      throw Error("До 30 фоновых видео.");
    const urls=[], durations=[];
    for (const file of files) {
      message.textContent=file.name;
      const result=await readJson("/api/scene/file",{method:"POST",body:file,
        headers:{"X-Extension":file.name.slice(file.name.lastIndexOf(".")),"X-Karaoke":"1"}});
      urls.push(result.url);
      durations.push(result.duration);
    }
    if (id==="sceneLogo") scene.logo=urls[0];
    else {
      if (id==="scenePhoto" || scene.backgrounds.some(url=>!/\.(mp4|webm)$/.test(url))) {
        scene.backgrounds=[];
        scene.names=[];
        scene.durations=[];
      }
      scene.backgrounds.push(...urls);
      scene.names.push(...files.map(file=>file.name));
      scene.durations.push(...durations);
    }
    sceneChanged(id!=="sceneLogo");
    message.textContent="";
  } catch(error) { message.textContent=error.message; }
  finally { controls.forEach(key=>byId(key).disabled=false); }
});
for (const [id,kind] of [["installTools","tools"],["installCuda","cuda"],["installAkl","app"],
  ["installDirectml","directml"]]) handler(id,"click",async()=>{
  const output=byId("settingsStatus");
  try {
    const adapter=byId("directmlAdapter");
    if (kind==="directml" && !adapter.reportValidity()) return;
    output.textContent=uiText("Установка…");
    const result=await job("/api/update/install",{kind,adapter:Number(adapter.value)});
    output.textContent=result.launcher
      ? uiText("Запустите новую версию из этой папки.")+" "+result.launcher
      : uiText(kind==="directml" ? "DirectML проверен и готов к работе." : "Установка завершена. Перезапустите AKL.");
    if (kind==="directml") await refreshDeviceOptions();
  } catch(error) { output.textContent=error.message; }
});
handler("checkUpdates","click",async()=>{
  const output=byId("updateList");
  output.textContent=uiText("Проверка…");
  byId("installAkl").hidden=true;
  try {
    const result=await post("/api/update/check",{});
    byId("directmlAdapters").replaceChildren(...result.adapters.map(gpu=>new Option(gpu.name,gpu.index)));
    const app=result.app;
    const states={
      unconfigured:"GitHub-репозиторий не настроен.",
      current:"Установлена актуальная версия.",
      available:"Доступна новая версия.",
      "no-package":"У релиза нет проверяемого ZIP.",
    };
    const info=["AKL",app.current,uiText(states[app.state] || "Не удалось проверить релиз."),app.latest || app.message].filter(Boolean).join(" · ");
    byId("installAkl").hidden=app.state!=="available";
    const adapters=result.adapters.map(gpu=>"GPU "+gpu.index+" · "+gpu.name);
    output.replaceChildren(...[info,...result.items,...adapters].map(item=>{
      const line=document.createElement("p");
      line.textContent=item;
      return line;
    }));
  } catch(error) { output.textContent=error.message; }
});
function wallClock() {
  byId("wallClock").textContent = new Date().toLocaleTimeString("ru-RU", {hour:"2-digit", minute:"2-digit"});
}
wallClock();
setInterval(wallClock,10000);
handler("deskTab", "click", () => showWorkspace(false));
handler("packTab", "click", () => showWorkspace(true));
handler("packSearch", "click", () => byId("open").click());
handler("playlistImport","click",async()=>{
  const url=byId("playlistUrl").value.trim();
  const capacity=100-packEntries.size;
  const box=byId("packStatus");
  if (!url || !capacity) return;
  byId("playlistImport").disabled=true;
  try {
    box.textContent=uiText("Читаем плейлист…");
    const result=await job("/api/packs/playlist",{url,limit:capacity});
    let count=0;
    for (const track of result.tracks) {
      const source="https://www.youtube.com/watch?v="+track.id;
      if (packEntries.has(source) || packEntries.size>=100) continue;
      packEntries.set(source,track.title);
      count++;
    }
    if (count) {
      renderPack();
      remember();
      byId("packExport").hidden=true;
    }
    box.textContent=uiText("Добавлено")+": "+count+(result.publicPreview ? " · "+uiText("доступная часть Spotify") : "");
    byId("packErrors").replaceChildren(...result.skipped.map(label=>{
      const entry=document.createElement("li");
      entry.textContent=uiText("Не найдено на YouTube")+" · "+label;
      return entry;
    }));
  } catch(error) { box.textContent=error.message; }
  finally { byId("playlistImport").disabled=false; }
});
handler("catalogFilter", "input", renderCatalog);
handler("packAdd", "click", () => {
  const links = byId("packLines").value.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
  if (state.operation === "/api/packs/build") throw Error("Пак уже собирается.");
  const additions = links.map(url => ["https://www.youtube.com/watch?v=" + youtubeId(url), url.slice(0,512)]);
  if (new Map([...packEntries, ...additions]).size > 100) throw Error("В пак помещается до 100 треков.");
  for (const pair of additions) packEntries.set(...pair);
  byId("packExport").hidden = true;
  renderPack();
  remember();
  byId("packLines").value = "";
});
handler("selectionToPack", "click", () => {
  const ident = youtubeId(byId("url").value.trim());
  const track = state.selectedVideo?.id === ident ? state.selectedVideo : null;
  const url = "https://www.youtube.com/watch?v=" + ident;
  addToPack(url, track ? [track.artist, track.title].filter(Boolean).join(" — ") : url);
  byId("sourceDialog").close();
  showWorkspace(true);
});
handler("packBuild", "click", async () => {
  if (state.operation) throw Error("Дождитесь окончания текущей задачи.");
  if (!packEntries.size || !byId("packPermission").checked) {
    byId("packStatus").textContent = uiText("Добавьте песни и подтвердите разрешение на перенос материалов.");
    return;
  }
  byId("packExport").hidden = true;
  byId("packErrors").replaceChildren();
  byId("packName").disabled = true;
  const name = byId("packName").value.trim() || "Karaoke Pack";
  try {
    await saveChain;
    const result = await job("/api/packs/build", {name, entries: Array.from(packEntries.keys()),
      clips:Object.fromEntries([...packClips].map(([key,value])=>[key,value.url])),
      permission: true, device: byId("device").value});
    for (const failure of result.failures) {
      const row = document.createElement("li");
      row.textContent = `${packEntries.get(failure.source) || failure.source} — ${failure.error}`;
      byId("packErrors").append(row);
    }
    const link = byId("packExport");
    if (result.pack) { link.href = result.pack; link.download = name + ".zip"; link.hidden = false; }
    byId("packStatus").textContent = result.pack ? `Пак готов. Песен: ${result.prepared}.` :
      `Готово ${result.prepared} из ${packEntries.size}. Исправьте ошибки и повторите сборку.`;
    status(byId("packStatus").textContent);
    refreshCatalog().catch(() => {});
    if (result.pack) refreshPackHistory().catch(() => {});
  } catch (error) { byId("packStatus").textContent = error.message; }
  finally { byId("packName").disabled = false; }
});
handler("packImport", "change", async event => {
  const file = event.target.files[0];
  event.target.value = "";
  if (!file) return;
  if (state.operation) throw Error("Дождитесь окончания текущей задачи.");
  state.operation = "pack-import";
  byId("packStatus").textContent = uiText("Проверяем и импортируем ZIP…");
  try {
    const result = await readJson("/api/packs/import", {method: "POST", body: file,
      headers: {"X-Karaoke": "1", "Content-Type": "application/zip"}});
    byId("packStatus").textContent = `${result.name} — в каталоге ${result.songs} песен. Добавлено: ${result.imported}.`;
    await refreshCatalog();
  } catch (error) { byId("packStatus").textContent = error.message; }
  finally { state.operation = null; }
});

handler("open", "click", async () => {
  byId("sourceStatus").textContent = "";
  byId("sourceDialog").showModal();
  if (offline) return;
  const [tracks, tools] = await Promise.all([readJson("/api/library"), readJson("/api/status")]);
  savedTracks = tracks;
  renderCatalog();
  const select = byId("library");
  select.replaceChildren(new Option(uiText("Выберите песню"), ""), ...savedTracks.map(track =>
    new Option([track.artist, track.title].filter(Boolean).join(" – ") +
      (track.instrumental ? " · минус готов" : ""), track.key)));
  byId("libraryField").hidden = !savedTracks.length;
  const missing = Object.entries({"yt-dlp": tools.download, FFmpeg: tools.ffmpeg,
    FFprobe: tools.ffprobe, "Node.js / Deno": tools.runtime}).filter(([, found]) => !found).map(([name]) => name);
  byId("toolStatus").textContent = missing.length ? uiText("Не установлено")+": "+missing.join(", ") : uiText("Компоненты для импорта установлены.");
  byId("youtubeSetup").open = missing.length > 0;
});
const mediaPreview = byId("mediaPreview");
let previewParent;
function previewMedia(parent, url, name, choose) {
  if (!parent.open || mediaPreview.open) return;
  previewParent = parent;
  byId("previewHost").replaceChildren();
  byId("previewName").textContent = name || url;
  byId("previewExternal").href = url;
  byId("previewChoose").hidden = !choose;
  byId("previewChoose").onclick = () => {
    mediaPreview.close();
    if (parent.open && choose?.isConnected) choose.click();
  };
  if (new URL(url).hostname === "www.youtube.com") {
    const frame = document.createElement("iframe");
    frame.title = "Превью YouTube";
    frame.referrerPolicy = "strict-origin-when-cross-origin";
    frame.allow = "encrypted-media; fullscreen";
    frame.src = "https://www.youtube.com/embed/" + youtubeId(url) + "?playsinline=1&rel=0";
    byId("previewHost").append(frame);
    byId("previewNote").textContent = "Нажмите ▶ для просмотра. Звук идёт на системный выход вне микшера RRM. Если ролик не играет, откройте его на сайте.";
  } else {
    byId("previewNote").textContent = uiText("Для Vimeo и Dailymotion просмотр доступен на сайте.");
  }
  mediaPreview.showModal();
}
mediaPreview.addEventListener("close",()=>{
  if (mediaPreview.open) return;
  byId("previewHost").replaceChildren();
  byId("previewChoose").onclick=null;
  previewParent=null;
});
byId("previewExternal").onclick=()=>byId("previewHost").replaceChildren();
for (const [dialog,button,input,hint] of [
  ["sourceDialog","previewSongLink","url","sourceStatus"],
  ["clipDialog","previewClipLink","clipSource","clipHint"]
]) {
  const parent=byId(dialog);
  parent.addEventListener("close",()=>{ if (previewParent===parent) mediaPreview.close(); });
  handler(button,"click",async()=>{
    const value=byId(input).value.trim();
    if (!value) return byId(hint).textContent="Выберите результат поиска или вставьте ссылку.";
    try {
      const url=input==="url" ? "https://www.youtube.com/watch?v="+youtubeId(value)
        : (await post("/api/clip/source",{url:value})).url;
      if (value===byId(input).value.trim()) previewMedia(parent,url);
    } catch(e) { byId(hint).textContent=e.message; }
  });
}
function mediaRow(row,track,select) {
  row.className="media-row";
  select.classList.add("media-select");
  const preview=document.createElement("button"), img=document.createElement("img");
  preview.type="button";
  preview.className="thumb";
  preview.title="Превью · "+(track.raw_title || track.title);
  preview.setAttribute("aria-label",preview.title);
  img.alt="";
  img.loading="lazy";
  img.decoding="async";
  img.referrerPolicy="no-referrer";
  img.onerror=()=>img.remove();
  img.src="https://i.ytimg.com/vi/"+track.id+"/mqdefault.jpg";
  preview.append(img);
  preview.onclick=()=>previewMedia(row.closest("dialog"),
    "https://www.youtube.com/watch?v="+track.id,track.raw_title || track.title,select);
  row.append(preview,select);
  return row;
}
function showSearchResults(tracks) {
  const list = byId("searchResults");
  list.replaceChildren(...tracks.map(track => {
    const item = document.createElement("li");
    const button = document.createElement("button");
    const details = document.createElement("small");
    button.type = "button";
    button.title = track.raw_title || track.title;
    button.setAttribute("aria-pressed", "false");
    button.textContent = track.title;
    details.textContent = [track.artist || track.channel, track.is_clip ? "Клип" : "",
      Number.isFinite(track.duration) ? clock(track.duration) : ""]
      .filter(Boolean).join(" · ");
    if (details.textContent) button.append(details);
    button.onclick = () => {
      for (const other of list.querySelectorAll(".media-select")) other.setAttribute("aria-pressed", String(other === button));
      byId("url").value = "https://www.youtube.com/watch?v=" + track.id;
      byId("permission").checked = false;
      state.selectedVideo = track;
      byId("sourceStatus").textContent = uiText("Выбрано")+" · " + [track.artist, track.title].filter(Boolean).join(" – ");
      prefetchLyrics(track);
    };
    return mediaRow(item,track,button);
  }));
  list.hidden = !tracks.length;
}
async function searchMusic() {
  const stage = byId("searchStatus");
  const query = byId("searchQuery").value.trim();
  if (state.operation || !query) return;
  byId("searchButton").disabled = true;
  stage.textContent = uiText("Поиск…");
  showSearchResults([]);
  try {
    const result = await job("/api/youtube/search", {query});
    showSearchResults(result.tracks);
    stage.textContent = uiText(result.tracks.length ? "Выберите песню." : "Совпадений нет.");
    status(result.tracks.length ? "Поиск завершён" : "Клипы не найдены");
  } catch (error) {
    stage.textContent = error.message;
    status(error.message);
    byId("youtubeSetup").open = true;
  } finally { byId("searchButton").disabled = false; }
}
handler("searchButton", "click", searchMusic);
handler("searchQuery", "keydown", event => {
  if (event.key !== "Enter") return;
  event.preventDefault();
  return searchMusic();
});
handler("cancelSearch", "click", () => {
  if (state.job && state.operation === "/api/youtube/search") return post("/api/cancel", {job: state.job});
});
handler("library", "change", event => {
  if (event.target.value === "") return;
  const track = savedTracks.find(song => song.key === event.target.value);
  if (!track) throw Error("Обновите каталог.");
  loadSaved(track);
  byId("sourceDialog").close();
});
async function uploadAudio(file, title) {
  const extension = file.name.match(/\.[a-z0-9]+$/i)?.[0] || "";
  return readJson("/api/upload", {method:"POST", body:file,
    headers:{"X-Extension":extension, "X-Karaoke":"1", "X-Track-Title":encodeURIComponent(title.slice(0,250))}});
}
handler("localAudio", "change", async event => {
  const input = event.target;
  const file = input.files[0];
  if (!file) return;
  if (state.operation) throw new Error("Дождитесь окончания задачи.");
  const title = file.name.replace(/\.[^.]+$/, "");
  byId("sourceDialog").close();
  input.value = "";
  if (!offline && file.size <= 170 * 1024**2) {
    const revision = state.revision;
    state.operation = "upload";
    try {
      status("Добавляем песню в каталог…");
      const {key} = await uploadAudio(file, title);
      await refreshCatalog();
      if (revision !== state.revision) return;
      const song = savedTracks.find(item => item.key === key);
      if (song) { loadSaved(song); return; }
    } catch (error) {
      if (revision !== state.revision) return;
      status(error.message);
    } finally { state.operation = null; }
  }
  setTrack({title, artist:"", audio:URL.createObjectURL(file),
    localId:JSON.stringify([file.name, file.size, file.lastModified])}, file);
  status(offline ? "Аудиофайл открыт" : "Файл открыт без копирования в каталог.");
});
function loadLocalClip(source) {
  closeYouTube();
  if (state.localVideo?.startsWith("blob:")) URL.revokeObjectURL(state.localVideo);
  state.localVideo = source;
  clip.src = source;
  applyMixGain();
  showLocalClip();
}
async function saveSongAsset(file, name) {
  if (offline || state.track.demo) return;
  if (!state.track.key) {
    state.pendingAssets.set(name, file);
    return;
  }
  if (state.operation === "/api/packs/build") throw Error("Файл открыт только для воспроизведения. После сборки пака прикрепите его ещё раз.");
  const revision = state.revision;
  const {url} = await readJson(`/api/song-assets/${state.track.key}/${name}`, {method: "POST",
    headers: {"X-Karaoke": "1", "Content-Type": "application/octet-stream"}, body: file});
  if (revision !== state.revision) return;
  state.track[name === "video.mp4" ? "localClip" : "localLyrics"] = url;
  refreshCatalog().catch(() => {});
  status("Файл сохранён в каталоге и доступен для пака.");
}
function openClipPicker(source, label) {
  if (state.operation) return status("Дождитесь окончания задачи.");
  const saved = packClips.get(source);
  clipTarget = {source, label:saved?.label || "", revision:state.revision};
  byId("clipSong").textContent = label;
  byId("clipQuery").value = label.startsWith("http") ? "" : label.slice(0,145) + " official video";
  byId("clipResults").replaceChildren();
  byId("clipHint").textContent = saved?.label || uiText(source ? "Видео скачается при сборке ZIP. Клип в каталоге останется прежним." : "Найдите клип или вставьте ссылку ниже.");
  const id = source ? null : preferredYouTubeId();
  byId("clipSource").value = saved?.url || (id ? "https://www.youtube.com/watch?v=" + id : "");
  byId("clipPermission").checked = byId("replaceClip").checked = false;
  byId("clipPermission").required = !source;
  byId("clipRights").hidden = !!source;
  byId("replaceClip").required = !source && !!state.track.localClip;
  byId("replaceClipRow").hidden = !byId("replaceClip").required;
  byId("resetPackClip").hidden = !saved;
  byId("startClip").textContent = uiText(source ? "Выбрать для пака" : "Скачать и прикрепить");
  byId("clipDialog").showModal();
}
handler("saveClip", "click", () => openClipPicker(null,[state.track.artist,state.track.title].filter(Boolean).join(" — ")));
handler("clipQuery","keydown",e=>{
  if (e.key==="Enter") { e.preventDefault(); byId("clipSearch").click(); }
});
handler("clipSource","input",()=>{
  clipTarget.label="";
  byId("clipHint").textContent="";
  byId("clipPermission").checked=false;
  for (const b of byId("clipResults").querySelectorAll(".media-select")) b.setAttribute("aria-pressed","false");
});
handler("clipCancel","click",()=>byId("cancelSearch").click());
handler("clipSearch","click",async ()=>{
  const query=byId("clipQuery").value.trim(), target=clipTarget;
  const hint=byId("clipHint"), list=byId("clipResults");
  if (!query) { hint.textContent=uiText("Введите название песни."); return; }
  list.replaceChildren();
  byId("clipSource").value="";
  byId("clipSource").dispatchEvent(new Event("input"));
  hint.textContent=uiText("Поиск на YouTube…");
  byId("clipSearch").disabled=byId("startClip").disabled=true;
  byId("clipCancel").hidden=false;
  try {
    const {tracks}=await job("/api/youtube/search",{query});
    if (clipTarget!==target || !byId("clipDialog").open) return;
    hint.textContent=uiText(tracks.length ? "Нажмите на нужное видео." : "Ничего не найдено. Измените запрос.");
    for (const track of tracks) {
      const b=document.createElement("button"), details=document.createElement("small");
      b.type="button";
      const title=track.raw_title || track.title;
      b.textContent=title;
      details.textContent=[track.channel,track.duration ? clock(track.duration) : "",track.is_clip ? "Клип" : ""].filter(Boolean).join(" · ");
      b.append(details);
      b.onclick=()=>{
        byId("clipSource").value="https://www.youtube.com/watch?v="+track.id;
        byId("clipSource").dispatchEvent(new Event("input"));
        b.setAttribute("aria-pressed","true");
        target.label=title.slice(0,250);
        hint.textContent=uiText("Выбрано")+" · "+title;
      };
      list.append(mediaRow(document.createElement("div"),track,b));
    }
  } catch(e) { hint.textContent=e.message; }
  finally {
    byId("clipSearch").disabled=byId("startClip").disabled=false;
    byId("clipCancel").hidden=true;
  }
});
function finishPackClip() {
  byId("packExport").hidden=true;
  renderPack(); remember(); byId("clipDialog").close();
}
handler("resetPackClip","click",()=>{
  packClips.delete(clipTarget.source);
  finishPackClip();
});
handler("startClip", "click", async () => {
  if (!byId("clipDialog").querySelector("form").reportValidity()) return;
  const target=clipTarget;
  if (target.source) {
    const input=byId("clipSource").value;
    try {
      const {url}=await post("/api/clip/source",{url:input.trim()});
      if (target!==clipTarget || !byId("clipDialog").open || input!==byId("clipSource").value) return;
      packClips.set(target.source,{url,label:target.label || url});
      finishPackClip();
    } catch(e) { byId("clipHint").textContent=e.message; }
    return;
  }
  if (target.revision!==state.revision) return;
  const revision = state.revision, key = state.track.key, version = state.youtubeVersion;
  const data = {key, url:byId("clipSource").value.trim(), permission:byId("clipPermission").checked,
    replace:byId("replaceClip").checked};
  byId("clipDialog").close();
  const {url} = await job("/api/clip/save", data);
  if (revision === state.revision) {
    state.track.localClip = url;
    if (version === state.youtubeVersion) loadLocalClip(url);
  }
  byId("packExport").hidden = true;
  await refreshCatalog();
  status("Клип сохранён в каталоге и доступен без интернета.");
});
handler("localVideo", "change", async event => {
  if (state.operation === "/api/clip/save") {
    event.target.value = "";
    throw Error("Дождитесь окончания загрузки клипа или отмените её.");
  }
  const file = event.target.files[0];
  if (!file) return;
  loadLocalClip(URL.createObjectURL(file));
  event.target.value = "";
  if (file.name.toLowerCase().endsWith(".mp4") && !state.track.demo && !offline) {
    await saveSongAsset(file, "video.mp4");
    return;
  }
  status("Клип синхронизирован с аудио");
});
handler("loadClip", "click", async () => {
  try {
    const ident = youtubeId(byId("url").value.trim());
    byId("sourceDialog").close();
    await openYouTube(ident);
  } catch (error) { byId("sourceStatus").textContent = error.message; }
});
handler("videoMode", "click", () => {
  if (state.videoMode) {
    closeYouTube();
    showArtwork();
    updateLyrics(true);
    status("Режим караоке");
  } else if (state.localVideo) showLocalClip();
  else return openYouTube(preferredYouTubeId());
});
handler("download", "click", async () => {
  try {
    const url = byId("url").value.trim();
    youtubeId(url);
    const permission = byId("permission").checked;
    if (!permission) throw new Error("Подтвердите разрешение на скачивание.");
    byId("sourceDialog").close();
    const revision = state.revision;
    const track = await job("/api/youtube", {url, permission});
    await refreshCatalog();
    if (revision !== state.revision) return status("Загрузка завершена. Песня в каталоге.");
    setTrack(savedTracks.find(item => item.key === track.key) || track);
    status("Аудио загружено");
  } catch (error) {
    byId("sourceStatus").textContent = error.message;
    status(error.message);
  }
});
handler("cancel", "click", async () => {
  if (state.job) await post("/api/cancel", {job: state.job});
});
handler("separate", "click", async () => {
  if (state.operation) throw new Error("Дождитесь окончания задачи.");
  const revision = state.revision;
  let key = state.track.key;
  if (!key && state.localAudio) {
    state.operation = "upload";
    const file = state.localAudio;
    try {
      status("Подготовка аудио…");
      const result = await uploadAudio(file, state.track.title);
      if (revision !== state.revision) { await refreshCatalog(); return; }
      key = state.track.key = result.key;
      for (const [name, asset] of state.pendingAssets) {
        if (revision !== state.revision) return;
        await saveSongAsset(asset, name);
      }
      if (revision !== state.revision) return;
      state.pendingAssets.clear();
      if (state.offset) setOffset(state.offset);
      await refreshCatalog();
      if (revision !== state.revision) return;
    } finally { state.operation = null; }
  }
  const result = await job("/api/separate", {key, device: byId("device").value});
  if (revision !== state.revision) { await refreshCatalog(); return; }
  Object.assign(state.track, result);
  await refreshCatalog();
  if (revision !== state.revision) return;
  const position = audio.currentTime;
  const resume = !audio.paused;
  audio.pause();
  loadMixer();
  if (position) audio.currentTime = position;
  if (resume) await playAudio();
  title();
  status(result.cached ? "Готовые дорожки загружены." : `Инструментал и вокал готовы (${result.device.toUpperCase()}).`);
});
handler("lyricFile", "change", async event => {
  const file = event.target.files[0];
  if (!file) return;
  const revision = state.revision;
  event.target.value = "";
  if (file.size > 1024 * 1024) throw new Error("Выберите файл меньше 1 МБ.");
  const isTTML = file.name.toLowerCase().endsWith(".ttml");
  const raw = await file.text();
  const text = isTTML ? ttmlToLrc(raw) : raw;
  const lines = parseLyrics(text);
  if (!lines.some(line => line.text)) throw new Error("Строки с таймкодами не найдены.");
  if (revision === state.revision) {
    state.lyricsRequest++;
    state.automaticLyricsStarted = true;
    setLyrics(lines);
    lyricsStatus("Текст · " + file.name);
    if (isTTML || file.name.toLowerCase().endsWith(".lrc")) await saveSongAsset(new Blob([text]), "lyrics.lrc");
  }
});
handler("lyricProvider","change",e=>{
  byId("unisonLinkField").hidden=e.target.value!=="unison";
});
handler("findLyrics", "click", () => {
  byId("lyricResults").replaceChildren();
  byId("lyricResults").hidden=true;
  byId("lookupLink").value = "";
  byId("lookupUnisonLink").value = "";
  byId("unisonLinkField").hidden=byId("lyricProvider").value!=="unison";
  byId("lookupTitle").value = state.track.title;
  byId("lookupArtist").value = state.track.artist;
  byId("lookupStatus").textContent = "";
  byId("lyricDialog").showModal();
});
for (const id of ["lookup", "lookupWords"]) handler(id, "click", async () => {
  const words = id === "lookupWords";
  byId("lyricResults").replaceChildren();
  byId("lyricResults").hidden=true;
  byId("lookup").disabled = byId("lookupWords").disabled = true;
  const request = ++state.lyricsRequest;
  state.automaticLyricsStarted = true;
  try {
    byId("lookupStatus").textContent = uiText("Поиск записи…");
    const response = await post(words ? "/api/lyrics/amll" : "/api/lyrics/search", {title: byId("lookupTitle").value,
      link:byId(words ? "lookupLink" : "lookupUnisonLink").value,
      artist: byId("lookupArtist").value, duration: audio.duration,
      provider:byId("lyricProvider").value, video:state.track.video});
    if (request !== state.lyricsRequest || !byId("lyricDialog").open) return;
    const results=words ? [response] : response.results;
    const rows=[];
    for (const result of results) {
      try {
        if (result.ttml) result.text=ttmlToLrc(result.ttml);
        const lines=parseLyrics(result.text);
        if (!lines.length || (words && !lines.some(line=>line.words.length>1))) continue;
        const row=document.createElement("li"), button=document.createElement("button"), details=document.createElement("small");
        button.type="button";
        button.textContent=[result.artist,result.title].filter(Boolean).join(" — ") || result.provider;
        details.textContent=[result.provider,result.album,result.language?.toUpperCase(),
          result.variant ? "#"+result.variant : "",result.duration ? clock(result.duration) : "",
          uiText(lines.some(line=>line.words.length>1) ? "По словам" : "По строкам"),uiText("Строк")+": "+lines.length].filter(Boolean).join(" · ");
        button.append(details);
        button.onclick=async()=>{
          if (request!==state.lyricsRequest) return;
          try {
            await saveSongAsset(new Blob([result.text]),"lyrics.lrc");
            if (request!==state.lyricsRequest) return;
            applyTimedLyrics(result);
            byId("lyricCredit").hidden=result.provider!=="lrc.red";
            byId("lyricDialog").close();
          } catch(error) { byId("lookupStatus").textContent=error.message; }
        };
        row.append(button);
        rows.push(row);
      } catch { /* A result without supported timecodes cannot be used. */ }
    }
    const list=byId("lyricResults");
    list.replaceChildren(...rows);
    list.hidden=!rows.length;
    byId("lookupStatus").textContent=uiText(rows.length ? "Выберите запись." : "Подходящих таймкодов нет.");
  } catch (error) {
    if (request === state.lyricsRequest) {
      byId("lookupStatus").textContent = error.message;
      lyricsStatus(error.message);
    }
  }
  finally { byId("lookup").disabled = byId("lookupWords").disabled = false; }
});
function displayCover(url) {
  setCover(document.querySelector("#previewIntro .intro-disc"), url);
  setCover(byId("coverPreview"), url);
  setCover(byId("nowCover"), url);
  byId("nowCover").hidden = !url;
  byId("songSettings").disabled = !trackId(state.track);
}

function coverBusy(busy) {
  for (const id of ["findCover", "youtubeCover", "coverFile"]) byId(id).disabled = busy;
}

async function changeCover(source, file = null) {
  const key = trackId(state.track);
  if (!key || offline) return;
  const automatic = source === "auto";
  const request = state.coverRequest = (state.coverRequest || 0) + 1;
  const message = byId("coverStatus");
  if (!automatic) {
    coverBusy(true);
    message.textContent = uiText(file ? "Сохраняем обложку…" : "Ищем обложку…");
  }
  try {
    if (file && file.size > 8*1024*1024) throw Error("Выберите изображение до 8 МБ.");
    const path = "/api/cover/" + key + "/" + source;
    const query = {title:byId("coverTitle").value.trim(), artist:byId("coverArtist").value.trim()};
    if (source === "album" && (!query.title || !query.artist)) throw Error("Укажите песню и исполнителя.");
    const result = file ? await readJson(path, {method:"POST", body:file,
      headers:{"X-Karaoke":"1", "Content-Type":"application/octet-stream"}}) : await post(path, query);
    if (request !== state.coverRequest) return;
    if (!result.cover) throw Error("Обложка не найдена. Проверьте подключение, уточните название или выберите файл.");
    state.track.cover = result.cover;
    const song = tracks().find(item => trackId(item) === key);
    if (song) song.cover = result.cover;
    displayCover(result.cover);
    updateLyrics(true);
    if (!automatic) {
      byId("packExport").hidden = true;
      message.textContent = uiText("Обложка сохранена для этой песни.");
    }
  } catch (error) {
    if (request === state.coverRequest && !automatic) message.textContent = error.message;
  } finally {
    if (request === state.coverRequest) coverBusy(false);
  }
}
handler("nowCover", "click", () => byId("songSettings").click());
handler("songSettings", "click", () => {
  const track = state.track;
  byId("settingsTitle").textContent = byId("coverTitle").value = track.title;
  byId("settingsArtist").textContent = byId("coverArtist").value = track.artist || "";
  byId("settingsOffset").textContent = uiText("Сдвиг текста")+"  " + byId("offset").textContent;
  byId("youtubeCover").hidden = !(track.video || track.key?.startsWith("yt-"));
  byId("coverStatus").textContent = "JPG, PNG или WebP до 8 МБ. Обложка сохраняется автоматически.";
  byId("songDialog").showModal();
});
handler("coverFile", "change", event => {
  const file = event.target.files[0];
  event.target.value = "";
  if (file) return changeCover("file", file);
});
let coverSearchRevision=0;
function clearCoverChoices() {
  for (const image of byId("coverCandidates").querySelectorAll("img")) URL.revokeObjectURL(image.src);
  byId("coverCandidates").replaceChildren();
  coverSearchRevision++;
  byId("findCover").disabled=false;
}
byId("songDialog").addEventListener("close",clearCoverChoices);
handler("findCover", "click", async () => {
  clearCoverChoices();
  const query=coverSearchRevision, track=state.revision;
  byId("findCover").disabled=true;
  const message=byId("coverStatus");
  message.textContent=uiText("Поиск обложек…");
  try {
    const {images}=await post("/api/cover/search",{title:byId("coverTitle").value,artist:byId("coverArtist").value,video:state.track.video});
    if (query!==coverSearchRevision || track!==state.revision || !byId("songDialog").open) return;
    images.forEach((base64,index)=>{
      const button=document.createElement("button"), image=document.createElement("img");
      const file=new Blob([Uint8Array.from(atob(base64),char=>char.charCodeAt(0))],{type:"image/jpeg"});
      button.type="button";
      image.alt="Обложка "+(index+1);
      image.src=URL.createObjectURL(file);
      button.append(image);
      button.onclick=()=>changeCover("file",file).catch(error=>{message.textContent=error.message;});
      byId("coverCandidates").append(button);
    });
    message.textContent=uiText(images.length ? "Нажмите на нужную обложку." : "Обложки не найдены.");
  } catch(error) {
    if (query===coverSearchRevision) message.textContent=error.message;
  } finally { if (query===coverSearchRevision) byId("findCover").disabled=false; }
});
handler("youtubeCover", "click", () => changeCover("youtube"));
if (!offline) readJson("/api/cover/demo").then(({cover}) => {
  if (cover && !demoTrack.cover) {
    demoTrack.cover = cover;
    if (state.track.demo) {
      state.track.cover = cover;
      displayCover(cover);
      updateLyrics(true);
    }
  }
}).catch(() => {});

function offsetId() {
  if (state.videoMode === "youtube" && !state.youtubeMatchesTrack) return "yt-" + state.youtubeId;
  return trackId(state.track) || state.track.localId;
}
function restoreOffset() {
  const id = offsetId();
  const fromPack = id === trackId(state.track) ? state.track.lyricOffset : 0;
  setOffset(offsets.get(id) ?? fromPack ?? 0, false);
}
for (const [id, delta] of [["earlier", -.25], ["later", .25]]) handler(id, "click", () => {
  setOffset(state.offset + delta);
});
function setOffset(value, persist = true) {
  state.offset = Math.max(-30, Math.min(30, value));
  const id = offsetId();
  if (id && persist) {
    offsets.set(id, state.offset);
    if (offline) {
      try { localStorage.setItem("rrm-offsets", JSON.stringify([...offsets])); }
      catch { status("Браузер не разрешил сохранить сдвиг."); }
    } else {
      remember();
      byId("packExport").hidden = true;
    }
  }
  byId("offset").textContent = (state.offset > 0 ? "+" : "") + state.offset.toFixed(2) + "s";
  updateLyrics(true);
}

loadMixer();
renderQueue();
title();
renderCatalog();
if (!offline) Promise.all([refreshCatalog(), readJson("/api/session")])
  .then(([,data]) => { restoreSession(data); restoreOffset(); })
  .catch(() => status("Не удалось открыть каталог или сохранённую очередь."));
async function refreshDeviceOptions() {
  const tools=await readJson("/api/status");
  const device = byId("device");
  const mac = tools.platform === "darwin";
  document.documentElement.classList.toggle("platform-mac", mac);
  const metal = device.querySelector('option[value="mps"]');
  metal.hidden = !mac;
  metal.disabled = !tools.mps;
  const cuda = device.querySelector('option[value="cuda"]');
  const directml=device.querySelector('option[value="directml"]');
  const auto = device.querySelector('option[value="auto"]');
  cuda.hidden = directml.hidden = mac;
  cuda.disabled = !tools.cuda;
  directml.disabled = !tools.directml;
  cuda.textContent = tools.cuda ? "NVIDIA CUDA" : uiText("NVIDIA CUDA · нужна установка");
  directml.textContent = tools.directml ? "DirectML · GPU "+tools.directml.adapter : uiText("DirectML · нужна установка");
  auto.textContent = "Auto · "+(tools.cuda ? "NVIDIA" : tools.directml ? "DirectML" : tools.mps ? "Metal" : "CPU");
  if (tools.directml) byId("directmlAdapter").value = tools.directml.adapter;
  if (device.selectedOptions[0]?.disabled) device.value = "auto";
}
if (!offline) refreshDeviceOptions().catch(() => {});
if (offline) {
  try { restoreSession({offsets:JSON.parse(localStorage.getItem("rrm-offsets") || "[]")}); restoreOffset(); }
  catch { /* The standalone demo also runs with local storage disabled. */ }
  byId("songSettings").hidden = true;
  byId("youtubeBrowser").closest("label").hidden = true;
  for (const id of ["stage", "compute", "separate", "findLyrics", "loadClip", "download", "youtubeSearch", "youtubeSetup",
    "selectionToPack", "previewSongLink", "packTab", "catalogFilter"])
    byId(id).hidden = true;
  byId("url").closest("label").hidden = true;
  byId("permission").closest("label").hidden = true;
  byId("packTab").parentElement.hidden = true;
  byId("filterMode").hidden = true;
}
loadDemoLyrics();
function loadDemoLyrics() {
  if (offline) return setLyrics(parseLyrics(offline.lyrics));
  fetch("/demo.lrc").then(response => response.text()).then(text => {
  if (state.track.demo && !state.lines.length) setLyrics(parseLyrics(text));
}).catch(() => {});
}
