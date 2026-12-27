//! Portage windows: search results, install previews and optional features.
//! Every answer comes from `scripts/portage_easy.py`; changes run in the terminal.
use super::*;
use serde_json::{Value, json};
use std::{cell::RefCell, collections::BTreeMap, rc::Rc};

fn text(value: &Value) -> &str {
    value.as_str().unwrap_or_default()
}
fn list(value: &Value) -> &[Value] {
    value.as_array().map_or(&[], Vec::as_slice)
}

/// A short note telling people what installing will involve.
fn state(row: &Value) -> String {
    let made = if row["binary"] == true {
        "Ready-made"
    } else if row["prebuilt"] == true {
        "Prebuilt app"
    } else {
        "Built on this computer"
    };
    let version = text(&row["version"]);
    match text(&row["blocked"]) {
        "" => format!("{version} • {made}"),
        blocked => format!("{version} • {made} • {}", capitalise(blocked)),
    }
}
fn capitalise(text: &str) -> String {
    let mut letters = text.chars();
    letters.next().map_or(String::new(), |first| {
        first.to_uppercase().chain(letters).collect()
    })
}

fn package(row: &Value) -> Package {
    let repo = text(&row["repo"]);
    Package {
        name: text(&row["name"]).into(),
        version: text(&row["version"]).into(),
        description: text(&row["description"]).into(),
        source: if repo == "gentoo" {
            "Gentoo"
        } else {
            "Overlay"
        }
        .into(),
        remote: repo.into(),
        installed: row["installed"] == true,
        state: state(row),
    }
}

pub fn search(terms: &[String], source: &str) -> Result<Vec<Package>, String> {
    let scope = if source == "Gentoo" {
        "gentoo"
    } else {
        "overlays"
    };
    let answer =
        management::portage(json!({"action":"portage-search", "terms":terms, "scope":scope}))?;
    Ok(list(&answer["packages"]).iter().map(package).collect())
}

fn parent() -> Option<gtk::ApplicationWindow> {
    gtk::gio::Application::default()
        .and_downcast::<gtk::Application>()
        .and_then(|app| app.active_window())
        .and_then(|window| {
            window
                .clone()
                .downcast::<gtk::ApplicationWindow>()
                .ok()
                .or_else(|| window.transient_for().and_downcast())
        })
}

fn window(title: &str, name: &str) -> (gtk::Window, gtk::Box) {
    let window = gtk::Window::builder()
        .title(title)
        .default_width(720)
        .default_height(640)
        .build();
    window.set_widget_name(name);
    if let Some(parent) = parent() {
        window.set_transient_for(Some(&parent));
        about::follow_theme(&parent, &window);
    }
    let body = gtk::Box::new(gtk::Orientation::Vertical, 12);
    system_tools::margins(&body);
    window.set_child(Some(&body));
    let keys = gtk::EventControllerKey::new();
    let weak = window.downgrade();
    keys.connect_key_pressed(move |_, key, _, _| {
        if key == gtk::gdk::Key::Escape {
            if let Some(window) = weak.upgrade() {
                window.close();
            }
            return glib::Propagation::Stop;
        }
        glib::Propagation::Proceed
    });
    window.add_controller(keys);
    (window, body)
}

fn wrapped(text: &str, class: &str) -> gtk::Label {
    let label = label(text, class);
    label.set_wrap(true);
    label.set_wrap_mode(gtk::pango::WrapMode::WordChar);
    label
}

fn summary(plan: &Value) -> String {
    let packages = list(&plan["packages"]);
    if packages.is_empty() {
        return "Nothing needs to be downloaded or built.".into();
    }
    let ready = packages.iter().filter(|p| p["binary"] == true).count();
    let built = packages.len() - ready;
    let mut parts = vec![format!(
        "{} package{}",
        packages.len(),
        if packages.len() == 1 { "" } else { "s" }
    )];
    if ready > 0 {
        parts.push(format!("{ready} ready-made"));
    }
    if built > 0 {
        parts.push(format!("{built} built on this computer"));
    }
    parts.push(format!("{} to download", text(&plan["download"])));
    parts.join(" • ")
}

