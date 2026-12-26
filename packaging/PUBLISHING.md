# Publishing Guide — Software Stores

All packaging metadata uses the Flathub-verifiable App-ID: **`io.github.misij00.linux-wallpaperengine-gui`**.

## 1. Push & Tag a Release on GitHub

```bash
git push origin main
git tag v0.4.0
git push origin v0.4.0
```

GitHub Actions (`.github/workflows/ci-and-release.yml`) automatically runs the test suite, validates desktop/AppStream metadata, builds the **Fedora RPM** and **Flatpak bundle**, and attaches both to the GitHub Release.

## 2. Fedora COPR (native RPM, recommended for Fedora/COSMIC)

1. Sign in at <https://copr.fedorainfracloud.org/> with your Fedora Account.
2. Create a new project named **`linux-wallpaperengine-gui`**.
3. Under **Packages → New Package → SCM**:
   - **Clone URL:** `https://github.com/MisiJ00/linux-wallpaperengine-gui.git`
   - **Spec file:** `packaging/rpm/linux-wallpaperengine-gui.spec`
   - **Build method:** `rpkg` or `tito` / GitHub webhook on tag push
4. Enable Fedora chroots (`fedora-41-x86_64`, `fedora-42-x86_64`, `fedora-rawhide-x86_64`, etc.).
5. Users install with:
   ```bash
   sudo dnf copr enable misij00/linux-wallpaperengine-gui
   sudo dnf install linux-wallpaperengine-gui
   ```

## 3. Flathub (GNOME Software, COSMIC Store, KDE Discover, Mint, Bazzite)

The Flatpak manifest (`packaging/flatpak/io.github.misij00.linux-wallpaperengine-gui.yml`) targets **`org.gnome.Platform//51`**, bundles **`Almamu/linux-wallpaperengine`** (with prebuilt CEF for `x86_64` and `aarch64`, built 100% offline), and `data/io.github.misij00.linux-wallpaperengine-gui.metainfo.xml` already references the screenshots in `data/screenshots/`.

Before opening the PR against `flathub/flathub` (`new-pr` branch):

1. Push `main` so the raw GitHub screenshot URLs (`data/screenshots/library.png` and `data/screenshots/workshop.png`) are live and check that the **`Lint Flatpak Manifest`** and **`Build Flatpak Bundle`** CI jobs pass.
2. In your Flathub submission copy of the manifest, switch `linux-wallpaperengine-gui`'s `sources:` from `type: dir` (`path: ../..`) to `type: git` with the release `tag` and `commit` hash.
3. Run the official Flathub linter locally (if `org.flatpak.Builder` is installed):
   ```bash
   flatpak run --command=flatpak-builder-lint org.flatpak.Builder manifest packaging/flatpak/io.github.misij00.linux-wallpaperengine-gui.yml
   ```
4. Fork <https://github.com/flathub/flathub>, add the manifest under `io.github.misij00.linux-wallpaperengine-gui/`, and open a Pull Request against the **`new-pr`** branch.

## 4. Arch Linux (AUR)

```bash
git clone ssh://aur@aur.archlinux.org/linux-wallpaperengine-gui-git.git
cp packaging/aur/PKGBUILD linux-wallpaperengine-gui-git/
cd linux-wallpaperengine-gui-git
makepkg --printsrcinfo > .SRCINFO
git add PKGBUILD .SRCINFO && git commit -m "Update to 0.4.0" && git push
```
