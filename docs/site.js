"use strict";

const $ = selector => document.querySelector(selector);
const $$ = selector => document.querySelectorAll(selector);
const reduced = matchMedia("(prefers-reduced-motion: reduce)");
const menu = $("#menu");
function toggleMenu(open) {
  menu.setAttribute("aria-expanded", String(open));
  $("#navigation").classList.toggle("open", open);
  menu.querySelector("use").setAttribute("href", "assets/icons.svg#" + (open ? "x" : "menu"));
}
menu.onclick = () => toggleMenu(menu.getAttribute("aria-expanded") !== "true");
document.addEventListener("click", event => {
  if (!menu.contains(event.target)) toggleMenu(false);
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && menu.getAttribute("aria-expanded") === "true") {
    toggleMenu(false);
    menu.focus();
  }
});

const examples = [
  [$("#spoken").textContent, $("#explanation").textContent, $("#example-output").textContent],
  ["“Actually, meet me at six.”", "Replace the last dictation while it’s still next to your cursor. Bolo leaves it alone if you’ve edited it.", "Meet me at six."],
  ["“Bullet book the train”", "Say “bullet” before each item. Say “new paragraph” when you’re ready to move on.", "- Pack the tent\n- Book the train"],
  ["“Bolo, polish that.”", "Ask the configured language model to tighten the previous dictation. For example, “I’ll, um, get you those notes after lunch” becomes:", "I’ll send you the notes after lunch."],
  ["“Bolo, prompt that.”", "Turn your last dictation into a prompt for an AI assistant. Here’s an example for a weekend trip.", "Plan a two-day hike near Seattle. Include trail distances and campsites."],
  ["“Scratch that.”", "Remove your last dictation. If the cursor moved or the text changed, Bolo leaves the document untouched.", "Dictation removed."],
];
function choices(selector, select) {
  const group = $$(selector);
  group.forEach(button => button.onclick = () => {
    group.forEach(item => item.setAttribute("aria-pressed", String(item === button)));
    select(button);
  });
}
choices("[data-example]", button => {
  const example = examples[button.dataset.example];
  ["#spoken", "#explanation", "#example-output"].forEach((id, index) => {
    $(id).textContent = example[index];
  });
});
choices("[data-view]", button => {
  $$("[data-view]").forEach(item => { item.nextElementSibling.hidden = item !== button; });
  $("#preview").src = "assets/" + button.dataset.view + ".webp";
  $("#preview").alt = "Bolo " + button.dataset.view + " preview with sample data";
});
$("#enlarge").onclick = () => {
  $("#zoom img").src = $("#preview").src;
  $("#zoom img").alt = $("#preview").alt;
  $("#zoom").showModal();
};
$$("[data-close]").forEach(button => button.onclick = () => button.closest("dialog").close());
$$("dialog").forEach(dialog => {
  dialog.onclick = event => {
    if (event.target !== dialog) return;
    const bounds = dialog.getBoundingClientRect();
    if (event.clientX < bounds.left || event.clientX > bounds.right ||
        event.clientY < bounds.top || event.clientY > bounds.bottom) dialog.close();
  };
});

let noticeTimer;
$$("[data-copy]").forEach(button => button.onclick = async () => {
  const source = document.getElementById(button.dataset.copy);
  const message = button.closest("dialog") ? $("#status") : $("#notice");
  try {
    await navigator.clipboard.writeText(source.textContent);
    message.textContent = "Copied";
  } catch {
    const range = document.createRange();
    range.selectNodeContents(source);
    getSelection().removeAllRanges();
    getSelection().addRange(range);
    message.textContent = "Text selected. Copy from your browser’s Edit menu.";
  }
  if (message.id === "notice") {
    clearTimeout(noticeTimer);
    noticeTimer = setTimeout(() => { message.textContent = ""; }, 3000);
  }
});

