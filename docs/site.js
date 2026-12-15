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
    signal.append(bar);
  }
});
if (!reduced.matches) {
  $$("h1 .signal").forEach(signal => {
    [...signal.children].forEach((bar, i) => {
      bar.animate([{ transform: "scaleY(.6)" }, { transform: "scaleY(1)" },
        { transform: "scaleY(.8)" }], {
        duration: 1300 + (i % 4) * 190, delay: -i * 245, iterations: Infinity, direction: "alternate",
      });
    });
  });
}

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
