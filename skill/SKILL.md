---
name: scriptscry
description: Build or update an interactive file and data-flow map of an R or Python project, inspect pipeline output files (.RData, .rds, .csv, .tsv, etc.) to trace how data moves between scripts, and judge docstrings to write plain-language per-file summaries. Use when the user asks for a file map, script map, pipeline map, dependency map or architecture overview of a codebase, or to refresh an existing map.
---

# ScriptScry

ScriptScry (`scriptscry.py`) writes one self-contained HTML page showing how the files of an R or
Python project connect — both through **code** (function calls and imports) and through **data**
(files written by one script and read by another). Files sit in lanes by group and in columns by
dependency depth; the viewer supports zooming, panning, and clicking any file to inspect its
description, data inputs and outputs, callers, callees, defined functions, and external packages.

The tool is the folder that contains this `skill/` folder: `scriptscry.py` is at `../scriptscry.py`
relative to this file (resolve the symlink if the skill was linked into `~/.claude/skills`).
Python 3.11+, standard library only. Read the tool's `README.md` once if you need more detail.

## Strictly read-only rule

**NEVER write, edit, rename, delete, or execute any script, docstring, header comment, or data file
in the project or pipeline you are mapping.** Your role towards the mapped codebase is strictly
read-only:

- Only write or update the map's TOML config (e.g. `map.toml`) and HTML output (`scriptscry.html`).
- Never edit or "fix" docstrings or header comments in the source scripts — even if they are
  missing, cryptic, or out of date. Put improved plain-language summaries in `map.toml` instead.
- Never run pipeline scripts to generate outputs. Only inspect existing output files on disk using
  read-only commands.

## Build a map

```sh
python3 <tool>/scriptscry.py <repo> --config <map.toml> --out <map.html> [--open]
python3 <tool>/scriptscry.py <repo> [--config <map.toml>] --list     # no page: print lanes, labels, descriptions, review flags, and data I/O
```

Add `--open` only when the user wants to look at the page in their browser.

- Without `--config`, `scriptscry.py` maps static code links (R function calls and `source()`,
  Python imports and `subprocess` script/`-m` invocations) and raw docstrings. Your job as the agent
  is to supply what static parsing cannot: **how data flows between scripts through files** and
  **clear plain-language summaries** in `map.toml`.
- Put `map.toml` and the HTML page in a dedicated notes/docs location outside the pipeline code (or
  where the user asks), never inside the tool's own folder. Ask the user if there is no obvious
  place. With `--config` and no `--out`, the HTML page is written next to the config.
- `--list` prints every file's description source, `[review: ...]` hints on weak code docstrings,
  comment-free `code paths:` literals extracted from executable lines, data-link counts, and config
  warnings. Use `code paths:` as a starting index, read the code around those lines to verify, and
  fix any warnings before finishing.

## 1. Tracing data flow and inspecting outputs

Static parsing in `scriptscry.py` sees function calls, `source()`, imports, and `subprocess` script
invocations, not data files passed through disk. In analysis pipelines, scripts often pass
`.RData`, `.rds`, `.csv`, `.tsv`, `.parquet`, VCF/PLINK sets, or manifests from step to step. Trace
these flows and add them under `[data."<artifact>"]` in `map.toml`:

1. **Find all file reads and writes across scripts and runners:**
   - **R:** `load()`, `save()`, `save.image()`, `readRDS()`, `saveRDS()`, `read.csv()`,
     `write.csv()`, `read.table()`, `write.table()`, `fread()`, `fwrite()`, `read_csv()`,
     `write_csv()`, `read_tsv()`, `write_tsv()`, `read_parquet()`, `write_parquet()`,
     `read_excel()`, `commandArgs()`.
   - **Python:** `open()`, `Path.read_*`/`write_*`, `pandas` (`read_csv`, `read_parquet`,
     `to_csv`, …), `polars`, `numpy` (`load`, `save`, `savez`), `json`, `pickle`, `h5py`,
     `argparse` / `sys.argv`.
   - **Pipeline orchestrators & configs:** check `Makefile`, `Snakefile`, `_targets.R`, Nextflow
     `.nf`, shell/SLURM runner scripts (`.sh`, `.slurm`), and YAML/TOML/JSON configs that wire one
     script's output path into another script's input argument or construct dynamic paths.

