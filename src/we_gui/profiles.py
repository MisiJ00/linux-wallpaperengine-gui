"""Pure profile / preset management and resolution helpers."""

from __future__ import annotations

from .models import AppConfig, Profile, Wallpaper


def get_profile(config: AppConfig, name: str) -> Profile | None:
    """Return the profile with the given name, or None."""
    for prof in config.profiles:
        if prof.name == name:
            return prof
    return None


def upsert_profile(
    config: AppConfig,
    profile: Profile,
    *,
    previous_name: str | None = None,
) -> None:
    """Insert or update a profile, updating active_profile on rename."""
    target_name = previous_name if previous_name is not None else profile.name
    updated = False
    for idx, existing in enumerate(config.profiles):
        if existing.name == target_name:
            config.profiles[idx] = profile
            updated = True
            break
    if not updated:
        config.profiles.append(profile)

    if previous_name and previous_name != profile.name and config.active_profile == previous_name:
        config.active_profile = profile.name


def delete_profile(config: AppConfig, name: str) -> bool:
    """Delete a profile and clear active_profile if it referenced the deleted profile."""
    before = len(config.profiles)
    config.profiles = [p for p in config.profiles if p.name != name]
    if config.active_profile == name:
        config.active_profile = ""
    return len(config.profiles) < before


def capture_current_profile(config: AppConfig, name: str) -> Profile:
    """Snapshot the current multi-monitor setup into a named Profile."""
    return Profile(
        name=name.strip(),
        wallpapers=dict(config.active_wallpapers),
        audio_monitor=config.audio_monitor,
        active_playlists=dict(config.active_playlists),
        span_mode=config.span_mode,
        span_wallpaper_id=config.span_wallpaper_id,
    )


def resolve_profile_assignments(
    profile: Profile,
    connected_monitors: list[str],
    available_wallpapers: dict[str, Wallpaper],
    available_playlists: set[str],
) -> tuple[dict[str, Wallpaper], str, dict[str, str], list[str]]:
    """Filter a profile against currently connected displays, wallpapers, and playlists.

    Returns (assignments, audio_monitor, active_playlists, warnings).
    """
    connected_set = set(connected_monitors) if connected_monitors else None
    warnings: list[str] = []

    assignments: dict[str, Wallpaper] = {}
    for mon, wid in profile.wallpapers.items():
        if connected_set is not None and mon not in connected_set:
            warnings.append(f"Display {mon} disconnected")
            continue
        wp = available_wallpapers.get(wid)
        if wp is None:
            warnings.append(f"Wallpaper {wid} missing")
            continue
        assignments[mon] = wp

    audio_monitor = profile.audio_monitor if profile.audio_monitor in assignments else ""
    if profile.audio_monitor and not audio_monitor:
        warnings.append(f"Audio display {profile.audio_monitor} unavailable")

    resolved_playlists: dict[str, str] = {}
    for mon, pl_name in profile.active_playlists.items():
        if connected_set is not None and mon not in connected_set:
            continue
        if pl_name not in available_playlists:
            warnings.append(f"Playlist '{pl_name}' missing")
            continue
        resolved_playlists[mon] = pl_name

    return assignments, audio_monitor, resolved_playlists, warnings
