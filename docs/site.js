"use strict";

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const clamp = (value, low = 0, high = 1) => Math.min(high, Math.max(low, value));
const calm = matchMedia("(prefers-reduced-motion: reduce)");

/* ---------- Words: spoken ones stretch, typed ones hold still ---------- */

// "um" and "uh" are fillers. "heard>typed" is a word whose typed form differs.
// A trailing number sets how loudly it was said, 0 to 9.
function phrase(source) {
  return source.split(" ").map(item => {
    const [, heard, typed, loud] = item.match(/^([^>\d]+)(?:>([^\d]+))?(\d)?$/);
    const filler = /^(um+|uh+|hmm+)$/i.test(heard);
    return { heard, typed: filler ? null : typed || heard, loud: (loud ?? 5) / 9 };
  });
}
const spokenStyle = loud => `"wght" ${Math.round(300 + 480 * loud)}, "wdth" ${Math.round(78 + 44 * loud)}`;
const TYPED_STYLE = '"wght" 600, "wdth" 90';

class Speech {
  constructor(host) {
    this.host = host;
    this.words = [];
    this.ghost = document.createElement("div");
    this.ghost.className = "ghost";
    host.append(this.ghost);
  }
  measure(entries, typed) {
    this.ghost.classList.toggle("typed-width", Boolean(typed));
    this.ghost.replaceChildren();
    const spans = entries.map(([text, style]) => {
      const span = document.createElement("span");
      span.textContent = text;
      span.style.fontVariationSettings = style;
      this.ghost.append(span, " ");
      return span;
    });
    const spots = spans.map(span => [span.offsetLeft, span.offsetTop]);
    this.ghost.replaceChildren();
    return spots;
  }
  clear() {
    this.words.forEach(word => word.remove());
    this.words = [];
    this.host.classList.remove("heard", "long");
  }
  // Show the first `count` tokens as they were spoken.
  speak(tokens, count = tokens.length) {
    const spots = this.measure(tokens.map(token => [token.heard, spokenStyle(token.loud)]));
    tokens.forEach((token, index) => {
      let word = this.words[index];
      const [x, y] = spots[index];
      if (!word) {
        word = document.createElement("span");
        word.className = "word";
        word.style.cssText = `font-variation-settings:"wght" 150,"wdth" 75;transform:translate(${x}px,${y}px)`;
        this.host.append(word);
        this.words.push(word);
        word.offsetWidth; // commit the thin starting state so it can swell
      }
      const said = index < count;
      word.textContent = token.heard;
      word.classList.toggle("filler", !token.typed);
      word.style.transform = `translate(${x}px,${y}px)`;
      word.style.opacity = said ? 1 : 0;
      word.style.fontVariationSettings = said ? spokenStyle(token.loud) : '"wght" 150, "wdth" 75';
    });
  }
  // Drop the fillers and settle every word where typed text would put it.
  settle(tokens) {
    const kept = tokens.filter(token => token.typed);
    const spots = this.measure(kept.map(token => [token.typed, TYPED_STYLE]), true);
    let place = 0;
    tokens.forEach((token, index) => {
      const word = this.words[index];
      if (!word) return;
      if (!token.typed) {
        word.style.opacity = 0;
        word.style.fontVariationSettings = '"wght" 150, "wdth" 75';
        return;
      }
      const [x, y] = spots[place++];
      word.textContent = token.typed;
      word.style.opacity = 1;
      word.style.transform = `translate(${x}px,${y}px)`;
      word.style.fontVariationSettings = TYPED_STYLE;
    });
  }
}

/* ---------- The key: one object that travels between slots ---------- */

const keyButton = $(".key");
const canvas = $("canvas", keyButton);
const slots = Object.fromEntries($$(".slot").map(slot => [slot.dataset.slot, slot]));
const reel = $(".reel");
const stage = $(".stage");
const narrow = matchMedia("(max-width: 820px), (max-aspect-ratio: 1/1)");
const themeColor = $('meta[name="theme-color"]');
const cap = window.createKey?.(canvas);
const pose = { press: 0, live: 0, x: 0, y: 0 };
const goal = { press: 0, live: 0, x: 0, y: 0 };
let speed = 0, painting = 0, baseSize = 0, heldByHand = false, heldByScene = false, heldByCommand = false;

