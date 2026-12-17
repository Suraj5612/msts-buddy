# Changelog

<!--
One "## <version> - <date>" section per release, newest first. The section
for the version in version.py is shown in the "Update available" dialog and,
after updating, in the "What's new" dialog. tools/make_release.py refuses to
publish a version that has no section here.
-->

## 1.10

### Added
- **T-Board Replacer** – swap a consist's generic LHB and ICF coaches for ones with the train's own boards. In Edit Consists or All Consists, click T-Board Replacer (next to Auto Fix), type the train number and choose whose coaches to use. Boards made for either number of the pair (17015 / 17016) are used. Coaches with no matching board stay generic, and you are told which ones. The button is available when the consist has no missing stock, and nothing is saved until you click Save Changes.

### Fixed
- **Freezing on consists with 4-5 locomotives** – selecting some consists, mostly those with only 4-5 locos, made the tool stop responding. They now open without freezing.
- **Lower memory use** – looking through many consists with detailed locos uses less memory, which makes the tool less likely to close by itself when your PC is low on memory.

## 1.9

### Fixed
- **Missing previews and trainboards** – some coaches (e.g. JJJPro double deckers) showed no preview at all, or had blank grey boards, zone logos and markings. They now show correctly.

## 1.8

### Added
- **Loco names in stock search** – in Edit Consists and New Consist, the stock search now shows what each loco is: searching "CNB" gives "BGPro WAP7 CNB 32145" instead of just "CNB_32145". You can search by maker, class, shed or number, in any order (e.g. "cnb wap7").
- **Refresh button** – Edit Consists, All Consists and New Consist now have a ⟳ Refresh button that picks up consists and stock you have just added, without restarting the tool. Unsaved changes are kept.

### Fixed
- **Freezing when switching consists** – clicking quickly through All Consists no longer makes the tool stop responding.
- **Faster consist preview** – the preview strip at the bottom no longer wastes time on consists you have already moved past, and very large loco models load without holding up the tool.

## 1.7

### Added
- **Auto Builder for passenger trains** – in New Consist, click ⚡ Auto Builder, choose Passenger and type a train number (e.g. 17015). Pick the loco by traction (electric or diesel), loco type (WAP7, WDP4D, WAG9 …) and shed, or leave any of them on Random, and choose whose LHB coaches to use. The tool looks up the train's real coach positions online and builds the rake in that order, with the SLR or EOG behind the loco turned to face it. Coaches with that train's boards are used first, including those made for its return train (17015 / 17016); the rest are generic coaches. BGPro has no 3AC economy, chair car or SLR coaches, so AC 3 tier, general and EOG coaches take their place. Needs an internet connection.

### Fixed
- The Auto Builder no longer fills in your previous choices (train number, loco, name prefix …) each time it opens; it always starts fresh.

## 1.6

### Added
- **Auto Builder for freight consists** – in New Consist, click ⚡ Auto Builder and pick the traction (electric or diesel), loco type, number of locos, brake vans (one at the end, or one behind the loco too), wagon type, loaded or empty, and either a number of wagons or a maximum train length in metres. The consist is built from the stock you have installed and opened for you to check before saving.
- **Bulk freight consists** – make many freight consists at once: give a count and a name prefix, and each gets its own number (FRT_BOXN_01, FRT_BOXN_02 …) with randomly chosen locos and wagons from your choices. Loco type, number of brake vans and wagon type can also be set to Random, so every consist in the set is different.

### Fixed
- **"Permission denied" when MSTS is installed in C:\Program Files (x86)** – Windows only lets programs running as administrator change files there, so saving or creating consists failed. The tool now notices this when it starts (and when you save Settings) and offers to restart itself as administrator.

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
