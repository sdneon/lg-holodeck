# Holodeck effects

Each effect is one Python file in this folder, loaded when Holodeck starts (names starting with `_` are
skipped; one that fails to load is reported in the console and left out). Loop effects get their controls
on the web page automatically, from the settings they declare.

**How to write one: [docs/effects.md](../../docs/effects.md)** (a complete example, the settings → controls
table, and tips).

**Plug-ins are ordinary Python code running with Holodeck's rights.** Only put a file here after reading it.
Holodeck never downloads effects.

Here: `sway.py` (live), `breathe.py` (loop).
