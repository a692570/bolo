//! The words the user taught Bolo, read from and written to the user's own
//! files: names and misheard words in `~/.bolo_vocabulary.json`, phrase fixes
//! in `~/.bolo/replacements.json` and the older `~/.bolo_snippets.json`.
//! Built-in vocabulary is never listed here.

use std::io::ErrorKind;
use std::path::{Path, PathBuf};

use serde::Serialize;
use tracing::warn;

use crate::{
    AppError, TextReplacement, read_replacements_file, read_vocabulary_values,
    save_replacements_file, save_vocabulary_values, vocabulary_object_aliases,
    vocabulary_value_term,
};

/// What kind of thing the user taught.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize)]
#[serde(rename_all = "lowercase")]
pub(crate) enum TaughtKind {
    /// A name or word to spell this way.
    Term,
    /// A misheard word and the word it stands for.
    Alias,
    /// A phrase and the text to paste instead.
    Replacement,
}

impl TaughtKind {
    pub(crate) fn parse(value: &str) -> Option<Self> {
        match value {
            "term" => Some(Self::Term),
            "alias" => Some(Self::Alias),
            "replacement" => Some(Self::Replacement),
            _ => None,
        }
    }
}

/// One row the user added. `heard` is empty for a [`TaughtKind::Term`].
#[derive(Clone, Debug, Eq, PartialEq, Serialize)]
pub(crate) struct TaughtWord {
    pub(crate) kind: TaughtKind,
    pub(crate) heard: String,
    pub(crate) write: String,
}

pub(crate) fn vocabulary_file(home: &Path) -> PathBuf {
    home.join(".bolo_vocabulary.json")
}

/// The phrase-fix files, in load order. New ones go in the first.
pub(crate) fn replacement_files(home: &Path) -> [PathBuf; 2] {
    [
        home.join(".bolo/replacements.json"),
        home.join(".bolo_snippets.json"),
    ]
}

/// Everything the user taught, in file order. An unreadable file is logged
/// and left out.
pub(crate) fn list(home: &Path) -> Vec<TaughtWord> {
    let mut words = Vec::new();
    match read_vocabulary_values(&vocabulary_file(home)) {
        Ok(values) => {
            for value in &values {
                let Some(term) = vocabulary_value_term(value) else {
                    continue;
                };
                let aliases = aliases_of(value, &term);
                if aliases.is_empty() {
                    words.push(TaughtWord {
                        kind: TaughtKind::Term,
                        heard: String::new(),
                        write: term,
                    });
                } else {
                    words.extend(aliases.into_iter().map(|heard| TaughtWord {
                        kind: TaughtKind::Alias,
                        heard,
                        write: term.clone(),
                    }));
                }
            }
        }
        Err(error) => warn!("taught words could not be read: {error}"),
    }
    for path in replacement_files(home) {
        words.extend(
            read_replacements_file(&path)
                .unwrap_or_default()
                .into_iter()
                .map(|fix| TaughtWord {
                    kind: TaughtKind::Replacement,
                    heard: fix.spoken,
                    write: fix.replacement,
                }),
        );
    }
    words
}

/// Teach a name or word. Returns false when it is already there.
pub(crate) fn add_term(home: &Path, term: &str) -> Result<bool, AppError> {
    let path = vocabulary_file(home);
    let mut values = read_vocabulary_values(&path)?;
    if values.iter().any(|value| has_term(value, term)) {
        return Ok(false);
    }
    values.push(serde_json::Value::String(term.to_owned()));
    save_vocabulary_values(&path, &values)?;
    Ok(true)
}

/// Teach that `heard` means `term`. A misheard word stands for one word at a
/// time, so an older meaning is replaced. Returns false when nothing is new.
pub(crate) fn add_alias(home: &Path, heard: &str, term: &str) -> Result<bool, AppError> {
    let path = vocabulary_file(home);
    let mut values = read_vocabulary_values(&path)?;
    if values
        .iter()
        .any(|value| has_term(value, term) && has_alias(value, heard))
    {
        return Ok(false);
    }
    // The word it stood for stays, with or without other misheard words.
    for value in values.iter_mut().filter(|value| has_alias(value, heard)) {
        let _none_left = drop_alias(value, heard);
    }
    if let Some(value) = values.iter_mut().find(|value| has_term(value, term)) {
        let written = vocabulary_value_term(value).unwrap_or_else(|| term.to_owned());
        let mut aliases = aliases_of(value, &written);
        aliases.push(heard.to_owned());
        *value = serde_json::json!({ "text": written, "aliases": aliases });
    } else {
        values.push(serde_json::json!({ "text": term, "aliases": [heard] }));
    }
    save_vocabulary_values(&path, &values)?;
    Ok(true)
}

