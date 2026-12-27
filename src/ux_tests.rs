use super::*;
fn descendants(widget: &impl IsA<gtk::Widget>) -> Vec<gtk::Widget> {
    let mut all = vec![widget.as_ref().clone()];
    let mut child = widget.as_ref().first_child();
    while let Some(next) = child {
        all.extend(descendants(&next));
        child = next.next_sibling();
    }
    all
}
fn pump(duration: Duration) {
    let end = std::time::Instant::now() + duration;
    while std::time::Instant::now() < end {
        while glib::MainContext::default().pending() {
            glib::MainContext::default().iteration(false);
        }
        thread::sleep(Duration::from_millis(10));
    }
}
#[test]
#[ignore = "Requires a desktop display and GENTOOEASY_UI_FIXTURE=1 fake package tools"]
#[allow(deprecated)]
fn native_search_and_guided_flows() {
    assert_eq!(std::env::var("GENTOOEASY_UI_FIXTURE").as_deref(), Ok("1"));
    adw::init().unwrap();
    let app = gtk::Application::builder()
        .application_id("io.github.gentooeasy.UITest")
        .build();
    app.register(None::<&gtk::gio::Cancellable>).unwrap();
    let win = gtk::ApplicationWindow::builder()
        .application(&app)
        .default_width(1000)
        .default_height(760)
        .build();
    let page = gtk::Box::new(gtk::Orientation::Vertical, 12);
    system_tools::margins(&page);
    let tabs = gtk::Stack::new();
    tabs.add_named(&page, Some("software"));
    tabs.add_named(
        &gtk::Box::new(gtk::Orientation::Vertical, 0),
        Some("developer"),
    );
    tabs.add_named(
        &gtk::Box::new(gtk::Orientation::Vertical, 0),
        Some("gaming"),
    );
    tabs.add_named(
        &gtk::Box::new(gtk::Orientation::Vertical, 0),
        Some("github-release"),
    );
    let home = ux::software(&page, &win, &tabs);
    let content = gtk::Box::new(gtk::Orientation::Vertical, 0);
    content.append(&tabs);
    let background = appearance::background(&content, &home);
    let legend = descendants(&background)
        .into_iter()
        .find(|w| w.widget_name() == "live-legend")
        .unwrap();
    let overlay = adw::ToastOverlay::new();
    overlay.set_child(Some(&background));
    ux::register_toasts(&overlay);
    win.set_child(Some(&overlay));
    win.present();
    pump(Duration::from_millis(300));
    assert!(legend.is_mapped(), "live readings belong on the home view");
    let shortcuts = descendants(&page)
        .into_iter()
        .find(|w| w.widget_name() == "setup-shortcuts")
        .expect("setup shortcuts below suggested apps");
    let chips = shortcuts
        .prev_sibling()
        .expect("suggested app buttons precede setup shortcuts");
    for name in ["Hyprland", "Install from GitHub"] {
        assert!(
            descendants(&chips)
                .iter()
                .filter_map(|w| w.clone().downcast::<gtk::Button>().ok())
                .any(|b| b.label().as_deref() == Some(name))
        );
    }
    assert!(
        !descendants(&chips)
            .iter()
            .filter_map(|w| w.clone().downcast::<gtk::Button>().ok())
            .any(|b| matches!(b.label().as_deref(), Some("Firefox" | "Ghostty")))
    );
    let search = page.first_child().unwrap();
    assert_eq!(search.widget_name(), "software-search");
    let search_shortcuts = search.next_sibling().unwrap();
    assert_eq!(search_shortcuts.widget_name(), "search-shortcuts");
    let ghostty = descendants(&search_shortcuts)
        .into_iter()
        .filter_map(|w| w.downcast::<gtk::Button>().ok())
        .find(|b| b.label().as_deref() == Some("Ghostty"))
        .unwrap();
    ghostty.emit_clicked();
    assert_eq!(
        search.clone().downcast::<gtk::Entry>().unwrap().text(),
        "Ghostty"
    );
    search.downcast::<gtk::Entry>().unwrap().set_text("");
    descendants(&chips)
        .into_iter()
        .find(|w| w.widget_name() == "open-github-release")
        .unwrap()
        .downcast::<gtk::Button>()
        .unwrap()
        .emit_clicked();
    assert_eq!(tabs.visible_child_name().as_deref(), Some("github-release"));
    tabs.set_visible_child_name("software");
    for target in ["developer", "gaming"] {
        descendants(&shortcuts)
            .into_iter()
            .find(|w| w.widget_name() == format!("open-{target}-setup"))
            .unwrap()
            .downcast::<gtk::Button>()
            .unwrap()
            .emit_clicked();
        assert_eq!(tabs.visible_child_name().as_deref(), Some(target));
        pump(Duration::from_millis(50));
        assert!(!legend.is_mapped(), "live readings cover the {target} page");
        tabs.set_visible_child_name("software");
    }
    let widgets = descendants(&page);
    let entry = widgets
        .iter()
        .find_map(|w| w.clone().downcast::<gtk::Entry>().ok())
        .unwrap();
    let list = widgets
        .iter()
        .filter(|w| w.widget_name() == "software-results")
        .find_map(|w| w.clone().downcast::<gtk::ListBox>().ok())
        .unwrap();
    let states = widgets
        .iter()
        .find_map(|w| w.clone().downcast::<gtk::Stack>().ok())
        .unwrap();
    assert_eq!(states.visible_child_name().as_deref(), Some("empty"));
    let github = widgets
        .iter()
        .filter_map(|w| w.clone().downcast::<gtk::ToggleButton>().ok())
        .find(|b| b.widget_name() == "github-source")
        .unwrap();
    github.set_active(true);
    pump(Duration::from_millis(100));
    assert!(descendants(&github).iter().any(|w| w.is::<gtk::Image>()));
    assert!(
        descendants(&github)
            .iter()
            .filter_map(|w| w.clone().downcast::<gtk::Label>().ok())
            .any(|l| l.text() == "GitHub")
    );
    assert!(
        list.row_at_index(0).is_none(),
        "An empty GitHub query must not inject Gentoo Easy"
    );
    let profile = widgets
        .iter()
        .find(|w| w.widget_name() == "danny-github-repositories")
        .unwrap()
        .clone()
        .downcast::<gtk::LinkButton>()
        .unwrap();
    assert!(descendants(&profile).iter().any(|w| w.is::<gtk::Image>()));
    assert_eq!(
        profile.uri(),
        "https://github.com/danny19862025?tab=repositories"
    );
    let gentoo = widgets
        .iter()
        .filter_map(|w| w.clone().downcast::<gtk::ToggleButton>().ok())
        .find(|b| b.widget_name() == "source-gentoo")
        .unwrap();
    gentoo.set_active(true);
    entry.set_text("fire");
    pump(Duration::from_millis(300));
    entry.set_text("ghost");
    pump(Duration::from_millis(1000));
    let row = list
        .row_at_index(0)
        .unwrap()
        .downcast::<adw::ActionRow>()
        .unwrap();
    assert_eq!(row.title(), "gui-terms/ghostty");
    assert!(!legend.is_mapped(), "live readings cover the results");
    assert!(
        row.subtitle()
            .unwrap()
            .contains("Gentoo • 1.2.3 • Ready-made • Installed")
    );
    assert!(
        list.row_at_index(1).is_none(),
        "Old results must not be appended"
    );
    let installed = widgets
        .iter()
        .filter_map(|w| w.clone().downcast::<gtk::ToggleButton>().ok())
        .find(|b| b.widget_name() == "source-installed")
        .unwrap();
    installed.set_active(true);
    pump(Duration::from_millis(600));
    assert!(list.row_at_index(0).is_some());
    entry.set_text("");
    pump(Duration::from_millis(300));
    assert!(list.first_child().is_none());
    assert_eq!(states.visible_child_name().as_deref(), Some("empty"));
    assert!(legend.is_mapped());
    let undo = std::rc::Rc::new(std::cell::Cell::new(false));
    let clicked = undo.clone();
    ux::undo_toast("Fish config applied • backup saved", move || {
        clicked.set(true)
    });
    pump(Duration::from_millis(200));
    let undo_button = descendants(&overlay)
        .into_iter()
        .filter_map(|w| w.downcast::<gtk::Button>().ok())
        .find(|b| b.label().as_deref() == Some("Undo"))
        .unwrap();
    undo_button.emit_clicked();
    assert!(undo.get());
    let setup = gtk::Button::new();
    let update = gtk::Button::new();
    ux::onboarding(&win, &tabs, &setup, &update);
    pump(Duration::from_millis(200));
    let onboarding = gtk::Window::list_toplevels()
        .into_iter()
        .filter_map(|w| w.downcast::<gtk::Window>().ok())
        .find(|w| w.title().as_deref() == Some("Welcome to Gentoo Easy"))
        .unwrap();
    let skip = descendants(&onboarding)
        .into_iter()
        .filter_map(|w| w.downcast::<gtk::Button>().ok())
        .find(|b| b.label().as_deref() == Some("Skip"))
        .unwrap();
    skip.emit_clicked();
    pump(Duration::from_millis(100));
    assert!(
        glib::user_config_dir()
            .join("gentooeasy/onboarding-complete")
            .exists()
    );
    system_tools::update_dialog(&win, &gtk::Label::new(None));
    pump(Duration::from_millis(600));
    let dialog = gtk::Window::list_toplevels()
        .into_iter()
        .filter_map(|w| w.downcast::<gtk::Window>().ok())
        .find(|w| w.title().as_deref() == Some("Review system update"))
        .unwrap();
    let titles: Vec<_> = descendants(&dialog)
        .iter()
        .filter_map(|w| w.clone().downcast::<adw::ActionRow>().ok())
        .map(|row| row.title().to_string())
        .collect();
    assert!(
        titles
            .iter()
            .any(|s| s.contains("2 Gentoo packages, 1 built here")),
        "{titles:?}"
    );
    dialog.close();
    win.close();
    build_ui(&app);
    pump(Duration::from_millis(2100));
    let win = app
        .windows()
        .into_iter()
        .find_map(|w| w.downcast::<gtk::ApplicationWindow>().ok())
        .expect("main Gentoo Easy window");
    let widgets = descendants(&win);
    let sound_settings = widgets
        .iter()
        .find(|w| w.widget_name() == "sound-settings")
        .unwrap()
        .clone()
        .downcast::<gtk::MenuButton>()
        .unwrap();
    sound_settings.popup();
    pump(Duration::from_millis(100));
    let volume = descendants(&win)
        .into_iter()
        .find(|w| w.widget_name() == "sound-volume")
        .unwrap()
        .downcast::<gtk::Scale>()
        .unwrap();
    volume.set_value(42.0);
    assert_eq!(
        std::fs::read_to_string(glib::user_config_dir().join("gentooeasy/sound-volume")).unwrap(),
        "42"
    );
    sound_settings.popdown();
    let history = widgets
        .iter()
        .find(|w| w.widget_name() == "search-history")
        .unwrap();
    assert!(descendants(history).iter().any(|w| w.is::<gtk::Button>()));
    let about = widgets
        .iter()
        .find(|w| w.widget_name() == "gentooeasy-about")
        .unwrap()
        .clone()
        .downcast::<gtk::Button>()
        .unwrap();
    about.emit_clicked();
    pump(Duration::from_millis(100));
    let about_window = gtk::Window::list_toplevels()
        .into_iter()
        .find(|w| w.widget_name() == "gentooeasy-about-window" && w.is_visible())
        .unwrap();
    assert!(
        !descendants(&about_window)
            .iter()
            .any(|w| w.is::<gtk::ScrolledWindow>())
    );
    let logo = descendants(&about_window)
        .into_iter()
        .find(|w| w.widget_name() == "about-logo")
        .unwrap()
        .downcast::<gtk::Image>()
        .unwrap();
    assert_eq!(logo.storage_type(), gtk::ImageType::Paintable);
    let support = descendants(&about_window)
        .into_iter()
        .find(|w| w.widget_name() == "buy-me-a-coffee")
        .unwrap()
        .downcast::<gtk::LinkButton>()
        .unwrap();
    assert_eq!(support.uri(), "https://buymeacoffee.com/danny1986");
    assert!(descendants(&support).iter().any(|w| w.is::<gtk::Image>()));
    descendants(&about_window)
        .into_iter()
        .find(|w| w.widget_name() == "check-app-updates")
        .unwrap()
        .downcast::<gtk::Button>()
        .unwrap()
        .emit_clicked();
    pump(Duration::from_millis(300));
    assert!(
        descendants(&about_window)
            .into_iter()
            .filter_map(|w| w.downcast::<gtk::Label>().ok())
            .any(|l| l.widget_name() == "app-update-status"
                && l.text().contains("v9.0.0 is available"))
    );
    about_window.downcast::<gtk::Window>().unwrap().close();
    widgets
        .iter()
        .find(|w| w.widget_name() == "find-unused-packages")
        .unwrap()
        .clone()
        .downcast::<gtk::Button>()
        .unwrap()
        .emit_clicked();
    pump(Duration::from_millis(300));
    let orphans = gtk::Window::list_toplevels()
        .into_iter()
        .find(|w| w.widget_name() == "unused-packages-window")
        .unwrap();
    assert!(
        !descendants(&orphans)
            .iter()
            .find(|w| w.widget_name() == "remove-selected-unused")
            .unwrap()
            .is_sensitive()
    );
    orphans.downcast::<gtk::Window>().unwrap().close();
    let theme = widgets
        .iter()
        .filter(|w| w.widget_name() == "gentooeasy-theme")
        .find_map(|w| w.clone().downcast::<gtk::DropDown>().ok())
        .unwrap();
    theme.set_selected(1);
    pump(Duration::from_millis(100));
    assert!(!adw::StyleManager::default().is_dark());
    assert!(win.has_css_class("light"));
    theme.set_selected(2);
    pump(Duration::from_millis(100));
    assert!(adw::StyleManager::default().is_dark());
    assert!(win.has_css_class("dark"));
    let apply = widgets
        .iter()
        .filter(|w| w.widget_name() == "apply-terminal-stack")
        .find_map(|w| w.clone().downcast::<gtk::Button>().ok())
        .unwrap();
    apply.emit_clicked();
    pump(Duration::from_millis(150));
    let diff = gtk::Window::list_toplevels()
        .into_iter()
        .filter_map(|w| w.downcast::<gtk::Window>().ok())
        .find(|w| w.widget_name() == "config-diff-dialog")
        .unwrap();
    let labels: Vec<_> = descendants(&diff)
        .into_iter()
        .filter_map(|w| w.downcast::<gtk::Label>().ok())
        .map(|l| l.text().to_string())
        .collect();
    assert!(
        labels
            .iter()
            .any(|s| s.contains("Will write") && s.contains("Backup will be saved to"))
    );
    assert!(descendants(&diff).iter().any(|w| w.is::<gtk::Expander>()));
    assert!(
        !glib::user_config_dir().join("fish/config.fish").exists(),
        "Preview must not write configs"
    );
    diff.close();
    theme.set_selected(0);
    pump(Duration::from_millis(100));
    assert!(!win.has_css_class("light"));
    assert_eq!(
        win.has_css_class("dark"),
        adw::StyleManager::default().is_dark()
    );
    assert!(
        widgets
            .iter()
            .filter_map(|w| w.clone().downcast::<gtk::ToggleButton>().ok())
            .any(|b| b.widget_name() == "github-source")
    );
    let tabs = widgets
        .iter()
        .find(|w| w.widget_name() == "gentooeasy-tabs")
        .unwrap()
        .clone()
        .downcast::<gtk::Stack>()
        .unwrap();
    tabs.set_visible_child_name("installed");
    pump(Duration::from_millis(1600));
    let installed_widgets = descendants(&tabs.child_by_name("installed").unwrap());
    let ring = |name: &str| {
        installed_widgets
            .iter()
            .find(|w| w.widget_name() == name)
            .unwrap()
    };
    assert!(
        ring("installed-ring-gentoo")
            .tooltip_text()
            .unwrap()
            .contains("2 of 3 installed entries (67%)")
    );
    assert!(
        ring("installed-ring-overlay")
            .tooltip_text()
            .unwrap()
            .contains("1 of 3 installed entries (33%)")
    );
    assert!(
        installed_widgets
            .iter()
            .any(|w| w.widget_name().contains("local-tool"))
    );
    if let Ok(path) = std::env::var("GENTOOEASY_INSTALLED_SCREENSHOT") {
        let paintable = gtk::WidgetPaintable::new(Some(&win));
        let snapshot = gtk::Snapshot::new();
        paintable.snapshot(&snapshot, win.width() as f64, win.height() as f64);
        let node = snapshot.to_node().unwrap();
        let renderer = gtk::gsk::Renderer::for_surface(&win.surface().unwrap()).unwrap();
        renderer
            .render_texture(&node, None)
            .save_to_png(path)
            .unwrap();
        renderer.unrealize();
    }
    tabs.set_visible_child_name("software");
    pump(Duration::from_millis(200));
    let card_host = gtk::Box::new(gtk::Orientation::Vertical, 8);
    let card_status = gtk::Label::new(None);
    let (queue, queue_run) = store::queue_bar(&card_host, &card_status);
    let (github_row, build) = ux::result_row(
        Package {
            name: "danny19862025/dotfiles".into(),
            version: "★ 12".into(),
            description: "fish config with starship".into(),
            source: "GitHub".into(),
            remote: String::new(),
            installed: false,
            state: String::new(),
        },
        &queue,
        &queue_run,
        &card_status,
    );
    assert_eq!(build.label().as_deref(), Some("Add overlay"));
    assert!(build.is_sensitive());
    build.emit_clicked();
    pump(Duration::from_millis(100));
    assert!(build.is_sensitive());
    assert_eq!(github_row.title(), "danny19862025/dotfiles");
    assert!(
        github_row
            .subtitle()
            .unwrap()
            .contains("GitHub • ★ 12 • Overlay with extra packages")
    );
    assert!(
        descendants(&github_row)
            .iter()
            .filter_map(|w| w.clone().downcast::<gtk::LinkButton>().ok())
            .any(|b| b.uri() == "https://github.com/danny19862025/dotfiles")
    );
    assert!(
        !descendants(&github_row)
            .iter()
            .any(|w| w.is::<gtk::CheckButton>())
    );
    let list = widgets
        .iter()
        .find(|w| w.widget_name() == "software-results")
        .unwrap()
        .clone()
        .downcast::<gtk::ListBox>()
        .unwrap();
    let states = widgets
        .iter()
        .filter_map(|w| w.clone().downcast::<gtk::Stack>().ok())
        .find(|stack| stack.child_by_name("results").is_some())
        .unwrap();
    list.append(&github_row);
    states.set_visible_child_name("results");
    pump(Duration::from_millis(150));
    if let Ok(path) = std::env::var("GENTOOEASY_UI_SCREENSHOT") {
        assert!(
            win.measure(gtk::Orientation::Vertical, win.width()).0 < 1000,
            "Cache permission errors must not force the window off-screen"
        );
        let paintable = gtk::WidgetPaintable::new(Some(&win));
        let snapshot = gtk::Snapshot::new();
        paintable.snapshot(&snapshot, win.width() as f64, win.height() as f64);
        let node = snapshot.to_node().unwrap();
        let renderer = gtk::gsk::Renderer::for_surface(&win.surface().unwrap()).unwrap();
        renderer
            .render_texture(&node, None)
            .save_to_png(path)
            .unwrap();
        renderer.unrealize();
    }
    win.close();
}

