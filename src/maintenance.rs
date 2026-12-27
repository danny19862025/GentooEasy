#![allow(deprecated)]
use super::*;
use std::{cell::RefCell, rc::Rc};

fn download_summary(out: std::process::Output) -> Result<String, String> {
    let size = String::from_utf8_lossy(&out.stdout)
        .split_whitespace()
        .next()
        .map(str::to_owned)
        .ok_or("The size of the source downloads is not available.")?;
    Ok(format!(
        "Source downloads: {}{size} · cleaning keeps files for the versions in your package lists.",
        if out.status.success() {
            ""
        } else {
            "at least "
        }
    ))
}

fn unused_window(parent: &gtk::ApplicationWindow) {
    let window = gtk::Window::builder()
        .title("Unused packages")
        .transient_for(parent)
        .default_width(600)
        .default_height(500)
        .build();
    window.set_widget_name("unused-packages-window");
    crate::about::follow_theme(parent, &window);
    let body = gtk::Box::new(gtk::Orientation::Vertical, 12);
    system_tools::margins(&body);
    let note = label(
        "These packages came along with other software and nothing needs them any more. Update your system before cleaning. If you want to keep one, leave it unticked.",
        "subtitle",
    );
    note.set_wrap(true);
    body.append(&note);
    let scan = gtk::Button::with_label("Look again");
    scan.set_widget_name("scan-unused");
    body.append(&scan);
    let list = gtk::Box::new(gtk::Orientation::Vertical, 6);
    body.append(
        &gtk::ScrolledWindow::builder()
            .child(&list)
            .vexpand(true)
            .build(),
    );
    let status = label("Ready.", "subtitle");
    status.set_wrap(true);
    status.set_lines(3);
    status.set_ellipsize(gtk::pango::EllipsizeMode::End);
    body.append(&status);
    let remove = gtk::Button::with_label("Remove selected…");
    remove.set_widget_name("remove-selected-unused");
    remove.set_sensitive(false);
    body.append(&remove);
    let selections: Rc<RefCell<Vec<(String, gtk::CheckButton)>>> = Rc::new(RefCell::new(vec![]));
    let selections_scan = selections.clone();
    let status_scan = status.clone();
    let remove_scan = remove.clone();
    scan.connect_clicked(move |button| {
        button.set_sensitive(false);
        remove_scan.set_sensitive(false);
        selections_scan.borrow_mut().clear();
        while let Some(child) = list.first_child() {
            list.remove(&child);
        }
        status_scan.set_text("Asking Portage what is unused. This can take a minute…");
        let weak = button.downgrade();
        let list = list.clone();
        let status_done = status_scan.clone();
        let selections = selections_scan.clone();
        let remove = remove_scan.clone();
        system_tools::task_with_finish(
            &status_scan,
            || {
                let answer =
                    crate::management::portage(serde_json::json!({"action":"portage-unused"}))?;
                Ok(answer
                    .as_array()
                    .into_iter()
                    .flatten()
                    .filter_map(|name| name.as_str().map(str::to_owned))
                    .collect::<Vec<_>>())
            },
            move |packages| {
                status_done.set_text(&format!(
                    "{} unused packages found. Nothing has been removed.",
                    packages.len()
                ));
                for name in packages {
                    let select = gtk::CheckButton::with_label(name.trim_start_matches('='));
                    let selections_changed = selections.clone();
                    let remove = remove.clone();
                    select.connect_toggled(move |_| {
                        remove.set_sensitive(
                            selections_changed
                                .borrow()
                                .iter()
                                .any(|(_, select)| select.is_active()),
                        );
                    });
                    list.append(&select);
                    selections.borrow_mut().push((name, select));
                }
            },
            move || {
                if let Some(button) = weak.upgrade() {
                    button.set_sensitive(true);
                }
            },
        );
    });
    let weak = parent.downgrade();
    remove.connect_clicked(move |_| {
        let Some(parent) = weak.upgrade() else { return; };
        let packages: Vec<_> = selections.borrow().iter().filter(|(_, check)| check.is_active()).map(|(name, _)| name.clone()).collect();
        if packages.is_empty() { return; }
        let alert = gtk::AlertDialog::builder().message("Remove the selected packages?")
            .detail(format!("{}\n\nPortage checks again that nothing needs them, then asks for confirmation in your terminal.", packages.join("\n")))
            .buttons(["Cancel", "Review in terminal"]).cancel_button(0).default_button(0).build();
        let status = status.clone();
        alert.choose(Some(&parent), gtk::gio::Cancellable::NONE, move |choice| {
            if choice != Ok(1) { return; }
            match crate::management::launch(serde_json::json!({"action":"portage-clean", "packages":packages})) {
                Ok(()) => status.set_text("Review the removal in the terminal, then look again."),
                Err(e) => status.set_text(&e),
            }
        });
    });
    window.set_child(Some(&body));
    window.present();
    scan.emit_clicked();
}