/// Forget one taught row. Returns false when it is no longer there.
pub(crate) fn remove(home: &Path, word: &TaughtWord) -> Result<bool, AppError> {
    if word.kind == TaughtKind::Replacement {
        return remove_replacement(home, word);
    }
    let path = vocabulary_file(home);
    let mut values = read_vocabulary_values(&path)?;
    let mut removed = false;
    values.retain_mut(|value| {
        if !has_term(value, &word.write) {
            return true;
        }
        if word.kind == TaughtKind::Term {
            let is_term = aliases_of(value, &word.write).is_empty();
            removed |= is_term;
            return !is_term;
        }
        if !has_alias(value, &word.heard) {
            return true;
        }
        removed = true;
        // The window lists such an entry only by its misheard words, so
        // removing the last row removes the entry.
        !drop_alias(value, &word.heard)
    });
    if removed {
        save_vocabulary_values(&path, &values)?;
    }
    Ok(removed)
}

fn remove_replacement(home: &Path, word: &TaughtWord) -> Result<bool, AppError> {
    let mut removed = false;
    for path in replacement_files(home) {
        let fixes = match read_replacements_file(&path) {
            Ok(fixes) => fixes,
            Err(AppError::Io(error)) if error.kind() == ErrorKind::NotFound => continue,
            Err(error) => return Err(error),
        };
        let kept: Vec<TextReplacement> = fixes
            .iter()
            .filter(|fix| {
                !(one_line(&fix.spoken).eq_ignore_ascii_case(&one_line(&word.heard))
                    && one_line(&fix.replacement) == one_line(&word.write))
            })
            .cloned()
            .collect();
        if kept.len() < fixes.len() {
            save_replacements_file(&path, &kept)?;
            removed = true;
        }
    }
    Ok(removed)
}

/// Text the way the window sends it back: a saved fix may span lines.
fn one_line(text: &str) -> String {
    text.split_whitespace().collect::<Vec<_>>().join(" ")
}

fn has_term(value: &serde_json::Value, term: &str) -> bool {
    vocabulary_value_term(value).is_some_and(|existing| existing.eq_ignore_ascii_case(term))
}

fn has_alias(value: &serde_json::Value, alias: &str) -> bool {
    vocabulary_value_term(value).is_some_and(|term| {
        aliases_of(value, &term)
            .iter()
            .any(|existing| existing.eq_ignore_ascii_case(alias))
    })
}

/// The misheard words of one entry. One that only repeats the term is
/// ignored, the same way loading ignores it.
fn aliases_of(value: &serde_json::Value, term: &str) -> Vec<String> {
    value
        .as_object()
        .map(vocabulary_object_aliases)
        .unwrap_or_default()
        .into_iter()
        .filter(|alias| !alias.eq_ignore_ascii_case(term))
        .collect()
}

/// Take one misheard word out of an entry. Returns true when none is left.
fn drop_alias(value: &mut serde_json::Value, alias: &str) -> bool {
    let Some(term) = vocabulary_value_term(value) else {
        return false;
    };
    let mut aliases = aliases_of(value, &term);
    aliases.retain(|existing| !existing.eq_ignore_ascii_case(alias));
    let empty = aliases.is_empty();
    *value = serde_json::json!({ "text": term, "aliases": aliases });
    empty
}

#[cfg(test)]
mod tests {
    #![allow(clippy::panic_in_result_fn)]

    use std::path::PathBuf;
    use std::{env, fs, process};

    use super::{
        TaughtKind, TaughtWord, add_alias, add_term, list, remove, replacement_files,
        vocabulary_file,
    };
    use crate::AppError;

