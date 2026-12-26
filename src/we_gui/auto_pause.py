"""Reason-based auto-pause arbiter and system/session trigger monitors."""

from __future__ import annotations

from collections.abc import Callable
import os
from pathlib import Path

_EXCLUDED_PROCESS_NAMES: frozenset[str] = frozenset(
    {
        "linux-wallpaperengine",
        "linux-wallpaper",
        "linux-wallpaperengine-gui",
    }
)


def parse_pause_apps_text(text: str) -> list[str]:
    """Parse a comma-separated app rules string into deduplicated non-empty names."""
    result: list[str] = []
    seen: set[str] = set()
    for part in text.split(","):
        name = part.strip()
        if not name:
            continue
        key = name.lower()
        if key not in seen:
            seen.add(key)
            result.append(name)
    return result


class PauseArbiter:
    """Combines manual and automatic pause reasons without clobbering active triggers."""

    def __init__(self) -> None:
        self._reasons: set[str] = set()

    @property
    def reasons(self) -> frozenset[str]:
        return frozenset(self._reasons)

    @property
    def is_paused(self) -> bool:
        return bool(self._reasons)

    def has_reason(self, reason: str) -> bool:
        return reason in self._reasons

    def set_reason(self, reason: str, active: bool) -> bool | None:
        """Update a pause reason; return True/False on state transition or None if unchanged."""
        was_paused = bool(self._reasons)
        if active:
            self._reasons.add(reason)
        else:
            self._reasons.discard(reason)
        now_paused = bool(self._reasons)
        if was_paused == now_paused:
            return None
        return now_paused

    def clear_prefix(self, prefix: str) -> bool | None:
        """Remove all reasons starting with prefix; return transition or None."""
        was_paused = bool(self._reasons)
        self._reasons = {r for r in self._reasons if not r.startswith(prefix)}
        now_paused = bool(self._reasons)
        if was_paused == now_paused:
            return None
        return now_paused

    def clear_all(self) -> bool | None:
        """Remove all pause reasons; return False if previously paused, else None."""
        if not self._reasons:
            return None
        self._reasons.clear()
        return False

    def summary_label(self) -> str:
        """Return a concise human-readable label describing the active pause reason."""
        if not self._reasons:
            return ""
        if "manual" in self._reasons:
            return "Manual"
        if "gamemode" in self._reasons:
            return "GameMode"
        if "battery" in self._reasons:
            return "Battery"
        if "power_saver" in self._reasons:
            return "Power saver"
        app_reasons = sorted(r[4:] for r in self._reasons if r.startswith("app:"))
        if app_reasons:
            return app_reasons[0]
        return next(iter(sorted(self._reasons)))


def read_sysfs_on_battery(
    power_supply_dir: Path = Path("/sys/class/power_supply"),
) -> bool:
    """Return True only when a Battery power supply exists and is Discharging."""
    if not power_supply_dir.is_dir():
        return False
    try:
        entries = list(power_supply_dir.iterdir())
    except OSError:
        return False

    found_battery = False
    for entry in entries:
        try:
            supply_type = (entry / "type").read_text(encoding="utf-8", errors="ignore").strip()
            if supply_type.lower() != "battery":
                continue
            found_battery = True
            status = (entry / "status").read_text(encoding="utf-8", errors="ignore").strip()
            if status.lower() == "discharging":
                return True
        except OSError:
            continue
    return False


def _normalize_proc_token(token: str) -> set[str]:
    base = Path(token.replace("\\", "/")).name.strip().lower()
    if not base:
        return set()
    names = {base}
    if base.endswith(".exe") and len(base) > 4:
        names.add(base[:-4])
    return names


def match_running_pause_apps(
    rules: list[str],
    proc_root: Path = Path("/proc"),
    *,
    self_pid: int | None = None,
) -> list[str]:
    """Return sorted rule names matching currently running processes in proc_root."""
    normalized_rules: list[tuple[str, str]] = []
    seen_rules: set[str] = set()
    for raw in rules:
        clean = raw.strip()
        low = clean.lower()
        if not clean or low in seen_rules or low in _EXCLUDED_PROCESS_NAMES:
            continue
        seen_rules.add(low)
        normalized_rules.append((clean, low))

    if not normalized_rules or not proc_root.is_dir():
        return []

    own_pid = os.getpid() if self_pid is None else self_pid
    matched: set[str] = set()

    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return []

    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            pid = int(entry.name)
        except ValueError:
            continue
        if pid == own_pid:
            continue

        candidates: set[str] = set()
        try:
            comm = (entry / "comm").read_text(encoding="utf-8", errors="ignore").strip()
            if comm:
                candidates.update(_normalize_proc_token(comm))
        except OSError:
            continue

        try:
            raw_cmd = (entry / "cmdline").read_bytes()
            if raw_cmd:
                argv0 = raw_cmd.split(b"\x00", 1)[0].decode("utf-8", errors="ignore").strip()
                if argv0:
                    candidates.update(_normalize_proc_token(argv0))
        except OSError:
            pass

        if candidates & _EXCLUDED_PROCESS_NAMES:
            continue

        for original_rule, rule_low in normalized_rules:
            rule_stem = rule_low[:-4] if rule_low.endswith(".exe") and len(rule_low) > 4 else rule_low
            if rule_low in candidates or rule_stem in candidates:
                matched.add(original_rule)

    return sorted(matched, key=str.lower)


