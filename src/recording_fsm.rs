//! Pure push-to-talk recording lifecycle state machine.
//!
//! The machine also owns the dictation generation: every accepted press
//! starts a new one, and a pipeline asks the machine whether its
//! generation may still insert text. Escape cancels the dictation that is
//! recording or transcribing, and every generation up to it can then never
//! insert or reach history.

/// The current recording lifecycle state.
#[derive(Clone, Copy, Debug, Default, Eq, PartialEq)]
pub(crate) enum State {
    /// No dictation is recording or waiting for its transcript.
    #[default]
    Idle,
    /// A recording has started and is waiting for release.
    Recording,
    /// The key was released and the latest dictation's pipeline has not
    /// inserted or ended yet.
    Transcribing,
}

/// Input events accepted by the recording state machine.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) enum Event {
    /// The push-to-talk key was pressed.
    Press,
    /// The push-to-talk key was released.
    Release,
    /// The watchdog found a stale recording.
    WatchdogTimeout,
    /// Starting the recorder failed.
    StartFailed,
    /// Escape was pressed while a dictation was active.
    Cancel,
    /// The pipeline for this generation has text and asks to insert it.
    Deliver(u64),
    /// The pipeline for this generation ended, inserted or not.
    PipelineEnded(u64),
}

/// Side effect command produced by a transition.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) enum Command {
    /// Start a new recording.
    StartRecording,
    /// Finish the active recording.
    FinishRecording,
    /// Drop the active recording without transcribing it.
    DiscardRecording,
    /// Stop the transcription in flight and insert nothing.
    DiscardTranscription,
    /// Insert the pipeline's text.
    Insert,
    /// A newer press superseded this dictation: keep it in history only.
    Retain,
    /// This dictation was cancelled: drop its text without a trace.
    Drop,
    /// No side effect is needed.
    Ignore,
}

/// How a pipeline's generation relates to the machine's current one.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) enum Standing {
    /// The latest dictation, not cancelled.
    Current,
    /// A newer press started another dictation.
    Superseded,
    /// Escape cancelled this dictation or a newer one.
    Cancelled,
}

/// A pure push-to-talk state machine.
#[derive(Clone, Copy, Debug, Default, Eq, PartialEq)]
pub(crate) struct RecordingFsm {
    state: State,
    generation: u64,
    /// Every generation at or below this one was cancelled.
    cancelled_through: Option<u64>,
}

impl RecordingFsm {
    /// Creates an idle state machine.
    #[cfg(test)]
    #[must_use]
    pub(crate) const fn new() -> Self {
        Self {
            state: State::Idle,
            generation: 0,
            cancelled_through: None,
        }
    }

    /// Creates an idle state machine whose latest dictation is `generation`.
    #[cfg(test)]
    #[must_use]
    pub(crate) const fn at_generation(generation: u64) -> Self {
        Self {
            state: State::Idle,
            generation,
            cancelled_through: None,
        }
    }

    /// Returns the current state.
    #[cfg(test)]
    #[must_use]
    pub(crate) const fn state(self) -> State {
        self.state
    }

    /// The generation of the latest accepted press.
    #[must_use]
    pub(crate) const fn generation(self) -> u64 {
        self.generation
    }

    /// Whether Escape belongs to Bolo right now. Outside a dictation it
    /// stays with the frontmost app.
    #[must_use]
    pub(crate) const fn escape_armed(self) -> bool {
        matches!(self.state, State::Recording | State::Transcribing)
    }

    /// How `generation` relates to the latest dictation.
    #[must_use]
    pub(crate) const fn standing(self, generation: u64) -> Standing {
        if let Some(cancelled) = self.cancelled_through
            && generation <= cancelled
        {
            Standing::Cancelled
        } else if generation == self.generation {
            Standing::Current
        } else {
            Standing::Superseded
        }
    }

    /// Applies an event and returns the side effect command for the caller.
    pub(crate) const fn handle(&mut self, event: Event) -> Command {
        let (next, command) = self.transition(event);
        *self = next;
        command
    }

