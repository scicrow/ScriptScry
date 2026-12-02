# File map

An interactive map of which files in an R or Python project use which. One self-contained HTML
page: files sit in lanes by group and in columns by dependency depth (dependencies on the left),
and selecting a file shows what it does, what it calls, what uses it and what it defines.

Python 3.11+ only, no packages to install. The layout engine, ELK (elkjs 0.11.1, EPL-2.0), is
vendored in `vendor/` and inlined into each page, so the page works offline.

## Use

```sh
python3 file_map.py /path/to/repo --open                    # writes ./file_map.html
python3 file_map.py /path/to/repo --config map.toml --open  # writes file_map.html next to map.toml
python3 file_map.py /path/to/repo --out somewhere/map.html
```

Rebuild after the code changes. The optional config (see `map.example.toml`) adds a project name,
a "typical use" strip, lane names and order, and for each file a short label, a description and
its lane. Config entries for files that no longer exist are reported as warnings.

## Descriptions

Each file's description is the `summary` in the config if there is one, else the file's own:
a Python module docstring, else the comment block at the top of the file (R or Python), else for
R the roxygen title of the first documented object. The page says where each one came from, and
the build lists the files that have none. The second line of each box is the config's `label`,
else the file's exported R functions, else its line count.

## Use with agents

`skill/SKILL.md` is a Claude Code skill: how to build the map and how to write descriptions
(keep good docstrings, write the missing or thin ones into the config after reading the file).
Make it available to agents by linking it into a skills folder:

```sh
ln -s "$PWD/skill" ~/.claude/skills/file-map            # for every project
ln -s "$PWD/skill" /path/to/project/.claude/skills/file-map   # for one project
```

## How files and links are found

- **R**: for an R package, the files in `R/`. A file *uses* another when it calls a function
  defined there. Names defined in more than one file are ignored. Comments and strings are
  skipped, so error-message text is not mistaken for a call.
- **Python**: every `.py` file outside tests, docs and virtual environments. A file uses another
  when it imports from it (absolute or relative imports).
- Override with `include`, `exclude` and `languages` in the config.
- **Groups** (the lanes) are R filename prefixes shared by two or more files (`fit-`, `data-` …),
  or Python package directories; set `group` for a file in the config to move it.
- **Widely used files**, which most other files call (such as error helpers), are listed in the
  bar under the map and drawn without arrows. So are files with no functions and no links
  (documentation, package setup). In an R package with compiled code, `RcppExports.R` stands for
  the C++ in `src/`.
- **External packages** are not drawn; they are listed in each file's details.

## Layout and edge routing

The lanes follow the original BLUPGA file map. The edge routing follows Flash-P's network view
(`Agent/shared/visual/flashp-graph.js`): ELK's layered algorithm routes the links orthogonally,
giving each link its own port on a file's face and its own track, so links go around files, not
through them. ELK runs in interactive mode, so it keeps the lane layout's columns and
top-to-bottom order. Lanes are then pushed apart where ELK packed them together, with the links
adjusted to match.

The default view is the skeleton: an arrow is left out when the same dependency already runs
through another file. The other links appear when you select a file. They are routed separately
along tracks clear of every file, so selecting a file never moves the layout. Links between files
that use each other are dashed.

If ELK cannot run, the map falls back to fixed lanes with fanned link ends, and says so. Some
links may then cross files.

## Limitations

- Links come from reading the code, not running it. R functions passed by name (`lapply(x, f)`)
  and Python attribute calls on objects are not followed.
- In tightly coupled Python packages, where many modules import each other, links inside such
  cycles are hidden until you select a file.

## Files

| File | Purpose |
|---|---|
| `file_map.py` | The command: finds files and links, writes the page |
| `template.html` | The page; `file_map.py` fills in the data |
| `map.example.toml` | Example of the optional config |
| `skill/SKILL.md` | Instructions for agents: building the map and writing descriptions |
| `vendor/elk.bundled.js` | ELK layout engine (elkjs 0.11.1), inlined into each page; licence in `vendor/elkjs-LICENSE.md` |
