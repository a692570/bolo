# How Bolo works

Bolo ships a Rust menu bar app with Python helpers for macOS. Both the source
launcher and the DMG run the code in [src/main.rs](src/main.rs). The original
Python app lives in [legacy/](legacy/) for reference and regression tests.
The DMG build lists the helpers it ships in [scripts/build-dmg.sh](scripts/build-dmg.sh).

## From hotkey to paste

1. [hotkey.py](hotkey.py) reports macOS key events. A timer checks the key state in case a release event went missing. While a dictation records or transcribes, the runtime asks the helper to register Escape as a hot key, and the [recording state machine](src/recording_fsm.rs) turns an Escape press into a cancel that pastes nothing. The audio of a cancelled take of 10 seconds or longer goes to the same store as failed dictations.
2. The Rust runtime captures audio and sends it to the configured speech provider. By default, Bolo streams to AssemblyAI through Telnyx. The audio hub buffers the first samples until the stream attaches.
3. Each final segment can trigger local cleanup in the background. Bolo reuses the draft only if the text, vocabulary and correction rules still match at release.
4. After key release, Bolo checks for trailing speech, flushes the last audio buffer and waits for the provider. A result from an earlier pause can be stale. [Verification](src/verification.rs) checks whether a second transcript can supply an ending. If every speech path comes back empty, [failed_audio.rs](src/failed_audio.rs) keeps the audio so Dictations can offer Retry.
5. Bolo applies local corrections and optional [grammar rules](src/grammar.rs). The [Accessibility helper](accessibility_daemon.py) handles insertion. It restores the clipboard once the app has read the dictated text, and tells the runtime when no app did. Optional background formatting updates history after paste.

## Testing

[CONTRIBUTING.md](CONTRIBUTING.md) covers local setup. The [README](README.md) covers configuration, synthetic speech tests and the accuracy check. Diagnostics measures hotkey detection, trailing audio, transcription, cleanup and delivery separately. Background formatting falls outside the release-to-paste measurement.
