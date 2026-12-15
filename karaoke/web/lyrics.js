const stamp = String.raw`(\d{1,3}):(\d{2})(?:[.,:](\d{1,3}))?`;
const numericTime = (minutes, seconds, fraction) =>
  Number(minutes) * 60 + Number(seconds) + Number((fraction || "").padEnd(3, "0")) / 1000;

// AMLL uses absolute media times. Empty enhanced-LRC tags mark releases.
export function ttmlToLrc(xml) {
  if (/<!DOCTYPE/i.test(xml)) throw Error("Неподдерживаемый TTML.");
  const doc = new DOMParser().parseFromString(xml, "application/xml");
  if (doc.documentElement.localName !== "tt" || doc.querySelector("parsererror"))
    throw Error("Не удалось прочитать TTML.");
  function ms(value) {
    if (!value || !/^(?:\d+:){0,2}\d+(?:\.\d+)?(?:ms|s)?$/.test(value)) return NaN;
    const n = value.replace(/m?s$/, "").split(":").reduce((a,b)=>a*60+Number(b),0);
    return Math.round(n * (value.endsWith("ms") ? 1 : 1000));
  }
  function fmt(n) {
    if (!(n >= 0 && n < 60000000)) throw Error("Неверное время в TTML.");
    return Math.floor(n/60000) + ":" + ((n%60000)/1000).toFixed(3).padStart(6,"0");
  }
  const rows = [];
  for (const p of doc.getElementsByTagNameNS("*","p")) {
    for (const el of [...p.getElementsByTagNameNS("*","span")]) {
      if ([...el.attributes].some(a=>a.localName==="role" && /x-(bg|translation|roman)/.test(a.value))) el.remove();
    }
    let start = ms(p.getAttribute("begin")), body = "";
    for (const child of p.childNodes) {
      if (child.nodeType !== 1 && child.nodeType !== 3) continue;
      const part = child.textContent.replace(/\s+/g," ").replace(/[\[\]<>]/g,"");
      if (!part.trim()) {
        if (part && !/[\r\n]/.test(child.textContent)) body += " ";
        continue;
      }
      const t = ms(child.getAttribute?.("begin")), end = ms(child.getAttribute?.("end"));
      if (!Number.isFinite(t)) { body += part; continue; }
      if (!Number.isFinite(start)) start = t;
      body += "<"+fmt(t)+">"+part;
      if (end > t) body += "<"+fmt(end)+">";
    }
    if (body.trim() && Number.isFinite(start)) rows.push("["+fmt(start)+"]"+body.trim());
  }
  if (!rows.length) throw Error("В TTML нет поддерживаемых таймкодов.");
  return rows.join("\n");
}

export function parseLyrics(text) {
  const offset = Number(text.match(/\[offset:([+-]?\d+)\]/i)?.[1] || 0) / 1000;
  const lines = [];
  if (text.includes("-->")) {
    for (const block of text.replace(/\r/g, "").trim().split(/\n\s*\n/)) {
      const rows = block.split("\n");
      const at = rows.findIndex(row => row.includes("-->"));
      if (at < 0) continue;
      const srt = /(\d{2}):(\d{2}):(\d{2})[,.](\d{3})/g;
      const times = [...rows[at].matchAll(srt)].map(([, hh, mm, ss, ms]) =>
        Number(hh) * 3600 + numericTime(mm, ss, ms));
      const line = rows.slice(at + 1).join(" ").trim();
      if (times.length === 2 && times[0] < times[1] && line)
        lines.push({time: times[0], end: times[1], text: line, words: []});
    }
  } else {
    for (const row of text.split(/\r?\n/)) {
      const tags = [...row.matchAll(new RegExp(String.raw`\[${stamp}\]`, "g"))];
      if (!tags.length) continue;
      const prefix = tags.at(-1).index + tags.at(-1)[0].length;
      const content = row.slice(prefix);
      const wordRegex = new RegExp(String.raw`<${stamp}>`, "g");
      const wordTags = [...content.matchAll(wordRegex)];
      const lineText = content.replace(wordRegex, "").trim();
      for (const [, mm, ss, fraction] of tags) {
        const time = Math.max(0, numericTime(mm, ss, fraction) + offset);
        const words = tags.length > 1 ? [] : wordTags.map((tag, index) => {
          const part = content.slice(tag.index + tag[0].length, wordTags[index + 1]?.index);
          return {time: Math.max(0, numericTime(...tag.slice(1)) + offset),
                  text: part.trim(), leading: /^\s/.test(part), space: /\s$/.test(part)};
        }).reduce((out, token) => {
          const previous = out.at(-1);
          if (previous && token.leading) previous.space = true;
          if (token.text) out.push(token);
          else if (previous && token.time > previous.time) previous.end ??= token.time;
          return out;
        }, []).sort((a, b) => a.time - b.time);
        if (wordTags.length && words.length) {
          const intro = content.slice(0, wordTags[0].index);
          if (intro.trim()) words.unshift({time, text: intro.trim(), space: /\s$/.test(intro)});
        }
        // A single tag enclosing an entire phrase supplies no word boundaries.
        const phrase = words.length === 1 && /\s/.test(words[0].text);
        lines.push({time:phrase ? words[0].time : time, text:lineText,
                    words:phrase ? [] : words, end:words.at(-1)?.end});
      }
    }
  }
  return lines.sort((a, b) => a.time - b.time);
}

