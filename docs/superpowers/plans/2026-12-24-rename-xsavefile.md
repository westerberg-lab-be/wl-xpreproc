# wl-xpreproc becomes wl-xsavefile: plan

> For agentic workers: use superpowers:executing-plans. Commit this file first, as
> `docs/superpowers/plans/2026-12-24-rename-xsavefile.md`. Branch `feat/rename-xsavefile`, cut from main once its CI is green.

**Goal:** every living name of this package becomes wl-xsavefile, including those stored in data, before anything real is stored.

**Decided by the owner** (dialogs, 2026-12-23 and 2026-12-24): the project's name; stored names change with it; the label
inside NWB files changes too; the command is `wlxsf`.

| Was | Is |
|---|---|
| repository, distribution, `wl.yaml` slug `wl-xpreproc` | `wl-xsavefile` |
| import `wl_xpreproc` | `wl_xsavefile` |
| command `wlxpp`; prefix `wlxpp_` (also `wlxpp_demo_`, `wlxpp_canonical_`) | `wlxsf`; `wlxsf_` |
| `WLXPP_*` | `WLXSF_*` |
| `/etc/wlxpp`, `/var/lib/wlxpp`, `/opt/wlxpp` | the same with `wlxsf` |
| `.wlxpp-archive-share`, `.wlxpp-archive-complete`, `.wl-xpreproc-built` | `.wlxsf-archive-share`, `.wlxsf-archive-complete`, `.wl-xsavefile-built` |
| `pipeline.name`, NWB descriptions, the daily report's title, synthetic files' program name | `wl-xsavefile` |
| `/processing/wl_xpreproc/file_identity` | `/processing/wl_xsavefile/file_identity`, NWB layout 4 |

**Keeps the old name**
- `commits.wl_xpreproc` and `commit_wl_xpreproc` (they change once, with wl-xgameover), in code, schema and exports.
- Layouts 1 to 3: `read_layouts/v1.py` to `v3.py` as published, and every frozen file, byte for byte.
- Dated specs, plans, handoffs and ledgers; published fixtures; text tied to an old commit; `docs/learnings.md` entries that
  describe what happened under the old name.
- Names inside other repositories; `~/.cache` folders; `xeyes`; wl-sync; the host kind `preproc`.

## Global constraints
- The repository is public: no home paths, user names, people's or machine names.
- Python 3.13 only. No full suite here: targeted tests, then CI on a draft pull request.
- Compare passed AND skipped counts with main's CI (5257 passed, 43 skipped, 1 xfailed): a renamed setting that a test still
  looks up under its old name skips instead of failing.
- `git grep -E` has no `\b`: use `-w` or `-P`. A file list built with it missed files in the last rename.
- `docs/learnings.md` and `wl.yaml`'s `what:` in one commit; wl-check after each change to `wl.yaml`.

## Task 1: the names
`git mv wl_xpreproc wl_xsavefile`; rename everywhere the table says, except where "Keeps the old name" says. Then list every
remaining match of `xpreproc|wlxpp` (case-insensitive, `-P`) and account for each group in the ledger. Re-export
`docs/schemas` with the package's own command and read the diff: descriptions and the pipeline name only, never a field.
Tests pinning old names in guardrail scans, `ci.yml`, `pyproject.toml` (scripts, packages, package data) included.

## Task 2: the two aliases
- `wl_xpreproc/__init__.py`: as `wl_preproc/__init__.py` is today, pointing at `wl_xsavefile`; `wl_preproc` points straight at
  `wl_xsavefile` too. One shared finder if that is simpler, imported from neither alias (importing one alias must not warn
  about the other).
- Test, RED first, for BOTH names: it warns once, naming `wl_xsavefile`; `old.X is new.X` for a module and a class;
  `__spec__.name` is the new one; both aliases in one process, in either order, give one module and declare each DataJoint
  table once; `python -m` through the old name is not promised. Both are in the built wheel (`pyproject.toml` packages).
- Say in the docstrings who still uses them and that the Orchestrator says when they go.

## Task 3: the label, as layout 4
- `layout.py`: `LAYOUT = 4`, `IDENTITY_MODULE = "wl_xsavefile"`; the path by layout, one place for both names.
- `read.py::_layout`: look under both names. A file with a table under both is refused (`LayoutUnknown`), and so is a number
  found under the wrong name for it (4 under the old, 1 to 3 under the new).
- `read_layouts/v4.py`: v3's tables with the identity path changed, built as v3 was from v2; `_BRANCHES` gains 4.
- Frozen files for layout 4 as `tools/freeze_nwb_fixtures.py` makes them, with their expected values. Prove by a test or a
  recorded comparison that a layout 4 file differs from the same session's layout 3 file ONLY in the label, the layout
  number, and texts that carry the project's name.
- Layout 1 to 3 frozen files still read, unchanged, and are still rebuilt or compared as today.
- The published NWB contract names both labels, and says that only frozen samples and synthetic files carry the old one.

## Task 4: the documents
CHECKPOINT's head and current sections, `docs/ops`, HANDOVER notes, CLAUDE.md, wl.yaml (slug, `third_party`, `runs_on`,
notes), `docs/pending-wl-works-amendments.md` (one new entry: what changes in the shared files), and a handoff
`docs/handoffs/2026-12-24-rename-xsavefile.md` like `2026-12-06-rename-xpreproc.md`: the table, what stays, the aliases, how
a machine moves over (nothing real is deployed). Also correct "wl-xcamacq" to wl-xspectator where a CURRENT document says it.

## Review focus
1. A test that skips because its setting was renamed on one side only.
2. A marker file, path or prefix written under one name and looked for under the other.
3. A second copy of a module through an alias: tables declared twice, `isinstance` false.
4. A layout 1 to 3 file refused, or a frozen file changed.
5. `commits.wl_xpreproc` renamed by accident in the schema, the answer or the export.

## After the review
Draft pull request for CI; reference-gated tests on this machine with `WLXSF_*` set; then the owner's one yes for the merge,
the push and the repository's rename; the Orchestrator and Xcon told before it.

## Also in Task 4
`docs/pending-wl-xcon-amendments.md` item 3 and CHECKPOINT's current section say "9-point calibration": wl-xcon's block is
nineteen dots in direct view and thirteen in the stereoscope (its decision EYE-06), and the sample is written by its
`tools/calibration_session.py`, on its branch `calibration-block`. Correct the current text; leave dated history.
