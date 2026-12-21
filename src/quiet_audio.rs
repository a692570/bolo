//! Quiet other audio while the dictation key is held (`BOLO_QUIET_AUDIO`).
//!
//! Press lowers the system output volume and release puts it back. Every
//! volume read and write runs on one worker thread, so the press and release
//! paths only pay for a channel send and the requests are applied strictly in
//! order (a quick second dictation can never read the first one's ducked
//! level as the user's own).
//!
//! The worker drives macOS through `osascript` Standard Additions (`get volume
//! settings`, `set volume output volume`). The crate denies `unsafe_code`,
//! which rules out raw `CoreAudio` property calls, no crate already in the tree
//! exposes a safe volume API, and the accessibility daemon is kept free for
//! the press-time context read it serves.
//!
//! Before either method quiets anything, the worker asks the `audio_duck.py`
//! helper whether another process is capturing microphone input (Core Audio
//! process objects, macOS 14.2 and later). If one is, such as Zoom, Meet in a
//! browser, or Teams during a call, that dictation leaves audio alone and the
//! log names the bundle IDs, so the other side of a call is never ducked to
//! near silence. Bolo's own processes are excluded by PID, since the
//! runtime's capture is already running when the duck starts. When the check
//! is unavailable (older macOS, the helper failed), audio is quieted as before.

use std::collections::VecDeque;
use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::OnceLock;
use std::sync::mpsc::{self, Receiver, Sender};
use std::time::Duration;

use tracing::{info, warn};

/// The ducked level as a percentage of the user's volume: low enough that
/// music stops competing with the speaker, high enough to keep a call or a
/// video audible.
const DUCK_PERCENT: u16 = 30;
/// At or below this output volume (0-100) the audio is already quiet and
/// Bolo leaves it alone.
const MIN_DUCKABLE_VOLUME: u8 = 10;
/// Output devices quantize their volume steps, so the level read back right
/// after a set can sit one step away from the level requested. The ducked
/// level is the read-back value, and the restore check allows this slack.
const VOLUME_TOLERANCE: u8 = 1;
/// How long quitting waits for the worker to put the volume back.
const EXIT_RESTORE_TIMEOUT: Duration = Duration::from_millis(1_500);

/// Returns the output volume and mute state in one `osascript` call.
const READ_VOLUME_SCRIPT: [&str; 2] = [
    "set bolo_settings to get volume settings",
    "return ((output volume of bolo_settings) as text) & \",\" & ((output muted of bolo_settings) as text)",
];

/// The system output state as `get volume settings` reports it.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) struct VolumeSettings {
    /// Output volume, 0-100.
    pub(crate) volume: u8,
    /// Whether output is muted.
    pub(crate) muted: bool,
}

/// What a duck changed, kept until the matching restore.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
struct Ducked {
    /// The user's volume before the duck, which the restore puts back.
    original: u8,
    /// The level actually in effect after the duck (read back from the
    /// device), which tells the restore whether the user moved it since.
    applied: u8,
}

/// Parse the `"<volume>,<muted>"` line `READ_VOLUME_SCRIPT` prints. Devices
/// without a software volume (some HDMI and digital outputs) answer
/// `missing value`, which parses to `None` so the caller skips them.
pub(crate) fn parse_volume_settings(output: &str) -> Option<VolumeSettings> {
    let (volume, muted) = output.trim().split_once(',')?;
    let volume = volume
        .trim()
        .parse::<u8>()
        .ok()
        .filter(|volume| *volume <= 100)?;
    let muted = match muted.trim() {
        "true" => true,
        "false" => false,
        _ => return None,
    };
    Some(VolumeSettings { volume, muted })
}

/// The level to duck to, or `None` when ducking would do nothing useful:
/// output is muted or the volume is already at or below the quiet floor.
pub(crate) fn duck_target(settings: VolumeSettings) -> Option<u8> {
    if settings.muted || settings.volume <= MIN_DUCKABLE_VOLUME {
        return None;
    }
    let target = (u16::from(settings.volume) * DUCK_PERCENT + 50) / 100;
    u8::try_from(target)
        .ok()
        .filter(|target| *target < settings.volume)
}

/// Whether release may put the original volume back. Only when the output
/// still sits at the level Bolo set: a user who changed the volume or muted
/// during the recording keeps their choice.
const fn should_restore(ducked: Ducked, current: VolumeSettings) -> bool {
    !current.muted && current.volume.abs_diff(ducked.applied) <= VOLUME_TOLERANCE
}

/// System volume access, split out so the duck and restore rules are
/// testable without touching the real output device.
trait VolumeControl {
    /// Current output state, or `None` when it cannot be read.
    fn read(&mut self) -> Option<VolumeSettings>;
    /// Set the output volume and return the state read back afterwards.
    fn set(&mut self, volume: u8) -> Option<VolumeSettings>;
}

/// The real output device, through `osascript`.
#[derive(Clone, Copy, Debug)]
struct OsascriptVolume;