/// Fill `area` with everything Portage would change.
pub(crate) fn show_plan(area: &gtk::Box, plan: &Value) {
    while let Some(child) = area.first_child() {
        area.remove(&child);
    }
    area.append(&wrapped(&summary(plan), "name"));
    for problem in list(&plan["problems"]) {
        area.append(&wrapped(&format!("⚠ {}", text(problem)), "name"));
    }
    if !list(&plan["problems"]).is_empty() {
        let details = gtk::Expander::new(Some("Show Portage’s own message"));
        let message = wrapped(text(&plan["output"]), "subtitle");
        message.set_selectable(true);
        details.set_child(Some(&message));
        area.append(&details);
    }
    let explanation = text(&plan["explanation"]);
    if !explanation.is_empty() {
        let card = gtk::Box::new(gtk::Orientation::Vertical, 8);
        card.add_css_class("card");
        card.set_widget_name("portage-settings");
        card.append(&label("Settings that need your OK", "name"));
        card.append(&wrapped(explanation, "subtitle"));
        card.append(&wrapped(
            "The terminal asks before saving them, and backs up /etc/portage first.",
            "subtitle",
        ));
        area.append(&card);
    }
    let rows = gtk::ListBox::new();
    rows.set_selection_mode(gtk::SelectionMode::None);
    rows.add_css_class("boxed-list");
    for package in list(&plan["packages"]).iter().take(400) {
        let row = adw::ActionRow::builder()
            .title(text(&package["name"]))
            .use_markup(false)
            .subtitle(if package["binary"] == true {
                "Ready-made"
            } else {
                "Built on this computer"
            })
            .build();
        row.add_css_class("search-result");
        row.add_suffix(&gtk::Label::new(Some(text(&package["action"]))));
        rows.append(&row);
    }
    if rows.first_child().is_some() {
        area.append(&rows);
    }
}

/// Preview an installation, then hand it to the terminal.
pub fn install_window(packages: Vec<Package>) {
    let (portage, others): (Vec<_>, Vec<_>) = packages
        .into_iter()
        .partition(|p| matches!(p.source.as_str(), "Gentoo" | "Overlay"));
    let names: Vec<String> = portage
        .iter()
        .map(|p| format!("{}::{}", p.name, p.remote))
        .collect();
    let apps: Vec<Value> = others
        .iter()
        .filter(|p| p.source == "Flatpak")
        .map(|p| json!({"id":p.name, "remote":p.remote}))
        .collect();
    let request = json!({"action":"portage-install", "packages":names, "flatpaks":apps});
    if names.is_empty() {
        if let Err(error) = management::launch(request) {
            show_error(&error);
        }
        return;
    }
    let title = if names.len() == 1 {
        format!("Install {}", portage[0].name)
    } else {
        format!("Install {} packages", names.len())
    };
    let (window, body) = window(&title, "install-preview");
    body.append(&wrapped(&title, "heading"));
    if !apps.is_empty() {
        body.append(&wrapped(
            &format!(
                "After the Gentoo packages, Flatpak installs: {}",
                others
                    .iter()
                    .filter(|p| p.source == "Flatpak")
                    .map(|p| p.name.as_str())
                    .collect::<Vec<_>>()
                    .join(", ")
            ),
            "subtitle",
        ));
    }
    let area = gtk::Box::new(gtk::Orientation::Vertical, 12);
    body.append(
        &gtk::ScrolledWindow::builder()
            .child(&area)
            .vexpand(true)
            .hscrollbar_policy(gtk::PolicyType::Never)
            .build(),
    );
    let progress = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    let spinner = gtk::Spinner::new();
    spinner.start();
    progress.append(&spinner);
    let status = wrapped(
        "Working out what will change. Nothing is installed yet…",
        "subtitle",
    );
    status.set_hexpand(true);
    progress.append(&status);
    body.append(&progress);
    let buttons = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    buttons.set_halign(gtk::Align::End);
    let cancel = gtk::Button::with_label("Cancel");
    let weak = window.downgrade();
    cancel.connect_clicked(move |_| {
        if let Some(window) = weak.upgrade() {
            window.close();
        }
    });
    let go = gtk::Button::with_label("Continue in terminal");
    go.set_widget_name("install-continue");
    go.add_css_class("suggested-action");
    go.set_sensitive(false);
    buttons.append(&cancel);
    buttons.append(&go);
    body.append(&buttons);
    let weak = window.downgrade();
    let failed = status.clone();
    go.connect_clicked(move |_| match management::launch(request.clone()) {
        Ok(()) => {
            ux::toast("Installation opened in the terminal");
            if let Some(window) = weak.upgrade() {
                window.close();
            }
        }
        Err(error) => failed.set_text(&error),
    });
    let done = status.clone();
    system_tools::task_with_finish(
        &status,
        move || {
            management::portage(
                json!({"action":"portage-preview", "kind":"install", "packages":names}),
            )
        },
        move |plan| {
            show_plan(&area, &plan);
            let blocked = !list(&plan["problems"]).is_empty();
            go.set_sensitive(!blocked);
            done.set_text(if blocked {
                "Portage cannot install this right now. Nothing was changed."
            } else {
                "This is a preview. Portage asks once more in the terminal before it starts."
            });
        },
        move || {
            spinner.stop();
            spinner.set_visible(false);
        },
    );
    window.present();
}