// Keep a working DMG link even when the anonymous GitHub API is rate limited.
async function updateRelease() {
  try {
    const response = await fetch("https://api.github.com/repos/a692570/bolo/releases/latest",
      { credentials: "omit", referrerPolicy: "no-referrer" });
    if (!response.ok) return;
    const release = await response.json();
    const version = release.tag_name;
    if (!/^v\d+\.\d+\.\d+$/.test(version)) return;
    const stem = "Bolo-" + version.slice(1);
    const file = [stem + ".dmg", stem + "-preview.dmg"].find(name =>
      release.assets.some(asset => asset.name === name));
    if (!file) return;
    $("#download").href = "https://github.com/a692570/bolo/releases/download/" + version + "/" + file;
    $("#release").firstChild.textContent = version + (file.includes("preview") ? " preview" : "") + " · Release notes ";
  } catch {
    // The pinned release works without JavaScript or a successful version check.
  }
}
updateRelease();

const levels = [5, 10, 22, 36, 16, 48, 82, 44, 100, 67, 27, 50, 22, 12, 6];
$$(".signal").forEach(signal => {
  const bars = signal.closest(".meter") ? levels.concat(levels) : levels;
  for (const level of bars) {
    const bar = document.createElement("i");
    bar.style.setProperty("--level", level + "%");
    bar.style.setProperty("--delay", -level * 21 + "ms");
    signal.append(bar);
  }
});

// One reversible scene, driven only by document position. No microphone,
// scroll interception or timer is involved in the illustrated example.
function setupJourney() {
  const journey = $(".journey");
  const stage = $(".stage");
  const hero = $(".hero-inner");
  const valley = $(".valley img");
  const scene = $(".dictation-scene");
  const take = $(".take");
  const wave = $$(".take i");
  const spoken = $(".spoken");
  const words = $$(".spoken span");
  const typed = $(".typed");
  const captions = $$(".caption span");
  const canPin = matchMedia("(min-height: 560px) and (max-aspect-ratio: 21/10)");
  let frame, travel = 0, lastProgress = -1;

  function draw() {
    frame = null;
    if (!travel) return;
    const progress = Math.min(1, Math.max(0, -journey.getBoundingClientRect().top / travel));
    if (progress === lastProgress) return;
    lastProgress = progress;
    function ramp(from, to) {
      const t = Math.max(0, Math.min(1, (progress - from) / (to - from)));
      return t * t * (3 - 2 * t);
    }

    const depart = ramp(0, .19);
    hero.style.opacity = 1 - depart;
    hero.style.transform = 'translateY(' + (-depart * 10) + '%) scale(' + (1 - .2 * depart) + ')';
    hero.inert = depart > .95;
    valley.style.transform = 'scale(' + (1 + .125 * ramp(0, 1)) + ')';
    const enter = ramp(.12, .22);
    scene.style.opacity = enter;
    scene.style.transform = 'translateY(' + ((1 - enter) * 10) + '%)';

    const done = ramp(.73, .86);
    take.style.transform = 'scale(' + (1.35 - .35 * ramp(.2, .37) - .35 * done) + ')';
    wave.forEach((bar, i) => {
      const pulse = Math.sin(i * .49 + progress * 96);
      bar.style.transform = 'scaleY(' + (.78 + .44 * pulse) * (1 - .87 * done) + ')';
    });
    words.forEach((word, i) => {
      const start = .24 + i * .046;
      const visible = ramp(start, start + .058);
      word.style.opacity = visible;
      word.style.transform = 'translateY(' + ((1 - visible) * .32) + 'em)';
    });
    spoken.style.setProperty("--strike", ramp(.62, .7));
    spoken.style.opacity = 1 - ramp(.73, .80);
    spoken.style.transform = 'translateY(' + (-.26 * done) + 'em)';
    typed.style.opacity = ramp(.78, .86);
    typed.style.transform = 'translateY(' + ((1 - done) * .44) + 'em)';
    const step = progress < .255 ? 0 : progress < .62 ? 1 : progress < .82 ? 2 : 3;
    captions.forEach((label, i) => { label.style.opacity = i === step ? 1 : 0; });
  }

  function queue() {
    if (travel && !frame) frame = requestAnimationFrame(draw);
  }
  function measure() {
    const enabled = canPin.matches && !reduced.matches;
    journey.classList.toggle("moving", enabled);
    lastProgress = -1;
    travel = enabled ? journey.offsetHeight - stage.offsetHeight : 0;
    if (enabled) draw();
    else {
      hero.inert = false;
      hero.style.removeProperty("transform");
      hero.style.removeProperty("opacity");
      valley.style.removeProperty("transform");
    }
  }
  window.addEventListener("scroll", queue, { passive: true });
  window.addEventListener("resize", measure);
  window.addEventListener("pageshow", measure);
  reduced.addEventListener("change", measure);
  measure();
}
setupJourney();

