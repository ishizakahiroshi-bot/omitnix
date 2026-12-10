# Changelog

Notable changes to `omitnix`. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project follows [semantic versioning](https://semver.org/spec/v2.0.0.html).

## Unreleased

### Changed

- A file with no extension is now claimed by the interpreter its first line
  names. A `tools/deploy` that starts `#!/bin/bash` is read by the `shell`
  adapter, `#!/usr/bin/php` by `php`, `#!/usr/bin/env node` by `tsjs`, and the
  matching `python`, `pwsh` and `powershell` forms by theirs; a shebang nobody
  declares (`#!/usr/bin/perl`), or no shebang at all, still counts as
  `unclaimed`. Where a name does carry an extension it routes exactly as
  before — a `tricky.py` that opens `#!/bin/bash` is still Python. On a run
  the difference is that `unclaimed` may drop and `analyzed`, `unresolved`
  and `unknown` may rise, so a committed `index.json` or an exclusion list
  built on the old counts will differ until regenerated; `--gate` also
  reaches new executable scripts it used to pass over, and may refuse or
  record as `unknown` a shebang file it never claimed before. Regenerating
  is one `omitnix` run.
- `schema_snapshot` in `.omitnix.yaml` must now name a file inside the
  repository. A network path (`//host/share/...` or `\\host\share\...`), an
  absolute path, a drive (`C:...`), a path rooted without a drive (`\x`)
  and a `..` component are configuration errors (exit 2), and so is a
  committed symbolic link or junction on the way to the snapshot that leads
  out of the repository; the link is read as text and not followed. The
  setting comes from the repository being scanned, so it may only name that
  repository's own files. A snapshot kept outside the repository has to be
  copied into it. `output_dir` now refuses a path rooted without a drive as
  well.
- git is now called with the commands a repository's own git configuration
  can name switched off: the fsmonitor hook, every other hook, the signature
  program of `git log`, and content filters (`filter.<name>.clean`,
  `smudge`, `process`). git is also told not to fetch the missing objects
  of a partial clone, which would run the transport the configuration
  names (`core.sshCommand`, for example); a git older than 2.44 cannot be
  told so, and with it a partial clone is answered as unknown instead.
  `git status` no longer looks inside the working tree of a submodule,
  whose own configuration names filters of its own: a submodule checked
  out at another commit than the recorded one still makes the working tree
  dirty, but uncommitted edits inside a submodule no longer do. Scanning a
  repository that is not your own, such as an unpacked archive with its
  `.git`, no longer runs anything its configuration names. `git status`
  also no longer writes the refreshed index back. A file normally cleaned
  by a filter (Git LFS, for example) whose timestamp changed may now be
  reported as a dirty working tree.
- `table_gaps` in `index.json` (and per repository in `workspace.json`) has
  a new `unknown_count`: the files that could not be read at all (`unknown`)
  although their adapter reports tables. A table mentioned only in such a
  file used to vanish from the table list with no note; the note now counts
  these files as well, beside the unreadable statements. `files` and
  `unresolved_count` keep their meaning. A committed `index.json` is stale
  under `--check` until it is regenerated once.
- `generated.dirty` in `index.json`, and `dirty` per repository in
  `workspace.json`, is now `null` when git could not say whether the working
  tree had changes (`git status` failed or timed out, or there is no commit).
  It used to be `false`, which read as a clean working tree. A tool reading
  these documents has to accept `null` there. `--check` does not compare
  `dirty`, so a committed `index.json` is not made stale by this.
- A PHP `require` / `include` whose path differs from the repository's file
  only in letter case (`LIB/DB.PHP` for `lib/db.php`) is no longer followed
  on any machine. It used to be followed on a case-insensitive disk and
  refused on a case-sensitive one, so the same repository produced a
  different `index.json` on Windows and Linux. It is now `unresolved`
  (`indirect_call_depth`) with the same reason everywhere. An include naming
  another host or another drive is reported as outside the repository
  without being opened.
- A path that resolves outside the repository (a committed symbolic link
  or junction), a link to a file the run does not cover (an excluded or
  untracked file under another name), and a path that is not a regular
  file (a named pipe, a device) are no longer opened. Each is still
  counted, by name: `unknown` where an adapter claimed it, `unclaimed`
  where nothing did, with the reason it was not read. A link to a file the
  run covers is read as before.

### Fixed

- `--root` naming a path that does not exist, or a file, is now a usage
  error (exit 2). It used to create the directory, index it as empty and
  exit 0, so a mistyped path looked like a clean run; a file ended in a
  traceback with exit 1, the code that means "a file was unknown". An index
  that cannot be written is reported the same way instead of as a traceback.
- An `exclude` pattern that names a directory (`gen`) now excludes the files
  under it however they were found. The directory walk (`--all-files`)
  already skipped it, but the default run over git's tracked files, `--files`
  and `--gate` kept them, so one configuration gave two file counts. A
  committed `index.json` built on such a pattern loses those files when
  regenerated.
- python: a decorator written without parentheses (`@require_session`) is
  now an observed authentication or authorization call, as
  `@require_session()` already was.
- python: a statement using the named parameter marker (`%(id)s`) is read.
  It used to be reported `sql_unreadable` and its tables were lost; `%s`
  was already read.
- go, rust, python, html, tsjs: a syntax error now names the line and column
  where it starts, as php already did.
- `--gate` (and `--since`) on Windows with a non-UTF-8 code page: a
  repository under a folder with a non-ASCII name no longer passes with
  `checked 0 files`, and a new file with a non-ASCII name no longer stops
  the run with a traceback. git's output is read as UTF-8 regardless of the
  console.
- A tracked file whose name is not valid UTF-8 no longer stops the run
  before `index.json` is written; the name is kept as a JSON escape that
  reads back to the same name.
- A `.omitnix.yaml` that is not UTF-8 (for example saved as UTF-16 by a
  Windows shell), that has a key YAML reads as a number or a boolean
  (`1:`, `on:`), or that is nested deeper than the YAML reader can follow
  is now a configuration error (exit 2) instead of a traceback. In `--workspace` and `--workspace --status`, it is reported
  for that repository and the others still run.
- A `schema_snapshot` that is not UTF-8 or is nested deeper than the JSON
  reader can follow is now a configuration error naming the file, instead
  of a traceback.
- A committed `index.json` that is valid JSON of the wrong shape (`[]`,
  `{"files": ["a.php"]}`), is nested deeper than the JSON reader can
  follow, or is not UTF-8 is now reported as could not be
  read: `--check` exits 3 and says to regenerate, and `--status` lists the
  repository as unreadable, instead of a traceback with exit 1. A failure
  surveying one repository no longer ends `--status` for the rest.
- Reading a file no longer takes time that grows with the square of its
  size. Some strings and comments could hold up a run or a `--gate` for
  minutes; they are now read in time proportional to their length, with the
  same results.
- A PHP statement sqlglot can only read as an opaque command
  (`REPLACE INTO ...`) is now `unresolved` with `sql_unsupported`, as it
  already was in the other adapters, instead of leaving the file `analyzed`
  with no tables.
- A SQL string passed to a call in the middle of a concatenation
  (`"Orders: " + db.prepare("SELECT ...")`) is now read. It used to be
  hidden by the concatenation around it, in PHP, Python, Go, TS/JS and Rust.
- A Python template in parentheses (`("SELECT ... %s " "WHERE ...") % x`)
  is now reported as assembled at run time, like the same template without
  them.
- A run-time value written directly against a table name (`wp_{$suffix}`,
  `log_%s`) now makes the table a run-time value (`dynamic_table_name`)
  instead of recording the visible prefix (`wp_`, `log_`) as a table.

  These can add tables and reasons to a committed `index.json`, so
  `--check` reports it out of date until it is regenerated.
- A file with no extension whose first line passes `env` an option that
  takes a value (`#!/usr/bin/env -u HOME php`, `-C DIR`, `-P PATH`,
  `-a NAME`, `-L USER`, `-U USER`, `--unset NAME`, `--chdir DIR`,
  `--argv0 NAME`, or a shortened `--chd DIR`) is now claimed by the program
  after it instead of counting as `unclaimed` under the option's value. A
  first line
  longer than the 256 bytes read to find the interpreter no longer has a
  cut-off word taken for one; it stays `unclaimed` and says why.
- `--files` now names, on standard error, each requested path that is not a
  file under the root, as `--gate` already did. It used to drop them
  silently and report `Coverage: 0/0 analyzed`. The exit code is unchanged.
- `--workspace --status` now follows `output_dir`: the `applied` date is
  the last commit of the index where the configuration puts it, and
  `pointed at by` looks for that path in `CLAUDE.md` / `AGENTS.md`. A
  repository that moved its index used to be reported with no date and as
  named by nobody.

## 0.1.4 — 2026-10-25

### Changed

- A PHP file that tree-sitter cannot parse now says where: the reason reads
  `tree-sitter reported a syntax error at line 168, column 33, so the file was not
  analyzed. ...`. The position is the first `ERROR` or missing node in source order,
  1-based, with the column counted in characters. A valid file that the grammar cannot
  read (for example a `match` expression right after a cast) is no longer a search
  through the whole file. Only the PHP wording changed; the other adapters keep the
  sentence they had. The golden cases that hold a PHP reason were recorded again.
- The Rust adapter is full tier. A `.rs` file reports its summary, the configured
  authentication and authorization calls, and the tables named by SQL that is written
  out as text: string literals, raw strings, and the string arguments of macros such as
  `query!`. `concat!` is joined before it is read. A `format!` hole or a `+` chain is
  reported as SQL assembled at run time, and the part that is still visible is kept.
  A Diesel, SeaORM, or SeaQuery query-builder call is `unresolved` (`query_builder`):
  the file is not shown as one that touches no table, and the method chain's table
  names are not guessed. Schema macros such as `table!` are not queries. Reading `.rs`
  needs `omitnix[rust]`. A repository that gates new files asks a new `.rs` file for
  the same summary and auth calls it asks of a new Go file.

### Fixed

- Generated documents stay within the selected repository or workspace output root.
  Output paths that escape that root, including through symbolic links, are rejected.

- `--gate` and `--files` refused or under-reported a file whose facts live one `require`
  away, while the full index recorded them. A partial run held its adapters to the listed
  files only, so every required file was "outside this scan" and never read. Measured on
  a PHP repository: a new endpoint that requires the file making its authentication call
  was refused for "no authentication call", and the index built from the same tree had
  the call. A partial run now reports only the listed files but lets their references
  reach what the full run would (discovery under the same `tracked_only`, plus the listed
  files themselves), which is what `--print` already did. A file that reaches no
  authentication call is still refused.

## 0.1.3 — 2026-09-12

### Fixed

- `--workspace --status` reported every deployed repository as **out of date** when the
  run had no language grammars, and told the reader to regenerate. Measured against the
  published 0.1.2 on a bare `pip install omitnix`: nine of nine deployed repositories
  came back `STALE`, and following the advice would have replaced nine good indexes with
  nearly empty ones. Nothing about any index had changed; the run was not equipped to
  reproduce it.

  A run that cannot read a file the committed index has an answer for now reports the
  repository as `unverified` rather than `stale`, and says so in its own sentence —
  "could not be checked", not "out of date", with no offer to regenerate. The exit code
  stays 3, because "I could not check" and "I checked and it is fine" must not be the
  same answer.

  The advice names **every** extra the repository turned out to need in one command
  (`pip install "omitnix[go,html,python,tsjs]"`) rather than the first one met, which
  would have restored the round trip 0.1.1 removed for a single file.

## 0.1.2 — 2026-09-11

### Added

- `omitnix --workspace <dir> --status` answers a question the tool could not answer about
  itself: **which repositories under a directory carry a committed index, and has any of
  them gone stale.** It reads what is there and writes nothing. Each repository is
  reported as `current`, `stale`, `unreadable`, or `absent`, together with the date of
  the commit that last touched the index, the coverage the document claims, and which
  instruction files (`CLAUDE.md`, `AGENTS.md`) actually name `omitnix/index.json` — an
  index nobody is told to read is a different problem from one that is out of date. The
  command exits 3 when any index is stale or could not be read.
  - A repository with no index is **listed as absent**, not omitted. A survey that leaves
    it out reads as "not looked at" rather than "nothing there".
  - A linked worktree is named as one, with the main worktree it belongs to, so the same
    repository checked out twice is not counted as two deployments.
  - The comparison reproduces the **single-repository run** that produced the committed
    document, not a wider workspace run. Applying the workspace exclusions to the
    comparison reported three repositories as out of date whose `--check` exits 0; a
    survey that calls a current index stale teaches the reader to ignore it, and then the
    one real staleness is ignored too.

### Fixed

- The guard on the HTML adapter's cost took one reading of each page size, and one
  reading on a shared runner is an upper bound of unknown looseness rather than a
  measurement. Measured over twelve attempts on one machine, the ratio of the two sizes
  landed anywhere between 1.6 and 2.8 against a limit of 3, and a macOS runner read 3.1
  and failed while the adapter was untouched. Each size is now the fastest of several
  runs. This does not weaken the guard: a query whose cost grows with the square of the
  page is slower in every attempt, not in an unlucky one, and a control that really is
  quadratic still reads 3.6 and fails.

## 0.1.1 — 2026-09-11

### Changed

- A reason for a dependency that is not installed now names the packaging extra rather
  than the distribution that failed to import: `pip install "omitnix[python]"` instead of
  `pip install tree-sitter`. Both were accurate, but the distribution name only fixes one
  of the three things the extra installs, so a reader who followed it was told about the
  next missing piece on the next run. The hint an HTML file gives names `omitnix[html]`
  even when the part that could not be read was an inline script, because that is the
  extra that makes the file the reader ran on readable.

## 0.1.0 — 2026-09-11

First published release. Everything below is what the initial version does, not what
changed since a previous one.

### Added

- A per-file index and a table reverse index, written to `.omitnix/index.json`, carrying
  the commit they were generated from and the coverage of the run.
- The completeness invariant `discovered == analyzed + unresolved + unknown + unclaimed`,
  checked on every run. A file an adapter claims and cannot read is `unknown` and named by
  path; a file no adapter claims is `unclaimed` and counted by extension; anything the
  analyzer could not follow is recorded as `unresolved` with a reason rather than left
  blank. All four are counted, and every file is in the document by name.
- Eleven language adapters in three tiers: `php`, `python`, `go`, `tsjs` and `sql` report
  summary, authentication, authorization and the tables read and written; `html` reports
  the addresses a page requests; `css`, `rust`, `shell`, `powershell` and `vue` report
  that the file exists and what its header comment says.
- A new-file gate (`--gate`) that refuses a file added without the fields its adapter's
  tier can supply, and `--since` to ask which files a commit range added.
- A workspace mode (`--workspace`) that runs across many repositories in parallel without
  merging their indexes.
- `--check`, which writes nothing and fails when the committed index no longer matches a
  fresh run, or when the run left a hole.
- Optional dependency extras per language, so the core installs without a compiler
  toolchain. A missing grammar reports its files as `unknown` rather than skipping them.

### Notes

- Whether an `unknown` fails the run is opt-in (`fail_on_unknown`); an `unclaimed` file
  never fails one. The new-file gate refuses an `unknown` either way, and notes an
  `unclaimed` file without refusing it.
- The tool never connects to a database. Schema information, where used, is read from a
  JSON snapshot produced by another tool.
