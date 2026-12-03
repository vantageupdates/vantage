import copy
from collections import deque
import math
import os
import time

from PySide6.QtCore import QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor, QCursor, QFont, QFontDatabase, QIcon, QPainter, QPalette,
    QPen, QPixmap)
from PySide6.QtWidgets import (
    QApplication, QDialog, QMenu, QMessageBox, QSystemTrayIcon)
import semver

from vantage.helpers.quickbar_items import QUICKBAR_ITEM_LABELS
from vantage.helpers import config, logreader, resource_path
from vantage.helpers.audio import (
    audio_muted, audio_preflight, master_volume, playback_block_reason,
    play_alert,
    prewarm_speech_engine, set_audio_muted, set_master_volume,
    sound_display_name, speak_text)
from vantage.helpers.camp_session import CampSessionController
from vantage.helpers.character_context import CharacterContext, CharacterContextTracker
from vantage.helpers.icons import WINDOW_ICONS, game_icon
from vantage.helpers.interaction import ButtonPolishFilter
from vantage.helpers.log_archive import LogArchiveService
from vantage.helpers.log_dispatch import LogDispatchHealth
from vantage.helpers.logreader import LogReaderSignals
from vantage.helpers.notification_overlay import NotificationOverlayManager
from vantage.helpers.notification_routes import (
    NOTIFICATION_ROUTES, NotificationDeliveryResult, TellAudioCooldown,
    classify_chat_notification, normalized_route_settings)
from vantage.helpers.portable import data_dir
from vantage.helpers.responsive import TableColumnManager
from vantage.helpers.splash import StartupSplash
from vantage.helpers.terms import ensure_terms_accepted
from vantage.helpers.updater import UpdateController
from vantage.helpers.update_toast import QuickUpdateToast
from vantage.helpers.update_handoff import (
    consume_spell_handoff, read_spell_handoff, write_spell_handoff)
from vantage.parsers.combat import Combat
from vantage.parsers.boats import BoatSchedules
from vantage.parsers.heals import HealChain
from vantage.parsers.maps import Maps
from vantage.parsers.maps.window import MapsSignals
from vantage.parsers.market import GEAR_COLUMN_DEFAULT_WIDTHS, GreenMarket
from vantage.parsers.opendkp import OpenDKP
from vantage.parsers.zones import Zones
from vantage.parsers.quests import Quests
from vantage.parsers.random_parser import RandomParser
from vantage.parsers.items_notes import ItemsNotes
from vantage.parsers.log_searcher import LogSearcher
from vantage.parsers.vantage_ui import VantageUI, version_is_newer
from vantage.parsers.quickbar import (
    QuickBar, QuickBarNotificationHistoryDialog, QuickBarNotificationRail)
from vantage.parsers.spells import Spells
from vantage.parsers.tick import ServerTick
from vantage.parsers.timers import SpawnTimers
from vantage.parsers.vitals import Vitals

_config_dir = data_dir()
config.load(str(_config_dir / 'vantage.config.json'))
# validate settings file
config.verify_settings()

CURRENT_VERSION = semver.VersionInfo(
    major=1,
    minor=44,
    patch=154,
    build=""
)

UPDATE_INITIAL_DELAY_MS = 3000
UPDATE_HEARTBEAT_MS = 60 * 1000
UPDATE_RETRY_MS = 60 * 1000
UPDATE_BUSY_RETRY_MS = 15 * 1000


class SettingsSignals(QObject):
    config_updated = Signal()
    spell_triggers_updated = Signal()


class LocationSharingSignals(QObject):
    textMessageReceived = Signal(str)