impl OsascriptVolume {
    fn run(lines: &[&str]) -> Option<VolumeSettings> {
        let output = match Command::new("osascript")
            .args(lines.iter().flat_map(|line| ["-e", *line]))
            .output()
        {
            Ok(output) => output,
            Err(error) => {
                warn!("[quiet_audio] osascript failed to run: {error}");
                return None;
            }
        };
        if !output.status.success() {
            warn!("[quiet_audio] osascript exited with {}", output.status);
            return None;
        }
        parse_volume_settings(&String::from_utf8_lossy(&output.stdout))
    }
}

impl VolumeControl for OsascriptVolume {
    fn read(&mut self) -> Option<VolumeSettings> {
        Self::run(&READ_VOLUME_SCRIPT)
    }

    fn set(&mut self, volume: u8) -> Option<VolumeSettings> {
        let set_line = format!("set volume output volume {volume}");
        Self::run(&[
            set_line.as_str(),
            READ_VOLUME_SCRIPT[0],
            READ_VOLUME_SCRIPT[1],
        ])
    }
}

/// One instruction for the worker thread.
#[derive(Debug)]
enum Request {
    /// A recording started: lower the volume.
    Duck,
    /// The recording stopped: put the volume back.
    Restore,
    /// The app is exiting: put the volume back, then acknowledge.
    Flush(Sender<()>),
}

/// The worker's state: the volume device, the helper that answers the
/// microphone check, and the duck awaiting a restore.
#[derive(Debug)]
struct Worker<V, P> {
    control: V,
    probe: P,
    ducked: Option<Ducked>,
}

impl<V: VolumeControl, P: DuckHelper> Worker<V, P> {
    const fn new(control: V, probe: P) -> Self {
        Self {
            control,
            probe,
            ducked: None,
        }
    }

    fn duck(&mut self) {
        if self.ducked.is_some() {
            // The previous duck was never restored; keep its original so the
            // eventual restore still returns to the user's real level.
            return;
        }
        let Some(settings) = self.control.read() else {
            info!("[quiet_audio] skipped reason=volume_unavailable");
            return;
        };
        let Some(target) = duck_target(settings) else {
            let reason = if settings.muted {
                "muted"
            } else {
                "already_low"
            };
            info!("[quiet_audio] skipped reason={reason}");
            return;
        };
        // A failed read-back still set the level on most devices, so assume
        // the request took effect; the restore check tolerates one step.
        let applied = self
            .control
            .set(target)
            .map_or(target, |after| after.volume);
        self.ducked = Some(Ducked {
            original: settings.volume,
            applied,
        });
        info!(
            "[quiet_audio] ducked {}",
            serde_json::json!({"from": settings.volume, "to": applied})
        );
    }

    fn restore(&mut self) {
        let Some(ducked) = self.ducked.take() else {
            return;
        };
        let Some(current) = self.control.read() else {
            info!("[quiet_audio] restore skipped reason=volume_unavailable");
            return;
        };
        if !should_restore(ducked, current) {
            info!(
                "[quiet_audio] restore skipped {}",
                serde_json::json!({
                    "reason": if current.muted { "muted_by_user" } else { "changed_by_user" },
                    "current": current.volume,
                })
            );
            return;
        }
        if let Some(after) = self.control.set(ducked.original) {
            info!(
                "[quiet_audio] restored {}",
                serde_json::json!({"to": after.volume})
            );
        } else {
            warn!("[quiet_audio] restore could not confirm the new volume");
        }
    }
}

/// What the request loop needs from a backend: check whether another
/// process holds the microphone, lower other audio when a recording starts,
/// and put it back when it ends.
trait Ducking {
    fn mic_activity(&mut self) -> MicActivity;
    fn engage(&mut self);
    fn release(&mut self);
}

impl<V: VolumeControl, P: DuckHelper> Ducking for Worker<V, P> {
    fn mic_activity(&mut self) -> MicActivity {
        query_mic(&mut self.probe)
    }

    fn engage(&mut self) {
        self.duck();
    }

    fn release(&mut self) {
        self.restore();
    }
}

/// The ducked output level for the `CoreAudio` backend, as a fraction of the
/// device's level. It matches the 2% Willow Voice uses: quiet enough that
/// music no longer reaches the microphone.
const DEVICE_DUCK_LEVEL: f32 = 0.02;
/// How long one helper round trip may take before the worker gives up on it.
const HELPER_REPLY_TIMEOUT: Duration = Duration::from_secs(2);

/// The helper's answer to one request line (`audio_duck.py` protocol).
#[derive(Clone, Debug, Eq, PartialEq)]
enum HelperReply {
    /// The request took effect on this output device.
    Done(String),
    /// The helper declined for a stated reason; nothing changed.
    Skipped(String),
    /// `CoreAudio` or the request failed; nothing changed.
    Failed(String),
}

/// Parse one reply line: `ok <device>`, `skip <reason>`, `err <reason> <status>`.
fn parse_helper_reply(line: &str) -> Option<HelperReply> {
    let line = line.trim();
    let (kind, rest) = line.split_once(' ').unwrap_or((line, ""));
    let rest = rest.trim().to_owned();
    match kind {
        "ok" => Some(HelperReply::Done(rest)),
        "skip" => Some(HelperReply::Skipped(rest)),
        "err" => Some(HelperReply::Failed(rest)),
        _ => None,
    }
}