class AutoPauseMonitor:
    """Monitors UPower battery, power-saver profile, GameMode, and app rules."""

    def __init__(
        self,
        on_reason_changed: Callable[[str, bool], None],
        on_apps_changed: Callable[[list[str]], None],
    ) -> None:
        self._on_reason_changed = on_reason_changed
        self._on_apps_changed = on_apps_changed

        self._watch_battery = False
        self._watch_power_saver = False
        self._watch_gamemode = False
        self._pause_apps: list[str] = []

        self._started = False
        self._sys_conn = None
        self._sess_conn = None
        self._sys_subs: list[int] = []
        self._sess_subs: list[int] = []
        self._app_timer_id: int = 0

    def start(self) -> None:
        """Subscribe to available D-Bus services; degrades gracefully if unavailable."""
        if self._started:
            return
        self._started = True
        self._setup_system_bus()
        self._setup_session_bus()
        self._sync_app_timer()
        self._evaluate_enabled_triggers()

    def stop(self) -> None:
        """Cancel all D-Bus subscriptions and polling timers."""
        self._started = False
        self._cancel_app_timer()
        if self._sys_conn is not None:
            for sub_id in self._sys_subs:
                try:
                    self._sys_conn.signal_unsubscribe(sub_id)
                except Exception:
                    pass
            self._sys_subs.clear()
            self._sys_conn = None
        if self._sess_conn is not None:
            for sub_id in self._sess_subs:
                try:
                    self._sess_conn.signal_unsubscribe(sub_id)
                except Exception:
                    pass
            self._sess_subs.clear()
            self._sess_conn = None

    def configure(
        self,
        *,
        on_battery: bool,
        on_power_saver: bool,
        on_gamemode: bool,
        pause_apps: list[str],
    ) -> None:
        """Update enabled triggers and immediately clear reasons for disabled ones."""
        self._watch_battery = bool(on_battery)
        self._watch_power_saver = bool(on_power_saver)
        self._watch_gamemode = bool(on_gamemode)
        self._pause_apps = list(pause_apps)

        if not self._watch_battery:
            self._on_reason_changed("battery", False)
        if not self._watch_power_saver:
            self._on_reason_changed("power_saver", False)
        if not self._watch_gamemode:
            self._on_reason_changed("gamemode", False)
        if not self._pause_apps:
            self._on_apps_changed([])

        if self._started:
            self._sync_app_timer()
            self._evaluate_enabled_triggers()

    def _setup_system_bus(self) -> None:
        try:
            import gi

            gi.require_version("Gio", "2.0")
            from gi.repository import Gio

            conn = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
            self._sys_conn = conn
            self._sys_subs.append(
                conn.signal_subscribe(
                    "org.freedesktop.UPower",
                    "org.freedesktop.DBus.Properties",
                    "PropertiesChanged",
                    "/org/freedesktop/UPower",
                    None,
                    Gio.DBusSignalFlags.NONE,
                    self._on_upower_props_changed,
                )
            )
            for bus_name, obj_path in (
                ("org.freedesktop.UPower.PowerProfiles", "/org/freedesktop/UPower/PowerProfiles"),
                ("net.hadess.PowerProfiles", "/net/hadess/PowerProfiles"),
            ):
                self._sys_subs.append(
                    conn.signal_subscribe(
                        bus_name,
                        "org.freedesktop.DBus.Properties",
                        "PropertiesChanged",
                        obj_path,
                        None,
                        Gio.DBusSignalFlags.NONE,
                        self._on_power_profile_changed,
                    )
                )
        except Exception:
            self._sys_conn = None

    def _setup_session_bus(self) -> None:
        try:
            import gi

            gi.require_version("Gio", "2.0")
            from gi.repository import Gio

            conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            self._sess_conn = conn
            self._sess_subs.append(
                conn.signal_subscribe(
                    "com.feralinteractive.GameMode",
                    "org.freedesktop.DBus.Properties",
                    "PropertiesChanged",
                    "/com/feralinteractive/GameMode",
                    None,
                    Gio.DBusSignalFlags.NONE,
                    self._on_gamemode_props_changed,
                )
            )
        except Exception:
            self._sess_conn = None

    def _get_dbus_property(
        self, conn: object, bus_name: str, obj_path: str, iface: str, prop: str
    ) -> object | None:
        if conn is None:
            return None
        try:
            from gi.repository import Gio, GLib

            res = conn.call_sync(  # type: ignore[attr-defined]
                bus_name,
                obj_path,
                "org.freedesktop.DBus.Properties",
                "Get",
                GLib.Variant("(ss)", (iface, prop)),
                None,
                Gio.DBusCallFlags.NONE,
                800,
                None,
            )
            return res.unpack()[0]
        except Exception:
            return None

    def _evaluate_enabled_triggers(self) -> None:
        if self._watch_battery:
            on_bat = self._get_dbus_property(
                self._sys_conn,
                "org.freedesktop.UPower",
                "/org/freedesktop/UPower",
                "org.freedesktop.UPower",
                "OnBattery",
            )
            if isinstance(on_bat, bool):
                self._on_reason_changed("battery", on_bat)
            else:
                self._on_reason_changed("battery", read_sysfs_on_battery())

        if self._watch_power_saver:
            profile = self._get_dbus_property(
                self._sys_conn,
                "org.freedesktop.UPower.PowerProfiles",
                "/org/freedesktop/UPower/PowerProfiles",
                "org.freedesktop.UPower.PowerProfiles",
                "ActiveProfile",
            )
            if profile is None:
                profile = self._get_dbus_property(
                    self._sys_conn,
                    "net.hadess.PowerProfiles",
                    "/net/hadess/PowerProfiles",
                    "net.hadess.PowerProfiles",
                    "ActiveProfile",
                )
            self._on_reason_changed("power_saver", str(profile or "").lower() == "power-saver")

        if self._watch_gamemode:
            count = self._get_dbus_property(
                self._sess_conn,
                "com.feralinteractive.GameMode",
                "/com/feralinteractive/GameMode",
                "com.feralinteractive.GameMode",
                "ClientCount",
            )
            try:
                active = int(count) > 0 if count is not None else False
            except (TypeError, ValueError):
                active = False
            self._on_reason_changed("gamemode", active)

        if self._pause_apps:
            self._on_apps_changed(match_running_pause_apps(self._pause_apps))

    def _sync_app_timer(self) -> None:
        self._cancel_app_timer()
        if not self._pause_apps or not self._started:
            return
        try:
            from gi.repository import GLib

            self._app_timer_id = GLib.timeout_add_seconds(3, self._on_app_poll_tick)
        except Exception:
            self._app_timer_id = 0

    def _cancel_app_timer(self) -> None:
        if self._app_timer_id:
            try:
                from gi.repository import GLib

                GLib.source_remove(self._app_timer_id)
            except Exception:
                pass
            self._app_timer_id = 0

    def _on_app_poll_tick(self) -> bool:
        if not self._started or not self._pause_apps:
            self._app_timer_id = 0
            return False
        self._on_apps_changed(match_running_pause_apps(self._pause_apps))
        return True

    def _on_upower_props_changed(
        self,
        _conn: object,
        _sender: str,
        _path: str,
        _iface: str,
        _signal: str,
        params: object,
    ) -> None:
        if not self._watch_battery:
            return
        try:
            _iface_name, changed, _invalidated = params.unpack()  # type: ignore[attr-defined]
            if "OnBattery" in changed:
                self._on_reason_changed("battery", bool(changed["OnBattery"]))
        except Exception:
            pass

    def _on_power_profile_changed(
        self,
        _conn: object,
        _sender: str,
        _path: str,
        _iface: str,
        _signal: str,
        params: object,
    ) -> None:
        if not self._watch_power_saver:
            return
        try:
            _iface_name, changed, _invalidated = params.unpack()  # type: ignore[attr-defined]
            if "ActiveProfile" in changed:
                self._on_reason_changed(
                    "power_saver", str(changed["ActiveProfile"]).lower() == "power-saver"
                )
        except Exception:
            pass

    def _on_gamemode_props_changed(
        self,
        _conn: object,
        _sender: str,
        _path: str,
        _iface: str,
        _signal: str,
        params: object,
    ) -> None:
        if not self._watch_gamemode:
            return
        try:
            _iface_name, changed, _invalidated = params.unpack()  # type: ignore[attr-defined]
            if "ClientCount" in changed:
                self._on_reason_changed("gamemode", int(changed["ClientCount"]) > 0)
        except Exception:
            pass