/// Pictures of the real app with this computer's own packages. Only reads and previews.
#[test]
#[ignore = "set GENTOOEASY_TOUR to a folder; needs a Gentoo desktop"]
fn app_tour() {
    let folder = std::path::PathBuf::from(std::env::var_os("GENTOOEASY_TOUR").unwrap());
    let save = |window: &gtk::Window, name: &str| {
        let paintable = gtk::WidgetPaintable::new(Some(window));
        // A window has nothing to copy until its first frame is drawn.
        let node = (0..40)
            .find_map(|_| {
                let snapshot = gtk::Snapshot::new();
                paintable.snapshot(&snapshot, window.width() as f64, window.height() as f64);
                let node = snapshot.to_node();
                if node.is_none() {
                    pump(Duration::from_millis(100));
                }
                node
            })
            .expect("the window was never drawn");
        let renderer = window.renderer().unwrap();
        renderer
            .render_texture(node, None)
            .save_to_png(folder.join(format!("{name}.png")))
            .unwrap();
    };
    adw::init().unwrap();
    let app = gtk::Application::builder()
        .application_id("io.github.gentooeasy.Tour")
        .build();
    app.register(None::<&gtk::gio::Cancellable>).unwrap();
    build_ui(&app);
    pump(Duration::from_millis(2500));
    let window = app
        .windows()
        .into_iter()
        .find(|w| w.is::<gtk::ApplicationWindow>())
        .unwrap();
    window.set_default_size(1240, 860);
    pump(Duration::from_millis(500));
    save(&window, "home");
    let widgets = descendants(&window);
    let entry = widgets
        .iter()
        .find(|w| w.widget_name() == "software-search")
        .unwrap()
        .clone()
        .downcast::<gtk::Entry>()
        .unwrap();
    entry.set_text("mpv");
    pump(Duration::from_millis(6000));
    save(&window, "search");
    let open = |name: &str| {
        gtk::Window::list_toplevels()
            .into_iter()
            .find(|w| w.widget_name() == name && w.is_visible())
            .unwrap()
            .downcast::<gtk::Window>()
            .unwrap()
    };
    portage::flags_window("media-video/mpv");
    pump(Duration::from_millis(3000));
    let features = open("package-features");
    save(&features, "features");
    features.close();
    portage::install_window(vec![Package {
        name: "app-misc/cliphist".into(),
        version: String::new(),
        description: String::new(),
        source: "Overlay".into(),
        remote: "guru".into(),
        installed: false,
        state: String::new(),
    }]);
    pump(Duration::from_millis(12000));
    let preview = open("install-preview");
    save(&preview, "preview");
    preview.close();
    let tabs = widgets
        .iter()
        .find(|w| w.widget_name() == "gentooeasy-tabs")
        .unwrap()
        .clone()
        .downcast::<gtk::Stack>()
        .unwrap();
    let pages = tabs.pages();
    for index in 0..pages.n_items() {
        let name = pages
            .item(index)
            .and_downcast::<gtk::StackPage>()
            .and_then(|page| page.name())
            .unwrap();
        tabs.set_visible_child_name(&name);
        pump(Duration::from_millis(if name == "installed" {
            3500
        } else {
            700
        }));
        save(&window, &format!("page-{index:02}-{name}"));
    }
    window.close();
}

#[test]
fn exact_names_lead_and_github_comes_last() {
    let package = |name: &str, source: &str| Package {
        name: name.into(),
        version: String::new(),
        description: String::new(),
        source: source.into(),
        remote: String::new(),
        installed: false,
        state: String::new(),
    };
    let mut found = [
        package("someone/mpv", "GitHub"),
        package("media-sound/mpvc", "Overlay"),
        package("media-libs/mpvqt", "Gentoo"),
        package("media-video/mpv", "Gentoo"),
        package("MPV", "Flatpak"),
    ];
    found.sort_by_key(|p| ux::result_rank(p, "mpv"));
    let names: Vec<_> = found.iter().map(|p| p.name.as_str()).collect();
    assert_eq!(
        names,
        [
            "media-video/mpv",
            "MPV",
            "media-libs/mpvqt",
            "media-sound/mpvc",
            "someone/mpv"
        ]
    );
}