const demo = $("#demo");
const listen = $("#listen");
const sample = $("#sample");
const statusLine = $("#status");
const transcript = $("#transcript");
const copyText = $('[data-copy="transcript"]');
const bars = [...$$(".meter i")];
const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
let current = null;
let held = null;

function showText(text, copyable = false) {
  transcript.textContent = text;
  transcript.scrollTop = transcript.scrollHeight;
  copyText.hidden = !copyable;
}

function resetMeter() {
  bars.forEach(bar => { bar.style.transform = "scaleY(.15)"; });
}

function drawMeter(session) {
  if (reduced.matches) {
    bars.forEach(bar => { bar.style.transform = ""; });
    return;
  }
  function draw(time) {
    if (current !== session || session.stopping) return;
    const { analyser, bins } = session;
    if (analyser) analyser.getByteFrequencyData(bins);
    bars.forEach((bar, index) => {
      const intensity = analyser ? bins[index + 1] / 255 : (1 + Math.sin(time / 104 + index * .56)) / 2;
      bar.style.transform = "scaleY(" + (.17 + intensity * .95) + ")";
    });
    session.frame = requestAnimationFrame(draw);
  }
  session.frame = requestAnimationFrame(draw);
}

function releaseAudio(session) {
  cancelAnimationFrame(session.frame);
  session.stream?.getTracks().forEach(track => track.stop());
  if (session.context && session.context.state !== "closed") session.context.close().catch(() => {});
  session.stream = null;
  session.context = null;
  resetMeter();
}

function dispose() {
  const previous = current;
  current = null;
  held = null;
  if (previous) {
    clearTimeout(previous.timer);
    releaseAudio(previous);
    previous.recognition?.abort();
  }
  listen.setAttribute("aria-pressed", "false");
  listen.querySelector("span").textContent = "Hold to talk";
  sample.querySelector("span").textContent = "Run sample";
}

function clean(text) {
  const stripped = text.replace(/\b(uh+|um+|erm+|hmm+)\b[,!.?]*/gi, "")
    .replace(/\s+/g, " ").replace(/\s+([,.!?])/g, "$1").trim();
  if (!stripped) return "";
  return stripped[0].toUpperCase() + stripped.slice(1) + (/[.!?]$/.test(stripped) ? "" : ".");
}

function finish(session, error) {
  if (current !== session) return;
  const text = clean(session.words);
  dispose();
  showText(text || "Your words will appear here.", Boolean(text));
  statusLine.textContent = error || (text ? "Ready to copy" : "No words heard. Try again or run the sample.");
}

// The recognition service may deliver the final few words after stop().
// Keep this session alive until its end event, but stop the meter immediately.
function stopListening() {
  const session = current;
  if (!session || session.sample || session.stopping) return;
  held = null;
  if (!session.recognition) {
    finish(session, "Hold again when microphone access is ready.");
    return;
  }
  session.stopping = true;
  releaseAudio(session);
  listen.setAttribute("aria-pressed", "false");
  listen.querySelector("span").textContent = "Finishing";
  statusLine.textContent = "Waiting for the last words…";
  session.timer = setTimeout(() => finish(session, "Browser timed out. Try again."), 4000);
  try {
    session.recognition.stop();
  } catch {
    finish(session, "Browser recognition stopped. Try again or run the sample.");
  }
}

