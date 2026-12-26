Name:           linux-wallpaperengine-gui
Version:        0.4.1
Release:        1%{?dist}
Summary:        Native GTK4/Libadwaita GUI manager for linux-wallpaperengine
License:        MIT
URL:            https://github.com/MisiJ00/linux-wallpaperengine-gui
Source0:        %{url}/archive/v%{version}/%{name}-%{version}.tar.gz
BuildArch:      noarch

BuildRequires:  appstream
BuildRequires:  desktop-file-utils
BuildRequires:  gobject-introspection
BuildRequires:  gtk4
BuildRequires:  libadwaita
BuildRequires:  python3-devel
BuildRequires:  python3-gobject

Requires:       gobject-introspection
Requires:       gtk4
Requires:       libadwaita
Requires:       python3
Requires:       python3-gobject
Recommends:     ffmpeg-free
Recommends:     pulseaudio-utils
Suggests:       cosmic-randr
Suggests:       gamemode
Suggests:       wlr-randr
Suggests:       xrandr

%description
A native GTK4 and Libadwaita desktop manager for Almamu/linux-wallpaperengine
on Wayland and X11. Features an in-app Steam Workshop browser, multi-monitor
overview bar, isolated per-display playback, live PipeWire audio routing,
playlists, profiles, span mode, local media importing, auto-pause rules,
system tray integration, background autostart, and CLI/D-Bus remote control.

%prep
%autosetup

%build
# Pure Python application; no compilation step required.

%install
install -dm755 %{buildroot}%{_datadir}/%{name}
cp -r src %{buildroot}%{_datadir}/%{name}/src
find %{buildroot}%{_datadir}/%{name}/src -type d -name "__pycache__" -exec rm -rf {} +

install -dm755 %{buildroot}%{_bindir}
cat > %{buildroot}%{_bindir}/%{name} <<'EOF'
#!/usr/bin/env bash
export PYTHONPATH="%{_datadir}/%{name}/src${PYTHONPATH:+:$PYTHONPATH}"
exec /usr/bin/python3 -m we_gui.main "$@"
EOF
chmod 0755 %{buildroot}%{_bindir}/%{name}

install -Dm644 data/io.github.misij00.linux-wallpaperengine-gui.desktop \
    %{buildroot}%{_datadir}/applications/io.github.misij00.linux-wallpaperengine-gui.desktop
install -Dm644 data/icons/io.github.misij00.linux-wallpaperengine-gui.svg \
    %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/io.github.misij00.linux-wallpaperengine-gui.svg
install -Dm644 data/io.github.misij00.linux-wallpaperengine-gui.metainfo.xml \
    %{buildroot}%{_datadir}/metainfo/io.github.misij00.linux-wallpaperengine-gui.metainfo.xml

%check
desktop-file-validate %{buildroot}%{_datadir}/applications/io.github.misij00.linux-wallpaperengine-gui.desktop
appstreamcli validate --no-net %{buildroot}%{_datadir}/metainfo/io.github.misij00.linux-wallpaperengine-gui.metainfo.xml
PYTHONPATH=%{buildroot}%{_datadir}/%{name}/src python3 -m unittest discover -s tests

%files
%license LICENSE
%doc README.md CHANGELOG.md
%{_bindir}/%{name}
%{_datadir}/%{name}/
%{_datadir}/applications/io.github.misij00.linux-wallpaperengine-gui.desktop
%{_datadir}/icons/hicolor/scalable/apps/io.github.misij00.linux-wallpaperengine-gui.svg
%{_datadir}/metainfo/io.github.misij00.linux-wallpaperengine-gui.metainfo.xml

%changelog
* Sat Dec 26 2026 Mustafa <noreply@github.com> - 0.4.1-1
- Fix missing Steam Workshop icon (use web-browser-symbolic)
- Add GDK4 monitor fallback for Flatpak sandboxes and bundled engine Flatpak build fixes
- Refresh screenshots and update README installation docs

* Sat Dec 26 2026 Mustafa <noreply@github.com> - 0.4.0-1
- Initial Fedora COPR RPM package for v0.4.0