pub fn add_controls(page: &gtk::Box, parent: &gtk::ApplicationWindow) {
    let actions = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    let unused = gtk::Button::with_label("Find unused packages");
    unused.set_widget_name("find-unused-packages");
    actions.append(&unused);
    let weak = parent.downgrade();
    unused.connect_clicked(move |_| {
        if let Some(parent) = weak.upgrade() {
            unused_window(&parent);
        }
    });
    let clean = gtk::Button::with_label("Clean old downloads…");
    clean.set_widget_name("clean-downloads");
    actions.append(&clean);
    let refresh = gtk::Button::from_icon_name("view-refresh-symbolic");
    refresh.set_tooltip_text(Some("Refresh the download size"));
    actions.append(&refresh);
    page.append(&actions);
    let status = label("Source downloads: checking…", "subtitle");
    status.set_wrap(true);
    status.set_lines(3);
    status.set_ellipsize(gtk::pango::EllipsizeMode::End);
    status.set_widget_name("download-size");
    page.append(&status);
    let status_scan = status.clone();
    refresh.connect_clicked(move |button| {
        button.set_sensitive(false);
        let done = status_scan.clone();
        let weak = button.downgrade();
        system_tools::task_with_finish(
            &status_scan,
            || {
                download_summary(
                    Command::new("du")
                        .args(["-sh", "/var/cache/distfiles"])
                        .env("LC_ALL", "C")
                        .output()
                        .map_err(|_| {
                            "Could not check the size of the source downloads.".to_owned()
                        })?,
                )
            },
            move |size| {
                done.set_text(&size);
            },
            move || {
                if let Some(button) = weak.upgrade() {
                    button.set_sensitive(true);
                }
            },
        );
    });
    let weak = parent.downgrade();
    clean.connect_clicked(move |_| {
        let Some(parent) = weak.upgrade() else { return; };
        if !available("eclean") {
            status.set_text("Cleaning needs app-portage/gentoolkit. Click Setup Gentoo Easy to install it."); return;
        }
        let alert = gtk::AlertDialog::builder().message("Clean old source downloads?")
            .detail("Removes source files that no package in your lists uses any more. Installed software stays installed. The terminal lists the files and asks before deleting them.")
            .buttons(["Cancel", "Review in terminal"]).cancel_button(0).default_button(0).build();
        let status = status.clone();
        alert.choose(Some(&parent), gtk::gio::Cancellable::NONE, move |choice| {
            if choice != Ok(1) { return; }
            match crate::management::launch(serde_json::json!({"action":"portage-clean-downloads"})) {
                Ok(()) => status.set_text("Cleanup opened in the terminal. Refresh the size after it finishes."),
                Err(e) => status.set_text(&e),
            }
        });
    });
    refresh.emit_clicked();
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::process::ExitStatusExt;
    #[test]
    fn download_permission_errors_have_a_compact_lower_bound_summary() {
        let out = std::process::Output {
            status: std::process::ExitStatus::from_raw(256),
            stdout: b"2.5G\t/var/cache/distfiles\n".to_vec(),
            stderr: "du: Permission denied\n".repeat(100).into_bytes(),
        };
        let summary = download_summary(out).unwrap();
        assert!(summary.contains("at least 2.5G"));
        assert!(summary.len() < 200);
    }
}