function paint() {
  painting = 0;
  // A stiff spring for the cap, plain easing for light and tilt.
  speed = (speed + (goal.press - pose.press) * .34) * .56;
  pose.press += speed;
  pose.live += (goal.live - pose.live) * .22;
  pose.x += (goal.x - pose.x) * .12;
  pose.y += (goal.y - pose.y) * .12;
  if (calm.matches) Object.assign(pose, goal);
  const moving = Object.keys(goal).some(name => Math.abs(goal[name] - pose[name]) > .002) || Math.abs(speed) > .002;
  if (!moving) { Object.assign(pose, goal); speed = 0; }
  cap.draw(pose);
  if (moving) wake();
}
function wake() {
  if (cap && !cap.lost && !painting) painting = requestAnimationFrame(paint);
}

function refreshLive() {
  const live = heldByHand || heldByCommand;
  goal.press = goal.live = live || heldByScene ? 1 : 0;
  document.body.classList.toggle("lit", heldByScene && !live);
  document.body.classList.toggle("live", live);
  themeColor.content = live ? "#ff6a1a" : "#dfe2e4";
  wake();
}

function placeKey() {
  const vh = innerHeight;
  const top = scrollY;
  const stageTop = reel.getBoundingClientRect().top + top;
  let slot = slots.hero.getBoundingClientRect(), scene = false;
  if (narrow.matches) {
    // No room to travel past the text: leave with the hero, arrive with the stage.
    const park = slots.stage.getBoundingClientRect();
    if (!flat && park.top < vh) { slot = park; scene = true; }
  } else if (!flat && top > vh * .1) {
    const park = slots.stage.getBoundingClientRect();
    // Follow the stage slot, but leave the hero slot gradually.
    const t = clamp((top - vh * .1) / (stageTop - vh * .1));
    const ease = t * t * (3 - 2 * t);
    const mix = (from, to) => from + (to - from) * ease;
    slot = { left: mix(slot.left, park.left), top: mix(slot.top, park.top), width: mix(slot.width, park.width) };
    scene = t > .6;
  }
  const end = slots.end.getBoundingClientRect();
  if (end.top < vh * 1.3) { slot = end; scene = false; }
  keyButton.style.transform = `translate(${slot.left}px,${slot.top}px) scale(${slot.width / baseSize})`;
  keyButton.classList.toggle("scene", scene);
  keyButton.classList.add("placed");
  // Light spreads from the key, or from the lower right when it is off screen.
  const away = slot.top + slot.width < 0 || slot.top > vh;
  if (!heldByCommand) lightFrom(away ? innerWidth : slot.left + slot.width * .5, away ? vh : slot.top + slot.width * .52);
  document.documentElement.style.setProperty("--r", slot.width * .8 + "px");
}
function lightFrom(x, y) {
  document.documentElement.style.setProperty("--x", x + "px");
  document.documentElement.style.setProperty("--y", y + "px");
}

function sizeKey() {
  baseSize = slots.hero.getBoundingClientRect().width;
  keyButton.style.width = keyButton.style.height = baseSize + "px";
  if (!cap) return;
  cap.size(Math.round(Math.min(baseSize * Math.min(devicePixelRatio, 2), 1300)));
  cap.draw(pose);
  keyButton.classList.toggle("drawn", !cap.lost);
}

if (matchMedia("(hover: hover)").matches && !calm.matches) {
  addEventListener("pointermove", event => {
    goal.x = (event.clientX / innerWidth) * 2 - 1;
    goal.y = 1 - (event.clientY / innerHeight) * 2;
    wake();
  }, { passive: true });
}

/* ---------- Holding the key in the hero ---------- */

