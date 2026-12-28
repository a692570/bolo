//! Audio of dictations that produced no transcript, kept so they can be retried.
//!
//! A failed dictation is one where streaming, the offline ladder and cloud
//! batch all came back without words (or the app quit mid-dictation). Escape
//! on a long take keeps its audio here too. Taps, short cancelled takes and
//! silent recordings never reach this store.
//! Recordings live in `~/.bolo/failed-audio` (folder 0700, files 0600), with a
//! small JSON sidecar per recording and the folder excluded from Time Machine.
//! The store holds at most [`KEEP_LIMIT`] recordings, [`MAX_BYTES`] in total and
//! none older than [`MAX_AGE`]; the oldest go first and the recording that just
//! failed is never evicted. Ported from `BetterWispr`'s `FailedDictationStore`
//! (Apache-2.0).

use std::fs::{self, DirBuilder, File};
use std::io::{self, ErrorKind, Write};
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::time::Duration;

use serde::{Deserialize, Serialize};

/// Most recordings kept at once.
pub(crate) const KEEP_LIMIT: usize = 20;
/// Most bytes kept at once, counting audio and sidecars.
pub(crate) const MAX_BYTES: u64 = 1_000_000_000;
/// Oldest a recording may get before launch or the next save deletes it.
pub(crate) const MAX_AGE: Duration = Duration::from_secs(7 * 24 * 60 * 60);

/// The extended attribute `tmutil addexclusion` writes for a sticky backup
/// exclusion. Time Machine skips any item that carries it.
const BACKUP_EXCLUDE_XATTR: &str = "com.apple.metadata:com_apple_backup_excludeItem";
/// The attribute's value: the binary plist of the string `com.apple.backupd`,
/// byte for byte what `tmutil addexclusion` wrote on macOS 27.
const BACKUP_EXCLUDE_VALUE: [u8; 61] = [
    0x62, 0x70, 0x6C, 0x69, 0x73, 0x74, 0x30, 0x30, 0x5F, 0x10, 0x11, 0x63, 0x6F, 0x6D, 0x2E, 0x61,
    0x70, 0x70, 0x6C, 0x65, 0x2E, 0x62, 0x61, 0x63, 0x6B, 0x75, 0x70, 0x64, 0x08, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x01, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x1C,
];

/// Facts about one kept recording. There is no transcript: none exists.
#[derive(Clone, Debug, Default, Eq, PartialEq, Serialize, Deserialize)]
pub(crate) struct FailedAudioMeta {
    /// When the dictation was released, in Unix milliseconds.
    #[serde(default)]
    pub(crate) created_at_ms: u64,
    /// Length of the recorded audio.
    #[serde(default)]
    pub(crate) duration_ms: u64,
    /// The language hint the dictation ran with.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) language: Option<String>,
    /// Bundle ID of the app that had focus at press, when the press-time
    /// read had already finished.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) target_bundle_id: Option<String>,
    /// Plain-language reason the dictation failed, when one is known.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) reason: Option<String>,
}

/// One kept recording as listed from disk.
#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) struct FailedRecording {
    /// File stem shared by the WAV and its sidecar: `<unix ms>` or `<unix ms>-<n>`.
    pub(crate) id: String,
    pub(crate) meta: FailedAudioMeta,
    /// Audio plus sidecar size on disk.
    pub(crate) bytes: u64,
}

/// The failed-audio folder and the rules for what stays in it.
#[derive(Clone, Debug)]
pub(crate) struct FailedAudioStore {
    dir: PathBuf,
}

/// Whether `BOLO_SAVE_FAILED_AUDIO` keeps audio: on unless set to an off value.
pub(crate) fn enabled_from(value: Option<&str>) -> bool {
    !matches!(
        value
            .map(|value| value.trim().to_ascii_lowercase())
            .as_deref(),
        Some("0" | "false" | "no" | "off")
    )
}