/// The request line that ducks to `level`.
fn duck_request(level: f32) -> String {
    format!("duck {level}")
}

/// Whether another process is capturing microphone input, from the helper's
/// answer to `mic`.
#[derive(Clone, Debug, Eq, PartialEq)]
enum MicActivity {
    /// Nobody but Bolo is capturing.
    Idle,
    /// These processes (comma-separated bundle IDs, or `pid:<n>` for one
    /// without a bundle ID) are capturing, so a call may be running.
    InUse(String),
    /// The check could not run; the reason is logged and audio is quieted as
    /// it was before the check existed.
    Unavailable(String),
}

/// Map the helper's reply to `mic`: `ok idle`, `ok in_use <ids>`, or an
/// error. An older helper answers `err unknown_command 0`, which lands in
/// `Unavailable` like any other failure.
fn parse_mic_reply(reply: Option<HelperReply>) -> MicActivity {
    match reply {
        Some(HelperReply::Done(rest)) => {
            if rest == "idle" {
                return MicActivity::Idle;
            }
            match rest.strip_prefix("in_use ").map(str::trim) {
                Some(apps) if !apps.is_empty() => MicActivity::InUse(apps.to_owned()),
                _ => MicActivity::Unavailable(String::from("unexpected_reply")),
            }
        }
        Some(HelperReply::Skipped(reason) | HelperReply::Failed(reason)) => {
            MicActivity::Unavailable(reason)
        }
        None => MicActivity::Unavailable(String::from("no_reply")),
    }
}

/// Ask `helper` whether another process is capturing microphone input.
fn query_mic<H: DuckHelper>(helper: &mut H) -> MicActivity {
    parse_mic_reply(helper.request("mic"))
}

/// A way to send the helper one request line and read its reply, split out so
/// the duck bookkeeping is testable without a real process or device.
trait DuckHelper {
    fn request(&mut self, line: &str) -> Option<HelperReply>;
}

/// The `CoreAudio` backend: asks the helper to duck and unduck the default
/// output device. Unlike the volume backend it never reads or sets the user's
/// volume, so there is no level to compare on restore.
#[derive(Debug)]
struct DeviceDuck<H> {
    helper: H,
    ducked: bool,
}

impl<H: DuckHelper> DeviceDuck<H> {
    const fn new(helper: H) -> Self {
        Self {
            helper,
            ducked: false,
        }
    }
}

impl<H: DuckHelper> Ducking for DeviceDuck<H> {
    fn mic_activity(&mut self) -> MicActivity {
        query_mic(&mut self.helper)
    }

    fn engage(&mut self) {
        if self.ducked {
            return;
        }
        match self.helper.request(&duck_request(DEVICE_DUCK_LEVEL)) {
            Some(HelperReply::Done(device)) => {
                self.ducked = true;
                info!(
                    "[quiet_audio] ducked {}",
                    serde_json::json!({"device": device, "level": DEVICE_DUCK_LEVEL})
                );
            }
            Some(HelperReply::Skipped(reason)) => {
                info!("[quiet_audio] skipped reason={reason}");
            }
            Some(HelperReply::Failed(reason)) => {
                warn!("[quiet_audio] duck failed reason={reason}");
            }
            None => warn!("[quiet_audio] duck helper did not answer"),
        }
    }

    fn release(&mut self) {
        if !self.ducked {
            return;
        }
        self.ducked = false;
        match self.helper.request("unduck") {
            Some(HelperReply::Done(device)) => {
                info!(
                    "[quiet_audio] restored {}",
                    serde_json::json!({"device": device})
                );
            }
            Some(HelperReply::Skipped(reason)) => {
                info!("[quiet_audio] restore skipped reason={reason}");
            }
            Some(HelperReply::Failed(reason)) => {
                warn!("[quiet_audio] restore failed reason={reason}");
            }
            None => warn!("[quiet_audio] duck helper did not confirm the restore"),
        }
    }
}

/// The real helper process (`audio_duck.py`), started lazily and restarted
/// when a request finds it dead. A reader thread forwards reply lines so a
/// hung helper costs one bounded wait, never a blocked worker.
#[derive(Debug)]
struct ChildHelper {
    python: PathBuf,
    script: PathBuf,
    running: Option<RunningHelper>,
}

#[derive(Debug)]
struct RunningHelper {
    child: Child,
    stdin: ChildStdin,
    replies: Receiver<String>,
}

impl ChildHelper {
    const fn new(python: PathBuf, script: PathBuf) -> Self {
        Self {
            python,
            script,
            running: None,
        }
    }