type Choices = Rc<RefCell<BTreeMap<String, &'static str>>>;

fn flag_row(flag: &Value, choices: &Choices, save: &gtk::Button) -> adw::ActionRow {
    let name = text(&flag["flag"]).to_owned();
    let enabled = flag["enabled"] == true;
    let locked = text(&flag["locked"]);
    let chosen = !text(&flag["choice"]).is_empty();
    let mut note = text(&flag["description"]).to_owned();
    if !locked.is_empty() {
        note.push_str(&format!("\nAlways {locked} on this system"));
    } else if chosen {
        note.push_str("\nYour choice");
    }
    let row = adw::ActionRow::builder()
        .title(&name)
        .use_markup(false)
        .subtitle(&note)
        .build();
    row.add_css_class("search-result");
    row.set_subtitle_lines(4);
    row.set_widget_name(&format!("{name} {note}").to_lowercase());
    let switch = gtk::Switch::builder()
        .active(enabled)
        .sensitive(locked.is_empty())
        .valign(gtk::Align::Center)
        .build();
    switch.update_property(&[gtk::accessible::Property::Label(&name)]);
    if chosen {
        let reset = gtk::ToggleButton::with_label("Use default");
        reset.set_valign(gtk::Align::Center);
        reset.set_tooltip_text(Some("Forget your choice and follow the system setting"));
        let (choices, save, key) = (choices.clone(), save.clone(), name.clone());
        let switch = switch.clone();
        reset.connect_toggled(move |reset| {
            switch.set_sensitive(!reset.is_active());
            let mut choices = choices.borrow_mut();
            choices.remove(&key);
            if reset.is_active() {
                choices.insert(key.clone(), "default");
            } else if switch.is_active() != enabled {
                choices.insert(key.clone(), if switch.is_active() { "on" } else { "off" });
            }
            save.set_sensitive(!choices.is_empty());
        });
        row.add_suffix(&reset);
    }
    let (choices, save) = (choices.clone(), save.clone());
    switch.connect_active_notify(move |switch| {
        let mut choices = choices.borrow_mut();
        if switch.is_active() == enabled {
            choices.remove(&name);
        } else {
            choices.insert(name.clone(), if switch.is_active() { "on" } else { "off" });
        }
        save.set_sensitive(!choices.is_empty());
    });
    row.add_suffix(&switch);
    row
}

