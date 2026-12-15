// Windows smoke test. Use a disposable catalog and browser profile, never a live session.
import {spawn,execFileSync} from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import {once} from "node:events";
import {setTimeout as wait} from "node:timers/promises";
import assert from "node:assert/strict";
import {tmpdir} from "node:os";
import {parseLyrics, cue, activeIndex, backgroundAt} from "../karaoke/web/lyrics.js";
const [a,b]=parseLyrics("[00:01.00]First line text\n[00:04.00]<00:04.00>Word <00:04.90>timed");
assert.equal(cue([a,b],3).word,-1);
assert.equal(cue([a,b],4).word,0);
assert.equal(parseLyrics("[00:01]<00:01>Entire phrase<00:03>")[0].words.length,0);
assert.equal(activeIndex(b.words,4.7),0);
assert.equal(activeIndex(b.words,4.95),1);
assert.equal(a.words.length,0);
const [srt]=parseLyrics("1\n00:00:02,000 --> 00:00:03,000\nMy text");
assert.equal(cue([srt],2.5).word,-1);
assert.equal(cue([srt],3).active,null);
const chorus=parseLyrics("[00:01]<00:01>First<00:02>\n[00:11]<00:11>Second<00:12>");
assert.deepEqual([7.9,8,9.1,10.1,11].map(t=>cue(chorus,t).countdown),[0,3,2,1,0]);
const blankLine=parseLyrics("[00:01]First\n[00:03]\n[00:07]Second");
assert.equal(cue(blankLine,4.2).countdown,3);
const sceneTiming={backgrounds:["first","second"],durations:[4,3],clock:1000};
assert.deepEqual([1000,5500,8500].map(t=>backgroundAt(sceneTiming,t).url),["first","second","first"]);
const dir = fs.mkdtempSync(path.join(tmpdir(),"rrm-console-"));
const cache = path.join(dir,"RRM Karaoke","cache");
for (let i=1;i<=12;i++) {
  const song = path.join(cache,"file-"+String(i).padStart(64,"0"));
  fs.mkdirSync(song,{recursive:true});
  fs.writeFileSync(path.join(song,"track.json"),JSON.stringify({
    title:["Ночной экспресс","Вечер у моря","Lights in the Rain","Звёзды","До рассвета","Новые города","Снова рядом","Маяк","Blue Horizon","После дождя","Облака","Под луной"][i-1],
    artist:["Атлас","Линия моря","Nightfall","Мираж","Александр Ветров","Northern Sky"][i%6],duration:12}));
  for (const [file,source] of Object.entries({"original.wav":"demo.wav","lyrics.lrc":"demo.lrc","instrumental.mp3":"demo-instrumental.wav","vocals.mp3":"demo-vocals.wav"}))
    fs.copyFileSync(path.join("karaoke/web",source),path.join(song,file));
}
const first=path.join(cache,"file-"+"1".padStart(64,"0"));
// Isolate a telltale 3500 Hz artifact in the separated voice. It must not
// reach the guide mix. Independent L/R tones also detect speaker downmixing.
const probeSong=path.join(cache,"file-"+"12".padStart(64,"0"));
for (const [file,l,r] of [["original.wav",[430,1320],[880,1760]],
                         ["instrumental.mp3",[430],[880]],["vocals.mp3",[1320,3500],[1760,3500]]]) {
  const tone=freqs=>freqs.map(f=>"0.12*sin(2*PI*"+f+"*t)").join("+");
  execFileSync("bin/ffmpeg.exe",["-y","-v","error","-f","lavfi","-i",
    "aevalsrc="+tone(l)+"|"+tone(r)+":s=44100:d=12","-b:a","256k",path.join(probeSong,file)],{windowsHide:true});
}
for (const stem of ["instrumental","vocals"])
  execFileSync("bin/ffmpeg.exe",["-y","-v","error","-i","karaoke/web/demo-"+stem+".wav",path.join(first,stem+".mp3")],{windowsHide:true});
