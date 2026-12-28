//! Which apps use which cleanup style: the well-known apps Bolo matches by
//! itself, plus the ones the user picked a style for.

use serde::Serialize;

use crate::{
    AccessibilityContext, CleanupProfile, PromptBinding, cleanup_profile, prompt_binding_profile,
};

/// Every style, in the order the menu and the window list them.
pub(crate) const STYLES: [(CleanupProfile, &str); 4] = [
    (CleanupProfile::Default, "Default"),
    (CleanupProfile::Email, "Email"),
    (CleanupProfile::Chat, "Chat"),
    (CleanupProfile::Notes, "Notes"),
];

/// Well-known apps the built-in name match covers, as (bundle id, name). The
/// match itself is by name, so this list only says what to show.
const KNOWN_APPS: [(&str, &str); 13] = [
    ("com.apple.mail", "Mail"),
    ("com.microsoft.Outlook", "Microsoft Outlook"),
    ("com.readdle.SparkDesktop", "Spark"),
    ("com.tinyspeck.slackmacgap", "Slack"),
    ("com.hnc.Discord", "Discord"),
    ("com.apple.MobileSMS", "Messages"),
    ("ru.keepcoder.Telegram", "Telegram"),
    ("net.whatsapp.WhatsApp", "WhatsApp"),
    ("com.apple.Notes", "Notes"),
    ("notion.id", "Notion"),
    ("com.microsoft.Word", "Microsoft Word"),
    ("md.obsidian", "Obsidian"),
    ("com.electron.logseq", "Logseq"),
];

/// One app listed under a style.
#[derive(Clone, Debug, Eq, PartialEq, Serialize)]
pub(crate) struct StyleApp {
    /// Empty for an old pick that was saved with only an app name.
    pub(crate) id: String,
    pub(crate) name: String,
    /// True for an app Bolo matches by itself; absent for the user's own.
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub(crate) builtin: bool,
}

pub(crate) const fn style_label(profile: CleanupProfile) -> &'static str {
    match profile {
        CleanupProfile::Default => "Default",
        CleanupProfile::Email => "Email",
        CleanupProfile::Chat => "Chat",
        CleanupProfile::Notes => "Notes",
    }
}

/// The apps that use `profile`: the user's own picks first, then the known
/// apps the user has not picked another style for.
pub(crate) fn apps_for(profile: CleanupProfile, bindings: &[PromptBinding]) -> Vec<StyleApp> {
    let picked = bindings
        .iter()
        .filter(|binding| binding.profile == profile)
        .map(|binding| StyleApp {
            id: binding.bundle_id.trim().to_owned(),
            name: readable_name(binding),
            builtin: false,
        });
    let known = KNOWN_APPS
        .iter()
        .filter(|(id, name)| {
            let context = app_context(id, name);
            prompt_binding_profile(&context, bindings).is_none()
                && cleanup_profile(Some(&context), &[]) == profile
        })
        .map(|&(id, name)| StyleApp {
            id: id.to_owned(),
            name: name.to_owned(),
            builtin: true,
        });
    picked.chain(known).collect()
}

fn readable_name(binding: &PromptBinding) -> String {
    let saved = binding.app_name.trim();
    if !saved.is_empty() {
        return saved.to_owned();
    }
    let id = binding.bundle_id.trim();
    KNOWN_APPS
        .iter()
        .find(|(known, _)| known.eq_ignore_ascii_case(id))
        .map_or(id, |&(_, name)| name)
        .to_owned()
}

/// A context that names an app and nothing else.
pub(crate) fn app_context(bundle_id: &str, name: &str) -> AccessibilityContext {
    AccessibilityContext {
        app_name: name.to_owned(),
        bundle_id: bundle_id.to_owned(),
        ..AccessibilityContext::default()
    }
}

/// Take away the user's pick for an app, including an old pick that names it
/// only by app name. `bundle_id` is empty to take away just that one. Returns
/// whether there was one.
pub(crate) fn remove_binding(
    bindings: &mut Vec<PromptBinding>,
    bundle_id: &str,
    app_name: &str,
) -> bool {
    let before = bindings.len();
    let mut names = vec![app_name.trim().to_owned()];
    bindings.retain(|binding| {
        let matches =
            !bundle_id.is_empty() && binding.bundle_id.trim().eq_ignore_ascii_case(bundle_id);
        if matches {
            names.push(binding.app_name.trim().to_owned());
        }
        !matches
    });
    names.retain(|name| !name.is_empty());
    bindings.retain(|binding| {
        !(binding.bundle_id.trim().is_empty()
            && names
                .iter()
                .any(|name| name.eq_ignore_ascii_case(binding.app_name.trim())))
    });
    bindings.len() < before
}

