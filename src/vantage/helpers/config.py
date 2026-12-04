"""
General global settings setup to provide settings.data
"""
import copy
import os
from glob import glob
import json
import re
import tempfile
from datetime import datetime, timezone

from vantage.helpers.trigger_groups import normalize_trigger_groups
from vantage.helpers.raid_attendance import sanitize_attendance_alts
from vantage.helpers.quickbar_items import QUICKBAR_ITEM_KEYS
from vantage.helpers.timer_sync import sanitize_timer_sync_meta
from vantage.helpers.timer_keywords import normalize_keyword_rules
from vantage.helpers.vitals import (
    MAX_VITAL_BARS, VITALS_DEFAULTS_VERSION, default_vital_bar,
    sanitize_vital_bars)

data = {}
_filename = ''
APP_EXIT = False

QUEST_CHECKLIST_MAX_STEPS = 180
QUEST_CHECKLIST_MAX_ENTRY_BYTES = 16 * 1024
QUEST_CHECKLIST_MAX_TOTAL_BYTES = 384 * 1024


def valid_utc_timestamp(value):
    """Recognize the compact ISO-8601 UTC timestamps stored by Vantage."""
    if not isinstance(value, str) or len(value) > 40 or not value.endswith('Z'):
        return False
    try:
        parsed = datetime.fromisoformat(value[:-1] + '+00:00')
    except ValueError:
        return False
    return (
        parsed.tzinfo is not None
        and parsed.utcoffset() == timezone.utc.utcoffset(parsed)
    )


# Reset UI Layout is deliberately constrained to this presentation-only
# allowlist. Gameplay state, parsed history, profiles, alerts, timers, cached
# content, and checklist progress must never be inferred as "UI" and erased.
UI_PRESENTATION_DEFAULTS = {
    ('general', 'startup_window_state'): 'rolled',
    ('general', 'table_column_widths'): {},
    ('quickbar', 'geometry'): [10, 10, 779, 75],
    ('quickbar', 'toggled'): True,
    ('quickbar', 'auto_hide_menu'): False,
    ('quickbar', 'always_on_top'): True,
    ('quickbar', 'frameless'): True,
    ('quickbar', 'clickthrough'): False,
    ('quickbar', 'opacity'): 92,
    ('quickbar', 'collapsed'): False,
    ('quickbar', 'orientation'): 'horizontal',
    ('quickbar', 'show_header'): True,
    ('quickbar', 'show_server_tick'): True,
    ('quickbar', 'show_notification_ticker'): True,
    **{('quickbar', f'show_{key}'): True for key in QUICKBAR_ITEM_KEYS},
    ('maps', 'geometry'): [0, 0, 400, 400],
    ('maps', 'toggled'): False,
    ('maps', 'opacity'): 80,
    ('maps', 'clickthrough'): False,
    ('maps', 'auto_hide_menu'): True,
    ('maps', 'always_on_top'): True,
    ('maps', 'frameless'): True,
    ('maps', 'collapsed'): False,
    ('boats', 'geometry'): [450, 80, 400, 560],
    ('boats', 'toggled'): False,
    ('boats', 'opacity'): 94,
    ('boats', 'clickthrough'): False,
    ('boats', 'auto_hide_menu'): False,
    ('boats', 'always_on_top'): True,
    ('boats', 'frameless'): True,
    ('boats', 'collapsed'): False,
    ('spells', 'geometry'): [400, 0, 200, 400],
    ('spells', 'toggled'): False,
    ('spells', 'opacity'): 80,
    ('spells', 'clickthrough'): False,
    ('spells', 'auto_hide_menu'): True,
    ('spells', 'always_on_top'): True,
    ('spells', 'frameless'): True,
    ('spells', 'collapsed'): False,
    ('tick', 'geometry'): [420, 70, 260, 142],
    ('tick', 'toggled'): False,
    ('tick', 'opacity'): 92,
    ('tick', 'clickthrough'): False,
    ('tick', 'auto_hide_menu'): False,
    ('tick', 'always_on_top'): True,
    ('tick', 'frameless'): True,
    ('tick', 'collapsed'): False,
    ('timers', 'geometry'): [620, 0, 520, 360],
    ('timers', 'toggled'): False,
    ('timers', 'opacity'): 92,
    ('timers', 'clickthrough'): False,
    ('timers', 'auto_hide_menu'): False,
    ('timers', 'always_on_top'): True,
    ('timers', 'frameless'): True,
    ('timers', 'collapsed'): False,
    ('timers', 'compact'): False,
    ('vitals', 'geometry'): [650, 80, 560, 460],
    ('vitals', 'toggled'): False,
    ('vitals', 'opacity'): 94,
    ('vitals', 'clickthrough'): False,
    ('vitals', 'auto_hide_menu'): False,
    ('vitals', 'always_on_top'): True,
    ('vitals', 'frameless'): True,
    ('vitals', 'collapsed'): False,
    ('combat', 'geometry'): [620, 380, 520, 300],
    ('combat', 'toggled'): False,
    ('combat', 'opacity'): 94,
    ('combat', 'clickthrough'): False,
    ('combat', 'auto_hide_menu'): False,
    ('combat', 'always_on_top'): True,
    ('combat', 'frameless'): True,
    ('combat', 'collapsed'): False,
    ('random_parser', 'geometry'): [650, 410, 430, 300],
    ('random_parser', 'toggled'): False,
    ('random_parser', 'opacity'): 94,
    ('random_parser', 'clickthrough'): False,
    ('random_parser', 'auto_hide_menu'): False,
    ('random_parser', 'always_on_top'): True,
    ('random_parser', 'frameless'): True,
    ('random_parser', 'collapsed'): False,
    ('heals', 'geometry'): [560, 700, 520, 220],
    ('heals', 'toggled'): False,
    ('heals', 'opacity'): 94,
    ('heals', 'clickthrough'): False,
    ('heals', 'auto_hide_menu'): False,
    ('heals', 'always_on_top'): True,
    ('heals', 'frameless'): True,
    ('heals', 'collapsed'): False,
    ('market', 'geometry'): [180, 100, 980, 620],
    ('market', 'toggled'): False,
    ('market', 'opacity'): 100,
    ('market', 'clickthrough'): False,
    ('market', 'auto_hide_menu'): False,
    ('market', 'always_on_top'): False,
    ('market', 'frameless'): True,
    ('market', 'collapsed'): False,
    ('market', 'gear_column_widths'): {},
    ('opendkp', 'geometry'): [200, 110, 980, 620],
    ('opendkp', 'toggled'): False,
    ('opendkp', 'opacity'): 100,
    ('opendkp', 'clickthrough'): False,
    ('opendkp', 'auto_hide_menu'): False,
    ('opendkp', 'always_on_top'): False,
    ('opendkp', 'frameless'): True,
    ('opendkp', 'collapsed'): False,
    ('zones', 'geometry'): [210, 120, 900, 560],
    ('zones', 'toggled'): False,
    ('zones', 'opacity'): 100,
    ('zones', 'clickthrough'): False,
    ('zones', 'auto_hide_menu'): False,
    ('zones', 'always_on_top'): False,
    ('zones', 'frameless'): True,
    ('zones', 'collapsed'): False,
    ('zones', 'column_widths'): {},
    ('quests', 'geometry'): [230, 130, 900, 580],
    ('quests', 'toggled'): False,
    ('quests', 'opacity'): 100,
    ('quests', 'clickthrough'): False,
    ('quests', 'auto_hide_menu'): False,
    ('quests', 'always_on_top'): False,
    ('quests', 'frameless'): True,
    ('quests', 'collapsed'): False,
    ('quests', 'checklist', 'geometry'): [80, 80, 380, 480],
    ('items_notes', 'geometry'): [240, 140, 900, 570],
    ('items_notes', 'toggled'): False,
    ('items_notes', 'opacity'): 100,
    ('items_notes', 'clickthrough'): False,
    ('items_notes', 'auto_hide_menu'): False,
    ('items_notes', 'always_on_top'): False,
    ('items_notes', 'frameless'): True,
    ('items_notes', 'collapsed'): False,
    ('log_searcher', 'geometry'): [220, 120, 960, 560],
    ('log_searcher', 'toggled'): False,
    ('log_searcher', 'opacity'): 100,
    ('log_searcher', 'clickthrough'): False,
    ('log_searcher', 'auto_hide_menu'): False,
    ('log_searcher', 'always_on_top'): False,
    ('log_searcher', 'frameless'): True,
    ('log_searcher', 'collapsed'): False,
    ('vantage_ui', 'geometry'): [250, 150, 700, 540],
    ('vantage_ui', 'toggled'): False,
    ('vantage_ui', 'opacity'): 100,
    ('vantage_ui', 'clickthrough'): False,
    ('vantage_ui', 'auto_hide_menu'): False,
    ('vantage_ui', 'always_on_top'): False,
    ('vantage_ui', 'frameless'): True,
    ('vantage_ui', 'collapsed'): False,
}


def ui_presentation_snapshot():
    """Copy only explicitly allowlisted presentation values."""
    snapshot = {}
    for path in UI_PRESENTATION_DEFAULTS:
        node = data
        try:
            for key in path:
                node = node[key]
        except (KeyError, TypeError):
            node = copy.deepcopy(UI_PRESENTATION_DEFAULTS[path])
        snapshot[path] = copy.deepcopy(node)
    return snapshot


def apply_ui_presentation(values=None):
    """Apply defaults or a prior snapshot without touching any other key."""
    values = UI_PRESENTATION_DEFAULTS if values is None else values
    for path in UI_PRESENTATION_DEFAULTS:
        if path not in values:
            continue
        node = data
        for key in path[:-1]:
            child = node.get(key)
            if not isinstance(child, dict):
                child = {}
                node[key] = child
            node = child
        node[path[-1]] = copy.deepcopy(values[path])


def verify_saved_ui_presentation(expected=None):
    """Confirm the atomic save contains the requested presentation values."""
    if not _filename:
        return False
    expected = UI_PRESENTATION_DEFAULTS if expected is None else expected
    try:
        with open(_filename, encoding='utf-8') as source:
            persisted = json.load(source)
        for path in UI_PRESENTATION_DEFAULTS:
            node = persisted
            for key in path:
                node = node[key]
            if node != expected[path]:
                return False
        return True
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return False


def _bounded_int(value, default, lower, upper):
    try:
        return max(lower, min(upper, int(value)))
    except (TypeError, ValueError):
        return default


