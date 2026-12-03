# Vantage 1.44.154 — WTS / WTB Builder

Fixes the symptom from GitHub issue #1. Auction suggestions are shown inside
the Builder so they remain visible in the scaled Market panel. Search ignores
trailing whitespace and apostrophe variants, prioritizes exact and prefix
matches, and requires explicit selection when there are multiple matches.
Keyboard users can use up/down and Enter from the search field.

The screen puts search and selected items first, followed by the message
preview and copy actions. Message templates and Hotbar controls are now
collapsed by default. Existing price, quantity, clipboard, and Hotbar
behavior is unchanged. Includes the Gear Search fallback from 1.44.152.

Shared polish: native unstyled surfaces now use the dark palette; the
system-tray menu keeps primary commands on top and groups feature windows by
purpose. Boat Schedules displays the paused message next to its controls
rather than leaving an empty table area. None of these changes alter log
parsing, stored profiles, live services, or the EverQuest installation.

Log Searcher retains its existing keyboard transition between Copy selected
and the results table, including at scaled sizes.