const hero = $(".hero");
const heroSpeech = new Speech($(".speech", hero));
const hint = $("#hint");
const result = $("#result");
const voice = $("#voice");
const HEADLINE = phrase("um4 hold>Hold9 a4 key>key,8 talk>talk,9 and3 uh5 your5 mac>Mac8 types6 it>it.5");
const SAMPLES = [
  "um4 can>Can5 you4 move8 the3 design6 review7 to4 uh6 Thursday>Thursday?9",
  "hmm6 the>The4 red9 one5 looks5 better8 but4 uh5 make5 it4 bigger>bigger.9",
  "uh5 tell>Tell5 mom8 I4 land6 at4 six8 and3 I'm>I’m5 um6 starving>starving.9",
].map(phrase);
const onMac = /^Mac/.test(navigator.platform) && !navigator.maxTouchPoints;
const REST = onMac ? "Hold this, or your real right Option key" : "Hold this key down";
let take = null, sample = 0, restore = 0;
hint.textContent = REST;

function say(text) { if (hint.textContent !== text) hint.textContent = text; }

function resetHeadline() {
  clearTimeout(restore);
  hero.classList.remove("speaking");
  heroSpeech.host.classList.add("still");
  heroSpeech.clear();
  heroSpeech.host.offsetWidth;
  heroSpeech.host.classList.remove("still");
  say(REST);
}

function endTake(tokens, message) {
  clearInterval(take?.timer);
  take = null;
  heldByHand = false;
  refreshLive();
  if (!tokens?.some(token => token.typed)) {
    resetHeadline();
    if (message) say(message);
    return;
  }
  heroSpeech.speak(tokens);
  heroSpeech.settle(tokens);
  if (tokens === HEADLINE) { restore = setTimeout(resetHeadline, 620); return; }
  result.textContent = tokens.map(token => token.typed).filter(Boolean).join(" ");
  say(message || "Typed. Hold to go again");
  restore = setTimeout(resetHeadline, 6500);
}

// A sample talks for as long as the key is held, and stops where you let go.
function startSample(tokens, pace = 235) {
  const current = take = { tokens, count: 0, sample: true, since: performance.now() };
  hero.classList.add("speaking");
  heroSpeech.clear();
  heroSpeech.speak(tokens, 0);
  say("Sample dictation. Let go to type it");
  const step = () => {
    if (take !== current) return;
    current.count = Math.min(tokens.length, current.count + 1);
    heroSpeech.speak(tokens, current.count);
    if (current.count === tokens.length) clearInterval(current.timer);
  };
  current.timer = setInterval(step, pace);
  setTimeout(step, 60);
}

function finishSample() {
  const { tokens, count, since } = take;
  if (performance.now() - since < 350) { endTake(null, "Keep holding while you talk"); return; }
  if (count === tokens.length) { endTake(tokens); return; }
  // Let go early: type what was said so far.
  const said = tokens.slice(0, count).map(token => ({ ...token }));
  const last = said.findLast(token => token.typed);
  if (last) last.typed = last.typed.replace(/[.,?]*$/, ".");
  endTake(said);
}

function hold() {
  if (take) { if (!take.auto) return; clearInterval(take.timer); take = null; }
  clearTimeout(restore);
  heldByHand = true;
  refreshLive();
  if (voice.getAttribute("aria-pressed") === "true" && inHero()) startVoice();
  else if (inHero()) startSample(SAMPLES[sample++ % SAMPLES.length]);
  else take = { end: true };
}
function release() {
  if (!take || take.auto) return;
  if (take.end) { take = null; heldByHand = false; refreshLive(); return; }
  if (take.sample) finishSample(); else stopVoice();
}
const inHero = () => scrollY < innerHeight * .75;
const inEnd = () => slots.end.getBoundingClientRect().top < innerHeight;

keyButton.addEventListener("pointerdown", event => {
  if (event.button || !event.isPrimary) return;
  event.preventDefault();
  keyButton.focus({ preventScroll: true, focusVisible: false });
  keyButton.setPointerCapture(event.pointerId);
  hold();
});
for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) keyButton.addEventListener(type, release);
keyButton.addEventListener("contextmenu", event => event.preventDefault());
const isHoldKey = event => event.code === "AltRight" ||
  (event.target === keyButton && (event.code === "Space" || event.code === "Enter"));