async function startListening(trigger) {
  if (!demo.open || held || listen.hidden || current?.stopping) return;
  dispose();
  held = trigger;
  const session = { words: "" };
  current = session;
  listen.setAttribute("aria-pressed", "true");
  listen.querySelector("span").textContent = "Release";
  statusLine.textContent = "Waiting for microphone access…";
  showText("");
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    if (session !== current) {
      stream.getTracks().forEach(track => track.stop());
      return;
    }
    session.stream = stream;
    if (window.AudioContext) {
      session.context = new AudioContext();
      session.analyser = session.context.createAnalyser();
      session.analyser.fftSize = 256;
      session.bins = new Uint8Array(session.analyser.frequencyBinCount);
      session.context.createMediaStreamSource(stream).connect(session.analyser);
    }
    const recognition = new Recognition();
    session.recognition = recognition;
    recognition.lang = "en-US";
    recognition.continuous = true;
    recognition.interimResults = true;
    recognition.onresult = event => {
      if (current !== session) return;
      session.words = Array.from(event.results, result => result[0].transcript.trim()).join(" ");
      showText(session.words);
    };
    recognition.onerror = event => {
      if (current !== session) return;
      const denied = event.error === "not-allowed" || event.error === "service-not-allowed";
      finish(session, denied ? "Speech permission denied. Try the sample." :
        "Browser recognition stopped. Try again or run the sample.");
    };
    recognition.onend = () => finish(session);
    recognition.start();
    drawMeter(session);
    statusLine.textContent = "Listening in English…";
  } catch (error) {
    finish(session, error.name === "NotAllowedError" ? "Microphone blocked. Try the sample." :
      "Microphone unavailable. Try the sample.");
  }
}

function runSample() {
  dispose();
  const session = { sample: true, words: "" };
  current = session;
  const words = "um can you send me the uh trail map before Friday".split(" ");
  statusLine.textContent = "Sample dictation";
  sample.querySelector("span").textContent = "Replay";
  drawMeter(session);
  function tick() {
    if (current !== session) return;
    if (words.length === 0) {
      finish(session, "Sample cleaned up");
      return;
    }
    session.words += (session.words ? " " : "") + words.shift();
    showText(session.words);
    session.timer = setTimeout(tick, 210);
  }
  if (reduced.matches) {
    session.words = words.join(" ");
    finish(session, "Sample cleaned up");
  } else tick();
}

function openDemo() {
  resetMeter();
  showText("Your words will appear here.");
  listen.hidden = !Recognition || !navigator.mediaDevices?.getUserMedia;
  statusLine.textContent = listen.hidden ? "Browser speech unavailable. Run the sample instead." : "Ready";
  demo.showModal();
}
$$("[data-demo]").forEach(button => { button.onclick = openDemo; });
demo.onclose = dispose;
sample.onclick = runSample;
listen.oncontextmenu = event => event.preventDefault();
listen.onpointerdown = event => {
  if (event.button !== 0 || !event.isPrimary) return;
  event.preventDefault();
  listen.setPointerCapture(event.pointerId);
  startListening(event.pointerId);
};
function releasePointer(event) {
  if (held === event.pointerId) stopListening();
}
listen.onpointerup = listen.onpointercancel = listen.onlostpointercapture = releasePointer;
demo.onkeydown = event => {
  const trigger = event.code;
  if (event.ctrlKey || event.metaKey || event.repeat) return;
  if (trigger === "AltRight" || (event.target === listen && ["Space", "Enter"].includes(trigger))) {
    event.preventDefault();
    startListening(trigger);
  }
};
demo.onkeyup = event => { if (held === event.code) stopListening(); };
listen.onblur = stopListening;
window.addEventListener("blur", stopListening);
document.addEventListener("visibilitychange", () => {
  if (document.hidden && current) {
    dispose();
    statusLine.textContent = "Demo stopped";
  }
});