/// Optional features (USE flags) of one package, with descriptions and switches.
pub fn flags_window(name: &str) {
    let short = name.split("::").next().unwrap_or(name).to_owned();
    let (window, body) = window(&format!("Features of {short}"), "package-features");
    body.append(&wrapped(&short, "heading"));
    body.append(&wrapped(
        "Gentoo calls these USE flags. They add or leave out parts of a program. If you are unsure, keep the current settings.",
        "subtitle",
    ));
    let search = gtk::SearchEntry::new();
    search.set_placeholder_text(Some("Filter features"));
    body.append(&search);
    let area = gtk::Box::new(gtk::Orientation::Vertical, 12);
    body.append(
        &gtk::ScrolledWindow::builder()
            .child(&area)
            .vexpand(true)
            .hscrollbar_policy(gtk::PolicyType::Never)
            .build(),
    );
    let status = wrapped("Reading the package’s features…", "subtitle");
    body.append(&status);
    let save = gtk::Button::with_label("Save choices in terminal…");
    save.set_widget_name("save-features");
    save.add_css_class("suggested-action");
    save.set_halign(gtk::Align::End);
    save.set_sensitive(false);
    body.append(&save);
    let choices: Choices = Rc::default();
    let (picked, target, done) = (choices.clone(), short.clone(), status.clone());
    let weak = window.downgrade();
    save.connect_clicked(move |_| {
        let request =
            json!({"action":"portage-set-flags", "package":target, "flags":*picked.borrow()});
        match management::launch(request) {
            Ok(()) => {
                ux::toast("Review your choices in the terminal");
                if let Some(window) = weak.upgrade() {
                    window.close();
                }
            }
            Err(error) => done.set_text(&error),
        }
    });
    let request = json!({"action":"portage-flags", "package":name});
    let done = status.clone();
    system_tools::task(
        &status,
        move || management::portage(request),
        move |answer| {
            let common = gtk::ListBox::new();
            let special = gtk::ListBox::new();
            for rows in [&common, &special] {
                rows.set_selection_mode(gtk::SelectionMode::None);
                rows.add_css_class("boxed-list");
                let rows = rows.clone();
                search.connect_search_changed(move |entry| {
                    let wanted = entry.text().to_lowercase();
                    rows.set_filter_func(move |row| row.widget_name().contains(&wanted));
                });
            }
            let flags = list(&answer["flags"]);
            for flag in flags {
                let row = flag_row(flag, &choices, &save);
                if text(&flag["group"]).is_empty() {
                    common.append(&row);
                } else {
                    special.append(&row);
                }
            }
            if common.first_child().is_some() {
                area.append(&common);
            }
            if special.first_child().is_some() {
                let more = gtk::Expander::new(Some(
                    "Advanced: languages, Python versions, processor and graphics options",
                ));
                more.set_child(Some(&special));
                let group = more.clone();
                search.connect_search_changed(move |entry| {
                    group.set_expanded(!entry.text().is_empty());
                });
                area.append(&more);
            }
            done.set_text(&if flags.is_empty() {
                "This package has no optional features.".into()
            } else {
                format!(
                    "Version {} • {} features",
                    text(&answer["version"]),
                    flags.len()
                )
            });
        },
    );
    window.present();
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn results_say_what_installing_involves() {
        let row = json!({"name":"app-misc/cliphist", "repo":"guru", "version":"0.7.0", "description":"Clipboard history",
            "installed":false, "binary":false, "prebuilt":false, "blocked":"testing version"});
        let found = package(&row);
        assert_eq!(found.source, "Overlay");
        assert_eq!(found.remote, "guru");
        assert_eq!(
            found.state,
            "0.7.0 • Built on this computer • Testing version"
        );
        let mut ready = row.clone();
        ready["binary"] = json!(true);
        ready["repo"] = json!("gentoo");
        ready["blocked"] = json!("");
        assert_eq!(package(&ready).state, "0.7.0 • Ready-made");
        assert_eq!(package(&ready).source, "Gentoo");
    }
    #[test]
    fn preview_summary_counts_builds() {
        let plan = json!({"packages":[{"binary":true},{"binary":false},{"binary":false}], "download":"1715 KiB"});
        assert_eq!(
            summary(&plan),
            "3 packages • 1 ready-made • 2 built on this computer • 1715 KiB to download"
        );
        assert!(summary(&json!({"packages":[]})).starts_with("Nothing"));
    }
    fn descendants(widget: &impl IsA<gtk::Widget>) -> Vec<gtk::Widget> {
        let mut all = vec![widget.as_ref().clone()];
        let mut child = widget.as_ref().first_child();
        while let Some(next) = child {
            all.extend(descendants(&next));
            child = next.next_sibling();
        }
        all
    }
    fn settle(done: impl Fn() -> bool) {
        let end = std::time::Instant::now() + Duration::from_secs(8);
        while !done() {
            assert!(
                std::time::Instant::now() < end,
                "Window did not finish loading"
            );
            glib::MainContext::default().iteration(false);
            std::thread::sleep(Duration::from_millis(5));
        }
    }
    fn shown(name: &str) -> gtk::Window {
        gtk::Window::list_toplevels()
            .into_iter()
            .find(|w| w.widget_name() == name)
            .unwrap()
            .downcast()
            .unwrap()
    }
    #[test]
    #[ignore = "requires a graphical session and made-up Portage answers"]
    fn preview_and_feature_windows() {
        adw::init().unwrap();
        install_window(vec![package(
            &json!({"name":"gui-terms/ghostty", "repo":"gentoo"}),
        )]);
        let preview = shown("install-preview");
        let go = descendants(&preview)
            .into_iter()
            .find(|w| w.widget_name() == "install-continue")
            .unwrap();
        assert!(!go.is_sensitive(), "Wait for the preview first");
        settle(|| go.is_sensitive());
        assert!(
            descendants(&preview)
                .iter()
                .filter_map(|w| w.downcast_ref::<gtk::Label>())
                .any(|l| l.text().contains("1 ready-made • 1 built on this computer"))
        );
        preview.close();

        flags_window("gui-terms/ghostty::gentoo");
        let features = shown("package-features");
        settle(|| descendants(&features).iter().any(|w| w.is::<gtk::Switch>()));
        let save = descendants(&features)
            .into_iter()
            .find(|w| w.widget_name() == "save-features")
            .unwrap();
        let switch = descendants(&features)
            .into_iter()
            .find_map(|w| w.downcast::<gtk::Switch>().ok())
            .unwrap();
        assert!(!save.is_sensitive());
        switch.set_active(false);
        assert!(save.is_sensitive());
        switch.set_active(true);
        assert!(!save.is_sensitive(), "Back to the original choice");
        let reset = descendants(&features)
            .into_iter()
            .find_map(|w| w.downcast::<gtk::ToggleButton>().ok())
            .unwrap();
        reset.set_active(true);
        assert!(save.is_sensitive());
        features.close();
    }
}