2. **Inspect existing output files on disk (strictly read-only):**
   When output or input artifacts exist in the working tree, inspect their actual structure so you
   can confirm how scripts connect and summarize what moves through each file. Check file size first
   (`ls -lh`) so large files are never dumped raw into stdout.
   - **`.RData` / `.rda`:** `load()` silently injects named objects into the R environment. Inspect
     them in an isolated environment and match the object names to unbound variables used in
     downstream scripts:
     ```sh
     Rscript --vanilla -e 'e <- new.env(); load("path/to/file.RData", envir = e); ls.str(e)'
     ```
   - **`.rds`:** inspect class, dimensions, and top-level structure:
     ```sh
     Rscript --vanilla -e 'x <- readRDS("path/to/file.rds"); cat(class(x), dim(x), "\n"); str(x, max.level = 1)'
     ```
   - **`.csv` / `.tsv` / delimited text (including `.gz`):** read only the header and first few rows
     (e.g. via Python's `csv` / `gzip` standard library) to verify column names, join keys, and
     row count if fast.
   - **`.parquet` / `.feather` / `.xlsx` / `.npz` / `.json`:** inspect column names, keys, and
     shapes via lightweight read-only metadata commands. For `.pkl`, use `python3 -m pickletools`
     rather than `pickle.load()` so no code is executed.
   - **If an artifact is not on disk** (not yet generated or gitignored): determine its objects or
     columns from the code that writes it and note `(from code; not on disk)` in `detail`. Do not
     run pipeline scripts to create it, and never guess unseen contents.

3. **Record flows under `[data."<artifact>"]` in `map.toml` using consistent conventions:**
   - **Verify in executable code, never comments alone:** Header comments often still name an older
     input file or say an output *"informed"* a parameter elsewhere. Add a `[data]` link from `A`
     to `B` **only when `B`'s executable code opens and reads a file written by `A`**. Never add a
     data link when a person looked at `A`'s output (e.g. an LD-decay plot or QC report) and
     hard-coded a number in `B`.
   - **Do not duplicate `source()` or `subprocess` temp IPC:** `scriptscry.py` already links R
     `source()` and `subprocess` (`Rscript`, `python -m`) calls as code edges. Do not add `[data]`
     entries for ephemeral `tempfile` / `.tmp` buffers exchanged inside one subprocess call, nor for
     generated `.pbs`/`.sh` job scripts (which execute a worker script rather than being read as
     data by it). Keep `[data]` for persistent or named pipeline datasets, tables, manifests, and
     results.
   - **CLI entry point vs. internal loader module:** When an upstream script writes a file that is
     passed via CLI flags into a multi-file package (`mytool run --bed foo.bed`, where `cli.py`
     forwards the path to `io/plink.py`), set `to` to the **CLI entry point (`cli.py`)** (since
     `io/plink.py → … → cli.py` is already drawn as a code link). Point directly to an internal
     loader module only when that module reads a fixed/default path on its own without `cli.py`.
   - **Bridge unmapped format-conversion shell steps:** If script `A` writes `foo.vcf.gz`, an
     unmapped `.sh`/`.pbs` wrapper converts it with an external tool (`plink2 --make-bed`), and
     script/CLI `B` reads `foo.bed`, connect `from = A` to `to = B` and note
     `(via PLINK conversion in <job.pbs>)` in `detail`.
   - **List all direct readers, and chain in-place updates:** Set `to` to **every** script that
     opens and reads the artifact (not just the next chronological step). If script `C` creates a
     file, script `M` rewrites or appends to that file in place, and script `R` reads the updated
     version, record `C → M` and `M → R` so `M` sits in sequence rather than dangling.
   - Omit `from` for raw external inputs entering the pipeline; omit `to` for final outputs. Set
     `detail` to a compact summary of format, object names/dimensions, and key columns (e.g.
     `"RData: pheno (1,240 × 8 data.frame), G_inv (1,240 × 1,240 matrix)"`). Dynamic families of
     files can use patterns as the key (e.g. `[data."results/fold_*.rds"]`).

## 2. Judging docstrings and writing plain-language summaries

For each file, ScriptScry displays `summary` from `map.toml` if present, else the file's own
description (Python module docstring, top header comment, or for R the first roxygen title).

Do not rubber-stamp existing docstrings just because they are non-empty. Run `--list` (which also
flags common weak patterns with `[review: ...]`), read the **entire file**, and judge every file's
code description against four criteria:

1. **Plain-language clarity:** Could a reader unfamiliar with the codebase's internals immediately
   tell *what* the file does and *why*? Fail descriptions that are dense jargon/acronyms without
   context (e.g. *"Implements sparse AI-REML MME step-halving"*), CLI `Usage:` blocks, parameter
   lists, or author/date/licence headers.
2. **Whole-file coverage:** Does it cover the entire file, rather than a single helper function
   (common when an R file with several functions has no header comment and falls back to its first
   roxygen title) or a two-word stub (*"Helper functions"*, *"Accuracy metrics"* )?
3. **Workflow & data-flow context:** Does it explain the file's role in the pipeline — what goes in,
   what comes out, and any critical scientific or numerical choices?
4. **Accuracy:** Does it still match what the current code actually executes?

**How to decide:**
- **Sufficient:** If the file's own docstring or header comment passes all four checks, **leave it
  alone** (do not copy it into `map.toml`).
- **Missing or improvable:** If the file has no description, or fails any of the four checks, write
  a 1 to 3 sentence **plain-language `summary`** under `[files."<path>"]` in `map.toml` (never edit
  the source file itself):
  - State in plain words what the script or module does and its role in the pipeline (inputs read,
    outputs or objects produced).
  - Name main user-facing entry points where helpful, without listing every function (the detail
    panel already lists them) or repeating the file name.
  - Call out anything a reviewer must know: scientific assumptions, filtering rules, train/test
    leakage boundaries, or unusual side effects.
  - For files containing only documentation or package setup, start with `"Documentation only, no
    code:"` and state what it documents. If behaviour is genuinely ambiguous, say so rather than
    guessing.

## 3. Lanes, labels and flow strip

- **Labels:** Add a short `label` (2 to 5 words, or key call/stage such as `"clean phenotypes"`)
  under `[files."<path>"]` where the automatic second line (exported R functions or line count) is
  unhelpful.
- **Lanes (`[groups]`):** Name the lanes in reading/pipeline order — typically data ingestion &
  cleaning, core modelling/analysis, then summaries/plots. Keys are group IDs (`other`,
  `widely used`, `native code`, R filename prefixes, Python folders, or custom IDs assigned via
  `group = "..."` on files). Move top-level pipeline scripts out of `other` or `(top level)` into
  meaningful stage lanes with `group = "..."`. Aim for **6 to 12 lanes** overall: in a pure package,
  one lane per subpackage works well; in a mixed repository with both a library and standalone
  pipeline/HPC/analysis scripts, group the library into 1 to 3 lanes (e.g. data loading, core
  modelling, CLI/manifests) and group the scripts by pipeline stage.
- **Typical-use strip (`flow`):** Optionally list the 3 to 6 high-level pipeline stages or user
  calls in execution order at the top of `map.toml`.

## Config format

```toml
name = "MyPipeline"
flow = ["01_clean.R", "02_fit_blup.R", "03_summarise.py"]

[groups]                         # display names, in lane order
prep = "Data preparation"
fit = "Model fitting"
report = "Summaries & plots"

[files."scripts/02_fit_blup.R"]
group = "fit"
label = "mixed-model BLUPs"
summary = "Fits the linear mixed model on cleaned trial phenotypes using the inverse relationship matrix, and writes cultivar BLUPs and variance components. Restricts fixed-effect estimation to non-flagged plots."

[data."data/raw_trials.csv"]
to = "scripts/01_clean.R"
detail = "CSV (1,310 rows × 11 cols): raw plot phenotypes before outlier removal"

[data."cache/model_inputs.RData"]
from = "scripts/01_clean.R"
to = ["scripts/02_fit_blup.R", "scripts/03_summarise.py"]
detail = "RData objects: pheno (1,240 × 8 data.frame: id, site, yield, …), G_inv (1,240 × 1,240 matrix)"

[data."results/cultivar_blups.tsv"]
from = "scripts/02_fit_blup.R"
to = "scripts/03_summarise.py"
detail = "TSV (85 rows × 5 cols): cultivar, blup, se, reliability, n_plots"
```

Optional `include`, `exclude` and `languages` at the top level change which files are mapped
(see `map.example.toml` next to `scriptscry.py`).

## Afterwards

Rebuild the HTML map, confirm zero unexpected warnings, and report to the user:
1. Where the config and HTML page were written.
2. How many code docstrings were judged sufficient and kept vs. replaced with plain-language
   `summary` entries in `map.toml`.
3. How many data-flow artifacts were mapped (noting which were verified against on-disk files vs.
   inferred from code).
4. Any warnings, disconnected scripts, missing expected outputs, or ambiguous logic they should
   check.