    fn spawn(&self) -> Option<RunningHelper> {
        let mut child = match Command::new(&self.python)
            .arg(&self.script)
            // The microphone check leaves this runtime and its children out.
            .env("BOLO_PARENT_PID", std::process::id().to_string())
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
        {
            Ok(child) => child,
            Err(error) => {
                warn!("[quiet_audio] duck helper failed to start: {error}");
                return None;
            }
        };
        let stdin = child.stdin.take()?;
        let stdout = child.stdout.take()?;
        let (sender, replies) = mpsc::channel();
        let reader = std::thread::Builder::new()
            .name(String::from("bolo-quiet-audio-reader"))
            .spawn(move || {
                for line in BufReader::new(stdout).lines().map_while(Result::ok) {
                    if sender.send(line).is_err() {
                        return;
                    }
                }
            });
        if let Err(error) = reader {
            warn!("[quiet_audio] duck helper reader failed to start: {error}");
            return None;
        }
        Some(RunningHelper {
            child,
            stdin,
            replies,
        })
    }

    /// Drop the current helper, killing it so a hung one cannot linger.
    fn discard(&mut self) {
        if let Some(mut running) = self.running.take() {
            drop(running.child.kill());
            drop(running.child.wait());
        }
    }
}

impl DuckHelper for ChildHelper {
    fn request(&mut self, line: &str) -> Option<HelperReply> {
        let alive = match self.running.as_mut() {
            Some(running) => matches!(running.child.try_wait(), Ok(None)),
            None => false,
        };
        if !alive {
            self.running = self.spawn();
        }
        let running = self.running.as_mut()?;
        let sent = writeln!(running.stdin, "{line}").and_then(|()| running.stdin.flush());
        if sent.is_err() {
            self.discard();
            return None;
        }
        let reply = running.replies.recv_timeout(HELPER_REPLY_TIMEOUT).ok();
        if reply.is_none() {
            self.discard();
        }
        parse_helper_reply(&reply?)
    }
}

/// Apply requests in arrival order until every sender is gone.
fn run_worker<W: Ducking>(receiver: &Receiver<Request>, worker: &mut W) {
    let mut backlog = VecDeque::new();
    loop {
        let request = match backlog.pop_front() {
            Some(request) => request,
            None => match receiver.recv() {
                Ok(request) => request,
                Err(_) => return,
            },
        };
        match request {
            Request::Duck => {
                // A release already queued behind this press (a tap shorter
                // than one osascript round trip) cancels both: ducking now
                // would only blip the user's audio down and back up.
                backlog.extend(receiver.try_iter());
                if matches!(backlog.front(), Some(Request::Restore)) {
                    let _restore = backlog.pop_front();
                    info!("[quiet_audio] skipped reason=released_before_duck");
                    continue;
                }
                // Another process capturing the microphone is most likely a
                // call; ducking now would make the other side near silent.
                match worker.mic_activity() {
                    MicActivity::Idle => {}
                    MicActivity::InUse(apps) => {
                        info!("[quiet_audio] skipped reason=mic_in_use apps={apps}");
                        continue;
                    }
                    MicActivity::Unavailable(reason) => {
                        info!(
                            "[quiet_audio] mic check unavailable reason={reason}; quieting anyway"
                        );
                    }
                }
                worker.engage();
            }
            Request::Restore => worker.release(),
            Request::Flush(ack) => {
                worker.release();
                let _sent = ack.send(());
            }
        }
    }
}

static WORKER: OnceLock<Sender<Request>> = OnceLock::new();

/// How other audio is lowered while dictating. Both methods run the
/// `audio_duck.py` helper with `python` for the microphone check.
#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) enum Backend {
    /// Lower the system output volume through `osascript`.
    Volume { python: PathBuf, script: PathBuf },
    /// Duck the default output device through `CoreAudio` with the helper
    /// (the default).
    Duck { python: PathBuf, script: PathBuf },
}

/// Pick the backend from `BOLO_QUIET_AUDIO_METHOD`: `volume` selects the
/// `osascript` volume backend, anything else (or unset) uses the `CoreAudio`
/// duck helper.
pub(crate) fn backend_from_env(method: Option<&str>, python: PathBuf, script: PathBuf) -> Backend {
    match method.map(str::trim) {
        Some(value) if value.eq_ignore_ascii_case("volume") => Backend::Volume { python, script },
        _ => Backend::Duck { python, script },
    }
}

/// Start the worker thread when the feature is on. Called once at startup,
/// so the press path never pays for a thread spawn or an env-file read.
pub(crate) fn start(enabled: bool, backend: Backend) {
    if !enabled {
        return;
    }
    let (sender, receiver) = mpsc::channel();
    let label = match &backend {
        Backend::Volume { .. } => "volume",
        Backend::Duck { .. } => "duck",
    };
    let spawned = std::thread::Builder::new()
        .name(String::from("bolo-quiet-audio"))
        .spawn(move || match backend {
            Backend::Volume { python, script } => run_worker(
                &receiver,
                &mut Worker::new(OsascriptVolume, ChildHelper::new(python, script)),
            ),
            Backend::Duck { python, script } => run_worker(
                &receiver,
                &mut DeviceDuck::new(ChildHelper::new(python, script)),
            ),
        });
    match spawned {
        Ok(handle) => {
            drop(handle);
            if WORKER.set(sender).is_err() {
                warn!("[quiet_audio] worker already running; ignoring a second start");
                return;
            }
            info!("[quiet_audio] enabled: other audio is lowered while dictating method={label}");
        }
        Err(error) => warn!("[quiet_audio] worker failed to start: {error}"),
    }
}

