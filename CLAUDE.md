# Project notes

- `map.json` in this repo is the source of truth for the map. More than one session edits it.
  - Pull before editing it, and commit and push straight after.
  - Make small text edits. Never reformat or regenerate the whole file: each island is one line, so that would conflict with other sessions' work.
  - On a merge conflict, keep both sides' changes.
- `data/npcs.csv` and `data/items.csv` are also sources of truth. Edit them directly.
