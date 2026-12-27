# Copyright 2026 Gentoo Authors
# Distributed under the terms of the GNU General Public License v2

EAPI=8

PYTHON_COMPAT=( python3_{12..14} )
RUST_MIN_VER="1.88.0"

inherit cargo desktop git-r3 python-single-r1 xdg

DESCRIPTION="Beginner-friendly app for finding, installing and updating Gentoo software"
HOMEPAGE="https://github.com/danny19862025/GentooEasy"
EGIT_REPO_URI="https://github.com/danny19862025/GentooEasy.git"

LICENSE="MIT"
# Dependent crate licenses
LICENSE+=" Apache-2.0 BSD CDLA-Permissive-2.0 ISC MIT Unicode-3.0"
SLOT="0"
REQUIRED_USE="${PYTHON_REQUIRED_USE}"

DEPEND="
	>=gui-libs/gtk-4.10:4
	>=gui-libs/libadwaita-1.2:1
	media-libs/fontconfig
"
RDEPEND="
	${DEPEND}
	${PYTHON_DEPS}
	app-admin/sudo
	app-eselect/eselect-repository
	app-portage/gentoolkit
	net-misc/curl
	sys-apps/util-linux
	sys-auth/polkit
"
BDEPEND="virtual/pkgconfig"

src_unpack() {
	git-r3_src_unpack
	cargo_live_src_unpack
}

src_install() {
	cargo_src_install
	domenu assets/gentooeasy.desktop
	doicon -s scalable assets/gentooeasy.svg
	einstalldocs
}
