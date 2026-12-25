# The rename: wl-xpreproc is wl-xsavefile

The owner decided the names on 2026-12-23 and 2026-12-24, including the ones stored in data, so that nothing real is
ever stored under an old one. Plan: `docs/superpowers/plans/2026-12-24-rename-xsavefile.md`. The rename before it:
`2026-12-06-rename-xpreproc.md`.

| Was | Is |
|---|---|
| repository `westerberg-lab-be/wl-xpreproc` | `westerberg-lab-be/wl-xsavefile` (renamed on GitHub after the merge; the old address redirects) |
| distribution and `wl.yaml` slug `wl-xpreproc` | `wl-xsavefile` |
| import `wl_xpreproc` | `wl_xsavefile` |
| command `wlxpp` | `wlxsf` |
| DataJoint prefix `wlxpp_` (also `wlxpp_demo_`, `wlxpp_canonical_`) | `wlxsf_` |
| environment `WLXPP_*` | `WLXSF_*` |
| `/etc/wlxpp`, `/var/lib/wlxpp`, `/opt/wlxpp` | the same with `wlxsf` |
| `.wlxpp-archive-share`, `.wlxpp-archive-complete`, `.wl-xpreproc-built` | `.wlxsf-archive-share`, `.wlxsf-archive-complete`, `.wl-xsavefile-built` |
| `pipeline.name`, the NWB session description, the daily report's title, synthetic files' program name | `wl-xsavefile` |
| `/processing/wl_xpreproc/file_identity` in an NWB file | `/processing/wl_xsavefile/file_identity`: layout 4 |

## What keeps the old name

- **`commits.wl_xpreproc`** in `GET /behaviour/results` and its column `commit_wl_xpreproc`: they change once, together
  with wl-xgameover's name.
- **NWB layouts 1 to 3**: their declarations, their readers (`read_layouts/v1.py` to `v3.py`) and their frozen files.
- **Dated specs, plans and handoffs**, the older entries of `CHECKPOINT.md` and `learnings.md`, the published saccade
  fixtures, and text tied to an old commit.
- **Names inside other repositories**, and words quoted from them. The rename of 2026-12-06 had changed nine such
  quotations; they say again what was written (`docs/learnings.md`).
- **The local cache folders** (`~/.cache/wl-preproc-*`), the host kind `preproc`, and the session folder's names.

## Layout 4

Layout 3's file with the identity under the new label. The reader looks under both labels
(`nwb/layout.py::identity_path` is the one place that has them). It refuses a file with both, and a number under the
other layouts' label. Every earlier frozen file, built today, differs from what it was only in the label, the number and
the texts that name the package, and the two frozen files of one session (v3's `xeyes`, v4's `xeyes-relabelled`)
differ in nothing else (`tests/schema/test_nwb_frozen_rebuild.py`).

`feat/eye-maps-per-rerun` claims layout 3 and becomes layout 6 when it merges (rewards and tokens take 5).

## The aliases

**Both were removed on 2026-12-25**, when wl-orchestrator said that no project's `main` used either. What follows was true
until then.

`wl_xpreproc` and `wl_preproc` are packages of one file each. Each warns once, about itself, and hands back
`wl_xsavefile`'s own modules, never a second copy (`tests/test_rename_shim.py`). An alias goes when wl-orchestrator says
so. The command, the prefix, the environment and the markers have none.

**An alias covers imports and nothing else.** It does not cover reading this package's source by its folder, nor a
stand-in put in `sys.modules` under an old name, which the real modules never look up. wl-xcon's tests do both: of
its 52 test files that use this package, run on `db4b43e7`, 29 tests failed. So wl-xcon lands a change that accepts both names first,
and this merge waits for its word.

On their mains on 2026-12-24, wl-xcon uses both names, wl-phantom `wl_xpreproc`, and the tests of wl-xeval and wl-xonline
find this checkout by the file `wl_preproc/__init__.py`.

## Moving a machine over

Nothing real is deployed, and the database is rebuilt, never migrated. On a host that ran the old name:
- uninstall `wl-xpreproc`, then install the package (`pip install -e .`), so `wlxsf` exists. Left installed, the old
  distribution can answer `import wl_xpreproc` with the old code instead of the alias;
- rename the environment variables, and move `/etc/wlxpp/responder.env` to `/etc/wlxsf/responder.env`;
- mark the archive share again with `.wlxsf-archive-share`, and archive any test session again, since its
  `.wlxpp-archive-complete` is no longer looked for;
- the old `wlxpp_` schemas are left behind, never read;
- the behaviour job's environments are built again by themselves.

## After the merge

1. Rename the repository on GitHub, and set each checkout's remote.
2. Move the checkout to `~/GitHub/wl-xsavefile` and run `git worktree repair` with every worktree's path, while no
   session is mid-task; reinstall the virtual environments, the old distribution uninstalled first.
3. Send wl-orchestrator the merge commit for its registry, with both old names as aliases.
4. Tell wl.works (its amendment is written), wl-xcon (for wl-xeval and wl-xonline too), wl-xeyes and wl-sync (for
   wl-phantom).