addEventListener("keydown", event => {
  if (!isHoldKey(event) || heldByScene || !(inHero() || inEnd())) return;
  event.preventDefault();
  if (!event.repeat) hold();
});
addEventListener("keyup", event => { if (isHoldKey(event)) release(); });
addEventListener("blur", release);
document.addEventListener("visibilitychange", () => { if (document.hidden) release(); });

/* ---------- The visitor's own voice, through the browser's speech service ---------- */

const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
voice.hidden = !Recognition || !navigator.mediaDevices?.getUserMedia;
voice.addEventListener("click", () => {
  const on = voice.getAttribute("aria-pressed") !== "true";
  voice.setAttribute("aria-pressed", String(on));
  voice.textContent = on ? "Using your voice" : "Try your own voice";
  keyButton.setAttribute("aria-label", on ? "Hold to dictate with your microphone" : "Hold to try a sample dictation");
  say(on ? "Your browser will transcribe. Hold and talk" : REST);
});

function cleaned(tokens) {
  const out = tokens.map(token => ({ ...token }));
  const kept = out.filter(token => token.typed);
  if (kept.length) {
    kept[0].typed = kept[0].typed[0].toUpperCase() + kept[0].typed.slice(1);
    const last = kept[kept.length - 1];
    if (!/[.!?]$/.test(last.typed)) last.typed += ".";
  }
  return out;
}

async function startVoice() {
  const current = take = { tokens: [], peak: 0 };
  hero.classList.add("speaking");
  heroSpeech.clear();
  say("Waiting for your microphone");
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    if (take !== current) { stream.getTracks().forEach(track => track.stop()); return; }
    current.stream = stream;
    const context = current.context = new AudioContext();
    const analyser = context.createAnalyser();
    const wave = new Float32Array(analyser.fftSize);
    context.createMediaStreamSource(stream).connect(analyser);
    current.timer = setInterval(() => {
      analyser.getFloatTimeDomainData(wave);
      const level = Math.sqrt(wave.reduce((sum, value) => sum + value * value, 0) / wave.length);
      current.peak = Math.max(current.peak * .9, level);
    }, 50);
    const recognition = current.recognition = new Recognition();
    recognition.lang = navigator.language.startsWith("en") ? navigator.language : "en-US";
    recognition.continuous = recognition.interimResults = true;
    recognition.onresult = event => {
      if (take !== current) return;
      const words = Array.from(event.results, item => item[0].transcript.trim()).join(" ").split(/\s+/).filter(Boolean).slice(-26);
      current.tokens = words.map((heard, index) => ({
        heard,
        typed: /^(um+|uh+|hmm+)[,.]?$/i.test(heard) ? null : heard,
        loud: current.tokens[index]?.loud ?? clamp(current.peak * 7, .12, 1),
      }));
      heroSpeech.words.splice(words.length).forEach(word => word.remove());
      heroSpeech.host.classList.toggle("long", words.length > 11);
      heroSpeech.speak(current.tokens);
    };
    recognition.onerror = event => {
      if (take !== current || event.error === "no-speech") return;
      closeVoice(current);
      endTake(null, event.error === "not-allowed" ? "Your browser blocked the microphone" : "Your browser couldn’t transcribe that");
    };
    recognition.onend = () => {
      if (take !== current) return;
      closeVoice(current);
      endTake(cleaned(current.tokens), current.tokens.length ? "" : "Nothing heard. Hold and try again");
    };
    recognition.start();
    say("Listening. Let go to type it");
  } catch (error) {
    if (take !== current) return;
    closeVoice(current);
    endTake(null, error.name === "NotAllowedError" ? "Your browser blocked the microphone" : "No microphone found");
  }
}
function closeVoice(session) {
  clearInterval(session.timer);
  clearTimeout(session.limit);
  session.stream?.getTracks().forEach(track => track.stop());
  if (session.context?.state !== "closed") session.context?.close();
}
function stopVoice() {
  const current = take;
  if (current.stopping) return;
  if (!current.recognition) { closeVoice(current); endTake(null, "Microphone ready. Hold and talk"); return; }
  current.stopping = true;
  closeVoice(current);
  heldByHand = false;
  refreshLive();
  say("Finishing the last words");
  current.limit = setTimeout(() => { if (take === current) endTake(cleaned(current.tokens)); }, 3000);
  try { current.recognition.stop(); } catch { endTake(cleaned(current.tokens)); }
}

