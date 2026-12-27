#![allow(deprecated)]
use super::*;
pub fn task<T: Send + 'static>(
    status: &gtk::Label,
    work: impl FnOnce() -> Result<T, String> + Send + 'static,
    done: impl Fn(T) + 'static,
) {
    task_with_finish(status, work, done, || {});
}
pub fn task_with_finish<T: Send + 'static>(
    status: &gtk::Label,
    work: impl FnOnce() -> Result<T, String> + Send + 'static,
    done: impl Fn(T) + 'static,
    finish: impl Fn() + 'static,
) {
    let (tx, rx) = mpsc::channel();
    thread::spawn(move || {
        let _ = tx.send(work());
    });
    let status = status.clone();
    glib::timeout_add_local(Duration::from_millis(100), move || {
        match rx.try_recv() {
            Ok(Ok(value)) => done(value),
            Ok(Err(e)) => status.set_text(&e),
            Err(mpsc::TryRecvError::Empty) => return glib::ControlFlow::Continue,
            Err(_) => status.set_text("Task stopped unexpectedly"),
        }
        finish();
        glib::ControlFlow::Break
    });
}
pub fn update_dialog(parent: &gtk::ApplicationWindow, status: &gtk::Label) {
    let dialog = gtk::Dialog::builder()
        .title("Review system update")
        .transient_for(parent)
        .modal(true)
        .default_width(550)
        .build();
    crate::about::follow_theme(parent, dialog.upcast_ref());
    dialog.set_widget_name("system-update-snapshot-dialog");
    let body = dialog.content_area();
    margins(&body);
    let summary = adw::PreferencesGroup::new();
    summary.set_title("Update summary");
    let totals = adw::ActionRow::builder()
        .title("Checking available updates…")
        .subtitle("No system changes have started")
        .build();
    totals.add_prefix(&crate::ux::icon("software-update-available-symbolic"));
    summary.add(&totals);
    let commands = "Refreshes the package lists, shows unread Gentoo news, previews the update, then asks before installing. Config files that need a decision are reviewed at the end. Flatpak is separate.";
    let command_row = adw::ActionRow::builder()
        .title("What happens")
        .subtitle(commands)
        .build();
    command_row.set_subtitle_lines(3);
    summary.add(&command_row);
    body.append(&summary);
    let (tx, rx) = mpsc::channel();
    thread::spawn(move || {
        let _ = tx.send(update_summary());
    });
    let start = dialog.add_button("Start update", gtk::ResponseType::Accept);
    start.set_sensitive(false);
    let totals_weak = totals.downgrade();
    glib::timeout_add_local(Duration::from_millis(100), move || {
        let Some(totals) = totals_weak.upgrade() else {
            return glib::ControlFlow::Break;
        };
        match rx.try_recv() {
            Ok(text) => {
                start.set_sensitive(true);
                totals.set_title(&text);
                totals.set_subtitle("Based on the package lists already on this computer. The update refreshes them, so numbers can change.");
                glib::ControlFlow::Break
            }
            Err(mpsc::TryRecvError::Empty) => glib::ControlFlow::Continue,
            Err(_) => {
                start.set_sensitive(true);
                totals.set_title("Update check unavailable; review the terminal transaction");
                glib::ControlFlow::Break
            }
        }
    });
    let note = label(
        "Create a snapshot before updating? The backend verifies provider configuration and refuses conflicts. Failure stops the update. Review Backup & Restore first. Snapshots exclude some filesystems and do not guarantee recovery.",
        "subtitle",
    );
    note.set_wrap(true);
    body.append(&note);
    let picker = gtk::ComboBoxText::new();
    picker.append(Some("none"), "Update without a snapshot");
    for (id, name) in [
        ("timeshift", "Create Timeshift snapshot first"),
        ("snapper", "Create Snapper root snapshot first"),
    ] {
        if available(id) {
            picker.append(Some(id), name);
        }
    }
    {
        picker.set_active_id(Some("none"));
        body.append(&label("Snapshot selection is optional and verified again before execution. Portage asks for approval in the terminal.", "subtitle"));
    }
    body.append(&picker);
    dialog.add_button("Cancel", gtk::ResponseType::Cancel);
    let status = status.clone();
    dialog.connect_response(move |dialog, response| { if response == gtk::ResponseType::Accept { let snapshot = picker.active_id().unwrap_or_else(|| "none".into()); match system_update(&snapshot) { Ok(()) => { status.set_text("Update terminal opened. Snapshot creation runs first if selected; review its result and the package prompts."); status.set_visible(true); }, Err(e) => status.set_text(&e) } } dialog.close(); });
    dialog.present();
}
fn update_count(program: &str, args: &[&str]) -> String {
    let result = Command::new("timeout")
        .args(["30", program])
        .args(args)
        .env("LC_ALL", "C")
        .output();
    match result {
        Ok(out) if out.status.success() => String::from_utf8_lossy(&out.stdout)
            .lines()
            .filter(|line| !line.trim().is_empty())
            .count()
            .to_string(),
        _ => "unknown".into(),
    }
}
fn update_summary() -> String {
    let gentoo = match crate::management::portage(
        serde_json::json!({"action":"portage-preview", "kind":"update"}),
    ) {
        Ok(plan) => {
            let rows = plan["packages"].as_array().map_or(&[][..], Vec::as_slice);
            let built = rows.iter().filter(|row| row["binary"] != true).count();
            format!("{} Gentoo packages, {built} built here", rows.len())
        }
        Err(_) => "Gentoo updates unknown".into(),
    };
    let flatpak = if available("flatpak") {
        format!(
            " • {} user + {} system Flatpak",
            update_count(
                "flatpak",
                &["remote-ls", "--updates", "--user", "--columns=application"]
            ),
            update_count(
                "flatpak",
                &[
                    "remote-ls",
                    "--updates",
                    "--system",
                    "--columns=application"
                ]
            )
        )
    } else {
        String::new()
    };
    format!("{gentoo}{flatpak}")
}
pub fn margins(body: &gtk::Box) {
    body.set_spacing(12);
    body.set_margin_top(18);
    body.set_margin_bottom(18);
    body.set_margin_start(18);
    body.set_margin_end(18);
}
pub fn driver_report(kernel: &str, packages: &str, pci: &str, module: bool) -> String {
    let has = |name: &str| packages.lines().any(|p| p == name);
    let kernels: Vec<_> = packages
        .lines()
        .filter(|p| {
            p.starts_with("sys-kernel/gentoo-")
                || p.starts_with("sys-kernel/vanilla-")
                || p.ends_with("-sources")
                || p.ends_with("-kernel")
        })
        .collect();
    let mut report = format!(
        "Running kernel: {}\nInstalled kernel packages: {}\n\nGPU hardware:\n{}\n",
        kernel.trim(),
        if kernels.is_empty() {
            "No kernel package found".into()
        } else {
            kernels.join(", ")
        },
        pci.trim()
    );
    if pci.contains("PCI listing unavailable") {
        report.push_str(
            "\nThe graphics card could not be detected. Install sys-apps/pciutils and try again.\n",
        );
    } else if pci.to_lowercase().contains("nvidia") {
        if has("x11-drivers/nvidia-drivers") {
            report.push_str("\nNVIDIA’s own driver is installed. It must be rebuilt after each kernel change: emerge @module-rebuild\n");
            if !module {
                report.push_str("The nvidia module is not loaded. Restart, or rebuild it for the running kernel.\n");
            }
        } else if module {
            report.push_str("\nAn nvidia module is loaded, but x11-drivers/nvidia-drivers is not installed through Portage.\n");
        } else {
            report.push_str("\nNVIDIA’s own driver is not installed. The open nouveau driver may be in use on purpose. Read the guide before changing drivers.\n");
        }
    } else {
        report.push_str("\nNo NVIDIA hardware detected in the PCI listing.\n");
    }
    if !has("sys-kernel/linux-firmware") {
        report.push_str("\nsys-kernel/linux-firmware is not installed. Many graphics, Wi-Fi and Bluetooth devices need it.\n");
    }
    report.push_str("\nThis helper does not install drivers or change the boot kernel.");
    report
}
/// Names of every installed package, read from Portage's database.
fn installed_names() -> Result<String, String> {
    let rows =
        crate::management::portage(serde_json::json!({"action":"portage-installed", "all":true}))?;
    Ok(rows
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|row| row["name"].as_str())
        .collect::<Vec<_>>()
        .join("\n"))
}
pub fn page(parent: &gtk::ApplicationWindow) -> gtk::Box {
    let page = gtk::Box::new(gtk::Orientation::Vertical, 12);
    page.append(&label("Kernel & driver helper", "name"));
    let refresh = gtk::Button::with_label("Detect kernels & graphics");
    refresh.set_widget_name("detect-kernel-drivers");
    refresh.set_halign(gtk::Align::Start);
    page.append(&refresh);
    let text = gtk::TextView::builder()
        .editable(false)
        .monospace(true)
        .wrap_mode(gtk::WrapMode::WordChar)
        .vexpand(true)
        .build();
    let scroll = gtk::ScrolledWindow::builder()
        .child(&text)
        .vexpand(true)
        .build();
    page.append(&scroll);
    let status = label(
        "Click Detect to inspect installed kernel packages and GPU hardware.",
        "subtitle",
    );
    status.set_wrap(true);
    page.append(&status);
    refresh.connect_clicked(move |button| {
        button.set_sensitive(false);
        let text = text.clone();
        let status_done = status.clone();
        let weak = button.downgrade();
        task_with_finish(
            &status,
            || {
                let kernel = output("uname", &["-r"])?;
                let packages = installed_names()?;
                let pci = output("lspci", &["-nn"]).unwrap_or_else(|_| {
                    "PCI listing unavailable. Install sys-apps/pciutils to inspect GPU hardware.".into()
                });
                let graphics = if pci.starts_with("PCI listing unavailable") {
                    pci
                } else {
                    pci.lines()
                        .filter(|l| {
                            l.contains("VGA")
                                || l.contains("3D controller")
                                || l.contains("Display controller")
                        })
                        .collect::<Vec<_>>()
                        .join("\n")
                };
                Ok(driver_report(
                    &kernel,
                    &packages,
                    &graphics,
                    std::path::Path::new("/sys/module/nvidia").exists(),
                ))
            },
            move |report| {
                text.buffer().set_text(&report);
                status_done.set_text(
                    "Detection completed. Review the guide before changing driver packages.",
                );
            },
            move || {
                if let Some(button) = weak.upgrade() {
                    button.set_sensitive(true);
                }
            },
        );
    });
    page.append(&gtk::LinkButton::with_label(
        "https://wiki.gentoo.org/wiki/NVIDIA/nvidia-drivers",
        "Gentoo NVIDIA driver guide ↗",
    ));
    system_export::button(&page, parent);
    maintenance::add_controls(&page, parent);
    snapshots::button(&page, parent);
    page
}
#[cfg(test)]
mod tests {
    #[test]
    fn driver_report_reads_gentoo_packages() {
        let report = super::driver_report(
            "6.18",
            "sys-kernel/gentoo-kernel-bin\nx11-drivers/nvidia-drivers",
            "NVIDIA VGA",
            false,
        );
        assert!(report.contains("sys-kernel/gentoo-kernel-bin"));
        assert!(report.contains("not loaded"));
        assert!(report.contains("linux-firmware"));
        assert!(super::driver_report("6.18", "", "AMD VGA", false).contains("No NVIDIA"));
    }
}