/// Splits an id into its millisecond stamp and duplicate counter. Anything
/// else is not one of ours, so the store never touches it.
fn parse_id(id: &str) -> Option<(u64, u32)> {
    let (stamp, counter) = id
        .split_once('-')
        .map_or((id, None), |(stamp, counter)| (stamp, Some(counter)));
    if stamp.is_empty() || stamp.len() > 20 || !stamp.bytes().all(|byte| byte.is_ascii_digit()) {
        return None;
    }
    let counter = match counter {
        None => 1,
        Some(counter)
            if !counter.is_empty()
                && counter.len() <= 4
                && counter.bytes().all(|byte| byte.is_ascii_digit()) =>
        {
            counter.parse().ok()?
        }
        Some(_) => return None,
    };
    Some((stamp.parse().ok()?, counter))
}

/// Whether `id` names a recording this store could have written.
pub(crate) fn is_valid_id(id: &str) -> bool {
    parse_id(id).is_some()
}

fn duration_ms(duration: Duration) -> u64 {
    u64::try_from(duration.as_millis()).unwrap_or(u64::MAX)
}

/// Writes `bytes` to a new owner-only file; a partial file is removed.
fn write_private(path: &Path, bytes: &[u8]) -> io::Result<()> {
    let result = File::options()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(path)
        .and_then(|mut file| file.write_all(bytes));
    if let Err(error) = result {
        if error.kind() != ErrorKind::AlreadyExists {
            drop(fs::remove_file(path));
        }
        return Err(error);
    }
    Ok(())
}

/// Marks `path` excluded from Time Machine the way `tmutil addexclusion` does.
pub(crate) fn exclude_from_backup(path: &Path) -> io::Result<()> {
    rustix::fs::setxattr(
        path,
        BACKUP_EXCLUDE_XATTR,
        &BACKUP_EXCLUDE_VALUE,
        rustix::fs::XattrFlags::empty(),
    )
    .map_err(io::Error::from)
}

/// Whether `path` carries the backup exclusion this module writes.
#[cfg(test)]
pub(crate) fn is_excluded_from_backup(path: &Path) -> bool {
    let mut value = [0_u8; 128];
    rustix::fs::getxattr(path, BACKUP_EXCLUDE_XATTR, &mut value[..])
        .is_ok_and(|len| value.get(..len) == Some(&BACKUP_EXCLUDE_VALUE[..]))
}

impl FailedAudioStore {
    pub(crate) const fn new(dir: PathBuf) -> Self {
        Self { dir }
    }

    #[cfg(test)]
    pub(crate) fn dir(&self) -> &Path {
        &self.dir
    }

    fn wav_path(&self, id: &str) -> PathBuf {
        self.dir.join(format!("{id}.wav"))
    }

    fn meta_path(&self, id: &str) -> PathBuf {
        self.dir.join(format!("{id}.json"))
    }

    /// Creates the folder owner-only, tightens an older one, and excludes it
    /// from backups. A failed exclusion is reported but does not stop a save.
    fn prepare_dir(&self) -> io::Result<()> {
        DirBuilder::new()
            .recursive(true)
            .mode(0o700)
            .create(&self.dir)?;
        fs::set_permissions(&self.dir, fs::Permissions::from_mode(0o700))?;
        if let Err(error) = exclude_from_backup(&self.dir) {
            tracing::warn!("[stt] failed_audio_backup_exclusion_error {error}");
        }
        Ok(())
    }

    /// Writes the recording and its sidecar, then prunes. Returns the new id.
    /// The recording just written survives the prune whatever its size.
    pub(crate) fn keep(
        &self,
        wav: &[u8],
        meta: &FailedAudioMeta,
        now_ms: u64,
    ) -> io::Result<String> {
        self.prepare_dir()?;
        let mut counter = 1_u32;
        let id = loop {
            let id = if counter == 1 {
                now_ms.to_string()
            } else {
                format!("{now_ms}-{counter}")
            };
            match write_private(&self.wav_path(&id), wav) {
                Ok(()) => break id,
                Err(error) if error.kind() == ErrorKind::AlreadyExists && counter < 9_999 => {
                    counter += 1;
                }
                Err(error) => return Err(error),
            }
        };
        match serde_json::to_vec(meta) {
            Ok(json) => {
                if let Err(error) = write_private(&self.meta_path(&id), &json) {
                    tracing::warn!("[stt] failed_audio_sidecar_error {error}");
                }
            }
            Err(error) => tracing::warn!("[stt] failed_audio_sidecar_error {error}"),
        }
        let _removed = self.prune(now_ms, Some(&id));
        Ok(id)
    }

