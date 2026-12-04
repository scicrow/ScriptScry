---
name: scriptscry
description: Build or update an interactive file map (which files use which) of an R or Python project, and write the per-file descriptions it shows. Use when the user asks for a file map, script map, dependency map or architecture overview of a codebase, or to refresh or describe the files on an existing map.
---

# ScriptScry

ScriptScry (`scriptscry.py`) writes one self-contained HTML page showing which files of an R or
Python project use which. Files sit in lanes by group and in columns by dependency depth. Selecting a file shows
its description, what it calls, what uses it, what it defines and its external packages.

The tool is the folder that contains this `skill/` folder: `scriptscry.py` is at `../scriptscry.py`
relative to this file (resolve the symlink if the skill was linked into `~/.claude/skills`).
Python 3.11+, standard library only. Read the tool's `README.md` once if you need more detail.

## Build a map

```sh
python3 <tool>/scriptscry.py <repo> --config <map.toml> --out <map.html> [--open]
python3 <tool>/scriptscry.py <repo> [--config <map.toml>] --list     # no page: print every file's lane, label, description and its source
```

Add `--open` only when the user wants to look at the page.

- Without `--config`, the map still works: groups come from file names (R prefixes such as
  `fit-`) or Python package folders, and descriptions from the files themselves.
- Put the config and the page with the project's notes (for example a `planning/` or `docs/`
  folder), not in the tool's folder. If there is no obvious place, ask the user. With `--config`
  and no `--out`, the page is written next to the config.
- The build prints where each description came from and lists every file with none
  (`no description: ...`), plus warnings such as config entries for files that no longer exist.
  Fix what it lists and rebuild.
- Rebuild whenever the code changes. Descriptions taken from the code update themselves; config
  descriptions do not, so check them when a file changes a lot.

## Where descriptions come from

For each file, the first that exists wins:

1. `summary` under `[files."<path>"]` in the config: written by you or the user.
2. The file's own description: a Python module docstring; else the comment block at the top of
   the file, before any code (R or Python); else, for R, the roxygen title of the first
   documented object.

The page says which source a description came from. The second line of each box is `label` from
the config, else the file's exported R functions (S3 methods are summarised by generic), else its
line count.

## Writing descriptions

Prefer the code's own words, and write only what is missing or not good enough.

1. Run with `--list` and read all of it. Look at every description that came from the code,
   not only the missing ones.
2. **Leave a docstring or header description alone** when it says what the file is for in plain
   words. Do not copy it into the config; left in the code it stays in sync.
3. **Write a `summary` in the config** when the file has no description, or when the one it has
   is too thin to be useful, is a roxygen title of one function that does not cover the whole
   file, is generated boilerplate, or no longer matches the code. The test for "too thin": would
   a reader learn anything beyond the file name and the project's own vocabulary? "Accuracy
   metrics." and "S3 methods for the result objects." fail it; "Pearson correlation and RMSE
   of predictions against held-out observations" passes. When unsure, keep the code's description if
   it is accurate, and add what is missing in the config.
4. To write one, **read the whole file**, not only its function names, and the files it calls
   where its role depends on them. Then write 1 to 3 plain sentences:
   - what the file does, and its role in the project's workflow (what goes in, what comes out);
   - its main user-facing functions, if any;
   - anything a reader must know: where a scientific or numerical decision is made, where data
     could leak between training and test sets, side effects, or why the file is unusual.
   A file with only documentation or package setup says so ("Documentation only, no code:")
   and then what it documents. Describe only what the code does. Do not guess; if something is unclear, say so in the
   description or ask the user. Do not restate the file name or list every function (the page
   already lists them).
5. Add a short `label` (2 to 5 words, or the main function, such as `read_data()`) only where
   the automatic one is unhelpful.
6. Name the lanes under `[groups]` (the key is the group id, the value the name shown on the
   page), in the order a reader should take them, usually data in, core logic, then results.
   Groups left out of `[groups]` still appear, after the listed ones, ordered by dependency
   depth. Ids made by the tool: `other` (R files with no shared prefix), `widely used` (files
   most others call; not a lane, shown in the bar under the map), `native code` (`RcppExports.R`
   when `src/` has C/C++), and for Python the package folder path. A key with a space or slash
   needs quotes: `"native code" = "Compiled code"`. Move a misplaced file, or give files in
   `other` a lane of their own, with `group = "..."` under its entry.
7. Optionally add `flow`, a "typical use" strip: the 3 to 5 calls a user makes, in order.

If the user wants a description fixed in the code itself (a docstring or header comment), make
that edit only when they ask; the map is otherwise read-only towards their code.

## Config format

```toml
name = "MyTool"
flow = ["read_data()", "fit()", "predict()"]

[groups]                         # display names, in lane order
data = "Data in"
fit = "Model fitting"

[files."R/fit-engine.R"]
label = "per-training-set state"
summary = "Fits the model to one training fold and returns its coefficients. Uses training rows only, so leakage between folds would show up here."
group = "fit"
```

Optional `include`, `exclude` and `languages` at the top level change which files are mapped.
`map.example.toml` next to `scriptscry.py` has the full list.

## Afterwards

Rebuild, then tell the user where the page is, how many descriptions you wrote or changed, and
any warnings. Mention files whose description you were unsure of so they can check them.