def _normalize_quest_checklist_steps(value):
    """Keep complete legacy/structured steps within a bounded config budget.

    Invalid or oversized records are discarded whole instead of being sliced
    into corrupt JSON or an incomplete quest instruction.
    """
    if not isinstance(value, list):
        return []
    normalized = []
    total_bytes = 0
    for raw in value[:QUEST_CHECKLIST_MAX_STEPS]:
        parsed = raw
        if isinstance(raw, str) and raw.lstrip().startswith('{'):
            try:
                parsed = json.loads(raw)
            except (TypeError, ValueError):
                continue
        if isinstance(parsed, dict):
            text = parsed.get('text', '')
            group = parsed.get('group', '')
            if not isinstance(text, str) or not text.strip():
                continue
            if not isinstance(group, str):
                group = ''
            try:
                depth = max(0, min(12, int(parsed.get('depth', 0))))
            except (TypeError, ValueError):
                depth = 0
            kind = 'group' if parsed.get('kind') == 'group' else 'action'
            candidate = json.dumps({
                'text': text.strip(), 'depth': depth,
                'kind': kind, 'group': group.strip(),
            }, ensure_ascii=False, separators=(',', ':'))
        elif isinstance(parsed, str):
            # Backward compatibility with plain-text checklist rows.
            candidate = parsed.strip()
            if not candidate:
                continue
        else:
            continue
        size = len(candidate.encode('utf-8'))
        if size > QUEST_CHECKLIST_MAX_ENTRY_BYTES:
            continue
        if total_bytes + size > QUEST_CHECKLIST_MAX_TOTAL_BYTES:
            break
        normalized.append(candidate)
        total_bytes += size
    return normalized

BASIC_ALERTS_VERSION = 6
BASIC_ALERTS = (
    ["Invisibility Fading", "You feel yourself starting to appear*", "00:00:00", "",
     "builtin:danger-double", "INVISIBILITY FADING", True, False, "Vantage · Basics"],
    ["Charm Break", "Your charm spell has worn off.", "00:00:00", "",
     "builtin:danger-double", "CHARM BROKEN", True, False, "Vantage · Basics"],
    ["Root Break", "Your root spell has worn off.", "00:00:00", "",
     "builtin:danger-double", "ROOT BROKEN", True, False, "Vantage · Basics"],
    ["Fear Break", "Your fear spell has worn off.", "00:00:00", "",
     "builtin:danger-double", "FEAR BROKEN", True, False, "Vantage · Basics"],
    ["Fizzle", "Your spell fizzles!", "00:00:00", "",
     "builtin:soft-tick", "FIZZLE", True, False, "Vantage · Basics"],
    ["Spell Resist", "Your target resisted*", "00:00:00", "",
     "builtin:rune-pulse", "SPELL RESISTED", True, False, "Vantage · Basics"],
    ["Mez Resist", "Your target has resisted your attempt to mesmerize it.",
     "00:00:00", "", "builtin:rune-pulse", "MEZ RESISTED", True, False,
     "Vantage · Basics"],
    ["Spell Did Not Hold", "Your spell did not take hold.", "00:00:00", "",
     "builtin:rune-pulse", "SPELL DID NOT HOLD", True, False, "Vantage · Basics"],
    ["Cast Interrupted", "Your spell is interrupted.", "00:00:00", "",
     "builtin:soft-tick", "CAST INTERRUPTED", True, False, "Vantage · Basics"],
    ["Missed Note", "You miss a note, bringing your song to a close!", "00:00:00", "",
     "builtin:soft-tick", "MISSED NOTE", True, False, "Vantage · Basics"],
    ["Mob Enraged", "* has become ENRAGED.", "00:00:00", "",
     "builtin:danger-double", "MOB ENRAGED", True, False, "Vantage · Basics"],
    ["Critical hit", "{c} scores a critical hit!", "00:00:00", "",
     "builtin:warden-bell", "CRITICAL HIT", False, False, "Vantage · Basics"],
    ["Group invitation received",
     r"^(?P<player>[A-Za-z][A-Za-z`'-]*) invites you to join a group\.$",
     "00:00:00", "", "builtin:warden-bell", "{player} invited you to a group",
     True, True, "Vantage · Basics", "Vantage · Basics", "alerts", "restart",
     "", "", "EverQuest group invitation received; client string 12280.",
     "none", 0, 0, "", "", "", "", 0, "", [],
     "{player} invited you to a group", False, "", False, "", False, "", "", False,
     "sound", "", 85, 0, "off", "", 100, 0, "off", "", 100, 0,
     "", 1.0, False, "full"],
    ["Group invitation sent",
     r"^You invite (?P<player>[A-Za-z][A-Za-z`'-]*) to join your group\.$",
     "00:00:00", "", "builtin:warden-bell", "Group invitation sent to {player}",
     True, True, "Vantage · Basics", "Vantage · Basics", "alerts", "restart",
     "", "", "EverQuest group invitation sent; client string 12273.",
     "none", 0, 0, "", "", "", "", 0, "", [],
     "Group invitation sent to {player}", False, "", False, "", False, "", "", False,
     "sound", "", 85, 0, "off", "", 100, 0, "off", "", 100, 0,
     "", 1.0, False, "full"],
    # Positional fields after source mirror CustomTrigger.to_list(). Keeping
    # them at the tail preserves old trigger rows while giving this predefined
    # P99 alert the common Sound/WAV, TTS, Off, voice, volume, pitch, and Test UI.
    ["Mob is casting", "{mob} begins to cast a spell.", "00:00:00", "",
     "builtin:warden-bell", "{mob} is casting", True, False,
     "Vantage · Basics", "Vantage · Basics", "alerts", "restart", "", "",
     "Classic P99 external cast-start line; ambiguous player-like names are ignored.",
     "none", 0, 0, "", "", "", "", 0, "", [],
     "{mob} is casting", False, "", False, "", False, "", "", False,
     "sound", "", 85, 0, "off", "", 100, 0, "off", "", 100, 0,
     "external_npc_cast", 2.0],
    ["Insufficient mana", r"^Insufficient Mana to cast this spell[!.]$",
     "00:00:00", "", "builtin:soft-tick", "Insufficient mana", True, True,
     "Vantage · Basics", "Vantage · Basics", "alerts", "restart", "", "",
     "Classic P99 client insufficient-mana system line.",
     "none", 0, 0, "", "", "", "", 0, "", [],
     "Insufficient mana", False, "", False, "", False, "", "", False,
     "sound", "", 85, 0, "off", "", 100, 0, "off", "", 100, 0,
     "", 0.75],
    ["Target too far", r"^Your target is too far away, get closer!$",
     "00:00:00", "", "builtin:soft-tick", "Target too far", True, True,
     "Vantage · Basics", "Vantage · Basics", "alerts", "restart", "", "",
     "Exact classic P99 spell range failure line.",
     "none", 0, 0, "", "", "", "", 0, "", [],
     "Target too far", False, "", False, "", False, "", "", False,
     "sound", "", 85, 0, "off", "", 100, 0, "off", "", 100, 0,
     "", 1.0],
    ["Target out of range", r"^Your target is out of range, get closer!$",
     "00:00:00", "", "builtin:soft-tick", "Target out of range", True, True,
     "Vantage · Basics", "Vantage · Basics", "alerts", "restart", "", "",
     "Exact classic P99 spell range failure line.",
     "none", 0, 0, "", "", "", "", 0, "", [],
     "Target out of range", False, "", False, "", False, "", "", False,
     "sound", "", 85, 0, "off", "", 100, 0, "off", "", 100, 0,
     "", 1.0],
    ["Cannot see target", r"^You can't see your target from here\.$",
     "00:00:00", "", "builtin:soft-tick", "Cannot see target", True, True,
     "Vantage · Basics", "Vantage · Basics", "alerts", "restart", "", "",
     "Exact classic P99 line-of-sight failure line.",
     "none", 0, 0, "", "", "", "", 0, "", [],
     "Cannot see target", False, "", False, "", False, "", "", False,
     "sound", "", 85, 0, "off", "", 100, 0, "off", "", 100, 0,
     "", 1.0],
    ["No target selected",
     r"^You must first select a target for this spell!$",
     "00:00:00", "", "builtin:soft-tick", "No target selected", True, True,
     "Vantage · Basics", "Vantage · Basics", "alerts", "restart", "", "",
     "Exact classic P99 missing-target spell failure line.",
     "none", 0, 0, "", "", "", "", 0, "", [],
     "No target selected", False, "", False, "", False, "", "", False,
     "sound", "", 85, 0, "off", "", 100, 0, "off", "", 100, 0,
     "", 1.0],
    ["Spell not recovered", r"^You haven't recovered yet\.\.\.$",
     "00:00:00", "", "builtin:soft-tick", "Spell not recovered", True, True,
     "Vantage · Basics", "Vantage · Basics", "alerts", "restart", "", "",
     "Exact classic P99 spell-recovery failure line.",
     "none", 0, 0, "", "", "", "", 0, "", [],
     "Spell not recovered", False, "", False, "", False, "", "", False,
     "sound", "", 85, 0, "off", "", 100, 0, "off", "", 100, 0,
     "", 1.0],
)


DEFAULT_NOTIFICATION_OVERLAYS = {
    "alerts": {
        "label": "Alerts",
        "type": "text",
        "enabled": True,
        "default_position": "top_center",
        "sort": "newest",
        "group_titles": False,
        "group_by_character": False,
        "max_entries": 5,
        "font_name": "Noto Sans",
        "font_size": 10,
        "font_weight": "medium",
        "font_color": "#F2EAD8",
        "shadow_color": "#000000",
        "shadow_depth": 1,
        "background_color": "#0B0D10",
        "background_opacity": 92,
        "faded_background_color": "#0B0D10",
        "faded_background_opacity": 65,
        "contrast_opacity_version": 1,
        "text_fade_seconds": 8,
        "show_timer_bar": False,
        "standardize_timer_bars": False,
        "empty_bar_color": "#171B20",
        "timer_bar_color": "#B5782F",
    },
    "timers": {
        "label": "Timer alerts",
        "type": "timer",
        "enabled": True,
        "default_position": "middle_right",
        "sort": "time_remaining",
        "group_titles": False,
        "group_by_character": False,
        "max_entries": 5,
        "font_name": "Noto Sans",
        "font_size": 10,
        "font_weight": "medium",
        "font_color": "#F2EAD8",
        "shadow_color": "#000000",
        "shadow_depth": 1,
        "background_color": "#0B0D10",
        "background_opacity": 92,
        "faded_background_color": "#0B0D10",
        "faded_background_opacity": 65,
        "contrast_opacity_version": 1,
        "text_fade_seconds": 8,
        "show_timer_bar": True,
        "standardize_timer_bars": False,
        "empty_bar_color": "#171B20",
        "timer_bar_color": "#B5782F",
    },
}


def notification_overlay_defaults(overlay_id, overlay_type="text"):
    """Return an independent normalized overlay definition."""
    overlay_type = "timer" if overlay_type == "timer" else "text"
    template_id = "timers" if overlay_type == "timer" else "alerts"
    defaults = dict(DEFAULT_NOTIFICATION_OVERLAYS[template_id])
    if overlay_id not in DEFAULT_NOTIFICATION_OVERLAYS:
        defaults["label"] = (
            "Timer overlay" if overlay_type == "timer" else "Text overlay")
    return defaults


