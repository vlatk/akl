import {showOutro,setCover,showCaptionPair,updateCaptionWords,applyScene} from "./lyrics.js";

const channel = new BroadcastChannel("rrm-stage");
const video = document.querySelector("#stageVideo");
const intro = document.querySelector("#stageIntro");
const lyricPanel = document.querySelector(".singalong");
let sample, receivedAt, timer;

function updateFill() {
  if (!sample?.active?.words.length) return;
  const age = Math.min(1, (performance.now() - receivedAt) / 1000);
  const time = sample.time + (sample.playing ? age * sample.rate : 0);
  updateCaptionWords(lyricPanel,sample.active,time,sample.nextTime);
}

function updateVideo(force = false) {
  if (!sample?.video) return;
  if (video.readyState < 1) return;
  const age = sample.playing ? Math.min(1, (performance.now() - receivedAt) / 1000) : 0;
  const time = Math.min(video.duration, sample.mediaTime + age * sample.rate);
  if (!Number.isFinite(time)) return;
  if (Math.abs(video.currentTime - time) > (force ? .08 : .26)) video.currentTime = time;
  if (sample.playing && time < video.duration && video.paused) video.play().catch(() => {});
  if ((!sample.playing || time >= video.duration) && !video.paused) video.pause();
}

video.addEventListener("loadedmetadata", () => updateVideo(true));

channel.onmessage = ({data}) => {
  if (!data || typeof data !== "object" || !Number.isFinite(data.time)) return;
  receivedAt = performance.now();
  sample = data;
  const clipChanged = data.video !== (video.getAttribute("src") || null);
  showOutro(document.querySelector(".video-frame"),data.outro,data.remaining,data);
  applyScene(document.querySelector(".video-frame"),data.scene || {},data.outro || (!data.video && !data.embedded),data.background || null);
  if (clipChanged) {
    video.pause();
    if (data.video) video.src = data.video;
    else { video.removeAttribute("src"); video.load(); }
  }
  video.hidden = !data.video;
  document.body.classList.toggle("with-video", Boolean(data.video));
  intro.querySelector("strong").textContent = data.title || "";
  intro.querySelector("span").textContent = data.artist || "";
  intro.classList.toggle("is-showing", Boolean(data.intro));
  setCover(intro.querySelector(".intro-disc"), data.cover);
  updateVideo(clipChanged || !data.playing);
  const key = data.revision+":"+data.index+":"+Boolean(data.active);
  showCaptionPair(lyricPanel,{...data,key});
  if (data.playing && data.active?.words.length && !timer) timer = setInterval(updateFill, 34);
  if ((!data.playing || !data.active?.words.length) && timer) {
    clearInterval(timer);
    timer = null;
  }
};
channel.postMessage("ready");
document.addEventListener("keydown", event => {
  if (event.key !== "Escape") return;
  if (window.chrome?.webview) window.chrome.webview.postMessage("close-stage");
  else if (window.webkit?.messageHandlers.aklStage) window.webkit.messageHandlers.aklStage.postMessage("close");
  else window.close();
});