export function activeIndex(lines, time) {
  let lo = 0, hi = lines.length;
  while (lo < hi) {
    const mid = Math.floor((lo + hi) / 2);
    if (lines[mid].time <= time) lo = mid + 1;
    else hi = mid;
  }
  return lo - 1;
}

export function cue(lines, time) {
  const index = activeIndex(lines, time);
  const line = lines[index];
  let nextIndex = index + 1;
  while (lines[nextIndex] && !lines[nextIndex].text) nextIndex++;
  const following = lines[nextIndex];
  let end = line?.end ?? line?.time ?? -Infinity;
  if (line?.text && line.end === undefined) {
    end = line.words.length ? (line.words.at(-1).end ?? line.words.at(-1).time + 1.2) : line.time + 6;
  }
  const longGap = index >= 0 && following && following.time - end >= 3;
  const active = line?.text && (line.end === undefined || time < line.end) &&
    (!longGap || time < end) ? line : null;
  const remaining = following?.time - time;
  const countdown = following?.text && ((index < 0 && following.time >= 4) || longGap) &&
    remaining > 0 && remaining <= 3 ? Math.ceil(remaining) : 0;
  return {index: active ? index : -1,
          word: active ? activeIndex(active.words, time) : -1,
          active, previous: lines[index - (active ? 1 : 0)]?.text || "",
          next: following?.text || "", nextTime: following?.time, countdown};
}

export function wordProgress(line, word, time, nextTime) {
  if (!line || word < 0 || !line.words[word]) return 0;
  const start = line.words[word].time;
  const end = line.words[word].end ?? line.words[word + 1]?.time ??
    Math.min(line.end ?? Infinity, nextTime ?? Infinity, start + .9);
  return Math.max(0, Math.min(1, (time - start) / Math.max(.03, end - start)));
}


export function setCover(element, url) {
  const existing = element.querySelector("img");
  if (!url) { existing?.remove(); return; }
  if (existing?.getAttribute("src") === url) return;
  const img = document.createElement("img");
  img.alt = "";
  img.src = url;
  img.onerror = () => { img.hidden = true; };
  element.replaceChildren(img);
}

// Keep ordinary pairs on two rows. Very long lines may wrap instead of shrinking
// beyond legibility. Measure only when the cue changes, never on a frame tick.
let textMeasure;
export function fitPair(panel, active, next) {
  const pair = (active?.text || "") + "\n" + next;
  if (panel.rrmPair === pair) return;
  panel.rrmPair = pair;
  textMeasure ??= document.createElement("canvas").getContext("2d");
  textMeasure.font = '700 100px Satoshi, "Segoe UI", sans-serif';
  const width = Math.max(1, textMeasure.measureText(active?.text || "").width, textMeasure.measureText(next).width);
  panel.style.setProperty("--pair-size", Math.max(3, Math.min(4.55, 9050 / width)) + "cqw");
}

export function renderWords(element, line) {
  element.classList.toggle("line-timed", !line.words.length);
  if (!line.words.length) {
    element.textContent = line.text;
    return;
  }
  const tokens = document.createDocumentFragment();
  for (const word of line.words) {
    const span = document.createElement("span");
    span.className = "lyric-word";
    span.textContent = word.text;
    tokens.append(span);
    if (word.space) tokens.append(" ");
  }
  element.replaceChildren(tokens);
}