class VantageApp(QApplication):
    """Application Control."""

    def __init__(self, *args, enforce_terms=False):
        super().__init__(*args)
        # Keep the tray application alive even when every parser is hidden.
        self.setQuitOnLastWindowClosed(False)

        self._button_polish = ButtonPolishFilter(self)
        self.installEventFilter(self._button_polish)
        self._column_widths = TableColumnManager(self)

        # Theme and bundled fonts must exist before any parser window is built.
        QFontDatabase.addApplicationFont(resource_path('data/fonts/NotoSans-Regular.ttf'))
        QFontDatabase.addApplicationFont(resource_path('data/fonts/NotoSans-Bold.ttf'))
        interface_font = QFont("Noto Sans")
        interface_font.setHintingPreference(
            QFont.HintingPreference.PreferFullHinting)
        interface_font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
        self.setFont(interface_font)
        palette = self.palette()
        # Native Qt widgets need the same dark surface as styled widgets,
        # including scroll-area content and popups with no local stylesheet.
        for role, color in (
            (QPalette.ColorRole.Window, "#10161C"),
            (QPalette.ColorRole.Base, "#10161C"),
            (QPalette.ColorRole.AlternateBase, "#141C23"),
            (QPalette.ColorRole.Button, "#1B242C"),
            (QPalette.ColorRole.WindowText, "#E8E5DE"),
            (QPalette.ColorRole.Text, "#E8E5DE"),
            (QPalette.ColorRole.ButtonText, "#E8E5DE"),
            (QPalette.ColorRole.PlaceholderText, "#A7B0B4"),
            (QPalette.ColorRole.Highlight, "#594B2E"),
            (QPalette.ColorRole.HighlightedText, "#FFF5DC"),
            (QPalette.ColorRole.ToolTipBase, "#1B242C"),
            (QPalette.ColorRole.ToolTipText, "#E8E5DE"),
            (QPalette.ColorRole.Link, "#C7AE76"),
            (QPalette.ColorRole.LinkVisited, "#9D895E"),
        ):
            palette.setColor(role, QColor(color))
        for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text,
                     QPalette.ColorRole.ButtonText):
            palette.setColor(QPalette.ColorGroup.Disabled, role, QColor("#88939A"))
        self.setPalette(palette)
        self._apply_theme()
        self.setWindowIcon(QIcon(resource_path('data/ui/icon.png')))
        self._startup_aborted = False
        if enforce_terms and not ensure_terms_accepted():
            self._startup_aborted = True
            return
        self._splash = StartupSplash()
        self._splash.show_centered()
        self._splash.step("Loading preferences and profiles…", 12)

        # Updates
        self._toggled = False
        self._log_reader = None
        self._log_status = "NO LOGS"
        self._last_log_activity = None
        self._latest_log_activity = None
        self._log_dispatch = LogDispatchHealth(data_dir(
            'log-dispatch-health.json', create=False))
        self._log_dispatch_notice_at = float('-inf')
        self._log_dispatch_had_errors = False
        self._last_audio = "None yet"
        self._last_audio_event = None
        self._last_audio_replay = None
        self._last_audio_blocked = "None yet"
        self._quickbar_notice_id = 0
        self._quickbar_notice = ""
        self._quickbar_notice_channel = "system"
        self._quickbar_notice_at = 0.0
        # Exact, bounded session evidence is separate from the transient rail
        # scheduler. A burst may be summarized visually without losing the
        # time, category, or semantic message that explains an alert.
        self._quickbar_notice_history = deque(maxlen=250)
        # Keep accepted notices until the Quick Bar has actually taken them.
        # A single "latest notice" slot lost bursts whenever several parser
        # events arrived before Qt completed one refresh/layout cycle.
        # Keep written counterparts until the Quick Bar actually presents
        # them.  This queue is session-only and intentionally has no silent
        # maxlen eviction: a hidden/collapsed bar must not lose the event that
        # explains an audible alert.
        self._quickbar_notice_queue = deque()
        self._last_update_success = ""
        self._tell_audio_cooldown = TellAudioCooldown()
        set_audio_muted(config.data['general'].get('audio_muted', False))
        # QTextToSpeech/SAPI has a noticeable one-time startup cost. Prepare it
        # silently once the Qt event loop starts so the first live alert is not
        # delayed and no background thread touches Qt-owned objects.
        prewarm_speech_engine()

        # Load Signals
        self._signals = {}
        self._signals["logreader"] = LogReaderSignals()
        self._signals["settings"] = SettingsSignals()
        self._signals["maps"] = MapsSignals()
        self._signals["locationsharing"] = LocationSharingSignals()
        # Config can also be replaced by Device Sync or another feature-owned
        # settings surface. Keep Master Mute authoritative for those paths as
        # well, including audio that is already queued or playing.
        self._signals["settings"].config_updated.connect(
            self._sync_audio_settings)

        # Exact local-log character, group and pet context.  The bounded
        # profiles persist only compact derived state, never duplicate logs.
        self._character_context = CharacterContextTracker(
            config.data['general'].get('character_profiles', {}))
        self._camp_sessions = CampSessionController(self)
        self._camp_sessions.camp_completed.connect(self._camp_completed)
        self._camp_sessions.state_changed.connect(self._camp_state_changed)

        # Independent game overlay: no Windows balloon, no focus stealing.
        self._notification_overlay = NotificationOverlayManager()
        self.aboutToQuit.connect(self._notification_overlay.close)

        # Load Services
        self._services = {}
        self._services["locationsharing"] = None
        self._signals["settings"].config_updated.connect(
            self._sharing_config_updated)
        if config.data.get("sharing", {}).get("enabled", False):
            self._ensure_location_sharing()

        # Load Parsers
        updated_from = os.environ.get("VANTAGE_UPDATED_FROM", "")
        try:
            config_mtime = os.path.getmtime(config._filename)
        except (OSError, TypeError, ValueError):
            config_mtime = 0.0
        self._update_spell_handoff = read_spell_handoff(
            updated_from=updated_from,
            newer_than=config_mtime if not updated_from else None)
        if self._update_spell_handoff is not None:
            config.data.setdefault('spells', {})['active_timer_state'] = \
                copy.deepcopy(self._update_spell_handoff)
            # Make the recovered copy durable before any parser or sync
            # controller can observe it. The sidecar remains if this fails.
            try:
                config.save()
            except (OSError, TypeError, ValueError):
                pass
        self._load_parsers()
        self._finish_update_spell_handoff_restore()
        self._splash.step("Preparing lightweight on-demand tools…", 82)
        self._settings_instance = None
        self._notification_history_dialog = None
        self._feature_settings_instances = {}
        self._triggers_dialog_instance = None
        self._update_dialog_instance = None
        self._log_monitor_dialog_instance = None
        self._update_controller = UpdateController(CURRENT_VERSION, self)
        self._update_auto_enabled = bool(
            config.data['general'].get('update_check', True))
        self._update_install_auto_enabled = bool(
            config.data['general'].get('auto_install_updates', False))
        self._update_check_state = (
            "idle" if self._update_auto_enabled else "disabled")
        self._update_check_error = ""
        self._vantage_ui_update_state = (
            "idle" if self._update_auto_enabled else "disabled")
        self._vantage_ui_update_error = ""
        self._vantage_ui_update_ready = False
        self._vantage_ui_available_version = ""
        self._notified_companion_version = ""
        self._notified_vantage_ui_version = ""
        self._update_heartbeat = QTimer(self)
        self._update_heartbeat.setSingleShot(True)
        self._update_heartbeat.timeout.connect(self._update_heartbeat_tick)
        self._update_controller.check_started.connect(
            self._update_check_started)
        self._update_controller.check_finished.connect(
            self._update_check_finished)
        self._update_controller.check_failed.connect(
            self._update_check_failed)
        self._update_controller.update_available.connect(
            self._update_available)
        self._signals["settings"].config_updated.connect(
            self._update_settings_changed)
        self._update_toast = QuickUpdateToast(
            self._update_controller, self)
        self._update_toast_batch_timer = QTimer(self)
        self._update_toast_batch_timer.setSingleShot(True)
        self._update_toast_batch_timer.setInterval(150)
        self._update_toast_batch_timer.timeout.connect(
            self._show_pending_update_toast)
        vantage_ui = self._parsers_dict.get("vantage_ui")
        if vantage_ui is not None:
            vantage_ui.use_shared_update_controller(
                self._update_controller)
            vantage_ui.update_state_changed.connect(
                self._vantage_ui_update_state_changed)
            self._vantage_ui_update_state_changed(
                vantage_ui.update_snapshot())
        self._mobile_share_instance = None
        self._mobile_dialog_instance = None
        self._device_sync_instance = None
        self._device_sync_dialog_instance = None
        self._spell_library_dialog = None
        self._about_dialog_instance = None
        if config.data.get("device_sync", {}).get("enabled", False):
            QTimer.singleShot(0, self._auto_start_device_sync)
        if config.data.get("mobile", {}).get("auto_start", False):
            QTimer.singleShot(0, self._auto_start_mobile_share)
        self._splash.step("Finishing tray and log monitoring…", 91)

        # Tray Icon
        self._system_tray = QSystemTrayIcon()
        self._base_tray_icon = QIcon(resource_path('data/ui/icon.png'))
        self._tick_tray_icon_cache = {}
        self._tick_tray_icon_key = None
        self._tray_tick_text = ""
        self._system_tray.setIcon(self._base_tray_icon)
        self._system_tray.setToolTip("Vantage · P99 Companion")
        # self._system_tray.setContextMenu(self._create_menu())
        self._system_tray.activated.connect(self._menu)
        self._system_tray.show()
        tick = self._parsers_dict["tick"]
        tick.tray_state_changed.connect(self._server_tick_tray_update)
        tick._render(force=True)
        self._log_archive_service = LogArchiveService(self)
        self._log_archive_service.completed.connect(
            self._log_archive_completed)
        self._signals["logreader"].new_line.connect(self._parse)
        self._log_health_timer = QTimer(self)
        self._log_health_timer.setInterval(15000)
        self._log_health_timer.timeout.connect(self._log_health_check)
        self._log_health_timer.start()

        # Turn On
        self._toggle()
        self._splash.complete()

        updated_from = os.environ.pop("VANTAGE_UPDATED_FROM", "").strip()
        open_ui_after_update = (
            os.environ.pop("VANTAGE_OPEN_UI_AFTER_UPDATE", "").strip() == "1")
        update_error = os.environ.pop("VANTAGE_UPDATE_ERROR", "").strip()
        if updated_from:
            self._last_update_success = (
                f"Vantage {CURRENT_VERSION} installed · was {updated_from}")
            self._queue_quickbar_notice(
                "Vantage updated",
                f"{updated_from} → {CURRENT_VERSION}")
            self._refresh_quickbar()
            if open_ui_after_update:
                QTimer.singleShot(0, self.open_vantage_ui)
        elif update_error:
            update_error = " ".join(update_error.split())[:1000]
            self._update_check_state = (
                "retrying" if self._update_auto_enabled else "disabled")
            self._update_check_error = update_error
            self.show_overlay_notification(
                "Vantage update",
                update_error, msecs=8500, overlay_id="alerts",
                text_color="#E08372")
            self._queue_quickbar_notice(
                "Vantage update failed", update_error, channel="system")
        self._schedule_update_check(UPDATE_INITIAL_DELAY_MS)

    @property
    def startup_aborted(self):
        """Whether the required notice was declined before startup began."""
        return self._startup_aborted

    def _log_archive_completed(self, report):
        if report.moved:
            count = len(report.moved)
            self.show_overlay_notification(
                "Vantage · Log archive",
                f"Archived {count} oversized EQ log" +
                ("s" if count != 1 else "") +
                ". The files remain recoverable in Logs\\archive.",
                msecs=6500, overlay_id="alerts")
        elif report.errors:
            self.show_overlay_notification(
                "Vantage · Log archive",
                "Archive check could not move an EQ log. The original file "
                "was left in place.",
                msecs=6500, overlay_id="alerts", text_color="#E08372")

    def _load_parsers(self):
        self._splash.step("Loading maps and game data…", 24)
        maps = Maps()
        self._splash.step("Indexing buffs, icons, and triggers…", 42)
        spells = Spells()
        boats = BoatSchedules(spells)
        vitals = Vitals()
        self._splash.step("Restoring Smart Timers and Server Tick…", 58)
        tick = ServerTick()
        spells.spell_faded.connect(tick.spell_faded)
        timers = SpawnTimers()
        self._splash.step(
            "Preparing combat, Market, guild data, Zones, Quests, and VantageUI…", 70)
        combat = Combat()
        random_parser = RandomParser()
        heals = HealChain()
        market = GreenMarket()
        opendkp = OpenDKP()
        zones = Zones()
        quests = Quests()
        items_notes = ItemsNotes(market, quests)
        log_searcher = LogSearcher()
        self._signals["settings"].config_updated.connect(
            items_notes.refresh_synced_content)
        vantage_ui = VantageUI()
        self._parsers_dict = {
            "maps": maps,
            "spells": spells,
            "boats": boats,
            "vitals": vitals,
            "tick": tick,
            "timers": timers,
            "combat": combat,
            "random_parser": random_parser,
            "heals": heals,
            "market": market,
            "opendkp": opendkp,
            "zones": zones,
            "quests": quests,
            "items_notes": items_notes,
            "log_searcher": log_searcher,
            "vantage_ui": vantage_ui,
        }
        quickbar = QuickBar(self, self._parsers_dict)
        self._parsers_dict["quickbar"] = quickbar
        self._parsers = [
            self._parsers_dict["quickbar"],
            self._parsers_dict["maps"],
            self._parsers_dict["spells"],
            self._parsers_dict["boats"],
            self._parsers_dict["vitals"],
            self._parsers_dict["tick"],
            self._parsers_dict["timers"],
            self._parsers_dict["combat"],
            self._parsers_dict["random_parser"],
            self._parsers_dict["heals"],
            self._parsers_dict["market"],
            self._parsers_dict["opendkp"],
            self._parsers_dict["zones"],
            self._parsers_dict["quests"],
            self._parsers_dict["items_notes"],
            self._parsers_dict["log_searcher"],
            self._parsers_dict["vantage_ui"],
        ]
        # Launcher-first startup: build every parser once, but expose only the
        # Quick Bar. This prevents taskbar/window flashes and leaves each tool
        # one click away with its saved geometry intact.
        for parser in self._parsers:
            parser.finish_startup(show_on_launch=parser is quickbar)

    def _finish_update_spell_handoff_restore(self):
        """Consume an update sidecar only after UI and disk agree on it."""
        expected = getattr(self, '_update_spell_handoff', None)
        if expected is None:
            return False
        spells = self._parsers_dict.get('spells')
        timers = self._parsers_dict.get('timers')
        if spells is None or timers is None:
            return False
        restored = spells._spell_container.snapshot_runtime_state()
        spells.checkpoint_runtime_state()
        spell_rows = copy.deepcopy(
            config.data.get('spells', {}).get('active_timer_state', []))
        timer_rows = copy.deepcopy(
            config.data.get('timers', {}).get('items', []))
        try:
            config.save()
        except (OSError, TypeError, ValueError):
            return False
        if not config.verify_update_checkpoint(spell_rows, timer_rows):
            return False
        consumed = consume_spell_handoff(expected, restored)
        if consumed:
            self._update_spell_handoff = None
        return consumed

    @property
    def _settings(self):
        """Create the large settings surface only when it is first requested."""
        if self._settings_instance is None:
            from vantage.helpers.settings import SettingsWindow
            self._settings_instance = SettingsWindow()
        return self._settings_instance

    @property
    def _mobile_share(self):
        self._ensure_mobile_share()
        return self._mobile_share_instance

    @property
    def _mobile_dialog(self):
        self._ensure_mobile_share()
        return self._mobile_dialog_instance

    def _ensure_mobile_share(self):
        if self._mobile_share_instance is not None:
            return
        from vantage.helpers.mobile_share import (
            MobileShareController, MobileShareDialog)
        self._mobile_share_instance = MobileShareController(
            self._mobile_snapshot,
            timer_action_handler=self._parsers_dict["timers"].mobile_action,
            browse_action_handler=self._mobile_browse_action,
            parent=self)
        self._mobile_dialog_instance = MobileShareDialog(
            self._mobile_share_instance)
        self.aboutToQuit.connect(self._mobile_share_instance.shutdown)

    def _auto_start_mobile_share(self):
        self._ensure_mobile_share()
        self._mobile_share_instance.start()

    def _ensure_device_sync(self):
        if self._device_sync_instance is not None:
            return
        from vantage.helpers.device_sync import (
            DeviceSyncController, DeviceSyncDialog)
        self._device_sync_instance = DeviceSyncController(self)
        self._device_sync_dialog_instance = DeviceSyncDialog(
            self._device_sync_instance)
        self.aboutToQuit.connect(self._device_sync_instance.stop)

    def _auto_start_device_sync(self):
        self._ensure_device_sync()
        self._device_sync_instance.start()

    def _ensure_location_sharing(self):
        if self._services.get("locationsharing") is not None:
            return self._services["locationsharing"]
        from vantage.helpers.location_service import LocationSharingService
        service = LocationSharingService()
        self._services["locationsharing"] = service
        return service

    def _sharing_config_updated(self):
        if config.data.get("sharing", {}).get("enabled", False):
            self._ensure_location_sharing()

    def _toggle(self):
        if not self._toggled:
            try:
                config.verify_paths()
            except ValueError as error:
                self._set_log_status(
                    "NO LOGS",
                    f"{error.args[1]}\n\nType /log on in EverQuest, then select "
                    "the EverQuest\\Logs folder in Vantage.",
                    notify=True)

            else:
                self._log_reader = logreader.LogReader(
                    os.path.abspath(config.data['general']['eq_log_dir']))
                self._toggled = True
                self._last_log_activity = None
                self._set_log_status(
                    "WAITING",
                    "Logs linked. Vantage is waiting for EverQuest events.",
                    notify=True)
        else:
            if self._log_reader:
                self._log_reader.stop()
                self._log_reader.deleteLater()
                self._log_reader = None
            self._toggled = False
            self._last_log_activity = None
            self._set_log_status("NO LOGS", "Log monitoring stopped.")

    def _set_log_status(self, status, message="", notify=False):
        changed = status != self._log_status
        self._log_status = status
        self._update_tray_tooltip()
        self._refresh_quickbar()
        if notify and (changed or status == "NO LOGS"):
            self.show_overlay_notification(
                f"Vantage · {status}", message, msecs=6500)

    def _update_tray_tooltip(self):
        parts = ["Vantage", self._log_status]
        if self._tray_tick_text:
            parts.append(self._tray_tick_text)
        parts.append("P99 Companion")
        self._system_tray.setToolTip(" · ".join(parts))

    def _server_tick_tray_update(self, snapshot, compact):
        """Mirror a compact Server Tick in the Windows notification area."""
        active = bool(compact and snapshot.synced)
        if active:
            self._tray_tick_text = (
                "Server Tick NOW" if snapshot.pulse else
                f"Server Tick {snapshot.remaining:.1f}s")
            text = "T" if snapshot.pulse else str(
                max(1, math.ceil(snapshot.remaining)))
            progress_bucket = max(
                0, min(24, round(snapshot.progress * 24)))
            key = (text, progress_bucket, bool(snapshot.pulse))
            if key not in self._tick_tray_icon_cache:
                self._tick_tray_icon_cache[key] = \
                    self._make_tick_tray_icon(
                        text, progress_bucket / 24, snapshot.pulse)
            icon = self._tick_tray_icon_cache[key]
        else:
            self._tray_tick_text = ""
            key = None
            icon = self._base_tray_icon
        if key != self._tick_tray_icon_key:
            self._system_tray.setIcon(icon)
            self._tick_tray_icon_key = key
        self._update_tray_tooltip()

    @staticmethod
    def _make_tick_tray_icon(text, progress, pulse=False):
        """Create a cached 64 px tick badge that remains legible at 16 px."""
        pixmap = QPixmap(64, 64)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#101419"))
        painter.drawRoundedRect(QRectF(3, 3, 58, 58), 15, 15)

        ring = QRectF(7, 7, 50, 50)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor("#3C434B"), 5))
        painter.drawArc(ring, 90 * 16, -360 * 16)
        color = QColor("#F0C765" if pulse else "#B89552")
        painter.setPen(QPen(color, 5))
        painter.drawArc(
            ring, 90 * 16,
            -round(max(0.0, min(1.0, float(progress))) * 360 * 16))

        font = QFont("Segoe UI Variable", 24, QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor("#F5F1E8"))
        painter.drawText(
            QRectF(8, 7, 48, 49), Qt.AlignmentFlag.AlignCenter, str(text))
        painter.end()
        return QIcon(pixmap)

    def show_overlay_notification(
            self, title, message, msecs=None, position=None,
            overlay_id="alerts", countdown_seconds=0, timer_key=None,
            character="", color="", timer_mode="countdown",
            text_color="", register=True, quickbar_channel="system"):
        """Show an independent, click-through notice over the active screen."""
        shown = self._notification_overlay.notify(
            title, message, msecs=msecs, position=position,
            overlay_id=overlay_id, countdown_seconds=countdown_seconds,
            timer_key=timer_key, character=character, color=color,
            timer_mode=timer_mode, text_color=text_color)
        # The Quick Bar rail is the event itself, not a diagnostic breadcrumb.
        # Show the actionable message and omit window/module titles such as
        # “Vantage · Market” that do not tell the player what happened.
        if register:
            if str(quickbar_channel).casefold() == "system":
                context = f"{title} {timer_key or ''}".casefold()
                if any(word in context for word in ("spell", "buff")):
                    quickbar_channel = "spells"
                elif any(word in context for word in ("market", "sale")):
                    quickbar_channel = "market"
                elif any(word in context for word in ("guild", "dkp")):
                    quickbar_channel = "opendkp"
                elif any(word in context for word in (
                        "timer", "respawn", "raid")):
                    quickbar_channel = "timers"
                elif any(word in context for word in (
                        "combat", "damage", "dps", "tanking")):
                    quickbar_channel = "combat"
                elif "heal" in context:
                    quickbar_channel = "heals"
                elif any(word in context for word in (
                        "chat", "tell", "hail")):
                    quickbar_channel = "chat"
            self._queue_quickbar_notice(
                message or title, channel=quickbar_channel)
        return shown

    def notify_event(
            self, route_key, semantic_text, *, voice_text="", title="Vantage",
            overlay=True, msecs=5000, overlay_id="alerts", color="",
            text_color="", sound_override=None, delivery_override=None,
            volume=80, repeat=1, character="", server="", channel="",
            register=True, allow_hidden=False, visual_registered=None,
            voice_dedupe_key=""):
        """Register and deliver one attributable semantic notification.

        The visual event is registered first. Exactly one configured audio
        delivery can then follow; individual timer/trigger overrides win over
        route defaults without creating a second rail entry.
        """
        route = NOTIFICATION_ROUTES.get(str(route_key or ""))
        if route is None:
            raise KeyError(f"Unknown notification route: {route_key}")
        semantic_text = " ".join(str(semantic_text or "").split())
        if not semantic_text:
            return NotificationDeliveryResult(
                route.key, "off", "empty", False)
        if register:
            if overlay:
                self.show_overlay_notification(
                    title, semantic_text, msecs=msecs, overlay_id=overlay_id,
                    color=color, text_color=text_color,
                    quickbar_channel=route.channel)
            else:
                self._queue_quickbar_notice(
                    semantic_text, channel=route.channel)

        sounds = config.data.get("sounds")
        route_settings = sounds.get("routes", {}) if isinstance(sounds, dict) else {}
        route_settings = route_settings if isinstance(route_settings, dict) else {}
        saved = normalized_route_settings(route_settings.get(route.key), route)
        delivery = str(delivery_override or saved["delivery"]).casefold()
        sound = saved["sound"]
        if sound_override is not None:
            sound = str(sound_override or "")
            delivery = "sound" if sound else "off"
        source = f"{route.label} · {semantic_text}"
        owner = str(channel or route.channel)
        audio_notice_registered = (
            bool(register) if visual_registered is None else
            bool(visual_registered))
        if delivery == "sound":
            check = audio_preflight(
                "sound", sound=sound, volume=volume, character=character,
                server=server, channel=owner, allow_hidden=allow_hidden)
            if not check.ready:
                reason = {
                    "Master Mute": "muted",
                    "Timers muted": "timer audio muted",
                    "Master Volume 0%": "master volume 0%",
                    "Sound while window hidden is Off":
                        "background audio off",
                }.get(check.reason, check.reason)
                blocker = getattr(self, "audio_blocked", None)
                if callable(blocker):
                    blocker(source, reason, owner)
                return NotificationDeliveryResult(
                    route.key, "sound", check.state, False, reason)
            played = play_alert(
                sound, volume, repeat, source=source, character=character,
                server=server, channel=owner, allow_hidden=allow_hidden,
                visual_registered=audio_notice_registered)
            reason = playback_block_reason(owner, allow_hidden)
            if not reason and master_volume() <= 0:
                reason = "master volume 0%"
            state = "played" if played else "blocked" if reason else "unavailable"
            return NotificationDeliveryResult(
                route.key, "sound", state, bool(played), reason)
        if delivery == "voice":
            speech = str(voice_text or route.default_voice)
            check = audio_preflight(
                "voice", text=speech, volume=volume, character=character,
                server=server, channel=owner, allow_hidden=allow_hidden)
            if not check.ready:
                reason = {
                    "Master Mute": "muted",
                    "Timers muted": "timer audio muted",
                    "Master Volume 0%": "master volume 0%",
                    "Sound while window hidden is Off":
                        "background audio off",
                }.get(check.reason, check.reason)
                blocker = getattr(self, "audio_blocked", None)
                if callable(blocker):
                    blocker(source, reason, owner)
                return NotificationDeliveryResult(
                    route.key, "voice", check.state, False, reason)
            played = speak_text(
                speech, volume,
                source=source, character=character, server=server,
                channel=owner, voice_name=saved["voice"],
                allow_hidden=allow_hidden, replace_pending=True,
                dedupe_key=str(voice_dedupe_key or ""),
                visual_registered=audio_notice_registered)
            reason = playback_block_reason(owner, allow_hidden)
            if not reason and master_volume() <= 0:
                reason = "master volume 0%"
            state = "played" if played else "blocked" if reason else "unavailable"
            return NotificationDeliveryResult(
                route.key, "voice", state, bool(played), reason)
        return NotificationDeliveryResult(route.key, "off", "off", False)

    def dismiss_overlay_timer(self, timer_key):
        self._notification_overlay.dismiss_timer(timer_key)

    def arrange_notification_overlays(self):
        """Reveal all notification surfaces for direct placement and sizing."""
        self._notification_overlay.edit_all()

    def is_everquest_foreground(self):
        """Read focus state only; never activates or sends input to EQ."""
        controller = self._mobile_share_instance
        capture = getattr(controller, 'game_capture', None)
        return bool(capture and capture.is_game_foreground())

    def manage_notification_overlays(self, parent=None):
        """Open the user-defined overlay registry and behavior editor."""
        from vantage.helpers.overlay_editor import OverlayManagerDialog
        dialog = OverlayManagerDialog(self._notification_overlay, parent)
        return dialog.exec()

    def audio_playback_allowed(self, channel):
        """Apply only an explicit, user-visible background-audio opt-out.

        Central Sounds routes are intended to alert while the user is playing
        EverQuest, so hiding an unrelated owner window must not silence them.
        Only tools that expose ``Sound while Window Is Hidden`` may gate their
        own attributed runtime audio.
        """
        channel = str(channel or "").strip().casefold()
        background_audio_controls = {"spells", "timers", "vitals"}
        if channel not in background_audio_controls:
            return True
        parser = getattr(self, "_parsers_dict", {}).get(channel)
        if parser is None or (parser.isVisible() and not parser.isMinimized()):
            return True
        return bool(config.data.get(channel, {}).get(
            "sounds_when_hidden", True))

    def audio_blocked(self, source, reason, channel=""):
        """Remember suppressed audio without creating another notification."""
        label = str(source or "Vantage alert")
        owner = str(channel or "").strip().title()
        self._last_audio_blocked = (
            f"{label} · {reason}" + (f" · {owner}" if owner else ""))
        self._refresh_quickbar()

    def audio_started(
            self, source, sound_path, volume, channel="",
            visual_registered=False, *, replay_data=None):
        """Remember audio and ensure it has one attributable written notice.

        ``notify_event`` registers its visual notice before audio delivery and
        marks that ownership explicitly.  Legacy/direct audio call sites have
        no such guarantee, so their semantic source is mirrored to the Quick
        Bar here.  The user sees the event that caused the sound, never an
        opaque WAV filename or Python module name.
        """
        # Native speech starts asynchronously. A replay callback must not
        # replace the original event after show_last_sound has returned.
        if not getattr(replay_data, "is_replay", False):
            self._last_audio_event = (
                str(source or "Vantage alert"), str(sound_path or ""),
                max(0, min(100, int(volume))), str(channel or ""))
            self._last_audio_replay = replay_data
            self._last_audio = (
                f"{source} · {sound_display_name(sound_path)} · {volume}%")
        if not visual_registered:
            semantic_source = " ".join(
                str(source or "Vantage alert").split())
            speech_phrase = (
                " ".join(str(sound_path)[4:].split())
                if str(sound_path or "").casefold().startswith("tts:") else
                "")
            if semantic_source.casefold() in {
                    "vantage alert", "vantage speech"}:
                if speech_phrase:
                    semantic_source = (
                        f"Spoken alert · {speech_phrase}")
                else:
                    semantic_source = "Vantage sound alert"
            elif (speech_phrase and
                  speech_phrase.casefold() not in semantic_source.casefold()):
                semantic_source = f"{semantic_source} · {speech_phrase}"
            register_notice = getattr(self, "_queue_quickbar_notice", None)
            if callable(register_notice):
                register_notice(
                    semantic_source, channel=str(channel or "system"))
        dialog = getattr(self, "_notification_history_dialog", None)
        if dialog is not None and dialog.isVisible():
            dialog.refresh()
        self._refresh_quickbar()

    def _queue_quickbar_notice(self, *parts, channel="system"):
        """Send one compact event description to the Quick Bar rail."""
        cleaned = [" ".join(str(part).split()) for part in parts if part]
        message = " · ".join(cleaned)
        if not message:
            return
        self._quickbar_notice_id = int(getattr(
            self, "_quickbar_notice_id", 0)) + 1
        self._quickbar_notice = message
        self._quickbar_notice_channel = str(channel or "system")
        self._quickbar_notice_at = time.monotonic()
        occurred_at = time.time()
        self._quickbar_notice_history.append({
            "occurred_at": occurred_at,
            "display_time": time.strftime(
                "%Y-%m-%d %H:%M:%S", time.localtime(occurred_at)),
            "channel": self._quickbar_notice_channel,
            "category": QuickBarNotificationRail._channel_label(
                self._quickbar_notice_channel),
            "message": message,
        })
        queue = getattr(self, "_quickbar_notice_queue", None)
        if queue is None:
            queue = self._quickbar_notice_queue = deque()
        queue.append((
            self._quickbar_notice_id, message,
            self._quickbar_notice_channel, self._quickbar_notice_at))
        self._refresh_quickbar()
        dialog = getattr(self, "_notification_history_dialog", None)
        if dialog is not None and dialog.isVisible():
            dialog.refresh()

    def quickbar_notice_history(self):
        """Return newest-first copies of bounded session notification data."""
        return [dict(item) for item in reversed(
            getattr(self, "_quickbar_notice_history", ()))]

    def _take_quickbar_notices(self, *, discard=False, max_age=None):
        """Drain Quick Bar notices in order, or intentionally discard.

        A hidden widget during a Qt layout/reparent pass is not a user choice,
        so callers decide whether the configured surface is intentionally off.
        Notices do not expire merely because the bar was hidden.  They are the
        written counterpart of audio and remain available until presentation
        or the user's explicit ticker-Off choice.
        """
        queue = getattr(self, "_quickbar_notice_queue", None)
        if not queue:
            return []
        now = time.monotonic()
        notices = []
        while queue:
            notice = queue.popleft()
            if discard:
                continue
            try:
                created = float(notice[3])
            except (IndexError, TypeError, ValueError):
                created = now
            if max_age is None or now - created <= max(1.0, float(max_age)):
                notices.append(notice)
        return notices

    def _refresh_quickbar(self):
        quickbar = getattr(self, "_parsers_dict", {}).get("quickbar")
        if quickbar:
            quickbar.refresh_state()

    def _apply_theme(self):
        """Load the bundled theme and resolve portable icon paths."""
        with open(
                resource_path('data/ui/_.css'), encoding='utf-8') as stylesheet:
            theme = stylesheet.read()
        theme = theme.replace(
            '__VANTAGE_CHECK_ICON__',
            resource_path('data/ui/icons/check.svg').replace('\\', '/'))
        theme = theme.replace(
            '__VANTAGE_CHECK_PARTIAL_ICON__',
            resource_path('data/ui/icons/check-partial.svg').replace('\\', '/'))
        theme = theme.replace(
            '__VANTAGE_CHEVRON_TOP_ICON__',
            resource_path('data/ui/icons/chevron-top.svg').replace('\\', '/'))
        theme = theme.replace(
            '__VANTAGE_CHEVRON_BOTTOM_ICON__',
            resource_path('data/ui/icons/chevron-bottom.svg').replace('\\', '/'))
        self.setStyleSheet(theme)

    def reload_ui(self):
        """Compatibility hook for tests/internals that only re-polish surfaces."""
        return self._refresh_ui_surfaces()

    def _refresh_ui_surfaces(self):
        """Re-polish every Vantage surface without changing saved layout."""
        try:
            # Theme/layout refreshes may emit resize events while styles are
            # being polished. Preserve the user's exact physical rectangles
            # and restore them after every logical surface has settled.
            window_geometry = {
                parser: (
                    parser.x(), parser.y(), parser.width(), parser.height())
                for parser in self._parsers
            }
            for parser in self._parsers:
                parser._save_geometry()
                prepare_refresh = getattr(
                    parser, "prepare_presentation_refresh", None)
                if callable(prepare_refresh):
                    # This must happen before the theme/settings signal. The
                    # Quick Bar derives a new logical height while handling
                    # that signal and otherwise a queued scale pass can race
                    # the physical-geometry restore below.
                    prepare_refresh(window_geometry[parser])
            self._apply_theme()
            self._signals["settings"].config_updated.emit()
            for parser in self._parsers:
                refresh = getattr(parser, "refresh", None)
                if callable(refresh):
                    refresh()
                parser._surface.updateGeometry()
                parser._scale_scene.setSceneRect(
                    parser._scale_scene.itemsBoundingRect())
                parser.setGeometry(*window_geometry[parser])
                parser._fit_to_available_screen()
                parser._update_uniform_scale()
                parser._update_window_mask()
                parser._scale_view.viewport().update()
                parser.update()
            self._refresh_quickbar()
            if self._mobile_dialog_instance is not None:
                self._mobile_dialog_instance.refresh()
            return True
        except (OSError, RuntimeError) as error:
            self.show_overlay_notification(
                "Vantage display refresh failed", str(error),
                msecs=6500, overlay_id="alerts", text_color="#E08372")
            return False

    def _secondary_ui_surfaces(self):
        surfaces = [self._parsers_dict["quests"]._checklist]
        for attribute in (
                "_settings_instance", "_update_dialog_instance",
                "_log_monitor_dialog_instance", "_mobile_dialog_instance",
                "_spell_library_dialog", "_about_dialog_instance",
                "_triggers_dialog_instance",
                "_notification_history_dialog", "_update_toast"):
            surface = getattr(self, attribute, None)
            if surface is not None and surface not in surfaces:
                surfaces.append(surface)
        for surface in self._feature_settings_instances.values():
            if surface is not None and surface not in surfaces:
                surfaces.append(surface)
        return surfaces

    def _secondary_visibility(self):
        return {surface: surface.isVisible()
                for surface in self._secondary_ui_surfaces()}

    def _apply_ui_presentation(
            self, values, secondary_visibility=None,
            refresh_legacy_column_defaults=False):
        """Apply an allowlisted presentation snapshot to every live surface."""
        config.apply_ui_presentation(values)
        self._apply_theme()
        self._signals["settings"].config_updated.emit()
        for parser in self._parsers:
            parser.apply_saved_presentation()

        # Rebuild each parser's existing view from its still-live model. This
        # deliberately does not recreate parsers or clear any collections.
        for parser in self._parsers:
            refresh = getattr(parser, "refresh", None)
            if callable(refresh):
                refresh()

        timers = self._parsers_dict["timers"]
        timers.compact.setChecked(bool(config.data["timers"]["compact"]))
        for row in timers._rows.values():
            row.refresh()

        market = self._parsers_dict["market"]
        if hasattr(market, "gear_table"):
            market_widths = values.get(
                ("market", "gear_column_widths"), {})
            for column, (_, key) in enumerate(market._gear_model.COLUMNS):
                market.gear_table.setColumnWidth(
                    column, int(market_widths.get(
                        key, GEAR_COLUMN_DEFAULT_WIDTHS[key])))

        zones = self._parsers_dict["zones"]
        zone_widths = values.get(("zones", "column_widths"), {})
        for table_key, table in zones._zone_tables.items():
            widths = zone_widths.get(
                table_key, zones.COLUMN_DEFAULTS[table_key])
            for column, width in enumerate(widths):
                table.setColumnWidth(column, width)

        if refresh_legacy_column_defaults:
            legacy_tables = list(zones._zone_tables.values())
            if hasattr(market, "gear_table"):
                legacy_tables.append(market.gear_table)
            self._column_widths.capture_current_as_defaults(legacy_tables)
        self._column_widths.apply_saved()

        checklist_geometry = values.get(
            ("quests", "checklist", "geometry"), [80, 80, 380, 480])
        self._parsers_dict["quests"]._checklist.setGeometry(
            *checklist_geometry)

        for surface in self._secondary_ui_surfaces():
            visible = bool(secondary_visibility and
                           secondary_visibility.get(surface, False))
            surface.setVisible(visible)

        # Expanding a rolled panel and column resize signals can write their
        # transitional dimensions. Reassert only the allowlist before save.
        config.apply_ui_presentation(values)
        for parser in self._parsers:
            parser.apply_saved_presentation()
            parser._geometry_save_timer.stop()
        self._refresh_quickbar()

    @staticmethod
    def _restore_launcher_focus(launcher):
        if launcher is not None and launcher.isEnabled():
            application = QApplication.instance()
            quickbar = getattr(application, "_parsers_dict", {}).get(
                "quickbar") if application is not None else None
            if quickbar is not None and quickbar.isVisible():
                for key, button in quickbar._buttons.items():
                    if button is launcher:
                        quickbar.restore_action_focus(key)
                        return
            launcher.setFocus(Qt.FocusReason.OtherFocusReason)

    def _return_focus_to_launcher(self, launcher):
        """Restore proxy focus now and after native-window changes settle."""
        self._restore_launcher_focus(launcher)
        QTimer.singleShot(0, lambda: self._restore_launcher_focus(launcher))
        QTimer.singleShot(50, lambda: self._restore_launcher_focus(launcher))
        QTimer.singleShot(150, lambda: self._restore_launcher_focus(launcher))

    def reset_ui_layout(self, parent=None, launcher=None, confirm=True):
        """Reset presentation only, transactionally preserving all user data."""
        if confirm:
            answer = QMessageBox.question(
                parent, "Reset UI Layout?",
                "Reset every Vantage window to its default position, size, "
                "opacity, frame, always-on-top setting, and Quick Bar layout?\n\n"
                "This hides every window except the Quick Bar, expands rolled "
                "windows, turns off Smart Timers compact mode, and resets "
                "all table column widths.\n\n"
                "Buffs, active spell and spawn timers, profiles, combat history, "
                "Market watches and alerts, zone content, and quest checklist "
                "progress will not be deleted. Items and notes are also preserved.",
                QMessageBox.StandardButton.Yes |
                QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                self._return_focus_to_launcher(launcher)
                return False

        snapshot = config.ui_presentation_snapshot()
        secondary_visibility = self._secondary_visibility()
        try:
            self._apply_ui_presentation(
                config.UI_PRESENTATION_DEFAULTS,
                refresh_legacy_column_defaults=True)
            config.save()
            if not config.verify_saved_ui_presentation():
                raise OSError("Vantage could not verify the saved default layout")
        except Exception as error:
            restored = False
            try:
                self._apply_ui_presentation(
                    snapshot, secondary_visibility=secondary_visibility)
                config.save()
                restored = config.verify_saved_ui_presentation(snapshot)
            except Exception:
                pass
            if restored:
                message = f"Your previous layout was restored. {error}"
            else:
                message = (
                    "Vantage could not verify restoration of the previous "
                    f"layout. Restart Vantage before changing the layout again. {error}")
            self.show_overlay_notification(
                "UI layout was not reset",
                message,
                msecs=6500, overlay_id="alerts", text_color="#E08372")
            self._return_focus_to_launcher(launcher)
            return False

        self._queue_quickbar_notice(
            "UI layout reset · content and active timers were preserved")
        self._return_focus_to_launcher(launcher)
        return True

    def _log_activity(self, line):
        self._last_log_activity = time.monotonic()
        try:
            character, server = line[2], line[3]
        except (TypeError, IndexError, KeyError):
            character = server = ""
        character = " ".join(str(character or "").split())[:80]
        server = " ".join(str(server or "").split())[:80]
        self._latest_log_activity = {
            "character": character,
            "server": server,
            "authority_at": time.time(),
        }

    def log_dispatch_health(self):
        """Return safe session evidence for Log Profiles and diagnostics."""
        return self._log_dispatch.snapshot()

    def _report_log_dispatch_health(self):
        has_errors = self._log_dispatch.has_errors
        status = 'DEGRADED' if has_errors else 'ONLINE'
        if self._toggled and (
                self._log_status != status or
                self._log_dispatch.has_error('Log status')):
            self._log_dispatch.run(
                'Log status', self._set_log_status, status,
                'Log events are being processed.' if not has_errors else
                'A feature needs attention. Other features are still reading logs.')
        # A successful status refresh can itself recover the only outstanding
        # error. Re-read after that callback rather than indexing a stale error
        # selection or keeping the monitor degraded until another log line.
        if (self._toggled and not self._log_dispatch.has_errors and
                self._log_status != 'ONLINE'):
            self._log_dispatch.run(
                'Log status', self._set_log_status, 'ONLINE',
                'Log events are being processed.')
        first = self._log_dispatch.first_error()
        has_errors = first is not None
        now = time.monotonic()
        if has_errors and now - self._log_dispatch_notice_at >= 60:
            self._log_dispatch_notice_at = now
            self._log_dispatch.run(
                'Log notice', self._queue_quickbar_notice,
                'Log processing needs attention',
                f"{first['component']} · {first['error_type']}. "
                'Other features continue. Open Log Profiles for details.',
                channel='system')
        elif (not has_errors and self._log_dispatch_had_errors and
              now - self._log_dispatch_notice_at >= 60):
            self._log_dispatch_notice_at = now
            self._log_dispatch.run(
                'Log notice', self._queue_quickbar_notice,
                'Log processing recovered',
                'All features are receiving log events again.', channel='system')
        self._log_dispatch_had_errors = has_errors

    def device_sync_log_activity(self):
        """Return this session's latest real EQ log activity, if any."""
        if not isinstance(self._latest_log_activity, dict):
            return None
        return dict(self._latest_log_activity)

    def _log_health_check(self):
        if not self._toggled:
            return
        reader = self._log_reader
        if reader is not None:
            # Repair missing watches/timers without replacing the reader or
            # discarding its per-file cursors. A quiet EQ session is not an
            # instruction to restart or replay historical log lines.
            self._log_dispatch.run('Log watcher', lambda: reader.repair())
        self._log_dispatch.flush()
        if self._log_dispatch.has_errors:
            self._log_dispatch.run(
                'Log health reporting', self._report_log_dispatch_health)
            return
        if (self._last_log_activity is not None and
                time.monotonic() - self._last_log_activity > 90):
            self._log_dispatch.run('Log status', self._set_log_status,
                'QUIET',
                'No new log events for 90 seconds. EverQuest may simply be idle; '
                'Vantage is still watching every linked log.',
                notify=True)

    def _show_log_help(self):
        box = QMessageBox()
        box.setWindowTitle("Vantage · Link Logs")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(
            "<b>1.</b> Type <code>/log on</code> in EverQuest.<br>"
            "<b>2.</b> Open Vantage from the system tray icon.<br>"
            "<b>3.</b> Choose <b>Connect Logs</b>.<br>"
            "<b>4.</b> Use the newest folder Vantage detects in Program Files "
            "or AppData, or choose <code>EverQuest\\Logs</code> manually.<br><br>"
            "The status changes to <b>ONLINE</b> when the folder is valid."
        )
        box.exec()

    def show_log_help(self):
        self._show_log_help()

    def select_logs_folder(self, parent=None):
        from vantage.helpers.log_folder_setup import LogFolderDialog
        dialog = LogFolderDialog(
            config.data['general'].get('eq_log_dir', ''),
            config.data.get('vantage_ui', {}).get('eq_dir', ''),
            parent or self._parsers_dict.get('quickbar'))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        dir_path = dialog.selected_path
        if self._toggled:
            self._toggle()
        config.data['general']['eq_log_dir'] = dir_path
        config.save()
        self._toggle()
        self._refresh_quickbar()
        return True

    def show_log_profiles(self):
        from vantage.helpers.log_monitor import LogMonitorDialog
        if self._log_monitor_dialog_instance is None:
            self._log_monitor_dialog_instance = LogMonitorDialog(self)
        self._log_monitor_dialog_instance.refresh()
        self._log_monitor_dialog_instance.show()
        self._log_monitor_dialog_instance.raise_()
        self._log_monitor_dialog_instance.activateWindow()
        return self._log_monitor_dialog_instance

    def toggle_audio_muted(self):
        muted = not audio_muted()
        set_audio_muted(muted)
        config.data['general']['audio_muted'] = muted
        config.save()
        self.show_overlay_notification(
            "Vantage · audio",
            "All sounds are muted." if muted else
            "Vantage sounds are active.",
            msecs=3500)
        self._refresh_quickbar()
        return muted

    def _sync_audio_settings(self):
        """Apply persisted audio controls to every live playback backend."""
        set_audio_muted(config.data['general'].get('audio_muted', False))
        return set_master_volume(
            config.data['general'].get('master_volume', 100))

    def show_last_sound(self):
        """Replay the last attributable sound instead of only naming it."""
        def show_feedback(message, channel="system"):
            notifier = getattr(self, "show_overlay_notification", None)
            if callable(notifier):
                notifier(
                    "Vantage · last sound", message, msecs=5000,
                    quickbar_channel=channel)

        event = self._last_audio_event
        if event is None:
            show_feedback("No Vantage sound has played yet.")
            return False
        source, sound_path, volume, _channel = event
        descriptor = getattr(self, "_last_audio_replay", None)
        delivery = (descriptor.delivery if descriptor else
                    "voice" if sound_path.startswith("tts:") else "sound")
        content = (descriptor.content if descriptor else
                   sound_path[4:] if delivery == "voice" else sound_path)
        volume = descriptor.volume if descriptor else volume
        profile = {
            "character": descriptor.character if descriptor else "",
            "server": descriptor.server if descriptor else "",
        }
        check = audio_preflight(
            delivery, sound=content, text=content, volume=volume,
            channel=_channel, allow_hidden=True, **profile)
        if not check.ready:
            show_feedback(
                f"Replay unavailable · {check.reason}.", _channel)
            return False
        previous_label = self._last_audio
        if delivery == "voice":
            played = speak_text(
                content, volume, source=f"Replay · {source}",
                channel=_channel, allow_hidden=True,
                voice_name=descriptor.voice_name if descriptor else "",
                pitch=descriptor.pitch if descriptor else 0,
                visual_registered=True, replay=True, **profile)
        else:
            played = play_alert(
                content, volume,
                repeat=descriptor.repeat if descriptor else 1,
                source=f"Replay · {source}",
                channel=_channel, allow_hidden=True,
                visual_registered=True, replay=True, **profile)
        # Playback attribution is useful on screen, but the replay itself must
        # not replace the original event or accumulate "Replay · Replay".
        self._last_audio_event = event
        self._last_audio = previous_label
        self._refresh_quickbar()
        message = (f"Replay queued · {source}." if played else
                   f"Replay unavailable · Windows {'voice' if delivery == 'voice' else 'audio'} "
                   "backend unavailable.")
        show_feedback(message, _channel)
        return played

    def show_settings(self, section=None):
        self._settings._set_values()
        if section:
            self._settings.select_section(section)
        self._settings.show()
        self._settings.raise_()
        self._settings.activateWindow()
        return self._settings

    def show_feature_settings(self, section, owner=None):
        """Open one feature-owned settings surface, never the global list."""
        section = str(section or "Appearance")
        dialog = self._feature_settings_instances.get(section)
        if dialog is None:
            from vantage.helpers.settings import SettingsWindow
            dialog = SettingsWindow(section=section, parent=owner)
            dialog.finished.connect(
                lambda _result, current=dialog:
                self._restore_feature_settings_focus(current))
            self._feature_settings_instances[section] = dialog
        elif owner is not None and dialog.parentWidget() is not owner:
            # Appearance is shared by more than one tool. Keep the cached
            # dialog owned by the window that most recently opened it so Qt's
            # window stack and our explicit focus return agree.
            dialog.setParent(owner, dialog.windowFlags())
        dialog._feature_settings_owner = owner
        dialog._set_values()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    def _restore_feature_settings_focus(self, dialog):
        """Return keyboard focus to the launcher that opened this dialog."""
        owner = getattr(dialog, "_feature_settings_owner", None)
        if owner is None:
            return
        section = str(getattr(dialog, "_scoped_section", ""))
        restore_action = getattr(owner, "restore_action_focus", None)
        if section == "Sounds" and callable(restore_action):
            restore_action("mute")
            return
        launcher = getattr(owner, "_settings_button", None)
        if launcher is None or not launcher.isEnabled():
            return

        def restore_launcher():
            QApplication.setActiveWindow(owner)
            scale_view = getattr(owner, "_scale_view", None)
            if scale_view is not None:
                scale_view.setFocus(Qt.FocusReason.OtherFocusReason)
            launcher.setFocus(Qt.FocusReason.OtherFocusReason)

        QTimer.singleShot(0, restore_launcher)

    def quit_vantage(self, confirm=True, parent=None):
        """Close Vantage after a safe-by-default manual confirmation.

        Internal update/restart paths intentionally call ``quit()`` directly
        after checkpointing state, so this prompt is reserved for a person's
        Quit action in the Quick Bar or system tray.
        """
        if confirm:
            answer = QMessageBox.question(
                parent, "Quit Vantage?",
                "Quit Vantage?\n\n"
                "Log monitoring, alerts, overlays, and phone sync will stop "
                "until Vantage is opened again. Active spell and spawn timers "
                "are saved and keep counting while the app is closed.\n\n"
                "EverQuest and WinEQ will remain open.",
                QMessageBox.StandardButton.Yes |
                QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return False
        if self._toggled:
            self._toggle()
        self._system_tray.setVisible(False)
        config.APP_EXIT = True
        self.quit()
        return True

    def _camp_completed(self, _timestamp, character, server):
        """Persist and clear the exact player-scoped state EQTool clears."""
        spells = self._parsers_dict['spells']
        saved = spells.snapshot_you_spells(character, server)
        _context, changed = self._character_context.store_you_spells(
            character, server, saved)
        spells.clear_you_spells(character, server)
        self._parsers_dict['maps'].clear_player_location(character, server)
        if changed:
            config.data['general']['character_profiles'] = \
                self._character_context.snapshot()
            config.save()

    def _camp_state_changed(self, state, character, server):
        spells = self._parsers_dict.get('spells')
        if not spells:
            return
        if state == 'welcome':
            _context, saved, changed = \
                self._character_context.take_saved_you_spells(
                    character, server)
            spells.restore_you_spells(saved, character, server)
            spells.set_camp_status('', character)
            if changed:
                config.data['general']['character_profiles'] = \
                    self._character_context.snapshot()
                config.save()
        elif state == 'abandoned':
            spells.set_camp_status('', character)
        else:
            spells.set_camp_status(state, character)

    def _deliver_chat_notification(self, chat_notice, character="", server=""):
        """Keep every tell visible while rate-limiting only its audio/voice."""
        delivery_override = None
        if (chat_notice.route_key == "tell_message" and
                not self._tell_audio_cooldown.allow(
                    chat_notice.sender, character, server)):
            delivery_override = "off"
        return self.notify_event(
            chat_notice.route_key, chat_notice.semantic_text,
            voice_text=chat_notice.voice_text,
            title="Vantage · Chat", overlay_id="alerts",
            character=character, server=server, channel="quickbar",
            delivery_override=delivery_override)

    def _parse(self, new_line):
        if not new_line:
            return
        marker = self._log_dispatch.begin_event()
        try:
            valid, values = self._log_dispatch.run(
                'Log record', self._unpack_log_record, new_line)
            if not valid:
                return
            timestamp, text, character, server = values
            self._log_dispatch.run('Log activity', self._log_activity, new_line)
            ok, context_result = self._log_dispatch.run(
                'Character context', self._ingest_log_character_context,
                character, server, text)
            if ok:
                character_context, context_changed = context_result
            else:
                # Never substitute the last character's context after a
                # failure: a fresh identity keeps self buffs correctly scoped.
                character_context = CharacterContext(
                    character=character, server=server)
                context_changed = False
            ok, chat_notice = self._log_dispatch.run(
                'Chat classification', classify_chat_notification,
                text, active_character=character,
                pet_names=(getattr(character_context, 'pet_name', ''),))
            if ok and chat_notice is not None:
                self._log_dispatch.run(
                    'Chat notification', self._deliver_chat_notification,
                    chat_notice, character, server)
            self._log_dispatch.run('Camp tracking', self._camp_sessions.ingest,
                text, timestamp, character, server)
            # Visibility and parsing are independent. Every parser is
            # event-driven and must keep receiving the log while its window is
            # hidden, just like a dedicated combat/trigger parser.
            for parser in self._parsers:
                self._log_dispatch.run(
                    f'Feature: {parser.name}', self._dispatch_log_parser,
                    parser, timestamp, text, character, server, character_context)
            if context_changed:
                self._log_dispatch.run(
                    'Character profile save', self._save_log_character_profiles)
        finally:
            # Receiving a line is not proof that consumers accepted it. Only
            # report ONLINE after every independent consumer had its turn.
            try:
                self._log_dispatch.run(
                    'Log health reporting', self._report_log_dispatch_health)
            finally:
                self._log_dispatch.complete_event(marker)

    def _ingest_log_character_context(self, character, server, text):
        context, changed = self._character_context.ingest(character, server, text)
        return context, changed

    @staticmethod
    def _unpack_log_record(line):
        if not isinstance(line, (list, tuple)) or len(line) < 2:
            raise ValueError('Invalid log record shape')
        timestamp, text = line[:2]
        if not isinstance(text, str):
            raise ValueError('Invalid log record text type')
        character = str(line[2] or '') if len(line) > 2 else ''
        server = str(line[3] or '') if len(line) > 3 else ''
        return timestamp, text, character, server

    @staticmethod
    def _dispatch_log_parser(
            parser, timestamp, text, character, server, character_context):
        parser._active_character = character
        parser._active_server = server
        parser._character_context = character_context
        if text.startswith('toggle_clickthrough_%s' % parser.name):
            parser._clickthrough = bool(
                parser._allow_clickthrough and not parser._clickthrough)
            config.data[parser.name]['clickthrough'] = parser._clickthrough
            config.save()
            parser._set_flags()
        elif text.startswith('toggle_%s' % parser.name):
            parser.toggle()
        else:
            parser.parse(timestamp, text)

    def _save_log_character_profiles(self):
        config.data['general']['character_profiles'] = \
            self._character_context.snapshot()
        config.save()

    def update_character_level(self, character, server, level):
        """Persist an explicit level edit for the active log profile."""
        if not character:
            return
        _context, changed = self._character_context.set_level(
            character, server, level)
        if changed:
            config.data['general']['character_profiles'] = \
                self._character_context.snapshot()
            config.save()

    def _run_tray_menu(self, menu):
        return menu.exec(QCursor.pos())

    def _menu(self, event):
        """Returns a new QMenu for system tray."""
        menu = QMenu()
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.setToolTipsVisible(True)
        version_action = menu.addAction(f"Version: {CURRENT_VERSION}")
        version_action.setEnabled(False)
        latest = self._update_controller.latest_info
        update_action = menu.addAction(
            f"Update Available · {latest.version}…"
            if self.new_version_available() else "Check for Updates…")
        update_action.setIcon(game_icon("ph-download"))
        update_action.setToolTip(
            "Check the official vantageupdates/vantage GitHub Release, then "
            "download and verify Vantage.exe")
        menu.addSeparator()
        log_status_action = menu.addAction(f"LOGS · {self._log_status}")
        log_status_action.setEnabled(False)
        log_status_action.setToolTip(
            "Type /log on in EverQuest and link the EverQuest\\Logs folder")
        get_eq_dir_action = menu.addAction('Connect Logs…')
        get_eq_dir_action.setIcon(game_icon('ph-folder-open'))
        get_eq_dir_action.setToolTip(
            "Automatically find the newest EverQuest logs or choose a folder manually")
        log_help_action = menu.addAction('How Do I Link Logs?')
        log_help_action.setIcon(game_icon('ph-file-search'))
        log_help_action.setToolTip(
            "Show how to enable /log on and select the correct folder")
        log_profiles_action = menu.addAction('Log Profiles…')
        log_profiles_action.setIcon(game_icon('ph-stack'))
        log_profiles_action.setToolTip(
            'Show ACTIVE, QUIET, or STALE state for every character log')
        menu.addSeparator()
        last_audio_action = menu.addAction(
            f"LAST SOUND · {self._last_audio}")
        last_audio_action.setEnabled(False)
        last_audio_action.setToolTip(
            "Shows exactly which alert produced the most recent sound")
        blocked_audio_action = menu.addAction(
            f"BLOCKED AUDIO · {self._last_audio_blocked}")
        blocked_audio_action.setEnabled(False)
        blocked_audio_action.setToolTip(
            "Audio can be blocked by Master Mute, Master Volume 0%, route "
            "Off, missing audio, or an unavailable Windows backend. A hidden "
            "window blocks audio only when that feature's explicit Sound "
            "while window hidden setting is Off")
        mute_audio_action = menu.addAction('Mute All Sounds')
        mute_audio_action.setIcon(game_icon('ph-mute'))
        mute_audio_action.setCheckable(True)
        mute_audio_action.setChecked(audio_muted())
        mute_audio_action.setToolTip(
            "Stop current audio and keep all Vantage sounds muted")
        menu.addSeparator()

        parser_toggles = {}
        parser_groups = (
            ("Combat & spells", ("combat", "spells", "heals", "vitals", "tick")),
            ("World & quests", ("maps", "zones", "timers", "boats", "quests")),
            ("Market & guild", ("market", "opendkp", "random_parser")),
            ("Inventory, logs & UI", ("items_notes", "log_searcher", "vantage_ui")),
        )

        def add_window(target, parser):
            label = ("Quick Bar" if parser.name == "quickbar" else
                     "Buffs & Triggers" if parser.name == "spells" else
                     QUICKBAR_ITEM_LABELS.get(parser.name, parser.name.replace("_", " ").title()))
            toggle = target.addAction(label)
            toggle.setIcon(game_icon(WINDOW_ICONS.get(parser.name, "timer")))
            toggle.setCheckable(True)
            toggle.setChecked(parser.isVisible())
            parser_toggles[toggle] = parser

        by_name = {parser.name: parser for parser in self._parsers}
        quickbar = by_name.pop("quickbar", None)
        if quickbar is not None:
            add_window(menu, quickbar)
        windows_menu = menu.addMenu("Open tool window")
        for section, names in parser_groups:
            available = [by_name.pop(name) for name in names if name in by_name]
            if available:
                windows_menu.addSection(section)
                for parser in available:
                    add_window(windows_menu, parser)
        for parser in by_name.values():
            add_window(windows_menu, parser)

        spell_library_action = menu.addAction('Spells & Skills…')
        spell_library_action.setIcon(game_icon('ph-spellbook'))
        spell_library_action.setToolTip(
            'Search P99 spells and class skills, levels, training, caps, and Wiki guides')

        menu.addSeparator()
        settings_action = menu.addAction('Settings')
        settings_action.setIcon(game_icon('ph-settings'))
        mobile_action = menu.addAction('Vantage on Your Phone')
        mobile_action.setIcon(game_icon('ph-mobile'))
        reset_ui_action = menu.addAction('Reset UI Layout')
        reset_ui_action.setIcon(game_icon('ph-reload'))
        reset_ui_action.setToolTip(
            'Reset and hide window layouts after a confirmation; gameplay data is preserved')
        support_action = menu.addAction('Buy me a coffee')
        support_action.setIcon(game_icon('ph-coffee'))
        support_action.setToolTip(
            'Open Vantage Buy Me a Coffee in your default browser')
        support_font = support_action.font()
        support_font.setBold(True)
        support_action.setFont(support_font)
        about_action = menu.addAction('About Vantage…')
        about_action.setIcon(game_icon('ph-info'))
        about_action.setToolTip(
            'View the Vantage version, source code, and open-source licenses')
        menu.addSeparator()
        quit_action = menu.addAction('Quit')
        quit_action.setIcon(game_icon('ph-power'))

        action = self._run_tray_menu(menu)

        if action == get_eq_dir_action:
            self.select_logs_folder()

        elif action == log_help_action:
            self.show_log_help()

        elif action == log_profiles_action:
            self.show_log_profiles()

        elif action == update_action:
            self.show_update_dialog()

        elif action == mute_audio_action:
            self.toggle_audio_muted()

        elif action == settings_action:
            self.show_settings()

        elif action == mobile_action:
            self.show_mobile_share()

        elif action == reset_ui_action:
            launcher = self._parsers_dict["quickbar"]._buttons.get("reload_ui")
            self.reset_ui_layout(
                parent=self._parsers_dict["quickbar"], launcher=launcher)

        elif action == support_action:
            self.show_support()

        elif action == about_action:
            self.show_about()

        elif action == spell_library_action:
            self.show_spell_library()

        elif action == quit_action:
            self.quit_vantage(confirm=True)

        elif action in parser_toggles:
            parser_toggles[action].toggle()

    def _schedule_update_check(self, delay_ms):
        """Arm one update heartbeat without stacking duplicate checks."""
        if not config.data['general'].get('update_check', True):
            self._update_heartbeat.stop()
            return False
        self._update_heartbeat.start(max(250, int(delay_ms)))
        return True

    def _update_heartbeat_tick(self):
        """Check both verified release channels without stacking work."""
        if not config.data['general'].get('update_check', True):
            return
        companion_started = self._update_controller.check()
        vantage_ui = self._parsers_dict.get("vantage_ui")
        if not companion_started:
            self._schedule_update_check(UPDATE_BUSY_RETRY_MS)
        elif vantage_ui is None:
            self._vantage_ui_update_state = "unavailable"

    def _maybe_check_updates(self):
        """Backward-compatible entry point for an immediate heartbeat."""
        self._update_heartbeat_tick()

    def _update_check_started(self):
        self._update_check_state = "checking"
        self._update_check_error = ""
        self._refresh_quickbar()

    def _update_check_finished(self, _info, _message):
        config.data['general']['last_update_check'] = time.time()
        config.save()
        self._update_check_state = (
            "ready" if self.new_version_available() else
            "idle" if self._update_auto_enabled else "disabled")
        self._update_check_error = ""
        self._refresh_quickbar()
        self._schedule_update_check(UPDATE_HEARTBEAT_MS)

    def _update_check_failed(self, message):
        self._update_check_state = (
            "retrying" if self._update_auto_enabled else "disabled")
        self._update_check_error = str(message or "Update check failed")
        self._refresh_quickbar()
        self._schedule_update_check(UPDATE_RETRY_MS)

    def _update_settings_changed(self):
        enabled = bool(config.data['general'].get('update_check', True))
        auto_install = bool(
            config.data['general'].get('auto_install_updates', False))
        auto_install_changed = (
            auto_install != self._update_install_auto_enabled)
        self._update_install_auto_enabled = auto_install
        if enabled == self._update_auto_enabled and not auto_install_changed:
            return
        if enabled != self._update_auto_enabled:
            self._update_auto_enabled = enabled
            if enabled:
                self._schedule_update_check(500)
            else:
                self._update_heartbeat.stop()
                self._update_check_state = "disabled"
                self._vantage_ui_update_state = "disabled"
                self._refresh_quickbar()
        info = getattr(self._update_controller, "latest_info", None)
        if (auto_install_changed and auto_install and info is not None and
                info.version > CURRENT_VERSION):
            QTimer.singleShot(
                0, lambda: self._start_automatic_companion_update(info))

    def _update_available(self, info):
        self._update_check_state = "ready"
        self._refresh_quickbar()
        if self._start_automatic_companion_update(info):
            return
        self._schedule_update_toast()

    def _start_automatic_companion_update(self, info):
        """Start the verified one-click updater only after explicit opt-in."""
        if (not self._update_install_auto_enabled or info is None or
                self._update_controller.busy or
                self._update_toast._one_click_active):
            return False
        self._notified_companion_version = str(info.version)
        ui_version = (
            self._vantage_ui_available_version
            if self._vantage_ui_update_ready else "")
        self._update_toast.show_updates(
            info=info, vantage_ui_version=ui_version)
        self._update_toast.start_one_click_update()
        return True

    def _vantage_ui_update_state_changed(self, snapshot):
        """Fold independent VantageUI discovery into the shared update UX."""
        snapshot = snapshot if isinstance(snapshot, dict) else {}
        installed = str(snapshot.get("installed") or "").strip()
        available = str(snapshot.get("available") or "").strip()
        ready = bool(
            installed and available and
            snapshot.get("update_available",
                         version_is_newer(installed, available)))
        checking = bool(snapshot.get("checking", False))
        error = str(snapshot.get("check_error") or "").strip()
        self._vantage_ui_update_ready = ready
        self._vantage_ui_available_version = available
        self._vantage_ui_update_error = error
        self._vantage_ui_update_state = (
            "checking" if checking else
            "ready" if ready else
            "retrying" if error and self._update_auto_enabled else
            "disabled" if not self._update_auto_enabled else "idle")
        self._refresh_quickbar()

        if not ready:
            self._notified_vantage_ui_version = ""
        self._schedule_update_toast()

    def _schedule_update_toast(self):
        """Coalesce the two release channels into one quiet announcement."""
        timer = getattr(self, "_update_toast_batch_timer", None)
        if timer is not None:
            timer.start()

    def _show_pending_update_toast(self):
        """Present one atomic, non-interactive summary of pending products."""
        dialog = self._update_dialog_instance
        if dialog is not None and dialog.isVisible():
            return
        info = getattr(self._update_controller, "latest_info", None)
        if info is not None and info.version <= CURRENT_VERSION:
            info = None
        ui_version = (
            self._vantage_ui_available_version
            if self._vantage_ui_update_ready else "")
        companion_version = str(info.version) if info is not None else ""
        signature = (companion_version, ui_version)
        notified = (
            self._notified_companion_version,
            self._notified_vantage_ui_version)
        if not any(signature):
            self._update_toast.hide()
            return
        if signature == notified:
            return
        self._notified_companion_version = companion_version
        self._notified_vantage_ui_version = ui_version
        self._update_toast.show_updates(
            info=info, vantage_ui_version=ui_version)

    def install_quick_update(self, info, staged_path, toast=None):
        """Finish an explicitly clicked one-step update."""
        try:
            self._update_controller.launch_installer(info, staged_path)
        except (OSError, RuntimeError, ValueError) as error:
            if toast:
                toast._failed(f"Update could not start: {error}")
            return False
        self.exit_for_verified_update()
        return True

    def exit_for_verified_update(self):
        """Finish a verified handoff without changing the user's layout."""
        self._update_heartbeat.stop()
        self._system_tray.setVisible(False)
        # Parser close handlers otherwise treat Qt's shutdown as a person
        # closing every tool and can write transitional hidden/toggled state.
        # The verified checkpoint has already persisted gameplay state.
        config.APP_EXIT = True
        self.quit()

    def checkpoint_for_update(self):
        """Persist and verify preferences and timers before an EXE handoff."""
        spells = None
        handoff_frozen = False

        def cancel_spell_handoff():
            nonlocal handoff_frozen
            cancel = getattr(spells, 'cancel_update_handoff', None)
            if handoff_frozen and callable(cancel):
                cancel()
            handoff_frozen = False

        try:
            for parser in self._parsers:
                parser._save_geometry()
            spells = self._parsers_dict.get('spells')
            timers = self._parsers_dict.get('timers')
            if spells is not None:
                begin_handoff = getattr(spells, 'begin_update_handoff', None)
                if callable(begin_handoff):
                    spell_rows = begin_handoff()
                    handoff_frozen = True
                else:
                    spells.checkpoint_runtime_state()
                    spell_rows = copy.deepcopy(
                        config.data.get('spells', {}).get(
                            'active_timer_state', []))
            else:
                spell_rows = copy.deepcopy(
                    config.data.get('spells', {}).get(
                        'active_timer_state', []))
            write_spell_handoff(spell_rows)
            if timers is not None:
                timers.checkpoint_view_geometries()
                timers.checkpoint_runtime_state()
            device_sync = getattr(self, '_device_sync_instance', None)
            sync_checkpoint = getattr(
                device_sync, 'checkpoint_for_update', None)
            if callable(sync_checkpoint) and not sync_checkpoint():
                cancel_spell_handoff()
                return False
            timer_rows = copy.deepcopy(
                config.data.get('timers', {}).get('items', []))
            settings_snapshot = copy.deepcopy(config.data)
            config.save()
            verified = config.verify_update_checkpoint(
                spell_rows, timer_rows, settings_snapshot)
            if not verified:
                cancel_spell_handoff()
            return verified
        except Exception:
            # The installer treats False as a hard cancellation and leaves the
            # current Vantage process, tray, and windows running.
            cancel_spell_handoff()
            return False

    def cancel_update_handoff(self):
        """Resume live spell persistence after an updater launch failure."""
        spells = self._parsers_dict.get('spells')
        cancel = getattr(spells, 'cancel_update_handoff', None)
        if callable(cancel):
            cancel()

    def show_update_dialog(self):
        self.clear_update_receipt()
        if self._update_dialog_instance is None:
            from vantage.helpers.updater import UpdateDialog
            vantage_ui = self._parsers_dict.get("vantage_ui")
            quickbar = self._parsers_dict.get("quickbar")
            self._update_dialog_instance = UpdateDialog(
                self._update_controller, vantage_ui=vantage_ui,
                open_vantage_ui=self.open_vantage_ui,
                update_vantage_ui=self.start_vantage_ui_update,
                restore_focus=(
                    lambda: quickbar.restore_action_focus("updates")
                    if quickbar is not None else None))
        self._update_dialog_instance.open_and_check()

    def clear_update_receipt(self):
        """Acknowledge the persistent post-restart receipt on explicit open."""
        if not getattr(self, "_last_update_success", ""):
            return False
        self._last_update_success = ""
        self._refresh_quickbar()
        return True

    def open_vantage_ui(self):
        """Open, never toggle closed, the independent VantageUI surface."""
        panel = self._parsers_dict.get("vantage_ui")
        if panel is None:
            return False
        if not panel.isVisible():
            panel.toggle()
        else:
            panel.raise_()
            panel.activateWindow()
            QTimer.singleShot(0, lambda: panel.path_edit.setFocus(
                Qt.FocusReason.OtherFocusReason))
        return True

    def start_vantage_ui_update(self):
        """Open VantageUI and start its one-click verified install/update."""
        panel = self._parsers_dict.get("vantage_ui")
        if panel is None or not self.open_vantage_ui():
            return False
        return panel.install_or_update()

    def new_version_available(self):
        latest = getattr(self, '_update_controller', None)
        info = latest.latest_info if latest else None
        return bool(info and info.version > CURRENT_VERSION)

    def vantage_ui_update_available(self):
        """Return true only for an installed, older VantageUI skin."""
        return bool(getattr(self, "_vantage_ui_update_ready", False))

    def available_update_products(self):
        """Describe verified pending updates for compact status surfaces."""
        products = {}
        latest = getattr(self, '_update_controller', None)
        info = latest.latest_info if latest else None
        if info is not None and info.version > CURRENT_VERSION:
            products["Vantage"] = str(info.version)
        if self.vantage_ui_update_available():
            products["VantageUI"] = str(
                getattr(self, "_vantage_ui_available_version", ""))
        return products

    def show_mobile_share(self):
        dialog = self._mobile_dialog
        dialog.refresh()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def show_device_sync(self):
        """Open the account-free persistent multi-PC sync setup."""
        self._ensure_device_sync()
        self._device_sync_instance.start()
        dialog = self._device_sync_dialog_instance
        dialog.refresh()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def show_notification_history(self):
        """Open searchable session evidence without replaying any audio."""
        if self._notification_history_dialog is None:
            quickbar = self._parsers_dict.get("quickbar")
            self._notification_history_dialog = \
                QuickBarNotificationHistoryDialog(self, quickbar)
            if quickbar is not None:
                def restore_history_focus(_result):
                    button = quickbar.notification_rail.history_button
                    if quickbar.isVisible() and button.isEnabled():
                        button.setFocus(Qt.FocusReason.OtherFocusReason)
                self._notification_history_dialog.finished.connect(
                    restore_history_focus)
        dialog = self._notification_history_dialog
        dialog.refresh()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        QTimer.singleShot(
            0, lambda: dialog.search.setFocus(
                Qt.FocusReason.OtherFocusReason))
        return dialog

    def show_support(self):
        """Open voluntary support externally; Vantage never handles payment data."""
        from vantage.helpers.about import SUPPORT_URL, open_external_url
        return open_external_url(SUPPORT_URL)

    def show_about(self):
        if self._about_dialog_instance is None:
            from vantage.helpers.about import AboutDialog
            self._about_dialog_instance = AboutDialog(
                str(CURRENT_VERSION))
        self._about_dialog_instance.show()
        self._about_dialog_instance.raise_()
        self._about_dialog_instance.activateWindow()

    def show_triggers(self, parent=None, owner=None):
        """Open the existing editor, independently of the Buffs window.

        The Spells parser remains the sole trigger runtime. Showing/reopening
        this cached nonmodal editor never enables monitoring or resets rows.
        """
        owner = owner or parent or self._parsers_dict.get("quickbar")
        dialog = self._triggers_dialog_instance
        if dialog is None:
            from vantage.helpers.settings import CustomTriggerSettings
            dialog = CustomTriggerSettings(parent=owner)
            dialog.setModal(False)
            dialog.setWindowModality(Qt.WindowModality.NonModal)
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
            dialog.finished.connect(
                lambda _result, current=dialog:
                self._restore_triggers_focus(current))
            dialog.destroyed.connect(
                lambda _object=None, current=dialog:
                self._forget_triggers_dialog(current))
            self._triggers_dialog_instance = dialog
        else:
            was_visible = dialog.isVisible()
            if owner is not None and dialog.parentWidget() is not owner:
                dialog.setParent(owner, dialog.windowFlags())
            # Reflect settings edited elsewhere only after this window was
            # closed. Raising an already open editor must not erase a draft.
            if not was_visible:
                dialog._load_from_config()
        dialog._triggers_owner = owner
        surface = getattr(owner, "scaled_surface", getattr(owner, "_surface", owner))
        dialog._triggers_focus_target = (
            surface.focusWidget() if surface is not None else None)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        self._refresh_quickbar()
        return dialog

    def _forget_triggers_dialog(self, dialog):
        if self._triggers_dialog_instance is dialog:
            self._triggers_dialog_instance = None
            bar = self._parsers_dict.get("quickbar")
            if bar is not None:
                bar._dialog_targets.pop(dialog, None)
            QTimer.singleShot(0, self._refresh_quickbar)

    def _restore_triggers_focus(self, dialog):
        """Return to the exact launcher without spawning another dialog."""
        self._refresh_quickbar()
        owner = getattr(dialog, "_triggers_owner", None)
        if owner is None:
            return
        restore_action = getattr(owner, "restore_action_focus", None)
        if callable(restore_action):
            restore_action("triggers")
            return
        target = getattr(dialog, "_triggers_focus_target", None)

        def restore_launcher():
            try:
                if not owner.isVisible():
                    return
                owner.raise_()
                owner.activateWindow()
                QApplication.setActiveWindow(owner)
                scene = getattr(owner, "_dialog_scene", None)
                proxy = getattr(owner, "_dialog_proxy", None)
                if scene is not None and proxy is not None:
                    scene.setFocusItem(proxy)
                if target is not None and target.isEnabled():
                    target.setFocus(Qt.FocusReason.OtherFocusReason)
            except RuntimeError:
                # The owning window may have been destroyed during shutdown.
                return

        QTimer.singleShot(0, restore_launcher)

    def show_spell_library(self):
        """Open the lazy P99 spell and class-skill catalog."""
        if self._spell_library_dialog is None:
            from vantage.helpers.spell_library import SpellLibraryDialog
            self._spell_library_dialog = SpellLibraryDialog(
                self._parsers_dict.get("market"),
                self._parsers_dict.get("spells"))
        self._spell_library_dialog.show()
        self._spell_library_dialog.raise_()
        self._spell_library_dialog.activateWindow()

    def _mobile_snapshot(self):
        snapshot = self._parsers_dict["timers"].mobile_snapshot()
        snapshot["market"] = self._parsers_dict["market"].mobile_snapshot()
        snapshot["buffs"] = self._parsers_dict["spells"].mobile_snapshot()
        snapshot["guild"] = self._parsers_dict["opendkp"].mobile_snapshot()
        quests = self._parsers_dict["quests"]
        quests.ensure_catalog_refresh()
        snapshot["quests"] = quests.mobile_snapshot()
        snapshot["zones"] = self._parsers_dict["zones"].mobile_snapshot()
        return snapshot

    def _mobile_browse_action(self, action, target):
        """Apply a private, read-only catalog navigation request."""
        if action == "guild":
            return self._parsers_dict["opendkp"].mobile_select(target)
        if action == "zone":
            return self._parsers_dict["zones"].mobile_select(target)
        if action == "quest":
            return self._parsers_dict["quests"].mobile_select(target)
        return False