    /// The kept recordings, newest first.
    pub(crate) fn list(&self) -> Vec<FailedRecording> {
        let Ok(entries) = fs::read_dir(&self.dir) else {
            return Vec::new();
        };
        let mut items: Vec<((u64, u32), FailedRecording)> = entries
            .filter_map(Result::ok)
            .filter_map(|entry| {
                let path = entry.path();
                if path.extension().is_none_or(|ext| ext != "wav") {
                    return None;
                }
                let id = path.file_stem()?.to_str()?.to_owned();
                let key = parse_id(&id)?;
                let metadata = entry.metadata().ok()?;
                if !metadata.is_file() {
                    return None;
                }
                let sidecar = self.meta_path(&id);
                let sidecar_bytes = fs::metadata(&sidecar).map_or(0, |meta| meta.len());
                let mut meta = fs::read(&sidecar)
                    .ok()
                    .and_then(|bytes| serde_json::from_slice::<FailedAudioMeta>(&bytes).ok())
                    .unwrap_or_default();
                // The id stamp is the creation time: recordings kept before
                // sidecars existed have nothing else.
                meta.created_at_ms = key.0;
                Some((
                    key,
                    FailedRecording {
                        id,
                        meta,
                        bytes: metadata.len() + sidecar_bytes,
                    },
                ))
            })
            .collect();
        items.sort_by_key(|(key, _)| std::cmp::Reverse(*key));
        items.into_iter().map(|(_, item)| item).collect()
    }

    /// The facts for one recording, if it is still kept.
    pub(crate) fn get(&self, id: &str) -> Option<FailedRecording> {
        if !is_valid_id(id) {
            return None;
        }
        self.list().into_iter().find(|item| item.id == id)
    }

    /// The WAV bytes of one kept recording.
    pub(crate) fn read(&self, id: &str) -> io::Result<Vec<u8>> {
        if !is_valid_id(id) {
            return Err(io::Error::new(
                ErrorKind::InvalidInput,
                "not a kept recording",
            ));
        }
        fs::read(self.wav_path(id))
    }

    /// Replaces the failure reason in a recording's sidecar.
    pub(crate) fn set_reason(&self, id: &str, reason: &str) -> io::Result<()> {
        let mut item = self
            .get(id)
            .ok_or_else(|| io::Error::new(ErrorKind::NotFound, "not a kept recording"))?;
        item.meta.reason = Some(reason.to_owned());
        let json = serde_json::to_vec(&item.meta).map_err(io::Error::other)?;
        let temp = self.dir.join(format!("{id}.json.tmp"));
        drop(fs::remove_file(&temp));
        write_private(&temp, &json)?;
        fs::rename(&temp, self.meta_path(id))
    }

    /// Deletes one recording and its sidecar. Ids that are not ours are ignored.
    pub(crate) fn remove(&self, id: &str) -> bool {
        if !is_valid_id(id) {
            return false;
        }
        let removed = fs::remove_file(self.wav_path(id)).is_ok();
        drop(fs::remove_file(self.meta_path(id)));
        removed
    }

    /// Deletes every kept recording, any sidecar left without one, then the
    /// folder if nothing else is in it.
    pub(crate) fn remove_all(&self) -> usize {
        let mut removed = 0;
        for item in self.list() {
            if self.remove(&item.id) {
                removed += 1;
            }
        }
        if let Ok(entries) = fs::read_dir(&self.dir) {
            for entry in entries.filter_map(Result::ok) {
                let name = entry.file_name();
                let ours = name
                    .to_str()
                    .and_then(|name| name.split_once('.'))
                    .is_some_and(|(stem, ext)| {
                        matches!(ext, "json" | "json.tmp") && is_valid_id(stem)
                    });
                if ours {
                    drop(fs::remove_file(entry.path()));
                }
            }
        }
        drop(fs::remove_dir(&self.dir));
        removed
    }