    const fn transition(self, event: Event) -> (Self, Command) {
        let mut next = self;
        let command = match (self.state, event) {
            (State::Idle | State::Transcribing, Event::Press) => {
                next.state = State::Recording;
                next.generation = self.generation.wrapping_add(1);
                Command::StartRecording
            }
            (State::Recording, Event::Release | Event::WatchdogTimeout) => {
                next.state = State::Transcribing;
                Command::FinishRecording
            }
            (State::Recording, Event::StartFailed) => {
                next.state = State::Idle;
                Command::Ignore
            }
            (State::Recording, Event::Cancel) => {
                next.state = State::Idle;
                next.cancelled_through = Some(self.generation);
                Command::DiscardRecording
            }
            (State::Transcribing, Event::Cancel) => {
                next.state = State::Idle;
                next.cancelled_through = Some(self.generation);
                Command::DiscardTranscription
            }
            (_, Event::Deliver(generation)) => match self.standing(generation) {
                Standing::Cancelled => Command::Drop,
                Standing::Superseded => Command::Retain,
                Standing::Current => {
                    // Past this point the text is going in; a later Escape
                    // belongs to the app again.
                    next.state = State::Idle;
                    Command::Insert
                }
            },
            (State::Transcribing, Event::PipelineEnded(generation))
                if generation == self.generation =>
            {
                next.state = State::Idle;
                Command::Ignore
            }
            _ => Command::Ignore,
        };
        (next, command)
    }
}

#[cfg(test)]
mod tests {
    use super::{Command, Event, RecordingFsm, Standing, State};

    /// A machine whose latest dictation was released and is transcribing.
    fn transcribing() -> RecordingFsm {
        let mut fsm = RecordingFsm::new();
        assert_eq!(fsm.handle(Event::Press), Command::StartRecording);
        assert_eq!(fsm.handle(Event::Release), Command::FinishRecording);
        assert_eq!(fsm.state(), State::Transcribing);
        fsm
    }

    #[test]
    fn starts_recording_on_press_from_idle() {
        let mut fsm = RecordingFsm::new();

        let command = fsm.handle(Event::Press);

        assert_eq!(command, Command::StartRecording);
        assert_eq!(fsm.state(), State::Recording);
        assert_eq!(fsm.generation(), 1);
    }

    #[test]
    fn ignores_duplicate_press_while_recording() {
        let mut fsm = RecordingFsm::new();
        assert_eq!(fsm.handle(Event::Press), Command::StartRecording);

        let command = fsm.handle(Event::Press);

        assert_eq!(command, Command::Ignore);
        assert_eq!(fsm.state(), State::Recording);
        assert_eq!(fsm.generation(), 1);
    }

    #[test]
    fn release_moves_to_transcribing() {
        let mut fsm = RecordingFsm::new();
        assert_eq!(fsm.handle(Event::Press), Command::StartRecording);

        let command = fsm.handle(Event::Release);

        assert_eq!(command, Command::FinishRecording);
        assert_eq!(fsm.state(), State::Transcribing);
    }

    #[test]
    fn watchdog_timeout_finishes_recording() {
        let mut fsm = RecordingFsm::new();
        assert_eq!(fsm.handle(Event::Press), Command::StartRecording);

        let command = fsm.handle(Event::WatchdogTimeout);

        assert_eq!(command, Command::FinishRecording);
        assert_eq!(fsm.state(), State::Transcribing);
    }

    #[test]
    fn ignores_release_without_active_recording() {
        let mut fsm = RecordingFsm::new();

        let command = fsm.handle(Event::Release);

        assert_eq!(command, Command::Ignore);
        assert_eq!(fsm.state(), State::Idle);
    }

    #[test]
    fn start_failed_returns_to_idle() {
        let mut fsm = RecordingFsm::new();
        assert_eq!(fsm.handle(Event::Press), Command::StartRecording);

        assert_eq!(fsm.handle(Event::StartFailed), Command::Ignore);
        assert_eq!(fsm.state(), State::Idle);
        assert!(!fsm.escape_armed());
    }

    #[test]
    fn press_while_transcribing_starts_a_newer_dictation() {
        let mut fsm = transcribing();

        assert_eq!(fsm.handle(Event::Press), Command::StartRecording);

        assert_eq!(fsm.state(), State::Recording);
        assert_eq!(fsm.generation(), 2);
        assert_eq!(fsm.standing(1), Standing::Superseded);
        assert_eq!(fsm.handle(Event::Deliver(1)), Command::Retain);
        assert_eq!(fsm.state(), State::Recording);
    }

    #[test]
    fn current_pipeline_inserts_and_returns_to_idle() {
        let mut fsm = transcribing();

        assert_eq!(fsm.handle(Event::Deliver(1)), Command::Insert);

        assert_eq!(fsm.state(), State::Idle);
        assert!(!fsm.escape_armed());
        assert_eq!(fsm.handle(Event::PipelineEnded(1)), Command::Ignore);
        assert_eq!(fsm.handle(Event::Press), Command::StartRecording);
        assert_eq!(fsm.state(), State::Recording);
    }

