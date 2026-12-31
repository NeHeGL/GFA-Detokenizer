# GFA Detokenizer for PC

**Runs on Windows, Linux and macOS.** The release download is for Windows; on Linux and macOS, build from source with `build_linux.sh` or `build_mac.sh`. macOS is untested.

## Easy setup (from the source code)

Download the source (**Code**, then **Download ZIP**) and unzip it. Then:

- **Windows:** double-click `setup.bat`.
- **Linux and macOS:** run `sh setup.sh`.

A small window offers **Start app**, **Build single program**, **Add shortcuts** and **Install / repair**. It installs what is needed, and asks before installing Python or other tools.

![GFA Detokenizer](app_image.jpg)

**Direction: `.gfa` -> `.lst`** (tokenized binary in, readable source out). For the reverse direction (`.lst` -> `.gfa`), see the companion [GFA Tokenizer](https://github.com/NeHeGL/GFA-Tokenizer) project.

Converts GFA-BASIC tokenized `.gfa` source files back into readable `.lst` listings — the format the Atari ST GFA-BASIC editor saves programs in. Produces a syntactically valid, indented GFA-BASIC source listing, including comments, `PROCEDURE` blocks, and control-flow structure.

## What's New

### v2.0.0

- **Added:** build scripts for Linux (`build_linux.sh`) and macOS (`build_mac.sh`). Windows is tested most; macOS is untested. The download is for Windows.
- The Windows build script is now `build_windows.bat` (was `build.bat`).
- No changes to the program itself on Windows.

## Status and support level

- **GFA-BASIC 3.60TT E and earlier (3.5x / 3.6): improved accuracy.** Output is compared with the real 3.60TT E editor's own detokenize (export) routine, run under CPU emulation. Measured on 120 real editor-saved files: the previous release of this tool gave listings identical to the editor's for 51 files (5.5% of lines differed); this version gives identical listings for all 120.
- **GBE 3.78 support.** The 3.78 commands, functions, constants and printing rules follow the 3.78 editor's own routines. Checked against the listings the real editors wrote for 22 saved files (eleven programs, about 12,000 lines, from both GFA-BASIC 3.60TT E and GBE 3.78): all identical. It has had less real-world use than 3.6. The 3.60 tables are the base; the 3.78 table is consulted only for codes the 3.60 editor does not define, so a genuine 3.60 file is decoded entirely by the 3.60 rules.
- **Known gaps:** files whose header is inconsistent (for example `CD_45.GFA`, where the editor itself shows the wrong names), name-stripped or damaged files, files from other tools or older editor builds, and GFA-BASIC 1.x/2.x files (a different format) are not guaranteed to match the editor.

**This is a work in progress.** If you run into any problem, please let me know through the GitHub issue tracker and include as much detail as you can: the `.gfa` file (and the listing the editor exports for it), the exact steps you took, what you expected to happen, what actually happened (error messages or screenshots help), and which editor and version you were using (GFA-BASIC 3.60TT E or GBE 3.78). The more detail, the faster I can reproduce and fix it.

## Requirements

- Python 3.10+
- Optional: PySimpleGUI (`pip install PySimpleGUI`) — enables GUI mode

## Usage

**Windows:** double-click `setup.bat` and press **Start app**. **Linux and macOS:** `sh setup.sh`.

**GUI:** run with no arguments. Source is Browse-only (pick a `.gfa` file; typing a path directly isn't allowed). Output defaults to the same name with a `.lst` extension in the same folder as the source, and is freely editable before you click Convert.

**Manual (any platform):**

```
python gfa_detokenizer.py source.gfa
python gfa_detokenizer.py source.gfa -o output.lst
python gfa_detokenizer.py source.gfa --identify
```

## Building a standalone .exe

`build_windows.bat` builds `dist\GFA Detokenizer.exe` via PyInstaller (no console window, custom icon) — no need to wait on the GitHub release workflow. It creates the `.venv` first if needed, generates `icon.ico` via `make_icon.py` if missing, then runs PyInstaller against `GFA Detokenizer.spec`.

## Examples

```
python gfa_detokenizer.py {filename}.gfa
    -> writes {filename}.lst

python gfa_detokenizer.py {filename}.gfa --identify
    -> Format             : GFA Basic 3.5+
       Saved with         : GFA-Basic Editor v3.70 68K
       Lines              : 61
       File size          : 1,394 bytes
```

## Version detection

The file format only carries a coarse revision byte, not the actual GFA-BASIC product version:
- **format 3** → "GFA Basic 3.0" (the 3.00–3.4-era file layout)
- **format 4** → "GFA Basic 3.5+" (unchanged from 3.5 through at least 3.60TT — the layout never needed to change again, so this byte alone can't tell 3.5 from 3.60TT)

When available, a more precise stamp is shown instead: some files carry an optional `"GB32"`-tagged record (found in the previously-unexplained trailing bytes of the format) written by **GBE**, a third-party GFA-BASIC editor (gfabasic.net) — e.g. `GFA-Basic Editor v3.70 68K`, recording the exact tool/version that last saved that specific file. It's a bonus when present, not something to rely on: files saved by the classic ROM-based editor never have it.

## Supported Files

- GFA-BASIC 3.78 (GBE) commands, functions and constants are decoded too, using the 3.78 editor's own tables (`gfa_token_tables_378.json`).
- GFA-BASIC 3.0 through 3.60TT+ tokenized `.gfa` source (the Atari ST editor's native save format — Compiler output `.PRG` files are a different, unrelated format and are not handled here). See [Version detection](#version-detection) below for why "3.0 through 3.60TT+" instead of a single number.

**Not supported:** GFA-BASIC 1.x/2.x files (different magic bytes and header layout entirely — detected and reported clearly rather than misread), the separate Amiga/DOS/Windows dialects of GFA-BASIC, `PSAVE`-protected files, which the real editors themselves open with no listing ("File contains list protection (PSAVEd)"); the Detokenizer reports them the same way instead of guessing.

**Damaged files:** files the real editors refuse ("File corrupt", "File read error: too short", "File version number incorrect") are reported with a clear message instead of being guessed at. A file the editor does load but that contains an individual damaged line (for example a length byte changed by an ASCII-mode transfer) is decoded in full, with the bad line replaced by a comment and a warning on the command line.

## How It Works

1. Parses the fixed 164-byte header: a 38-entry pointer table (`sep[]`) giving the byte bounds of the identifier pool and the program listing, all relative to file offset 164.
2. Reads the identifier pool — 16 fixed groups of Pascal-string names, one group per variable/array/label/procedure sigil (`!` `$` `%` `#` `&` `|` and their array forms, plus labels, `PROCEDURE`, `FUNCTION`).
3. Walks the program listing — a sequence of length-prefixed lines — converting each line's token bytes back into GFA-BASIC keywords, operators, numbers, and resolved variable names, using the real keyword/operator tables extracted from GFA-BASIC.
4. Reconstructs indentation from the same depth-tracking rules the original editor used for `FOR`/`NEXT`, `IF`/`ELSE`, `DO`/`LOOP`, etc.

The format-parsing approach (header layout, identifier-pool structure, token dispatch) is ported from [gfalist](https://codeberg.org/kollo/gfalist) by Peter Backes (GPL-2.0), a listing tool for the same file format; see its `sky.c`/`tables.c`. The Python implementation here is a fresh port for standalone GUI/CLI use, not a copy of the C source.

## Notes

- `INLINE` statements' payload is raw 68000 machine code, not GFA-BASIC tokens. The listing shows `INLINE var%,length`; `--inline-dir DIR` writes each block to `DIR/code_NNN.inl` (N-th INLINE in source order), and the GFA Tokenizer's `--inline-dir` embeds them again.
- Blank editor lines are stored internally as an empty `'` (REM) comment rather than a distinct "blank line" marker; the output reflects that (a lone `'`), matching what the real file contains.
- Bytes above 0x7F in strings and comments (accented letters, box-drawing characters, etc. from the Atari ST character set) are preserved byte-for-byte via a `latin1` passthrough rather than translated to their real Unicode meaning — matching the companion Tokenizer's own encoding, so files containing them (e.g. German-language comments) round-trip exactly instead of crashing on output.
- Output lines are joined with CRLF, matching the real GFA-BASIC editor's own saved `.lst` files exactly — plain LF reads back fine through this project's own tools but fails to merge/import into the real editor at all.
- Verified byte-for-byte against real ground truth: all four hand-transcribed `.GFA`/source pairs in a separate, unpublished project, and — a stronger check — the actual GFA-Basic Editor 3.60TT toolchain's own bundled `.gfa` sample files (`gb36test_archive`), which now diff byte-for-byte clean (not just line-for-line after stripping carriage returns) against this tool's own output, several of which decode to genuinely coherent, well-formed source (`PROCEDURE`/`RETURN`, `IF`/`ENDIF`, real library calls) with no unrecognized-token placeholders.
- Also ran against a random sample of a ~1900-file PD archive: about 95% parse without crashing. That figure measures robustness (nothing raised an exception), not verified correctness — there's no independent ground truth for that broader sample, so some of those 95% could still have subtle mis-decodes on statement types the verified samples never exercised.

## Support

If you find this project useful, you can support my work on [Ko-fi](https://ko-fi.com/nehegl).

[![Support me on Ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/nehegl)

## Building on Linux and macOS

```bash
sh build_linux.sh   # Linux
sh build_mac.sh     # macOS
```

On Ubuntu, Debian and Mint the Linux scripts install the system packages they need (`sudo` asks for your password).

Needs Python 3.11+ with venv and tkinter (Debian/Ubuntu: `sudo apt install python3-venv python3-tk`). The program is written to `dist/`. Windows, Linux and macOS build files are included, but only Windows has been tested thoroughly. The release download is for Windows. On a Mac, get Python from Homebrew (`brew install python@3.12 python-tk@3.12`).
