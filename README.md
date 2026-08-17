# GFA Detokenizer for PC

Converts GFA-BASIC3 tokenized `.GFA` source files back into readable `.LST` listings — the format the Atari ST GFA-BASIC editor saves programs in. Produces a syntactically valid, indented GFA-BASIC source listing, including comments, `PROCEDURE` blocks, and control-flow structure.

## Requirements

- Python 3.10+
- Optional: PySimpleGUI (`pip install PySimpleGUI`) — enables GUI mode

## Usage

**Windows:** Double-click `start_app.bat` — it creates a local `.venv` and installs dependencies from `requirements.txt`, then launches the app. If `.venv` isn't set up yet, `start_app.bat` automatically triggers `install.bat` first; you can also run `install.bat` directly ahead of time if you just want dependencies installed without launching the app. Command-line arguments are passed through, e.g. `start_app.bat source.gfa --identify`.

**Manual (any platform):**

```
python gfa_detokenizer.py source.gfa
python gfa_detokenizer.py source.gfa -o output.lst
python gfa_detokenizer.py source.gfa --identify

GUI: run with no arguments (requires PySimpleGUI)
     Note: Output files are created in the same directory as the input file
```

## Examples

```
python gfa_detokenizer.py {filename}.gfa
    -> writes {filename}.lst

python gfa_detokenizer.py {filename}.gfa --identify
    -> GFA-BASIC3 version : 3
       Lines               : 27
       File size           : 848 bytes
```

## Supported Files

- GFA-BASIC3 tokenized `.GFA` source, versions 3 and 4 (the Atari ST editor's native save format — Compiler output `.PRG` files are a different, unrelated format and are not handled here).

**Not supported:** GFA-BASIC 1.x/2.x files, GFA-BASIC 4 (Amiga/DOS/Windows) files, `PSAVE`-protected files (a handful of `PSAVE` files in the wild use a different identifier-pool layout that isn't decoded correctly yet).

## How It Works

1. Parses the fixed 164-byte header: a 38-entry pointer table (`sep[]`) giving the byte bounds of the identifier pool and the program listing, all relative to file offset 164.
2. Reads the identifier pool — 16 fixed groups of Pascal-string names, one group per variable/array/label/procedure sigil (`!` `$` `%` `#` `&` `|` and their array forms, plus labels, `PROCEDURE`, `FUNCTION`).
3. Walks the program listing — a sequence of length-prefixed lines — converting each line's token bytes back into GFA-BASIC keywords, operators, numbers, and resolved variable names, using the real keyword/operator tables extracted from GFA-BASIC.
4. Reconstructs indentation from the same depth-tracking rules the original editor used for `FOR`/`NEXT`, `IF`/`ELSE`, `DO`/`LOOP`, etc.

The format-parsing approach (header layout, identifier-pool structure, token dispatch) is ported from [gfalist](https://github.com/mmuman/gfalist) by Peter Backes (GPL-2.0), a listing tool for the same file format; see its `sky.c`/`tables.c`. The Python implementation here is a fresh port for standalone GUI/CLI use, not a copy of the C source.

## Notes

- `INLINE` statements' payload is raw 68000 machine code, not GFA-BASIC tokens — it's reported as a byte count rather than decoded.
- Blank editor lines are stored internally as an empty `'` (REM) comment rather than a distinct "blank line" marker; the output reflects that (a lone `'`), matching what the real file contains.
- Tested against all four ground-truth `.GFA`/hand-transcribed-source pairs in the companion GFA Decompiler project (line-for-line match), and against a random sample of a ~1900-file PD archive (~95% parse cleanly; remaining files are either a different/unsupported format sharing the `.gfa` extension, or the `PSAVE` variant noted above).
