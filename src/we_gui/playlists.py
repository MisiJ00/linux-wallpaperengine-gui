"""Pure playlist management and timed rotation selection helpers."""

from __future__ import annotations

import random

from .models import AppConfig, Playlist


def get_playlist(config: AppConfig, name: str) -> Playlist | None:
    """Return the playlist with the given name, or None."""
    for pl in config.playlists:
        if pl.name == name:
            return pl
    return None


def upsert_playlist(
    config: AppConfig,
    playlist: Playlist,
    *,
    previous_name: str | None = None,
) -> None:
    """Insert or update a playlist, updating active_playlists on rename."""
    target_name = previous_name if previous_name is not None else playlist.name
    updated = False
    for idx, existing in enumerate(config.playlists):
        if existing.name == target_name:
            config.playlists[idx] = playlist
            updated = True
            break
    if not updated:
        config.playlists.append(playlist)

    if previous_name and previous_name != playlist.name:
        for mon, active_name in list(config.active_playlists.items()):
            if active_name == previous_name:
                config.active_playlists[mon] = playlist.name


def delete_playlist(config: AppConfig, name: str) -> bool:
    """Delete a playlist and remove any active_playlists references to it."""
    before = len(config.playlists)
    config.playlists = [pl for pl in config.playlists if pl.name != name]
    for mon, active_name in list(config.active_playlists.items()):
        if active_name == name:
            del config.active_playlists[mon]
    return len(config.playlists) < before


def toggle_wallpaper_in_playlist(playlist: Playlist, wallpaper_id: str) -> bool:
    """Toggle a wallpaper ID in a playlist; return True if added, False if removed."""
    if wallpaper_id in playlist.wallpaper_ids:
        playlist.wallpaper_ids = [w for w in playlist.wallpaper_ids if w != wallpaper_id]
        return False
    playlist.wallpaper_ids.append(wallpaper_id)
    return True


def pick_next_wallpaper(
    playlist: Playlist,
    current_id: str | None,
    available_ids: set[str],
    *,
    rng: random.Random | None = None,
) -> str | None:
    """Select the next valid wallpaper ID from a playlist."""
    seen: set[str] = set()
    valid: list[str] = []
    for wid in playlist.wallpaper_ids:
        if wid in available_ids and wid not in seen:
            seen.add(wid)
            valid.append(wid)

    if not valid:
        return None

    if playlist.order == "random":
        pool = [w for w in valid if w != current_id] if len(valid) > 1 and current_id else valid
        chooser = rng if rng is not None else random
        return chooser.choice(pool)

    # Sequential wrap-around
    if current_id in valid:
        idx = valid.index(current_id)
        return valid[(idx + 1) % len(valid)]
    return valid[0]
