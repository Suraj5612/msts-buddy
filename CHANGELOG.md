# Changelog

<!--
One "## <version> - <date>" section per release, newest first. The section
for the version in version.py is shown in the "Update available" dialog and,
after updating, in the "What's new" dialog. tools/make_release.py refuses to
publish a version that has no section here.
-->

## 1.5 - 2026-12-08

### Added
- **Automatic updates** – the tool tells you when a new version is out and installs it for you.
- **What's new** – after an update you'll see what was added and fixed.
- **Auto Fix for a single consist** – in Edit Consists and All Consists, fix the selected consist's missing engines and wagons in one click. You choose whose LHB coaches and freight wagons to use, and nothing is saved until you click Save Changes.
- **Freight wagon choice in Auto Fix** – pick a freight maker (BGPro, JJJPro …) or let it find the best compatible wagon from any maker.
- **Near matches for freight** – when no exact wagon is installed, Auto Fix can use the same wagon in another load state, with other cargo, or a closely related wagon type. Near matches are listed separately so you can check them.
- **Right-click menu on the consist strip and list** – Flip, Move Left, Move Right, Delete, and open the unit's .eng / .wag file in Notepad.

### Fixed
- The All Consists page no longer freezes ("Not Responding") when you have thousands of consists.