/// Held by an active recording: lowers other audio when created and asks for
/// the restore when dropped, so every way a recording ends (release, a
/// too-short tap, an error return, the watchdog) puts the volume back.
#[derive(Debug)]
pub(crate) struct QuietAudioGuard {
    sender: Sender<Request>,
}

impl QuietAudioGuard {
    /// Queue a duck. `None` when the feature is off or the worker is gone,
    /// in which case dictation proceeds exactly as without the feature.
    pub(crate) fn engage() -> Option<Self> {
        let sender = WORKER.get()?.clone();
        sender.send(Request::Duck).ok()?;
        Some(Self { sender })
    }
}

impl Drop for QuietAudioGuard {
    fn drop(&mut self) {
        if self.sender.send(Request::Restore).is_err() {
            warn!("[quiet_audio] worker gone; volume not restored");
        }
    }
}

/// Put the volume back before the process exits. Exits skip destructors, so
/// a recording still in flight would otherwise leave the output ducked. A
/// no-op when the feature is off; bounded so quitting never hangs.
pub(crate) fn restore_before_exit() {
    let Some(sender) = WORKER.get() else {
        return;
    };
    let (ack, done) = mpsc::channel();
    if sender.send(Request::Flush(ack)).is_err() {
        return;
    }
    if done.recv_timeout(EXIT_RESTORE_TIMEOUT).is_err() {
        warn!("[quiet_audio] restore before exit timed out");
    }
}

#[cfg(test)]
mod tests {
    use super::ChildHelper;
    use super::{
        Backend, DeviceDuck, DuckHelper, Ducked, HelperReply, MicActivity, Request, VolumeControl,
        VolumeSettings, Worker, backend_from_env, duck_request, duck_target, parse_helper_reply,
        parse_mic_reply, parse_volume_settings, run_worker, should_restore,
    };
    use std::path::PathBuf;
    use std::sync::mpsc;

    const fn settings(volume: u8, muted: bool) -> VolumeSettings {
        VolumeSettings { volume, muted }
    }

    /// An output device in memory. `quantize` rounds every set down to an
    /// even step, like hardware with coarse volume steps.
    #[derive(Debug, Default)]
    struct FakeVolume {
        current: Option<VolumeSettings>,
        quantize: bool,
        sets: Vec<u8>,
    }

    impl VolumeControl for FakeVolume {
        fn read(&mut self) -> Option<VolumeSettings> {
            self.current
        }

        fn set(&mut self, volume: u8) -> Option<VolumeSettings> {
            self.sets.push(volume);
            let applied = if self.quantize {
                volume / 2 * 2
            } else {
                volume
            };
            let current = self.current.as_mut()?;
            current.volume = applied;
            Some(*current)
        }
    }

    /// A volume worker whose microphone probe never answers, which is the
    /// "check unavailable" path: it quiets audio exactly as before the check.
    fn worker_at(volume: u8, muted: bool) -> Worker<FakeVolume, FakeHelper> {
        Worker::new(
            FakeVolume {
                current: Some(settings(volume, muted)),
                ..FakeVolume::default()
            },
            FakeHelper::default(),
        )
    }

    #[test]
    fn parses_the_volume_settings_line() {
        assert_eq!(
            parse_volume_settings("45,false\n"),
            Some(settings(45, false))
        );
        assert_eq!(parse_volume_settings("0,true"), Some(settings(0, true)));
        assert_eq!(
            parse_volume_settings(" 100 , false "),
            Some(settings(100, false))
        );
    }

    #[test]
    fn rejects_devices_without_a_software_volume_and_garbage() {
        assert_eq!(parse_volume_settings("missing value,missing value"), None);
        assert_eq!(parse_volume_settings("45"), None);
        assert_eq!(parse_volume_settings("101,false"), None);
        assert_eq!(parse_volume_settings("-3,false"), None);
        assert_eq!(parse_volume_settings("45,maybe"), None);
        assert_eq!(parse_volume_settings(""), None);
    }

    #[test]
    fn duck_target_is_thirty_percent_of_the_user_volume() {
        assert_eq!(duck_target(settings(100, false)), Some(30));
        assert_eq!(duck_target(settings(50, false)), Some(15));
        assert_eq!(duck_target(settings(45, false)), Some(14));
        assert_eq!(duck_target(settings(11, false)), Some(3));
    }

    #[test]
    fn muted_or_already_quiet_output_is_left_alone() {
        assert_eq!(duck_target(settings(80, true)), None);
        assert_eq!(duck_target(settings(10, false)), None);
        assert_eq!(duck_target(settings(3, false)), None);
        assert_eq!(duck_target(settings(0, false)), None);
    }

    #[test]
    fn restore_only_when_the_volume_still_sits_where_bolo_left_it() {
        let ducked = Ducked {
            original: 60,
            applied: 18,
        };
        assert!(should_restore(ducked, settings(18, false)));
        // One quantization step either way still counts as untouched.
        assert!(should_restore(ducked, settings(17, false)));
        assert!(should_restore(ducked, settings(19, false)));
        // The user moved it, or muted: their choice stands.
        assert!(!should_restore(ducked, settings(40, false)));
        assert!(!should_restore(ducked, settings(5, false)));
        assert!(!should_restore(ducked, settings(18, true)));
    }