    fn temp_home(name: &str) -> Result<PathBuf, AppError> {
        let home = env::temp_dir().join(format!("bolo-taught-{name}-{}", process::id()));
        fs::create_dir_all(home.join(".bolo"))?;
        Ok(home)
    }

    fn word(kind: TaughtKind, heard: &str, write: &str) -> TaughtWord {
        TaughtWord {
            kind,
            heard: heard.to_owned(),
            write: write.to_owned(),
        }
    }

    #[test]
    fn lists_only_what_the_user_added() -> Result<(), AppError> {
        let home = temp_home("list")?;
        assert_eq!(list(&home), []);
        fs::write(
            vocabulary_file(&home),
            r#"["Telnyx", {"text": "Sinead", "aliases": ["shunade", "sinead"]}]"#,
        )?;
        let [new, old] = replacement_files(&home);
        fs::write(new, r#"{"my sign off": "Best, Sam"}"#)?;
        fs::write(old, r#"{"my address": "1 Main St"}"#)?;
        assert_eq!(
            list(&home),
            [
                word(TaughtKind::Term, "", "Telnyx"),
                // An alias that only repeats the word is not a row.
                word(TaughtKind::Alias, "shunade", "Sinead"),
                word(TaughtKind::Replacement, "my sign off", "Best, Sam"),
                word(TaughtKind::Replacement, "my address", "1 Main St"),
            ]
        );
        fs::remove_dir_all(&home)?;
        Ok(())
    }

    #[test]
    fn a_misheard_word_has_one_meaning_at_a_time() -> Result<(), AppError> {
        let home = temp_home("alias")?;
        assert!(add_term(&home, "Sinead")?);
        assert!(!add_term(&home, "sinead")?);
        assert!(add_alias(&home, "shunade", "Sinead")?);
        assert!(!add_alias(&home, "Shunade", "Sinead")?);
        assert_eq!(list(&home), [word(TaughtKind::Alias, "shunade", "Sinead")]);
        // The same sound now means someone else. The first name stays known.
        assert!(add_alias(&home, "shunade", "Shunit")?);
        assert_eq!(
            list(&home),
            [
                word(TaughtKind::Term, "", "Sinead"),
                word(TaughtKind::Alias, "shunade", "Shunit"),
            ]
        );
        fs::remove_dir_all(&home)?;
        Ok(())
    }

    #[test]
    fn removing_takes_exactly_the_named_row() -> Result<(), AppError> {
        let home = temp_home("remove")?;
        assert!(add_term(&home, "Telnyx")?);
        assert!(add_alias(&home, "shunade", "Sinead")?);
        assert!(add_alias(&home, "shin aid", "Sinead")?);
        let [fixes, _] = replacement_files(&home);
        fs::write(&fixes, r#"{"my sign off": "Best,\nSam", "sig": "S"}"#)?;

        assert!(remove(
            &home,
            &word(TaughtKind::Alias, "shunade", "Sinead")
        )?);
        // The window sends a fix that spans lines back as one line.
        assert!(remove(
            &home,
            &word(TaughtKind::Replacement, "my sign off", "Best, Sam")
        )?);
        assert_eq!(
            list(&home),
            [
                word(TaughtKind::Term, "", "Telnyx"),
                word(TaughtKind::Alias, "shin aid", "Sinead"),
                word(TaughtKind::Replacement, "sig", "S"),
            ]
        );
        // Gone already, or a different kind of row: nothing changes.
        assert!(!remove(
            &home,
            &word(TaughtKind::Alias, "shunade", "Sinead")
        )?);
        assert!(!remove(&home, &word(TaughtKind::Term, "", "Sinead"))?);
        assert!(remove(&home, &word(TaughtKind::Term, "", "Telnyx"))?);
        fs::remove_dir_all(&home)?;
        Ok(())
    }

    #[test]
    fn a_broken_file_is_left_alone() -> Result<(), AppError> {
        let home = temp_home("broken")?;
        fs::write(vocabulary_file(&home), "{ not json")?;
        assert_eq!(list(&home), []);
        assert!(add_term(&home, "Telnyx").is_err());
        assert_eq!(fs::read_to_string(vocabulary_file(&home))?, "{ not json");
        fs::remove_dir_all(&home)?;
        Ok(())
    }
}
