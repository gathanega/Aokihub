//! Helpers shared by persisted state and the live session log.

/// Redact credentials before a message reaches the application log or the UI
/// console. Account state may persist credentials locally, but logs must never
/// contain passwords or provider session tokens.
pub fn redact_log_line(line: &str) -> String {
    line.lines()
        .map(|part| {
            let Some((key, _value)) = part.split_once('|') else {
                return part.to_string();
            };
            let key_lower = key.trim().to_ascii_lowercase();
            if matches!(
                key_lower.as_str(),
                "ltoken" | "tankidpass" | "password" | "token" | "provider_token"
            ) || key_lower.ends_with("_password")
                || key_lower.ends_with("_token")
            {
                format!("{}|[redacted]", key.trim())
            } else {
                part.to_string()
            }
        })
        .collect::<Vec<_>>()
        .join("\n")
}

#[cfg(test)]
mod tests {
    use super::redact_log_line;

    #[test]
    fn redacts_login_secrets_without_touching_safe_fields() {
        let input = "protocol|227\nltoken|SECRET\ntankIDPass|PASSWORD\nserver|127.0.0.1\n";
        let output = redact_log_line(input);
        assert!(!output.contains("SECRET"));
        assert!(!output.contains("PASSWORD"));
        assert!(output.contains("ltoken|[redacted]"));
        assert!(output.contains("tankIDPass|[redacted]"));
        assert!(output.contains("server|127.0.0.1"));
    }
}