    /// Enforces the limits oldest first and keeps the backup exclusion in
    /// place. `sparing` survives everything; the newest recording also
    /// survives the byte cap so one long dictation is never lost to it.
    pub(crate) fn prune(&self, now_ms: u64, sparing: Option<&str>) -> usize {
        if !self.dir.is_dir() {
            return 0;
        }
        // Folders from older versions may predate the owner-only rule.
        if let Err(error) = fs::set_permissions(&self.dir, fs::Permissions::from_mode(0o700)) {
            tracing::warn!("[stt] failed_audio_permissions_error {error}");
        }
        if let Err(error) = exclude_from_backup(&self.dir) {
            tracing::warn!("[stt] failed_audio_backup_exclusion_error {error}");
        }
        let items = self.list();
        let (spared, rest): (Vec<_>, Vec<_>) = items
            .into_iter()
            .partition(|item| Some(item.id.as_str()) == sparing);
        let max_age_ms = duration_ms(MAX_AGE);
        let mut total = 0_u64;
        let mut removed = 0;
        for (index, item) in spared.iter().chain(rest.iter()).enumerate() {
            total = total.saturating_add(item.bytes);
            if Some(item.id.as_str()) == sparing {
                continue;
            }
            let expired = now_ms.saturating_sub(item.meta.created_at_ms) > max_age_ms;
            let over_limit = index >= KEEP_LIMIT || (index > 0 && total > MAX_BYTES);
            if (over_limit || expired) && self.remove(&item.id) {
                removed += 1;
            }
        }
        removed
    }

    /// Launch-time policy: with the off switch set, delete everything kept;
    /// otherwise apply the limits. Returns how many recordings went.
    pub(crate) fn apply_launch_policy(&self, enabled: bool, now_ms: u64) -> usize {
        if enabled {
            self.prune(now_ms, None)
        } else {
            self.remove_all()
        }
    }
}

#[cfg(test)]
mod tests {
    use std::env;
    use std::fs;
    use std::os::unix::fs::PermissionsExt;
    use std::sync::atomic::{AtomicU32, Ordering};

    use super::{
        FailedAudioMeta, FailedAudioStore, KEEP_LIMIT, MAX_AGE, MAX_BYTES, duration_ms,
        enabled_from, exclude_from_backup, is_excluded_from_backup, is_valid_id,
    };

    static NEXT: AtomicU32 = AtomicU32::new(0);

    fn temp_store() -> FailedAudioStore {
        let unique = NEXT.fetch_add(1, Ordering::Relaxed);
        let root =
            env::temp_dir().join(format!("bolo-failed-audio-{}-{unique}", std::process::id()));
        drop(fs::remove_dir_all(&root));
        FailedAudioStore::new(root.join("failed-audio"))
    }

    fn cleanup(store: &FailedAudioStore) {
        if let Some(parent) = store.dir().parent() {
            drop(fs::remove_dir_all(parent));
        }
    }

    fn meta(created_at_ms: u64) -> FailedAudioMeta {
        FailedAudioMeta {
            created_at_ms,
            duration_ms: 1_500,
            language: Some(String::from("en-US")),
            target_bundle_id: Some(String::from("com.apple.TextEdit")),
            reason: Some(String::from("No transcript came back.")),
        }
    }

    fn mode(path: &std::path::Path) -> u32 {
        fs::metadata(path).map_or(0, |meta| meta.permissions().mode() & 0o777)
    }

    const DAY_MS: u64 = 24 * 60 * 60 * 1_000;
    const START_MS: u64 = 1_800_000_000_000;