def normalize_notification_overlays(value, seed_defaults=True):
    """Normalize overlays, optionally preserving an explicitly empty registry."""
    if not isinstance(value, dict):
        value = {}
    if not value and seed_defaults:
        value = {
            key: dict(settings)
            for key, settings in DEFAULT_NOTIFICATION_OVERLAYS.items()
        }

    normalized = {}
    for raw_id, raw_settings in value.items():
        overlay_id = str(raw_id or "").strip()
        if (not overlay_id or overlay_id == "none"
                or not isinstance(raw_settings, dict)):
            continue
        inferred_type = raw_settings.get(
            "type", "timer" if overlay_id == "timers" else "text")
        overlay_type = "timer" if inferred_type == "timer" else "text"
        settings = notification_overlay_defaults(overlay_id, overlay_type)
        settings.update(raw_settings)
        # Migrate only the former shipped default. Once versioned, a user may
        # deliberately choose any fading opacity in the editor and keep it.
        try:
            contrast_version = int(
                raw_settings.get("contrast_opacity_version", 0))
        except (TypeError, ValueError):
            contrast_version = 0
        if contrast_version < 1:
            try:
                if int(settings.get("faded_background_opacity", 35)) == 35:
                    settings["faded_background_opacity"] = 65
            except (TypeError, ValueError):
                settings["faded_background_opacity"] = 65
        settings["contrast_opacity_version"] = 1
        settings["label"] = str(
            settings.get("label") or
            overlay_id.replace("_", " ").title())[:80]
        settings["type"] = overlay_type
        settings["enabled"] = bool(settings.get("enabled", True))
        if settings.get("default_position") not in {
                "top_left", "top_center", "top_right",
                "middle_left", "middle_center", "middle_right",
                "bottom_left", "bottom_center", "bottom_right"}:
            settings["default_position"] = (
                "middle_right" if overlay_type == "timer" else "top_center")
        if settings.get("sort") not in {
                "newest", "oldest", "time_remaining", "triggered"}:
            settings["sort"] = (
                "time_remaining" if overlay_type == "timer" else "newest")
        # Keep compatibility with the first Vantage overlay implementation.
        if "newest_first" in raw_settings and "sort" not in raw_settings:
            settings["sort"] = (
                "newest" if raw_settings.get("newest_first") else "oldest")
        settings["newest_first"] = settings["sort"] == "newest"
        if settings.get("font_weight") not in {"normal", "medium", "bold"}:
            settings["font_weight"] = "medium"
        for key, lower, upper, fallback in (
                ("max_entries", 1, 20, 5),
                ("font_size", 7, 32, 10),
                ("shadow_depth", 0, 5, 1),
                ("background_opacity", 0, 100, 92),
                ("faded_background_opacity", 0, 100, 65),
                ("text_fade_seconds", 0, 300, 8)):
            try:
                settings[key] = max(
                    lower, min(upper, int(settings.get(key, fallback))))
            except (TypeError, ValueError):
                settings[key] = fallback
        for key in (
                "group_titles", "group_by_character", "show_timer_bar",
                "standardize_timer_bars"):
            settings[key] = bool(settings.get(key, False))
        normalized[overlay_id] = settings

    if not normalized and seed_defaults:
        normalized["alerts"] = dict(DEFAULT_NOTIFICATION_OVERLAYS["alerts"])
    return normalized


def load(filename):
    """
    Load json from file.

    If resulting json has 'location' declared, 'data' dict will be wiped and
    populated with the yaml at file location 'location'.
    """
    global data
    global _filename
    _filename = filename

    try:
        with open(_filename, 'r+') as f:
            data = json.loads(f.read())
    except:
        # vantage.config.json does not exist, create blank data
        data = {}


def save():
    """
    Save JSON atomically so an update or power loss cannot truncate timers.
    """
    destination = os.path.abspath(_filename)
    directory = os.path.dirname(destination)
    temporary = ''
    try:
        with tempfile.NamedTemporaryFile(
                mode='w', encoding='utf-8', newline='\n', delete=False,
                dir=directory, prefix='.vantage-config-', suffix='.tmp') as file:
            temporary = file.name
            json.dump(data, file, indent=4, sort_keys=True)
            file.write('\n')
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, destination)
    finally:
        if temporary and os.path.exists(temporary):
            try:
                os.unlink(temporary)
            except OSError:
                pass


def verify_update_checkpoint(spell_rows, timer_rows, settings_snapshot=None):
    """Confirm the next Vantage process will read the exact live state.

    Update handoff is the one place where a successful return from ``save``
    is not sufficient: the current process is about to exit. Re-open the
    durable JSON and compare the live countdown collections and, when supplied,
    the complete preferences snapshot before the updater is allowed to spawn.
    Callers restoring only the spell sidecar can retain the two-argument check.
    """
    if not _filename:
        return False
    try:
        with open(_filename, encoding='utf-8') as source:
            persisted = json.load(source)
        if not isinstance(persisted, dict):
            return False
        if settings_snapshot is not None:
            # Compare the JSON representation used by save(), including nested
            # preferences and extension keys. Serializable tuples and integer
            # keys must not fail after JSON normalizes their shape. Preserve
            # value types too: False == 0 in Python, but settings validation
            # treats a numeric replacement for a boolean as invalid.
            expected = json.loads(json.dumps(settings_snapshot))
            if json.dumps(persisted, sort_keys=True) != json.dumps(
                    expected, sort_keys=True):
                return False
        return (
            isinstance(persisted.get('spells'), dict) and
            isinstance(persisted.get('timers'), dict) and
            persisted.get('spells', {}).get('active_timer_state') ==
            spell_rows and
            persisted.get('timers', {}).get('items') == timer_rows)
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        return False


