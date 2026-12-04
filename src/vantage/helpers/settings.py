import csv
import functools
import re
from pathlib import Path

from PySide6.QtCore import (
    QEvent, Qt, QObject, QSize, QTimer, Signal, QStringListModel)
from PySide6.QtGui import QColor, QAccessible, QAccessibleAnnouncementEvent
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QFormLayout, QFrame,
                             QHeaderView, QHBoxLayout, QLabel, QListWidget,
                             QListWidgetItem, QInputDialog, QMenu,
                             QDoubleSpinBox, QSlider, QSpinBox, QStackedWidget,
                             QPushButton, QPlainTextEdit,
                             QSplitter, QTableWidget, QTableWidgetItem,
                             QTabBar, QTabWidget, QToolButton, QTreeWidget,
                             QTreeWidgetItem,
                             QTreeWidgetItemIterator, QVBoxLayout,
                             QWidget, QComboBox, QLineEdit,
                             QMessageBox, QColorDialog, QApplication, QFileDialog,
                             QCompleter)

from vantage.helpers import config, text_time_to_seconds
from vantage.helpers.audio import (
    DEFAULT_SOUND, add_custom_sound_to_combo, audio_preflight, play_alert,
    audio_muted, master_volume, set_audio_muted, set_master_volume,
    set_sound_combo_value, speak_text,
    speech_voice_names,
    unavailable_voice_label, vantage_command_voice_description,
    vantage_command_voice_label)
from vantage.helpers.notification_routes import (
    DELIVERY_CHOICES, NOTIFICATION_ROUTES, STARTING_DELIVERY_CHOICES,
    apply_starting_delivery, normalized_route_settings)
from vantage.helpers.icons import game_icon
from vantage.helpers.friends_manager import FriendsManagerDialog
from vantage.helpers.gina_import import (
    GinaImportError, import_gina_package, import_vantage_package_bytes,
    serialize_gina_package, serialize_vantage_package)
from vantage.helpers.portable import store_portable_file
from vantage.helpers.quickbar_items import QUICKBAR_ITEMS
from vantage.helpers.responsive import (
    ResponsiveActionBar, ensure_tab_tooltips, polish_form, scrollable)
from vantage.helpers.respawn_catalog import RESPAWN_CATALOG
from vantage.helpers.scaled_dialog import UniformScaleDialog
from vantage.helpers.trigger_groups import (
    group_ancestors, group_state, group_style, normalize_group_path,
    normalize_trigger_color, normalize_trigger_groups, set_group_enabled,
    set_group_style)
from vantage.parsers.spells import (
    CustomTrigger, compile_trigger_pattern, dynamic_timer_seconds,
    render_trigger_text, trigger_match_allowed, match_trigger_pattern)

class SettingsSignals(QObject):
    config_updated = Signal()
    spell_triggers_updated = Signal()

    def __init__(self):
        super().__init__()

WHATS_THIS_CASTING_WINDOW = """The Casting Window is a range of time in which the spell you are casting will land.
Vantage limits parsing successful casts for the spell to only within that window. This disables Vantage from using other players'
successful casts as yours.  It will also enable the ability to parse Group, Bard, and AOE spells.  The size of the buffer
window is equal to (2 x casting_window_buffer) + 1 msec.
""".replace('\n', ' ')

WHATS_THIS_CASTING_BUFFER = """The Casting Window Buffer will widen the Casting Window to accept successful casts.
If you are laggy or group spells are not parsing all successful targets, you may need to widen this.  On the other hand,
if you are getting too much interference from other's successful casts, you may want to lessen the buffer.
""".replace('\n', ' ')

WHATS_THIS_PVP_DURATION = """Within spells_us.txt, there are secondary timers that, from my limited testing, seem to be
the duration of debuffs when you cast on yourself.  Are these timers that coincide with PVP?  I don't know, I don't play
on Red.  Using the 'PvP Duration' will use the secondary timers for non beneficiary spells and will use the primary
durations for all good buffs.
""".replace('\n', ' ')

WHATS_THIS_ITEM_TRIGGERS = """Tracks P99 item clicks by correlating your item's glow line with the spell landing. Instant
item-only self effects are recognized from spells_us when no casting line exists. The timer shows the effect name and its
tooltip identifies the item source when the log provides it.
""".replace('\n', ' ')

WHATS_THIS_SHARING = """Your location can be shared with others via a central location server. If you enable this, you
agree to send and receive location data via a third-party server. The only data other players can see is your character
name and the zone+loc you send. Nothing personally identifiable will be visible beyond this.
""".replace('\n', ' ')

WHATS_THIS_CLICKTHROUGH = """When set, the window will not capture mouse clicks, so your click will go through to
whatever is below it. Practically, this means you can still interact with EverQuest *through* the Vantage
window.""".replace('\n', ' ')


class InheritedColorPicker(QWidget):
    """Compact color picker with an explicit inheritance state."""

    def __init__(self, inherit_label, parent=None):
        super().__init__(parent)
        self._value = ''
        self._inherit_label = inherit_label
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        self.choose = QPushButton()
        self.choose.setToolTip('Choose a custom text color for this scope')
        self.choose.setAccessibleName('Choose text color')
        self.choose.clicked.connect(self._choose)
        layout.addWidget(self.choose, 1)
        self.clear = QPushButton('Inherit')
        self.clear.setToolTip(inherit_label)
        self.clear.setAccessibleName('Inherit text color')
        self.clear.clicked.connect(lambda: self.set_value(''))
        layout.addWidget(self.clear)
        self.set_value('')

    def value(self):
        return self._value

    def set_value(self, value):
        self._value = normalize_trigger_color(value)
        if self._value:
            color = QColor(self._value)
            foreground = '#111318' if color.lightness() > 145 else '#F4EBD8'
            self.choose.setText(self._value)
            self.choose.setStyleSheet(
                f'background-color: {self._value}; color: {foreground};')
            self.clear.setEnabled(True)
        else:
            self.choose.setText('Inherited')
            self.choose.setStyleSheet('')
            self.clear.setEnabled(False)

    def _choose(self):
        initial = QColor(self._value or '#F2EAD8')
        color = QColorDialog.getColor(initial, self, 'Trigger text color')
        if color.isValid():
            self.set_value(color.name())