    #[test]
    fn duck_then_restore_returns_to_the_original_volume() {
        let mut worker = worker_at(60, false);
        worker.duck();
        assert_eq!(worker.control.current, Some(settings(18, false)));
        worker.restore();
        assert_eq!(worker.control.current, Some(settings(60, false)));
        assert_eq!(worker.control.sets, vec![18, 60]);
    }

    #[test]
    fn a_volume_change_during_recording_is_not_stomped() {
        let mut worker = worker_at(60, false);
        worker.duck();
        worker.control.current = Some(settings(35, false));
        worker.restore();
        assert_eq!(worker.control.current, Some(settings(35, false)));
        assert_eq!(worker.control.sets, vec![18]);
    }

    #[test]
    fn a_mute_during_recording_is_not_stomped() {
        let mut worker = worker_at(60, false);
        worker.duck();
        worker.control.current = Some(settings(18, true));
        worker.restore();
        assert_eq!(worker.control.current, Some(settings(18, true)));
        assert_eq!(worker.control.sets, vec![18]);
    }

    #[test]
    fn quantized_devices_still_restore() {
        let mut worker = worker_at(50, false);
        worker.control.quantize = true;
        worker.duck();
        // 15 requested, the device settled on 14: the read-back level is
        // what the restore compares against.
        assert_eq!(worker.ducked.map(|ducked| ducked.applied), Some(14));
        worker.restore();
        assert_eq!(worker.control.sets, vec![15, 50]);
        assert_eq!(worker.control.current, Some(settings(50, false)));
    }

    #[test]
    fn muted_low_or_unreadable_output_is_never_touched() {
        for mut worker in [worker_at(70, true), worker_at(8, false)] {
            worker.duck();
            worker.restore();
            assert!(worker.control.sets.is_empty());
        }
        let mut worker = Worker::new(FakeVolume::default(), FakeHelper::default());
        worker.duck();
        worker.restore();
        assert!(worker.control.sets.is_empty());
    }

    #[test]
    fn an_output_device_that_vanishes_before_release_is_left_alone() {
        let mut worker = worker_at(60, false);
        worker.duck();
        worker.control.current = None;
        worker.restore();
        assert_eq!(worker.control.sets, vec![18]);
        assert_eq!(worker.ducked, None);
    }

    #[test]
    fn a_tap_released_before_the_duck_ran_changes_nothing() {
        let (sender, receiver) = mpsc::channel();
        for request in [Request::Duck, Request::Restore] {
            assert!(sender.send(request).is_ok());
        }
        drop(sender);
        let mut worker = worker_at(60, false);
        run_worker(&receiver, &mut worker);
        assert!(worker.control.sets.is_empty());
    }

    #[test]
    fn exit_flush_restores_a_recording_still_in_flight() {
        let (sender, receiver) = mpsc::channel();
        let (ack, done) = mpsc::channel();
        assert!(sender.send(Request::Duck).is_ok());
        assert!(sender.send(Request::Flush(ack)).is_ok());
        // The guard's own restore after the flush finds nothing to undo.
        assert!(sender.send(Request::Restore).is_ok());
        drop(sender);
        let mut worker = worker_at(60, false);
        run_worker(&receiver, &mut worker);
        assert_eq!(worker.control.sets, vec![18, 60]);
        assert_eq!(worker.probe.requests, vec!["mic"]);
        assert!(done.try_recv().is_ok());
    }

    /// Run one press and then one release through the worker loop. The
    /// release goes through a second run so it is not already queued when
    /// the press is handled, which the loop would cancel as a short tap.
    fn press_and_release<W: super::Ducking>(worker: &mut W) {
        let (press, press_rx) = mpsc::channel();
        assert!(press.send(Request::Duck).is_ok());
        drop(press);
        run_worker(&press_rx, worker);
        let (release, release_rx) = mpsc::channel();
        assert!(release.send(Request::Restore).is_ok());
        drop(release);
        run_worker(&release_rx, worker);
    }

    fn mic_reply(rest: &str) -> HelperReply {
        HelperReply::Done(rest.to_owned())
    }

    #[test]
    fn mic_replies_parse_into_idle_in_use_and_unavailable() {
        assert_eq!(parse_mic_reply(Some(mic_reply("idle"))), MicActivity::Idle);
        assert_eq!(
            parse_mic_reply(Some(mic_reply(
                "in_use us.zoom.xos,com.google.Chrome.helper"
            ))),
            MicActivity::InUse(String::from("us.zoom.xos,com.google.Chrome.helper"))
        );
        assert_eq!(
            parse_mic_reply(Some(HelperReply::Failed(String::from(
                "mic_unavailable 2003332927"
            )))),
            MicActivity::Unavailable(String::from("mic_unavailable 2003332927"))
        );
        // A helper from before the check answers the unknown command error.
        assert_eq!(
            parse_mic_reply(Some(HelperReply::Failed(String::from("unknown_command 0")))),
            MicActivity::Unavailable(String::from("unknown_command 0"))
        );
        assert_eq!(
            parse_mic_reply(None),
            MicActivity::Unavailable(String::from("no_reply"))
        );
        for odd in ["in_use ", "in_use", "118", ""] {
            assert_eq!(
                parse_mic_reply(Some(mic_reply(odd))),
                MicActivity::Unavailable(String::from("unexpected_reply"))
            );
        }
    }

