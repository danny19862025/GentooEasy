use super::*;
use std::{cell::RefCell, rc::Rc};
pub struct Selection {
    items: RefCell<Vec<Package>>,
    checks: RefCell<Vec<glib::WeakRef<gtk::CheckButton>>>,
}
pub type Queue = Rc<Selection>;
pub fn queue_bar(parent: &gtk::Box, status: &gtk::Label) -> (Queue, gtk::Button) {
    let queue: Queue = Rc::new(Selection {
        items: RefCell::new(vec![]),
        checks: RefCell::new(vec![]),
    });
    let bar = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    let run = gtk::Button::with_label("Install queue (0)");
    run.set_widget_name("install-queue");
    let clear = gtk::Button::with_label("Clear queue");
    let q = queue.clone();
    let r = run.clone();
    clear.connect_clicked(move |_| {
        q.items.borrow_mut().clear();
        for check in q.checks.borrow().iter().filter_map(|w| w.upgrade()) {
            check.set_active(false);
        }
        r.set_label("Install queue (0)");
    });
    let q = queue.clone();
    let s = status.clone();
    run.connect_clicked(move |_| {
        let packages = q.items.borrow().clone();
        if packages.is_empty() {
            s.set_text("Tick packages in your search results to queue them.");
            return;
        }
        crate::portage::install_window(packages);
        s.set_text("Review the preview. Clear the queue after the installation finishes.");
    });
    bar.append(&run);
    bar.append(&clear);
    parent.append(&bar);
    (queue, run)
}
pub fn checkbox(p: &Package, queue: &Queue, run: &gtk::Button) -> gtk::CheckButton {
    let check = gtk::CheckButton::with_label("Queue");
    let q = queue.clone();
    let r = run.clone();
    let p = p.clone();
    check.set_sensitive(!p.installed);
    check.set_active(q.items.borrow().iter().any(|x| key(x) == key(&p)));
    queue.checks.borrow_mut().retain(|w| w.upgrade().is_some());
    queue.checks.borrow_mut().push(check.downgrade());
    check.connect_toggled(move |check| {
        let mut items = q.items.borrow_mut();
        items.retain(|x| key(x) != key(&p));
        if check.is_active() {
            items.push(p.clone());
        }
        r.set_label(&format!("Install queue ({})", items.len()));
    });
    check
}
fn key(p: &Package) -> (&str, &str, &str) {
    (&p.source, &p.remote, &p.name)
}
mod installed;
pub use installed::page as installed_page;