/* ---------- Scenes, driven only by scroll position ---------- */

const SCENES = [
  "um5 are>Are5 we4 still8 on6 for4 uh6 lunch9 at3 one>one?7",
  "bullet9 book6 the3 train8",
  "run>Run7 the3 tests8 and3 fix9 whatever6 broke7 in3 the3 parser>parser.8",
  "ask>Ask5 Catherine>Katharine9 to3 send6 the3 signed7 contract8 today>today.6",
].map(phrase);
const stageSpeech = new Speech($(".speech", stage));
const titles = $$(".titles li");
const windows = $$(".win", stage);
const pill = $(".pill");
let flat = false, shown = { scene: 0, step: "" };

function playStage() {
  if (flat) return;
  const box = reel.getBoundingClientRect();
  const travel = box.height - innerHeight;
  const progress = clamp(-box.top / travel, 0, .9999) * SCENES.length;
  const scene = Math.floor(progress);
  const p = progress - scene;
  const tokens = SCENES[scene];
  // Speech takes the first part of each scene. The typed result holds for the rest,
  // so it is on screen however fast you scroll.
  const count = Math.ceil(clamp((p - .06) / .32) * tokens.length);
  const step = box.top > innerHeight * .15 || p < .06 ? "before" : p < .42 ? "speak" + count : "typed";
  if (shown.scene === scene && shown.step === step) return;
  const previous = shown;
  shown = { scene, step };

  if (previous.scene !== scene) {
    stageSpeech.clear();
    titles.forEach((title, index) => title.classList.toggle("on", index === scene));
    windows.forEach((win, index) => {
      win.classList.toggle("on", index === scene);
      win.classList.toggle("past", index < scene);
      if (index !== scene) win.classList.remove("pasted");
    });
  }
  const speaking = step.startsWith("speak"), typed = step === "typed";
  heldByScene = speaking;
  refreshLive();
  windows[scene].classList.toggle("pasted", typed);
  pill.classList.toggle("on", speaking || typed);
  pill.classList.toggle("done", typed);
  $("span", pill).textContent = typed ? "Inserted" : "Dictating";
  if (step === "before") stageSpeech.clear();
  else stageSpeech.speak(tokens, typed ? tokens.length : count);
  stageSpeech.host.classList.toggle("heard", typed);
}

/* ---------- Voice commands ---------- */

const COMMANDS = [
  ["Meet me at five.", "Meet me at six.", "Replaces what you just dictated."],
  ["Meet me at five.", "", "Removes what you just dictated. If you’ve edited it since, Bolo leaves it alone."],
  ["I’ll, like, probably get you those notes at some point after lunch, if that’s okay.", "I’ll probably send you the notes after lunch, if that’s okay.", "Tightens the wording and keeps your meaning."],
  ["I need a trip plan, somewhere near Seattle, two days, with hikes, and give me the distances.", "Goal: Plan a two-day hiking trip near Seattle.\n- Include the distance of each hike.", "Turns a ramble into a prompt for an AI assistant."],
  ["Look it up with tab only.", "Look it up with Tavily.", "Saves the fix. Bolo gets it right from your next dictation on."],
];
const paper = $(".paper");
const commandButtons = $$(".lines button");
let commandTimer;
commandButtons.forEach((button, index) => button.addEventListener("click", () => {
  commandButtons.forEach(other => other.setAttribute("aria-pressed", String(other === button)));
  const [before, after, note] = COMMANDS[index];
  clearTimeout(commandTimer);
  const box = paper.getBoundingClientRect();
  heldByCommand = !calm.matches;
  lightFrom(box.left + box.width / 2, box.top + box.height / 2);
  refreshLive();
  paper.classList.add("hearing");
  $(".before", paper).textContent = before;
  $(".after", paper).textContent = after;
  $(".note", paper).textContent = note;
  commandTimer = setTimeout(() => {
    heldByCommand = false;
    refreshLive();
    paper.classList.remove("hearing");
  }, calm.matches ? 0 : 900);
}));

/* ---------- The microphone drawing ---------- */