class GinaImportPreviewDialog(UniformScaleDialog):
    """Review and selectively commit data-only imported triggers."""

    def __init__(self, triggers, parent=None):
        super().__init__(
            QSize(820, 470), parent, minimum_size=QSize(246, 141),
            initial_size=QSize(656, 376))
        self.setWindowTitle('Vantage · Review Trigger Import')
        self._batch = triggers
        self._rows = []
        root = QVBoxLayout(self.scaled_surface)
        intro = QLabel(
            'Imported triggers start disabled. Packaged WAV sounds are held in '
            'memory and copied only for selected triggers; external executable '
            'content and outside audio paths are never loaded.')
        intro.setObjectName('TriggerTokenLegend')
        intro.setWordWrap(True)
        intro.setToolTip(
            'Cancel leaves no imported audio behind. External file paths are '
            'replaced with safe gallery sounds.')
        root.addWidget(intro)
        compatibility = QLabel(
            f"{getattr(triggers, 'format_name', 'Trigger pack')} · "
            "data-only import, not complete GINA service compatibility. "
            "Vantage uses one Sound or Voice route per phase, not both together.")
        compatibility.setObjectName('TriggerTokenLegend')
        compatibility.setTextFormat(Qt.TextFormat.PlainText)
        compatibility.setWordWrap(True)
        root.addWidget(compatibility)
        warnings = getattr(triggers, 'warnings', [])
        self.compatibility_warnings = QLabel('\n'.join(
            f"{entry.get('trigger') or 'Pack'} · {entry.get('message', '')}"
            for entry in warnings))
        self.compatibility_warnings.setObjectName('CombatDataNotice')
        self.compatibility_warnings.setTextFormat(Qt.TextFormat.PlainText)
        self.compatibility_warnings.setWordWrap(True)
        self.compatibility_warnings.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        self.compatibility_warnings.setAccessibleName('Trigger pack compatibility warnings')
        self._warning_scroll = scrollable(
            self.compatibility_warnings, 'TriggerImportWarnings')
        self._warning_scroll.setMaximumHeight(140)
        self._warning_scroll.setVisible(bool(warnings))
        root.addWidget(self._warning_scroll)
        self.table = QTableWidget(0, 6)
        self.table.setObjectName('TriggerImportReviewTable')
        self.table.setAccessibleName('Imported trigger review')
        self.table.setAccessibleDescription(
            'Review imported triggers and choose which rows to include.')
        self.table.setHorizontalHeaderLabels(
            ('Import', 'Name', 'Search text', 'Timer', 'Actions', 'Review notes'))
        header_tips = (
            'Include or exclude this trigger from the import',
            'Imported trigger name', 'Log text or regular expression to match',
            'Imported countdown or stopwatch duration',
            'Safe actions retained from the imported trigger',
            'Unsupported settings, invalid patterns, or substituted audio to review')
        for column, tooltip in enumerate(header_tips):
            self.table.horizontalHeaderItem(column).setToolTip(tooltip)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setToolTip(
            'Review every trigger and uncheck anything you do not want to import')
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(
            3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(
            4, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(
            5, QHeaderView.ResizeMode.Stretch)
        for trigger in triggers:
            row = self.table.rowCount()
            self.table.insertRow(row)
            include = QCheckBox()
            include.setChecked(True)
            include.setAccessibleName(f'Import {trigger.name}')
            include.setToolTip(f'Include or exclude {trigger.name}')
            check_host = QWidget()
            check_layout = QHBoxLayout(check_host)
            check_layout.setContentsMargins(5, 0, 5, 0)
            check_layout.addWidget(include, 0, Qt.AlignmentFlag.AlignCenter)
            self.table.setCellWidget(row, 0, check_host)
            timer = trigger.time if trigger.timer_type != 'none' else '—'
            actions = []
            if trigger.alert_text:
                actions.append('Text')
            delivery = (triggers.preview_audio_delivery(trigger, 'basic')
                        if hasattr(triggers, 'preview_audio_delivery') else trigger.audio_delivery('basic'))
            if delivery == 'tts' and trigger.tts_text:
                actions.append('TTS')
            if delivery == 'sound' and trigger.sound_path:
                actions.append(
                    'Pack WAV' if (
                        hasattr(triggers, 'has_embedded_audio') and
                        triggers.has_embedded_audio(trigger, 'sound_path'))
                    else 'Gallery sound')
            elif (delivery == 'sound' and hasattr(triggers, 'has_embedded_audio')
                  and triggers.has_embedded_audio(trigger, 'sound_path')):
                actions.append('Pack WAV')
            if trigger.end_patterns:
                actions.append('Ender')
            if trigger.text_color:
                actions.append(trigger.text_color)
            notes = (triggers.warnings_for(trigger)
                     if hasattr(triggers, 'warnings_for') else [])
            for column, value in enumerate((
                    trigger.name, trigger.text, timer,
                    ' · '.join(actions) or 'Match only',
                    '\n'.join(entry['message'] for entry in notes) or 'No conversion warnings'), 1):
                item = QTableWidgetItem(str(value))
                item.setToolTip(str(value))
                self.table.setItem(row, column, item)
            self._rows.append((include, trigger))
        root.addWidget(self.table, 1)
        actions = QHBoxLayout()
        select_all = QPushButton('All')
        select_all.setToolTip('Select every imported trigger')
        select_all.clicked.connect(
            lambda: self._set_all(True))
        select_none = QPushButton('None')
        select_none.setToolTip('Clear every imported trigger selection')
        select_none.clicked.connect(
            lambda: self._set_all(False))
        cancel = QPushButton('Cancel')
        cancel.setToolTip('Close without importing anything')
        cancel.clicked.connect(self.reject)
        commit = QPushButton('Import selected')
        commit.setObjectName('PrimaryAction')
        commit.setToolTip('Add the checked triggers as disabled editable copies')
        commit.clicked.connect(self.accept)
        actions.addWidget(select_all)
        actions.addWidget(select_none)
        actions.addStretch(1)
        actions.addWidget(cancel)
        actions.addWidget(commit)
        root.addLayout(actions)

    def _set_all(self, checked):
        for checkbox, _trigger in self._rows:
            checkbox.setChecked(checked)

    def selected_triggers(self):
        return [trigger for checkbox, trigger in self._rows
                if checkbox.isChecked()]


class SettingsWindow(UniformScaleDialog):

    def __init__(self, section=None, parent=None):
        super().__init__(
            QSize(720, 520), parent, minimum_size=QSize(216, 156),
            initial_size=QSize(612, 442))
        self._scoped_section = str(section or '').strip()
        self.setWindowTitle(
            f'Vantage · {self._scoped_section} Settings'
            if self._scoped_section else 'Vantage · Settings')
        self._master_volume_before_edit = master_volume()
        self._settings_saved = False

        layout = QVBoxLayout()

        self._section_combo = QComboBox()
        self._section_combo.setAccessibleName('Settings section')
        self._section_combo.setToolTip(
            'Choose a settings section when the compact section selector is visible')
        self._section_combo.setVisible(False)
        self._section_combo.currentIndexChanged.connect(
            lambda index: self._list_widget.setCurrentRow(index))
        layout.addWidget(self._section_combo)

        top_layout = QHBoxLayout()
        self._list_widget = QListWidget()
        self._list_widget.setObjectName('SettingsList')
        self._list_widget.setAccessibleName('Settings section list')
        self._list_widget.setToolTip(
            'Choose General, Triggers, Sounds, Maps, Timers, Combat, Market, '
            'Sharing, Quick Bar, or Appearance')
        self._list_widget.setIconSize(QSize(15, 15))
        self._list_widget.setSpacing(1)
        self._list_widget.setUniformItemSizes(True)
        self._list_widget.setMovement(QListWidget.Movement.Static)
        self._list_widget.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self._list_widget.currentItemChanged.connect(self._switch_stack)
        self._widget_stack = QStackedWidget()
        self._widget_stack.setObjectName('SettingsStack')
        top_layout.addWidget(self._list_widget, 0)
        top_layout.addWidget(self._widget_stack, 1)
        self._color_dialogs = dict()
        self._notification_sound_combos = []
        self._notification_route_widgets = []
        self._trigger_sound_routes = []
        self._trigger_audio_routes = []
        self._trigger_audio_mutes = []

        settings = self._create_settings()
        if settings:
            section_icons = {
                'General': 'settings', 'Buffs & Triggers': 'spells', 'Maps': 'map',
                'Smart Timers': 'timer', 'Combat': 'combat',
                'Heal Chain': 'heal',
                'Market': 'market',
                'Sounds': 'ph-pulse',
                'Sharing': 'spawn', 'Appearance': 'compact',
                'Quick Bar': 'compact',
            }
            visible_sections = (
                {self._scoped_section} if self._scoped_section else
                {'General', 'Sounds', 'Sharing', 'Appearance'})
            self._visible_sections = set(visible_sections)
            for setting_name, stacked_widget in settings:
                if setting_name not in visible_sections:
                    # _create_settings also registers route/trigger controls
                    # used by save/preview helpers. Keep excluded pages alive
                    # without exposing them in this scoped window.
                    stacked_widget.setParent(self.scaled_surface)
                    stacked_widget.hide()
                    continue
                item = QListWidgetItem(game_icon(
                    section_icons.get(setting_name, 'settings')), setting_name)
                item.setToolTip(f'Open the {setting_name} settings section')
                self._list_widget.addItem(item)
                self._section_combo.addItem(
                    game_icon(section_icons.get(setting_name, 'settings')),
                    setting_name)
                combo_index = self._section_combo.count() - 1
                self._section_combo.setItemData(
                    combo_index, f'Open the {setting_name} settings section',
                    Qt.ItemDataRole.ToolTipRole)
                page_layout = stacked_widget.layout()
                if isinstance(page_layout, QFormLayout):
                    polish_form(page_layout)
                page_scroll = scrollable(
                    stacked_widget, 'SettingsPageScroll')
                page_scroll.setAccessibleName(f'{setting_name} settings')
                page_scroll.setAccessibleDescription(
                    f'Scrollable {setting_name} settings page')
                self._widget_stack.addWidget(page_scroll)

            self._list_widget.setCurrentRow(0)
            if self._scoped_section:
                self.select_section(self._scoped_section)
                # A feature-owned settings surface shows only that feature;
                # it is not a disguised route back into the global settings
                # directory. Save/Cancel and the complete page stay intact.
                self._list_widget.hide()
                self._section_combo.hide()
                self._widget_stack.setAccessibleName(
                    f'{self._scoped_section} settings')
        self._list_widget.setMaximumWidth(
            self._list_widget.minimumSizeHint().width())

        self._list_widget.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        buttons = QWidget()
        buttons.setObjectName('SettingsButtons')
        buttons_layout = QHBoxLayout()
        buttons_layout.setContentsMargins(0, 0, 0, 0)
        self._save_button = QPushButton('Save')
        self._save_button.setObjectName('PrimaryAction')
        self._save_button.setIcon(game_icon('spawn'))
        self._save_button.setAutoDefault(False)
        self._save_button.setAccessibleName('Save Vantage settings')
        self._save_button.setToolTip(
            'Save every changed setting and close this window')
        self._save_button.clicked.connect(self._save)
        buttons_layout.addWidget(self._save_button)
        self._cancel_button = QPushButton('Cancel')
        self._cancel_button.setAutoDefault(False)
        self._cancel_button.setAccessibleName('Cancel Vantage settings')
        self._cancel_button.setToolTip(
            'Discard unsaved changes and close this window')
        self._cancel_button.clicked.connect(self._cancelled)
        buttons_layout.addWidget(self._cancel_button)
        buttons_layout.insertStretch(0)
        buttons.setLayout(buttons_layout)
        layout.addLayout(top_layout, 1)
        layout.addWidget(buttons, 0)

        self.scaled_surface.setLayout(layout)

        if self._scoped_section:
            self._scoped_focus_controls = self._scoped_page_controls()
            for control in self._scoped_focus_controls:
                control.installEventFilter(self)
        else:
            self._scoped_focus_controls = []

        self._set_values()

    def _save(self):
        for stacked_widget in self._widget_stack.findChildren(QFrame):
            for widget in stacked_widget.children():
                wt = type(widget)
                if wt == QCheckBox and ':' in widget.objectName():
                    key1, key2 = widget.objectName().split(':')
                    config.data[key1][key2] = widget.isChecked()
                elif wt == QSpinBox:
                    key1, key2 = widget.objectName().split(':')
                    config.data[key1][key2] = widget.value()
                elif wt == QSlider and ':' in widget.objectName():
                    key1, key2 = widget.objectName().split(':')
                    config.data[key1][key2] = widget.value()
                elif wt == QLineEdit:
                    key1, key2 = widget.objectName().split(':')
                    config.data[key1][key2] = widget.text()
                elif wt == QComboBox and ':' in widget.objectName():
                    key1, key2 = widget.objectName().split(':')
                    config.data[key1][key2] = widget.currentData()
        for widget in self._color_dialogs.values():
            wt = type(widget)
            if wt == QColorDialog:
                key1, key2 = widget.objectName().split(':')
                hexcolor = hex(widget.currentColor().rgb()).replace('0xff', '#')
                config.data[key1][key2] = hexcolor
        trigger_sounds_changed = False
        if 'Sounds' in self._visible_sections:
            custom_timers = config.data.get(
                'spells', {}).get('custom_timers', [])
            for route in self._trigger_audio_routes:
                item = next((row for row in custom_timers
                             if isinstance(row, list) and row and
                             row[0] == route['name']), None)
                if item is None:
                    continue
                if self._apply_trigger_audio_route(item, route):
                    trigger_sounds_changed = True
            for name, mute in self._trigger_audio_mutes:
                if mute.isChecked() == mute._saved_trigger_mute:
                    continue
                item = next((row for row in custom_timers
                             if isinstance(row, list) and row and row[0] == name), None)
                if item is not None:
                    trigger = CustomTrigger(*item)
                    trigger.audio_muted = mute.isChecked()
                    item[:] = trigger.to_list()
                    trigger_sounds_changed = True
        if 'Sounds' in self._visible_sections:
            for route_key, delivery, picker in self._notification_route_widgets:
                route = NOTIFICATION_ROUTES[route_key]
                current = normalized_route_settings(
                    config.data.get('sounds', {}).get(
                        'routes', {}).get(route_key), route)
                current['delivery'] = str(delivery.currentData() or 'off')
                if current['delivery'] == 'sound':
                    current['sound'] = str(picker.currentData() or '')
                elif current['delivery'] == 'voice':
                    current['voice'] = str(picker.currentData() or '')
                config.data.setdefault('sounds', {}).setdefault(
                    'routes', {})[route_key] = current
            config.data.setdefault('sounds', {})['starting_delivery'] = str(
                self.audio_starting_style.currentData() or 'sound')
            for route_key, legacy_key in (
                    ('smart_timer', 'timer_default'),
                    ('raid_encounter', 'raid_encounter'),
                    ('market_sale', 'market_sale'),
                    ('death_loop', 'safety_alert')):
                config.data['sounds'][legacy_key] = \
                    config.data['sounds']['routes'][route_key]['sound']
        config.save()
        set_audio_muted(config.data['general'].get('audio_muted', False))
        set_master_volume(config.data['general'].get('master_volume', 100))
        self._master_volume_before_edit = master_volume()
        QApplication.instance()._signals["settings"].config_updated.emit()
        if trigger_sounds_changed:
            QApplication.instance()._signals[
                "settings"].spell_triggers_updated.emit()
        self._settings_saved = True
        self.accept()

    def _cancelled(self):
        set_master_volume(self._master_volume_before_edit)
        self._set_values()
        self.reject()

    def showEvent(self, event):
        # SettingsWindow is retained and shown again by the application. Each
        # editing session needs its own rollback point; a constructor-only
        # snapshot would incorrectly restore a value from an earlier opening.
        self._master_volume_before_edit = master_volume()
        self._settings_saved = False
        self._set_values()
        super().showEvent(event)
        if self._scoped_section:
            QTimer.singleShot(0, self._focus_scoped_page)
        else:
            QTimer.singleShot(
                0, lambda: self._list_widget.setFocus(
                    Qt.FocusReason.ShortcutFocusReason))

    def _focus_scoped_page(self):
        """Give a feature-owned settings window an immediate named target."""
        current = self.scaled_surface.focusWidget()
        if current is not None:
            current.clearFocus()
        self._dialog_view.setAccessibleName(
            f'{self._scoped_section} settings')
        self._dialog_view.setAccessibleDescription(
            f'Feature settings window for {self._scoped_section}')
        self._dialog_view.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def _first_scoped_control(self):
        """Return the first usable control inside the one visible page."""
        page = self._widget_stack.currentWidget()
        if page is None:
            return None
        candidate = page.nextInFocusChain()
        visited = set()
        while candidate is not page and id(candidate) not in visited:
            visited.add(id(candidate))
            if (page.isAncestorOf(candidate) and candidate.isVisibleTo(page)
                    and candidate.isEnabled()
                    and candidate.focusPolicy() != Qt.FocusPolicy.NoFocus):
                return candidate
            candidate = candidate.nextInFocusChain()
        return page

    def _scoped_page_controls(self):
        """Build the visible page's logical keyboard cycle."""
        page = self._widget_stack.currentWidget()
        if page is None:
            return [self._save_button, self._cancel_button]
        controls = []
        candidate = page.nextInFocusChain()
        visited = set()
        while candidate is not page and id(candidate) not in visited:
            visited.add(id(candidate))
            parent = candidate.parentWidget()
            internal_editor = (
                isinstance(candidate, QLineEdit) and
                isinstance(parent, (QSpinBox, QDoubleSpinBox, QComboBox)))
            if (page.isAncestorOf(candidate) and candidate.isVisibleTo(page)
                    and candidate.isEnabled()
                    and candidate.focusPolicy() != Qt.FocusPolicy.NoFocus
                    and not internal_editor
                    and not isinstance(candidate, QTabWidget)):
                controls.append(candidate)
            candidate = candidate.nextInFocusChain()
        controls.extend((self._save_button, self._cancel_button))
        return controls

    def eventFilter(self, watched, event):
        if (self._scoped_section and event.type() == QEvent.Type.KeyPress
                and watched in self._scoped_focus_controls):
            key = event.key()
            shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            tab = key == Qt.Key.Key_Tab and not shift
            backtab = key == Qt.Key.Key_Backtab or (
                key == Qt.Key.Key_Tab and shift)
            if tab or backtab:
                index = self._scoped_focus_controls.index(watched)
                offset = 1 if tab else -1
                target = self._scoped_focus_controls[
                    (index + offset) % len(self._scoped_focus_controls)]
                target.setFocus(
                    Qt.FocusReason.TabFocusReason if tab else
                    Qt.FocusReason.BacktabFocusReason)
                return True
        return super().eventFilter(watched, event)

    def closeEvent(self, _):
        if not self._settings_saved:
            set_master_volume(self._master_volume_before_edit)
        self._set_values()
        self.reject()

    def _switch_stack(self):
        if self._list_widget.selectedIndexes():
            index = self._list_widget.currentRow()
            self._widget_stack.setCurrentIndex(index)
            self._section_combo.blockSignals(True)
            self._section_combo.setCurrentIndex(index)
            self._section_combo.blockSignals(False)

    def select_section(self, section_name):
        """Select a named page before the settings dialog is shown."""
        matches = self._list_widget.findItems(
            str(section_name), Qt.MatchFlag.MatchExactly)
        if matches:
            self._list_widget.setCurrentItem(matches[0])

    def resizeEvent(self, event):
        super().resizeEvent(event)

    def _set_values(self):
        for stacked_widget in self._widget_stack.findChildren(QFrame):
            for widget in stacked_widget.children():
                wt = type(widget)
                if wt == QCheckBox and ':' in widget.objectName():
                    key1, key2 = widget.objectName().split(':')
                    widget.setChecked(config.data[key1][key2])
                    if key1 == 'sharing' and key2 == 'player_name_override' \
                            and not config.data[key1][key2]:
                        self.sharing_player_name.setDisabled(True)
                elif wt == QSpinBox:
                    key1, key2 = widget.objectName().split(':')
                    widget.setValue(config.data[key1][key2])
                elif wt == QSlider and ':' in widget.objectName():
                    key1, key2 = widget.objectName().split(':')
                    widget.setValue(config.data[key1][key2])
                elif wt == QLineEdit:
                    key1, key2 = widget.objectName().split(':')
                    widget.setText(config.data[key1][key2])
                elif wt == QComboBox and ':' in widget.objectName():
                    key1, key2 = widget.objectName().split(':')
                    value = config.data[key1][key2]
                    index = widget.findData(value)
                    if index >= 0:
                        widget.setCurrentIndex(index)
                    else:
                        set_sound_combo_value(widget, value)
                elif wt == QPushButton and widget.objectName():
                    # Using QPushButton as a poor-man's rectangle
                    key1, key2 = widget.objectName().split(':')
                    hexcolor = config.data[key1][key2]
                    widget.setStyleSheet(
                        "background-color: {0}; "
                        "border: 4px solid {0};".format(hexcolor))
        for widget in self._color_dialogs.values():
            wt = type(widget)
            if wt == QColorDialog:
                key1, key2 = widget.objectName().split(':')
                hexcolor = config.data[key1][key2]
                intcolor = int(hexcolor.replace('#', '0xff'), 16)
                widget.setCurrentColor(QColor(intcolor))
        custom_timers = config.data.get('spells', {}).get('custom_timers', [])
        for route in self._trigger_audio_routes:
            item = next((row for row in custom_timers
                         if isinstance(row, list) and row and
                         row[0] == route['name']), None)
            if item is not None:
                self._set_trigger_audio_route_values(
                    route, CustomTrigger(*item))
        for name, mute in self._trigger_audio_mutes:
            row = next((item for item in custom_timers
                        if isinstance(item, list) and item and item[0] == name), None)
            value = CustomTrigger(*row).audio_muted if row is not None else False
            mute.setChecked(value)
            mute._saved_trigger_mute = value
        for route_key, delivery, picker in self._notification_route_widgets:
            values = normalized_route_settings(
                config.data.get('sounds', {}).get('routes', {}).get(route_key),
                NOTIFICATION_ROUTES[route_key])
            index = delivery.findData(values['delivery'])
            delivery.setCurrentIndex(max(0, index))
            self._populate_route_picker(
                route_key, delivery, picker, values=values)
        if hasattr(self, 'audio_starting_style'):
            wanted = config.data.get('sounds', {}).get(
                'starting_delivery', 'sound')
            index = self.audio_starting_style.findData(wanted)
            self.audio_starting_style.setCurrentIndex(max(0, index))
            self.audio_starting_style_status.setText(
                'Choose a style and apply it. Nothing changes until Apply, '
                'and nothing is stored until Save.')

    @staticmethod
    def _trigger_audio_fields(stage):
        if stage == 'basic':
            return {
                'delivery': 'delivery', 'sound': 'sound_path',
                'text': 'tts_text', 'voice': 'tts_voice',
                'volume': 'tts_volume', 'pitch': 'tts_pitch',
                'interrupt': 'interrupt_speech',
            }
        prefix = f'timer_{stage}_'
        return {key: prefix + suffix for key, suffix in (
            ('delivery', 'delivery'), ('sound', 'sound'), ('text', 'tts'),
            ('voice', 'voice'), ('volume', 'volume'), ('pitch', 'pitch'),
            ('interrupt', 'interrupt'))}

    @staticmethod
    def _trigger_audio_route_state(route):
        return {
            'delivery': str(route['delivery'].currentData() or 'off'),
            'sound': str(route['sound'].currentData() or ''),
            'text': route['text'].text().strip(),
            'voice': str(route['voice'].currentData() or ''),
            'volume': route['volume'].value(),
            'pitch': route['pitch'].value(),
            'interrupt': route['interrupt'].isChecked(),
        }

    def _set_trigger_audio_route_values(self, route, trigger):
        fields = self._trigger_audio_fields(route['stage'])
        set_sound_combo_value(route['sound'], getattr(trigger, fields['sound']))
        route['sound'].setItemText(route['sound'].findData(''), 'Off (no audio)')
        route['sound']._saved_trigger_sound = str(route['sound'].currentData() or '')
        route['text'].setText(getattr(trigger, fields['text']))
        CustomTriggerSettings._set_voice_combo(
            route['voice'], getattr(trigger, fields['voice']))
        route['volume'].setValue(getattr(trigger, fields['volume']))
        route['pitch'].setValue(getattr(trigger, fields['pitch']))
        route['interrupt'].setChecked(getattr(trigger, fields['interrupt']))
        wanted = trigger.configured_audio_delivery(route['stage'])
        route['delivery'].setCurrentIndex(route['delivery'].findData(wanted))
        self._trigger_audio_route_changed(route)
        route['saved'] = self._trigger_audio_route_state(route)
        route['status'].clear()
        route['status'].setVisible(False)

    def _apply_trigger_audio_route(self, item, route):
        """Merge edited audio fields by name; retain other settings and phases."""
        current = self._trigger_audio_route_state(route)
        saved = route['saved']
        changed = {key for key, value in current.items() if value != saved[key]}
        if not changed:
            return False
        trigger = CustomTrigger(*item)
        fields = self._trigger_audio_fields(route['stage'])
        for key in changed - {'delivery'}:
            setattr(trigger, fields[key], current[key])
        # Commit an edited legacy phase's selected route and visible settings.
        # Legacy fallback could otherwise activate a newly saved inactive WAV
        # or speech message, or keep inheriting the global speech volume.
        legacy_phase_edit = getattr(trigger, fields['delivery']) == 'legacy'
        if ('delivery' in changed or legacy_phase_edit
                or ('sound' in changed and current['delivery'] == 'sound')):
            # Clearing a selected WAV must not fall through to legacy TTS.
            mode = ('off' if 'sound' in changed and not current['sound']
                    and current['delivery'] == 'sound' else current['delivery'])
            setattr(trigger, fields['delivery'], mode)
        item[:] = trigger.to_list()
        return True

    def _trigger_audio_route_changed(self, route):
        mode = str(route['delivery'].currentData() or 'off')
        route['status'].clear()
        route['status'].setVisible(False)
        for widget, active in (
                (route['sound_host'], mode == 'sound'),
                (route['voice'], mode == 'tts'),
                (route['speech_host'], mode == 'tts')):
            widget.setVisible(active)
            widget.setEnabled(active)
        route['delivery'].setAccessibleDescription({
            'sound': 'Sound or WAV is active; saved speech is retained.',
            'tts': 'Text to speech is active; saved Sound or WAV is retained.',
            'off': 'Audio is off for this phase; saved audio choices are retained.',
        }[mode])
        if self._scoped_section and hasattr(self, '_scoped_focus_controls'):
            # A phase changes which controls are shown. Keep the feature's
            # existing keyboard cycle in sync with the newly visible editor.
            self._scoped_focus_controls = self._scoped_page_controls()
            for control in self._scoped_focus_controls:
                control.installEventFilter(self)

    def _test_trigger_audio_route(self, route):
        state = self._trigger_audio_route_state(route)
        label = route['label']
        mode = state['delivery']
        mute = dict(self._trigger_audio_mutes).get(route['name'])
        if mute is not None and mute.isChecked():
            result = f'{label} test: this trigger is muted'
        elif mode == 'off':
            result = f'{label} test: audio Off'
        elif mode == 'tts' and not state['text']:
            result = f'{label} test: enter a speech message first'
        else:
            speech = re.sub(r'\$\{[^{}]+\}|\{[^{}]+\}|\$\d+', 'sample', state['text'])
            volume = (self._fade_volume.value() if mode == 'sound' else state['volume'])
            check = audio_preflight(
                mode, sound=state['sound'], text=speech, volume=volume,
                channel='spells', allow_hidden=True)
            if not check.ready:
                result = f'{label} test: {check.reason}'
            elif mode == 'tts':
                played = speak_text(
                    speech, volume, state['interrupt'],
                    source=f'Test · {label} · speech', channel='spells',
                    allow_hidden=True, voice_name=state['voice'], pitch=state['pitch'])
                result = (f'{label} test: voice queued' if played else
                          f'{label} test: Windows voice unavailable')
            else:
                played = bool(state['sound'] and play_alert(
                    state['sound'], volume, 1, source=f'Test · {label}',
                    channel='spells', allow_hidden=True))
                result = (f'{label} test: sound queued' if played else
                          f'{label} test: Windows audio backend unavailable')
        status = route['status']
        status.setText(result)
        status.setAccessibleName(result)
        status.setAccessibleDescription(f'Latest trigger audio test result: {result}')
        status.setVisible(True)
        try:
            QAccessible.updateAccessibility(QAccessibleAnnouncementEvent(status, result))
        except (AttributeError, RuntimeError, TypeError):
            pass
        return result

    def _populate_route_picker(
            self, route_key, delivery, picker, _index=None, values=None):
        """Show only the picker relevant to the selected delivery method."""
        route = NOTIFICATION_ROUTES[route_key]
        values = values or normalized_route_settings(
            config.data.get('sounds', {}).get('routes', {}).get(route_key),
            route)
        mode = str(delivery.currentData() or 'off')
        previous = str(picker.currentData() or '')
        picker.blockSignals(True)
        picker.clear()
        if mode == 'sound':
            set_sound_combo_value(picker, values['sound'] or route.default_sound)
            if previous.startswith(('builtin:', 'portable:')):
                index = picker.findData(previous)
                if index >= 0:
                    picker.setCurrentIndex(index)
            picker.setAccessibleName(f'{route.label} sound')
            sound_help = (
                f'Choose the gallery or custom WAV sound for '
                f'{route.label.casefold()}.')
            picker.setAccessibleDescription(sound_help)
            picker.setToolTip(sound_help)
        elif mode == 'voice':
            picker.addItem(vantage_command_voice_label(), '')
            for voice in speech_voice_names():
                picker.addItem(voice, voice)
            wanted = previous if previous and not previous.startswith(
                ('builtin:', 'portable:')) else values['voice']
            index = picker.findData(wanted)
            missing_voice = str(wanted or '').strip() if index < 0 else ''
            if missing_voice:
                picker.addItem(
                    unavailable_voice_label(missing_voice), missing_voice)
                index = picker.count() - 1
            picker.setCurrentIndex(max(0, index))
            picker.setAccessibleName(f'{route.label} Windows voice')
            picker.setAccessibleDescription(
                vantage_command_voice_description(missing_voice))
            picker.setToolTip(
                f'Choose an installed Windows voice for {route.label.casefold()}. '
                + vantage_command_voice_description(missing_voice))
        else:
            picker.addItem('No audio delivery', '')
            picker.setAccessibleName(f'{route.label} audio is off')
            off_help = (
                'Audio delivery is off. Select Sound or Voice to choose an '
                'audio output.')
            picker.setAccessibleDescription(off_help)
            picker.setToolTip(off_help)
        picker.setEnabled(mode != 'off')
        picker.blockSignals(False)

    def _test_notification_route(self, route_key, delivery, picker, status):
        route = NOTIFICATION_ROUTES[route_key]
        mode = str(delivery.currentData() or 'off')
        check = audio_preflight(
            mode, sound=str(picker.currentData() or ''),
            text=route.default_voice, volume=80, channel=route.channel,
            allow_hidden=True)
        if not check.ready:
            message = f'{route.label} test: {check.reason}'
        elif mode == 'voice':
            played = speak_text(
                route.default_voice, 80, source=f'Test · {route.label}',
                allow_hidden=True, voice_name=str(picker.currentData() or ''),
                channel=route.channel)
            message = (f'{route.label} test: voice queued' if played else
                       f'{route.label} test: Windows voice unavailable')
        else:
            played = play_alert(
                picker.currentData(), 80, 1,
                source=f'Test · {route.label}', allow_hidden=True,
                channel=route.channel)
            message = (f'{route.label} test: sound queued' if played else
                       f'{route.label} test: Windows audio backend unavailable')
        status.setText(message)
        status.setVisible(True)
        status.setAccessibleName(message)
        status.setAccessibleDescription(
            f'Latest notification test result: {message}')
        try:
            QAccessible.updateAccessibility(
                QAccessibleAnnouncementEvent(status, message))
        except (AttributeError, RuntimeError, TypeError):
            pass
        return message

    def _apply_audio_starting_style(self):
        """Preview a safe app-wide audio starting point in route controls."""
        current_routes = {}
        for route_key, delivery, picker in self._notification_route_widgets:
            route = NOTIFICATION_ROUTES[route_key]
            values = normalized_route_settings(
                config.data.get('sounds', {}).get('routes', {}).get(route_key),
                route)
            mode = str(delivery.currentData() or 'off')
            values['delivery'] = mode
            if mode == 'sound':
                values['sound'] = str(picker.currentData() or '')
            elif mode == 'voice':
                values['voice'] = str(picker.currentData() or '')
            current_routes[route_key] = values

        mode = str(self.audio_starting_style.currentData() or 'sound')
        result = apply_starting_delivery(current_routes, mode)
        changed = set(result.changed_keys)
        for route_key, delivery, picker in self._notification_route_widgets:
            if route_key not in changed:
                continue
            values = result.routes[route_key]
            delivery.blockSignals(True)
            delivery.setCurrentIndex(max(0, delivery.findData(mode)))
            delivery.blockSignals(False)
            self._populate_route_picker(
                route_key, delivery, picker, values=values)

        style = ('Text to speech' if mode == 'voice' else 'Beeps')
        message = (
            f'{style} preview applied · {len(result.changed_keys)} default '
            f'routes changed · {len(result.preserved_keys)} routes preserved. '
            'Custom choices and Off routes stay unchanged. Select Save to keep it.')
        self.audio_starting_style_status.setText(message)
        self.audio_starting_style_status.setVisible(True)
        try:
            QAccessible.updateAccessibility(
                QAccessibleAnnouncementEvent(
                    self.audio_starting_style_status, message))
        except (AttributeError, RuntimeError, TypeError):
            pass
        return result

    def _create_settings(self):
        stacked_widgets = []

        # General Settings
        general_settings = QFrame()
        gsl = QFormLayout()
        gsl.addRow(SettingsHeader('GENERAL'))
        gsl.addRow(SettingsHeader('WINDOWS'))
        gsl_window_flush = QCheckBox()
        gsl_window_flush.setObjectName('general:window_flush')
        gsl.addRow('Align windows vertically', gsl_window_flush)
        startup_state = QLabel('Quick Bar only')
        startup_state.setAccessibleName(
            'Startup windows: Quick Bar only')
        startup_state.setToolTip(
            'The Quick Bar opens automatically; every other tool stays '
            'hidden until you select it')
        gsl.addRow('When Vantage starts', startup_state)
        desktop_shortcut = QCheckBox()
        desktop_shortcut.setObjectName('general:maintain_desktop_shortcut')
        desktop_shortcut.setAccessibleName('Maintain Vantage desktop shortcut')
        desktop_shortcut.setToolTip(
            'On launch, create or repair the shortcut to this Vantage executable. '
            'Turning this off leaves existing shortcuts in place.')
        gsl.addRow('Maintain desktop shortcut', desktop_shortcut)
        reduce_motion = QCheckBox()
        reduce_motion.setObjectName('general:reduce_motion')
        reduce_motion.setToolTip(
            'Avoids flashing alerts while preserving color, text, and sound')
        gsl.addRow('Reduce motion and flashes', reduce_motion)
        update_check = QCheckBox()
        update_check.setObjectName('general:update_check')
        update_check.setToolTip(
            'Check the official vantageupdates/vantage GitHub Release at '
            'startup and every minute; installation always requires your click')
        gsl.addRow('Automatic update heartbeat', update_check)
        auto_install_updates = QCheckBox()
        auto_install_updates.setObjectName(
            'general:auto_install_updates')
        auto_install_updates.setToolTip(
            'Optional: automatically download, verify, install, and restart '
            'Vantage when a new Companion release is found. Device Sync '
            'shares this choice with every paired PC.')
        auto_install_updates.setAccessibleName(
            'Automatically install Vantage Companion updates')
        gsl.addRow('Automatically install updates', auto_install_updates)

        gsl.addRow(SettingsHeader('LOG ARCHIVE'))
        log_archive_enabled = QCheckBox()
        log_archive_enabled.setObjectName('general:log_archive_enabled')
        log_archive_enabled.setToolTip(
            'Every hour, move oversized eqlog files into the archive folder '
            'inside the linked EverQuest Logs folder; disabled by default')
        gsl.addRow('Archive oversized EQ logs', log_archive_enabled)
        log_archive_size = QSpinBox()
        log_archive_size.setRange(1, 2048)
        log_archive_size.setSuffix(' MB')
        log_archive_size.setValue(100)
        log_archive_size.setObjectName('general:log_archive_size_mb')
        log_archive_size.setToolTip(
            'Archive an eqlog file after it reaches this size; the original '
            'content is moved, never deleted')
        gsl.addRow('Archive threshold', log_archive_size)
        archive_note = QLabel(
            'Opt-in · checked hourly · recoverable in EverQuest\\Logs\\archive')
        archive_note.setObjectName('CombatDataNotice')
        archive_note.setWordWrap(True)
        archive_note.setToolTip(
            'Only eqlog_*_*.txt files are considered; other text files are left alone')
        gsl.addRow('Storage', archive_note)

        gsl.addRow(SettingsHeader('EVERQUEST FILES'))
        manage_friends = QPushButton('Manage Friends')
        manage_friends.setIcon(game_icon('edit'))
        manage_friends.setAccessibleName('Manage EverQuest Friends files')
        manage_friends.setToolTip(
            'Merge, edit, and safely synchronize the [Friends] section across '
            'the selected server character INI files')
        manage_friends.clicked.connect(
            lambda: FriendsManagerDialog(self).exec())
        gsl.addRow('Character friends', manage_friends)

        gsl.addRow(SettingsHeader('DEVICE SYNC'))
        device_sync = QPushButton('Connect & Sync My PCs…')
        device_sync.setIcon(game_icon('link'))
        device_sync.setAccessibleName(
            'Set up account-free sync between Vantage PCs')
        device_sync.setToolTip(
            'Pair 2, 3 or more PCs once with a code. Approved devices then '
            'reconnect automatically and exchange selected Vantage settings '
            'without a user account or Vantage cloud storage.')
        device_sync.clicked.connect(
            QApplication.instance().show_device_sync)
        gsl.addRow('2–3+ PCs · no account', device_sync)

        gsl.addRow(SettingsHeader('OVERLAYS'))
        arrange_notifications = QPushButton('Arrange')
        arrange_notifications.setIcon(game_icon('cursor'))
        arrange_notifications.setAccessibleName(
            'Arrange notification overlays')
        arrange_notifications.setToolTip(
            'Show every overlay so each can be moved, resized, and locked')
        arrange_notifications.clicked.connect(
            QApplication.instance().arrange_notification_overlays)
        preview_notification = QPushButton('Preview')
        preview_notification.setIcon(game_icon('poi'))
        preview_notification.setToolTip(
            'Show a test alert in the saved Alerts overlay')
        preview_notification.clicked.connect(lambda: (
            QApplication.instance().show_overlay_notification(
                'Vantage · preview',
                'Alerts will appear here without blocking the game.',
                3500)))
        manage_notifications = QPushButton('Manage')
        manage_notifications.setIcon(game_icon('settings'))
        manage_notifications.setAccessibleName('Manage notification overlays')
        manage_notifications.setToolTip(
            'Create, rename, duplicate, style, route, or delete overlays')
        manage_notifications.clicked.connect(
            lambda: QApplication.instance().manage_notification_overlays(self))
        notification_row = QHBoxLayout()
        notification_row.setContentsMargins(0, 0, 0, 0)
        notification_row.setSpacing(3)
        notification_row.addWidget(arrange_notifications, 1)
        notification_row.addWidget(manage_notifications)
        notification_row.addWidget(preview_notification)
        gsl.addRow('Notification overlays', notification_row)
        general_settings.setLayout(gsl)

        stacked_widgets.append(('General', general_settings))

        # Spell Settings
        spells_settings = QFrame()
        ssl = QFormLayout()
        ssl.addRow(SettingsHeader('DETECTION'))
        ssl_casting_window = QCheckBox()
        ssl_casting_window.setWhatsThis(WHATS_THIS_CASTING_WINDOW)
        ssl_casting_window.setObjectName('spells:use_casting_window')
        ssl.addRow('Use casting window', ssl_casting_window)
        ssl_casting_window_buffer = QSpinBox()
        ssl_casting_window_buffer.setWhatsThis(WHATS_THIS_CASTING_BUFFER)
        ssl_casting_window_buffer.setRange(1, 4000)
        ssl_casting_window_buffer.setSingleStep(100)
        ssl_casting_window_buffer.setObjectName('spells:casting_window_buffer')

        ssl.addRow(
            'Casting margin (ms 1–4000)',
            ssl_casting_window_buffer
            )
        ssl_open_custom = QPushButton("Open Library")
        ssl_open_custom.setIcon(game_icon('timer'))
        ssl_open_custom.clicked.connect(self._get_custom_timers)
        ssl.addRow('Triggers and timers', ssl_open_custom)

        ssl.addRow(SettingsHeader('FADING ALERTS'))
        fade_note = QLabel(
            'Choose the early beep and spoken stops below. Each plays once '
            'per cast. Speech requires the Spell fading route to use Voice in Sounds.')
        fade_note.setWordWrap(True)
        ssl.addRow(fade_note)
        fade_enabled = QCheckBox()
        fade_enabled.setObjectName('spells:fade_sound_enabled')
        fade_enabled.setToolTip(
            'At the configured warning time, play one short sound cue and show '
            'the spell and target. If the fading route uses Voice, speak once '
            'at the Speak before fading stop (five seconds by default).')
        fade_enabled.setAccessibleName('Enable fading alerts')
        fade_enabled.setAccessibleDescription(fade_enabled.toolTip())
        self.fade_alerts_enabled = fade_enabled
        ssl.addRow('Enable fading alerts', fade_enabled)
        spell_background_audio = QCheckBox()
        spell_background_audio.setObjectName('spells:sounds_when_hidden')
        spell_background_audio.setToolTip(
            'Allow buff, resist, and trigger sounds while the Buffs & Triggers '
            'window is hidden. On by default for alerts during gameplay; '
            'Master Mute and route Off still take priority.')
        spell_background_audio.setAccessibleName(
            'Sound while window hidden')
        spell_background_audio.setAccessibleDescription(
            spell_background_audio.toolTip())
        self.spell_background_audio = spell_background_audio
        ssl.addRow('Sound while window hidden', spell_background_audio)
        fade_warning = QSpinBox()
        fade_warning.setRange(0, 600)
        fade_warning.setSuffix(' s')
        fade_warning.setObjectName('spells:fade_warning_seconds')
        fade_warning.setToolTip(
            'Sets when the yellow warning and early sound cue begin. If the '
            'fading route uses Voice, speech uses the separate spoken stop; '
            'the final 20 seconds use the faster red critical warning.')
        fade_warning.setAccessibleName('Warn before fading')
        fade_warning.setAccessibleDescription(fade_warning.toolTip())
        self.fade_warning_seconds = fade_warning
        ssl.addRow('Warn before fading', fade_warning)
        fade_voice_warning = QSpinBox()
        fade_voice_warning.setRange(1, 600)
        fade_voice_warning.setSuffix(' s')
        fade_voice_warning.setObjectName('spells:fade_voice_warning_seconds')
        fade_voice_warning.setAccessibleName('Speak before fading')
        fade_voice_warning.setToolTip(
            'Seconds remaining when the fading Voice speaks once (default 5). '
            'Set the fading delivery to Voice in Sounds. Choose a lower stop '
            'than Warn before fading to hear an early beep followed by speech. '
            'A spoken stop at or above the early stop skips that early beep. '
            'Sound/WAV and Off choices are respected.')
        fade_voice_warning.setAccessibleDescription(fade_voice_warning.toolTip())
        self.fade_voice_warning_seconds = fade_voice_warning
        ssl.addRow('Speak before fading', fade_voice_warning)
        fade_volume = QSpinBox()
        fade_volume.setRange(0, 100)
        fade_volume.setSuffix('%')
        fade_volume.setObjectName('spells:fade_sound_volume')
        fade_volume.setToolTip(
            'Master volume for buff warnings and trigger actions; each log '
            'profile can lower it independently in Log Profiles')
        ssl.addRow('Master trigger volume', fade_volume)
        self._fade_volume = fade_volume

        ssl.addRow(SettingsHeader('ADVANCED'))
        ssl_secondary_duration = QCheckBox()
        ssl_secondary_duration.setWhatsThis(WHATS_THIS_PVP_DURATION)
        ssl_secondary_duration.setObjectName('spells:use_secondary_all')
        ssl.addRow('Use PvP durations', ssl_secondary_duration)
        ssl_item_trigger_mode = QCheckBox()
        ssl_item_trigger_mode.setWhatsThis(WHATS_THIS_ITEM_TRIGGERS)
        ssl_item_trigger_mode.setObjectName('spells:use_item_triggers')
        ssl_item_trigger_mode.setToolTip(WHATS_THIS_ITEM_TRIGGERS)
        ssl.addRow('Track item click effects', ssl_item_trigger_mode)
        bard_count = QCheckBox()
        bard_count.setObjectName('spells:bard_count_enabled')
        bard_count.setToolTip(
            'Group exact P99 Bard AE landing and resist lines into 1.5-second '
            'bursts; a single anonymous “winces” line is discarded')
        ssl.addRow('Bard AE hit counts', bard_count)
        bard_overlay = QCheckBox()
        bard_overlay.setObjectName('spells:bard_count_overlay')
        bard_overlay.setToolTip(
            'Show each completed Bard AE count in the movable Alerts overlay; '
            'the compact Buffs history remains available when this is off')
        ssl.addRow('Bard count overlay', bard_overlay)
        bard_audio = QCheckBox()
        bard_audio.setObjectName('spells:bard_count_audio')
        bard_audio.setToolTip(
            'Speak the completed hit/resist count using the master trigger '
            'volume; disabled by default so no sound is unexplained')
        ssl.addRow('Speak Bard count', bard_audio)
        bard_count.toggled.connect(bard_overlay.setEnabled)
        bard_count.toggled.connect(bard_audio.setEnabled)
        bard_overlay.setEnabled(bard_count.isChecked())
        bard_audio.setEnabled(bard_count.isChecked())
        spells_settings.setLayout(ssl)

        stacked_widgets.append(('Buffs & Triggers', spells_settings))

        # One discoverable home for every automatic Vantage sound route.
        sounds_settings = QFrame()
        sound_sl = QFormLayout()
        sound_sl.addRow(SettingsHeader('SOUND CONTROL'))
        master_mute = QCheckBox()
        master_mute.setObjectName('general:audio_muted')
        master_mute.setAccessibleName('Mute every Vantage sound')
        master_mute.setToolTip(
            'Stops every WAV and Windows voice notification immediately; '
            'this is the same Master Mute used by the Quick Bar')
        sound_sl.addRow('Master Mute', master_mute)
        master_volume_label = QLabel()
        master_volume_slider = QSlider(Qt.Orientation.Horizontal)
        master_volume_slider.setObjectName('general:master_volume')
        master_volume_slider.setRange(0, 100)
        master_volume_slider.setSingleStep(1)
        master_volume_slider.setPageStep(10)
        master_volume_slider.setAccessibleName('Master volume')
        master_volume_slider.setAccessibleDescription(
            'Scales every Vantage sound and spoken notification. Zero '
            'percent is silent but does not turn on Master Mute.')
        master_volume_slider.setToolTip(
            'Scale every WAV and Windows voice alert from 0% to 100%. '
            'Unlike Master Mute, 0% does not change the mute switch.')
        master_volume_label.setBuddy(master_volume_slider)

        def update_master_volume(value):
            value = set_master_volume(value)
            master_volume_label.setText(f'Master Volume · {value}%')
            master_volume_label.setAccessibleName(
                f'Master volume, {value} percent')

        master_volume_slider.valueChanged.connect(update_master_volume)
        update_master_volume(master_volume())
        self.master_volume_slider = master_volume_slider
        self.master_volume_value_label = master_volume_label
        sound_sl.addRow(master_volume_label, master_volume_slider)
        sound_intro = QLabel(
            'Choose Off, Sound, or Voice for each automatic notification. '
            'Every sound or spoken alert is paired with the same readable '
            'Quick Bar notification. Master Mute always wins.')
        sound_intro.setObjectName('CombatDataNotice')
        sound_intro.setWordWrap(True)
        sound_sl.addRow('', sound_intro)
        sound_sl.addRow(SettingsHeader('STARTING STYLE'))
        starting_style_intro = QLabel(
            'Choose a starting style for automatic notifications, then apply '
            'it. Only routes still using their defaults change. Custom WAVs, '
            'chosen sounds, voices, and Off routes are always preserved; every '
            'route remains editable below.')
        starting_style_intro.setObjectName('CombatDataNotice')
        starting_style_intro.setWordWrap(True)
        sound_sl.addRow('', starting_style_intro)
        starting_style = QComboBox()
        starting_style.setObjectName('sounds:starting_delivery')
        starting_style.setAccessibleName('Starting notification style')
        starting_style.setAccessibleDescription(
            'Choose Beeps or Text to speech as the starting style for '
            'automatic routes that have not been customized.')
        starting_style.setToolTip(
            'This does not overwrite custom WAVs, chosen sounds or voices, '
            'or routes set to Off.')
        for choice_label, value in STARTING_DELIVERY_CHOICES:
            starting_style.addItem(choice_label, value)
        starting_style_label = QLabel('Starting notification style')
        starting_style_label.setBuddy(starting_style)
        starting_style_row = QWidget()
        starting_style_layout = QHBoxLayout(starting_style_row)
        starting_style_layout.setContentsMargins(0, 0, 0, 0)
        starting_style_layout.setSpacing(3)
        starting_style_layout.addWidget(starting_style, 1)
        apply_starting_style = QPushButton('Apply to defaults')
        apply_starting_style.setAccessibleName(
            'Apply starting notification style to default routes')
        apply_starting_style.setAccessibleDescription(
            'Previews the selected style without replacing custom route '
            'choices. Use Save to keep the preview.')
        apply_starting_style.setToolTip(
            'Preview this style on untouched routes; nothing is saved until '
            'you select Save')
        apply_starting_style.clicked.connect(self._apply_audio_starting_style)
        starting_style_layout.addWidget(apply_starting_style)
        sound_sl.addRow(starting_style_label, starting_style_row)
        starting_style_status = QLabel(
            'Choose a style and apply it. Nothing changes until Apply, and '
            'nothing is stored until Save.')
        starting_style_status.setObjectName('StartingAudioStyleStatus')
        starting_style_status.setAccessibleName(
            'Starting notification style result')
        starting_style_status.setAccessibleDescription(
            'Reports how many default routes changed and how many existing '
            'route choices were preserved without moving keyboard focus.')
        starting_style_status.setWordWrap(True)
        sound_sl.addRow('Apply status', starting_style_status)
        self.audio_starting_style = starting_style
        self.audio_starting_style_label = starting_style_label
        self.apply_audio_starting_style_button = apply_starting_style
        self.audio_starting_style_status = starting_style_status
        sound_sl.addRow(SettingsHeader('NOTIFICATION SOUNDS'))

        route_test_status = QLabel('')
        route_test_status.setObjectName('NotificationRouteTestStatus')
        route_test_status.setAccessibleName('Notification test result')
        route_test_status.setAccessibleDescription(
            'Reports queued, muted, zero volume, off, or unavailable without '
            'moving keyboard focus')
        route_test_status.setWordWrap(True)
        route_test_status.setVisible(False)

        for route_key, route in NOTIFICATION_ROUTES.items():
            route_host = QWidget()
            route_row = QHBoxLayout(route_host)
            route_row.setContentsMargins(0, 0, 0, 0)
            route_row.setSpacing(3)
            delivery = QComboBox()
            delivery.setAccessibleName(f'{route.label} delivery')
            delivery.setToolTip(
                f'Choose Off, Sound, or Voice for {route.label.casefold()}')
            for choice_label, value in DELIVERY_CHOICES:
                delivery.addItem(choice_label, value)
            picker = QComboBox()
            legacy_object = {
                'spell_fading': 'spells:fade_sound_path',
                'smart_timer': 'sounds:timer_default',
                'raid_encounter': 'sounds:raid_encounter',
                'market_sale': 'sounds:market_sale',
                'death_loop': 'sounds:safety_alert',
            }.get(route_key, '')
            picker.setObjectName(legacy_object)
            picker.setSizePolicy(
                picker.sizePolicy().horizontalPolicy(),
                picker.sizePolicy().verticalPolicy())
            values = normalized_route_settings(
                config.data.get('sounds', {}).get('routes', {}).get(route_key),
                route)
            delivery.setCurrentIndex(max(0, delivery.findData(
                values['delivery'])))
            self._populate_route_picker(
                route_key, delivery, picker, values=values)
            delivery.currentIndexChanged.connect(
                lambda index, key=route_key, mode=delivery, choice=picker:
                self._populate_route_picker(key, mode, choice, index))
            route_row.addWidget(delivery)
            route_row.addWidget(picker, 1)
            wav = QPushButton('WAV…')
            wav.setAccessibleName(f'Add custom WAV for {route.label}')
            wav.setToolTip('Copy and select a custom WAV for this route')
            wav.clicked.connect(
                lambda _checked=False, combo=picker:
                self._choose_notification_sound(combo))
            wav.setVisible(values['delivery'] == 'sound')
            delivery.currentIndexChanged.connect(
                lambda _index, button=wav, mode=delivery:
                button.setVisible(mode.currentData() == 'sound'))
            route_row.addWidget(wav)
            test = QPushButton('Test')
            test.setAccessibleName(f'Test {route.label}')
            test.setToolTip(
                f'Test the current {route.label.casefold()} delivery setting')
            test.clicked.connect(
                lambda _checked=False, key=route_key, mode=delivery,
                choice=picker: self._test_notification_route(
                    key, mode, choice, route_test_status))
            route_row.addWidget(test)
            sound_sl.addRow(route.label, route_host)
            self._notification_route_widgets.append(
                (route_key, delivery, picker))
            if route.default_delivery == 'sound':
                self._notification_sound_combos.append(picker)
        QWidget.setTabOrder(
            starting_style, apply_starting_style)
        if self._notification_route_widgets:
            QWidget.setTabOrder(
                apply_starting_style,
                self._notification_route_widgets[0][1])
        sound_sl.addRow('Test status', route_test_status)

        def add_trigger_audio_route(trigger, stage, label):
            host = QWidget()
            layout = QVBoxLayout(host)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(3)
            delivery_row = QHBoxLayout()
            delivery = QComboBox()
            delivery.addItem('Sound / WAV', 'sound')
            delivery.addItem('Text to speech', 'tts')
            delivery.addItem('Off', 'off')
            delivery.setAccessibleName(f'{label} audio delivery')
            delivery.setToolTip('Choose one audio action for this trigger phase')
            delivery_row.addWidget(delivery, 1)
            test = QPushButton('Test')
            test.setIcon(game_icon('play'))
            test.setAccessibleName(f'Test {label} audio')
            test.setToolTip('Test the selected Sound, text to speech, or Off choice')
            delivery_row.addWidget(test)
            layout.addLayout(delivery_row)
            sound_host = QWidget()
            sound_row = QHBoxLayout(sound_host)
            sound_row.setContentsMargins(0, 0, 0, 0)
            sound_row.setSpacing(3)
            sound = QComboBox()
            sound.setAccessibleName(f'{label} sound')
            sound.setToolTip(f'Choose a gallery sound or custom WAV for {label.casefold()}')
            sound_row.addWidget(sound, 1)
            wav = QPushButton('WAV…')
            wav.setIcon(game_icon('copy'))
            wav.setAccessibleName(f'Add custom WAV for {label}')
            wav.setToolTip(
                'Copy a WAV into Vantage portable storage and select it for '
                'this notification')
            wav.clicked.connect(
                lambda _checked=False, combo=sound:
                self._choose_notification_sound(combo))
            sound_row.addWidget(wav)
            layout.addWidget(sound_host)
            speech_host = QWidget()
            speech_form = polish_form(QFormLayout(speech_host))
            speech_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
            speech_form.setContentsMargins(0, 0, 0, 0)
            speech_form.setSpacing(3)
            text = TokenLineEdit()
            text.setAccessibleName(f'{label} speech message')
            text.setPlaceholderText('Message spoken for this phase · supports trigger tokens')
            text.setToolTip('Type the speech message; saved trigger captures are expanded during a match')
            voice = QComboBox()
            voice.addItem(vantage_command_voice_label(), '')
            for name in speech_voice_names():
                voice.addItem(name, name)
            voice.setAccessibleName(f'{label} Windows voice')
            voice.setToolTip(vantage_command_voice_description())
            volume = QSpinBox()
            volume.setRange(0, 100)
            volume.setSuffix('%')
            volume.setAccessibleName(f'{label} speech volume')
            volume.setToolTip('Speech volume for this phase; Master and character volume still apply')
            pitch = QSpinBox()
            pitch.setRange(-10, 10)
            pitch.setAccessibleName(f'{label} speech pitch')
            pitch.setToolTip('Pitch adjustment for this phase only')
            interrupt = QCheckBox('Interrupt current speech')
            interrupt.setAccessibleName(f'{label} interrupt current speech')
            interrupt.setToolTip('Stop current Vantage speech before this message')
            for control in (text, voice, volume, pitch):
                control.setMinimumHeight(34)
                control.setStyleSheet('min-height: 30px;')
            speech_form.addRow('Message', text)
            speech_form.addRow('Voice', voice)
            parameters = QHBoxLayout()
            volume_label = QLabel('Volume')
            volume_label.setBuddy(volume)
            parameters.addWidget(volume_label)
            parameters.addWidget(volume, 1)
            pitch_label = QLabel('Pitch')
            pitch_label.setBuddy(pitch)
            parameters.addWidget(pitch_label)
            parameters.addWidget(pitch, 1)
            speech_form.addRow(parameters)
            speech_form.addRow(interrupt)
            layout.addWidget(speech_host)
            status = QLabel('')
            status.setTextFormat(Qt.TextFormat.PlainText)
            status.setWordWrap(True)
            status.setVisible(False)
            status.setAccessibleName(f'{label} audio test: no result yet')
            status.setAccessibleDescription('Result of the most recent test for this trigger phase')
            layout.addWidget(status)
            route = {
                'name': trigger.name, 'stage': stage, 'label': label,
                'delivery': delivery, 'sound': sound, 'sound_host': sound_host,
                'speech_host': speech_host, 'text': text, 'voice': voice,
                'volume': volume, 'pitch': pitch, 'interrupt': interrupt,
                'test': test, 'status': status,
            }
            delivery.currentIndexChanged.connect(
                lambda _index, route=route: self._trigger_audio_route_changed(route))
            test.clicked.connect(lambda _checked=False, route=route:
                                 self._test_trigger_audio_route(route))
            sound_sl.addRow(label, host)
            self._notification_sound_combos.append(sound)
            self._trigger_audio_routes.append(route)
            self._set_trigger_audio_route_values(route, trigger)
            return sound

        self.fade_sound_path = next(
            picker for key, _delivery, picker in self._notification_route_widgets
            if key == 'spell_fading')
        gallery_note = QLabel(
            '20 original CC0 sounds included · no recordings or third-party '
            'samples. WAV imports are copied into Vantage portable storage.')
        gallery_note.setObjectName('TriggerTokenLegend')
        gallery_note.setWordWrap(True)
        sound_sl.addRow('Built-in gallery', gallery_note)
        trigger_routes = []
        for item_index, item in enumerate(
                config.data.get('spells', {}).get('custom_timers', [])):
            if not isinstance(item, list) or not item:
                continue
            trigger = CustomTrigger(*item)
            for field_index, stage, label in (
                    (4, 'basic', 'matched'), (19, 'ending', 'ending soon'),
                    (21, 'ended', 'ended')):
                fields = self._trigger_audio_fields(stage)
                if (stage == 'basic' or getattr(trigger, fields['sound'])
                        or getattr(trigger, fields['text'])
                        or trigger.configured_audio_delivery(stage) != 'off'
                        or trigger.timer_type in ('countdown', 'repeating')):
                    trigger_routes.append((item_index, field_index, trigger, stage, label))
        if trigger_routes:
            sound_sl.addRow(SettingsHeader('TRIGGER AUDIO ACTIONS'))
            for item_index, field_index, trigger, stage, label in trigger_routes:
                combo = add_trigger_audio_route(trigger, stage, f'{trigger.name} · {label}')
                self._trigger_sound_routes.append(
                    (item_index, field_index, combo))
                combo._trigger_name = trigger.name
        sound_sl.addRow(SettingsHeader('MUTE INDIVIDUAL TRIGGERS'))
        mute_note = QLabel(
            'Mute stops Sound/WAV and speech for this trigger, including timer '
            'warnings. Detection and visual alerts stay on. Save to apply; '
            'uncheck to restore its saved audio choices.')
        mute_note.setWordWrap(True)
        sound_sl.addRow(mute_note)
        for item in config.data.get('spells', {}).get('custom_timers', []):
            if not isinstance(item, list) or not item:
                continue
            trigger = CustomTrigger(*item)
            mute = QCheckBox('Mute this trigger')
            mute.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            mute.setAccessibleName(f'Mute this trigger: {trigger.name}')
            mute.setAccessibleDescription(
                'Silence all audio without disabling detection or visual alerts. '
                'Save applies this setting; uncheck restores saved audio.')
            mute.setToolTip(mute.accessibleDescription())
            mute.setChecked(trigger.audio_muted)
            mute._saved_trigger_mute = trigger.audio_muted
            self._trigger_audio_mutes.append((trigger.name, mute))
            sound_sl.addRow(trigger.name, mute)
        overrides = QLabel(
            'Trigger phases can use Sound, text to speech, or Off above. Saved '
            'Smart Timers keep their own optional alarm in each timer editor.')
        overrides.setWordWrap(True)
        overrides.setToolTip(
            'A timer or trigger-specific sound intentionally takes priority '
            'over these automatic defaults')
        sound_sl.addRow('Individual overrides', overrides)
        sounds_settings.setLayout(sound_sl)
        stacked_widgets.append(('Sounds', sounds_settings))

        # Map Settings
        map_settings = QFrame()
        msl = QFormLayout()
        msl.addRow(SettingsHeader('GENERAL'))
        msl_line_width = QSpinBox()
        msl_line_width.setObjectName('maps:line_width')
        msl_line_width.setRange(1, 10)
        msl_line_width.setSingleStep(1)
        msl.addRow('Map line width', msl_line_width)

        msl_grid_line_width = QSpinBox()
        msl_grid_line_width.setObjectName('maps:grid_line_width')
        msl_grid_line_width.setRange(1, 10)
        msl_grid_line_width.setSingleStep(1)
        msl.addRow('Grid line width', msl_grid_line_width)

        msl_location_hud = QCheckBox()
        msl_location_hud.setObjectName('maps:show_location_hud')
        msl_location_hud.setToolTip(
            'Show a compact, click-through map overlay updated by EverQuest '
            '/who and /loc commands')
        msl.addRow('Location HUD', msl_location_hud)

        msl.addRow(SettingsHeader('Z LEVELS'))

        msl_current_z_alpha = QSpinBox()
        msl_current_z_alpha.setRange(1, 100)
        msl_current_z_alpha.setSingleStep(1)
        msl_current_z_alpha.setSuffix('%')
        msl_current_z_alpha.setObjectName('maps:current_z_alpha')
        msl.addRow('Current level opacity', msl_current_z_alpha)

        msl_closest_z_alpha = QSpinBox()
        msl_closest_z_alpha.setRange(1, 100)
        msl_closest_z_alpha.setSingleStep(1)
        msl_closest_z_alpha.setSuffix('%')
        msl_closest_z_alpha.setObjectName('maps:closest_z_alpha')
        msl.addRow('Nearby level opacity', msl_closest_z_alpha)

        msl_other_z_alpha = QSpinBox()
        msl_other_z_alpha.setRange(1, 100)
        msl_other_z_alpha.setSingleStep(1)
        msl_other_z_alpha.setSuffix('%')
        msl_other_z_alpha.setObjectName('maps:other_z_alpha')
        msl.addRow('Other level opacity', msl_other_z_alpha)

        map_settings.setLayout(msl)
        stacked_widgets.append(('Maps', map_settings))

        # Smart timer and lightweight market settings.
        timer_settings = QFrame()
        tsl = QFormLayout()
        tsl.addRow(SettingsHeader('SMART SPAWN TIMERS'))
        timer_volume = QSpinBox()
        timer_volume.setRange(0, 100)
        timer_volume.setSuffix('%')
        timer_volume.setObjectName('timers:volume')
        timer_volume.setToolTip(
            'Default volume for new timers; change an individual timer from '
            'its Edit dialog')
        tsl.addRow('Default timer volume', timer_volume)
        timer_background_audio = QCheckBox()
        timer_background_audio.setObjectName('timers:sounds_when_hidden')
        timer_background_audio.setToolTip(
            'Keep critical timer alarms audible while Smart Timers is hidden; '
            'turn this off for strict visible-window-only audio')
        timer_background_audio.setAccessibleName(
            'Timer sounds while hidden')
        timer_background_audio.setAccessibleDescription(
            timer_background_audio.toolTip())
        self.timer_background_audio = timer_background_audio
        tsl.addRow('Timer sounds while hidden', timer_background_audio)
        timer_compact = QCheckBox()
        timer_compact.setObjectName('timers:compact')
        timer_compact.setToolTip(
            'Hide secondary source, cycle, and kill-time text from '
            'each timer row while keeping every timer action available')
        tsl.addRow('Compact rows', timer_compact)
        timer_auto_log = QCheckBox()
        timer_auto_log.setObjectName('timers:auto_from_log')
        timer_auto_log.setToolTip(
            'Creates or restarts a timer for each “has slain” line in the active '
            'zone. EverQuest does not identify whether a mob is named or normal, '
            'so this mode listens for both to avoid missing a named mob.')
        tsl.addRow('Automatic timers on mob death', timer_auto_log)
        encounter_events = QCheckBox()
        encounter_events.setObjectName('timers:encounter_events_enabled')
        encounter_events.setToolTip(
            'Recognize exact local-log FTE, server-quake, and Ring War start '
            'events; Ring War creates the original 3-wave schedule locally')
        tsl.addRow('Raid encounter events', encounter_events)
        tsl.addRow(SettingsHeader('SAFETY ALERTS'))
        death_loop = QCheckBox()
        death_loop.setObjectName('timers:death_loop_enabled')
        death_loop.setToolTip(
            'Warn after repeated player deaths with no outgoing attack, cast, '
            'or message; Vantage never closes or sends input to EverQuest')
        tsl.addRow('Death-loop warning', death_loop)
        death_count = QSpinBox()
        death_count.setRange(2, 20)
        death_count.setObjectName('timers:death_loop_deaths')
        death_count.setToolTip(
            'Number of unattended deaths required before the death-loop alert')
        tsl.addRow('Deaths required', death_count)
        death_window = QSpinBox()
        death_window.setRange(30, 600)
        death_window.setSuffix(' s')
        death_window.setObjectName('timers:death_loop_seconds')
        death_window.setToolTip(
            'Sliding time window used to count unattended deaths')
        tsl.addRow('Death-loop window', death_window)
        death_delivery = QLabel(
            'Sound or Voice delivery is configured in Settings › Sounds › '
            'Death-loop warning.')
        death_delivery.setWordWrap(True)
        death_delivery.setToolTip(
            'Open Sounds to choose Off, Sound, or Voice for death-loop alerts')
        tsl.addRow('Alert delivery', death_delivery)
        catalog_known = sum(
            entry.seconds is not None for entry in RESPAWN_CATALOG.values())
        timer_catalog = QLabel(
            f'{len(RESPAWN_CATALOG)} zones included · '
            f'{catalog_known} with published timing\n'
            'Source shown on each timer: P99 community catalog')
        timer_catalog.setWordWrap(True)
        timer_catalog.setToolTip(
            'Zones without a published time are marked instead of inventing a respawn.')
        tsl.addRow('Automatic catalog', timer_catalog)
        timer_settings.setLayout(tsl)
        stacked_widgets.append(('Smart Timers', timer_settings))

        combat_settings = QFrame()
        csl = QFormLayout()
        csl.addRow(SettingsHeader('COMBAT PARSER'))
        combat_timeout = QSpinBox()
        combat_timeout.setRange(3, 120)
        combat_timeout.setSuffix(' s')
        combat_timeout.setObjectName('combat:encounter_timeout')
        combat_timeout.setToolTip(
            'Finish a fight after this many seconds without visible damage')
        csl.addRow('No-damage timeout', combat_timeout)
        combat_history = QSpinBox()
        combat_history.setRange(25, 1000)
        combat_history.setSingleStep(25)
        combat_history.setObjectName('combat:history_limit')
        combat_history.setToolTip(
            'Maximum recent threat targets retained in working memory; saved fights are not limited')
        csl.addRow('Threat target memory', combat_history)
        combat_storage = QLabel(
            'Unlimited local SQLite history · every parsed fight remains '
            'until you delete selected fights or clear all history.')
        combat_storage.setWordWrap(True)
        combat_storage.setObjectName('CombatDataNotice')
        combat_storage.setToolTip(
            'Open Combat › Fights to inspect, combine, rename, undo, or delete saved encounters')
        csl.addRow('Saved fights', combat_storage)
        combat_views = QLabel(
            'Overview · Player DPS · Tanking · Spells · Healing · Fights\n'
            'Parsing continues while the Combat window is hidden.')
        combat_views.setWordWrap(True)
        csl.addRow('Workspace', combat_views)
        combat_visibility = QLabel(
            'Healing is complete only for events visible in your own P99 log. '
            'Vantage never fabricates heals between other raid members.')
        combat_visibility.setWordWrap(True)
        combat_visibility.setObjectName('TriggerTokenLegend')
        csl.addRow('Log visibility', combat_visibility)
        combat_settings.setLayout(csl)
        stacked_widgets.append(('Combat', combat_settings))

        market_settings = QFrame()
        mrsl = QFormLayout()
        mrsl.addRow(SettingsHeader('pigparse green'))
        market_refresh = QSpinBox()
        market_refresh.setRange(10, 120)
        market_refresh.setSuffix(' min')
        market_refresh.setObjectName('market:refresh_minutes')
        market_refresh.setToolTip(
            'PigParse publishes rebuilt Green data on a 10-minute cycle')
        mrsl.addRow('Refresh interval', market_refresh)
        consider_lookup = QCheckBox()
        consider_lookup.setObjectName('market:auto_consider_lookup')
        consider_lookup.setToolTip(
            'When an exact EverQuest /consider faction line appears, open a '
            'compact internal P99 Wiki NPC card; repeated considers reuse the '
            'current card instead of creating duplicates')
        mrsl.addRow('NPC card on /consider', consider_lookup)
        market_source = QLabel(
            'Primary source: PigParse API · Green\n'
            'Secondary reference: Project 1999 Wiki')
        market_source.setWordWrap(True)
        mrsl.addRow('Sources', market_source)
        market_settings.setLayout(mrsl)
        stacked_widgets.append(('Market', market_settings))

        # Sharing Settings
        sharing_settings = QFrame()
        shsl = QFormLayout()
        shsl.addRow(SettingsHeader('GENERAL'))

        enable_sharing = QCheckBox()
        enable_sharing.setWhatsThis(WHATS_THIS_SHARING)
        enable_sharing.setObjectName('sharing:enabled')
        shsl.addRow('Enable location sharing', enable_sharing)

        self.sharing_player_name = QLineEdit()
        self.sharing_player_name.setObjectName('sharing:player_name')
        shsl.addRow(
            'Display name',
            self.sharing_player_name
        )

        sharing_player_name_override = QCheckBox()
        sharing_player_name_override.setObjectName(
            'sharing:player_name_override')
        shsl.addRow(
            'Use custom name',
            sharing_player_name_override
        )
        sharing_player_name_override.clicked.connect(
            functools.partial(self._dynamic_field_toggle,
                              sharing_player_name_override,
                              self.sharing_player_name, True))

        sharing_hostname = QLineEdit()
        sharing_hostname.setObjectName('sharing:url')
        shsl.addRow(
            'Sharing server',
            sharing_hostname
        )

        self.sharing_group_key = QLineEdit()
        self.sharing_group_key.setObjectName('sharing:group_key')
        shsl.addRow(
            'Group key',
            self.sharing_group_key
        )
        sharing_reconnect_delay = QSpinBox()
        sharing_reconnect_delay.setRange(1, 300)
        sharing_reconnect_delay.setSingleStep(1)
        sharing_reconnect_delay.setSuffix(' s')
        sharing_reconnect_delay.setObjectName('sharing:reconnect_delay')
        shsl.addRow('Reconnect delay', sharing_reconnect_delay)
        sharing_settings.setLayout(shsl)
        stacked_widgets.append(('Sharing', sharing_settings))

        # Quick Bar Settings
        quickbar_settings = QFrame()
        qbsl = QFormLayout()
        qbsl.addRow(SettingsHeader('QUICK BAR'))
        orientation = QComboBox()
        orientation.setObjectName('quickbar:orientation')
        orientation.setAccessibleName('Quick Bar orientation')
        orientation.setToolTip(
            'Place the command buttons in one horizontal row or vertical column')
        orientation.addItem('Horizontal · top or bottom edge', 'horizontal')
        orientation.addItem('Vertical · left or right edge', 'vertical')
        qbsl.addRow('Orientation', orientation)
        quickbar_header = QCheckBox()
        quickbar_header.setObjectName('quickbar:show_header')
        quickbar_header.setToolTip(
            'Turn off the title row and leave only the command buttons')
        qbsl.addRow('Show header', quickbar_header)
        quickbar_tick = QCheckBox()
        quickbar_tick.setObjectName('quickbar:show_server_tick')
        quickbar_tick.setToolTip(
            'Show the live six-second Server Tick countdown and progress')
        qbsl.addRow('Live Server Tick', quickbar_tick)
        quickbar_ticker = QCheckBox()
        quickbar_ticker.setObjectName('quickbar:show_notification_ticker')
        quickbar_ticker.setToolTip(
            'Show each new attributable Vantage event once below the Quick Bar')
        qbsl.addRow('Notification rail', quickbar_ticker)
        quickbar_opacity = QSpinBox()
        quickbar_opacity.setRange(25, 100)
        quickbar_opacity.setSingleStep(5)
        quickbar_opacity.setSuffix('%')
        quickbar_opacity.setObjectName('quickbar:opacity')
        quickbar_opacity.setToolTip(
            'The whole Quick Bar remains readable over EverQuest')
        qbsl.addRow('Window opacity', quickbar_opacity)
        quickbar_top = QCheckBox()
        quickbar_top.setObjectName('quickbar:always_on_top')
        quickbar_top.setToolTip(
            'Keep the Quick Bar above EverQuest and other normal windows')
        qbsl.addRow('Always on top', quickbar_top)

        group_titles = {
            'windows': 'WINDOW BUTTONS',
            'tools': 'TOOLS',
            'logs': 'LOGS',
            'audio': 'AUDIO',
            'system': 'SYSTEM',
        }
        current_group = None
        for key, label, _icon_name, group in QUICKBAR_ITEMS:
            if group != current_group:
                qbsl.addRow(SettingsHeader(group_titles[group]))
                current_group = group
            visible = QCheckBox()
            visible.setObjectName(f'quickbar:show_{key}')
            visible.setToolTip(
                f'Show or hide the {label} button on the Quick Bar')
            qbsl.addRow(label, visible)
        quickbar_settings.setLayout(qbsl)
        stacked_widgets.append(('Quick Bar', quickbar_settings))

        # Appearance Settings
        appearance_settings = QFrame()
        appear_sl = QFormLayout()
        window_labels = {
            'maps': 'MAPS', 'spells': 'BUFFS', 'timers': 'TIMERS',
            'combat': 'COMBAT', 'heals': 'HEAL CHAIN', 'market': 'MARKET',
        }
        for window in (
                "maps", "spells", "timers", "combat", "heals", "market"):
            appear_sl.addRow(SettingsHeader(window_labels[window]))
            opacity = QSpinBox()
            opacity.setRange(25, 100)
            opacity.setSingleStep(5)
            opacity.setSuffix('%')
            opacity.setObjectName('%s:opacity' % window)
            appear_sl.addRow('Window opacity', opacity)
            if window != 'market':
                enable_clickthrough = QCheckBox()
                enable_clickthrough.setWhatsThis(WHATS_THIS_SHARING)
                enable_clickthrough.setObjectName('%s:clickthrough' % window)
                enable_clickthrough.setWhatsThis(WHATS_THIS_CLICKTHROUGH)
                appear_sl.addRow('Allow click-through', enable_clickthrough)
            else:
                interactive_market = QLabel(
                    'Always interactive for search and filters')
                interactive_market.setToolTip(
                    'Market does not use click-through because it contains text fields')
                appear_sl.addRow('Mouse and keyboard input', interactive_market)

            auto_hide_menu = QCheckBox()
            auto_hide_menu.setObjectName('%s:auto_hide_menu' % window)
            appear_sl.addRow('Auto-hide toolbar', auto_hide_menu)

            always_on_top = QCheckBox()
            always_on_top.setObjectName('%s:always_on_top' % window)
            appear_sl.addRow('Always on top', always_on_top)

        appearance_settings.setLayout(appear_sl)
        stacked_widgets.append(('Appearance', appearance_settings))

        return stacked_widgets

    def show_color_picker(self, window, preview):
        dialog = self._color_dialogs[window]
        if dialog.exec():
            current_color = dialog.currentColor()
            hexcolor = hex(current_color.rgb()).replace('0xff', '#')
            preview.setStyleSheet("background-color: {0}; "
                                  "border: 4px solid {0};".format(hexcolor))
        else:
            hexcolor = config.data[window]['color']
            intcolor = int(hexcolor.replace('#', '0x'), 16)
            dialog.setCurrentColor(QColor(intcolor))

    def _get_custom_timers(self):
        app = QApplication.instance()
        opener = getattr(app, 'show_triggers', None)
        if callable(opener):
            opener(owner=self)
        else:
            # Lightweight test/legacy hosts can still use the editor.
            CustomTriggerSettings(parent=self).exec()

    def _choose_fade_sound(self):
        path, _ = QFileDialog.getOpenFileName(
            self, 'Choose Fading Sound', '', 'WAV Audio (*.wav)')
        if path:
            add_custom_sound_to_combo(
                self.fade_sound_path, store_portable_file(path))

    def _choose_notification_sound(self, combo):
        path, _ = QFileDialog.getOpenFileName(
            self, 'Add Notification Sound', '', 'WAV Audio (*.wav)')
        if path:
            add_custom_sound_to_combo(combo, store_portable_file(path))

    def _dynamic_field_toggle(self, toggle_field, dynamic_field, invert=False):
        if toggle_field.isChecked():
            dynamic_field.setDisabled(not invert)
        else:
            dynamic_field.setDisabled(bool(invert))


class SettingsHeader(QLabel):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setObjectName('SettingsLabel')
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)


class TokenLineEdit(QLineEdit):
    """Line edit that completes trigger tokens at the cursor."""

    TOKENS = (
        '{c}', '{target}', '{mob}', '{spell}', '{damage}', '{ts}',
        '{COUNTER}')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._token_start = -1
        self._completer = QCompleter(self)
        self._completer.setModel(QStringListModel(list(self.TOKENS), self._completer))
        self._completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self._completer.setWidget(self)
        self._completer.activated[str].connect(self._insert_token)
        self.textEdited.connect(self._suggest_token)

    def _suggest_token(self, _):
        position = self.cursorPosition()
        before = self.text()[:position]
        start = before.rfind('{')
        if start < 0 or '}' in before[start:]:
            self._completer.popup().hide()
            return
        self._token_start = start
        self._completer.setCompletionPrefix(before[start:])
        if self._completer.completionCount():
            self._completer.complete(self.cursorRect())

    def _insert_token(self, token):
        if self._token_start < 0:
            return
        position = self.cursorPosition()
        value = self.text()
        self.setText(value[:self._token_start] + token + value[position:])
        self.setCursorPosition(self._token_start + len(token))


class TriggerMatchLogDialog(UniformScaleDialog):
    """Searchable session profiler and side-effect-free trigger test console."""

    HEADERS = (
        'Time', 'Status', 'Trigger', 'Category', 'Profile', 'Zone', 'µs',
        'Matched log line', 'Resolved output', 'Source')

    def __init__(self, parent=None):
        super().__init__(
            QSize(980, 540), parent, minimum_size=QSize(294, 162),
            initial_size=QSize(784, 432))
        self.setWindowTitle('Vantage · Trigger Match Log')
        layout = QVBoxLayout(self.scaled_surface)

        help_text = QLabel(
            'Newest first · records the exact line, resolved output, active '
            'profile, zone, source, and pattern evaluation time. History is '
            'bounded to 500 session events.')
        help_text.setObjectName('TriggerTokenLegend')
        help_text.setWordWrap(True)
        help_text.setToolTip(
            'Only parsed trigger metadata is retained; Vantage does not copy '
            'the full EverQuest log into this history')
        layout.addWidget(help_text)

        filters = QHBoxLayout()
        filters.setSpacing(4)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText('Search trigger, line, output, source…')
        self.search.setAccessibleName('Search trigger match history')
        self.search.setToolTip(
            'Filter visible history across every displayed field; Ctrl+A and '
            'normal text-edit shortcuts work here')
        search_clear = self.search.findChild(QToolButton)
        if search_clear:
            search_clear.setAccessibleName('Clear trigger history search')
            search_clear.setToolTip('Clear the trigger history search text')
        self.search.textChanged.connect(self._apply_filters)
        filters.addWidget(self.search, 1)
        self.status_filter = QComboBox()
        self.status_filter.setAccessibleName('Trigger match status filter')
        self.status_filter.setToolTip(
            'Show matches, dry-run tests, timer stages, or pattern errors')
        self.status_filter.currentIndexChanged.connect(self._apply_filters)
        filters.addWidget(self.status_filter)
        self.profile_filter = QComboBox()
        self.profile_filter.setAccessibleName('Trigger profile filter')
        self.profile_filter.setToolTip(
            'Show every profile or one character log profile')
        self.profile_filter.currentIndexChanged.connect(self._apply_filters)
        filters.addWidget(self.profile_filter)
        self.category_filter = QComboBox()
        self.category_filter.setAccessibleName('Trigger category filter')
        self.category_filter.setToolTip(
            'Show every trigger category or one exact category')
        self.category_filter.currentIndexChanged.connect(self._apply_filters)
        filters.addWidget(self.category_filter)
        layout.addLayout(filters)

        test_row = QHBoxLayout()
        test_row.setSpacing(4)
        self.test_trigger = QComboBox()
        self.test_trigger.setAccessibleName('Trigger to dry run')
        self.test_trigger.setToolTip(
            'Test all compiled triggers or limit the dry run to one trigger')
        self.test_trigger.addItem('All triggers', '')
        for item in config.data.get('spells', {}).get('custom_timers', []):
            if item and str(item[0]).strip():
                self.test_trigger.addItem(str(item[0]), str(item[0]))
        selected_trigger = str(getattr(parent, '_current_trigger', '') or '')
        selected_index = self.test_trigger.findData(selected_trigger)
        if selected_index >= 0:
            self.test_trigger.setCurrentIndex(selected_index)
        test_row.addWidget(self.test_trigger)
        self.test_line = QLineEdit()
        self.test_line.setPlaceholderText('Paste one EQ log message to dry run')
        self.test_line.setAccessibleName('Dry-run EverQuest log message')
        self.test_line.setToolTip(
            'Evaluate the exact compiled patterns without playing audio, '
            'starting timers, copying text, or showing overlays')
        self.test_line.returnPressed.connect(self._dry_run)
        test_row.addWidget(self.test_line, 1)
        run_test = QPushButton('Test Line')
        run_test.setIcon(game_icon('play'))
        run_test.setToolTip(
            'Dry run this line and add every match to the session history')
        run_test.clicked.connect(self._dry_run)
        test_row.addWidget(run_test)
        layout.addLayout(test_row)

        self.summary = QLabel('0 events')
        self.summary.setObjectName('CombatDataNotice')
        self.summary.setAccessibleName('Visible trigger history summary')
        self.summary.setToolTip(
            'Visible events, total session events, and pattern evaluation timing')
        layout.addWidget(self.summary)

        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(False)
        self.table.setAccessibleName('Trigger match and test history')
        self.table.setToolTip(
            'Select rows to copy; click a header to sort after history is loaded')
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents)
        for column in range(1, 7):
            self.table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents)
        for column in (7, 8):
            self.table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(
            9, QHeaderView.ResizeMode.ResizeToContents)
        header_tips = (
            'Time recorded in this Vantage session',
            'Matched, Test, Test end, timer stage, or Error',
            'Trigger name after token resolution where applicable',
            'Trigger group/category', 'Character profile used for this event',
            'EverQuest zone visible to Vantage',
            'Pattern evaluation time in microseconds',
            'Exact EQ message evaluated',
            'Resolved actions or dry-run result', 'Trigger provenance')
        for column, tooltip in enumerate(header_tips):
            self.table.horizontalHeaderItem(column).setToolTip(tooltip)
        layout.addWidget(self.table, 1)

        actions = QHBoxLayout()
        refresh = QToolButton()
        refresh.setObjectName('ToolbarAction')
        refresh.setText('Refresh')
        refresh.setIcon(game_icon('refresh'))
        refresh.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        refresh.setAccessibleName('Refresh trigger history')
        refresh.setToolTip('Reload the bounded in-memory trigger history')
        refresh.clicked.connect(self.refresh)
        copy = QToolButton()
        copy.setObjectName('ToolbarAction')
        copy.setText('Copy')
        copy.setIcon(game_icon('copy'))
        copy.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        copy.setAccessibleName('Copy selected trigger history rows')
        copy.setToolTip(
            'Copy selected rows as tab-separated text; copies every visible row '
            'when nothing is selected')
        copy.clicked.connect(self._copy_rows)
        export = QToolButton()
        export.setObjectName('ToolbarAction')
        export.setText('Export CSV')
        export.setIcon(game_icon('export'))
        export.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        export.setAccessibleName('Export visible trigger history')
        export.setToolTip('Export only the currently filtered rows to a CSV file')
        export.clicked.connect(self._export_csv)
        clear = QPushButton('Clear Session History')
        clear.setIcon(game_icon('delete'))
        clear.setObjectName('DangerAction')
        clear.setToolTip(
            'Clear only this bounded Vantage session history; the EQ log is untouched')
        clear.clicked.connect(self._clear)
        close = QPushButton('Close')
        close.setToolTip('Close the Trigger Match Log')
        close.clicked.connect(self.accept)
        actions.addWidget(refresh)
        actions.addWidget(copy)
        actions.addWidget(export)
        actions.addWidget(clear)
        actions.addStretch(1)
        actions.addWidget(close)
        layout.addLayout(actions)
        self._history = []
        self._visible_history = []
        self.refresh()

    def _spells(self):
        app = QApplication.instance()
        return getattr(app, '_parsers_dict', {}).get('spells')

    def refresh(self):
        parser = self._spells()
        self._history = parser.trigger_history() if parser else []
        self._rebuild_filter(
            self.status_filter, 'All statuses',
            sorted({str(entry.get('status') or 'Matched')
                    for entry in self._history}, key=str.casefold))
        self._rebuild_filter(
            self.profile_filter, 'All profiles',
            sorted({str(entry.get('profile') or 'Unspecified')
                    for entry in self._history}, key=str.casefold))
        self._rebuild_filter(
            self.category_filter, 'All categories',
            sorted({str(entry.get('category') or 'Default')
                    for entry in self._history}, key=str.casefold))
        self._apply_filters()

    @staticmethod
    def _rebuild_filter(combo, all_label, values):
        previous = str(combo.currentData() or '')
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(all_label, '')
        for value in values:
            combo.addItem(value, value)
        index = combo.findData(previous)
        combo.setCurrentIndex(max(0, index))
        combo.blockSignals(False)

    def _apply_filters(self, *_):
        query = self.search.text().strip().casefold()
        status = str(self.status_filter.currentData() or '').casefold()
        profile = str(self.profile_filter.currentData() or '').casefold()
        category = str(self.category_filter.currentData() or '').casefold()
        visible = []
        for entry in self._history:
            entry_status = str(entry.get('status') or 'Matched')
            entry_profile = str(entry.get('profile') or 'Unspecified')
            entry_category = str(entry.get('category') or 'Default')
            if status and entry_status.casefold() != status:
                continue
            if profile and entry_profile.casefold() != profile:
                continue
            if category and entry_category.casefold() != category:
                continue
            haystack = ' '.join(str(entry.get(key) or '') for key in (
                'time', 'status', 'trigger', 'category', 'profile', 'zone',
                'line', 'output', 'source')).casefold()
            if query and query not in haystack:
                continue
            visible.append(entry)
        self._visible_history = visible
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(visible))
        for row, entry in enumerate(visible):
            match_us = float(entry.get('match_us') or 0.0)
            values = (
                entry.get('time', ''), entry.get('status', 'Matched'),
                entry.get('trigger', ''), entry.get('category', ''),
                entry.get('profile') or 'Unspecified', entry.get('zone') or '—',
                f'{match_us:,.2f}' if match_us else '—',
                entry.get('line', ''), entry.get('output', ''),
                entry.get('source', ''))
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(str(value)))
        self.table.setSortingEnabled(True)
        timings = [
            float(entry.get('match_us') or 0.0) for entry in visible
            if float(entry.get('match_us') or 0.0) > 0]
        timing = (
            f' · avg {sum(timings) / len(timings):,.2f} µs · '
            f'max {max(timings):,.2f} µs' if timings else '')
        self.summary.setText(
            f'{len(visible)} of {len(self._history)} events{timing}')

    def _dry_run(self):
        parser = self._spells()
        if not parser:
            self.summary.setText('Trigger parser is not available')
            return
        line = self.test_line.text().strip()
        if not line:
            self.summary.setText('Paste one EQ log message before testing')
            self.test_line.setFocus()
            return
        count = parser.test_trigger_line(
            line, str(self.test_trigger.currentData() or ''))
        self.refresh()
        self.summary.setText(
            f'{count} dry-run match' + ('es' if count != 1 else '') +
            f' · {len(self._visible_history)} visible events')

    def _table_rows(self, prefer_selection=True):
        selected = sorted({item.row() for item in self.table.selectedItems()})
        rows = (
            selected if prefer_selection and selected else
            list(range(self.table.rowCount())))
        return [[
            self.table.item(row, column).text()
            if self.table.item(row, column) else ''
            for column in range(self.table.columnCount())]
            for row in rows]

    def _copy_rows(self):
        rows = self._table_rows()
        if not rows:
            self.summary.setText('No visible trigger events to copy')
            return
        lines = ['\t'.join(self.HEADERS)]
        lines.extend('\t'.join(row) for row in rows)
        QApplication.clipboard().setText('\n'.join(lines))
        self.summary.setText(f'Copied {len(rows)} trigger event rows')

    def _export_csv(self):
        if not self._visible_history:
            self.summary.setText('No visible trigger events to export')
            return
        path, _ = QFileDialog.getSaveFileName(
            self, 'Export Trigger Match Log', 'Vantage-Trigger-Match-Log.csv',
            'CSV table (*.csv);;All Files (*)')
        if not path:
            return
        if not path.casefold().endswith('.csv'):
            path += '.csv'
        try:
            with open(path, 'w', encoding='utf-8-sig', newline='') as output:
                writer = csv.writer(output)
                writer.writerow(self.HEADERS)
                writer.writerows(self._table_rows(prefer_selection=False))
        except OSError as error:
            QMessageBox.warning(self, 'Export Failed', str(error))
            return
        self.summary.setText(
            f'Exported {self.table.rowCount()} visible trigger events')

    def _clear(self):
        parser = self._spells()
        if not parser:
            return
        answer = QMessageBox.question(
            self, 'Clear Trigger Match Log',
            'Clear the in-memory trigger history for this session?',
            QMessageBox.StandardButton.Yes |
            QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Yes:
            parser.clear_trigger_history()
            self.refresh()


TRIGGER_ITEM_KIND = Qt.ItemDataRole.UserRole
TRIGGER_ITEM_ID = Qt.ItemDataRole.UserRole + 1


class TriggerLibraryTree(QTreeWidget):
    """Compact hierarchical library with a reliable post-drop signal."""

    structure_changed = Signal()

    def dropEvent(self, event):
        super().dropEvent(event)
        if event.isAccepted():
            self.structure_changed.emit()


class CustomTriggerSettings(UniformScaleDialog):

    def __init__(self, parent=None):
        super().__init__(
            QSize(960, 760), parent, minimum_size=QSize(288, 228),
            initial_size=QSize(768, 608))

        self._custom_triggers = {}
        self._current_trigger = ''
        self._tree_loading = False

        self.setWindowTitle("Vantage · Triggers")
        self._setup_ui()
        self._load_from_config()
        self._monitor_status_timer = QTimer(self)
        self._monitor_status_timer.setInterval(1000)
        self._monitor_status_timer.timeout.connect(self._refresh_monitor_status)
        self._refresh_monitor_status()

    def _setup_ui(self):

        layout = QVBoxLayout()

        self._monitor_enabled = QCheckBox('Monitoring On')
        self._monitor_enabled.setAccessibleName('Custom trigger monitoring On or Off')
        self._monitor_enabled.setToolTip(
            'Pause custom matches and alerts without changing saved triggers or '
            'automatic spell tracking. Existing timers retain their deadlines.')
        self._monitor_enabled.toggled.connect(self._monitor_changed)
        layout.addWidget(self._monitor_enabled)
        self._monitor_status = QLabel()
        self._monitor_status.setObjectName('InlineStatus')
        self._monitor_status.setTextFormat(Qt.TextFormat.PlainText)
        self._monitor_status.setWordWrap(True)
        self._monitor_status.setAccessibleName('Trigger monitoring, profile and log status')
        layout.addWidget(self._monitor_status)
        self._library_search = QLineEdit()
        self._library_search.setPlaceholderText('Find a trigger, group, log pattern or source…')
        self._library_search.setClearButtonEnabled(True)
        self._library_search.setAccessibleName('Search trigger library')
        self._library_search.setToolTip(
            'Filter the library without changing groups, order, saved rules or the current draft. '
            'Clear search before moving rows.')
        self._library_search.textChanged.connect(self._apply_library_filter)
        layout.addWidget(self._library_search)

        self._triggers = TriggerLibraryTree()
        self._triggers.setObjectName('TriggerLibraryTree')
        self._triggers.setAccessibleName('Trigger group and trigger library')
        self._triggers.setToolTip(
            'Groups and triggers · drag a row to reorder it or move it into another group')
        self._triggers.setHeaderLabels(('Trigger library', 'State', 'Scope'))
        self._triggers.headerItem().setToolTip(
            0, 'Nested trigger groups and individual trigger names')
        self._triggers.headerItem().setToolTip(
            1, 'Visible On or Off state for this trigger or group')
        self._triggers.headerItem().setToolTip(
            2, 'All characters or the exact character profile override')
        self._triggers.header().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch)
        self._triggers.header().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents)
        self._triggers.header().setSectionResizeMode(
            2, QHeaderView.ResizeMode.ResizeToContents)
        self._triggers.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection)
        self._triggers.setDragDropMode(
            QAbstractItemView.DragDropMode.InternalMove)
        self._triggers.setDefaultDropAction(Qt.DropAction.MoveAction)
        self._triggers.setDropIndicatorShown(True)
        self._triggers.setMinimumHeight(92)
        self._triggers.setMaximumHeight(140)
        self._triggers.itemSelectionChanged.connect(self._activated)
        self._triggers.itemChanged.connect(self._tree_item_changed)
        self._triggers.structure_changed.connect(
            lambda: self._persist_tree_structure(reload_tree=False))
        layout.addWidget(self._triggers)

        action_bar = ResponsiveActionBar(86)
        self._add_trigger_button = QPushButton()
        self._add_trigger_button.setText('New trigger')
        self._add_trigger_button.setIcon(game_icon('add'))
        self._add_trigger_button.setToolTip(
            'Create a trigger inside the selected group')
        self._add_trigger_button.clicked.connect(self._add_trigger)
        action_bar.addWidget(self._add_trigger_button)

        self._add_group_button = QPushButton('Group')
        self._add_group_button.setIcon(game_icon('layers'))
        self._add_group_button.setToolTip(
            'Create a group; use / in the name for nested groups')
        self._add_group_button.clicked.connect(self._add_group)
        action_bar.addWidget(self._add_group_button)

        self._clone_trigger_button = QPushButton('Clone')
        self._clone_trigger_button.setIcon(game_icon('copy'))
        self._clone_trigger_button.setToolTip(
            'Duplicate the selected trigger as an editable copy')
        self._clone_trigger_button.clicked.connect(self._clone_trigger)
        action_bar.addWidget(self._clone_trigger_button)

        self._remove_trigger_button = QPushButton()
        self._remove_trigger_button.setText('Delete')
        self._remove_trigger_button.setIcon(game_icon('delete'))
        self._remove_trigger_button.setObjectName('DangerAction')
        self._remove_trigger_button.setToolTip(
            'Delete the selected trigger; deleting a group moves its triggers to its parent')
        self._remove_trigger_button.clicked.connect(self._remove_trigger)
        action_bar.addWidget(self._remove_trigger_button)

        self._save_trigger_button = QPushButton()
        self._save_trigger_button.setText('Save')
        self._save_trigger_button.setIcon(game_icon('spawn'))
        self._save_trigger_button.setObjectName('PrimaryAction')
        self._save_trigger_button.setToolTip(
            'Save every edited trigger, group and character override')
        self._save_trigger_button.clicked.connect(self._save_trigger)
        action_bar.addWidget(self._save_trigger_button)

        self._import_gina_button = QPushButton('Import Trigger Pack…')
        self._import_gina_button.setToolTip(
            'Import editable copies from .gtp, ShareData.xml, XML, or .gtt; '
            'review every trigger before committing')
        self._import_gina_button.setIcon(game_icon('refresh'))
        self._import_gina_button.clicked.connect(self._import_gina)
        action_bar.addWidget(self._import_gina_button)
        self._export_pack_button = QPushButton('Share…')
        self._export_pack_button.setIcon(game_icon('export'))
        self._export_pack_button.setToolTip(
            'Share the saved selected trigger/group, or explicitly choose all saved triggers. '
            'Review scope, included WAVs and compatibility before sharing.')
        share_menu = QMenu(self._export_pack_button)
        for label, callback in (
                ('Save native JSON pack…', self._export_native_pack),
                ('Save GINA .gtp compatibility pack…', self._export_gina_pack),
                ('Copy Vantage share code…', lambda: self._copy_share(False)),
                ('Copy Vantage share link…', lambda: self._copy_share(True))):
            share_menu.addAction(label, callback)
        self._export_pack_button.setMenu(share_menu)
        action_bar.addWidget(self._export_pack_button)

        history_button = QPushButton('Match Log')
        history_button.setIcon(game_icon('combat'))
        history_button.setToolTip(
            'Show exactly which triggers matched and which sound or overlay they produced')
        history_button.clicked.connect(self._show_match_log)
        action_bar.addWidget(history_button)

        layout.addWidget(action_bar)

        sharing_row = QHBoxLayout()
        sharing_row.addWidget(QLabel('Share scope'))
        self._share_scope = QComboBox()
        self._share_scope.addItem('Saved selection only', 'selection')
        self._share_scope.addItem('All saved triggers', 'all')
        self._share_scope.setAccessibleName('Explicit trigger sharing scope')
        self._share_scope.setToolTip('Selection means one saved trigger or its selected group. Unsaved edits are not shared.')
        sharing_row.addWidget(self._share_scope, 1)
        self._paste_share_button = QPushButton('Paste code or link…')
        self._paste_share_button.setToolTip('Review a self-contained Vantage share as disabled copies; no network request or GimaLink service.')
        self._paste_share_button.clicked.connect(self._paste_share)
        sharing_row.addWidget(self._paste_share_button)
        layout.addLayout(sharing_row)

        self._advanced_toggle = QCheckBox('Advanced options')
        self._advanced_toggle.setAccessibleName('Show advanced trigger options')
        self._advanced_toggle.setToolTip(
            'Show profile/zone rules, regular expressions, group overrides and timer stages. '
            'Hiding them never clears saved values; configured advanced options open automatically.')
        self._advanced_toggle.toggled.connect(self._set_advanced_visible)
        disclosure_row = QHBoxLayout()
        disclosure_row.addWidget(self._advanced_toggle)
        disclosure_row.addStretch(1)
        self._sample_toggle = QPushButton('Show match check')
        self._sample_toggle.setCheckable(True)
        self._sample_toggle.setAccessibleName('Show or hide safe sample match check')
        self._sample_toggle.setToolTip('Expand a no-actions draft match check; collapsing keeps the result.')
        disclosure_row.addWidget(self._sample_toggle)
        layout.addLayout(disclosure_row)

        self._sample_host = QWidget()
        sample_layout = QVBoxLayout(self._sample_host)
        sample_layout.setContentsMargins(0, 0, 0, 0)
        sample_layout.setSpacing(4)
        self._sample_host.setVisible(False)
        self._sample_toggle.toggled.connect(self._sample_host.setVisible)
        self._sample_toggle.toggled.connect(lambda checked: self._sample_toggle.setText(
            'Hide match check' if checked else 'Show match check'))

        sample_row = QHBoxLayout()
        self._sample_line = QLineEdit()
        self._sample_line.setMaxLength(2048)
        self._sample_line.setPlaceholderText('Paste one sample EQ log line to check this draft…')
        self._sample_line.setAccessibleName('Sample log line for safe trigger matching')
        self._sample_line.setToolTip(
            'Check the current unsaved rule and expand captures without audio, '
            'timers, clipboard changes or overlays.')
        self._sample_line.returnPressed.connect(self._match_sample_line)
        sample_row.addWidget(self._sample_line, 1)
        self._sample_match_button = QPushButton('Check match')
        self._sample_match_button.setAccessibleName('Dry-run current trigger against sample line')
        self._sample_match_button.clicked.connect(self._match_sample_line)
        sample_row.addWidget(self._sample_match_button)
        sample_layout.addLayout(sample_row)
        self._sample_result = QPlainTextEdit('Match check · no actions are played or started')
        self._sample_result.setObjectName('InlineStatus')
        self._sample_result.setReadOnly(True)
        self._sample_result.setMaximumHeight(90)
        self._sample_result.setAccessibleName('Sample match result and expanded output')
        self._sample_result.setToolTip(
            'Read-only dry-run result: captures and expanded output from the '
            'current unsaved trigger and sample log line. No audio, timers, '
            'clipboard changes or overlays are run.')
        self._sample_result.setVisible(False)
        sample_layout.addWidget(self._sample_result)
        layout.addWidget(self._sample_host)

        trigger_layout = polish_form(QFormLayout())
        self._trigger_form = trigger_layout
        trigger_layout.setSpacing(6)

        trigger_layout.addRow(SettingsHeader('TRIGGER'))

        self._trigger_name = TokenLineEdit()
        self._trigger_name.setMaxLength(120)
        self._trigger_name.setToolTip(
            'Editable name used in the library and match history')
        trigger_layout.addRow('Name', self._trigger_name)

        self._trigger_text = TokenLineEdit()
        self._trigger_text.setAccessibleName('Trigger log text')
        self._trigger_text.setToolTip(
            'Words or a phrase to find anywhere in an EQ log line')
        trigger_layout.addRow('Log text', self._trigger_text)

        self._trigger_match_mode = QComboBox()
        self._trigger_match_mode.addItem('Contains text', 'contains')
        self._trigger_match_mode.addItem('Entire log line', 'full')
        self._trigger_match_mode.setAccessibleName('Trigger text matching scope')
        self._trigger_match_mode.setToolTip(
            'Contains text finds literal words anywhere, ignoring case. '
            'Entire log line supports tokens and wildcards. Existing rules keep their saved mode.')
        self._trigger_match_mode.setAccessibleDescription(
            self._trigger_match_mode.toolTip())
        self._trigger_match_mode.currentIndexChanged.connect(
            self._refresh_trigger_match_mode)
        trigger_layout.addRow('Text match', self._trigger_match_mode)

        token_legend = self._token_legend = QLabel('Tokens: type { for suggestions · * matches any text')
        token_legend.setObjectName('TriggerTokenLegend')
        token_legend.setWordWrap(True)
        token_legend.setMaximumHeight(88)
        token_legend.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        token_legend.setToolTip(
            'Type an opening brace in token-aware fields to choose a valid token')
        trigger_layout.addWidget(token_legend)

        self._trigger_time = QLineEdit()
        self._trigger_time.setText("hh:mm:ss")
        self._trigger_time.setToolTip(
            'Timer duration in H:MM:SS; for example 00:03:00 is three minutes. '
            'Use {ts} in match text for a captured duration.')

        self._trigger_enabled = QCheckBox('Trigger On')
        self._trigger_enabled.setChecked(True)
        self._trigger_enabled.setAccessibleName('Individual trigger On or Off')
        self._trigger_enabled.setAccessibleDescription(
            'Press Space to switch only this trigger On or Off. The saved '
            'Sound, text-to-speech, timer, and overlay settings are preserved.')
        self._trigger_enabled.setToolTip(
            'Turn only this trigger On or Off without changing its category '
            'or delivery settings')
        self._trigger_enabled.toggled.connect(self._sync_trigger_enabled_text)
        trigger_layout.addRow('Status', self._trigger_enabled)

        self._trigger_audio_muted = QCheckBox('Mute this trigger')
        self._trigger_audio_muted.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._trigger_audio_muted.setAccessibleName('Mute this trigger audio')
        self._trigger_audio_muted.setAccessibleDescription(
            'Silence this trigger Sound/WAV and text-to-speech in all phases. '
            'Detection, timers and visual alerts stay enabled. Save applies '
            'the change; uncheck restores your saved audio choices.')
        self._trigger_audio_muted.setToolTip(
            self._trigger_audio_muted.accessibleDescription())
        trigger_layout.addRow('Audio mute', self._trigger_audio_muted)

        self._test_trigger_button = QPushButton('Test trigger now')
        self._test_trigger_button.setIcon(game_icon('play'))
        self._test_trigger_button.setAccessibleName(
            'Test selected trigger notification')
        self._test_trigger_button.setAccessibleDescription(
            'Sends a visible Quick Bar test and exercises the currently '
            'selected Sound, text-to-speech, or Off delivery without waiting '
            'for an EverQuest log line.')
        self._test_trigger_button.setToolTip(
            'Test this trigger\'s current Quick Bar, overlay, and audio route')
        self._test_trigger_button.clicked.connect(self._test_trigger_action)
        self._trigger_test_status = QLabel('Test status · ready')
        self._trigger_test_status.setTextFormat(Qt.TextFormat.PlainText)
        self._trigger_test_status.setWordWrap(True)
        self._trigger_test_status.setAccessibleName(
            'Trigger test status: ready')
        self._trigger_test_status.setAccessibleDescription(
            'Result of the most recent trigger notification test.')
        trigger_layout.addRow('Test action', self._test_trigger_button)
        trigger_layout.addRow('Test status', self._trigger_test_status)

        self._trigger_regex = QCheckBox('Regular expression')
        self._trigger_regex.setToolTip(
            'For advanced or imported patterns only; normal triggers do not need it')
        self._trigger_regex.toggled.connect(self._refresh_trigger_match_mode)
        trigger_layout.addRow('Pattern mode', self._trigger_regex)

        self._trigger_match_cooldown = QDoubleSpinBox()
        self._trigger_match_cooldown.setRange(0.0, 300.0)
        self._trigger_match_cooldown.setDecimals(2)
        self._trigger_match_cooldown.setSingleStep(0.25)
        self._trigger_match_cooldown.setSuffix(' s')
        self._trigger_match_cooldown.setAccessibleName(
            'Trigger repeat guard duration')
        self._trigger_match_cooldown.setAccessibleDescription(
            'Suppress the same trigger for this many seconds. The Mob is '
            'casting alert applies the guard independently to each actor.')
        self._trigger_match_cooldown.setToolTip(
            'Short duplicate guard after a match; set 0 to allow every line')
        trigger_layout.addRow('Repeat guard', self._trigger_match_cooldown)

        self._trigger_source = QLabel('Vantage')
        self._trigger_source.setTextFormat(Qt.TextFormat.PlainText)
        self._trigger_source.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        trigger_layout.addRow('Source', self._trigger_source)

        self._trigger_category = QComboBox()
        self._trigger_category.setEditable(True)
        self._trigger_category.setAccessibleName('Trigger category')
        self._trigger_category.setToolTip(
            'Group related triggers and enable or disable the whole category')
        self._trigger_category.lineEdit().setToolTip(
            'Choose or type the category used to organize this trigger')
        self._trigger_category.currentTextChanged.connect(
            self._category_changed)
        trigger_layout.addRow('Category', self._trigger_category)

        self._category_enabled = QCheckBox('Enabled for this category')
        self._category_enabled.setToolTip(
            'Turn this group on or off for the selected character scope')
        self._category_enabled.setChecked(True)
        trigger_layout.addRow('Category status', self._category_enabled)

        self._category_scope = QComboBox()
        self._category_scope.setEditable(True)
        self._category_scope.addItem('All characters', '')
        active_profile = str(config.data.get(
            'sharing', {}).get('player_name', '')).strip()
        if active_profile and active_profile != 'ConfigureMe':
            self._category_scope.addItem(active_profile, active_profile)
        self._category_scope.setToolTip(
            'Choose All characters or type one exact character name for a group override')
        self._category_scope.lineEdit().setToolTip(
            'Type one exact character name, or use All characters for the global group style')
        self._category_scope.lineEdit().setAccessibleName(
            'Trigger group character scope')
        self._category_scope.currentTextChanged.connect(self._category_changed)
        trigger_layout.addRow('Group applies to', self._category_scope)

        self._category_color = InheritedColorPicker(
            'Remove this group override and inherit its parent or overlay color')
        self._category_color.setToolTip(
            'A group color is inherited by child groups and triggers unless overridden')
        trigger_layout.addRow('Group text color', self._category_color)

        self._trigger_profile = QLineEdit()
        self._trigger_profile.setPlaceholderText('Blank = every character')
        self._trigger_profile.setToolTip(
            'Optional exact character profile for this trigger')
        trigger_layout.addRow('Character profile', self._trigger_profile)

        self._trigger_zone = QLineEdit()
        self._trigger_zone.setPlaceholderText('Blank = all zones')
        self._trigger_zone.setToolTip(
            'Optional exact zone restriction; blank allows every zone')
        trigger_layout.addRow('Zone', self._trigger_zone)

        self._trigger_comments = QLineEdit()
        self._trigger_comments.setPlaceholderText(
            'Optional notes about purpose, source, or setup')
        self._trigger_comments.setToolTip(
            'Local notes that do not affect matching or trigger actions')
        trigger_layout.addRow('Comments', self._trigger_comments)

        self._trigger_alert = TokenLineEdit()
        self._trigger_alert.setPlaceholderText('Optional overlay alert')
        self._trigger_alert.setToolTip(
            'Text shown on the selected overlay when this trigger matches')
        self._trigger_color = InheritedColorPicker(
            'Remove this trigger override and inherit its group or overlay color')
        self._trigger_color.setToolTip(
            'Final text-color override for this trigger only')

        self._trigger_overlay = QComboBox()
        self._refresh_overlay_routes()
        self._trigger_overlay.setToolTip(
            'Route this trigger to any user-defined, independently positioned overlay')

        self._trigger_restart = QComboBox()
        self._trigger_restart.addItem('Restart existing timer', 'restart')
        self._trigger_restart.addItem('Keep existing timer', 'keep')
        self._trigger_restart.addItem('Start another instance', 'new')
        self._trigger_restart.setToolTip(
            'Choose what happens when the same timer matches again')

        self._trigger_end_text = TokenLineEdit()
        self._trigger_end_text.setPlaceholderText(
            'Optional log text that ends this timer early')
        self._trigger_enders = QTableWidget(0, 2)
        self._trigger_enders.setObjectName('TriggerEarlyEndersTable')
        self._trigger_enders.setAccessibleName(
            'Independent trigger ending patterns')
        self._trigger_enders.setAccessibleDescription(
            'Each row is a separate log pattern that can end this timer early.')
        self._trigger_enders.setHorizontalHeaderLabels(('Log text', 'Regex'))
        self._trigger_enders.horizontalHeaderItem(0).setToolTip(
            'Independent log pattern that immediately ends the running timer')
        self._trigger_enders.horizontalHeaderItem(1).setToolTip(
            'Whether only this early-ending pattern uses regular expressions')
        self._trigger_enders.verticalHeader().setVisible(False)
        self._trigger_enders.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch)
        self._trigger_enders.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents)
        self._trigger_enders.setMinimumHeight(112)
        self._trigger_enders.setToolTip(
            'Any matching row immediately ends this timer; each row can use plain text or regex')
        ender_host = QWidget()
        ender_layout = QVBoxLayout(ender_host)
        ender_layout.setContentsMargins(0, 0, 0, 0)
        ender_layout.setSpacing(3)
        ender_layout.addWidget(self._trigger_enders)
        ender_actions = QHBoxLayout()
        add_ender = QPushButton('Add ender')
        add_ender.setIcon(game_icon('add'))
        add_ender.setToolTip('Add another independent early-ending log pattern')
        add_ender.clicked.connect(lambda: self._add_end_pattern())
        remove_ender = QPushButton('Delete selected')
        remove_ender.setIcon(game_icon('delete'))
        remove_ender.setObjectName('DangerAction')
        remove_ender.setToolTip('Delete the selected early-ending pattern')
        remove_ender.clicked.connect(self._remove_end_pattern)
        ender_actions.addWidget(add_ender)
        ender_actions.addWidget(remove_ender)
        ender_layout.addLayout(ender_actions)

        trigger_sound_panel = QWidget()
        trigger_sound_row = QVBoxLayout(trigger_sound_panel)
        trigger_sound_row.setContentsMargins(0, 0, 0, 0)
        self._trigger_sound = QComboBox()
        self._trigger_sound.setAccessibleName('Trigger sound gallery')
        set_sound_combo_value(self._trigger_sound, DEFAULT_SOUND)
        trigger_sound_row.addWidget(self._trigger_sound)
        trigger_sound_actions = ResponsiveActionBar(96)
        trigger_sound_browse = QPushButton('Choose WAV…')
        trigger_sound_browse.setIcon(game_icon('copy'))
        trigger_sound_browse.setToolTip(
            'Copy a custom WAV into the portable Vantage sound gallery')
        trigger_sound_browse.setAccessibleName(
            'Choose WAV for basic trigger sound')
        trigger_sound_browse.clicked.connect(self._choose_trigger_sound)
        trigger_sound_actions.addWidget(trigger_sound_browse)
        trigger_sound_test = QPushButton('Test')
        trigger_sound_test.setIcon(game_icon('play'))
        trigger_sound_test.setToolTip(
            'Play the selected trigger sound at the configured trigger volume')
        trigger_sound_test.setAccessibleName('Test basic trigger sound')
        trigger_sound_test.clicked.connect(
            lambda: self._test_trigger_sound(
                self._trigger_sound, 'Test · trigger sound'))
        trigger_sound_actions.addWidget(trigger_sound_test)
        trigger_sound_row.addWidget(trigger_sound_actions)
        self._trigger_timer_type = QComboBox()
        self._trigger_timer_type.addItem('No timer', 'none')
        self._trigger_timer_type.addItem('Timer · count down', 'countdown')
        self._trigger_timer_type.addItem('Stopwatch · count up', 'stopwatch')
        self._trigger_timer_type.addItem('Repeating timer', 'repeating')
        self._trigger_timer_type.setToolTip(
            'Choose the same four timer modes supported by full trigger tools')
        self._trigger_timer_type.currentIndexChanged.connect(
            self._timer_type_changed)
        self._trigger_timer_name = TokenLineEdit()
        self._trigger_timer_name.setPlaceholderText(
            'Blank = use trigger name')
        self._trigger_timer_name.setToolTip(
            'Visible timer label; supports the same captured tokens as display text')
        self._trigger_restart_name = QCheckBox(
            'Match running timers by displayed timer name')
        self._trigger_restart_name.setToolTip(
            'Allow another trigger with the same resolved timer name to restart '
            'or keep that timer; off keeps each trigger independent')
        self._trigger_visible_seconds = QSpinBox()
        self._trigger_visible_seconds.setRange(0, 86400)
        self._trigger_visible_seconds.setSuffix(' s')
        self._trigger_visible_seconds.setToolTip(
            '0 shows the whole countdown; otherwise show only its final seconds')
        self._trigger_counter_reset = QSpinBox()
        self._trigger_counter_reset.setRange(0, 86400)
        self._trigger_counter_reset.setSuffix(' s')
        self._trigger_counter_reset.setToolTip(
            'Reset {COUNTER} after this many seconds without another match')

        self._trigger_clipboard = TokenLineEdit()
        self._trigger_clipboard.setPlaceholderText(
            'Optional resolved text copied on a match')
        self._trigger_clipboard.setToolTip(
            'Leave blank to avoid changing the Windows clipboard')

        self._trigger_tts = TokenLineEdit()
        self._trigger_tts.setPlaceholderText(
            'Optional text spoken through the Windows voice')
        self._trigger_interrupt_speech = QCheckBox('Interrupt current speech')
        self._trigger_interrupt_speech.setToolTip(
            'Stop the current Vantage voice before speaking this action')

        self._trigger_ending_seconds = QSpinBox()
        self._trigger_ending_seconds.setRange(0, 86400)
        self._trigger_ending_seconds.setSuffix(' s before end')
        self._trigger_ending_seconds.setToolTip(
            'Fire the Timer Ending actions at this remaining time; 0 disables them')
        self._trigger_ending_alert = TokenLineEdit()
        self._trigger_ending_alert.setPlaceholderText(
            'Optional text when the timer is ending')
        self._trigger_ending_sound = QComboBox()
        set_sound_combo_value(self._trigger_ending_sound, '')
        self._trigger_ending_tts = TokenLineEdit()
        self._trigger_ending_tts.setPlaceholderText(
            'Optional speech when the timer is ending')
        self._trigger_ending_interrupt = QCheckBox('Interrupt current speech')

        self._trigger_ended_alert = TokenLineEdit()
        self._trigger_ended_alert.setPlaceholderText(
            'Optional text when the timer reaches zero')
        self._trigger_ended_sound = QComboBox()
        set_sound_combo_value(self._trigger_ended_sound, '')
        self._trigger_ended_tts = TokenLineEdit()
        self._trigger_ended_tts.setPlaceholderText(
            'Optional speech when the timer reaches zero')
        self._trigger_ended_interrupt = QCheckBox('Interrupt current speech')

        def delivery_combo(label):
            combo = QComboBox()
            combo.addItem('Sound / WAV', 'sound')
            combo.addItem('Text to speech', 'tts')
            combo.addItem('Off', 'off')
            combo.setAccessibleName(f'{label} audio delivery')
            combo.setAccessibleDescription(
                f'Choose one audio output for {label.casefold()}: '
                'a gallery or custom WAV, Windows text to speech, or no audio.')
            combo.setToolTip(
                'Choose exactly one audio action; visual display text is configured separately')
            return combo

        def voice_combo(label):
            combo = QComboBox()
            combo.addItem(vantage_command_voice_label(), '')
            for voice in speech_voice_names():
                combo.addItem(voice, voice)
            combo.setAccessibleName(f'{label} Windows voice')
            combo.setAccessibleDescription(
                vantage_command_voice_description())
            combo.setToolTip(
                'Choose an installed Windows voice for this trigger phase. '
                + vantage_command_voice_description())
            return combo

        def speech_spin(label, kind, minimum, maximum, value, suffix):
            spin = QSpinBox()
            spin.setRange(minimum, maximum)
            spin.setValue(value)
            spin.setSuffix(suffix)
            spin.setAccessibleName(f'{label} speech {kind}')
            spin.setAccessibleDescription(
                f'{kind.title()} applied only to {label.casefold()} text to speech')
            spin.setToolTip(
                f'Set {kind} for this phase; Master Volume and character '
                'profile volume are still applied')
            return spin

        self._trigger_delivery = delivery_combo('Basic trigger')
        self._trigger_ending_delivery = delivery_combo('Timer ending')
        self._trigger_ended_delivery = delivery_combo('Timer ended')
        self._trigger_tts_voice = voice_combo('Basic trigger')
        self._trigger_ending_voice = voice_combo('Timer ending')
        self._trigger_ended_voice = voice_combo('Timer ended')
        self._trigger_tts_volume = speech_spin(
            'Basic trigger', 'volume', 0, 100, 100, '%')
        self._trigger_ending_volume = speech_spin(
            'Timer ending', 'volume', 0, 100, 100, '%')
        self._trigger_ended_volume = speech_spin(
            'Timer ended', 'volume', 0, 100, 100, '%')
        self._trigger_tts_pitch = speech_spin(
            'Basic trigger', 'pitch', -10, 10, 0, '')
        self._trigger_ending_pitch = speech_spin(
            'Timer ending', 'pitch', -10, 10, 0, '')
        self._trigger_ended_pitch = speech_spin(
            'Timer ended', 'pitch', -10, 10, 0, '')

        def speech_panel(
                editor, interrupt, voice, volume, pitch, source, label):
            panel = QWidget()
            panel_layout = polish_form(QFormLayout(panel))
            # This compound editor is often displayed in the narrow action
            # side of a splitter.  Stack labels above controls so fields keep
            # a useful width, then let the enclosing tab scroll vertically.
            panel_layout.setRowWrapPolicy(
                QFormLayout.RowWrapPolicy.WrapAllRows)
            panel_layout.setContentsMargins(0, 0, 0, 0)
            panel_layout.setSpacing(3)
            for control in (editor, voice, volume, pitch):
                control.setMinimumHeight(34)
                # The application stylesheet is applied after construction
                # and otherwise replaces QWidget's minimum with its generic
                # 24 px rule.  Keep these scaled-dialog fields at a readable
                # physical height at the normal 80% dialog scale.
                control.setStyleSheet('min-height: 30px;')
            interrupt.setMinimumHeight(30)
            editor.setToolTip(
                'Resolved tokens are spoken by the built-in Windows voice')
            editor.setAccessibleName(f'{label} speech message')
            panel_layout.addRow('Message', editor)
            panel_layout.addRow('Voice', voice)
            panel_layout.addRow('Volume', volume)
            panel_layout.addRow('Pitch', pitch)
            row = QHBoxLayout()
            interrupt.setToolTip(
                'Stop current Vantage speech before speaking this action')
            test = QPushButton('Test voice')
            test.setMinimumHeight(30)
            test.setIcon(game_icon('play'))
            test.setToolTip('Speak this text now using the Windows voice')
            test.setAccessibleName(f'Test {label.casefold()} speech')
            status = QLabel('')
            status.setWordWrap(True)
            status.setVisible(False)
            status.setAccessibleName(f'{label} speech test: no result yet')
            status.setAccessibleDescription(
                f'Live result of the {label.casefold()} speech test.')
            test.clicked.connect(lambda: self._test_trigger_speech(
                editor, interrupt, voice, volume, pitch, source, label,
                status))
            row.addWidget(interrupt)
            row.addWidget(test)
            panel_layout.addRow('Speech action', row)
            panel_layout.addRow('Test status', status)
            panel._speech_status = status
            panel._speech_test = test
            return panel

        basic_speech_panel = speech_panel(
            self._trigger_tts, self._trigger_interrupt_speech,
            self._trigger_tts_voice, self._trigger_tts_volume,
            self._trigger_tts_pitch, 'Test · trigger speech',
            'Basic trigger')
        ending_speech_panel = speech_panel(
            self._trigger_ending_tts, self._trigger_ending_interrupt,
            self._trigger_ending_voice, self._trigger_ending_volume,
            self._trigger_ending_pitch, 'Test · timer ending speech',
            'Timer ending')
        ended_speech_panel = speech_panel(
            self._trigger_ended_tts, self._trigger_ended_interrupt,
            self._trigger_ended_voice, self._trigger_ended_volume,
            self._trigger_ended_pitch, 'Test · timer ended speech',
            'Timer ended')

        def stage_sound_panel(combo, source, label):
            panel = QWidget()
            panel_layout = QVBoxLayout(panel)
            panel_layout.setContentsMargins(0, 0, 0, 0)
            panel_layout.setSpacing(3)
            combo.setToolTip(
                'Choose No sound, a built-in sound, or a portable custom WAV')
            combo.setAccessibleName(f'{label} sound gallery')
            combo.setAccessibleDescription(
                f'Choose a built-in or custom WAV for {label.casefold()}.')
            panel_layout.addWidget(combo)
            actions = ResponsiveActionBar(96)
            choose = QPushButton('Choose WAV…')
            choose.setIcon(game_icon('copy'))
            choose.setToolTip('Copy a custom WAV into Vantage portable data')
            choose.setAccessibleName(f'Choose WAV for {label.casefold()}')
            choose.clicked.connect(lambda: self._choose_stage_sound(combo))
            actions.addWidget(choose)
            test = QPushButton('Test')
            test.setIcon(game_icon('play'))
            test.setToolTip('Play this stage sound at the configured volume')
            test.setAccessibleName(f'Test {label.casefold()} sound')
            test.clicked.connect(lambda: self._test_trigger_sound(combo, source))
            actions.addWidget(test)
            panel_layout.addWidget(actions)
            return panel

        ending_sound_panel = stage_sound_panel(
            self._trigger_ending_sound, 'Test · timer ending sound',
            'Timer ending')
        ended_sound_panel = stage_sound_panel(
            self._trigger_ended_sound, 'Test · timer ended sound',
            'Timer ended')

        self._trigger_delivery_panels = (
            (self._trigger_delivery, trigger_sound_panel,
             basic_speech_panel),
            (self._trigger_ending_delivery, ending_sound_panel,
             ending_speech_panel),
            (self._trigger_ended_delivery, ended_sound_panel,
             ended_speech_panel),
        )
        for delivery, sound_panel, speech_widget in \
                self._trigger_delivery_panels:
            delivery.currentIndexChanged.connect(
                lambda _index, selector=delivery, sound=sound_panel,
                speech=speech_widget: self._trigger_delivery_changed(
                    selector, sound, speech))

        action_tabs = QTabWidget()
        self._action_tabs = action_tabs
        action_tabs.setObjectName('TriggerActionTabs')
        action_tabs.setToolTip(
            'Basic, Timer, Timer Ending, and Timer Ended behaviors are independent')

        basic_page = QWidget()
        basic_layout = polish_form(QFormLayout(basic_page))
        self._basic_form = basic_layout
        basic_layout.addRow('Display text', self._trigger_alert)
        basic_layout.addRow('Text color', self._trigger_color)
        basic_layout.addRow('Overlay route', self._trigger_overlay)
        basic_layout.addRow('Delivery', self._trigger_delivery)
        basic_layout.addRow('Sound', trigger_sound_panel)
        basic_layout.addRow('Text-to-speech', basic_speech_panel)
        basic_layout.addRow('Copy to clipboard', self._trigger_clipboard)
        trigger_sound_panel._delivery_label = \
            basic_layout.labelForField(trigger_sound_panel)
        trigger_sound_panel._delivery_label.setBuddy(self._trigger_sound)
        basic_speech_panel._delivery_label = \
            basic_layout.labelForField(basic_speech_panel)
        basic_speech_panel._delivery_label.setBuddy(self._trigger_tts)

        timer_page = QWidget()
        timer_layout = polish_form(QFormLayout(timer_page))
        self._timer_form = timer_layout
        timer_layout.addRow('Timer type', self._trigger_timer_type)
        timer_layout.addRow('Timer name', self._trigger_timer_name)
        timer_layout.addRow('Duration', self._trigger_time)
        timer_layout.addRow('Visible duration', self._trigger_visible_seconds)
        timer_layout.addRow('When running', self._trigger_restart)
        timer_layout.addRow('Restart scope', self._trigger_restart_name)
        timer_layout.addRow('Early enders', ender_host)
        timer_layout.addRow('Counter reset', self._trigger_counter_reset)

        ending_page = QWidget()
        ending_layout = polish_form(QFormLayout(ending_page))
        ending_layout.addRow('Threshold', self._trigger_ending_seconds)
        ending_layout.addRow('Display text', self._trigger_ending_alert)
        ending_layout.addRow('Delivery', self._trigger_ending_delivery)
        ending_layout.addRow('Sound', ending_sound_panel)
        ending_layout.addRow('Text-to-speech', ending_speech_panel)
        ending_sound_panel._delivery_label = \
            ending_layout.labelForField(ending_sound_panel)
        ending_sound_panel._delivery_label.setBuddy(
            self._trigger_ending_sound)
        ending_speech_panel._delivery_label = \
            ending_layout.labelForField(ending_speech_panel)
        ending_speech_panel._delivery_label.setBuddy(
            self._trigger_ending_tts)

        ended_page = QWidget()
        ended_layout = polish_form(QFormLayout(ended_page))
        ended_layout.addRow('Display text', self._trigger_ended_alert)
        ended_layout.addRow('Delivery', self._trigger_ended_delivery)
        ended_layout.addRow('Sound', ended_sound_panel)
        ended_layout.addRow('Text-to-speech', ended_speech_panel)
        ended_sound_panel._delivery_label = \
            ended_layout.labelForField(ended_sound_panel)
        ended_sound_panel._delivery_label.setBuddy(
            self._trigger_ended_sound)
        ended_speech_panel._delivery_label = \
            ended_layout.labelForField(ended_speech_panel)
        ended_speech_panel._delivery_label.setBuddy(
            self._trigger_ended_tts)

        # Reclaim inactive delivery space instead of compressing two complete
        # editors into the same short tab.  Every page is independently
        # scrollable, so keyboard focus can reveal all controls at a readable
        # height even when the dialog is at its minimum/default size.
        self._refresh_trigger_delivery_panels()

        def add_action_page(page, label, object_name):
            page.setMinimumHeight(max(600, page.minimumSizeHint().height()))
            area = scrollable(page, object_name)
            area.setAccessibleName(f'{label} trigger action settings')
            area.setAccessibleDescription(
                f'Scrollable {label.casefold()} controls for this trigger')
            action_tabs.addTab(area, label)
            return area

        self._basic_action_scroll = add_action_page(
            basic_page, 'Basic', 'TriggerBasicActionScroll')
        self._timer_action_scroll = add_action_page(
            timer_page, 'Timer', 'TriggerTimerActionScroll')
        self._ending_action_scroll = add_action_page(
            ending_page, 'Timer Ending', 'TriggerEndingActionScroll')
        self._ended_action_scroll = add_action_page(
            ended_page, 'Timer Ended', 'TriggerEndedActionScroll')
        ensure_tab_tooltips(action_tabs, {
            'Basic': 'Configure the actions fired when this trigger matches',
            'Timer': 'Configure timer type, duration, restart, and early ending',
            'Timer Ending': 'Configure actions fired before the timer expires',
            'Timer Ended': 'Configure actions fired when the timer expires',
        })
        trigger_host = QWidget()
        trigger_host.setLayout(trigger_layout)
        editor_split = QSplitter(Qt.Orientation.Horizontal)
        editor_split.setObjectName('TriggerEditorSplit')
        editor_split.setChildrenCollapsible(False)
        core_scroll = scrollable(trigger_host, 'TriggerEditScroll')
        core_scroll.setMinimumWidth(290)
        action_tabs.setMinimumWidth(290)
        editor_split.addWidget(core_scroll)
        editor_split.addWidget(action_tabs)
        editor_split.setStretchFactor(0, 1)
        editor_split.setStretchFactor(1, 1)
        layout.addWidget(editor_split, 1)

        button_layout = QHBoxLayout()
        button_layout.addWidget(QWidget(), 1)  # spacer
        self._exit_button = QPushButton("Close")
        self._exit_button.setToolTip(
            'Save the trigger library and close this editor')
        self._exit_button.clicked.connect(self._close)
        button_layout.addWidget(self._exit_button)
        layout.addItem(button_layout)

        self.scaled_surface.setLayout(layout)
        self._advanced_core_fields = (
            self._trigger_regex, self._trigger_match_cooldown, self._trigger_source,
            self._category_enabled, self._category_scope, self._category_color,
            self._trigger_profile, self._trigger_zone, self._trigger_comments,
        )
        self._advanced_basic_fields = (self._trigger_color, self._trigger_clipboard)
        self._advanced_timer_fields = (
            self._trigger_visible_seconds, self._trigger_restart,
            self._trigger_restart_name, ender_host, self._trigger_counter_reset,
        )
        self._set_advanced_visible(False)

    def _refresh_trigger_match_mode(self, *_):
        regex = self._trigger_regex.isChecked()
        self._trigger_match_mode.setEnabled(not regex)
        if regex:
            help_text = ('Regular expression: existing regex matching behavior is '
                         'preserved; anchors and captures apply.')
            placeholder = 'Advanced regular expression'
        elif self._trigger_match_mode.currentData() == 'contains':
            help_text = ('Contains: literal words or a phrase anywhere in the line, '
                         'ignoring case. Tokens and * are literal here; use Entire '
                         'log line for patterns.')
            placeholder = 'e.g. the tangrin'
        else:
            help_text = ('Entire log line: type { for tokens; * matches any text. '
                         'The pattern must match the whole message, ignoring case.')
            placeholder = 'Full log message, with optional tokens or *'
        if self._advanced_toggle.isChecked() and (
                regex or self._trigger_match_mode.currentData() == 'full'):
            help_text += ('\nTOKENS · {c} your character · {target}/{mob}/{spell}/'
                          '{damage} captures · {ts} D:H:M:S timer · '
                          '{COUNTER} activation count')
        self._token_legend.setText(help_text)
        self._trigger_text.setPlaceholderText(placeholder)
        self._trigger_text.setToolTip(help_text)
        self._trigger_text.setAccessibleDescription(help_text)

    def _monitor_changed(self, enabled):
        config.data['spells']['use_custom_triggers'] = bool(enabled)
        config.save()
        parser = getattr(QApplication.instance(), '_parsers_dict', {}).get('spells')
        toggle = getattr(parser, '_custom_timer_toggle', None)
        if toggle is not None:
            toggle.setChecked(bool(enabled))
        self._refresh_monitor_status()

    def _refresh_monitor_status(self):
        app = QApplication.instance()
        parser = getattr(app, '_parsers_dict', {}).get('spells')
        enabled = bool(config.data['spells'].get('use_custom_triggers', True))
        self._monitor_enabled.blockSignals(True)
        self._monitor_enabled.setChecked(enabled)
        self._monitor_enabled.setText(f"Monitoring {'On' if enabled else 'Off'}")
        self._monitor_enabled.blockSignals(False)
        profile = str(getattr(parser, '_active_character', '') or
                      config.data.get('sharing', {}).get('player_name', '')).strip()
        if profile in ('', 'ConfigureMe'):
            profile = 'not detected'
        log_status = str(getattr(app, '_log_status', '') or 'status unavailable')
        detail = ('Custom matches and alerts enabled' if enabled else
                  'Custom matches and alerts paused; timer deadlines retained')
        self._monitor_status.setText(f'{detail} · Profile: {profile} · Logs: {log_status}')

    def showEvent(self, event):
        super().showEvent(event)
        if hasattr(self, '_monitor_status_timer'):
            self._refresh_monitor_status()
            self._monitor_status_timer.start()

    def hideEvent(self, event):
        if hasattr(self, '_monitor_status_timer'):
            self._monitor_status_timer.stop()
        super().hideEvent(event)

    def _apply_library_filter(self, *_):
        query = self._library_search.text().strip().casefold()
        items = []
        iterator = QTreeWidgetItemIterator(self._triggers)
        while iterator.value():
            items.append(iterator.value())
            iterator += 1
        visible = set()
        for item in items:
            name = str(item.data(0, TRIGGER_ITEM_ID) or '')
            trigger = self._custom_triggers.get(name)
            fields = (name, trigger.text, trigger.category, trigger.source,
                      trigger.profile, trigger.comments) if trigger else (name,)
            ancestor = item.parent()
            group_match = False
            while ancestor is not None:
                group_match = group_match or query in str(
                    ancestor.data(0, TRIGGER_ITEM_ID) or '').casefold()
                ancestor = ancestor.parent()
            if not query or group_match or query in ' '.join(fields).casefold():
                visible.add(item)
                ancestor = item.parent()
                while ancestor is not None:
                    visible.add(ancestor)
                    ancestor = ancestor.parent()
        for item in items:
            item.setHidden(item not in visible)
        self._triggers.setDragDropMode(
            QAbstractItemView.DragDropMode.NoDragDrop if query else
            QAbstractItemView.DragDropMode.InternalMove)

    def _set_advanced_visible(self, visible):
        if not hasattr(self, '_advanced_core_fields'):
            return
        self._refresh_trigger_match_mode()
        for form, fields in (
                (self._trigger_form, self._advanced_core_fields),
                (self._basic_form, self._advanced_basic_fields),
                (self._timer_form, self._advanced_timer_fields)):
            for widget in fields:
                form.setRowVisible(widget, visible)
        for index in (2, 3):
            self._action_tabs.setTabVisible(index, visible)
        if not visible and self._action_tabs.currentIndex() > 1:
            self._action_tabs.setCurrentIndex(0)

    def _reveal_configured_advanced(self, trigger):
        configured = bool(
            trigger.regex or trigger.profile or trigger.zone or trigger.comments or
            trigger.text_color or trigger.clipboard_text or trigger.match_filter or
            trigger.match_cooldown_seconds != 0.75 or trigger.end_patterns or
            trigger.timer_type in ('stopwatch', 'repeating') or
            trigger.timer_visible_seconds or trigger.counter_reset_seconds or
            trigger.restart_behavior != 'restart' or trigger.restart_based_on_timer_name or
            trigger.timer_ending_seconds or trigger.timer_ending_alert or
            trigger.timer_ending_sound or trigger.timer_ending_tts or
            trigger.timer_ended_alert or trigger.timer_ended_sound or trigger.timer_ended_tts)
        if configured:
            self._advanced_toggle.setChecked(True)

    def _draft_trigger(self):
        existing = self._custom_triggers.get(self._current_trigger)
        trigger = CustomTrigger(*existing.to_list()) if existing else CustomTrigger()
        trigger.name = self._trigger_name.text().strip() or 'Draft trigger'
        trigger.text = self._trigger_text.text()
        trigger.time = self._trigger_time.text().strip()
        self._apply_extra_fields(trigger, update_groups=False)
        return trigger

    def _match_sample_line(self):
        """Evaluate a detached draft only; do not invoke parser delivery APIs."""
        self._sample_toggle.setChecked(True)
        self._sample_result.setVisible(True)
        original = self._sample_line.text().strip()
        if not original:
            self._sample_result.setPlainText('Paste one EQ log line before checking a match.')
            self._sample_line.setFocus()
            return False
        line = original.split('] ', 1)[1] if original.startswith('[') and '] ' in original else original
        trigger = self._draft_trigger()
        app = QApplication.instance()
        parser = getattr(app, '_parsers_dict', {}).get('spells')
        profile = str(getattr(parser, '_active_character', '') or
                      config.data.get('sharing', {}).get('player_name', ''))
        trigger.runtime_character = '' if profile == 'ConfigureMe' else profile
        trigger.counter = 1  # Detached preview counter; never mutate live runs.
        try:
            pattern = compile_trigger_pattern(trigger.text, character=trigger.runtime_character,
                                              raw_regex=trigger.regex,
                                              match_mode=trigger.match_mode)
            match = match_trigger_pattern(
                pattern, line, match_mode=trigger.match_mode,
                raw_regex=trigger.regex)
            early_match = next((candidate for entry in trigger.end_patterns
                                if (candidate := compile_trigger_pattern(
                                    entry['text'], character=trigger.runtime_character,
                                    raw_regex=entry.get('regex', False)).match(line))), None)
        except (re.error, ValueError) as error:
            self._sample_result.setPlainText(f'Invalid pattern · {error}\nNo actions were run.')
            return False
        if not match and not early_match:
            self._sample_result.setPlainText('No pattern match. No actions were run.')
            return False
        if not early_match and not trigger_match_allowed(trigger, match, line, profile):
            self._sample_result.setPlainText('Pattern matches, but its safety filter rejects this actor. No actions were run.')
            return False
        selected = early_match or match
        output = ['Early-ending pattern matched' if early_match else 'Match found · detached draft preview']
        if selected.groupdict():
            output.append('Captures: ' + ' · '.join(
                f'{key}={value}' for key, value in selected.groupdict().items()))
        if selected.groups():
            output.append('Numbered captures: ' + ' · '.join(
                f'${index}={value}' for index, value in enumerate(selected.groups(), 1)))
        if not early_match:
            for label, template in (
                    ('Timer name', trigger.timer_name or trigger.name),
                    ('Display', trigger.alert_text), ('Speech', trigger.tts_text),
                    ('Clipboard', trigger.clipboard_text),
                    ('Timer ending display', trigger.timer_ending_alert),
                    ('Timer ended display', trigger.timer_ended_alert)):
                if template:
                    output.append(f'{label}: {render_trigger_text(template, match, trigger)}')
            if trigger.timer_type in ('countdown', 'repeating'):
                duration = (dynamic_timer_seconds(match) if
                            (trigger.regex or trigger.match_mode != 'contains')
                            and '{ts}' in trigger.text.casefold()
                            else text_time_to_seconds(trigger.time))
                output.append(f'Timer preview: {duration:g} seconds · {trigger.timer_type}')
            if trigger.profile and trigger.profile.casefold() != profile.casefold():
                output.append('Live scope: different or undetected character profile.')
            if trigger.zone and trigger.zone.casefold() != str(getattr(parser, '_current_zone', '')).casefold():
                output.append('Live scope: different or undetected zone.')
            if not trigger.enabled or not self._monitor_enabled.isChecked() or not self._category_enabled.isChecked():
                output.append('Live scope: monitoring, this trigger or its group is Off.')
        output.append('No audio, timer, clipboard or overlay action was run; counter preview = 1.')
        message = '\n'.join(output)
        self._sample_result.setPlainText(message)
        self._sample_result.setAccessibleDescription(message)
        return True

    def _selected_pack_triggers(self):
        if self._share_scope.currentData() == 'all':
            return list(self._custom_triggers.values())
        item = self._selected_tree_item()
        if item is None:
            return []
        name = self._selected_trigger_name()
        if name and name in self._custom_triggers:
            return [self._custom_triggers[name]]
        group = self._selected_group_path()
        return [trigger for trigger in self._custom_triggers.values()
                if trigger.category == group or trigger.category.startswith(group + '/')]

    def _export_native_pack(self):
        prepared = self._prepare_share()
        if prepared is None:
            return
        selected, content, warnings = prepared
        if not self._confirm_share(selected, content, warnings):
            return
        path, _ = QFileDialog.getSaveFileName(
            self, 'Share Vantage Native Pack', 'Vantage-Triggers.json',
            'Vantage native trigger pack (*.json)')
        if not path:
            return
        if not path.casefold().endswith('.json'):
            path += '.json'
        try:
            Path(path).write_bytes(content)
        except (GinaImportError, OSError) as error:
            QMessageBox.warning(self, 'Share Failed', str(error))
            return
        QMessageBox.information(self, 'Native pack saved',
            f'{len(selected)} saved trigger(s) exported as native JSON. '
            'Imports are reviewed disabled copies, not GimaLink shares.')

    def _prepare_share(self, *, gina=False):
        selected = self._selected_pack_triggers()
        if not selected:
            QMessageBox.information(self, 'Share trigger pack',
                                    'Select a saved trigger or group first, or explicitly choose All saved triggers.')
            return None
        try:
            # Normalize a detached registry: preparing/cancelling a share must
            # not rewrite group metadata or commit an unsaved editor draft.
            groups = config.data['spells'].get('trigger_groups', {})
            serializer = serialize_gina_package if gina else serialize_vantage_package
            content, warnings = serializer(selected, groups)
        except (GinaImportError, OSError) as error:
            QMessageBox.warning(self, 'Share Failed', str(error))
            return None
        return selected, content, warnings

    def _confirm_share(self, selected, content, warnings, *, gina=False):
        scope = ('All saved triggers' if self._share_scope.currentData() == 'all'
                 else f'Saved selection · {self._selected_trigger_name() or self._selected_group_path()}')
        note = ('GINA .gtp compatibility subset. Review the losses below. Native JSON '
                'preserves Vantage-only settings; this is not complete GINA service parity.'
                if gina else 'Native Vantage definitions, selected group settings and available portable WAVs. '
                'Anyone with the file, code or link can import it. No upload or account is used; not GimaLink.')
        box = QMessageBox(self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setWindowTitle('Review sharing scope and compatibility')
        box.setIcon(QMessageBox.Icon.Warning if warnings else QMessageBox.Icon.Information)
        box.setText(f'{scope}\n{len(selected)} saved trigger(s) · {len(content):,} bytes\n\n{note}')
        if warnings:
            box.setInformativeText('Some settings or audio cannot be shared. Expand Details and review before continuing.')
            box.setDetailedText('\n'.join(f"{entry['trigger'] or 'Pack'} · {entry['message']}" for entry in warnings))
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        return box.exec() == QMessageBox.StandardButton.Yes

    def _export_gina_pack(self):
        prepared = self._prepare_share(gina=True)
        if prepared is None:
            return
        selected, content, warnings = prepared
        if not self._confirm_share(selected, content, warnings, gina=True):
            return
        path, _ = QFileDialog.getSaveFileName(self, 'Save GINA Compatibility Pack',
                                            'Vantage-Triggers.gtp', 'GINA trigger pack (*.gtp)')
        if not path:
            return
        if not path.casefold().endswith('.gtp'):
            path += '.gtp'
        try:
            Path(path).write_bytes(content)
        except OSError as error:
            QMessageBox.warning(self, 'Share Failed', str(error))
            return
        QMessageBox.information(self, 'GINA compatibility pack saved',
                                'Review this .gtp in GINA before enabling it. A native JSON pack preserves Vantage-only settings.')

    def _copy_share(self, as_link=False):
        from vantage.helpers.trigger_sharing import create_trigger_share_code, trigger_share_url
        prepared = self._prepare_share()
        if prepared is None:
            return
        selected, content, warnings = prepared
        try:
            code = create_trigger_share_code(content)
        except ValueError as error:
            QMessageBox.warning(self, 'Use a pack file',
                                f'{error}\nSave a native JSON or GINA .gtp file for larger packs or WAVs. No audio was removed to shrink this share.')
            return
        if not self._confirm_share(selected, content, warnings):
            return
        share = trigger_share_url(code) if as_link else code
        if len(share) > 240:
            destination_note = ('It may also exceed a Discord message; use a pack file.'
                                if len(share) > 1800 else
                                'Discord or a pack file is more suitable for this length.')
            choice = QMessageBox.question(self, 'Long share',
                f'This self-contained share is {len(share):,} characters and may not fit an EverQuest /tell. '
                f'{destination_note} No text or audio is truncated. Copy the complete share anyway?',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel)
            if choice != QMessageBox.StandardButton.Yes:
                return
        QApplication.clipboard().setText(share)
        QMessageBox.information(self, 'Vantage share copied',
                                'The complete share is on the clipboard. Anyone with it can import reviewed disabled copies; nothing was uploaded.')

    def _paste_share(self):
        from vantage.helpers.trigger_sharing import decode_trigger_share_code
        text, accepted = QInputDialog.getMultiLineText(self, 'Paste Vantage share',
            'Paste a VT1 code or Vantage share link. No network request is made; review disabled copies before importing.')
        if not accepted or not text.strip():
            return
        try:
            batch = import_vantage_package_bytes(decode_trigger_share_code(text))
        except ValueError as error:
            QMessageBox.warning(self, 'Share Import Failed', str(error))
            return
        self._review_import_batch(batch)

    @staticmethod
    def _trigger_delivery_changed(delivery, sound_panel, speech_panel):
        mode = str(delivery.currentData() or 'off')
        sound_active = mode == 'sound'
        speech_active = mode == 'tts'
        sound_panel.setEnabled(sound_active)
        sound_panel.setVisible(sound_active)
        speech_panel.setEnabled(speech_active)
        speech_panel.setVisible(speech_active)
        for panel, visible in (
                (sound_panel, sound_active),
                (speech_panel, speech_active)):
            label = getattr(panel, '_delivery_label', None)
            if label is not None:
                label.setVisible(visible)
        description = {
            'sound': 'Sound or WAV is active; text to speech is inactive.',
            'tts': 'Text to speech is active; sound or WAV is inactive.',
            'off': 'Audio delivery is off for this trigger phase.',
        }.get(mode, 'Audio delivery is off for this trigger phase.')
        delivery.setAccessibleDescription(description)

    def _refresh_trigger_delivery_panels(self):
        for delivery, sound_panel, speech_panel in \
                self._trigger_delivery_panels:
            self._trigger_delivery_changed(
                delivery, sound_panel, speech_panel)

    def _sync_trigger_enabled_text(self, enabled):
        state = 'On' if enabled else 'Off'
        self._trigger_enabled.setText(f'Trigger {state}')
        self._trigger_enabled.setAccessibleName(
            f'Individual trigger {state}')
        self._trigger_enabled.setAccessibleDescription(
            f'This trigger is {state}. Press Space to switch only this '
            'trigger. Saved Sound, text-to-speech, timer, and overlay '
            'settings are preserved.')

    def _announce_trigger_test(self, message):
        text = str(message or 'Test status · unavailable')
        self._trigger_test_status.setText(text)
        self._trigger_test_status.setAccessibleName(text)
        self._trigger_test_status.setAccessibleDescription(
            f'Latest trigger notification test result: {text}')
        try:
            QAccessible.updateAccessibility(
                QAccessibleAnnouncementEvent(
                    self._trigger_test_status, text))
        except (AttributeError, RuntimeError, TypeError):
            pass
        return text

    def _test_trigger_action(self):
        """Exercise the selected trigger's complete user-facing route.

        The former per-control Test buttons proved only that an audio primitive
        could be called. They did not emit the Quick Bar message players rely
        on, did not explain Master Mute/zero volume, and could be suppressed
        merely because the Spells window was hidden. This explicit action is a
        user request, so it bypasses window-visibility gating while continuing
        to honor Master Mute and Master Volume.
        """
        name = self._trigger_name.text().strip() or 'Selected trigger'
        semantic = (
            self._trigger_alert.text().strip() or
            self._trigger_tts.text().strip() or f'{name} matched')
        # Token values require a real log match. Keep the test useful and
        # honest instead of pretending to resolve a mob/spell capture.
        semantic = re.sub(r'\{[^{}]+\}', 'sample', semantic)
        app = QApplication.instance()
        queue_notice = getattr(app, '_queue_quickbar_notice', None)
        if callable(queue_notice):
            try:
                queue_notice(f'Test · {semantic}', channel='spells')
            except TypeError:  # Compatible with lightweight host adapters.
                queue_notice(f'Test · {semantic}')

        overlay_id = str(self._trigger_overlay.currentData() or 'none')
        show_overlay = getattr(app, 'show_overlay_notification', None)
        if overlay_id != 'none' and callable(show_overlay):
            show_overlay(
                f'Test · {name}', semantic, msecs=3500,
                overlay_id=overlay_id, register=False)

        mode = ('off' if self._trigger_audio_muted.isChecked() else
                str(self._trigger_delivery.currentData() or 'off'))
        speech = re.sub(r'\{[^{}]+\}', 'sample',
                        self._trigger_tts.text().strip() or semantic)
        check = audio_preflight(
            mode, sound=str(self._trigger_sound.currentData() or ''),
            text=speech, volume=(config.data['spells']['fade_sound_volume']
                                if mode == 'sound' else
                                self._trigger_tts_volume.value()),
            channel='spells', allow_hidden=True)
        if mode != 'off' and not check.ready:
            outcome = check.reason
        elif mode == 'sound':
            sound = str(self._trigger_sound.currentData() or '')
            played = bool(sound and play_alert(
                sound, config.data['spells']['fade_sound_volume'], 1,
                source=f'Test · {name}', channel='spells',
                allow_hidden=True, visual_registered=True))
            outcome = ('Sound queued' if played else
                       'Windows audio backend unavailable')
        elif mode == 'tts':
            played = bool(speak_text(
                speech, self._trigger_tts_volume.value(),
                self._trigger_interrupt_speech.isChecked(),
                source=f'Test · {name} · speech', channel='spells',
                allow_hidden=True,
                voice_name=str(self._trigger_tts_voice.currentData() or ''),
                pitch=self._trigger_tts_pitch.value(),
                visual_registered=True))
            outcome = ('Text to speech queued' if played else
                       'Windows voice unavailable')
        else:
            outcome = ('this trigger is muted; visual notification sent'
                       if self._trigger_audio_muted.isChecked() else
                       'audio Off; visual notification sent')
        return self._announce_trigger_test(f'Test status · {outcome}')

    @staticmethod
    def _set_voice_combo(combo, voice_name):
        wanted = str(voice_name or '')
        index = combo.findData(wanted)
        missing_voice = wanted if wanted and index < 0 else ''
        if missing_voice:
            combo.addItem(
                unavailable_voice_label(missing_voice), missing_voice)
            index = combo.count() - 1
        combo.setCurrentIndex(index if index >= 0 else 0)
        combo.setAccessibleDescription(
            vantage_command_voice_description(missing_voice))

    def _test_trigger_speech(
            self, editor, interrupt, voice, volume, pitch, source, label,
            status):
        message = editor.text().strip()
        check = audio_preflight(
            'voice', text=message, volume=volume.value(),
            channel='spells', allow_hidden=True)
        if self._trigger_audio_muted.isChecked():
            result = f'{label} speech test: this trigger is muted'
        elif not message:
            result = f'{label} speech test: enter a message first'
        elif not check.ready:
            result = f'{label} speech test: {check.reason}'
        else:
            played = speak_text(
                message, volume.value(), interrupt.isChecked(),
                source=source, channel='spells', allow_hidden=True,
                voice_name=str(voice.currentData() or ''),
                pitch=pitch.value())
            result = (
                f'{label} speech test: voice queued' if played else
                f'{label} speech test: Windows voice unavailable')
        status.setText(result)
        status.setAccessibleName(result)
        status.setAccessibleDescription(
            f'Latest speech test result: {result}')
        status.setVisible(True)
        try:
            QAccessible.updateAccessibility(
                QAccessibleAnnouncementEvent(status, result))
        except (AttributeError, RuntimeError, TypeError):
            pass
        return result

    def _test_trigger_sound(self, combo, source):
        if self._trigger_audio_muted.isChecked():
            return self._announce_trigger_test(
                'Test status · this trigger is muted')
        selected = str(combo.currentData() or '')
        check = audio_preflight(
            'sound' if selected else 'off', sound=selected,
            volume=config.data['spells']['fade_sound_volume'],
            channel='spells', allow_hidden=True)
        if not check.ready:
            return self._announce_trigger_test(f'Sound test: {check.reason}')
        played = play_alert(
            selected, config.data['spells']['fade_sound_volume'],
            1, source=source, channel='spells', allow_hidden=True)
        return self._announce_trigger_test(
            'Sound test queued' if played else
            'Sound test: Windows audio backend unavailable')

    def _timer_type_changed(self, *_):
        timer_type = self._trigger_timer_type.currentData()
        counts_down = timer_type in ('countdown', 'repeating')
        has_timer = timer_type != 'none'
        self._trigger_time.setEnabled(counts_down)
        self._trigger_timer_name.setEnabled(has_timer)
        self._trigger_restart_name.setEnabled(has_timer)
        self._trigger_visible_seconds.setEnabled(counts_down)
        self._trigger_restart.setEnabled(has_timer)
        self._trigger_enders.setEnabled(has_timer)
        self._trigger_counter_reset.setEnabled(has_timer)
        if hasattr(self, '_action_tabs'):
            self._action_tabs.setTabEnabled(2, counts_down)
            self._action_tabs.setTabEnabled(3, counts_down)

    def _add_end_pattern(self, text='', regex=False):
        row = self._trigger_enders.rowCount()
        self._trigger_enders.insertRow(row)
        pattern = TokenLineEdit()
        pattern.setText(str(text or ''))
        pattern.setPlaceholderText('Log text that ends this timer')
        pattern.setToolTip(
            'This timer ends immediately when the linked log line matches')
        regex_toggle = QCheckBox()
        regex_toggle.setChecked(bool(regex))
        regex_toggle.setAccessibleName(
            f'Use regular expression for early ender {row + 1}')
        regex_toggle.setToolTip(
            'Use regex only for this early-ending pattern')
        self._trigger_enders.setCellWidget(row, 0, pattern)
        self._trigger_enders.setCellWidget(row, 1, regex_toggle)
        self._trigger_enders.setCurrentCell(row, 0)

    def _remove_end_pattern(self):
        row = self._trigger_enders.currentRow()
        if row >= 0:
            self._trigger_enders.removeRow(row)

    def _load_end_patterns(self, trigger):
        self._trigger_enders.setRowCount(0)
        patterns = trigger.end_patterns or ([{
            'text': trigger.end_text, 'regex': trigger.regex}]
            if trigger.end_text else [])
        for pattern in patterns:
            self._add_end_pattern(
                pattern.get('text', ''), pattern.get('regex', False))

    def _end_patterns(self):
        patterns = []
        for row in range(self._trigger_enders.rowCount()):
            editor = self._trigger_enders.cellWidget(row, 0)
            regex_toggle = self._trigger_enders.cellWidget(row, 1)
            text = editor.text().strip() if editor else ''
            if text:
                patterns.append({
                    'text': text,
                    'regex': bool(regex_toggle and regex_toggle.isChecked())})
        return patterns

    def _load_from_config(self, selected_name=None, selected_group=None):
        selected_name = selected_name or self._current_trigger
        self._tree_loading = True
        self._triggers.clear()
        self._custom_triggers.clear()
        spells = config.data['spells']
        groups = normalize_trigger_groups(spells)
        for item in spells['custom_timers']:
            ct = CustomTrigger(*item)
            self._custom_triggers[ct.name] = ct

        self._trigger_category.blockSignals(True)
        self._trigger_category.clear()
        self._trigger_category.addItems(sorted(groups))
        self._trigger_category.blockSignals(False)

        group_items = {}
        ordered_groups = sorted(
            groups.items(),
            key=lambda pair: (
                pair[0].count('/'), pair[1].get('order', 0),
                pair[0].casefold()))
        for path, definition in ordered_groups:
            parent_path = path.rsplit('/', 1)[0] if '/' in path else ''
            enabled = bool(definition.get('enabled', True))
            item = QTreeWidgetItem((
                path.rsplit('/', 1)[-1], 'On' if enabled else 'Off', 'All'))
            item.setData(0, TRIGGER_ITEM_KIND, 'group')
            item.setData(0, TRIGGER_ITEM_ID, path)
            item.setFlags(
                item.flags() | Qt.ItemFlag.ItemIsUserCheckable |
                Qt.ItemFlag.ItemIsDragEnabled | Qt.ItemFlag.ItemIsDropEnabled |
                Qt.ItemFlag.ItemIsEditable)
            item.setCheckState(
                0, Qt.CheckState.Checked if enabled
                else Qt.CheckState.Unchecked)
            item.setToolTip(
                0, f'{path} · drag to nest or reorder · rename inline')
            item.setToolTip(
                1, f"Group is {'On' if enabled else 'Off'}; press Space to toggle")
            item.setToolTip(
                2, 'The checkbox is the global state; character overrides are edited below')
            parent = group_items.get(parent_path)
            if parent:
                parent.addChild(item)
            else:
                self._triggers.addTopLevelItem(item)
            group_items[path] = item

        order = spells.get('trigger_order', [])
        if not isinstance(order, list):
            order = []
        order_index = {str(name): index for index, name in enumerate(order)}
        triggers = sorted(
            self._custom_triggers.values(),
            key=lambda trigger: (
                order_index.get(trigger.name, len(order_index)),
                trigger.name.casefold()))
        selected_item = None
        first_trigger = None
        for trigger in triggers:
            parent = group_items.get(normalize_group_path(trigger.category))
            if parent is None:
                parent = group_items.get('Default')
            item = QTreeWidgetItem((
                trigger.name, 'On' if trigger.enabled else 'Off',
                trigger.profile or 'All'))
            item.setData(0, TRIGGER_ITEM_KIND, 'trigger')
            item.setData(0, TRIGGER_ITEM_ID, trigger.name)
            item.setFlags(
                (item.flags() | Qt.ItemFlag.ItemIsUserCheckable |
                 Qt.ItemFlag.ItemIsDragEnabled) &
                ~Qt.ItemFlag.ItemIsDropEnabled &
                ~Qt.ItemFlag.ItemIsEditable)
            item.setCheckState(
                0, Qt.CheckState.Checked if trigger.enabled
                else Qt.CheckState.Unchecked)
            item.setToolTip(
                0, f'{trigger.name} · drag to move or reorder · press Space to toggle')
            item.setToolTip(
                1, f"Trigger is {'On' if trigger.enabled else 'Off'}")
            item.setToolTip(
                2, trigger.profile or 'Runs for every character')
            if parent:
                parent.addChild(item)
            else:
                self._triggers.addTopLevelItem(item)
            first_trigger = first_trigger or item
            if trigger.name == selected_name:
                selected_item = item

        self._triggers.expandAll()
        if selected_group and selected_group in group_items:
            selected_item = group_items[selected_group]
        self._tree_loading = False
        if selected_item or first_trigger:
            self._triggers.setCurrentItem(selected_item or first_trigger)
            self._activated()
        else:
            self._current_trigger = None
            self._clear()
            self._save_trigger_button.setEnabled(False)
        self._apply_library_filter()

    def _save_to_config(self):
        spells = config.data['spells']
        order = [
            name for name in self._tree_trigger_order()
            if name in self._custom_triggers]
        order.extend(
            name for name in self._custom_triggers if name not in order)
        order_index = {name: index for index, name in enumerate(order)}
        spells['trigger_order'] = order
        spells['custom_timers'] = [
            trigger.to_list() for trigger in sorted(
                self._custom_triggers.values(), key=lambda trigger: (
                    order_index.get(trigger.name, len(order_index)),
                    trigger.name.casefold()))
            if trigger.name]
        groups = normalize_trigger_groups(spells)
        spells['trigger_categories'] = {
            path: definition.get('enabled', True)
            for path, definition in groups.items()
        }
        config.save()
        QApplication.instance()._signals['settings'].spell_triggers_updated.emit()

    def _tree_trigger_order(self):
        order = []
        iterator = QTreeWidgetItemIterator(self._triggers)
        while iterator.value():
            item = iterator.value()
            if item.data(0, TRIGGER_ITEM_KIND) == 'trigger':
                order.append(str(item.data(0, TRIGGER_ITEM_ID)))
            iterator += 1
        return order or list(self._custom_triggers)

    def _selected_tree_item(self):
        return self._triggers.currentItem()

    def _selected_trigger_name(self):
        item = self._selected_tree_item()
        if item and item.data(0, TRIGGER_ITEM_KIND) == 'trigger':
            return str(item.data(0, TRIGGER_ITEM_ID) or '')
        return ''

    def _selected_group_path(self):
        item = self._selected_tree_item()
        if not item:
            return 'Default'
        if item.data(0, TRIGGER_ITEM_KIND) == 'trigger':
            item = item.parent()
        if item and item.data(0, TRIGGER_ITEM_KIND) == 'group':
            return normalize_group_path(item.data(0, TRIGGER_ITEM_ID))
        return 'Default'

    def _tree_item_changed(self, *_):
        if not self._tree_loading:
            # QTreeWidget is still inside its native itemChanged dispatch.
            # Clearing/rebuilding it here deletes the emitting item while Qt
            # still owns the signal stack and can fault in Qt6Widgets. The
            # visible tree already contains the edit, so persist it in place.
            self._persist_tree_structure(reload_tree=False)

    def _persist_tree_structure(self, reload_tree=True):
        """Commit drag/drop, rename and enable changes into runtime config."""
        if self._tree_loading:
            return
        selected_name = self._selected_trigger_name()
        selected_group = (
            self._selected_group_path() if not selected_name else None)
        old_groups = normalize_trigger_groups(config.data['spells'])
        new_groups = {}
        trigger_order = []
        group_order = 0

        self._tree_loading = True

        def visit(item, parent_path=''):
            nonlocal group_order
            kind = item.data(0, TRIGGER_ITEM_KIND)
            if kind == 'group':
                leaf = normalize_group_path(item.text(0))
                path = normalize_group_path(
                    f'{parent_path}/{leaf}' if parent_path else leaf)
                old_path = normalize_group_path(
                    item.data(0, TRIGGER_ITEM_ID))
                definition = dict(old_groups.get(old_path, {
                    'enabled': True, 'profiles': {}}))
                definition['enabled'] = (
                    item.checkState(0) == Qt.CheckState.Checked)
                definition['profiles'] = dict(
                    definition.get('profiles', {}))
                definition['order'] = group_order
                group_order += 1
                new_groups[path] = definition
                item.setData(0, TRIGGER_ITEM_ID, path)
                item.setText(1, 'On' if definition['enabled'] else 'Off')
                item.setToolTip(
                    1, f"Group is {item.text(1)}; press Space to toggle")
                for index in range(item.childCount()):
                    visit(item.child(index), path)
                return
            if kind == 'trigger':
                name = str(item.data(0, TRIGGER_ITEM_ID) or '')
                trigger = self._custom_triggers.get(name)
                if trigger:
                    trigger.category = parent_path or 'Default'
                    trigger.enabled = (
                        item.checkState(0) == Qt.CheckState.Checked)
                    item.setText(1, 'On' if trigger.enabled else 'Off')
                    item.setToolTip(
                        1, f"Trigger is {item.text(1)}")
                    trigger_order.append(name)

        for index in range(self._triggers.topLevelItemCount()):
            visit(self._triggers.topLevelItem(index))
        self._tree_loading = False

        if not new_groups:
            new_groups = {
                'Default': {'enabled': True, 'profiles': {}, 'order': 0}}
        spells = config.data['spells']
        spells['trigger_groups'] = new_groups
        spells['trigger_categories'] = {
            path: definition['enabled']
            for path, definition in new_groups.items()}
        spells['trigger_order'] = trigger_order
        self._save_to_config()
        if reload_tree:
            self._load_from_config(selected_name, selected_group)
        else:
            # Refresh the editor fields without deleting any live tree item.
            self._activated()

    def _add_group(self):
        parent = self._selected_group_path()
        name, accepted = QInputDialog.getText(
            self, 'New Trigger Group',
            'Group name (use / for nested groups):')
        if not accepted or not name.strip():
            return
        path = normalize_group_path(
            f'{parent}/{name}' if parent and parent != 'Default'
            else name)
        groups = normalize_trigger_groups(config.data['spells'])
        if path in groups:
            self._load_from_config(selected_group=path)
            return
        for ancestor in group_ancestors(path):
            groups.setdefault(ancestor, {
                'enabled': True, 'profiles': {}, 'order': len(groups)})
        config.data['spells']['trigger_groups'] = groups
        self._save_to_config()
        self._load_from_config(selected_group=path)

    def _clone_trigger(self):
        name = self._selected_trigger_name()
        source = self._custom_triggers.get(name)
        if not source:
            return
        base = f'{source.name} · Copy'
        clone_name = base
        suffix = 2
        while clone_name in self._custom_triggers:
            clone_name = f'{base} {suffix}'
            suffix += 1
        clone = CustomTrigger(*source.to_list())
        clone.name = clone_name
        clone.enabled = False
        clone.comments = (
            f'{clone.comments} · Cloned from {source.name}'.strip(' ·'))
        self._custom_triggers[clone_name] = clone
        self._save_to_config()
        self._load_from_config(selected_name=clone_name)

    def _set_combo_data(self, combo, value):
        index = combo.findData(value)
        combo.setCurrentIndex(max(0, index))

    def _refresh_overlay_routes(self):
        selected = self._trigger_overlay.currentData() \
            if self._trigger_overlay.count() else None
        self._trigger_overlay.clear()
        for overlay_id, settings in config.data.get(
                'general', {}).get('notification_overlays', {}).items():
            kind = 'Timer' if settings.get('type') == 'timer' else 'Text'
            state = '' if settings.get('enabled', True) else ' · disabled'
            self._trigger_overlay.addItem(
                f"{settings.get('label', overlay_id)} · {kind}{state}",
                overlay_id)
        self._trigger_overlay.addItem('No visual overlay', 'none')
        if selected is not None:
            self._set_combo_data(self._trigger_overlay, selected)

    def _display_trigger(self, trigger):
        self._trigger_name.setText(trigger.name)
        self._trigger_text.setText(trigger.text)
        self._trigger_time.setText(trigger.time)
        self._trigger_enabled.setChecked(trigger.enabled)
        self._trigger_audio_muted.setChecked(trigger.audio_muted)
        self._trigger_regex.setChecked(trigger.regex)
        self._set_combo_data(self._trigger_match_mode, trigger.match_mode)
        self._refresh_trigger_match_mode()
        self._trigger_match_cooldown.setValue(
            trigger.match_cooldown_seconds)
        self._trigger_source.setText(trigger.source)
        self._trigger_category.setCurrentText(trigger.category)
        self._category_enabled.setChecked(
            config.data['spells']['trigger_categories'].get(
                trigger.category, True))
        self._trigger_profile.setText(trigger.profile)
        self._trigger_zone.setText(trigger.zone)
        self._trigger_comments.setText(trigger.comments)
        self._trigger_alert.setText(trigger.alert_text)
        self._trigger_color.set_value(trigger.text_color)
        self._set_combo_data(self._trigger_overlay, trigger.overlay_id)
        self._set_combo_data(
            self._trigger_restart, trigger.restart_behavior)
        self._trigger_timer_name.setText(trigger.timer_name)
        self._trigger_restart_name.setChecked(
            trigger.restart_based_on_timer_name)
        self._trigger_end_text.setText(trigger.end_text)
        self._load_end_patterns(trigger)
        set_sound_combo_value(self._trigger_sound, trigger.sound_path)
        self._set_combo_data(self._trigger_timer_type, trigger.timer_type)
        self._trigger_visible_seconds.setValue(trigger.timer_visible_seconds)
        self._trigger_counter_reset.setValue(trigger.counter_reset_seconds)
        self._trigger_clipboard.setText(trigger.clipboard_text)
        self._trigger_tts.setText(trigger.tts_text)
        self._trigger_interrupt_speech.setChecked(trigger.interrupt_speech)
        self._set_combo_data(
            self._trigger_delivery, trigger.configured_audio_delivery('basic'))
        self._set_voice_combo(self._trigger_tts_voice, trigger.tts_voice)
        self._trigger_tts_volume.setValue(trigger.tts_volume)
        self._trigger_tts_pitch.setValue(trigger.tts_pitch)
        self._trigger_ending_seconds.setValue(trigger.timer_ending_seconds)
        self._trigger_ending_alert.setText(trigger.timer_ending_alert)
        set_sound_combo_value(
            self._trigger_ending_sound, trigger.timer_ending_sound)
        self._trigger_ending_tts.setText(trigger.timer_ending_tts)
        self._trigger_ending_interrupt.setChecked(
            trigger.timer_ending_interrupt)
        self._set_combo_data(
            self._trigger_ending_delivery,
            trigger.configured_audio_delivery('ending'))
        self._set_voice_combo(
            self._trigger_ending_voice, trigger.timer_ending_voice)
        self._trigger_ending_volume.setValue(trigger.timer_ending_volume)
        self._trigger_ending_pitch.setValue(trigger.timer_ending_pitch)
        self._trigger_ended_alert.setText(trigger.timer_ended_alert)
        set_sound_combo_value(
            self._trigger_ended_sound, trigger.timer_ended_sound)
        self._trigger_ended_tts.setText(trigger.timer_ended_tts)
        self._trigger_ended_interrupt.setChecked(
            trigger.timer_ended_interrupt)
        self._set_combo_data(
            self._trigger_ended_delivery, trigger.configured_audio_delivery('ended'))
        self._set_voice_combo(
            self._trigger_ended_voice, trigger.timer_ended_voice)
        self._trigger_ended_volume.setValue(trigger.timer_ended_volume)
        self._trigger_ended_pitch.setValue(trigger.timer_ended_pitch)
        self._refresh_trigger_delivery_panels()
        self._reveal_configured_advanced(trigger)

    def _add_trigger(self):
        category = self._selected_group_path()
        self._current_trigger = ''
        self._clear()
        self._test_trigger_button.setEnabled(True)
        self._trigger_category.setCurrentText(category)
        self._save_trigger_button.setEnabled(True)
        self._trigger_name.setPlaceholderText('<new>')
        self._trigger_name.selectAll()
        self._trigger_name.setFocus()
        self._trigger_text.setPlaceholderText('e.g. the tangrin')
        self._trigger_time.setPlaceholderText('hh:mm:ss')

    def _remove_trigger(self):
        name = self._selected_trigger_name()
        if name:
            self._custom_triggers.pop(name, None)
            self._save_to_config()
            self._load_from_config()
            return
        path = self._selected_group_path()
        if path == 'Default':
            QMessageBox.information(
                self, 'Default Group',
                'The Default group is always available and cannot be deleted.')
            return
        parent = path.rsplit('/', 1)[0] if '/' in path else 'Default'
        for trigger in self._custom_triggers.values():
            if (trigger.category == path or
                    trigger.category.startswith(path + '/')):
                trigger.category = parent
        groups = normalize_trigger_groups(config.data['spells'])
        config.data['spells']['trigger_groups'] = {
            group: definition for group, definition in groups.items()
            if group != path and not group.startswith(path + '/')}
        self._save_to_config()
        self._load_from_config(selected_group=parent)

    def _save_trigger(self):
        if self._current_trigger is None:
            category = self._selected_group_path()
            profile = self._category_scope_profile()
            set_group_enabled(
                config.data['spells'], category,
                self._category_enabled.isChecked(), profile)
            set_group_style(
                config.data['spells'], category,
                {'font_color': self._category_color.value()}, profile)
            self._save_to_config()
            self._load_from_config(selected_group=category)
            return
        if self._trigger_name.text():
            # validate text and time
            timer_type = self._trigger_timer_type.currentData()
            time_value = self._trigger_time.text().strip()
            valid_time = bool(re.fullmatch(
                r'\d{1,5}:[0-5]\d:[0-5]\d', time_value))
            if timer_type in ('none', 'stopwatch') and not time_value:
                valid_time = True
            if timer_type in ('countdown', 'repeating'):
                dynamic_time = (
                    (self._trigger_regex.isChecked() or
                     self._trigger_match_mode.currentData() != 'contains') and
                    '{ts}' in self._trigger_text.text().casefold())
                valid_time = dynamic_time or (
                    valid_time and text_time_to_seconds(time_value) > 0)
            if self._trigger_text.text().strip() and valid_time:
                if self._trigger_name.text() in self._custom_triggers and \
                        not self._trigger_name.text() == self._current_trigger:
                    m = QMessageBox()
                    m.setText("A custom trigger with this name already exists.")
                    m.exec()
                    return
                elif not self._trigger_name.text() == self._current_trigger and \
                        self._current_trigger not in ('', None):
                    # update name and info
                    ct = self._custom_triggers.pop(self._current_trigger)
                    ct.name = self._trigger_name.text()
                    ct.text = self._trigger_text.text()
                    ct.time = self._trigger_time.text()
                    self._apply_extra_fields(ct)
                    self._custom_triggers[ct.name] = ct
                elif self._current_trigger == '':
                    # new trigger
                    ct = CustomTrigger(
                        self._trigger_name.text(),
                        self._trigger_text.text(),
                        self._trigger_time.text(),
                        self._trigger_zone.text().strip(),
                        str(self._trigger_sound.currentData() or ''),
                        self._trigger_alert.text().strip(),
                        self._trigger_enabled.isChecked(),
                        self._trigger_regex.isChecked(),
                        'Vantage',
                        self._trigger_category.currentText().strip() or 'Default',
                        str(self._trigger_overlay.currentData()),
                        str(self._trigger_restart.currentData()),
                        self._trigger_end_text.text().strip(),
                        self._trigger_profile.text().strip(),
                    )
                    self._apply_extra_fields(ct)
                    self._custom_triggers[ct.name] = ct
                else:
                    # update
                    ct = self._custom_triggers[self._current_trigger]
                    ct.text = self._trigger_text.text()
                    ct.time = self._trigger_time.text()
                    self._apply_extra_fields(ct)
                    self._custom_triggers[self._current_trigger] = ct

                # save and reload
                saved_name = ct.name
                self._save_to_config()
                self._load_from_config(selected_name=saved_name)

            else:
                m = QMessageBox()
                m.setText(
                    "Log text is required. Countdown and repeating timers "
                    "also need a duration greater than 00:00:00 or a {ts} "
                    "dynamic duration token in the search text.")
                m.exec()

    def _activated(self, *_):
        if self._tree_loading:
            return
        name = self._selected_trigger_name()
        if name and name in self._custom_triggers:
            self._current_trigger = name
            self._display_trigger(self._custom_triggers[name])
            self._save_trigger_button.setEnabled(True)
            self._test_trigger_button.setEnabled(True)
            return
        self._current_trigger = None
        path = self._selected_group_path()
        self._clear()
        self._test_trigger_button.setEnabled(False)
        self._trigger_category.setCurrentText(path)
        self._category_changed()
        self._save_trigger_button.setEnabled(True)

    def _clear(self):
        self._trigger_name.clear()
        self._trigger_text.clear()
        self._trigger_time.clear()
        self._trigger_enabled.setChecked(True)
        self._trigger_audio_muted.setChecked(False)
        self._trigger_regex.setChecked(False)
        self._set_combo_data(self._trigger_match_mode, 'contains')
        self._refresh_trigger_match_mode()
        self._trigger_match_cooldown.setValue(0.75)
        self._trigger_source.setText('Vantage')
        self._trigger_category.setCurrentText('Default')
        self._category_enabled.setChecked(True)
        self._category_color.set_value('')
        self._trigger_profile.clear()
        self._trigger_zone.clear()
        self._trigger_comments.clear()
        self._trigger_alert.clear()
        self._trigger_color.set_value('')
        preferred = next((
            overlay_id for overlay_id, settings in
            config.data.get('general', {}).get(
                'notification_overlays', {}).items()
            if settings.get('type', 'text') == 'text'
            and settings.get('enabled', True)), 'none')
        self._set_combo_data(self._trigger_overlay, preferred)
        self._set_combo_data(self._trigger_restart, 'restart')
        self._trigger_timer_name.clear()
        self._trigger_restart_name.setChecked(False)
        self._trigger_end_text.clear()
        self._trigger_enders.setRowCount(0)
        set_sound_combo_value(self._trigger_sound, DEFAULT_SOUND)
        self._set_combo_data(self._trigger_timer_type, 'none')
        self._trigger_visible_seconds.setValue(0)
        self._trigger_counter_reset.setValue(0)
        self._trigger_clipboard.clear()
        self._trigger_tts.clear()
        self._trigger_interrupt_speech.setChecked(False)
        self._set_combo_data(self._trigger_delivery, 'sound')
        self._set_voice_combo(self._trigger_tts_voice, '')
        self._trigger_tts_volume.setValue(100)
        self._trigger_tts_pitch.setValue(0)
        self._trigger_ending_seconds.setValue(0)
        self._trigger_ending_alert.clear()
        set_sound_combo_value(self._trigger_ending_sound, '')
        self._trigger_ending_tts.clear()
        self._trigger_ending_interrupt.setChecked(False)
        self._set_combo_data(self._trigger_ending_delivery, 'off')
        self._set_voice_combo(self._trigger_ending_voice, '')
        self._trigger_ending_volume.setValue(100)
        self._trigger_ending_pitch.setValue(0)
        self._trigger_ended_alert.clear()
        set_sound_combo_value(self._trigger_ended_sound, '')
        self._trigger_ended_tts.clear()
        self._trigger_ended_interrupt.setChecked(False)
        self._set_combo_data(self._trigger_ended_delivery, 'off')
        self._set_voice_combo(self._trigger_ended_voice, '')
        self._trigger_ended_volume.setValue(100)
        self._trigger_ended_pitch.setValue(0)
        self._refresh_trigger_delivery_panels()

    def _apply_extra_fields(self, trigger, *, update_groups=True):
        trigger.enabled = self._trigger_enabled.isChecked()
        trigger.regex = self._trigger_regex.isChecked()
        trigger.match_mode = str(self._trigger_match_mode.currentData() or 'full')
        trigger.match_cooldown_seconds = (
            self._trigger_match_cooldown.value())
        trigger.zone = self._trigger_zone.text().strip()
        trigger.alert_text = self._trigger_alert.text().strip()
        trigger.text_color = self._trigger_color.value()
        trigger.sound_path = str(self._trigger_sound.currentData() or '')
        trigger.audio_muted = self._trigger_audio_muted.isChecked()
        trigger.category = (
            self._trigger_category.currentText().strip() or 'Default')
        trigger.profile = self._trigger_profile.text().strip()
        trigger.overlay_id = str(self._trigger_overlay.currentData())
        trigger.restart_behavior = str(self._trigger_restart.currentData())
        trigger.timer_name = self._trigger_timer_name.text().strip()
        trigger.restart_based_on_timer_name = (
            self._trigger_restart_name.isChecked())
        trigger.end_patterns = self._end_patterns()
        trigger.end_text = (
            trigger.end_patterns[0]['text'] if trigger.end_patterns else '')
        trigger.comments = self._trigger_comments.text().strip()
        trigger.timer_type = str(self._trigger_timer_type.currentData())
        trigger.timer_visible_seconds = self._trigger_visible_seconds.value()
        trigger.counter_reset_seconds = self._trigger_counter_reset.value()
        trigger.clipboard_text = self._trigger_clipboard.text().strip()
        trigger.tts_text = self._trigger_tts.text().strip()
        trigger.interrupt_speech = self._trigger_interrupt_speech.isChecked()
        trigger.delivery = str(
            self._trigger_delivery.currentData() or 'off')
        trigger.tts_voice = str(
            self._trigger_tts_voice.currentData() or '')
        trigger.tts_volume = self._trigger_tts_volume.value()
        trigger.tts_pitch = self._trigger_tts_pitch.value()
        trigger.timer_ending_seconds = self._trigger_ending_seconds.value()
        trigger.timer_ending_alert = self._trigger_ending_alert.text().strip()
        trigger.timer_ending_sound = str(
            self._trigger_ending_sound.currentData() or '')
        trigger.timer_ending_tts = self._trigger_ending_tts.text().strip()
        trigger.timer_ending_interrupt = (
            self._trigger_ending_interrupt.isChecked())
        trigger.timer_ending_delivery = str(
            self._trigger_ending_delivery.currentData() or 'off')
        trigger.timer_ending_voice = str(
            self._trigger_ending_voice.currentData() or '')
        trigger.timer_ending_volume = self._trigger_ending_volume.value()
        trigger.timer_ending_pitch = self._trigger_ending_pitch.value()
        trigger.timer_ended_alert = self._trigger_ended_alert.text().strip()
        trigger.timer_ended_sound = str(
            self._trigger_ended_sound.currentData() or '')
        trigger.timer_ended_tts = self._trigger_ended_tts.text().strip()
        trigger.timer_ended_interrupt = (
            self._trigger_ended_interrupt.isChecked())
        trigger.timer_ended_delivery = str(
            self._trigger_ended_delivery.currentData() or 'off')
        trigger.timer_ended_voice = str(
            self._trigger_ended_voice.currentData() or '')
        trigger.timer_ended_volume = self._trigger_ended_volume.value()
        trigger.timer_ended_pitch = self._trigger_ended_pitch.value()
        if not update_groups:
            return
        set_group_enabled(
            config.data['spells'], trigger.category,
            self._category_enabled.isChecked(),
            self._category_scope_profile())
        set_group_style(
            config.data['spells'], trigger.category,
            {'font_color': self._category_color.value()},
            self._category_scope_profile())

    def _category_scope_profile(self):
        index = self._category_scope.currentIndex()
        data = self._category_scope.itemData(index) if index >= 0 else None
        if data is not None:
            return str(data).strip()
        text = self._category_scope.currentText().strip()
        return '' if text.casefold() == 'all characters' else text

    def _category_changed(self, *_):
        category = self._trigger_category.currentText().strip() or 'Default'
        profile = self._category_scope_profile()
        self._category_enabled.setChecked(
            group_state(
                config.data['spells'], category, profile))
        self._category_color.set_value(
            group_style(
                config.data['spells'], category, profile).get(
                    'font_color', ''))

    def _show_match_log(self):
        TriggerMatchLogDialog(self).exec()

    def _import_gina(self):
        path, _ = QFileDialog.getOpenFileName(
            self, 'Import Trigger Pack', '',
            'Trigger packs (*.gtp *.xml *.gtt *.json);;All Files (*)')
        if not path:
            return
        try:
            batch = import_gina_package(path)
        except GinaImportError as error:
            QMessageBox.warning(self, 'Import Failed', str(error))
            return
        self._review_import_batch(batch)

    def _review_import_batch(self, batch):
        preview = GinaImportPreviewDialog(batch, self)
        if preview.exec() != QDialog.DialogCode.Accepted:
            return
        imported = preview.selected_triggers()
        if not imported:
            return
        if hasattr(batch, 'materialize_selected'):
            try:
                imported = batch.materialize_selected(imported)
            except OSError as error:
                QMessageBox.warning(self, 'Import Failed', f'Selected WAVs could not be saved: {error}')
                return
        groups = normalize_trigger_groups(config.data['spells'])
        selected_paths = {path for trigger in imported for path in group_ancestors(trigger.category)}
        for path, definition in getattr(batch, 'groups', {}).items():
            if path in selected_paths:
                groups.setdefault(path, definition)
        config.data['spells']['trigger_groups'] = groups
        added = 0
        for trigger in imported:
            trigger.enabled = False
            base = trigger.name
            name = base
            suffix = 2
            while name in self._custom_triggers:
                name = f'{base[:108]} · {suffix}'
                suffix += 1
            trigger.name = name
            self._custom_triggers[name] = trigger
            added += 1
        self._save_to_config()
        self._load_from_config()
        QMessageBox.information(
            self, 'Import Complete',
            f'{added} triggers were imported and disabled. Enable only the ones you want.')

    def _choose_trigger_sound(self):
        path, _ = QFileDialog.getOpenFileName(
            self, 'Choose Trigger Sound', '', 'WAV Audio (*.wav)')
        if path:
            add_custom_sound_to_combo(
                self._trigger_sound, store_portable_file(path))

    def _choose_stage_sound(self, combo):
        path, _ = QFileDialog.getOpenFileName(
            self, 'Choose Trigger Stage Sound', '', 'WAV Audio (*.wav)')
        if path:
            add_custom_sound_to_combo(combo, store_portable_file(path))

    def _close(self, _):
        self._save_to_config()
        self.accept()

    def closeEvent(self, _):
        self._save_to_config()
        self.accept()