    #[test]
    fn pipeline_end_without_insert_returns_to_idle() {
        let mut fsm = transcribing();

        assert_eq!(fsm.handle(Event::PipelineEnded(1)), Command::Ignore);

        assert_eq!(fsm.state(), State::Idle);
    }

    #[test]
    fn superseded_pipeline_end_leaves_newer_recording_alone() {
        let mut fsm = transcribing();
        assert_eq!(fsm.handle(Event::Press), Command::StartRecording);

        assert_eq!(fsm.handle(Event::PipelineEnded(1)), Command::Ignore);

        assert_eq!(fsm.state(), State::Recording);
        assert!(fsm.escape_armed());
    }

    #[test]
    fn cancel_while_recording_discards_the_recording() {
        let mut fsm = RecordingFsm::new();
        assert_eq!(fsm.handle(Event::Press), Command::StartRecording);
        assert!(fsm.escape_armed());

        assert_eq!(fsm.handle(Event::Cancel), Command::DiscardRecording);

        assert_eq!(fsm.state(), State::Idle);
        assert_eq!(fsm.standing(1), Standing::Cancelled);
        assert!(!fsm.escape_armed());
    }

    #[test]
    fn cancel_while_transcribing_discards_the_transcription() {
        let mut fsm = transcribing();
        assert!(fsm.escape_armed());

        assert_eq!(fsm.handle(Event::Cancel), Command::DiscardTranscription);

        assert_eq!(fsm.state(), State::Idle);
        assert_eq!(fsm.standing(1), Standing::Cancelled);
        assert!(!fsm.escape_armed());
    }

    #[test]
    fn release_after_cancel_does_nothing() {
        let mut fsm = RecordingFsm::new();
        assert_eq!(fsm.handle(Event::Press), Command::StartRecording);
        assert_eq!(fsm.handle(Event::Cancel), Command::DiscardRecording);

        assert_eq!(fsm.handle(Event::Release), Command::Ignore);
        assert_eq!(fsm.handle(Event::WatchdogTimeout), Command::Ignore);

        assert_eq!(fsm.state(), State::Idle);
        assert!(!fsm.escape_armed());
    }

    #[test]
    fn escape_outside_a_dictation_is_not_handled() {
        let mut fsm = RecordingFsm::new();
        assert!(!fsm.escape_armed());
        assert_eq!(fsm.handle(Event::Cancel), Command::Ignore);
        assert_eq!(fsm.standing(0), Standing::Current);

        let mut committed = transcribing();
        assert_eq!(committed.handle(Event::Deliver(1)), Command::Insert);
        assert!(!committed.escape_armed());
        // Text that is already going in is not taken back.
        assert_eq!(committed.handle(Event::Cancel), Command::Ignore);
        assert_eq!(committed.standing(1), Standing::Current);
    }

    #[test]
    fn stale_result_from_cancelled_dictation_never_inserts() {
        let mut fsm = transcribing();
        assert_eq!(fsm.handle(Event::Cancel), Command::DiscardTranscription);

        assert_eq!(fsm.handle(Event::Deliver(1)), Command::Drop);

        // A newer dictation must not revive the cancelled one.
        assert_eq!(fsm.handle(Event::Press), Command::StartRecording);
        assert_eq!(fsm.handle(Event::Deliver(1)), Command::Drop);
        assert_eq!(fsm.handle(Event::PipelineEnded(1)), Command::Ignore);
        assert_eq!(fsm.state(), State::Recording);
        assert_eq!(fsm.handle(Event::Release), Command::FinishRecording);
        assert_eq!(fsm.handle(Event::Deliver(2)), Command::Insert);
    }

    #[test]
    fn cancel_also_drops_older_superseded_pipelines() {
        let mut fsm = transcribing();
        assert_eq!(fsm.handle(Event::Press), Command::StartRecording);

        assert_eq!(fsm.handle(Event::Cancel), Command::DiscardRecording);

        assert_eq!(fsm.standing(1), Standing::Cancelled);
        assert_eq!(fsm.handle(Event::Deliver(1)), Command::Drop);
    }

    #[test]
    fn release_does_not_block_next_recording() {
        let mut fsm = transcribing();
        assert_eq!(fsm.handle(Event::PipelineEnded(1)), Command::Ignore);
        assert_eq!(fsm.state(), State::Idle);
        assert_eq!(fsm.handle(Event::Press), Command::StartRecording);
        assert_eq!(fsm.state(), State::Recording);
    }
}