/// Whether `value` has the shape of a bundle id: letters, digits, dots,
/// hyphens and underscores, with a part on each side of a dot.
pub(crate) fn is_bundle_id(value: &str) -> bool {
    value.len() <= 155
        && value.contains('.')
        && value.split('.').all(|part| {
            !part.is_empty()
                && part
                    .bytes()
                    .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_'))
        })
}

#[cfg(test)]
mod tests {
    use super::{KNOWN_APPS, STYLES, app_context, apps_for, is_bundle_id, remove_binding};
    use crate::{
        CleanupProfile, PromptBinding, cleanup_profile, cleanup_profile_label,
        parse_cleanup_profile,
    };

    fn binding(bundle_id: &str, app_name: &str, profile: CleanupProfile) -> PromptBinding {
        PromptBinding {
            bundle_id: bundle_id.to_owned(),
            app_name: app_name.to_owned(),
            profile,
        }
    }

    #[test]
    fn every_known_app_is_one_bolo_matches_by_itself() {
        for (id, name) in KNOWN_APPS {
            assert!(is_bundle_id(id), "{id}");
            assert_ne!(
                cleanup_profile(Some(&app_context(id, name)), &[]),
                CleanupProfile::Default,
                "{name} is listed but not matched"
            );
        }
        let listed: usize = STYLES
            .iter()
            .map(|&(profile, _)| apps_for(profile, &[]).len())
            .sum();
        assert_eq!(listed, KNOWN_APPS.len());
        // The style names the menu sends read back as the same style.
        for (profile, _) in STYLES {
            assert_eq!(
                parse_cleanup_profile(cleanup_profile_label(profile)),
                Some(profile)
            );
        }
    }

    #[test]
    fn a_pick_moves_an_app_to_its_new_style() {
        let bindings = [
            binding("com.apple.mail", "", CleanupProfile::Chat),
            binding("com.example.desk", "Desk", CleanupProfile::Chat),
            // An old pick that names only the app still applies, so it shows.
            binding("", "Old App", CleanupProfile::Chat),
        ];
        let chat = apps_for(CleanupProfile::Chat, &bindings);
        assert_eq!(
            (chat[0].name.as_str(), chat[0].builtin),
            ("Mail", false),
            "a pick without a name gets the known one"
        );
        assert_eq!(chat[1].name, "Desk");
        assert_eq!(
            (chat[2].id.as_str(), chat[2].name.as_str()),
            ("", "Old App")
        );
        assert!(chat[3..].iter().all(|app| app.builtin));
        assert!(
            apps_for(CleanupProfile::Email, &bindings)
                .iter()
                .all(|app| app.id != "com.apple.mail")
        );
    }

    #[test]
    fn taking_a_pick_away_also_clears_an_old_one_by_name() {
        let mut bindings = vec![
            binding("com.apple.mail", "Mail", CleanupProfile::Chat),
            binding("", "mail", CleanupProfile::Notes),
            binding("com.example.desk", "Desk", CleanupProfile::Chat),
        ];
        assert!(remove_binding(&mut bindings, "com.apple.Mail", ""));
        assert_eq!(bindings.len(), 1);
        assert_eq!(bindings[0].app_name, "Desk");
        assert!(!remove_binding(&mut bindings, "com.apple.mail", ""));
    }

    #[test]
    fn an_old_pick_by_name_can_be_taken_away_alone() {
        let mut bindings = vec![
            binding("", "Old App", CleanupProfile::Chat),
            binding("", "Other App", CleanupProfile::Chat),
            binding("com.example.desk", "Desk", CleanupProfile::Chat),
        ];
        assert!(remove_binding(&mut bindings, "", "Old App"));
        let left: Vec<&str> = bindings.iter().map(|one| one.app_name.as_str()).collect();
        assert_eq!(left, ["Other App", "Desk"]);
    }

    #[test]
    fn bundle_ids_have_a_dotted_shape() {
        for good in ["com.apple.mail", "notion.id", "org.x-y.z_1"] {
            assert!(is_bundle_id(good), "{good}");
        }
        for bad in [
            "",
            "mail",
            "com..mail",
            ".com.mail",
            "com.mail.",
            "com.a b",
            "com/x.y",
        ] {
            assert!(!is_bundle_id(bad), "{bad}");
        }
        assert!(!is_bundle_id(&format!("com.{}", "a".repeat(200))));
    }
}