    #[test]
    fn a_call_app_on_the_mic_skips_the_volume_duck() {
        let mut worker = worker_at(60, false);
        worker.probe.replies = vec![Some(mic_reply("in_use us.zoom.xos"))];
        press_and_release(&mut worker);
        assert!(worker.control.sets.is_empty());
        assert_eq!(worker.probe.requests, vec!["mic"]);
    }

    #[test]
    fn an_idle_mic_lets_the_volume_duck_run() {
        let mut worker = worker_at(60, false);
        worker.probe.replies = vec![Some(mic_reply("idle"))];
        press_and_release(&mut worker);
        assert_eq!(worker.control.sets, vec![18, 60]);
    }

    #[test]
    fn an_unavailable_mic_check_still_ducks_the_volume() {
        let mut worker = worker_at(60, false);
        worker.probe.replies = vec![Some(HelperReply::Failed(String::from(
            "mic_unavailable 2003332927",
        )))];
        press_and_release(&mut worker);
        assert_eq!(worker.control.sets, vec![18, 60]);
    }

    /// A helper in memory: records every request line and answers from a
    /// script, or never answers once the script runs out.
    #[derive(Debug, Default)]
    struct FakeHelper {
        requests: Vec<String>,
        replies: Vec<Option<HelperReply>>,
    }

    impl DuckHelper for FakeHelper {
        fn request(&mut self, line: &str) -> Option<HelperReply> {
            self.requests.push(line.to_owned());
            if self.replies.is_empty() {
                None
            } else {
                self.replies.remove(0)
            }
        }
    }

    fn done(device: &str) -> HelperReply {
        HelperReply::Done(device.to_owned())
    }

    fn device_duck(replies: Vec<Option<HelperReply>>) -> DeviceDuck<FakeHelper> {
        DeviceDuck::new(FakeHelper {
            requests: Vec::new(),
            replies,
        })
    }

    #[test]
    fn helper_replies_parse_into_done_skipped_and_failed() {
        assert_eq!(
            parse_helper_reply("ok 118\n"),
            Some(HelperReply::Done(String::from("118")))
        );
        assert_eq!(
            parse_helper_reply("skip no_output_device"),
            Some(HelperReply::Skipped(String::from("no_output_device")))
        );
        assert_eq!(
            parse_helper_reply("err duck -50"),
            Some(HelperReply::Failed(String::from("duck -50")))
        );
        assert_eq!(parse_helper_reply("garbage"), None);
        assert_eq!(parse_helper_reply(""), None);
    }

    #[test]
    fn the_duck_request_carries_the_level() {
        assert_eq!(duck_request(0.02), "duck 0.02");
    }

    #[test]
    fn a_duck_then_release_sends_duck_then_unduck() {
        let mut backend = device_duck(vec![Some(done("118")), Some(done("118"))]);
        super::Ducking::engage(&mut backend);
        assert!(backend.ducked);
        super::Ducking::release(&mut backend);
        assert!(!backend.ducked);
        assert_eq!(backend.helper.requests, vec!["duck 0.02", "unduck"]);
    }

    #[test]
    fn a_tap_released_before_the_device_duck_sends_nothing() {
        let (sender, receiver) = mpsc::channel();
        for request in [Request::Duck, Request::Restore] {
            assert!(sender.send(request).is_ok());
        }
        drop(sender);
        let mut backend = device_duck(vec![Some(done("118")), Some(done("118"))]);
        run_worker(&receiver, &mut backend);
        assert!(backend.helper.requests.is_empty());
    }

    #[test]
    fn a_skipped_or_unanswered_duck_leaves_nothing_to_restore() {
        let mut skipped = device_duck(vec![Some(HelperReply::Skipped(String::from(
            "no_output_device",
        )))]);
        super::Ducking::engage(&mut skipped);
        super::Ducking::release(&mut skipped);
        assert_eq!(skipped.helper.requests, vec!["duck 0.02"]);

        let mut silent = device_duck(vec![None]);
        super::Ducking::engage(&mut silent);
        super::Ducking::release(&mut silent);
        assert_eq!(silent.helper.requests, vec!["duck 0.02"]);
    }

    #[test]
    fn a_call_app_on_the_mic_skips_the_device_duck() {
        let mut backend = device_duck(vec![Some(mic_reply("in_use com.microsoft.teams2"))]);
        press_and_release(&mut backend);
        assert!(!backend.ducked);
        // Only the check went out: no duck, so no unduck either.
        assert_eq!(backend.helper.requests, vec!["mic"]);
    }

    #[test]
    fn an_idle_mic_lets_the_device_duck_run() {
        let mut backend = device_duck(vec![
            Some(mic_reply("idle")),
            Some(done("118")),
            Some(done("118")),
        ]);
        press_and_release(&mut backend);
        assert_eq!(backend.helper.requests, vec!["mic", "duck 0.02", "unduck"]);
    }