    #[test]
    fn keeps_audio_privately_with_a_sidecar() {
        let store = temp_store();
        let id = store
            .keep(b"RIFFaudio", &meta(START_MS), START_MS)
            .unwrap_or_default();
        assert_eq!(id, START_MS.to_string());
        assert_eq!(mode(store.dir()), 0o700);
        assert_eq!(mode(&store.dir().join(format!("{id}.wav"))), 0o600);
        assert_eq!(mode(&store.dir().join(format!("{id}.json"))), 0o600);
        assert_eq!(store.read(&id).ok().as_deref(), Some(&b"RIFFaudio"[..]));
        let listed = store.list();
        assert_eq!(listed.len(), 1);
        assert_eq!(listed[0].meta, meta(START_MS));
        // The sidecar holds only these facts: there is no transcript field.
        let sidecar = fs::read(store.dir().join(format!("{id}.json"))).unwrap_or_default();
        let value: serde_json::Value = serde_json::from_slice(&sidecar).unwrap_or_default();
        let mut keys: Vec<&str> = value
            .as_object()
            .map(|object| object.keys().map(String::as_str).collect())
            .unwrap_or_default();
        keys.sort_unstable();
        assert_eq!(
            keys,
            [
                "created_at_ms",
                "duration_ms",
                "language",
                "reason",
                "target_bundle_id"
            ]
        );
        cleanup(&store);
    }

    #[test]
    fn an_existing_open_folder_is_tightened_and_excluded_from_backup() {
        let store = temp_store();
        assert!(fs::create_dir_all(store.dir()).is_ok());
        assert!(fs::set_permissions(store.dir(), fs::Permissions::from_mode(0o755)).is_ok());
        assert!(store.keep(b"x", &meta(START_MS), START_MS).is_ok());
        assert_eq!(mode(store.dir()), 0o700);
        assert!(is_excluded_from_backup(store.dir()));
        cleanup(&store);
    }

    #[test]
    fn the_same_millisecond_gets_distinct_names() {
        let store = temp_store();
        let first = store
            .keep(b"a", &meta(START_MS), START_MS)
            .unwrap_or_default();
        let second = store
            .keep(b"b", &meta(START_MS), START_MS)
            .unwrap_or_default();
        assert_eq!(first, START_MS.to_string());
        assert_eq!(second, format!("{START_MS}-2"));
        assert_eq!(store.list().len(), 2);
        // Newest first: the second save sorts ahead of the first.
        assert_eq!(store.list()[0].id, second);
        cleanup(&store);
    }

    #[test]
    fn keeps_at_most_the_newest_twenty() {
        let store = temp_store();
        let mut ids = Vec::new();
        for minute in 0..(KEEP_LIMIT as u64 + 3) {
            let now = START_MS + minute * 60_000;
            ids.push(store.keep(b"x", &meta(now), now).unwrap_or_default());
        }
        let listed: Vec<String> = store.list().into_iter().map(|item| item.id).collect();
        assert_eq!(listed.len(), KEEP_LIMIT);
        assert_eq!(listed.first(), ids.last());
        for oldest in &ids[..3] {
            assert!(!listed.contains(oldest));
        }
        cleanup(&store);
    }

    #[test]
    fn drops_recordings_older_than_seven_days() {
        let store = temp_store();
        let old = START_MS;
        let recent = START_MS + 6 * DAY_MS;
        assert!(store.keep(b"x", &meta(old), old).is_ok());
        assert!(store.keep(b"x", &meta(recent), recent).is_ok());
        assert_eq!(store.list().len(), 2);
        // One minute past the age limit for the older recording only.
        let now = old + duration_ms(MAX_AGE) + 60_000;
        assert_eq!(store.prune(now, None), 1);
        let listed = store.list();
        assert_eq!(listed.len(), 1);
        assert_eq!(listed[0].id, recent.to_string());
        cleanup(&store);
    }

    #[test]
    fn the_byte_cap_evicts_oldest_first_and_never_the_one_that_just_failed() {
        let store = temp_store();
        assert!(store.keep(b"x", &meta(START_MS), START_MS).is_ok());
        assert!(store.keep(b"x", &meta(START_MS + 1), START_MS + 1).is_ok());
        // Grow both kept files past half the cap with sparse files so the
        // test writes almost nothing to disk.
        for id in [START_MS.to_string(), (START_MS + 1).to_string()] {
            let file = fs::OpenOptions::new()
                .write(true)
                .open(store.dir().join(format!("{id}.wav")));
            assert!(file.and_then(|file| file.set_len(MAX_BYTES / 2)).is_ok());
        }
        // Saving a third recording prunes on the spot: the oldest goes
        // because the three together are over the cap.
        let newest = START_MS + 2;
        let id = store.keep(b"x", &meta(newest), newest).unwrap_or_default();
        let listed: Vec<String> = store.list().into_iter().map(|item| item.id).collect();
        assert_eq!(listed, vec![id.clone(), (START_MS + 1).to_string()]);
        // The new recording alone is over the whole cap and still survives;
        // the older one goes instead.
        let path = store.dir().join(format!("{id}.wav"));
        assert!(
            fs::OpenOptions::new()
                .write(true)
                .open(&path)
                .and_then(|file| file.set_len(MAX_BYTES + 1))
                .is_ok()
        );
        assert_eq!(store.prune(newest, Some(&id)), 1);
        let remaining: Vec<String> = store.list().into_iter().map(|item| item.id).collect();
        assert_eq!(remaining, vec![id]);
        // At launch nothing is spared, but the newest recording still
        // survives the byte cap on its own.
        assert_eq!(store.prune(newest, None), 0);
        assert_eq!(store.list().len(), 1);
        cleanup(&store);
    }

