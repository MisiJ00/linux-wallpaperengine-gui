"""Pure Gio.DBus StatusNotifierItem system tray icon with DBusMenu support."""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")

from gi.repository import Gio, GLib  # noqa: E402

SNI_PATH = "/StatusNotifierItem"
MENU_PATH = "/MenuBar"
SNI_INTERFACE = "org.kde.StatusNotifierItem"
MENU_INTERFACE = "com.canonical.dbusmenu"
WATCHER_BUS = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"

MENU_ID_TOGGLE_WINDOW = 1
MENU_ID_SEP_1 = 2
MENU_ID_TOGGLE_MUTE = 3
MENU_ID_TOGGLE_PAUSE = 4
MENU_ID_NEXT_WALLPAPER = 5
MENU_ID_STOP_ALL = 6
MENU_ID_SEP_2 = 7
MENU_ID_QUIT = 8

SNI_XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <method name="Activate">
      <arg type="i" name="x" direction="in"/>
      <arg type="i" name="y" direction="in"/>
    </method>
    <method name="SecondaryActivate">
      <arg type="i" name="x" direction="in"/>
      <arg type="i" name="y" direction="in"/>
    </method>
    <method name="ContextMenu">
      <arg type="i" name="x" direction="in"/>
      <arg type="i" name="y" direction="in"/>
    </method>
    <method name="Scroll">
      <arg type="i" name="delta" direction="in"/>
      <arg type="s" name="orientation" direction="in"/>
    </method>
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="i" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="OverlayIconName" type="s" access="read"/>
    <property name="AttentionIconName" type="s" access="read"/>
    <property name="AttentionMovieName" type="s" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <signal name="NewTitle"/>
    <signal name="NewIcon"/>
    <signal name="NewToolTip"/>
    <signal name="NewStatus">
      <arg type="s" name="status"/>
    </signal>
  </interface>
</node>
"""

DBUSMENU_XML = """
<node>
  <interface name="com.canonical.dbusmenu">
    <method name="GetLayout">
      <arg type="i" name="parentId" direction="in"/>
      <arg type="i" name="recursionDepth" direction="in"/>
      <arg type="as" name="propertyNames" direction="in"/>
      <arg type="u" name="revision" direction="out"/>
      <arg type="(ia{sv}av)" name="layout" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg type="ai" name="ids" direction="in"/>
      <arg type="as" name="propertyNames" direction="in"/>
      <arg type="a(ia{sv})" name="properties" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg type="i" name="id" direction="in"/>
      <arg type="s" name="name" direction="in"/>
      <arg type="v" name="value" direction="out"/>
    </method>
    <method name="Event">
      <arg type="i" name="id" direction="in"/>
      <arg type="s" name="eventId" direction="in"/>
      <arg type="v" name="data" direction="in"/>
      <arg type="u" name="timestamp" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg type="a(isvu)" name="events" direction="in"/>
      <arg type="ai" name="idErrors" direction="out"/>
    </method>
    <method name="AboutToShow">
      <arg type="i" name="id" direction="in"/>
      <arg type="b" name="needUpdate" direction="out"/>
    </method>
    <method name="AboutToShowGroup">
      <arg type="ai" name="ids" direction="in"/>
      <arg type="ai" name="updatesNeeded" direction="out"/>
      <arg type="ai" name="idErrors" direction="out"/>
    </method>
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
    <signal name="LayoutUpdated">
      <arg type="u" name="revision"/>
      <arg type="i" name="parent"/>
    </signal>
  </interface>