    #[test]
    fn an_unavailable_mic_check_still_ducks_the_device() {
        let mut backend = device_duck(vec![
            Some(HelperReply::Failed(String::from(
                "mic_unavailable 2003332927",
            ))),
            Some(done("118")),
            Some(done("118")),
        ]);
        press_and_release(&mut backend);
        assert_eq!(backend.helper.requests, vec!["mic", "duck 0.02", "unduck"]);
    }

    #[test]
    fn each_dictation_checks_the_mic_again() {
        // A call that ends between dictations stops blocking the duck.
        let mut backend = device_duck(vec![
            Some(mic_reply("in_use us.zoom.xos")),
            Some(mic_reply("idle")),
            Some(done("118")),
            Some(done("118")),
        ]);
        press_and_release(&mut backend);
        press_and_release(&mut backend);
        assert_eq!(
            backend.helper.requests,
            vec!["mic", "mic", "duck 0.02", "unduck"]
        );
    }

    #[test]
    fn a_second_engage_while_ducked_sends_nothing() {
        let mut backend = device_duck(vec![Some(done("118")), Some(done("118"))]);
        super::Ducking::engage(&mut backend);
        super::Ducking::engage(&mut backend);
        assert_eq!(backend.helper.requests, vec!["duck 0.02"]);
    }

    #[test]
    fn exit_flush_unducks_a_recording_still_in_flight() {
        let (sender, receiver) = mpsc::channel();
        let (ack, done_rx) = mpsc::channel();
        // Ducked directly, so the queued flush finds a duck to undo.
        let mut backend = device_duck(vec![Some(done("118")), Some(done("118"))]);
        super::Ducking::engage(&mut backend);
        assert!(sender.send(Request::Flush(ack)).is_ok());
        assert!(sender.send(Request::Restore).is_ok());
        drop(sender);
        run_worker(&receiver, &mut backend);
        assert_eq!(backend.helper.requests, vec!["duck 0.02", "unduck"]);
        assert!(done_rx.try_recv().is_ok());
    }

    #[test]
    fn only_the_volume_method_selects_the_osascript_backend() {
        let python = PathBuf::from("python3");
        let script = PathBuf::from("audio_duck.py");
        for method in [Some("volume"), Some(" VOLUME ")] {
            assert_eq!(
                backend_from_env(method, python.clone(), script.clone()),
                Backend::Volume {
                    python: python.clone(),
                    script: script.clone()
                }
            );
        }
        for method in [None, Some(""), Some("duck"), Some(" DUCK "), Some("ducks")] {
            assert_eq!(
                backend_from_env(method, python.clone(), script.clone()),
                Backend::Duck {
                    python: python.clone(),
                    script: script.clone()
                }
            );
        }
    }

    /// Write a throwaway helper script and return its path.
    fn stub_script(name: &str, body: &str) -> PathBuf {
        let path =
            std::env::temp_dir().join(format!("bolo-quiet-audio-{}-{name}.py", std::process::id()));
        assert!(std::fs::write(&path, body).is_ok());
        path
    }

    #[test]
    fn the_real_pipe_round_trips_a_request_and_a_reply() {
        let script = stub_script(
            "echo",
            "import sys\nfor line in sys.stdin:\n    print('ok 42', flush=True)\n",
        );
        let mut helper = ChildHelper::new(PathBuf::from("python3"), script.clone());
        assert_eq!(
            helper.request("duck 0.02"),
            Some(HelperReply::Done(String::from("42")))
        );
        assert_eq!(
            helper.request("unduck"),
            Some(HelperReply::Done(String::from("42")))
        );
        drop(std::fs::remove_file(script));
    }

    #[test]
    fn a_silent_helper_times_out_and_is_restarted_for_the_next_request() {
        let marker =
            std::env::temp_dir().join(format!("bolo-quiet-audio-{}-ran", std::process::id()));
        let _removed = std::fs::remove_file(&marker);
        let body = format!(
            "import os, sys, time\nif os.path.exists({marker:?}):\n    for line in sys.stdin:\n        print('ok 7', flush=True)\nelse:\n    open({marker:?}, 'w').close()\n    for line in sys.stdin:\n        time.sleep(30)\n"
        );
        let script = stub_script("silent", &body);
        let mut helper = ChildHelper::new(PathBuf::from("python3"), script.clone());
        // First run never answers: the worker gets None after the bounded wait.
        assert_eq!(helper.request("duck 0.02"), None);
        // The dead-weight process is dropped; the next request starts a fresh one.
        assert_eq!(
            helper.request("duck 0.02"),
            Some(HelperReply::Done(String::from("7")))
        );
        drop(std::fs::remove_file(script));
        drop(std::fs::remove_file(marker));
    }

    #[test]
    fn a_missing_interpreter_answers_none_instead_of_panicking() {
        let mut helper = ChildHelper::new(
            PathBuf::from("/nonexistent/python3"),
            PathBuf::from("audio_duck.py"),
        );
        assert_eq!(helper.request("duck 0.02"), None);
    }
}