export function animateLine(element, incoming = true) {
  if (!element.textContent || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  element.getAnimations().forEach(animation => animation.cancel());
  element.animate([
    {transform: 'translateY(' + (incoming ? '.48em' : '.22em') + ')', opacity: .38},
    {transform: 'translateY(0)', opacity: 1}
  ], {duration: incoming ? 330 : 425, easing:"cubic-bezier(.22,.74,.27,1)"});
}

export function showCountdown(element, number) {
  const label = number ? String(number) : "";
  if (element.textContent === label) return;
  element.textContent = label;
  if (label) animateLine(element);
}

export function updateCaptionWords(panel, line, time, nextTime) {
  if (!line?.words.length || panel.hidden) return;
  const word = activeIndex(line.words,time);
  const fill = wordProgress(line,word,time,nextTime);
  paintWords(panel.querySelector(".sung"),word,fill,panel.captionWord!==word);
  panel.captionWord=word;
}

export function showCaptionPair(panel, data) {
  const {active,next,nextTime,time,intro,countdown,motion,key=active,fit=true}=data;
  const caption=panel.querySelector(".sung");
  const following=caption.nextElementSibling;
  const prior=panel.captionPair;
  const visible=!intro && Boolean(active || next);
  const changed=!prior || prior.key!==key;
  if ((!visible || !motion) && prior?.motion) {
    panel.querySelector(".lyric-exit")?.remove();
    for (const element of [caption,following]) element.getAnimations().forEach(animation=>animation.cancel());
  }
  const move=visible && !panel.hidden && motion && changed && prior &&
    !matchMedia("(prefers-reduced-motion: reduce)").matches;
  const promoted=move && active && prior.nextTime===active.time;
  const priorNext=promoted ? following.getBoundingClientRect() : null;
  const outgoing=move && caption.textContent ? exitLine(panel,caption) : null;

  panel.hidden=!visible;
  showCountdown(panel.querySelector(".countdown"),countdown);
  if (fit) fitPair(panel,active,next);
  if (changed) {
    for (const animation of caption.getAnimations()) animation.cancel();
    if (active) renderWords(caption,active);
    else caption.replaceChildren();
    panel.captionWord=undefined;
  }
  if (following.textContent!==next) {
    following.textContent=next;
    if (motion && visible) animateLine(following,false);
  }
  if (active && changed && visible && motion) {
    if (priorNext && priorNext.height > 0) {
      const shift=priorNext.top-caption.getBoundingClientRect().top;
      caption.animate([{transform:"translateY("+shift+"px)",opacity:.62},
                       {transform:"translateY(0)",opacity:1}],
                      {duration:340,easing:"cubic-bezier(.22,.74,.27,1)"});
    } else {
      animateLine(caption);
    }
  }
  if (outgoing) positionExitLine(panel,outgoing);
  panel.captionPair={key,nextTime,motion};
  updateCaptionWords(panel,active,time,nextTime);
}

function exitLine(panel,caption) {
  panel.querySelector(".lyric-exit")?.remove();
  const node=caption.cloneNode(true);
  node.removeAttribute("id");
  node.classList.add("lyric-exit");
  node.setAttribute("aria-hidden","true");
  const rect=caption.getBoundingClientRect();
  node.style.fontSize=getComputedStyle(caption).fontSize;
  return {node,rect};
}

function positionExitLine(panel,{node,rect}) {
  const bounds=panel.getBoundingClientRect();
  node.style.width=rect.width+"px";
  node.style.left=(rect.left-bounds.left)+"px";
  node.style.top=(rect.top-bounds.top)+"px";
  panel.append(node);
  const animation=node.animate([{transform:"translateY(0)",opacity:.8},
                                {transform:"translateY(-.55em)",opacity:0}],
                               {duration:255,easing:"ease-out"});
  animation.onfinish=()=>node.remove();
}

export function backgroundSnapshot(frame) {
  const player=frame.querySelector(".scene-background");
  if (player.hidden || !player.hasAttribute("src")) return null;
  return {url:player.getAttribute("src"),time:player.currentTime,
          playing:!player.paused && !player.ended,stamp:Date.now()};
}

export function backgroundAt(settings, wallTime=Date.now()) {
  const {backgrounds:urls,durations,clock}=settings;
  if (!urls?.length || durations?.length!==urls.length || !Number.isFinite(clock) ||
      !durations.every(duration=>Number.isFinite(duration) && duration>0)) return null;
  const total=durations.reduce((sum,duration)=>sum+duration,0);
  let time=Math.max(0,(wallTime-clock)/1000)%total;
  for (let i=0;i<durations.length;i++) {
    if (time<durations[i]) return {url:urls[i],time,playing:true,stamp:wallTime};
    time-=durations[i];
  }
  return null;
}

export function applyScene(frame, settings, showBackground, background) {
  const caption = frame.querySelector(".intro-label small");
  const title = settings.intro ?? "Any Karaoke Locally";
  if (caption.textContent !== title) caption.textContent = title;
  const logo = frame.querySelector(".scene-logo");
  logo.classList.toggle("logo-left", settings.side === "left");
  if (settings.logo) {
    if (logo.getAttribute("src") !== settings.logo) logo.src = settings.logo;
    logo.hidden = false;
  } else {
    logo.hidden = true;
    logo.removeAttribute("src");
  }
  const backdrop = frame.querySelector(".scene-image");
  const player = frame.querySelector(".scene-background");
  const list = settings.backgrounds ?? [];
  const timed = showBackground && backgroundAt(settings);
  if (timed) {
    const key=list.join("|")+":"+settings.durations.join("|")+":"+settings.clock;
    if (player.timelineKey===key) return;
    player.timelineKey=key;
    player.sceneKey=null;
    player.onended=null;
    clearInterval(player.timelineTimer);
    const tick=()=>{
      const sample=backgroundAt(settings);
      if (!sample) return;
      showBackgroundMedia(backdrop,player,null,sample.url);
      syncBackground(player,sample);
    };
    player.onloadedmetadata=tick;
    tick();
    player.timelineTimer=setInterval(tick,180);
    return;
  }
  if (player.timelineKey) {
    clearInterval(player.timelineTimer);
    player.timelineKey=null;
    player.onloadedmetadata=null;
  }
  if (background !== undefined) {
    const url=showBackground && background && list.includes(background.url) ? background.url : null;
    const photo=showBackground && list[0] && !/\.(mp4|webm)$/.test(list[0]) ? list[0] : null;
    showBackgroundMedia(backdrop,player,photo,url);
    if (url) {
      const sync=()=>syncBackground(player,background);
      player.onloadedmetadata=sync;
      sync();
    } else {
      player.onloadedmetadata=null;
    }
    return;
  }
  const signature = list.join("|");
  if (player.sceneKey === signature && player.sceneVisible === showBackground) return;
  player.sceneVisible = showBackground;
  if (player.sceneKey !== signature) {
    player.sceneKey = signature;
    player.sceneIndex = 0;
  }
  const advance = () => {
    const url = list[player.sceneIndex];
    const movie = showBackground && url && /\.(mp4|webm)$/.test(url);
    showBackgroundMedia(backdrop,player,showBackground && !movie ? url : null,movie ? url : null);
    if (movie && player.paused) player.play().catch(() => {});
  };
  player.onended = () => {
    player.sceneIndex = (player.sceneIndex + 1) % list.length;
    advance();
  };
  advance();
}

function showBackgroundMedia(backdrop,player,photo,video) {
  backdrop.hidden=!photo;
  if (photo && backdrop.getAttribute("src")!==photo) backdrop.src=photo;
  player.hidden=!video;
  if (video) {
    if (player.getAttribute("src")!==video) player.src=video;
  } else if (player.hasAttribute("src")) {
    player.removeAttribute("src");
    player.load();
  }
}

function syncBackground(player,sample) {
  if (player.readyState<1 || !Number.isFinite(player.duration)) return;
  const age=sample.playing ? Math.min(.9,Math.max(0,(Date.now()-sample.stamp)/1000)) : 0;
  const position=Math.min(player.duration,sample.time+age);
  if (Math.abs(player.currentTime-position)>(sample.playing ? .28 : .09)) player.currentTime=position;
  if (sample.playing && player.paused && position<player.duration) player.play().catch(()=>{});
  if (!sample.playing && !player.paused) player.pause();
}

export function paintWords(element, word, progress, refresh) {
  if (refresh) {
    Array.from(element.children).forEach((span, i) => {
      span.classList.toggle("word-current", i === word);
      span.classList.toggle("word-past", i < word);
    });
  }
  if (word >= 0) element.children[word]?.style.setProperty("--fill", (progress * 100).toFixed(1) + "%");
}

export function showOutro(frame, visible, remaining, track) {
  let card=frame.querySelector(".outro-card");
  if (!card && visible) {
    card=document.createElement("aside");
    card.className="outro-card";
    card.innerHTML='<i class="intro-disc"></i><div><strong dir="auto"></strong><small dir="auto"></small></div>';
    frame.append(card);
  }
  frame.classList.toggle("ending",Boolean(visible));
  frame.style.setProperty("--outro-opacity",visible ? Math.min(1,Math.max(0,remaining/1.2)) : 1);
  if (!card) return;
  card.hidden=!visible;
  if (visible && (card.trackTitle !== track.title || card.trackArtist !== track.artist || card.trackCover !== track.cover)) {
    card.trackTitle=track.title;
    card.trackArtist=track.artist;
    card.trackCover=track.cover;
    card.querySelector("strong").textContent=track.title || "";
    card.querySelector("small").textContent=track.artist || "";
    setCover(card.firstElementChild,track.cover);
  }
}
