//! Stop/notify only promotes the last sentence outside fenced code.
fn strip_marker(line: &str) -> &str {
    let text = line.trim_start();
    let rest = text.trim_start_matches(['-', '*', '+', '>', '#']);
    let rest = if text.len() != rest.len() {
        rest
    } else {
        let digits = text.trim_start_matches(|c: char| c.is_ascii_digit());
        if digits.len() == text.len() {
            return line;
        }
        let Some(tail) = digits.strip_prefix(['.', ')']) else {
            return line;
        };
        tail
    };
    if rest.starts_with(char::is_whitespace) {
        rest.trim_start()
    } else {
        line
    }
}

pub fn closing(text: &str) -> Option<String> {
    let bytes = &text.as_bytes()[..text.len().min(20_000)];
    let text = String::from_utf8_lossy(bytes);
    let mut line = "";
    let mut fence = false;
    for l in text.split('\n') {
        if l.trim_start().starts_with("```") {
            fence = !fence;
            line = "";
        } else if !fence && !l.trim().is_empty() {
            line = l;
        }
    }
    let clean = strip_marker(line).replace(['*', '_', '`'], "");
    let line = clean.trim_end();
    if !line
        .trim_end_matches(['"', '\'', ')', '”', '’'])
        .ends_with('?')
    {
        return None;
    }
    // The shell's sed: after the last mark followed by a space, words up to a
    // question mark, then anything without a space ("Ready??", "Ready?”").
    let end = ['.', '!', '?', ':', ';'];
    let split = line
        .match_indices(end)
        .map(|(i, _)| &line[i + 1..])
        .rfind(|tail| tail.starts_with(char::is_whitespace));
    if let Some(tail) = split.map(str::trim_start) {
        let first = tail.find(end);
        if first
            .is_some_and(|i| tail[i..].starts_with('?') && !tail[i..].contains(char::is_whitespace))
        {
            return Some(tail.to_owned());
        }
    }
    Some(line.to_owned())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_last_sentence() {
        assert_eq!(closing("Prior.  Another?").as_deref(), Some("Another?"));
        assert_eq!(closing("1. **Try it?**”").as_deref(), Some("Try it?”"));
        assert_eq!(closing("Completed. Ready??").as_deref(), Some("Ready??"));
        assert_eq!(closing("A. Use b.rs?").as_deref(), Some("A. Use b.rs?"));
        assert_eq!(closing("Earlier?\n```\nQuestion?\n```"), None);
    }
}
