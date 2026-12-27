// Only the new fixed settings panel may differ when an enabled option
// causes no change to the prior scan result. Retain byte equality for all
// other HTML and verify the exact added configuration row.
const START: &str = r#"<section class="panel policy-settings""#;
const END: &str = "</section>\n";

fn split_panel(html: &str) -> (String, Option<&str>) {
    assert!(html.matches(START).count() <= 1);
    if let Some(start) = html.find(START) {
        let end = start + html[start..].find(END).unwrap() + END.len();
        (
            format!("{}{}", &html[..start], &html[end..]),
            Some(&html[start..end]),
        )
    } else {
        (html.to_owned(), None)
    }
}

fn row(option: &str, value: &str) -> String {
    format!(
        r#"<tr><th scope="row"><code>{option}</code></th><td class="metadata-value"><code>{value}</code></td></tr>"#
    ) + "\n"
}

pub fn assert_only_setting_added(prior: &str, chosen: &str, option: &str, value: &str) {
    let (prior_rest, prior_panel) = split_panel(prior);
    let (chosen_rest, chosen_panel) = split_panel(chosen);
    assert_eq!(prior_rest, chosen_rest, "{option} changed existing HTML");
    let chosen_panel = chosen_panel.expect("a non-default option must have a settings panel");
    assert!(chosen_panel.contains("Configured scan settings"));
    let added = row(option, value);
    assert_eq!(chosen_panel.matches(&added).count(), 1, "{chosen_panel}");
    if let Some(prior_panel) = prior_panel {
        // Other configured values and the full panel shell/description
        // must still be byte-identical when one optional row is added.
        assert_eq!(chosen_panel.replacen(&added, "", 1), prior_panel);
    } else {
        // A first override exposes the four always-on effective values,
        // followed by exactly the newly selected option.
        let body = chosen_panel
            .split_once("<tbody>")
            .unwrap()
            .1
            .split_once("</tbody>")
            .unwrap()
            .0;
        // The table header's writeln ends with exactly one line feed.
        let mut expected = String::from("\n");
        for (name, value) in [
            ("--max-entries", "20000"),
            ("--max-depth", "32"),
            ("--max-edge-pixels", "4096"),
            ("--max-file-bytes", "8388608"),
        ] {
            expected.push_str(&row(name, value));
        }
        expected.push_str(&added);
        assert_eq!(body, expected);
    }
}
