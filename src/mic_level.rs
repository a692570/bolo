//! How loud the microphone is right now, as a 0 to 1 level for the recording
//! pill. The scale follows decibels, because loudness is heard that way: room
//! noise rests at 0, normal speech moves between about 0.4 and 0.9, and only
//! very loud speech reaches 1.

use std::time::Duration;

/// How often the pill gets a new level while the microphone is on.
pub(crate) const LEVEL_INTERVAL: Duration = Duration::from_millis(66);

/// Loudness that reads as 0. Quiet rooms measure below it.
const FLOOR_DB: f32 = -50.0;
/// Loudness that reads as 1.
const CEILING_DB: f32 = -15.0;

/// The part of a recording one level covers: its newest samples, as long as
/// the time between two levels.
pub(crate) fn newest_samples(samples: &[i16], sample_rate: u32) -> &[i16] {
    let window = usize::try_from(u128::from(sample_rate) * LEVEL_INTERVAL.as_millis() / 1_000)
        .unwrap_or(usize::MAX);
    &samples[samples.len().saturating_sub(window)..]
}

/// Level of one window of samples, from 0 to 1.
pub(crate) fn level(samples: &[i16]) -> f32 {
    level_for_rms(crate::frame_rms(samples))
}

fn level_for_rms(rms: f32) -> f32 {
    if rms <= 0.0 {
        return 0.0;
    }
    let decibels = 20.0 * rms.log10();
    ((decibels - FLOOR_DB) / (CEILING_DB - FLOOR_DB)).clamp(0.0, 1.0)
}

/// The line the overlay reads for one level.
pub(crate) fn level_line(level: f32) -> String {
    format!("{{\"level\": {level:.3}}}")
}

#[cfg(test)]
mod tests {
    #![allow(clippy::panic_in_result_fn)]

    use super::{level, level_for_rms, level_line, newest_samples};

    #[test]
    fn speech_moves_the_level_and_a_quiet_room_does_not() {
        assert!(level(&[]).abs() < f32::EPSILON);
        assert!(level(&[0; 960]).abs() < f32::EPSILON);
        // A quiet room, around -60 dB.
        assert!(level_for_rms(0.001).abs() < f32::EPSILON);
        // Soft, normal and strong speech stay inside the range the pill
        // is drawn for.
        for rms in [0.016, 0.03, 0.06, 0.11] {
            let level = level_for_rms(rms);
            assert!((0.4..=0.9).contains(&level), "rms {rms} read as {level}");
        }
        assert!(level_for_rms(0.06) > level_for_rms(0.03));
        // Full scale is capped.
        assert!((level(&[i16::MIN; 960]) - 1.0).abs() < f32::EPSILON);
    }

    #[test]
    fn a_level_covers_only_the_newest_moment() {
        // 66 ms at 16 kHz is 1056 samples.
        let mut samples = vec![i16::MAX; 5_000];
        samples.extend([0; 1_056]);
        assert_eq!(newest_samples(&samples, 16_000).len(), 1_056);
        assert!(level(newest_samples(&samples, 16_000)).abs() < f32::EPSILON);
        // A recording shorter than one window is used whole.
        assert_eq!(newest_samples(&samples[..10], 48_000).len(), 10);
    }

    #[test]
    fn the_level_line_holds_only_the_level() -> Result<(), serde_json::Error> {
        let line = level_line(0.123_456);
        let value: serde_json::Value = serde_json::from_str(&line)?;
        assert_eq!(value, serde_json::json!({"level": 0.123}));
        assert!(!line.contains('\n'));
        Ok(())
    }
}