    #[test]
    fn the_byte_cap_keeps_newer_recordings_within_budget() {
        let store = temp_store();
        for offset in 0..3 {
            let now = START_MS + offset;
            let id = store.keep(b"x", &meta(now), now).unwrap_or_default();
            let file = fs::OpenOptions::new()
                .write(true)
                .open(store.dir().join(format!("{id}.wav")));
            assert!(file.and_then(|file| file.set_len(MAX_BYTES / 3)).is_ok());
        }
        // Three thirds plus the sidecars tip the total over the cap: only
        // the oldest goes.
        assert_eq!(store.prune(START_MS + 3, None), 1);
        let listed: Vec<String> = store.list().into_iter().map(|item| item.id).collect();
        assert_eq!(
            listed,
            vec![(START_MS + 2).to_string(), (START_MS + 1).to_string()]
        );
        cleanup(&store);
    }

    #[test]
    fn the_just_failed_recording_survives_even_when_its_clock_is_old() {
        let store = temp_store();
        // A wrong clock can stamp the new recording as long expired.
        let id = store
            .keep(b"x", &meta(START_MS), START_MS)
            .unwrap_or_default();
        assert_eq!(store.prune(START_MS + 30 * DAY_MS, Some(&id)), 0);
        assert_eq!(store.list().len(), 1);
        cleanup(&store);
    }

    #[test]
    fn pruning_and_removal_leave_other_files_alone() {
        let store = temp_store();
        assert!(store.keep(b"x", &meta(START_MS), START_MS).is_ok());
        let notes = store.dir().join("notes.txt");
        let stranger = store.dir().join("holiday.wav");
        assert!(fs::write(&notes, b"x").is_ok());
        assert!(fs::write(&stranger, b"x").is_ok());
        assert!(!store.remove("../notes"));
        assert!(!store.remove("holiday"));
        assert!(store.read("../../etc/passwd").is_err());
        assert_eq!(store.prune(START_MS + 30 * DAY_MS, None), 1);
        assert!(notes.exists() && stranger.exists());
        // The folder stays when something that is not ours is inside it.
        assert_eq!(store.remove_all(), 0);
        assert!(store.dir().exists());
        cleanup(&store);
    }

    #[test]
    fn the_off_switch_deletes_everything_kept_at_launch() {
        let store = temp_store();
        assert!(store.keep(b"x", &meta(START_MS), START_MS).is_ok());
        assert!(store.keep(b"y", &meta(START_MS + 1), START_MS + 1).is_ok());
        assert_eq!(store.apply_launch_policy(false, START_MS + 2), 2);
        assert!(store.list().is_empty());
        assert!(!store.dir().exists());
        cleanup(&store);
    }

    #[test]
    fn the_off_switch_also_clears_orphaned_sidecars() {
        let store = temp_store();
        assert!(store.keep(b"x", &meta(START_MS), START_MS).is_ok());
        // A sidecar whose audio is gone, and a rename interrupted mid-way.
        assert!(fs::write(store.dir().join("1700000000000.json"), b"{}").is_ok());
        assert!(fs::write(store.dir().join("1700000000001.json.tmp"), b"{}").is_ok());
        assert_eq!(store.apply_launch_policy(false, START_MS), 1);
        assert!(!store.dir().exists());
        cleanup(&store);
    }