const wave = $(".wave");
const BARS = 110;
for (let index = 0; index < BARS; index++) {
  const at = index / BARS, bar = document.createElement("i");
  let height = 0;
  if (at >= .24 && at < .7) {
    const talk = (at - .24) / .46;
    const syllables = Math.abs(Math.sin(talk * 31) * Math.sin(talk * 12.3 + .6));
    height = .1 + .9 * syllables * (.6 + .4 * Math.sin(index * 2.4)) * Math.min(1, talk * 12, (1 - talk) * 9);
    bar.className = "hot";
  } else if (at >= .7 && at < .76) {
    height = .05;
    bar.className = "hot tail";      // the short recording after you let go
  }
  bar.style.setProperty("--h", Math.max(0, height).toFixed(3));
  wave.append(bar);
}

/* ---------- Copy, download link ---------- */

$("#copy").addEventListener("click", async event => {
  const button = event.currentTarget;
  try {
    await navigator.clipboard.writeText($("#command").textContent);
    button.textContent = "Copied";
  } catch {
    getSelection().selectAllChildren($("#command"));
    button.textContent = "Press ⌘C";
  }
  setTimeout(() => { button.textContent = "Copy"; }, 2500);
});

// A phone can't run Bolo, so the button hands the page to the visitor's Mac instead.
if (/iPhone|Android/.test(navigator.userAgent) && navigator.share) {
  $$("[data-download]").forEach(link => {
    link.textContent = link.classList.contains("small") ? "Send to Mac" : "Send to my Mac";
    link.addEventListener("click", event => {
      event.preventDefault();
      navigator.share({ title: document.title, url: "https://a692570.github.io/bolo/" }).catch(() => {});
    });
  });
}

// Point the download buttons at the newest DMG. Without this they open the release page.
(async () => {
  try {
    const response = await fetch("https://api.github.com/repos/a692570/bolo/releases/latest", { credentials: "omit", referrerPolicy: "no-referrer" });
    if (!response.ok) return;
    const { tag_name: tag, assets } = await response.json();
    const file = /^v\d+\.\d+\.\d+$/.test(tag) && assets.find(({ name }) => /^Bolo-[\d.]+(-preview)?\.dmg$/.test(name));
    if (!file) return;
    $$("[data-download]").forEach(link => { link.href = `https://github.com/a692570/bolo/releases/download/${tag}/${file.name}`; });
    $("#release").textContent = `Version ${tag.slice(1)}${file.name.includes("preview") ? " preview" : ""}, macOS 12 or later`;
  } catch { /* The release page link still works. */ }
})();

/* ---------- Start ---------- */

let queued = 0;
function onScroll() {
  queued ||= requestAnimationFrame(() => { queued = 0; placeKey(); playStage(); });
}
function layout() {
  flat = calm.matches || innerHeight < 520;
  document.documentElement.classList.toggle("flat", flat);
  windows.forEach(win => { if (flat) win.classList.add("pasted"); });
  if (flat) { heldByScene = false; stageSpeech.clear(); refreshLive(); }
  shown = { scene: -1, step: "" };
  sizeKey();
  placeKey();
  playStage();
}
addEventListener("scroll", onScroll, { passive: true });
let lastWidth = 0;
addEventListener("resize", () => {
  // Phones resize on every toolbar change; only a new width needs a full layout.
  if (innerWidth === lastWidth && "ontouchstart" in window) { onScroll(); return; }
  lastWidth = innerWidth;
  if (!take) resetHeadline();
  layout();
});
calm.addEventListener("change", layout);
lastWidth = innerWidth;

document.fonts.ready.then(() => {
  layout();
  if (calm.matches || scrollY > 40 || document.hidden) return;
  // The headline is dictated: the key presses itself once, says it, and types it.
  setTimeout(() => {
    if (take || scrollY > 40) return;
    heldByHand = true;
    refreshLive();
    startSample(HEADLINE, 150);
    take.auto = true;
    say(REST);
    const intro = take;
    setTimeout(() => { if (take === intro) endTake(HEADLINE); }, 150 * HEADLINE.length + 380);
  }, 1300);
});
