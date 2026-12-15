//! Small, local English fixes for the first paste. Never infer new content:
//! change one verb form at a time and preserve the surrounding punctuation.

pub(super) fn is_english(language: &str) -> bool {
    language
        .split('-')
        .next()
        .is_some_and(|tag| tag.eq_ignore_ascii_case("en"))
}

fn agreement(subject: &str, verb: &str) -> Option<&'static str> {
    match (subject, verb) {
        ("he" | "she" | "it", "don't") => Some("doesn't"),
        ("he" | "she" | "it", "don’t") => Some("doesn’t"),
        ("he" | "she" | "it", "have") => Some("has"),
        ("he" | "she" | "it", "are") => Some("is"),
        ("he" | "she" | "it", "do") => Some("does"),
        ("he" | "she" | "it", "need") => Some("needs"),
        ("he" | "she" | "it", "want") => Some("wants"),
        ("i" | "we" | "you" | "they", "doesn't") => Some("don't"),
        ("i" | "we" | "you" | "they", "doesn’t") => Some("don’t"),
        ("i" | "we" | "you" | "they", "has") => Some("have"),
        ("i" | "we" | "you" | "they", "does") => Some("do"),
        ("i" | "we" | "you" | "they", "needs") => Some("need"),
        ("i" | "we" | "you" | "they", "wants") => Some("want"),
        ("we" | "you" | "they", "is") => Some("are"),
        ("we" | "you" | "they", "was") => Some("were"),
        ("i", "is" | "are") => Some("am"),
        _ => None,
    }
}

fn base_verb(word: &str) -> Option<&'static str> {
    match word {
        "went" | "goes" => Some("go"),
        "sent" | "sends" => Some("send"),
        "came" | "comes" => Some("come"),
        "took" | "takes" => Some("take"),
        "made" | "makes" => Some("make"),
        "gave" | "gives" => Some("give"),
        "said" | "says" => Some("say"),
        "got" | "gets" => Some("get"),
        "did" | "does" => Some("do"),
        "needed" | "needs" => Some("need"),
        "wanted" | "wants" => Some("want"),
        "worked" | "works" => Some("work"),
        "knew" | "knows" => Some("know"),
        "saw" | "sees" => Some("see"),
        "had" | "has" => Some("have"),
        "ran" | "runs" => Some("run"),
        "wrote" | "writes" => Some("write"),
        "bought" | "buys" => Some("buy"),
        "spoke" | "speaks" => Some("speak"),
        "told" | "tells" => Some("tell"),
        "thought" | "thinks" => Some("think"),
        _ => None,
    }
}

fn pronoun(word: &str) -> bool {
    matches!(word, "i" | "he" | "she" | "it" | "we" | "they" | "you")
}

fn negative(word: &str) -> bool {
    matches!(
        word,
        "didn't" | "didn’t" | "doesn't" | "doesn’t" | "don't" | "don’t"
    )
}

// Bound the rule to the beginning of a clause. "I did went" can be
// repaired, but the same adjacent verbs in "what I did worked" are valid.
fn correct_clause(clause: &str, result: &mut String) -> usize {
    let mut words = clause.split_whitespace();
    let (Some(first), Some(second)) = (words.next(), words.next()) else {
        result.push_str(clause);
        return 0;
    };
    let subject = first.to_ascii_lowercase();
    let third = words.clone().next();
    // "She need not" is already grammatical.
    if second == "need" && third == Some("not") {
        result.push_str(clause);
        return 0;
    }
    let fix = agreement(&subject, second);
    let second_out = fix.unwrap_or(second);
    let verb = if (pronoun(&subject) && (second_out == "did" || negative(second_out)))
        || ((subject == "did" || negative(&subject)) && pronoun(&second.to_ascii_lowercase()))
    {
        third.and_then(base_verb)
    } else if pronoun(&subject) && matches!(second_out, "have" | "has" | "had") {
        match third {
            Some("went") => Some("gone"),
            Some("wrote") => Some("written"),
            Some("took") => Some("taken"),
            Some("spoke") => Some("spoken"),
            Some("gave") => Some("given"),
            Some("did") => Some("done"),
            _ => None,
        }
    } else {
        None
    };
    if fix.is_none() && verb.is_none() {
        result.push_str(clause);
        return 0;
    }
    result.push_str(first);
    result.push(' ');
    result.push_str(second_out);
    if let Some(base) = verb {
        let _ = words.next();
        result.push(' ');
        result.push_str(base);
    }
    for word in words {
        result.push(' ');
        result.push_str(word);
    }
    usize::from(fix.is_some()) + usize::from(verb.is_some())
}

pub(super) fn correct(text: &mut String) -> usize {
    // A single quote within a contraction is fine. Skip quoted examples,
    // code, addresses and non-Latin scripts instead of guessing their intent.
    if text.chars().any(|c| !c.is_ascii() && c != '’')
        || text.contains(['"', '`', '/', '@', '_', '=', '{', '}', '<', '>'])
        || text
            .split_whitespace()
            .any(|s| s.starts_with(['\'', '’']) || s.ends_with(['\'', '’']))
    {
        return 0;
    }
    let mut result = String::with_capacity(text.len());
    let mut edits = 0;
    // The formatter has already normalized whitespace. A period in a
    // version or hostname is not a clause boundary.
    let mut start = 0;
    for (end, mark) in text.match_indices(['.', '!', '?', ';', ',']) {
        let next = end + mark.len();
        if next != text.len() && !text[next..].starts_with(' ') {
            continue;
        }
        edits += correct_clause(&text[start..end], &mut result);
        result.push_str(mark);
        start = next;
        if start < text.len() {
            result.push(' ');
            start += 1;
        }
    }
    edits += correct_clause(&text[start..], &mut result);
    if edits != 0 {
        *text = result;
    }
    edits
}

#[cfg(test)]
mod tests {
    use super::correct;

    #[test]
    fn local_fixes_are_idempotent() {
        for (source, expected) in [
            ("She don't know.", "She doesn't know."),
            (
                "He didn't knew. Did she had it?",
                "He didn't know. Did she have it?",
            ),
            ("She don’t needs it.", "She doesn’t need it."),
            ("Did he went? We was there!", "Did he go? We were there!"),
            (
                "I didn't sent it, they has it.",
                "I didn't send it, they have it.",
            ),
            (
                "It don't work on v1.9.10 at 3.14.",
                "It doesn't work on v1.9.10 at 3.14.",
            ),
            ("They wants 1,200 units", "They want 1,200 units"),
            (
                "He have wrote it. They had went.",
                "He has written it. They had gone.",
            ),
            ("Did you spoke to them?", "Did you speak to them?"),
        ] {
            let mut text = source.to_owned();
            assert!(correct(&mut text) > 0);
            assert_eq!(text, expected);
            assert_eq!(correct(&mut text), 0);
        }
    }

    #[test]
    fn preserve_ambiguous_or_literal_text() {
        for source in [
            "What I did worked.",
            "She need not change it.",
            "I have found a solution.",
            "I had a meeting.",
            "I wish she were here.",
            "All they need is time.",
            "She said, \"he don't know.\"",
            "He said 'she don't know'.",
            "It don't work in `code`.",
            "They has foo@example.com.",
            "She don't want यह.",
            "Did he send it?",
            "I did. He went.",
            "If she have time, let me know.",
            "We need it. She does too.",
        ] {
            let mut text = source.to_owned();
            assert_eq!(correct(&mut text), 0, "{source}");
            assert_eq!(text, source);
        }
    }
}
