# ScriptScry

ScriptScry draws an interactive file map of an R or Python project: which file uses which.
You get one HTML page that opens in any browser and works offline. Click a file to see what it
does, what it calls, what calls it, and the functions it defines.

![A file map of a small example project, with utils.py selected: the links to and from it are highlighted and its description, callers and functions are listed below the map](docs/example-map.png)

The map is only as useful as its file descriptions. It is designed to be built by an AI agent
(such as Claude Code), which reads each file and writes the descriptions for you. You can also do
it by hand: the map works without descriptions, but you will have to write them yourself.

## Install

You need Python 3.11 or newer. There is nothing to install: download or clone this repository
and run `scriptscry.py`. Tested on macOS.

## Use

```sh
python3 scriptscry.py /path/to/your/project --open
```

This writes `scriptscry.html` in the current folder and opens it. Run it again after your code
changes. Options:

| Option | What it does |
|---|---|
| `--config map.toml` | Adds names, descriptions and lane order (see below). The page is written next to the config. |
| `--out page.html` | Where to write the page. |
| `--list` | Prints every file with its lane and description instead of writing a page. |
| `--open` | Opens the page in your browser. |
| `--version` | Prints the version of ScriptScry. |

## Descriptions

For each file the tool uses the first of these that exists:

1. A `summary` you wrote for that file in the config.
2. The file's own description: a Python module docstring, the comment block at the top of the
   file, or (R only) the title of its first documented function.

Files with none are listed when you run the tool. The second line on each file's box is its
exported functions (R) or its line count.

### With an agent

`skill/SKILL.md` tells an agent how to build the map and write good descriptions: keep the ones
that are already good, read the whole file before writing a missing or thin one, and put them in
the config. To use it with Claude Code, link the folder into your skills folder:

```sh
ln -s "$PWD/skill" ~/.claude/skills/scriptscry
```

Then ask for "a file map of this project". Other agents can follow `skill/SKILL.md` as plain
instructions.

### By hand

Copy `map.example.toml`, then add a `summary` for each file that needs one. Everything in it is
optional:

```toml
name = "MyTool"
flow = ["read_data()", "fit()", "predict()"]   # a "typical use" strip above the map

[groups]                                       # lane names, in the order drawn
data = "Data in"
fit = "Model fitting"

[files."R/fit-engine.R"]
label = "per-training-set state"               # second line on the file's box
summary = "Fits one training set. Effects use training rows only."
group = "fit"                                  # move the file to another lane
```

## How it works

- **R:** a file uses another when it calls a function defined there. **Python:** when it imports
  from it. Links come from reading the code, not running it, so functions passed by name
  (`lapply(x, f)`) and Python method calls on objects are not followed.
- **Lanes** group files by R filename prefix (`fit-`, `data-`) or Python package folder.
- The map shows the main links: an arrow is left out when the same dependency already runs
  through another file. Select a file to see all of its links.
- Files that most others call (such as error helpers) are listed under the map, not drawn.
- Layout and link routing use [ELK](https://github.com/kieler/elkjs), kept in `vendor/` and
  inlined into each page. If it cannot run, the map falls back to plain lanes, where some links
  may cross files.

## Licence

MIT, see `LICENSE`. Pages this tool writes contain ELK, which has its own licence (EPL-2.0, see
`vendor/elkjs-LICENSE.md`).
