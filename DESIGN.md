# Bolo app design
How the Bolo windows, dictation pill and setup look, and the rules that keep them alike.
The subject is one key you hold and talk into, so controls are drawn as keys with a lip under them.
Orange (#ff6a1a) means the microphone is on. Nothing else in the app is orange.
Anek Latin is Bolo's own typeface: headings, key labels, the pill, and dictations you read back.
System San Francisco is used for everything else, so lists, fields and buttons feel native.
Colors live in `bolo_brand.py`, controls in `bolo_ui.py`; no window defines its own.

## Mark

A keycap carrying ब, the first letter of बोलो ("speak"). The menu bar uses the letter alone.

## Windows

- **Dictations**: a searchable list of dictations and kept recordings beside the selected text. Short dictations are set large and long ones step down, so the page is for reading. "As you said it" shows the raw words with fillers thin and grey.
- **Words**: what you taught Bolo and what it learned from your corrections, in one table. One suggestion shows at a time.
- **Styles**: the instructions for each cleanup style and the apps that use it. Typing saves after a pause.
- **Settings**: one row per setting, applied at once. There is no Save button except for the API key.
- **Speed and errors**: the last ten dictations stage by stage, reached from Settings.
- **Setup**: one step at a time. The left side says what to do and the right side shows it. Only the runtime can mark a step done, and every unfinished step has Finish later.

The main window opens at 1040 by 680 and goes down to 960 by 600. The key at the bottom of the sidebar is the configured dictation key, and it lights while the microphone is on.

## Pill

Orange with bars that follow the real input level while listening, then dark for "Writing it down", "Typed" and problems. Flat bars mean Bolo hears silence. Every word is the same size and weight; when the line is full the oldest words drop off. The pill never takes focus or clicks, except "Saved in Dictations", which has a Copy button and opens for editing when its words are clicked.

## Rules

- Copy is short and says what happens. No heading is a slogan, and no label repeats the one above it.
- Numbers are measured or absent. No estimates of time saved.
- Both appearances are designed. Text meets 4.5:1 contrast in each.
- Reduce Motion stops the working dots.
- Preview capture never activates the app, writes setup markers or reads saved transcripts.

`python3 scripts/preview-dashboard.py OUT_DIR` renders every screen in light and dark with synthetic data.
