# Bolo

```
 ██████╗  ██████╗ ██╗      ██████╗
 ██╔══██╗██╔═══██╗██║     ██╔═══██╗
 ██████╔╝██║   ██║██║     ██║   ██║
 ██╔══██╗██║   ██║██║     ██║   ██║
 ██████╔╝╚██████╔╝███████╗╚██████╔╝
 ╚═════╝  ╚═════╝ ╚══════╝ ╚═════╝
```

Free, self-hosted voice dictation powered by Telnyx AI. Hold a key anywhere to dictate. Release to paste.

Bolo is a macOS push-to-talk app that transcribes your speech and pastes it into any active text field, including Slack, Notion, Gmail, VS Code, terminals, and browsers. No always-on microphone. No subscription.

The name comes from Hindi: "bolo" means "speak."

macOS 12+ · MIT · [Website](https://a692570.github.io/bolo/) · [Releases](https://github.com/a692570/bolo/releases) · [How Bolo works](CONTEXT.md) · [Contributing](CONTRIBUTING.md)

```bash
# Build from source with Rust 1.88+, Python 3.9+, cmake, meson and ninja
brew install cmake meson ninja
git clone https://github.com/a692570/bolo.git && cd bolo && ./install.sh
```

## Install without a terminal (DMG)

Download the DMG from the [latest GitHub release](https://github.com/a692570/bolo/releases/latest), drag Bolo into Applications and open it. The app includes Python for both Intel and Apple Silicon Macs.

Files named `Bolo-<version>-preview.dmg` are not notarized by Apple, so macOS blocks the first launch. To open Bolo:

1. Open Bolo from Applications once and close the warning.
2. Go to **System Settings > Privacy & Security**, scroll down to Security and click **Open Anyway** next to Bolo. On macOS 12, the button is in **System Preferences > Security & Privacy > General**. If it is grayed out, click the padlock and enter your password first.
3. Click **Open** in the prompt that follows.

Then enter your Telnyx API key in the setup window and grant Microphone and Accessibility access. The [build and signing guide](docs/RELEASING.md) explains how preview builds are signed.

## Build the DMG yourself

```bash
brew install cmake meson ninja
scripts/build-dmg.sh
```

The script builds the universal Rust binary, bundles the Python helpers and verifies the mounted image. It writes `dist/Bolo-<version>-preview.dmg` by default and caches dependencies in `build/`.

## Install from source

> **AI agent prompt:** Copy and paste this into Claude Code, ChatGPT, Cursor, or any coding agent:
>
> *"Install Bolo from github.com/a692570/bolo on my Mac. It needs Rust, Python 3, cmake, meson, ninja, and a Telnyx API key. Run install.sh, then help me grant Microphone and Accessibility permissions."*

The install script does the following, in order:
1. Checks for Rust, Python 3, cmake, meson and ninja, and prints the `brew install` command for any missing build tool
2. Creates a private Python helper environment at `~/.bolo/venv`
3. Builds the Rust binary
4. Uses `TELNYX_API_KEY` from your environment or `~/.bolo/env`. If neither has a key, the installer prompts you and saves it to `~/.bolo/env`.
5. Registers Bolo as a login item so it starts automatically
6. Starts Bolo

**Step 2: Pick your hotkey**

On first launch, an onboarding dialog asks which key you want to hold for dictation. Options include Right Option (MacBook built-in), Right Control (external keyboards), F19 (mechanical keyboards), and Caps Lock. Your choice is saved to `~/.bolo/env`.

```bash
# Change it anytime
export BOLO_HOTKEY="right_control"
```

**Step 3: Grant permissions**

Bolo needs two macOS permissions in **System Settings > Privacy & Security**:

- **Microphone**: Records during dictation, including a short tail after release. Bolo does not keep the audio of a dictation it transcribed. It does keep the audio of a failed dictation, or of one you cancel after 10 seconds or more, on your Mac so you can retry it. The [FAQ](#faq) lists the limits and how to turn that off.
- **Accessibility**: Bolo's Python helper pastes text into other apps. Add this managed interpreter:

```bash
echo "$HOME/.bolo/venv/bin/python3"

# Restart after enabling that interpreter in Accessibility
./restart.sh
```

**Step 4: Dictate**

Place your cursor in a text field, hold your hotkey, speak, and release. Bolo normally restores the clipboard after pasting. If another dictation starts first or Bolo detects a change of target app, look in Dictations for the earlier text. Bolo saves it there without pasting or running a voice command. If a dictation cannot be transcribed at all, Dictations lists it as **Not transcribed** with **Retry** and **Delete**. Retry transcribes the kept audio with your current speech settings, saves the text in Dictations and copies it to the clipboard. It never pastes, because the app you were typing in may have changed.

Press Escape while you are dictating, or while Bolo is still transcribing, to throw the take away. Nothing is pasted, and Escape goes back to your other apps as soon as the dictation ends. If the take ran 10 seconds or longer, Bolo keeps its audio in Dictations, where **Retry** brings the text back. Shorter takes are gone.

Dictate twice in a row and Bolo puts a space between the two. It checks the character before the caret, so it does not double a space you typed or indent a new line. In apps that hide their text, it adds the space only when you have not pressed a key or clicked since the last dictation went in.

```bash
# Restart anytime
./restart.sh
```

## Updates

Bolo checks for updates when it starts from the login item or `./restart.sh`.
If the local checkout can fast-forward to GitHub, Bolo pulls the latest code and rebuilds the release binary before launching.

You can also use **Check for updates** from the Bolo menu bar icon.

Updates are skipped if local files have uncommitted changes, GitHub is unreachable, Rust is missing, or the checkout cannot fast-forward cleanly.

To disable launch-time update checks persistently, add this line to `~/.bolo/env`:

```bash
BOLO_AUTO_UPDATE=off
```

## Configuration

The default cloud setup needs one public Telnyx API key with AI access. Bolo uses it for streaming, batch transcription, cleanup, name repair and rewrites. You do not need separate speech provider keys or a LiteLLM server. Enter the key in setup or set it in your environment:

```bash
export TELNYX_API_KEY="your_key_here"
```

Setup checks the AI model catalog without sending audio. The practice step uses your saved key immediately.
Bolo reads API keys from the process environment first, then falls back to `~/.bolo/env` and `~/.zshrc`.
The installer keeps `~/.bolo` private to your macOS account and stores `~/.bolo/env` with owner-only permissions.

## Boot arbitration

Bolo takes a cross-install instance lock with its version and binary path. When a starting instance finds a live lock holder, it arbitrates by version: an older copy refuses to start with a notification naming the newer one, a newer copy terminates the stale instance, takes the lock, and notifies, and equal versions keep the first-wins rule. Locks from pre-arbitration builds carry no version, so a fresh install replaces a legacy running copy. This makes the 2026-10-19 failure class impossible: a stale DMG bundle can no longer win the microphone from the current build after a reboot.

Chromium-based apps (OpenChamber, Slack, Discord, Notion, WhatsApp) ship with renderer accessibility off until an assistive client asks. Bolo sets the private `AXManualAccessibility` flag on those apps on first read, which turns on the tree Bolo and other assistive tools use for cursor context, per-app cleanup profiles, and edit learning. The first read after a new app launch may still come back empty; every read after it sees the tree.

Bolo redacts dictated text from `/tmp/bolo.log` by default. To temporarily log transcript text while debugging, set:

```bash
export BOLO_LOG_TRANSCRIPTS="on"
```

To change the push-to-talk hotkey, set:

```bash
export BOLO_HOTKEY="right_option"
```

Supported values:

- `right_option` (default): Right Option key
- `left_option`: Left Option key
- `right_control`: Right Control key
- `right_shift`: Right Shift key
- `fn`: Fn key
- `f1` through `f19`: Function keys
- `caps_lock`: Caps Lock key

To paste the latest transcript again with a separate hotkey, set:

```bash
export BOLO_PASTE_LAST_HOTKEY="f19"
```

This is off unless configured. It accepts the same key names as `BOLO_HOTKEY` where supported, and uses the clipboard only long enough to paste before restoring the previous clipboard text.

A watchdog auto-releases a recording that runs longer than 3 minutes, which protects against a stuck recording but also caps a single dictation. Bolo shows a notification when that happens. To raise (or lower) that ceiling, set:

```bash
export BOLO_MAX_RECORDING_SECONDS="600"
```

The value is in seconds and defaults to 180. A missing, zero, or unparseable value keeps that default.

Short answers count too: a press of at least 0.3 seconds is transcribed when it holds a spoken word. Shorter taps are ignored.

To preselect a microphone without using the menu, set:

```bash
export BOLO_MICROPHONE="Microphone name"
```

Bolo conditions microphone audio with WebRTC's audio processing (noise suppression, AGC, echo canceller) before sending it to STT. To disable that stage and send raw microphone audio, set:

```bash
export BOLO_AUDIO_CONDITIONING="off"
```

Conditioning is on by default. It keeps the same number of samples and alignment as the raw stream; if the processing engine fails to initialize, Bolo logs it and records without conditioning.

To lower music and video while you hold the dictation key, set:

```bash
export BOLO_QUIET_AUDIO="on"
```

This is off by default. While a recording runs, Bolo ducks the default output device through CoreAudio and restores it when capture stops, so music drops to about 2% and your volume slider and mute state are never touched. A small helper (`audio_duck.py`) calls CoreAudio's `AudioDeviceDuck`. CoreAudio drops the duck when the helper exits, and the helper also restores output when the runtime closes its pipe or receives SIGTERM, so a crash cannot leave audio quiet. The duck runs on a background thread and adds no wait to the press or paste path; the `[quiet_audio]` lines in `/tmp/bolo.log` show each duck and restore.

`AudioDeviceDuck` is exported by CoreAudio but is not in Apple's public headers. To use the older method instead, which drops the system output volume to 30% through `osascript`, set:

```bash
export BOLO_QUIET_AUDIO_METHOD="volume"
```

The volume method leaves output alone when it is muted or already at 10% or lower, and it skips the restore if you change the volume or mute during the dictation, so your own adjustment stands.

Both methods leave audio alone for a dictation when another app is already capturing the microphone, such as Zoom, Teams or a browser tab on a call, so the other person stays audible; the log line `[quiet_audio] skipped reason=mic_in_use apps=...` names the bundle IDs. The check needs macOS 14.2 or later, and on older systems Bolo quiets audio as before.

Bolo can also transcribe on your Mac. With the default `BOLO_LOCAL_STT=auto`, a mid-recording disconnect triggers local recovery first. If local transcription is unavailable, Bolo tries cloud batch recovery. For on-device dictation, install a local model first, then set the following option and restart. This disables cloud streaming, batch uploads, remote cleanup, name repair and rewrites, including any configured LiteLLM connection. Model downloads and software updates are separate.

```bash
export BOLO_LOCAL_STT="on"
```

Offline-only dictations get live partials too: while the key is held, the parakeet rung transcribes a trailing ~4-second window of the capture about once per second and shows it on the recording pill, so fully offline dictation still shows text growing as you speak. Previews are never final, and one failed sidecar call ends the preview for that dictation; the full-clip release ladder still runs, and its result wins.

To never consult the local tier, set `BOLO_LOCAL_STT="off"`. Transcription runs on a Metal-accelerated local model (default: `ggml-small`, ~466 MB) stored under `~/.bolo/models`; fetch it with **Download Offline Model...** under the Bolo menu's More..., which verifies the download's sha256 against the published digest and logs progress every 10%. Dictations the offline tier rescues are marked `inserted_local` in the `[metrics] dictation_latency` log line, so latency attribution stays clean. To point at a different ggml model file already in `~/.bolo/models`, set:

```bash
export BOLO_LOCAL_WHISPER_MODEL="ggml-base.bin"
```

#### The parakeet rung (top of the offline tier)

Before whisper.cpp, the offline ladder first tries **parakeet-mlx**, a resident MLX sidecar running `mlx-community/parakeet-tdt-0.6b-v3` on the Apple Silicon GPU. On the 134-clip dictation benchmark harness (2026-10-17, laneG), it measured a 13.6% median WER, beating Bolo's own cloud batch default (nova-3, 14.3%), at 0.086 s median per clip and 0.755 s cold start with a warm Hugging Face cache. It also formats natively (94.8% end punctuation, 100% capitalized sentence starts). Setup is one command, once:

```bash
./ensure-python-env.sh --parakeet
```

That creates `~/.bolo/parakeet-venv` (Python >= 3.10, required by parakeet-mlx 0.5.3; pinned MLX 0.32.4) and never runs at app startup. The rung is on by default and engages whenever the offline ladder runs and the dictation language hint starts with `en`; set `BOLO_LOCAL_PARAKEET="off"` to disable it and keep the whisper path unchanged.

Three caveats from the benchmark, by design:

- **English-only.** parakeet-tdt-0.6b-v3 is English-trained; it maps non-English speech onto the nearest English words instead of failing (a Devanagari clip came back as "Jeff."). The rung only engages for English hints, so `hi`, `auto`, and other languages keep whisper's multilingual detection.
- **Noise gate.** Like every other engine measured, parakeet invents words on silent input (12/12 silent/noise clips produced hallucinated text). Both the Rust pipeline and the sidecar re-check the same speech-energy threshold (any 20 ms frame at RMS >= 0.006) before inference, so silence falls to the existing no-speech handling instead of inserting words.
- **Memory.** The sidecar holds ~118 MB resident after load (the 2.4 GB weights are lazily mmapped) and peaks around 1.6 GB while transcribing. It starts lazily on the first offline dictation and dies with the app, so the cost is paid only while the offline tier is in use.

#### The qwen rung (multilingual accuracy + long clips)

When parakeet cannot serve a clip (a Hindi dictation, `auto` detection, a missing parakeet venv, or an empty parakeet answer), the ladder next tries **qwen3-asr-0.6B** (package `qwen3-asr-mlx`), a resident MLX sidecar running `mlx-community/Qwen3-ASR-0.6B-bf16`. On the same audio, the 2026-10-18 benchmark measured the best conversational Hindi of every candidate (52.0% WER with native Devanagari output; whisper-small 60.4%, whisper-large-v3-turbo 68.5%, parakeet romanizes and is disqualified) with English content accuracy on par with whisper-large-v3-turbo, at 0.166 s warm per clip and ~0.34 s load from a warm Hugging Face cache. Clips 6 seconds or longer lead with qwen ahead of parakeet (the accuracy rung), while shorter clips keep parakeet's 0.116 s speed. Setup mirrors the parakeet rung:

```bash
./ensure-python-env.sh --qwen
```

That creates `~/.bolo/qwen-venv` (Python >= 3.10, pinned qwen3-asr-mlx 0.3.0) and never runs at app startup. The rung is on by default and engages for `en`, `hi`, and `auto` language hints; set `BOLO_LOCAL_QWEN="off"` to disable it, or `BOLO_QWEN_MODEL` to point at a different HF snapshot. The ~1.2 GB weights download on first use through huggingface_hub (the same cache parakeet rides), or up front from **Download Qwen ASR Model...** under More.... The sidecar re-runs the exact same speech-energy gate before inference, mirrors parakeet's lazy-spawn lifecycle, and frees the model on exit; Bolo's vocabulary rides as the model's context prompt (the same first-50-terms cap as the cloud prompt).

### Learned words and the copy-transcript popup

Bolo saves corrections you make within 30 seconds of dictation. It reads the text before the caret once a second and learns when you stop typing, or when you send the message and the field goes blank. Apps that never report their text cannot be learned from. Open **Words** in the Bolo window to review them. After a first edit, the page asks whether to do it every time. Click **Yes, always** or make the same correction a second time to use it across apps. Click **No** to forget it, or the x beside a word to stop a correction. Changes take effect on your next dictation.

A correction can span up to three words on each side, so Bolo learns joins such as "hyper frames" to "HyperFrames", splits such as "Newyork" to "New York", and name fixes. When you fix one word of a name, Bolo keeps the capitalized name words around it in the pair, so "Prakash Joshi Pages" to "Prakash Joshi Pax" never turns the everyday word "pages" into "Pax". A learned phrase only replaces whole words, and longer phrases apply before shorter ones.

Bolo stores up to 100 pairs in `~/.bolo/learned_vocabulary.json`. It ignores deletions, full rewrites, word fragments, edits that change more than half the words, and edits in terminal emulators. It also skips fixes that land on a common word, replace a common word or a phrase made only of common words, only change capitalization (unless the new casing has inner capitals, as in "PostHog"), or swap in a word that sounds nothing like the original.

### Name repair after paste

By default, after a dictation is pasted, Bolo asks the LLM whether any span is a misheard name, for example "Ormis has been acting up" for "Hermes has been acting up". The model only proposes swaps; Bolo applies one only when the replacement is in your vocabulary or visible on screen, the span appears in the transcript as whole words (three at most), and the two sound alike. When the pasted text is still untouched before the caret, Bolo swaps it in place; otherwise, and in apps that refuse the selection (most terminals), only the transcript history is updated. Paste latency is unaffected because the repair runs after paste. The swap never counts as your edit, so it is never learned.

```bash
export BOLO_ENTITY_REPAIR="off"                 # disable name repair, keep LLM cleanup
export BOLO_REPAIR_MODEL="Qwen3.8-27B-nothink"  # model for the repair call (defaults to BOLO_LLM_MODEL)
```

When Bolo cannot find an editable paste target (no text field is focused, or the paste fails), it skips the blind paste, copies the transcript to the clipboard, and shows a popup with the transcript instead: edit it right there if you like, click **Copy** to take the edited version, or **Dismiss**. Edits made inside the popup are learned exactly like paste edits, so a correction you make in the popup follows every future dictation.

The same popup appears when Bolo pastes and the app never reads the text within 2 seconds. The transcript stays on your clipboard until you copy something else.

Some targets ignore a synthetic Cmd+V: remote desktop and VM windows, and some terminals. To type the transcript as keystrokes instead of pasting it, set:

```bash
export BOLO_PASTE_METHOD="type"
```

Typing leaves the clipboard alone, sends line breaks as Shift+Return (a new line in chat apps instead of sending the message), and builds every keystroke before posting the first, so a failure shows the popup with the full transcript rather than leaving half of it typed. Without the setting, Bolo still pastes, and tries typing once when the paste itself fails before falling back to the popup. Name repair after paste is skipped for typed text, because its swap relies on Cmd+V.


The default model is `openai/whisper-large-v3-turbo`, transcribed through the Telnyx STT API. Bolo sends your vocabulary terms along as a free-text prompt with an echo filter, and whisper models decode language automatically per segment so code-switched dictation keeps working. Before paste, Bolo handles vocabulary, fillers, capitalization and punctuation spacing locally. The cleanup setting controls whether Bolo also fixes common English grammar locally or formats a copy in history with an LLM.

To test another model, set:

```bash
export BOLO_STT_MODEL="deepgram/nova-2"
export BOLO_STT_FALLBACK_MODEL="openai/whisper-large-v3-turbo"
```

Every `BOLO_STT_MODEL` value routes through the Telnyx STT API and requires `TELNYX_API_KEY`.

For accent or language hints, set:

```bash
export BOLO_STT_LANGUAGE="en-IN"
```

Bolo also exposes this from the menu bar under **Language**. `auto` maps to Deepgram multi-language mode and disables the hint for Whisper-style fallback models.

If a non-US language hint makes recognition slow, Bolo automatically switches back to English, US after that dictation and shows a notification. This keeps accent experiments from making the app feel stuck.

For provider fallback, set a comma-separated chain:

```bash
export BOLO_STT_FALLBACKS="xai,telnyx:openai/whisper-large-v3-turbo"
```

Supported fallback entries:

- `telnyx:<model>` (or a bare model name) reuses the existing Telnyx API key with that model.
- `xai` uses `XAI_API_KEY` and xAI's REST STT API.

When neither `BOLO_STT_FALLBACKS` nor `BOLO_STT_FALLBACK_MODEL` is set, the default chain is `telnyx:openai/whisper-large-v3-turbo`. Set `BOLO_STT_FALLBACKS=off` to fail fast instead of retrying when the primary model is rate limited. `BOLO_STT_FALLBACK_MODEL` still works for a single fallback model of the same shape.

Streaming starts sending audio while you speak and falls back to batch transcription when a complete result is not ready quickly enough after release. Streaming defaults to AssemblyAI Universal-3.6 Pro through the Telnyx websocket, regardless of which batch model you pick, and its final transcript is what gets pasted. In the 2026-10-30 bake-off of 10 Telnyx streaming configs, it scored 11.1% median WER on 134 real dictations (Deepgram `flux-multi`, the previous default: 16.7%) and caught 91% of names on a separate 43-clip name set with no vocabulary (`flux-multi`: 79%).

Set `BOLO_STT_STREAMING` to pick a provider explicitly:

```bash
export BOLO_STT_STREAMING="telnyx"
```

Supported values (all Telnyx-routed, all requiring `TELNYX_API_KEY`):

- `telnyx` (also `deepgram`, `nova-3`, or `nova3`): the Telnyx websocket, with the engine and model below.
- `assemblyai-telnyx` (also `assembly-telnyx`): AssemblyAI streaming routed through Telnyx, pinned to `assemblyai/universal-3-6-pro`.
- `off`: always use batch transcription.

Inside the Telnyx websocket, `BOLO_TELNYX_STREAMING_ENGINE` and `BOLO_TELNYX_STREAMING_MODEL` select the engine and model (defaults: `AssemblyAI` and `assemblyai/universal-3-6-pro`). To go back to Deepgram `flux-multi`, which code-switches into Hindi and takes your vocabulary as keyterms:

```bash
export BOLO_TELNYX_STREAMING_ENGINE="Deepgram"
export BOLO_TELNYX_STREAMING_MODEL="flux-multi"
```

Bolo streams 16 kHz `linear16` to every engine, resampling the microphone capture: the Telnyx-routed AssemblyAI engine rejects 48 kHz with error 40005 and closes the socket. Bolo sends your 50 most-used vocabulary terms as `keyterm` hints to AssemblyAI and to Deepgram nova-3 and flux, so names come back spelled your way. Telnyx ignores an AssemblyAI list longer than about 1,200 characters without an error, so Bolo stops at 1,000 and leaves out terms that do not fit.

With AssemblyAI, Bolo keeps the sentence open when you stop to think, so a pause does not add a full stop or capital letter. The service ends a sentence after 5 seconds of silence, so Bolo streams only the first 2.5 seconds of a longer pause and keeps the rest in the recording. In a room too loud to tell a pause from background noise, Bolo streams the whole pause and one longer than about 5 seconds can still be split. Dictation that runs past about 35 seconds without a break can also be split by the service.

The documented engines are Deepgram, Telnyx, Google, Azure, xAI, AssemblyAI, Speechmatics, Soniox, Parakeet, Cohere, Reson8, and Humain; unknown values pass through verbatim so new engines work without a code change. Live partial transcripts (interim results) come only from Deepgram, Speechmatics, Soniox, and AssemblyAI; the other engines return a single final transcript when you release. The `assemblyai-telnyx` provider ignores these two selectors and pins AssemblyAI's own engine and model.

By default, a healthy stream that finishes promptly needs only one audio upload. Bolo starts batch verification if the stream is empty, looks incomplete or is still waiting for a result after 900 ms of draining. If the stream and the batch check both return nothing and the recording holds 300 ms or less of speech-level sound, Bolo treats it as an accidental press and stops there. Pauses to think do not count as missing words. For a nonempty stream, the second model can supply a missing ending only if it agrees with the words already received and the extension passes checks for repetition, numbers and negation. With `BOLO_FINAL_REFINE=on`, verification starts on every release and can also adjust punctuation and capitalization within the two-second verification window:

```bash
export BOLO_FINAL_REFINE="on"
```

The refine model is `deepgram/nova-3` by default (`BOLO_FINAL_REFINE_MODEL`): it must answer inside the paste budget, and the 2026-10-17 live run measured `whisper-large-v3-turbo` above 2 seconds wall on the production connection, which exhausts the window and falls back to the stream anyway. The batch primary (`BOLO_STT_MODEL`, default `openai/whisper-large-v3-turbo`) stays the no-streaming path, where no window applies.

To keep dictated text on the clipboard after insertion, set:

```bash
export BOLO_PRESERVE_CLIPBOARD="off"
```

By default, Bolo restores whatever was on your clipboard before dictation, including non-text pasteboard contents when macOS allows it. It waits until the app has read the dictated text, so a slow app does not get your old clipboard instead. While the text passes through, it stays on this Mac and carries the markers that ask clipboard managers not to save it. The dictated text is still kept in Bolo's correction state for commands like `scratch that` and `actually ...`.

Follow-up edits are guarded by the current cursor position. `scratch that` and `actually ...` only change text when the previous dictation is still immediately before the caret and still matches exactly. If the cursor moved or the text changed, `scratch that` leaves the document alone and `actually ...` is typed as a normal dictation.

To replace what you just dictated, press the key again within 5 seconds and start with "Actually": after "Meet me at five.", saying "Actually, meet me at six." leaves "Meet me at six." Take as long as you like to say it. The first version stays in your history.

You can also transform the previous dictation by voice:

```text
Bolo, polish that
Bolo, prompt that
```

`polish that` tightens grammar and flow without changing meaning or confidence. `prompt that` restructures the dictation into a concise goal and supporting requirements. Both commands use the configured LiteLLM or Telnyx rewrite path, and both refuse to act if the previous dictation moved or changed.

Bolo also stores your 100 most recent transcripts locally at `~/.bolo/transcripts.json`. Use the menu bar icon to copy the latest transcript or a recent transcript into the clipboard on demand. When cleanup changes the text, Bolo keeps both the raw STT transcript and the cleaned transcript so you can copy either one from history. If you immediately edit inserted text with Backspace or Cmd+A, Bolo marks only that history item as edited and logs a content-free quality signal.

Use **Recent dictations > Clear recent dictations** in the menu bar to delete local transcript history. In the Bolo window, **Settings > Speed and errors > Check Bolo** confirms that Bolo can see microphones, the active language, STT mode, and history state.

To rewrite text already in another app, select the text, open the Bolo menu bar icon, and choose **Rewrite selected text**. Bolo captures the selected text through macOS Accessibility, asks what change you want, runs the same LLM backend, then pastes the replacement back into the original app.

For quick grammar fixes, choose **Settings > Cleanup > Grammar (local)** in the Bolo window, which applies at once. You can also set `BOLO_LLM_CLEANUP="grammar"`. With an English language selected, Bolo fixes common verb errors before paste, such as "Did he went?" to "Did he go?" It skips grammar changes for Auto detect, recognized terminals, quoted examples and voice commands. This mode disables automatic LLM formatting and name repair. Your speech provider and explicit rewrite commands stay the same.

The default, `auto`, applies the same local English grammar rules before paste and skips background formatting for short, clean dictations. For longer or messy dictations, the LLM formats a copy in history after paste. A word check rejects changes beyond formatting. Devanagari dictations bypass the check for Hinglish transliteration. Set `BOLO_CLEANUP_GATE="off"` to disable the check.

To force LLM cleanup for every dictation, set:

```bash
export BOLO_LLM_CLEANUP="on"
```

To disable LLM cleanup entirely, set `BOLO_LLM_CLEANUP="off"` or choose **Settings > Cleanup > Off** in the Bolo window, which applies at once. If `BOLO_LLM_CLEANUP` is also exported in the environment Bolo starts from, that value comes back each time Bolo starts, so remove it there. Name repair is off in this mode too, so Bolo sends no dictated or nearby text to an LLM on its own. Rewrites you ask for, such as **Rewrite selected text** and "Bolo, polish that", still use one.

Cloud cleanup and rewrites use `Qwen/Qwen3.8-27B` through the public Telnyx API by default. Setting `LITELLM_BASE` routes text operations to your own OpenAI-compatible endpoint instead, with `LITELLM_KEY` for authentication and `Kimi-K2.5` as its default model. Set `BOLO_LLM_MODEL` to override the model. Cloud text requests may include nearby text from your focused app. Name repair also sends vocabulary terms.

When LLM cleanup runs, Bolo also reads the frontmost app and nearby cursor text through macOS Accessibility so cleanup can choose natural spacing, capitalization, and continuation. That context is used only for cleanup prompting.

Cleanup style is selected automatically for common email, chat, and notes apps. To override an app, use **Style in this app** in the menu bar while that app is in front, or **Styles > Add an app** in the Bolo window.

Overrides are saved in `~/.bolo/prompt_bindings.json`:

```json
[
  {
    "bundle_id": "com.tinyspeck.slackmacgap",
    "app_name": "Slack",
    "profile": "chat"
  }
]
```

You can also add personal vocabulary in `~/.bolo_vocabulary.json` as a JSON string array, for example:

```json
["Release note", "Remotion", "Telnyx", "Abhishek"]
```

You can also teach Bolo common mishears with alias objects:

```json
[
  "Telnyx",
  {
    "text": "Claude",
    "aliases": ["cloud", "claud"]
  },
  {
    "text": "cron",
    "aliases": ["chrome"]
  }
]
```

Bolo's built-in vocabulary holds only its own name and Telnyx. Bolo merges your terms with it and uses them to preserve known terms more reliably. Aliases are applied locally before LLM cleanup, so common accent or model mistakes are fixed without adding latency.

Beyond exact aliases, Bolo snaps close mishearings of a vocabulary term ("telnix" to "Telnyx", "Higgs field" to "Higgsfield"). A word that is an ordinary English word or name, an all-caps acronym, or a plural or possessive of the term never snaps, and a phrase only joins into a term when its letters match exactly, so "post", "API", and "based on" stay as spoken. Real words that are mishearings in your world ("chrome" for "cron") belong in aliases.

You can add vocabulary on the **Words** page of the Bolo window. Fill in only **Write** for a new term, or both fields to replace something Bolo mishears. New terms are saved to `~/.bolo_vocabulary.json` and start applying immediately.

For deterministic phrase fixes after transcription, add replacements in `~/.bolo/replacements.json`:

```json
{
  "voice ai": "Voice AI",
  "opsen sourced": "open sourced"
}
```

Replacements are applied after local cleanup and before text insertion. Longer replacement triggers win before shorter ones.

You can add these by voice (see below) or by editing the file. Rules are saved to `~/.bolo/replacements.json` and apply to the next dictation.

You can also add a correction by voice:

```text
Correct tab only to Tavily
```

Bolo saves that as a local replacement rule and does not paste the command text.

## Current Limitations

- Bolo is under active development and improving quickly.
- Short dictation works well today. Longer dictation and latency are still improving.
- Long dictation still needs more real-world validation than short phrases.
- Cleanup is intentionally conservative to preserve literal meaning.
- A first-run onboarding dialog asks for your preferred hotkey so you never start with the wrong key.
- Bolo rechecks OS key state while running so missed hotkey press or release events are corrected quickly.
- A recording lifecycle state machine ignores duplicate press and release events and keeps stale-recording recovery predictable.

## Logs

```bash
tail -f /tmp/bolo.log
```

The log records timing, audio statistics, model names and request status. Transcript logging is off by default. Only enable `BOLO_LOG_TRANSCRIPTS` for debugging with non-sensitive text. Kept failed recordings appear in the log by id, size and length only. The FAQ below explains where Bolo keeps that audio and how to turn it off.

## Evaluation

On macOS, run `python3 scripts/test-public-dictation.py` with `TELNYX_API_KEY` set to test onboarding, streaming, both batch models and cleanup. This optional test sends synthetic speech to the public API and may incur usage charges. It uses a temporary home directory and does not access your microphone.

Run `python3 scripts/test-public-dictation.py --endings-only` to check the last word after an abrupt stop, silence and a pause between sentences, and that a thinking pause inside a sentence, of 1.5 or 8 seconds, adds no punctuation. Timings start at the last audio buffer and stop at paste preparation, before the actual paste. This mode skips the independent batch and LLM probes.

To run the small phrase-based evaluation harness:

```bash
cd bolo
python3 eval_dictation.py prompts
python3 eval_dictation.py init > eval_results.json
```

Fill `actual` in `eval_results.json` with what Bolo produced for each phrase, then score it:

```bash
python3 eval_dictation.py score eval_results.json
```

Run `python3 eval_dictation.py gate eval_results.json --baseline baseline.json` on two runs of the same phrases. The check fails if the normalized word error rate rises or a previously correct last word goes missing, even when overall accuracy improves.

## FAQ

- How does this compare to Wispr Flow?

Bolo is a free open source alternative with similar push-to-talk mechanics. Both use global hotkeys and cloud STT. Bolo uses Telnyx APIs and is fully transparent in audio handling.

- Where does Bolo store my dictations?

Cloud dictation sends audio to your configured transcription service. Bolo stores your 100 most recent transcripts in `~/.bolo/transcripts.json`.

Bolo keeps the audio of a failed dictation by default, so you can retry it from Dictations. A dictation counts as failed when streaming, the offline tier and cloud batch all come back without a transcript. If a dictation is still recording or transcribing when you choose Quit Bolo, or when Check for Updates installs an update and restarts Bolo, its audio is kept too. So is a dictation of 10 seconds or longer that you cancel with Escape. Taps shorter than a second and recordings with no speech are never kept.

Kept audio lives in `~/.bolo/failed-audio` as WAV files. The folder is readable only by your macOS account and is excluded from Time Machine backups. At launch and after each new failure, Bolo deletes recordings older than 7 days, then the oldest ones beyond 20 recordings or 1 GB in total. The newest recording is never the one deleted. A recording is also deleted once its retry succeeds. Each recording has a small JSON file with its time, length, language hint, the bundle ID of the app you were dictating into and the reason it was kept. There is no transcript in it.

To stop keeping failed and cancelled audio, set `BOLO_SAVE_FAILED_AUDIO=off` in your environment or in `~/.bolo/env`. If the file already has a `BOLO_SAVE_FAILED_AUDIO` line, change that line, because Bolo reads the first one. The next launch deletes everything already kept. Clearing transcript history does not delete kept recordings; use **Delete** in Dictations.

- Can I change the hotkey from Right Option?

Yes. Set `BOLO_HOTKEY` to `right_control`, `right_shift`, `fn`, `f1` through `f19`, or `caps_lock`. See Configuration above.

- Does it work offline?

Only through the optional offline tier: `BOLO_LOCAL_STT="on"` dictates entirely on-device, trying the parakeet MLX sidecar first, then the qwen3-asr MLX sidecar, and finally a local whisper.cpp model (see Configuration). The default cloud pipeline needs internet to reach Telnyx APIs.

- Why Rust?

Rust gives Bolo a single compiled runtime with strict linting, safe audio capture, and no app-level unsafe code.

- How do I correct a mistake?

Say `Correct heard phrase to desired phrase`. Bolo stores the rule locally in `~/.bolo/replacements.json`.

## Troubleshooting

- **No text appears after releasing hotkey**: Check `/tmp/bolo.log`. Verify `TELNYX_API_KEY` is set. Ensure `~/.bolo/venv/bin/python3` is enabled in Accessibility, then run `./restart.sh`.

- **Paste stops working after an update**: Run `./install.sh` to verify the managed helper, enable `~/.bolo/venv/bin/python3` in System Settings > Privacy & Security > Accessibility, then run `./restart.sh`. Bolo reports helper failures separately from missing permissions.

- **Audio not recording**: Verify Microphone permission is granted in System Settings. Run `./restart.sh` after granting permissions so macOS re-prompts cleanly.

- **Multiple Bolo processes appear**: Run `./restart.sh`.

- **Bolo does not appear in the menu bar**: Check `/tmp/bolo.log` for menu initialization errors and verify you are running the latest `target/release/bolo`.

- **High latency**: Open **Settings > Speed and errors** in the Bolo window. Each row splits the wait after release into finishing audio, transcription, cleanup and typing. Timing starts at the macOS key event or, if polling recovered a missed release, at the first observed key change. Delivery includes checking the focused app and waiting for the insertion helper. Background LLM cleanup updates history separately and doesn't count toward that wait.

The page keeps the last 10 attempts in memory, including failures and manual copies. Only successful insertions count toward the median. The timing rows contain no transcript or audio. Restarting Bolo or clearing transcript history clears the rows.

## License

MIT
