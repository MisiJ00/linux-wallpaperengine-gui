# Contributing to Linux Wallpaper Engine GUI

Contributions, bug reports, and packaging improvements are welcome.

## Development Setup

```bash
git clone https://github.com/MisiJ00/linux-wallpaperengine-gui.git
cd linux-wallpaperengine-gui
PYTHONPATH=src /usr/bin/python3 -m we_gui.main
```

## Before Opening a Pull Request

1. Read [AGENTS.md](AGENTS.md) for architecture notes, GTK4/Libadwaita conventions, and critical technical invariants (15-char Linux `comm` limit, `LC_ALL=C pactl`, main-thread `Gdk.Texture`, etc.).
2. Run the unit test suite:
   ```bash
   PYTHONPATH=src python3 -m unittest discover -s tests -v
   ```
3. Verify there are zero GTK4 CSS parser warnings and zero invalid `gi.repository` symbols (see verification command in [AGENTS.md](AGENTS.md)).
4. Keep UI changes aligned with the quiet, native Libadwaita design direction (4px spacing grid, neutral chrome, no decorative glows).