execFileSync("bin/ffmpeg.exe",["-v","error","-f","lavfi","-i","color=c=blue:s=180x320:r=15:d=12","-c:v","libx264",path.join(first,"video.mp4")],{windowsHide:true});
const backgrounds=["blue","green"].map(color=>{
  const file=path.join(dir,"background-"+color+".mp4");
  execFileSync("bin/ffmpeg.exe",["-v","error","-f","lavfi","-i","color=c="+color+":s=320x180:r=15:d=5",
    "-c:v","libx264",file],{windowsHide:true});
  return file;
});
const server=spawn("runtime/python.exe",["-E","-s","-m","karaoke","--no-browser","--stop-on-stdin"],{env:{...process.env,LOCALAPPDATA:dir},windowsHide:true});
server.stderr.pipe(process.stderr);
const edge=spawn(process.env["ProgramFiles(x86)"]+"/Microsoft/Edge/Application/msedge.exe",["--headless=new","--user-data-dir="+dir+"/profile","--remote-debugging-port=0","--no-first-run","--disable-background-networking","--mute-audio","--autoplay-policy=no-user-gesture-required","about:blank"],{windowsHide:true,stdio:"ignore"});
const errors=[];
let send;
try {
  const url=String((await once(server.stdout,"data"))[0]).trim();
  const portFile=dir+"/profile/DevToolsActivePort";
  for(let i=0;i<100&&!fs.existsSync(portFile);i++) await wait(100);
  const port=fs.readFileSync(portFile,"utf8").split(/\r?\n/)[0];
  const targets=await (await fetch("http://127.0.0.1:"+port+"/json/list")).json();
  const ws=new WebSocket(targets.find(t=>t.type==="page").webSocketDebuggerUrl);
  await once(ws,"open");
  let id=0;
  const calls=new Map();
  send=(method,params={})=>new Promise((resolve,reject)=>{
    calls.set(++id,{resolve,reject});
    ws.send(JSON.stringify({id,method,params}));
  });
  ws.onmessage=e=>{
    const msg=JSON.parse(e.data);
    if(msg.method==="Fetch.requestPaused"){
      const image=msg.params.request.url.startsWith("https://i.ytimg.com/");
      send("Fetch.fulfillRequest",{requestId:msg.params.requestId,responseCode:200,
        responseHeaders:[{name:"Content-Type",value:image?"image/jpeg":"text/html"}],
        body:(image?fs.readFileSync("karaoke/web/harbor.jpg"):Buffer.from("<p>Preview</p>")).toString("base64")}).catch(()=>{});
    }
    if(msg.method==="Runtime.exceptionThrown")errors.push(msg.params.exceptionDetails.exception?.description);
    if(msg.method==="Log.entryAdded" && msg.params.entry.level==="error" &&
       !msg.params.entry.url?.startsWith("https://cdn.fontshare.com/"))
      errors.push(msg.params.entry.url+" "+msg.params.entry.text);
    const call=calls.get(msg.id);
    if(call){calls.delete(msg.id);if(msg.error)call.reject(msg.error);else call.resolve(msg.result)}
  };
  const evaluate=async(expression)=>{
    const r=await send("Runtime.evaluate",{expression,returnByValue:true,awaitPromise:true,userGesture:true});
    if(r.exceptionDetails)throw Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
    return r.result.value;
  };
  const shot=async label=>{
    if(!process.argv.includes("--screens"))return;
    const {data}=await send("Page.captureScreenshot",{format:"png"});
    fs.writeFileSync(".test-"+label+".png",Buffer.from(data,"base64"));
  };
  const choose=async(selector,...files)=>{
    const {root}=await send("DOM.getDocument");
    const {nodeId}=await send("DOM.querySelector",{nodeId:root.nodeId,selector});
    await send("DOM.setFileInputFiles",{nodeId,files:files.map(file=>path.resolve(file))});
  };
  const size=async(width,height)=>{
    await send("Emulation.setDeviceMetricsOverride",{width,height,deviceScaleFactor:1,mobile:false});
    await wait(180);
  };
  await send("Page.enable"); await send("Runtime.enable");await send("Log.enable");
  await send("Page.addScriptToEvaluateOnNewDocument",{source:
    "(function(){const make=AudioContext.prototype.createAnalyser;AudioContext.prototype.createAnalyser=function(){"+
    "const meter=make.call(this); if(!window.taps){const split=this.createChannelSplitter(2);meter.connect(split);"+
    "window.taps=[0,1].map(side=>{const tap=make.call(this);tap.fftSize=4096;tap.smoothingTimeConstant=0;"+
    "split.connect(tap,side);return tap;});}return meter;};})();"}); 
  await size(1440,900);
  await send("Page.navigate",{url});
  for(let i=0;i<60 && !(await evaluate("document.querySelectorAll('#catalogRows tr').length===13"));i++)await wait(100);
  await wait(650);
  assert.equal(await evaluate("catalogRows.children.length"),13);
  const dragSong = async (index,target) => {
    const [a,b]=await evaluate("[catalogRows.children["+index+"].querySelector('.song-name'),"+target+"].map(el=>{const r=el.getBoundingClientRect();return {x:r.x+25,y:r.y+6}})");
    const mouse=(type,p,buttons)=>send("Input.dispatchMouseEvent",{type,...p,buttons,button:"left",clickCount:1});
    await mouse("mouseMoved",a,0);
    await mouse("mousePressed",a,1);
    await mouse("mouseMoved",{x:a.x+16,y:a.y},1);
    await mouse("mouseMoved",b,1);
    await mouse("mouseMoved",{x:b.x+2,y:b.y},1);
    await mouse("mouseReleased",b,0);
    await wait(120);
  };
  await dragSong(3,"queueEmpty");
  assert.equal(await evaluate("queueRows.children.length"),1);
  await dragSong(1,"queueRows.children[0]");
  assert(await evaluate("queueRows.children.length===2 && queueRows.querySelector('.song-name').textContent===catalogRows.children[1].querySelector('.song-name').textContent && trackTitle.textContent==='Late Lights'"));
  await evaluate("for (let i of [4,7,9]) catalogRows.children[i].querySelector('[title=\"В очередь\"]').click(); catalogRows.children[3].querySelector('[title=\"В избранное\"]').click()");
  await wait(180);
  await shot("metal");
  for (const [w,h] of [[1920,1080],[1366,680],[1024,650],[834,580]]) {
    await size(w,h);
    console.log(w,h,await evaluate("Array.from(document.querySelectorAll('.deck,.strip,.track,.player,.adjust,.top,button,.monitor-tools,.panel-bar')).filter(el=>el.clientWidth>0 && (el.scrollWidth>el.clientWidth+2||el.scrollHeight>el.clientHeight+2)).map(el=>el.id||el.className)"));
    if(w===834 || w===1366)await shot("metal"+w);
  }
  await size(1440,900);
  await evaluate("window.testStage=window.open('/stage','teststage');void 0");
  for(let i=0;i<50 && !await evaluate("testStage.document.getElementById('stageIntro')?.classList.contains('is-showing')");i++)await wait(100);
  assert.equal(await evaluate("testStage.document.getElementById('stageIntro').classList.contains('is-showing')"),true);
  await send("Page.bringToFront");
  await evaluate("openSettings.click(); introText.value='Stage label';introText.dispatchEvent(new Event('change'));appLanguage.value='tr';appLanguage.dispatchEvent(new Event('change'))");
  assert.equal(await evaluate("deskTab.textContent"),"Konsol");
  await choose("#sceneMovies",...backgrounds);
  for(let i=0;i<30 && !await evaluate("sceneList.children.length===2");i++)await wait(100);
  await evaluate("settingsDialog.close()");
  await evaluate("window.testBackground=previewFrame.querySelector('.scene-background');window.stageBackground=testStage.document.querySelector('.scene-background');window.bgStart=testBackground.getAttribute('src')");
  assert.ok(await evaluate("sceneList.children.length===2 && bgStart && !!testBackground.timelineKey"));
  const stageTarget=(await send("Target.getTargets")).targetInfos.find(target=>target.url.endsWith("/stage"));
  await send("Target.activateTarget",{targetId:stageTarget.targetId});
  for(let i=0;i<70 && !await evaluate("stageBackground.getAttribute('src')!==bgStart && stageBackground.getAttribute('src')===testBackground.getAttribute('src') && stageBackground.currentTime>.25");i++)await wait(100);
  assert.ok(await evaluate("stageBackground.timelineKey===testBackground.timelineKey && stageBackground.getAttribute('src')!==bgStart && stageBackground.getAttribute('src')===testBackground.getAttribute('src') && stageBackground.currentTime>.25"));
  await send("Page.bringToFront");
  console.log("Background playlist advanced on both screens on the same timeline");
  await evaluate("openSettings.click()");
  await choose("#scenePhoto","karaoke/web/harbor.jpg");
  for(let i=0;i<30 && !await evaluate("previewFrame.querySelector('.scene-image').naturalWidth");i++)await wait(100);
  assert.ok(await evaluate("previewFrame.querySelector('.scene-image').naturalWidth && testStage.document.querySelector('.intro-label small').textContent==='Stage label'"));
  await evaluate("appLanguage.value='ru';appLanguage.dispatchEvent(new Event('change'));settingsDialog.close()");
  await send("Page.bringToFront");
  await evaluate("document.getElementById('play').click()");
  await wait(1620);
  const playing=await evaluate("[audio.currentTime, audio.paused,document.querySelector('.master .meter div').style.cssText,previewCurrent.textContent]");
  console.log(playing);assert(playing[0]>0 && !playing[1] && !playing[2].includes("100.0%"));
  await shot("live");
  assert(await evaluate("previewCurrent.querySelector('.word-past') && getComputedStyle(previewCurrent.querySelector('.word-past')).color==='rgb(255, 235, 22)' && previewNext.textContent.length>0"));
  assert.equal(await evaluate("testStage.document.getElementById('current').textContent"),playing[3]);
  await evaluate("mixVoice.value=35; mixVoice.dispatchEvent(new Event('input')); document.querySelector('[data-mute=master]').click()");
  assert.equal(await evaluate("document.querySelector('[data-mute=master]').textContent"),"OFF");
  await wait(450);
  console.log("Muted:",await evaluate("[audio.volume, document.visibilityState, ...Array.from(document.querySelectorAll('.meter div'), bar=>bar.style.cssText)]"));
  assert.equal(await evaluate("document.querySelector('.master .meter div').style.getPropertyValue('--level')"),"100.0%");
  await evaluate("audio.pause(); const dt=new DataTransfer(); dt.items.add(new File(['[00:00]Whole line\\n[00:06]<00:06>Two <00:07>words'],'mixed.lrc')); lyricFile.files=dt.files; lyricFile.dispatchEvent(new Event('change'))");
  for (const t of [3,7.2,3]) {
    await evaluate("audio.currentTime="+t);
    await wait(350);
    assert.ok(await evaluate("[previewCurrent,testStage.document.querySelector('#current')].every(el=>"+
      (t<6 ? "el.textContent==='Whole line' && !el.children.length && getComputedStyle(el).color==='rgb(255, 235, 22)'" :
             "!el.classList.contains('line-timed') && el.querySelector('.word-current')?.textContent==='words'")+")"));
  }
  console.log("Mixed timing and reverse seek passed on stage and preview");
  await evaluate("document.querySelector('[data-mute=master]').click();later.click();document.getElementById('stop').click()");
  await wait(450);
  assert(await evaluate("!trackTitle.textContent && !audio.hasAttribute('src') && audio.paused && !document.querySelector('tr.selected') && queueRows.children.length===5 && !nextSong.disabled && testStage.document.querySelector('.singalong').hidden && !testStage.document.querySelector('button')"));
  console.log("Mouse drag, insertion and empty stage after Stop passed");
  await evaluate("catalogRows.children[1].querySelector('[title=\"В пак\"]').click();packTab.click()");
  await wait(400);await shot("pack");
  await send("Page.reload");await wait(850);
  assert.deepEqual(await evaluate("[queueRows.children.length,packRows.children.length,offset.textContent,favoritesCount.textContent,historyCount.textContent]"),[5,1,"+0.25s","1","1"]);
  await evaluate("nextSong.click()");
  for(let i=0;i<60 && await evaluate("queueRows.children.length===5");i++)await wait(100);
  console.log("Queue transport",await evaluate("[audio.currentSrc,audio.readyState,audio.error?.message, document.getElementById('status').textContent]"));
  assert.equal(await evaluate("queueRows.children.length"),4);
  await evaluate("document.getElementById('stop').click()");
  await evaluate("Array.from(catalogRows.querySelectorAll('.song-name')).find(b=>b.textContent==='Ночной экспресс').click()");
  for(let i=0;i<60 && !await evaluate("audio.readyState>=2");i++)await wait(100);
  assert.ok(await evaluate(`import('/lyrics.js').then(m=>{
    const xml='<tt xmlns="http://www.w3.org/ns/ttml" xmlns:ttm="urn:test"><body><p begin="00:01"><span begin="1s" end="1.5s">Раз</span> <span begin="3s" end="5s">два</span><span ttm:role="x-translation">skip</span></p></body></tt>';
    const [l]=m.parseLyrics(m.ttmlToLrc(xml));
    return l.text==='Раз два' && l.words[0].space && m.wordProgress(l,0,2)===1 &&
      m.wordProgress(l,1,4)===.5 && !m.cue([l],5).active;
  })`));
  for (const file of process.argv.slice(2).filter(arg=>arg!=="--screens")) {
    const xml=JSON.stringify(fs.readFileSync(file,"utf8"));
    const count=await evaluate("import('/lyrics.js').then(m=>m.parseLyrics(m.ttmlToLrc("+xml+")).filter(l=>l.words.length>1).length)");
    console.log(file, count, "word-timed lines");
    assert.ok(count>0);
  }
  await send("Fetch.enable",{patterns:[{urlPattern:"https://i.ytimg.com/*"},{urlPattern:"https://www.youtube.com/embed/*"}]});
  await evaluate("saveClip.click()");
  await evaluate(`window.realFetch=fetch;window.fetch=(url,options)=>url==='/api/youtube/search' ?
    Promise.resolve(Response.json({job:'fixture'})) : url==='/api/job/fixture' ?
    Promise.resolve(Response.json({state:'ready',result:{tracks:[{id:'abcdefghijk',raw_title:'Live',duration:12},{id:'01234567890',raw_title:'Studio',duration:14}]}})) : realFetch(url,options);
    clipSearch.click()`);
  await wait(200);
  assert.ok(await evaluate("window.beforePreview=audio.currentSrc;clipResults.lastChild.querySelector('.thumb').click();mediaPreview.open && previewHost.firstChild.src.includes('/embed/01234567890') && !clipSource.value"));
  await wait(180);
  assert.ok(await evaluate("previewChoose.click();clipSource.value.endsWith('01234567890') && audio.currentSrc===beforePreview"));
  await wait(100);
  assert.ok(await evaluate("!previewHost.firstChild"));
  await evaluate("clipDialog.close();packTab.click();packRows.querySelector('button').click();clipQuery.value='test';clipSearch.click()");
  await wait(200);
  await evaluate("clipResults.firstChild.querySelector('.thumb').click();previewChoose.click();startClip.click()");
  await wait(400);
  assert.ok(await evaluate("!clipDialog.open && packRows.querySelector('button').title==='Live'"));
  await evaluate("document.getElementById('open').click(); searchQuery.value='test';searchButton.click()");
  await wait(350);
  assert.ok(await evaluate("searchResults.querySelector('.thumb').click();mediaPreview.open && previewHost.firstChild.src.includes('/embed/abcdefghijk') && audio.currentSrc===beforePreview"));
  await evaluate("mediaPreview.close();sourceDialog.close()");
  await wait(150);
  assert.ok(await evaluate("!previewHost.firstChild"));
  await send("Fetch.disable");
  await evaluate("window.fetch=realFetch;deskTab.click();saveClip.click()");
  assert.ok(await evaluate("clipDialog.open && clipPermission.required && !clipPermission.checked && replaceClip.required && !replaceClipRow.hidden"));
  await evaluate("clipDialog.close();earlier.click();earlier.click();songSettings.click()");
  await choose("#coverFile","karaoke/web/harbor.jpg");
  for(let i=0;i<35 && !(await evaluate("coverPreview.querySelector('img')?.naturalWidth"));i++)await wait(100);
  assert.equal(await evaluate("coverPreview.querySelector('img')?.naturalWidth"),500);
  await shot("settings");
  await evaluate("songDialog.close()");
  await send("Page.reload");await wait(1000);
  await evaluate("Array.from(catalogRows.querySelectorAll('.song-name')).find(b=>b.textContent==='Ночной экспресс').click()");
  for(let i=0;i<60 && !await evaluate("audio.readyState>=2 && previewIntro.querySelector('img')?.naturalWidth");i++)await wait(100);
  assert.equal(await evaluate("offset.textContent"),"-0.50s");
  assert.equal(await evaluate("previewIntro.querySelector('img')?.naturalWidth"),500);
  await evaluate("offset.click()");
  assert.ok(await evaluate("!previewFrame.querySelector('.scene-image').hidden || previewFrame.querySelector('.scene-image').src.includes('/scene/')"));
  await evaluate("mixVideo.value=30;mixVideo.dispatchEvent(new Event('input'))");
  assert.ok(await evaluate("!clip.muted && Math.abs(clip.volume-.3)<.03"));
  await evaluate("mixVideo.value=0;mixVideo.dispatchEvent(new Event('input'))");
  await evaluate("document.getElementById('play').click()");
  await wait(1300);
  assert(await evaluate("!clip.paused && Math.abs(clip.currentTime-audio.currentTime)<.35 && previewCurrent.textContent.length>0 && previewNext.textContent.length>0"));
  assert.ok(await evaluate("packRows.querySelector('button').title==='Live'"));
  await evaluate("window.testStage=window.open('/stage','teststage');void 0");
  await wait(900);
  assert.ok(await evaluate("[clip,testStage.document.querySelector('#stageVideo')].every(v=>v.videoHeight===320 && v.videoWidth===180 && Math.abs(v.clientWidth/v.clientHeight-16/9)<.02 && getComputedStyle(v).objectFit==='contain')"));
  await send("Page.bringToFront");
  await evaluate("document.getElementById('stop').click();packTab.click();packRows.querySelector('button:last-child').click();deskTab.click();Array.from(catalogRows.querySelectorAll('.song-name')).find(b=>b.textContent==='Ночной экспресс').closest('tr').querySelector('[title=\"В пак\"]').click();packTab.click();packPermission.click();packBuild.click()");
  for(let i=0;i<30 && await evaluate("packExport.hidden");i++)await wait(250);
  assert.equal(await evaluate("packExport.hidden"),false,await evaluate("packStatus.textContent+packErrors.textContent"));
  console.log("Stage, clip sync, muted master and ZIP build passed");
  await evaluate("deskTab.click();Array.from(catalogRows.querySelectorAll('.song-name')).find(b=>b.textContent==='Под луной').click();document.getElementById('play').click()");
  for(let i=0;i<60 && !await evaluate("audio.currentTime>.7");i++)await wait(100);
  const probe=async (o,b,v)=>{
    await evaluate("[mixOriginal,mixBacking,mixVoice].forEach((el,i)=>{el.value=["+[o,b,v]+" ][i];el.dispatchEvent(new Event('input'))})");
    await wait(260);
    return evaluate("taps.map(tap=>{const data=new Float32Array(tap.frequencyBinCount);tap.getFloatFrequencyData(data);return [430,880,1320,1760,3500].map(f=>Math.round(Math.max(-150,data[Math.round(f*tap.fftSize/tap.context.sampleRate)])))})");
  };
  const dry=await probe(0,100,0), guide=await probe(0,100,25);
  const full=await probe(0,100,100), original=await probe(100,0,0), solo=await probe(0,0,100);
  console.log("Master L/R dB at 430, 880, 1320, 1760, 3500 Hz", {dry,guide,full,original,solo});
  for(const side of [0,1]){
    assert(dry[side][side]>-35 && dry[side][1-side]<-65);
    assert(solo[side][4]>-35 && guide[side][4]<-65);
    assert(Math.abs(guide[side][side]-dry[side][side])<2);
    assert(Math.abs(guide[side][side+2]-original[side][side+2]+12)<2);
    assert(Math.abs(full[side][side+2]-original[side][side+2])<2);
  }
  await evaluate("audio.currentTime=6");
  const afterSeek=await probe(0,100,25);
  assert(Math.abs(afterSeek[0][0]-guide[0][0])<2 && afterSeek[0][4]<-65);
  await evaluate("document.getElementById('stop').click()");
  await evaluate("deskTab.click();document.getElementById('open').click()");
  await choose("#localAudio","karaoke/web/demo.wav");
  await wait(700);
  assert.equal(await evaluate("trackTitle.textContent"),"demo");
  await evaluate("later.click();later.click();later.click()");
  await wait(250);
  await send("Page.reload");await wait(1000);
  await evaluate("document.getElementById('open').click()");
  await choose("#localAudio","karaoke/web/demo.wav");
  await wait(650);
  assert.equal(await evaluate("offset.textContent"),"+0.75s");
  console.log("Cover replacement, local and catalog offsets survived reload");
  await evaluate("audio.currentTime=audio.duration-3.5");
  await wait(300);
  assert(await evaluate("!document.querySelector('.outro-card').hidden && document.querySelector('.outro-card strong').textContent==='demo'"));
  await shot("outro");
  await evaluate("audio.currentTime=audio.duration-0.7; play.click()");
  await wait(1100);
  assert(await evaluate("!trackTitle.textContent && !audio.hasAttribute('src') && document.querySelector('.outro-card').hidden && !previewFrame.classList.contains('ending')"));
  const catalogEdit=async (key, action, pack) => evaluate(
    "fetch('/api/catalog/edit',{method:'POST',headers:{'Content-Type':'application/json','X-Karaoke':'1'},body:"+
    JSON.stringify(JSON.stringify({key,action,pack}))+"}).then(response=>response.status)");
  const key=name=>path.basename(name);
  assert.equal(await catalogEdit(key(first),"move","Pack One"),200);
  assert.equal(await catalogEdit(key(probeSong),"move","Pack Two"),200);
  assert.equal(await catalogEdit(key(first),"move","Pack Two"),200);
  assert.equal(await evaluate("fetch('/api/catalog/packs').then(r=>r.json()).then(names=>names.includes('Pack One'))"),true);
  assert.equal(await catalogEdit(key(first),"remove"),200);
  assert.equal(await evaluate("fetch('/api/library').then(r=>r.json()).then(rows=>rows.some(row=>row.key==="+JSON.stringify(key(first))+"))"),false);
  assert.equal(fs.readdirSync(path.join(cache,"catalog-trash")).length,1);
  await evaluate("appTheme.value='dark';appTheme.dispatchEvent(new Event('change'))");
  assert.equal(await evaluate("document.documentElement.dataset.theme"),"dark");
  for(let i=0;i<20 && await evaluate("fetch('/api/session').then(r=>r.json()).then(data=>data.theme!=='dark')");i++) await wait(100);
  await send("Page.reload");
  await wait(700);
  assert.equal(await evaluate("document.documentElement.dataset.theme"),"dark");
  await shot("dark");
  console.log("Song outro and catalog move/removal passed");
  await send("Page.navigate",{url:"file:///"+path.resolve("Offline-Demo.html").replaceAll("\\","/")});
  await wait(1100);
  assert.equal(await evaluate("lyrics.querySelectorAll('.line').length"),4);
  console.log("Session restore, playback, queue, mixer and pack draft passed");
  assert.deepEqual(errors,[]);
} finally {
  if(errors.length)console.log(errors);
  if(send)send("Browser.close").catch(()=>{});
  server.stdin.end("quit\n");
  await wait(850);
  if(edge.exitCode===null)edge.kill();
  if(server.exitCode===null)server.kill();
  fs.rmSync(dir,{recursive:true,force:true,maxRetries:5});
}