</node>
"""


def build_tray_menu_items(
    *,
    window_visible: bool,
    is_muted: bool,
    is_paused: bool,
    has_active: bool,
    has_playlist: bool,
) -> list[dict[str, object]]:
    """Build declarative menu item descriptors for the tray context menu."""
    return [
        {
            "id": MENU_ID_TOGGLE_WINDOW,
            "type": "standard",
            "label": "Hide Window" if window_visible else "Show Window",
            "enabled": True,
        },
        {"id": MENU_ID_SEP_1, "type": "separator"},
        {
            "id": MENU_ID_TOGGLE_MUTE,
            "type": "standard",
            "label": "Unmute" if is_muted else "Mute",
            "enabled": True,
        },
        {
            "id": MENU_ID_TOGGLE_PAUSE,
            "type": "standard",
            "label": "Resume" if is_paused else "Pause",
            "enabled": has_active,
        },
        {
            "id": MENU_ID_NEXT_WALLPAPER,
            "type": "standard",
            "label": "Next Wallpaper",
            "enabled": has_playlist,
        },
        {
            "id": MENU_ID_STOP_ALL,
            "type": "standard",
            "label": "Stop All",
            "enabled": has_active,
        },
        {"id": MENU_ID_SEP_2, "type": "separator"},
        {
            "id": MENU_ID_QUIT,
            "type": "standard",
            "label": "Quit",
            "enabled": True,
        },
    ]


def _item_props_variant(item: dict[str, object]) -> dict[str, GLib.Variant]:
    props: dict[str, GLib.Variant] = {"visible": GLib.Variant("b", True)}
    item_type = str(item.get("type", "standard"))
    if item_type == "separator":
        props["type"] = GLib.Variant("s", "separator")
    else:
        props["label"] = GLib.Variant("s", str(item.get("label", "")))
        props["enabled"] = GLib.Variant("b", bool(item.get("enabled", True)))
    return props


class StatusNotifierTray:
    """Zero-dependency StatusNotifierItem tray icon exported on the session D-Bus."""

    def __init__(
        self,
        *,
        on_toggle_window: Callable[[], None],
        on_toggle_mute: Callable[[], None],
        on_toggle_pause: Callable[[], None],
        on_next_wallpaper: Callable[[], None],
        on_stop_all: Callable[[], None],
        on_quit: Callable[[], None],
        app_id: str = "linux-wallpaperengine-gui",
        title: str = "Wallpaper Engine GUI",
        icon_name: str = "linux-wallpaperengine-gui",
    ) -> None:
        self._callbacks: dict[int, Callable[[], None]] = {
            MENU_ID_TOGGLE_WINDOW: on_toggle_window,
            MENU_ID_TOGGLE_MUTE: on_toggle_mute,
            MENU_ID_TOGGLE_PAUSE: on_toggle_pause,
            MENU_ID_NEXT_WALLPAPER: on_next_wallpaper,
            MENU_ID_STOP_ALL: on_stop_all,
            MENU_ID_QUIT: on_quit,
        }
        self._on_toggle_window = on_toggle_window
        self._app_id = app_id
        self._title = title
        self._icon_name = icon_name

        self._conn: Gio.DBusConnection | None = None
        self._sni_reg_id: int = 0
        self._menu_reg_id: int = 0
        self._watch_sub_id: int = 0
        self._active: bool = False
        self._revision: int = 1

        self._window_visible: bool = True
        self._is_muted: bool = True
        self._is_paused: bool = False
        self._has_active: bool = False
        self._has_playlist: bool = False
        self._tooltip_text: str = "Idle"

    @property
    def active(self) -> bool:
        return self._active

    def start(self) -> bool:
        """Register the StatusNotifierItem on the session D-Bus; return False if unavailable."""
        if self._active:
            return True
        try:
            conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            sni_info = Gio.DBusNodeInfo.new_for_xml(SNI_XML).lookup_interface(SNI_INTERFACE)
            menu_info = Gio.DBusNodeInfo.new_for_xml(DBUSMENU_XML).lookup_interface(MENU_INTERFACE)

            self._sni_reg_id = conn.register_object(
                SNI_PATH,
                sni_info,
                self._on_sni_method_call,
                self._on_sni_get_property,
                None,
            )
            self._menu_reg_id = conn.register_object(
                MENU_PATH,
                menu_info,
                self._on_menu_method_call,
                self._on_menu_get_property,
                None,
            )
            self._conn = conn
            self._watch_sub_id = conn.signal_subscribe(
                "org.freedesktop.DBus",
                "org.freedesktop.DBus",
                "NameOwnerChanged",
                "/org/freedesktop/DBus",
                WATCHER_BUS,
                Gio.DBusSignalFlags.NONE,
                self._on_watcher_owner_changed,
            )
            if not self._register_with_watcher():
                self.stop()
                return False
            self._active = True
            return True
        except Exception:
            self.stop()
            return False

    def stop(self) -> None:
        """Unregister all D-Bus objects and signal subscriptions cleanly."""
        self._active = False
        conn = self._conn
        if conn is not None:
            if self._watch_sub_id:
                try:
                    conn.signal_unsubscribe(self._watch_sub_id)
                except Exception:
                    pass
                self._watch_sub_id = 0
            if self._sni_reg_id:
                try:
                    conn.unregister_object(self._sni_reg_id)
                except Exception:
                    pass
                self._sni_reg_id = 0
            if self._menu_reg_id:
                try:
                    conn.unregister_object(self._menu_reg_id)
                except Exception:
                    pass
                self._menu_reg_id = 0
        self._conn = None

    def update_state(
        self,
        *,
        window_visible: bool,
        is_muted: bool,
        is_paused: bool,
        has_active: bool,
        has_playlist: bool,
        tooltip: str = "",
    ) -> None:
        """Update tray menu labels, enabled flags, and tooltip."""
        new_tooltip = tooltip or (
            "Paused" if is_paused else ("Active" if has_active else "Idle")
        )
        changed = (
            window_visible != self._window_visible
            or is_muted != self._is_muted
            or is_paused != self._is_paused
            or has_active != self._has_active
            or has_playlist != self._has_playlist
        )
        tooltip_changed = new_tooltip != self._tooltip_text

        self._window_visible = window_visible
        self._is_muted = is_muted
        self._is_paused = is_paused
        self._has_active = has_active
        self._has_playlist = has_playlist
        self._tooltip_text = new_tooltip

        if not self._active or self._conn is None:
            return
        if changed:
            self._revision += 1
            try:
                self._conn.emit_signal(
                    None,
                    MENU_PATH,
                    MENU_INTERFACE,
                    "LayoutUpdated",
                    GLib.Variant("(ui)", (self._revision, 0)),
                )
            except Exception:
                pass
        if tooltip_changed:
            try:
                self._conn.emit_signal(None, SNI_PATH, SNI_INTERFACE, "NewToolTip", None)
            except Exception:
                pass

    def _register_with_watcher(self) -> bool:
        if self._conn is None:
            return False
        unique_name = self._conn.get_unique_name()
        if not unique_name:
            return False
        try:
            self._conn.call_sync(
                WATCHER_BUS,
                WATCHER_PATH,
                WATCHER_BUS,
                "RegisterStatusNotifierItem",
                GLib.Variant("(s)", (unique_name,)),
                None,
                Gio.DBusCallFlags.NONE,
                1500,
                None,
            )
            return True
        except Exception:
            return False

    def _on_watcher_owner_changed(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _path: str,
        _interface: str,
        _signal: str,
        params: GLib.Variant,
    ) -> None:
        _name, _old_owner, new_owner = params.unpack()
        if new_owner:
            self._register_with_watcher()

    def _menu_items(self) -> list[dict[str, object]]:
        return build_tray_menu_items(
            window_visible=self._window_visible,
            is_muted=self._is_muted,
            is_paused=self._is_paused,
            has_active=self._has_active,
            has_playlist=self._has_playlist,
        )

    def _on_sni_method_call(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _path: str,
        _interface: str,
        method_name: str,
        _params: GLib.Variant,
        invocation: Gio.DBusMethodInvocation,
    ) -> None:
        if method_name == "Activate":
            GLib.idle_add(self._invoke_callback, self._on_toggle_window)
        invocation.return_value(None)

    def _on_sni_get_property(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _path: str,
        _interface: str,
        prop_name: str,
    ) -> GLib.Variant | None:
        if prop_name == "Category":
            return GLib.Variant("s", "ApplicationStatus")
        if prop_name == "Id":
            return GLib.Variant("s", self._app_id)
        if prop_name == "Title":
            return GLib.Variant("s", self._title)
        if prop_name == "Status":
            return GLib.Variant("s", "Active")
        if prop_name == "WindowId":
            return GLib.Variant("i", 0)
        if prop_name == "IconName":
            return GLib.Variant("s", self._icon_name)
        if prop_name in ("OverlayIconName", "AttentionIconName", "AttentionMovieName"):
            return GLib.Variant("s", "")
        if prop_name == "ToolTip":
            return GLib.Variant(
                "(sa(iiay)ss)",
                (self._icon_name, [], self._title, self._tooltip_text),
            )
        if prop_name == "ItemIsMenu":
            return GLib.Variant("b", False)
        if prop_name == "Menu":
            return GLib.Variant("o", MENU_PATH)
        return None

    def _on_menu_method_call(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _path: str,
        _interface: str,
        method_name: str,
        params: GLib.Variant,
        invocation: Gio.DBusMethodInvocation,
    ) -> None:
        if method_name == "GetLayout":
            parent_id, _depth, _prop_names = params.unpack()
            items = self._menu_items()
            if parent_id == 0:
                children = [
                    GLib.Variant("(ia{sv}av)", (int(it["id"]), _item_props_variant(it), []))
                    for it in items
                ]
                root = (0, {"children-display": GLib.Variant("s", "submenu")}, children)
            else:
                match = next((it for it in items if int(it["id"]) == parent_id), None)
                if match is not None:
                    root = (int(match["id"]), _item_props_variant(match), [])
                else:
                    root = (parent_id, {}, [])
            invocation.return_value(GLib.Variant("(u(ia{sv}av))", (self._revision, root)))
            return

        if method_name == "GetGroupProperties":
            ids, _prop_names = params.unpack()
            items_by_id = {int(it["id"]): it for it in self._menu_items()}
            out = []
            for item_id in ids:
                it = items_by_id.get(item_id)
                if it is not None:
                    out.append((item_id, _item_props_variant(it)))
            invocation.return_value(GLib.Variant("(a(ia{sv}))", (out,)))
            return

        if method_name == "GetProperty":
            item_id, name = params.unpack()
            it = next((i for i in self._menu_items() if int(i["id"]) == item_id), None)
            if it is not None:
                props = _item_props_variant(it)
                if name in props:
                    invocation.return_value(GLib.Variant("(v)", (props[name],)))
                    return
            invocation.return_value(GLib.Variant("(v)", (GLib.Variant("s", ""),)))
            return

        if method_name == "Event":
            item_id, event_id, _data, _ts = params.unpack()
            if event_id == "clicked":
                cb = self._callbacks.get(item_id)
                if cb is not None:
                    GLib.idle_add(self._invoke_callback, cb)
            invocation.return_value(None)
            return

        if method_name == "EventGroup":
            events = params.unpack()[0]
            for item_id, event_id, _data, _ts in events:
                if event_id == "clicked":
                    cb = self._callbacks.get(item_id)
                    if cb is not None:
                        GLib.idle_add(self._invoke_callback, cb)
            invocation.return_value(GLib.Variant("(ai)", ([],)))
            return

        if method_name == "AboutToShow":
            invocation.return_value(GLib.Variant("(b)", (False,)))
            return

        if method_name == "AboutToShowGroup":
            invocation.return_value(GLib.Variant("(aiai)", ([], [])))
            return

        invocation.return_value(None)

    def _on_menu_get_property(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _path: str,
        _interface: str,
        prop_name: str,
    ) -> GLib.Variant | None:
        if prop_name == "Version":
            return GLib.Variant("u", 3)
        if prop_name == "TextDirection":
            return GLib.Variant("s", "ltr")
        if prop_name == "Status":
            return GLib.Variant("s", "normal")
        if prop_name == "IconThemePath":
            return GLib.Variant("as", [])
        return None

    @staticmethod
    def _invoke_callback(cb: Callable[[], None]) -> bool:
        cb()
        return False