def verify_settings():
    # verify vantage.config.json contains what it should and
    # set defaults if appropriate

    # Versioned legal acceptance contains no external account or profile data.
    legal = data.get('legal', {})
    if not isinstance(legal, dict):
        legal = {}
    terms_version = legal.get('terms_version', '')
    if (not isinstance(terms_version, str) or
            not re.fullmatch(r'\d{4}-\d{2}-\d{2}\.[1-9]\d*', terms_version)):
        terms_version = ''
    accepted_at = legal.get('accepted_at', '')
    if not valid_utc_timestamp(accepted_at):
        accepted_at = ''
    data['legal'] = {
        'terms_version': terms_version,
        'accepted_at': accepted_at,
    }

    # general
    data['general'] = data.get('general', {})
    data['general']['eq_log_dir'] = get_setting(
        data['general'].get('eq_log_dir', ''),
        ''
        )
    data['general']['window_flush'] = get_setting(
        data['general'].get('window_flush', True),
        True
    )
    data['general']['startup_window_state'] = get_setting(
        data['general'].get('startup_window_state', 'rolled'),
        'rolled',
        lambda value: value in ('rolled', 'minimized', 'normal')
    )
    data['general']['maintain_desktop_shortcut'] = get_setting(
        data['general'].get('maintain_desktop_shortcut', True), True)
    if data['general'].get('update_system_version', 0) < 1:
        data['general']['update_check'] = True
        data['general']['update_system_version'] = 1
    data['general']['update_check'] = get_setting(
        data['general'].get('update_check', True), True)
    data['general']['auto_install_updates'] = get_setting(
        data['general'].get('auto_install_updates', False), False)
    try:
        data['general']['last_update_check'] = max(
            0.0, float(data['general'].get('last_update_check', 0.0)))
    except (TypeError, ValueError):
        data['general']['last_update_check'] = 0.0
    data['general']['audio_muted'] = get_setting(
        data['general'].get('audio_muted', False),
        False
    )
    data['general']['master_volume'] = _bounded_int(
        data['general'].get('master_volume', 100),
        100, 0, 100
    )
    data['general']['reduce_motion'] = get_setting(
        data['general'].get('reduce_motion', False),
        False
    )
    data['general']['log_archive_enabled'] = get_setting(
        data['general'].get('log_archive_enabled', False),
        False
    )
    data['general']['log_archive_size_mb'] = _bounded_int(
        data['general'].get('log_archive_size_mb', 100),
        100, 1, 2048
    )
    data['general']['notification_position'] = get_setting(
        data['general'].get('notification_position', 'top_right'),
        'top_right',
        lambda value: value in (
            'top_left', 'top_center', 'top_right',
            'bottom_left', 'bottom_center', 'bottom_right')
    )
    raw_table_widths = data['general'].get('table_column_widths', {})
    raw_table_widths = (
        raw_table_widths if isinstance(raw_table_widths, dict) else {})
    table_widths = {}
    for raw_key, raw_widths in raw_table_widths.items():
        key = str(raw_key or '').strip()[:192]
        if (not key or not isinstance(raw_widths, list) or
                not 1 <= len(raw_widths) <= 64):
            continue
        table_widths[key] = [
            _bounded_int(width, 80, 28, 2400)
            for width in raw_widths]
        if len(table_widths) >= 256:
            break
    data['general']['table_column_widths'] = table_widths

    # Central notification routes. The immutable catalog is shared by the
    # dispatcher, settings UI, and tests so a sound can never lose its text
    # attribution. Legacy sound-only values migrate without being discarded.
    from vantage.helpers.notification_routes import (
        NOTIFICATION_ROUTES, normalized_route_settings)
    data['sounds'] = data.get('sounds', {})
    if not isinstance(data['sounds'], dict):
        data['sounds'] = {}
    data['sounds']['starting_delivery'] = get_setting(
        data['sounds'].get('starting_delivery', 'sound'), 'sound',
        lambda value: value in ('sound', 'voice'))
    route_values = data['sounds'].get('routes', {})
    route_values = route_values if isinstance(route_values, dict) else {}
    legacy_keys = {
        'smart_timer': 'timer_default', 'raid_encounter': 'raid_encounter',
        'market_sale': 'market_sale', 'death_loop': 'safety_alert',
        'spell_fading': 'fade_sound_path',
    }
    normalized_routes = {}
    for route_key, route in NOTIFICATION_ROUTES.items():
        raw = route_values.get(route_key, {})
        if not isinstance(raw, dict):
            raw = {}
        legacy_key = legacy_keys.get(route_key)
        if legacy_key and not raw.get('sound'):
            legacy_source = (
                data.get('spells', {}) if route_key == 'spell_fading'
                else data['sounds'])
            legacy_sound = legacy_source.get(legacy_key)
            if isinstance(legacy_sound, str) and len(legacy_sound) <= 500:
                raw = dict(raw, sound=legacy_sound)
        normalized_routes[route_key] = normalized_route_settings(raw, route)
    data['sounds']['routes'] = normalized_routes
    # Read-only compatibility mirrors for older portable profiles and plugins.
    for route_key, legacy_key in (
            ('smart_timer', 'timer_default'),
            ('raid_encounter', 'raid_encounter'),
            ('market_sale', 'market_sale'),
            ('death_loop', 'safety_alert')):
        data['sounds'][legacy_key] = normalized_routes[route_key]['sound']

    # Floating, configurable launch surface for every tray command. It stays
    # interactive and never creates another normal Windows taskbar entry.
    data['quickbar'] = data.get('quickbar', {})
    data['quickbar']['geometry'] = get_setting(
        data['quickbar'].get('geometry', [10, 10, 779, 75]),
        [10, 10, 779, 75],
        lambda value: isinstance(value, list) and len(value) == 4)
    for key, default in (
            ('toggled', True), ('auto_hide_menu', False),
            ('always_on_top', True), ('frameless', True)):
        data['quickbar'][key] = get_setting(
            data['quickbar'].get(key, default), default)
    # A command surface must always accept mouse and keyboard input.
    data['quickbar']['clickthrough'] = False
    data['quickbar']['opacity'] = get_setting(
        data['quickbar'].get('opacity', 92), 92,
        lambda value: 25 <= value <= 100)
    data['quickbar']['orientation'] = get_setting(
        data['quickbar'].get('orientation', 'horizontal'), 'horizontal',
        lambda value: value in ('horizontal', 'vertical'))
    data['quickbar']['show_header'] = get_setting(
        data['quickbar'].get('show_header', True), True)
    data['quickbar']['show_server_tick'] = get_setting(
        data['quickbar'].get('show_server_tick', True), True)
    data['quickbar']['show_notification_ticker'] = get_setting(
        data['quickbar'].get('show_notification_ticker', True), True)
    for item_key in QUICKBAR_ITEM_KEYS:
        setting_key = f'show_{item_key}'
        data['quickbar'][setting_key] = get_setting(
            data['quickbar'].get(setting_key, True), True)
    # One-time repair for profiles created while the animated support icon
    # could render as an empty control inside the scaled Quick Bar. Preserve
    # later user choices after making the repaired button discoverable once.
    support_visibility_version = _bounded_int(
        data['quickbar'].get('support_visibility_version', 0), 0, 0, 1)
    if support_visibility_version < 1:
        data['quickbar']['show_support'] = True
    data['quickbar']['support_visibility_version'] = 1
    # Repair profiles created while the independent Zones button could remain
    # hidden. This is one-time; later user visibility choices are preserved.
    zones_visibility_version = _bounded_int(
        data['quickbar'].get('zones_visibility_version', 0), 0, 0, 1)
    if zones_visibility_version < 1:
        data['quickbar']['show_zones'] = True
    data['quickbar']['zones_visibility_version'] = 1
    if 'notification_overlays' in data['general']:
        data['general']['notification_overlays'] = \
            normalize_notification_overlays(
                data['general'].get('notification_overlays'),
                seed_defaults=False)
    else:
        data['general']['notification_overlays'] = \
            normalize_notification_overlays({})
    data['general']['character_profiles'] = get_setting(
        data['general'].get('character_profiles', {}), {},
        lambda value: isinstance(value, dict))

    # sharing
    data['sharing'] = data.get('sharing', {})
    data['sharing']['player_name'] = get_setting(
        data['sharing'].get('player_name', "ConfigureMe"),
        "ConfigureMe"
    )
    data['sharing']['player_name_override'] = get_setting(
        data['sharing'].get('player_name_override', False),
        False
    )
    data['sharing']['url'] = get_setting(
        data['sharing'].get('url', "ws://sheeplauncher.net:8424"),
        "ws://sheeplauncher.net:8424",
        lambda x: x.startswith('ws://')
    )
    data['sharing']['reconnect_delay'] = get_setting(
        data['sharing'].get('reconnect_delay', 5),
        5,
        lambda x: (isinstance(x, int) and x >= 1)
    )
    data['sharing']['enabled'] = get_setting(
        data['sharing'].get('enabled', False),
        False
    )
    data['sharing']['group_key'] = get_setting(
        data['sharing'].get('group_key', "public"),
        "public"
    )
    # maps
    data['maps'] = data.get('maps', {})
    data['maps']['auto_follow'] = get_setting(
        data['maps'].get('auto_follow', True),
        True
        )
    data['maps']['closest_z_alpha'] = get_setting(
        data['maps'].get('closest_z_alpha', 20),
        20,
        lambda x: (1 <= x <= 100)
        )
    data['maps']['current_z_alpha'] = get_setting(
        data['maps'].get('current_z_alpha', 100),
        100,
        lambda x: (1 <= x <= 100)
        )
    data['maps']['geometry'] = get_setting(
        data['maps'].get('geometry', [0, 0, 400, 400]),
        [0, 0, 400, 400],
        lambda x: (
            len(x) == 4 and
            isinstance(x[0], int) and
            isinstance(x[1], int) and
            isinstance(x[2], int) and
            isinstance(x[3], int)
            )
        )
    data['maps']['grid_line_width'] = get_setting(
        data['maps'].get('grid_line_width', 1),
        1,
        lambda x: (1 <= x <= 10)
        )
    data['maps']['last_zone'] = get_setting(
        data['maps'].get('last_zone', ''),
        ''
        )
    data['maps']['line_width'] = get_setting(
        data['maps'].get('line_width', 1),
        1,
        lambda x: (1 <= x <= 10)
        )
    data['maps']['other_z_alpha'] = get_setting(
        data['maps'].get('other_z_alpha', 10),
        10,
        lambda x: (1 <= x <= 100)
        )
    data['maps']['scale'] = get_setting(
        data['maps'].get('scale', 0.07),
        0.07
        )
    data['maps']['show_grid'] = get_setting(
        data['maps'].get('show_grid', True),
        True
        )
    # Older profiles can silently retain the pointer LOC switch as Off even
    # though the current default is On. Enable it once when upgrading, then
    # preserve every later explicit choice to hide pointer coordinates.
    pointer_loc_visibility_version = _bounded_int(
        data['maps'].get('pointer_loc_visibility_version', 0), 0, 0, 1)
    if pointer_loc_visibility_version < 1:
        data['maps']['show_mouse_location'] = True
    data['maps']['pointer_loc_visibility_version'] = 1
    data['maps']['show_mouse_location'] = get_setting(
        data['maps'].get('show_mouse_location', True),
        True
        )
    data['maps']['show_location_hud'] = get_setting(
        data['maps'].get('show_location_hud', True),
        True
        )
    data['maps']['show_poi'] = get_setting(
        data['maps'].get('show_poi', True),
        True
        )
    data['maps']['toggled'] = get_setting(
        data['maps'].get('toggled', True),
        True
        )
    data['maps']['use_z_layers'] = get_setting(
        data['maps'].get('use_z_layers', False),
        False
        )
    data['maps']['opacity'] = get_setting(
        data['maps'].get('opacity', 80),
        80,
        lambda x: (25 <= x <= 100)
        )
    data['maps']['color'] = data['maps'].get('color', '#000000')
    data['maps']['clickthrough'] = get_setting(
        data['maps'].get('clickthrough', False),
        False
    )
    data['maps']['auto_hide_menu'] = get_setting(
        data['maps'].get('auto_hide_menu', True),
        True
        )
    data['maps']['always_on_top'] = get_setting(
        data['maps'].get('always_on_top', True),
        True
        )
    data['maps']['frameless'] = get_setting(
        data['maps'].get('frameless', True),
        True
        )

    # spells
    data['spells'] = data.get('spells', {})
    data['spells']['casting_window_buffer'] = get_setting(
        data['spells'].get('casting_window_buffer', 1000),
        1000,
        lambda x: (1 <= x <= 4000)
        )
    custom_timers = data['spells'].get('custom_timers', [])
    if not isinstance(custom_timers, list) or not all(
            isinstance(item, list) and len(item) >= 3 and
            all(isinstance(value, str) for value in item[:3])
            for item in custom_timers):
        custom_timers = []
    for item in custom_timers:
        # Trigger rows predate the structured editor and may have travelled
        # through JSON/import tools that stored checkbox values as text.  A
        # plain ``bool("false")`` turns that explicit Off choice back on.
        # Normalize the positional enabled field before any catalog merge so
        # false remains false through save, reload, and UI reconstruction.
        if len(item) > 6:
            enabled = item[6]
            if type(enabled) is not bool:
                folded = str(enabled or '').strip().casefold()
                if folded in {'false', '0', 'off', 'no'}:
                    enabled = False
                elif folded in {'true', '1', 'on', 'yes'}:
                    enabled = True
                else:
                    enabled = True
            item[6] = enabled
        if len(item) > 8 and item[8] in (
                "Vantage · Básicos", "Vantage · Basics"):
            translated = next(
                (basic for basic in BASIC_ALERTS if basic[1] == item[1]),
                None)
            # Same-name rows are user-editable built-ins. Preserve every field
            # during catalog migrations; only translate an older differently
            # named stock row that is still identified by its pattern.
            preserve_named_custom = (
                translated and
                item[0].casefold() == translated[0].casefold())
            if translated and not preserve_named_custom:
                item[0] = translated[0]
                item[5] = translated[5]
                item[8] = translated[8]
    data['spells']['custom_timers'] = custom_timers
    data['spells']['trigger_categories'] = get_setting(
        data['spells'].get('trigger_categories', {}), {},
        lambda value: isinstance(value, dict))
    for item in custom_timers:
        category = (
            str(item[9]).strip() if len(item) > 9 and item[9] else 'Default')
        data['spells']['trigger_categories'].setdefault(category, True)
    basic_version = data['spells'].get('basic_alerts_version', 0)
    if not isinstance(basic_version, int) or basic_version < BASIC_ALERTS_VERSION:
        existing = {item[0].casefold() for item in custom_timers if item}
        custom_timers.extend(
            list(item) for item in BASIC_ALERTS
            if item[0].casefold() not in existing)
        data['spells']['basic_alerts_version'] = BASIC_ALERTS_VERSION
    normalize_trigger_groups(data['spells'])
    data['spells']['delay_self_buffs_on_zone'] = get_setting(
        data['spells'].get('delay_self_buffs_on_zone', True),
        True
        )
    data['spells']['geometry'] = get_setting(
        data['spells'].get('geometry', [400, 0, 200, 400]),
        [400, 0, 200, 400],
        lambda x: (
            len(x) == 4 and
            isinstance(x[0], int) and
            isinstance(x[1], int) and
            isinstance(x[2], int) and
            isinstance(x[3], int)
            )
        )
    data['spells']['level'] = get_setting(
        data['spells'].get('level', 1),
        1,
        lambda x: (1 <= x <= 65)
        )
    data['spells']['toggled'] = get_setting(
        data['spells'].get('toggled', True),
        True
        )
    data['spells']['use_casting_window'] = get_setting(
        data['spells'].get('use_casting_window', True),
        True
        )
    if data['spells'].get('item_click_detection_version', 0) < 1:
        data['spells']['use_item_triggers'] = True
        data['spells']['item_click_detection_version'] = 1
    data['spells']['use_item_triggers'] = get_setting(
        data['spells'].get('use_item_triggers', True), True)
    data['spells']['use_custom_triggers'] = get_setting(
        data['spells'].get('use_custom_triggers', True),
        True
        )
    data['spells']['use_secondary'] = get_setting(
        data['spells'].get('use_secondary', ["levitate"]),
        ["levitate"],
        lambda x: isinstance(x, list)
        )
    data['spells']['use_secondary_all'] = get_setting(
        data['spells'].get('use_secondary_all', False),
        False
        )
    data['spells']['opacity'] = get_setting(
        data['spells'].get('opacity', 80),
        80,
        lambda x: (25 <= x <= 100)
        )
    data['spells']['color'] = data['spells'].get('color', '#000000')
    data['spells']['clickthrough'] = get_setting(
        data['spells'].get('clickthrough', False),
        False
    )
    data['spells']['auto_hide_menu'] = get_setting(
        data['spells'].get('auto_hide_menu', True),
        True
        )
    data['spells']['always_on_top'] = get_setting(
        data['spells'].get('always_on_top', True),
        True
        )
    data['spells']['frameless'] = get_setting(
        data['spells'].get('frameless', True),
        True
        )
    data['spells']['fade_sound_enabled'] = get_setting(
        data['spells'].get('fade_sound_enabled', True), True)
    data['spells']['sounds_when_hidden'] = get_setting(
        data['spells'].get('sounds_when_hidden', True), True)
    data['spells']['fade_warning_seconds'] = get_setting(
        data['spells'].get('fade_warning_seconds', 40), 40,
        lambda x: 0 <= x <= 600)
    data['spells']['fade_voice_warning_seconds'] = _bounded_int(
        data['spells'].get('fade_voice_warning_seconds', 5), 5, 1, 600)
    data['spells']['fade_sound_volume'] = get_setting(
        data['spells'].get('fade_sound_volume', 80), 80,
        lambda x: 0 <= x <= 100)
    fade_sound_path = data['spells'].get(
        'fade_sound_path', 'builtin:soft-tick')
    # Move profiles that still use the former untouched default to the new
    # short fading click. Custom WAVs and explicit gallery choices survive.
    fade_click_version = _bounded_int(
        data['spells'].get('fade_click_version', 0), 0, 0, 1)
    if fade_click_version < 1 and fade_sound_path == 'builtin:crystal-ping':
        fade_sound_path = 'builtin:soft-tick'
    data['spells']['fade_sound_path'] = get_setting(
        fade_sound_path, 'builtin:soft-tick')
    data['spells']['fade_click_version'] = 1
    data['spells']['fade_sound_overrides'] = get_setting(
        data['spells'].get('fade_sound_overrides', {}), {},
        lambda x: isinstance(x, dict))
    data['spells']['fade_sound_muted'] = get_setting(
        data['spells'].get('fade_sound_muted', []), [],
        lambda x: isinstance(x, list))
    data['spells']['show_boat_schedules'] = get_setting(
        data['spells'].get('show_boat_schedules', False), False)
    data['spells']['boat_view_server'] = get_setting(
        data['spells'].get('boat_view_server', 'Green'), 'Green',
        lambda value: value in ('Green', 'Blue'))
    data['spells']['boat_reporter'] = str(
        data['spells'].get('boat_reporter', '') or '')[:48]
    data['spells']['bard_count_enabled'] = get_setting(
        data['spells'].get('bard_count_enabled', False), False)
    data['spells']['bard_count_overlay'] = get_setting(
        data['spells'].get('bard_count_overlay', True), True)
    data['spells']['bard_count_audio'] = get_setting(
        data['spells'].get('bard_count_audio', False), False)
    raw_audio_profiles = get_setting(
        data['spells'].get('audio_profiles', {}), {},
        lambda x: isinstance(x, dict))
    audio_profiles = {}
    for raw_key, raw_profile in raw_audio_profiles.items():
        if not isinstance(raw_profile, dict):
            continue
        legacy_parts = str(raw_key or '').split('@', 1)
        character = str(raw_profile.get(
            'character', legacy_parts[0] if legacy_parts else '')).strip()
        server = str(raw_profile.get(
            'server', legacy_parts[1] if len(legacy_parts) > 1 else '')).strip()
        if not character:
            continue
        profile_key = f'{character.casefold()}@{server.casefold()}'
        audio_profiles[profile_key] = {
            'character': character[:80],
            'server': server[:80],
            'voice_name': str(raw_profile.get('voice_name', '') or '')[:160],
            'voice_speed': _bounded_int(
                raw_profile.get('voice_speed', 0), 0, -10, 10),
            'volume': _bounded_int(
                raw_profile.get('volume', 100), 100, 0, 100),
        }
    data['spells']['audio_profiles'] = audio_profiles
    data['spells']['active_timer_state'] = get_setting(
        data['spells'].get('active_timer_state', []), [],
        lambda value: isinstance(value, list))[:512]
    data['spells']['active_timer_sync'] = sanitize_timer_sync_meta(
        data['spells'].get('active_timer_sync', {}))
    data['spells']['active_character_key'] = get_setting(
        data['spells'].get('active_character_key', ''), '',
        lambda value: isinstance(value, str))[:160]

    # Compact player or target server-tick overlay. Tick anchoring uses only
    # visible EQ log events or an explicit manual synchronization.
    data['tick'] = data.get('tick', {})
    data['tick']['geometry'] = get_setting(
        data['tick'].get('geometry', [420, 70, 260, 142]),
        [420, 70, 260, 142],
        lambda x: isinstance(x, list) and len(x) == 4)
    for key, default in (
            ('toggled', True), ('clickthrough', False),
            ('auto_hide_menu', False), ('always_on_top', True),
            ('frameless', True), ('auto_sync', True)):
        data['tick'][key] = get_setting(
            data['tick'].get(key, default), default)
    data['tick']['opacity'] = get_setting(
        data['tick'].get('opacity', 92), 92,
        lambda x: 25 <= x <= 100)
    data['tick']['mode'] = get_setting(
        data['tick'].get('mode', 'player'), 'player',
        lambda value: value in ('player', 'target'))

    # Independent Boat Schedules presentation. Arrival data and public-report
    # preferences remain owned by the existing Spells boat controller.
    data['boats'] = data.get('boats', {})
    if not isinstance(data['boats'], dict):
        data['boats'] = {}
    data['boats']['geometry'] = get_setting(
        data['boats'].get('geometry', [450, 80, 400, 560]),
        [450, 80, 400, 560],
        lambda value: (isinstance(value, list) and len(value) == 4 and
                       all(type(item) is int for item in value) and
                       value[2] > 0 and value[3] > 0))
    for key, default in (
            ('toggled', False), ('auto_hide_menu', False),
            ('always_on_top', True), ('frameless', True),
            ('collapsed', False)):
        data['boats'][key] = get_setting(
            data['boats'].get(key, default), default)
    # Server selection and manual Sync must always remain interactive.
    data['boats']['clickthrough'] = False
    data['boats']['opacity'] = get_setting(
        data['boats'].get('opacity', 94), 94,
        lambda value: 25 <= value <= 100)

    # Smart spawn timers
    data['timers'] = data.get('timers', {})
    data['timers']['items'] = get_setting(
        data['timers'].get('items', []), [],
        lambda x: isinstance(x, list))
    data['timers']['geometry'] = get_setting(
        data['timers'].get('geometry', [620, 0, 520, 360]),
        [620, 0, 520, 360],
        lambda x: isinstance(x, list) and len(x) == 4)
    data['timers']['toggled'] = get_setting(
        data['timers'].get('toggled', True), True)
    data['timers']['opacity'] = get_setting(
        data['timers'].get('opacity', 92), 92,
        lambda x: 25 <= x <= 100)
    data['timers']['clickthrough'] = get_setting(
        data['timers'].get('clickthrough', False), False)
    data['timers']['auto_hide_menu'] = get_setting(
        data['timers'].get('auto_hide_menu', False), False)
    data['timers']['always_on_top'] = get_setting(
        data['timers'].get('always_on_top', True), True)
    data['timers']['frameless'] = get_setting(
        data['timers'].get('frameless', True), True)
    data['timers']['volume'] = get_setting(
        data['timers'].get('volume', 85), 85,
        lambda x: 0 <= x <= 100)
    data['timers']['audio_muted'] = get_setting(
        data['timers'].get('audio_muted', False), False)
    data['timers']['sounds_when_hidden'] = get_setting(
        data['timers'].get('sounds_when_hidden', True), True)
    data['timers']['compact'] = get_setting(
        data['timers'].get('compact', False), False)
    data['timers']['auto_from_log'] = get_setting(
        data['timers'].get('auto_from_log', True), True)
    data['timers']['clear_after_hours'] = _bounded_int(
        data['timers'].get('clear_after_hours', 4), 4, 1, 48)
    data['timers']['view_zone'] = get_setting(
        data['timers'].get('view_zone', ''), '',
        lambda value: isinstance(value, str))
    raw_timer_watches = data['timers'].get('watch_timer_ids', [])
    if not isinstance(raw_timer_watches, list):
        raw_timer_watches = []
    timer_watches = []
    seen_timer_watches = set()
    for raw_timer_id in raw_timer_watches[:128]:
        timer_id = str(raw_timer_id or '').strip()[:96]
        if not timer_id or timer_id in seen_timer_watches:
            continue
        seen_timer_watches.add(timer_id)
        timer_watches.append(timer_id)
        if len(timer_watches) >= 64:
            break
    data['timers']['watch_timer_ids'] = timer_watches
    data['timers']['keyword_rules'] = normalize_keyword_rules(
        data['timers'].get('keyword_rules', []))
    raw_timer_instances = data['timers'].get('instances', [])
    if not isinstance(raw_timer_instances, list):
        raw_timer_instances = []
    timer_instances = []
    seen_timer_instances = set()
    for raw_instance in raw_timer_instances[:16]:
        raw_id = (
            raw_instance.get('id') if isinstance(raw_instance, dict)
            else raw_instance)
        instance_id = str(raw_id or '').strip().lower()
        if (not re.fullmatch(r'[a-z0-9]{6,24}', instance_id)
                or instance_id in seen_timer_instances):
            continue
        seen_timer_instances.add(instance_id)
        timer_instances.append({'id': instance_id})
        section_key = f'timer_view_{instance_id}'
        section = data.get(section_key, {})
        if not isinstance(section, dict):
            section = {}
        section['geometry'] = get_setting(
            section.get('geometry', [650, 30, 520, 360]),
            [650, 30, 520, 360],
            lambda value: isinstance(value, list) and len(value) == 4)
        for key, default in (
                ('toggled', True), ('clickthrough', False),
                ('auto_hide_menu', False), ('always_on_top', True),
                ('frameless', True), ('collapsed', False),
                ('compact', False)):
            section[key] = get_setting(section.get(key, default), default)
        section['opacity'] = get_setting(
            section.get('opacity', 92), 92,
            lambda value: isinstance(value, (int, float)) and
            not isinstance(value, bool) and 25 <= value <= 100)
        section['view_zone'] = get_setting(
            section.get('view_zone', ''), '',
            lambda value: isinstance(value, str))[:160]
        raw_watches = section.get('watch_timer_ids', [])
        if not isinstance(raw_watches, list):
            raw_watches = []
        watches = []
        seen_watches = set()
        for raw_timer_id in raw_watches[:128]:
            timer_id = str(raw_timer_id or '').strip()[:96]
            if not timer_id or timer_id in seen_watches:
                continue
            seen_watches.add(timer_id)
            watches.append(timer_id)
            if len(watches) >= 64:
                break
        section['watch_timer_ids'] = watches
        data[section_key] = section
    data['timers']['instances'] = timer_instances
    data['timers']['seen_share_ids'] = get_setting(
        data['timers'].get('seen_share_ids', []), [],
        lambda value: isinstance(value, list))
    data['timers']['seen_share_ids'] = [
        str(value) for value in data['timers']['seen_share_ids']
        if re.fullmatch(r'[A-Za-z0-9_-]{6,16}', str(value or ''))][-256:]
    try:
        data['timers']['last_session_closed_at'] = max(
            0.0, float(data['timers'].get(
                'last_session_closed_at', 0.0)))
    except (TypeError, ValueError):
        data['timers']['last_session_closed_at'] = 0.0
    data['timers']['encounter_events_enabled'] = get_setting(
        data['timers'].get('encounter_events_enabled', True), True)
    data['timers']['encounter_sound_enabled'] = get_setting(
        data['timers'].get('encounter_sound_enabled', False), False)
    data['timers'].pop('afk_attacked_enabled', None)
    data['timers']['death_loop_enabled'] = get_setting(
        data['timers'].get('death_loop_enabled', True), True)
    data['timers'].pop('safety_sound_enabled', None)
    data['timers']['death_loop_deaths'] = _bounded_int(
        data['timers'].get('death_loop_deaths', 4), 4, 2, 20)
    data['timers']['death_loop_seconds'] = _bounded_int(
        data['timers'].get('death_loop_seconds', 120), 120, 30, 600)

    # Read-only pixel Vitals Monitor. Runtime readings and crossing state are
    # intentionally not persisted; only calibration and notification rules
    # survive restarts.
    raw_vitals = data.get('vitals', {})
    data['vitals'] = raw_vitals if isinstance(raw_vitals, dict) else {}
    data['vitals']['geometry'] = get_setting(
        data['vitals'].get('geometry', [650, 80, 560, 460]),
        [650, 80, 560, 460],
        lambda value: isinstance(value, list) and len(value) == 4 and
        all(isinstance(item, int) and not isinstance(item, bool)
            for item in value))
    for key, default in (
            ('toggled', False), ('clickthrough', False),
            ('auto_hide_menu', False), ('always_on_top', True),
            ('frameless', True), ('collapsed', False),
            ('sounds_when_hidden', True)):
        data['vitals'][key] = get_setting(
            data['vitals'].get(key, default), default,
            lambda value: isinstance(value, bool))
    data['vitals']['opacity'] = _bounded_int(
        data['vitals'].get('opacity', 94), 94, 25, 100)
    data['vitals']['poll_ms'] = _bounded_int(
        data['vitals'].get('poll_ms', 500), 500, 200, 5000)
    raw_vital_bars = data['vitals'].get('bars')
    data['vitals']['bars'] = sanitize_vital_bars(raw_vital_bars)
    try:
        vital_defaults_version = int(
            data['vitals'].get('defaults_version', 0))
    except (TypeError, ValueError):
        vital_defaults_version = 0
    # The target bar was added after the original three defaults. Seed it once
    # for existing profiles, then remember the migration so an intentional
    # later removal stays removed.
    if (vital_defaults_version < VITALS_DEFAULTS_VERSION and
            not any(bar['type'] == 'target_hp'
                    for bar in data['vitals']['bars']) and
            len(data['vitals']['bars']) < MAX_VITAL_BARS):
        data['vitals']['bars'].append(default_vital_bar(
            'target-hp', 'Target / Mob HP', 'target_hp'))
    data['vitals']['defaults_version'] = VITALS_DEFAULTS_VERSION

    # Multi-view combat parser workspace.
    data['combat'] = data.get('combat', {})
    data['combat']['geometry'] = get_setting(
        data['combat'].get('geometry', [620, 380, 520, 300]),
        [620, 380, 520, 300],
        lambda x: isinstance(x, list) and len(x) == 4)
    for key, default in (
        ('toggled', False), ('clickthrough', False),
        ('auto_hide_menu', False), ('always_on_top', True),
        ('frameless', True)):
        data['combat'][key] = get_setting(data['combat'].get(key, default), default)
    data['combat']['opacity'] = get_setting(
        data['combat'].get('opacity', 94), 94,
        lambda x: 25 <= x <= 100)
    data['combat']['encounter_timeout'] = get_setting(
        data['combat'].get('encounter_timeout', 12), 12,
        lambda x: 3 <= x <= 120)
    data['combat']['history_limit'] = get_setting(
        data['combat'].get('history_limit', 250), 250,
        lambda x: 25 <= x <= 1000)
    chat_time_filter = data['combat'].get('chat_time_filter', 'all')
    if isinstance(chat_time_filter, str) and chat_time_filter.isdigit():
        chat_time_filter = int(chat_time_filter)
    if chat_time_filter not in {
            'all', 'clear', 900, 1800, 3600, 7200, 14400, 28800, 86400}:
        chat_time_filter = 'all'
    data['combat']['chat_time_filter'] = chat_time_filter

    # Standalone zero-based EQ /random scoreboard.
    data['random_parser'] = data.get('random_parser', {})
    if not isinstance(data['random_parser'], dict):
        data['random_parser'] = {}
    data['random_parser']['geometry'] = get_setting(
        data['random_parser'].get('geometry', [650, 410, 430, 300]),
        [650, 410, 430, 300],
        lambda value: (
            isinstance(value, list) and len(value) == 4 and
            all(isinstance(item, int) for item in value) and
            value[2] > 0 and value[3] > 0))
    for key, default in (
            ('toggled', False), ('clickthrough', False),
            ('auto_hide_menu', False), ('always_on_top', True),
            ('frameless', True), ('collapsed', False)):
        data['random_parser'][key] = get_setting(
            data['random_parser'].get(key, default), default)
    data['random_parser']['clickthrough'] = False
    data['random_parser']['opacity'] = get_setting(
        data['random_parser'].get('opacity', 94), 94,
        lambda value: 25 <= value <= 100)
    export_defaults = {
        'output_channel': '', 'separator': ' | ', 'top_players': 10,
        'show_opponent': True, 'show_damage': True,
        'show_percentage': True, 'show_dps': True, 'show_sdps': True,
        'append_dps_label': False, 'plain_show_type': False,
        'plain_show_crit': False, 'plain_show_accuracy': False,
        'html_truncate': False, 'html_font_size': 'small',
        'html_theme': 'dark',
    }
    raw_export = data['combat'].get('export_options', {})
    if not isinstance(raw_export, dict):
        raw_export = {}
    export_options = dict(export_defaults)
    export_options.update(raw_export)
    export_options['output_channel'] = str(
        export_options.get('output_channel', ''))[:40].strip()
    export_options['separator'] = str(
        export_options.get('separator', ' | ') or ' | ')[:20]
    export_options['top_players'] = _bounded_int(
        export_options.get('top_players', 10), 10, 0, 100)
    for key in (
            'show_opponent', 'show_damage', 'show_percentage', 'show_dps',
            'show_sdps', 'append_dps_label', 'plain_show_type',
            'plain_show_crit', 'plain_show_accuracy', 'html_truncate'):
        export_options[key] = bool(export_options.get(key, export_defaults[key]))
    if export_options.get('html_font_size') not in {'small', 'medium', 'large'}:
        export_options['html_font_size'] = 'small'
    if export_options.get('html_theme') not in {'dark', 'neutral', 'slate'}:
        export_options['html_theme'] = 'dark'
    data['combat']['export_options'] = export_options
    data['combat']['merge_pets'] = get_setting(
        data['combat'].get('merge_pets', True), True)
    data['combat']['parser_diagnostics_enabled'] = get_setting(
        data['combat'].get('parser_diagnostics_enabled', False), False)
    data['combat']['pet_links'] = get_setting(
        data['combat'].get('pet_links', {}), {},
        lambda x: isinstance(x, dict) and all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in x.items()))
    data['combat']['live_overlay_enabled'] = get_setting(
        data['combat'].get('live_overlay_enabled', False), False)
    data['combat']['live_overlay_id'] = get_setting(
        data['combat'].get('live_overlay_id', 'alerts'), 'alerts')
    data['combat']['live_overlay_rows'] = get_setting(
        data['combat'].get('live_overlay_rows', 6), 6,
        lambda x: 1 <= x <= 12)
    data['combat']['secondary_overlay_enabled'] = get_setting(
        data['combat'].get('secondary_overlay_enabled', False), False)
    data['combat']['secondary_overlay_id'] = get_setting(
        data['combat'].get('secondary_overlay_id', 'alerts'), 'alerts')
    data['combat']['secondary_overlay_rows'] = get_setting(
        data['combat'].get('secondary_overlay_rows', 3), 3,
        lambda x: 1 <= x <= 12)
    data['combat']['tanking_overlay_enabled'] = get_setting(
        data['combat'].get('tanking_overlay_enabled', False), False)
    data['combat']['tanking_overlay_id'] = get_setting(
        data['combat'].get('tanking_overlay_id', 'alerts'), 'alerts')
    data['combat']['tanking_overlay_rows'] = get_setting(
        data['combat'].get('tanking_overlay_rows', 5), 5,
        lambda x: 1 <= x <= 12)
    saved_searches = data['combat'].get('saved_searches', [])
    if not isinstance(saved_searches, list):
        saved_searches = []
    data['combat']['saved_searches'] = [
        {
            'name': str(item.get('name', '')).strip()[:80],
            'query': str(item.get('query', '')).strip()[:500],
            'regex': bool(item.get('regex', False)),
            'reverse': bool(item.get('reverse', True)),
            'fight_only': bool(item.get('fight_only', False)),
            'hours': _bounded_int(item.get('hours', 0), 0, 0, 24 * 3650),
            'limit': _bounded_int(item.get('limit', 1500), 1500, 1, 20000),
        }
        for item in saved_searches if isinstance(item, dict)
        and str(item.get('name', '')).strip()
        and str(item.get('query', '')).strip()]
    data['combat']['threat'] = get_setting(
        data['combat'].get('threat', {}), {},
        lambda x: isinstance(x, dict))
    threat = data['combat']['threat']
    threat['enabled'] = get_setting(
        threat.get('enabled', True), True)
    threat['same_type_main_rate'] = get_setting(
        threat.get('same_type_main_rate', 55), 55,
        lambda x: 5 <= x <= 95)
    for hand, default_name in (
            ('main_hand', 'Main hand'), ('off_hand', 'Off hand')):
        weapon = get_setting(
            threat.get(hand, {}), {}, lambda x: isinstance(x, dict))
        weapon['name'] = get_setting(
            weapon.get('name', default_name), default_name)
        weapon['type'] = get_setting(
            weapon.get('type', 'none'), 'none',
            lambda x: x in (
                '1hs', '1hp', '1hb', '2hs', '2hp', '2hb',
                'h2h', 'shield', 'none'))
        for field in ('damage', 'delay', 'damage_bonus'):
            weapon[field] = get_setting(
                weapon.get(field, 0), 0,
                lambda x: 0 <= x <= 1000)
        weapon['proc_threat'] = get_setting(
            weapon.get('proc_threat', 0), 0,
            lambda x: -100000 <= x <= 100000)
        weapon['proc_landed'] = get_setting(
            weapon.get('proc_landed', ''), '')
        weapon['proc_resisted'] = get_setting(
            weapon.get('proc_resisted', ''), '')
        threat[hand] = weapon

    # Complete Heal rotation monitor.
    data['heals'] = data.get('heals', {})
    data['heals']['geometry'] = get_setting(
        data['heals'].get('geometry', [560, 700, 520, 220]),
        [560, 700, 520, 220],
        lambda x: isinstance(x, list) and len(x) == 4)
    for key, default in (
        ('toggled', False), ('clickthrough', False),
        ('auto_hide_menu', False), ('always_on_top', True),
        ('frameless', True), ('enabled', True), ('notify_turn', True),
        ('overlay_enabled', False)):
        data['heals'][key] = get_setting(
            data['heals'].get(key, default), default)
    data['heals']['opacity'] = get_setting(
        data['heals'].get('opacity', 94), 94,
        lambda x: 25 <= x <= 100)
    data['heals']['interval'] = get_setting(
        data['heals'].get('interval', 3), 3,
        lambda x: 1 <= x <= 9)
    data['heals']['cast_seconds'] = get_setting(
        data['heals'].get('cast_seconds', 10), 10,
        lambda x: 1 <= x <= 20)
    data['heals']['hotkey_format'] = get_setting(
        data['heals'].get('hotkey_format', '### - CH - tankname'),
        '### - CH - tankname',
        lambda x: '###' in x and 'tankname' in x.casefold())
    data['heals']['own_marker'] = get_setting(
        data['heals'].get('own_marker', ''), '')
    data['heals']['overlay_opacity'] = get_setting(
        data['heals'].get('overlay_opacity', 94), 94,
        lambda x: 25 <= x <= 100)
    data['heals']['overlay_position'] = get_setting(
        data['heals'].get('overlay_position', [580, 460]), [580, 460],
        lambda x: len(x) == 2 and all(type(v) is int for v in x))

    # Native view over PigParse's public Green or Blue market data.
    data['market'] = data.get('market', {})
    data['market']['server'] = get_setting(
        str(data['market'].get('server', 'Green')).title(), 'Green',
        lambda value: value in ('Green', 'Blue'))
    data['market']['geometry'] = get_setting(
        data['market'].get('geometry', [180, 100, 980, 620]),
        [180, 100, 980, 620],
        lambda x: isinstance(x, list) and len(x) == 4)
    for key, default in (
        ('toggled', False), ('clickthrough', False),
        ('auto_hide_menu', False), ('always_on_top', False),
        ('frameless', True)):
        data['market'][key] = get_setting(data['market'].get(key, default), default)
    # Search and filters must always receive pointer and keyboard input.
    data['market']['clickthrough'] = False
    data['market']['opacity'] = get_setting(
        data['market'].get('opacity', 100), 100,
        lambda x: 40 <= x <= 100)
    data['market']['refresh_minutes'] = get_setting(
        data['market'].get('refresh_minutes', 10), 10,
        lambda x: 10 <= x <= 120)
    data['market']['auto_consider_lookup'] = get_setting(
        data['market'].get('auto_consider_lookup', False), False)
    data['market']['live_alerts_enabled'] = get_setting(
        data['market'].get('live_alerts_enabled', True), True)
    data['market']['auction_hotbar_page'] = _bounded_int(
        data['market'].get('auction_hotbar_page', 1), 1, 1, 10)
    data['market']['auction_hotbar_button'] = _bounded_int(
        data['market'].get('auction_hotbar_button', 1), 1, 1, 10)
    data['market'].pop('live_alert_sound_enabled', None)
    raw_live_watches = get_setting(
        data['market'].get('live_watch_items', []), [],
        lambda value: isinstance(value, list))
    live_watches = []
    for raw_watch in raw_live_watches:
        watch = str(raw_watch or '').strip()[:96]
        if watch and watch.casefold() not in {
                item.casefold() for item in live_watches}:
            live_watches.append(watch)
    data['market']['live_watch_items'] = live_watches[:64]
    data['market']['inventory_file'] = get_setting(
        data['market'].get('inventory_file', ''), '',
        lambda x: isinstance(x, str))
    raw_market_widths = data['market'].get('gear_column_widths', {})
    if not isinstance(raw_market_widths, dict):
        raw_market_widths = {}
    market_column_keys = {
        'name', 'effects', 'price', 'selected', 'ac', 'hp', 'mana',
        'astr', 'asta', 'adex', 'aagi', 'aint', 'awis', 'acha'}
    data['market']['gear_column_widths'] = {
        key: _bounded_int(width, 60, 38, 640)
        for key, width in raw_market_widths.items()
        if key in market_column_keys}

    # Generic OpenDKP profiles. Each guild keeps its own selected character,
    # username, and auction watchlist; secrets remain in Windows Credential
    # Manager and must never enter this JSON file.
    data['opendkp'] = data.get('opendkp', {})
    if not isinstance(data['opendkp'], dict):
        data['opendkp'] = {}
    data['opendkp']['geometry'] = get_setting(
        data['opendkp'].get('geometry', [200, 110, 980, 620]),
        [200, 110, 980, 620],
        lambda value: (isinstance(value, list) and len(value) == 4 and
                       all(isinstance(item, int) for item in value) and
                       value[2] > 0 and value[3] > 0))
    for key, default in (
            ('toggled', False), ('clickthrough', False),
            ('auto_hide_menu', False), ('always_on_top', False),
            ('frameless', True)):
        data['opendkp'][key] = get_setting(
            data['opendkp'].get(key, default), default)
    data['opendkp']['clickthrough'] = False
    data['opendkp']['opacity'] = get_setting(
        data['opendkp'].get('opacity', 100), 100,
        lambda value: 40 <= value <= 100)
    raw_tick_phrases = data['opendkp'].get(
        'raid_tick_phrases', ['RAID TICK'])
    if not isinstance(raw_tick_phrases, list):
        raw_tick_phrases = []
    tick_phrases = []
    for raw_phrase in raw_tick_phrases:
        phrase = ' '.join(str(raw_phrase or '').split())[:96]
        if (phrase and phrase.casefold() not in {
                value.casefold() for value in tick_phrases}):
            tick_phrases.append(phrase)
    data['opendkp']['raid_tick_phrases'] = (
        tick_phrases[:16] or ['RAID TICK'])
    raw_profiles = data['opendkp'].get('guilds', [])
    raw_profiles = raw_profiles if isinstance(raw_profiles, list) else []
    guilds = []
    known_slugs = set()
    for raw_profile in raw_profiles:
        if not isinstance(raw_profile, dict):
            continue
        slug = str(raw_profile.get('slug') or '').strip().casefold()[:63]
        if (slug in known_slugs or not re.fullmatch(
                r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', slug)):
            continue
        known_slugs.add(slug)
        watches = []
        raw_watches = raw_profile.get('watch_items', [])
        if isinstance(raw_watches, list):
            for raw_watch in raw_watches:
                watch = ' '.join(str(raw_watch or '').split())[:96]
                if watch and watch.casefold() not in {
                        value.casefold() for value in watches}:
                    watches.append(watch)
        guilds.append({
            'slug': slug,
            'name': ' '.join(str(raw_profile.get('name') or slug).split())[:120],
            'url': f'https://{slug}.opendkp.com',
            'character_id': _bounded_int(
                raw_profile.get('character_id', 0), 0, 0, 2147483647),
            'character_name': ' '.join(str(
                raw_profile.get('character_name') or '').split())[:80],
            'username': ' '.join(str(
                raw_profile.get('username') or '').split())[:160],
            'watch_items': watches[:64],
            'attendance_alts': sanitize_attendance_alts(raw_profile.get('attendance_alts', [])),
            'attendance_include_alts': bool(raw_profile.get('attendance_include_alts', True)),
        })
    data['opendkp']['guilds'] = guilds[:12]
    active_guild = str(
        data['opendkp'].get('active_guild') or '').strip().casefold()
    data['opendkp']['active_guild'] = (
        active_guild if active_guild in known_slugs else '')
    raw_sheets = data['opendkp'].get('sheets', [])
    raw_sheets = raw_sheets if isinstance(raw_sheets, list) else []
    sheets = []
    known_sheet_ids = set()
    for raw_sheet in raw_sheets:
        if not isinstance(raw_sheet, dict):
            continue
        sheet_id = str(raw_sheet.get('id') or '').strip().casefold()
        name = ' '.join(str(raw_sheet.get('name') or '').split())[:120]
        url = str(raw_sheet.get('url') or '').strip()[:2048]
        if (sheet_id in known_sheet_ids or
                not re.fullmatch(r'[0-9a-f]{32}', sheet_id) or not name or
                not re.match(
                    r'^https://docs\.google\.com/spreadsheets/', url,
                    re.IGNORECASE)):
            continue
        known_sheet_ids.add(sheet_id)
        sheets.append({'id': sheet_id, 'name': name, 'url': url})
    data['opendkp']['sheets'] = sheets[:24]
    known_sheet_ids = {
        sheet['id'] for sheet in data['opendkp']['sheets']}
    active_sheet = str(
        data['opendkp'].get('active_sheet') or '').strip().casefold()
    data['opendkp']['active_sheet'] = (
        active_sheet if active_sheet in known_sheet_ids else '')

    # Independent Project 1999 zone browser. Preserve the legacy Market tab's
    # last selection once when an existing profile is upgraded.
    data['zones'] = data.get('zones', {})
    if not isinstance(data['zones'], dict):
        data['zones'] = {}
    data['zones']['geometry'] = get_setting(
        data['zones'].get('geometry', [210, 120, 900, 560]),
        [210, 120, 900, 560],
        lambda value: isinstance(value, list) and len(value) == 4)
    for key, default in (
            ('toggled', False), ('clickthrough', False),
            ('auto_hide_menu', False), ('always_on_top', False),
            ('frameless', True)):
        data['zones'][key] = get_setting(data['zones'].get(key, default), default)
    data['zones']['clickthrough'] = False
    data['zones']['opacity'] = get_setting(
        data['zones'].get('opacity', 100), 100,
        lambda value: 40 <= value <= 100)
    data['zones']['last_zone'] = get_setting(
        data['zones'].get(
            'last_zone', data['market'].get('zone_explorer_last', '')), '',
        lambda value: isinstance(value, str))
    raw_zone_widths = data['zones'].get('column_widths', {})
    if not isinstance(raw_zone_widths, dict):
        raw_zone_widths = {}
    zone_width_defaults = {
        'items': (320, 240),
        'mobs': (220, 65, 90, 105, 280, 180),
        'nameds': (220, 65, 90, 105, 280, 180),
        'all_mobs': (220, 65, 90, 105, 280, 220),
    }
    # Validate each table independently. A damaged width list for one tab must
    # never discard the user's valid layout for either of the other tabs.
    data['zones']['column_widths'] = {
        table_key: [
            _bounded_int(width, defaults[index], 38, 1200)
            for index, width in enumerate(raw_zone_widths[table_key])]
        for table_key, defaults in zone_width_defaults.items()
        if (isinstance(raw_zone_widths.get(table_key), list) and
            len(raw_zone_widths[table_key]) == len(defaults))
    }

    # Quest catalog data is cached separately on demand. Only the window and
    # active floating-checklist state live in the durable user configuration.
    data['quests'] = data.get('quests', {})
    if not isinstance(data['quests'], dict):
        data['quests'] = {}
    data['quests']['geometry'] = get_setting(
        data['quests'].get('geometry', [230, 130, 900, 580]),
        [230, 130, 900, 580],
        lambda value: (isinstance(value, list) and len(value) == 4 and
                       all(isinstance(item, int) for item in value) and
                       value[2] > 0 and value[3] > 0))
    for key, default in (
            ('toggled', False), ('clickthrough', False),
            ('auto_hide_menu', False), ('always_on_top', False),
            ('frameless', True)):
        data['quests'][key] = get_setting(
            data['quests'].get(key, default), default)
    data['quests']['clickthrough'] = False
    data['quests']['opacity'] = get_setting(
        data['quests'].get('opacity', 100), 100,
        lambda value: 40 <= value <= 100)
    checklist = data['quests'].get('checklist', {})
    if not isinstance(checklist, dict):
        checklist = {}
    checklist['title'] = get_setting(checklist.get('title', ''), '')[:512]
    checklist['steps'] = _normalize_quest_checklist_steps(
        checklist.get('steps', []))
    checklist['checked'] = get_setting(
        checklist.get('checked', []), [], lambda value: isinstance(value, list))
    checklist['checked'] = [key for key in checklist['checked']
                            if isinstance(key, str) and 0 < len(key) <= 64][
                                :QUEST_CHECKLIST_MAX_STEPS]
    checklist['geometry'] = get_setting(
        checklist.get('geometry', [80, 80, 380, 480]),
        [80, 80, 380, 480],
        lambda value: (isinstance(value, list) and len(value) == 4 and
                       all(isinstance(item, int) for item in value) and
                       value[2] > 0 and value[3] > 0))
    data['quests']['checklist'] = checklist

    # Item snapshots and notes live in their own atomic profile file. Only
    # presentation belongs in the shared settings document.
    data['items_notes'] = data.get('items_notes', {})
    if not isinstance(data['items_notes'], dict):
        data['items_notes'] = {}
    data['items_notes']['geometry'] = get_setting(
        data['items_notes'].get('geometry', [240, 140, 900, 570]),
        [240, 140, 900, 570],
        lambda value: (isinstance(value, list) and len(value) == 4 and
                       all(isinstance(item, int) for item in value) and
                       value[2] > 0 and value[3] > 0))
    for key, default in (
            ('toggled', False), ('clickthrough', False),
            ('auto_hide_menu', False), ('always_on_top', False),
            ('frameless', True)):
        data['items_notes'][key] = get_setting(
            data['items_notes'].get(key, default), default)
    data['items_notes']['clickthrough'] = False
    data['items_notes']['opacity'] = get_setting(
        data['items_notes'].get('opacity', 100), 100,
        lambda value: 40 <= value <= 100)

    # Local cached search across every linked EQ log. The SQLite cache itself
    # is machine-local; only this window's presentation can enter Device Sync.
    data['log_searcher'] = data.get('log_searcher', {})
    if not isinstance(data['log_searcher'], dict):
        data['log_searcher'] = {}
    data['log_searcher']['geometry'] = get_setting(
        data['log_searcher'].get('geometry', [220, 120, 960, 560]),
        [220, 120, 960, 560],
        lambda value: (isinstance(value, list) and len(value) == 4 and
                       all(isinstance(item, int) for item in value) and
                       value[2] > 0 and value[3] > 0))
    for key, default in (
            ('toggled', False), ('clickthrough', False),
            ('auto_hide_menu', False), ('always_on_top', False),
            ('frameless', True)):
        data['log_searcher'][key] = get_setting(
            data['log_searcher'].get(key, default), default)
    data['log_searcher']['clickthrough'] = False
    data['log_searcher']['opacity'] = get_setting(
        data['log_searcher'].get('opacity', 100), 100,
        lambda value: 40 <= value <= 100)

    # Optional VantageUI management. The user-selected EQ root and opt-in
    # automatic update preference are content, not presentation reset state.
    data['vantage_ui'] = data.get('vantage_ui', {})
    if not isinstance(data['vantage_ui'], dict):
        data['vantage_ui'] = {}
    data['vantage_ui']['geometry'] = get_setting(
        data['vantage_ui'].get('geometry', [250, 150, 700, 540]),
        [250, 150, 700, 540],
        lambda value: (isinstance(value, list) and len(value) == 4 and
                       all(isinstance(item, int) for item in value) and
                       value[2] > 0 and value[3] > 0))
    for key, default in (
            ('toggled', False), ('clickthrough', False),
            ('auto_hide_menu', False), ('always_on_top', False),
            ('frameless', True)):
        data['vantage_ui'][key] = get_setting(
            data['vantage_ui'].get(key, default), default)
    data['vantage_ui']['clickthrough'] = False
    data['vantage_ui']['opacity'] = get_setting(
        data['vantage_ui'].get('opacity', 100), 100,
        lambda value: 40 <= value <= 100)
    data['vantage_ui']['eq_dir'] = get_setting(
        data['vantage_ui'].get(
            'eq_dir', r'C:\Program Files (x86)\Sony\EverQuest'),
        r'C:\Program Files (x86)\Sony\EverQuest')
    data['vantage_ui']['auto_update'] = get_setting(
        data['vantage_ui'].get('auto_update', False), False)
    data['vantage_ui']['auto_apply_profiles'] = get_setting(
        data['vantage_ui'].get('auto_apply_profiles', True), True)
    data['vantage_ui']['layout_source'] = get_setting(
        data['vantage_ui'].get('layout_source', ''), '',
        lambda value: len(value) <= 240 and
        (not value or (value.startswith('UI_') and value.endswith('.ini') and
                       '/' not in value and '\\' not in value)))
    pending_profile_sync = data['vantage_ui'].get('pending_profile_sync', {})
    if not isinstance(pending_profile_sync, dict):
        pending_profile_sync = {}
    pending_root = str(pending_profile_sync.get('eq_root') or '')
    pending_skin = str(pending_profile_sync.get('skin_folder') or '')
    if (not pending_root or
            not re.fullmatch(r'VantageUI-v\d+\.\d+\.\d+', pending_skin)):
        pending_profile_sync = {}
    else:
        pending_profile_sync = {
            'eq_root': pending_root, 'skin_folder': pending_skin}
    data['vantage_ui']['pending_profile_sync'] = pending_profile_sync

    # Private mobile companion and local, read-only EverQuest view.  The LAN
    # credential is deliberately persisted so an installed Home Screen app can
    # reconnect.  host_id is a separate, non-secret mDNS identity and must
    # never be accepted as a pairing credential.
    data['mobile'] = data.get('mobile', {})
    if not isinstance(data['mobile'], dict):
        data['mobile'] = {}
    data['mobile']['eq_executable'] = get_setting(
        data['mobile'].get('eq_executable', ''), '')
    data['mobile']['game_fps'] = get_setting(
        data['mobile'].get('game_fps', 5), 5,
        lambda x: x in (2, 5, 10))
    data['mobile']['game_image_quality'] = get_setting(
        data['mobile'].get('game_image_quality', 'hd'), 'hd',
        lambda x: x in ('efficient', 'hd', 'native'))
    data['mobile']['game_enabled'] = get_setting(
        data['mobile'].get('game_enabled', True), True)
    data['mobile']['auto_start'] = get_setting(
        data['mobile'].get('auto_start', False), False)
    mobile_token = str(data['mobile'].get('lan_token') or '')
    data['mobile']['lan_token'] = (
        mobile_token if re.fullmatch(r'[A-Za-z0-9_-]{43}', mobile_token)
        else '')
    mobile_host_id = str(data['mobile'].get('host_id') or '')
    data['mobile']['host_id'] = (
        mobile_host_id if re.fullmatch(r'[a-f0-9]{10}', mobile_host_id)
        else '')
    data['mobile']['preferred_port'] = get_setting(
        data['mobile'].get('preferred_port', 8765), 8765,
        lambda value: 1024 <= value <= 65535)

    # Account-free multi-PC sync. Device identity, group key and transport API
    # stay local; only Vantage's allowlisted snapshot enters the shared folder.
    data['device_sync'] = data.get('device_sync', {})
    if not isinstance(data['device_sync'], dict):
        data['device_sync'] = {}
    for key, default in (
            ('enabled', False), ('sync_settings', True),
            ('sync_layout', True), ('sync_timers', True),
            ('sync_active_spells', True),
            ('sync_items_notes', True),
            ('sync_hotbuttons', True)):
        data['device_sync'][key] = get_setting(
            data['device_sync'].get(key, default), default)
    device_name = ' '.join(str(
        data['device_sync'].get('device_name') or '').split())[:80]
    data['device_sync']['device_name'] = device_name
    group_id = str(data['device_sync'].get('group_id') or '').lower()
    data['device_sync']['group_id'] = (
        group_id if re.fullmatch(r'[a-f0-9]{24}', group_id) else '')
    group_secret = str(data['device_sync'].get('group_secret') or '')
    data['device_sync']['group_secret'] = (
        group_secret if re.fullmatch(
            r'[A-Za-z0-9_-]{43}', group_secret) else '')

    # Do not keep obsolete integration configuration in new saves.
    data.pop('discord', None)

def get_setting(setting, default, func=None):
    try:
        assert(type(setting) == type(default))
        if func:
            if not func(setting):
                return default
        return setting
    except:
        return default


def verify_paths():
    # verify eq log directory exists
    try:
        assert(os.path.isdir(os.path.join(data['general']['eq_log_dir'])))
    except Exception as e:
        raise ValueError(
            'Vantage · NO LOGS',
            'No valid log folder is selected.'
        ) from e

    # verify eq log directory contains log files for reading.
    log_filter = os.path.join(data['general']['eq_log_dir'], 'eqlog*.*')
    if not glob(log_filter):
        raise ValueError(
            'Vantage · NO LOGS',
            'No EverQuest log files were found in that folder.'
        )
