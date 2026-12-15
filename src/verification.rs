//! Select a batch transcript only when it clearly completes a suspicious stream.

use std::collections::HashSet;

/// Require a strict extension. Extra words elsewhere could hide a lost final word.
pub(super) fn prefer_batch(stream: &str, batch: &str) -> bool {
    if !stream.chars().any(char::is_alphanumeric) {
        return false;
    }
    let stream = words(stream);
    let batch = words(batch);
    let Some(tail) = batch.strip_prefix(stream.as_slice()) else {
        return false;
    };

    // Allow a short phrase even for brief commands. Beyond that, require
    // at least as much shared speech as uncorroborated speech.
    if tail.is_empty() || tail.len() > stream.len().max(4) {
        return false;
    }
    if tail.iter().any(|word| risky_addition(word)) {
        return false;
    }

    // Only reject repeats introduced by batch, including across the join.
    let mut seen: HashSet<_> = stream.windows(2).collect();
    batch[stream.len() - 1..]
        .windows(2)
        .all(|pair| pair[0] != pair[1] && seen.insert(pair))
}

pub(super) fn words(text: &str) -> Vec<String> {
    text.split_whitespace()
        .map(|word| {
            // Preserve signs, leading decimal points and internal separators.
            word.trim_start_matches(['"', '\'', '(', '[', '“', '‘'])
                .trim_end_matches(['"', '\'', ')', ']', '”', '’', '.', ',', ':', ';', '!', '?'])
                .to_lowercase()
                .replace('’', "'")
        })
        .filter(|word| !word.is_empty())
        .collect()
}

// Prefix equality already protects existing numbers and negations. Don't
// introduce either from the unconfirmed tail, even as part of a compound.
fn risky_addition(word: &str) -> bool {
    const NEGATIONS: &[&str] = &[
        "no", "not", "never", "none", "neither", "nor", "without", "cannot", "nothing", "nobody",
        "nowhere",
    ];
    const NUMBERS: &[&str] = &[
        "zero",
        "one",
        "two",
        "three",
        "four",
        "five",
        "six",
        "seven",
        "eight",
        "nine",
        "ten",
        "eleven",
        "twelve",
        "thirteen",
        "fourteen",
        "fifteen",
        "sixteen",
        "seventeen",
        "eighteen",
        "nineteen",
        "twenty",
        "thirty",
        "forty",
        "fifty",
        "sixty",
        "seventy",
        "eighty",
        "ninety",
        "hundred",
        "thousand",
        "million",
        "billion",
        "trillion",
        "percent",
    ];
    !word.chars().any(char::is_alphabetic)
        || word.chars().any(char::is_numeric)
        || word
            .split(|c: char| !c.is_alphabetic() && c != '\'')
            .any(|part| {
                part.ends_with("n't") || NEGATIONS.contains(&part) || NUMBERS.contains(&part)
            })
}

#[cfg(test)]
mod tests {
    use super::prefer_batch;

    #[test]
    fn accepts_a_missing_tail_with_surface_differences() {
        assert!(prefer_batch("send it", "Send it to Alex tomorrow."));
        assert!(prefer_batch(
            "don't send $2.50, yet",
            "Don’t send $2.50 yet, please."
        ));
    }

    #[test]
    fn requires_evidence_and_new_words() {
        assert!(!prefer_batch("", "Please send it."));
        assert!(!prefer_batch("...", "... send it"));
        assert!(!prefer_batch("send it", ""));
        assert!(!prefer_batch("send it", "Send it !"));
        assert!(!prefer_batch("send it", "Send it …"));
        assert!(!prefer_batch("send it now", "send it"));
    }

    #[test]
    fn rejects_longer_rewrites_and_weak_overlap() {
        assert!(!prefer_batch(
            "send it tomorrow",
            "please send it right now"
        ));
        assert!(!prefer_batch("send it to Sam", "send it to Pat tomorrow"));
        assert!(!prefer_batch("send it", "open the other window"));
        assert!(!prefer_batch(
            "okay",
            "okay thanks for watching the entire video"
        ));
    }

    #[test]
    fn protects_negations_and_quantities() {
        assert!(!prefer_batch("do not ship", "do ship the package today"));
        assert!(!prefer_batch("we can ship", "we can't ship until Friday"));
        assert!(!prefer_batch("ship it", "ship it or don’t"));
        assert!(!prefer_batch("ship it", "ship it or not"));
        assert!(!prefer_batch("pay 15", "pay 50 tomorrow"));
        assert!(!prefer_batch("set -5", "set 5 now"));
        assert!(!prefer_batch("set .5", "set 5 now"));
        assert!(!prefer_batch("send it", "send it at 5"));
        assert!(!prefer_batch("send it", "send it at 5pm"));
        assert!(!prefer_batch("pay twenty", "pay twenty five dollars"));
    }

    #[test]
    fn rejects_new_word_and_phrase_echoes_only() {
        assert!(!prefer_batch("send it", "send it, it now"));
        assert!(!prefer_batch("send it", "send it. Send it."));
        assert!(!prefer_batch("send it", "send it to Sam to Sam"));
        assert!(prefer_batch("very very good", "very very good news"));
    }
}