    #[test]
    fn launch_tightens_a_folder_left_open_by_an_older_version() {
        let store = temp_store();
        assert!(fs::create_dir_all(store.dir()).is_ok());
        assert!(fs::set_permissions(store.dir(), fs::Permissions::from_mode(0o755)).is_ok());
        assert!(fs::write(store.dir().join(format!("{START_MS}.wav")), b"x").is_ok());
        assert_eq!(store.apply_launch_policy(true, START_MS), 0);
        assert_eq!(mode(store.dir()), 0o700);
        assert!(is_excluded_from_backup(store.dir()));
        cleanup(&store);
    }

    #[test]
    fn the_launch_policy_prunes_when_on() {
        let store = temp_store();
        assert!(store.keep(b"x", &meta(START_MS), START_MS).is_ok());
        assert_eq!(store.apply_launch_policy(true, START_MS + DAY_MS), 0);
        assert_eq!(store.list().len(), 1);
        assert_eq!(
            store.apply_launch_policy(true, START_MS + duration_ms(MAX_AGE) + 1),
            1
        );
        // A missing folder is fine at launch.
        assert_eq!(temp_store().apply_launch_policy(true, START_MS), 0);
        cleanup(&store);
    }

    #[test]
    fn keeping_is_on_unless_switched_off() {
        assert!(enabled_from(None));
        assert!(enabled_from(Some("on")));
        assert!(enabled_from(Some("yes")));
        assert!(enabled_from(Some("whatever")));
        for off in ["off", "OFF", "0", "false", "no", " off "] {
            assert!(!enabled_from(Some(off)), "{off} must switch keeping off");
        }
    }

    #[test]
    fn set_reason_rewrites_only_the_sidecar() {
        let store = temp_store();
        let id = store
            .keep(b"wav", &meta(START_MS), START_MS)
            .unwrap_or_default();
        assert!(store.set_reason(&id, "Retry failed.").is_ok());
        let item = store.get(&id);
        assert_eq!(
            item.and_then(|item| item.meta.reason).as_deref(),
            Some("Retry failed.")
        );
        assert_eq!(mode(&store.dir().join(format!("{id}.json"))), 0o600);
        assert_eq!(store.read(&id).ok().as_deref(), Some(&b"wav"[..]));
        assert!(store.set_reason("123", "x").is_err());
        cleanup(&store);
    }

    #[test]
    fn ids_are_stamps_with_an_optional_counter() {
        assert!(is_valid_id("1800000000000"));
        assert!(is_valid_id("1800000000000-2"));
        for bad in [
            "",
            "-2",
            "abc",
            "1800000000000-",
            "1-2-3",
            "../1",
            "1.wav",
            "1-99999",
        ] {
            assert!(!is_valid_id(bad), "{bad} must be rejected");
        }
    }

    #[test]
    fn recordings_from_before_sidecars_still_list() {
        let store = temp_store();
        assert!(fs::create_dir_all(store.dir()).is_ok());
        assert!(fs::write(store.dir().join("1700000000000.wav"), b"x").is_ok());
        let listed = store.list();
        assert_eq!(listed.len(), 1);
        assert_eq!(listed[0].meta.created_at_ms, 1_700_000_000_000);
        assert_eq!(listed[0].meta.reason, None);
        cleanup(&store);
    }

    #[test]
    fn backup_exclusion_marks_a_plain_directory() {
        let store = temp_store();
        assert!(fs::create_dir_all(store.dir()).is_ok());
        assert!(!is_excluded_from_backup(store.dir()));
        assert!(exclude_from_backup(store.dir()).is_ok());
        assert!(is_excluded_from_backup(store.dir()));
        // Time Machine's own tool agrees that the folder is excluded.
        let output = std::process::Command::new("/usr/bin/tmutil")
            .arg("isexcluded")
            .arg(store.dir())
            .output();
        let stdout = output
            .map(|output| String::from_utf8_lossy(&output.stdout).into_owned())
            .unwrap_or_default();
        assert!(stdout.starts_with("[Excluded]"), "tmutil said: {stdout}");
        cleanup(&store);
    }
}
