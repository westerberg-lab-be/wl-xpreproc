# wl-xeyes recordings, version 0, for the xeyes reader

Each folder holds a recording as wl-xeyes wrote it, copied byte for byte. The reader tests read them
as wl-xeyes wrote them, and never edit them to fit: the record is what the format means. They are the
test files of wl-xeyes' version-0 `xeyes-files` format; the reader accepts version 0 until wl-xeyes'
version-1 goldens replace them, then version 1 only.

Source: wl-xeyes commit `176af7ced526856ef5a28cbd8c8d86a5fcfc27ce`, taken with `git archive` from the
commit itself (not from a working tree), its `tests/golden/files-v1/` and `tests/golden/deeper-v1/`.

| folder here | from, in wl-xeyes |
|---|---|
| `v0/files/1000/xeyes/`, `v0/files/500/xeyes/` | `tests/golden/files-v1/1000/xeyes/`, `.../500/xeyes/`: one recording each, at 1000 and 500 rows a second |
| `v0/files/killed/xeyes/` | `tests/golden/files-v1/killed/xeyes/`: two recordings, the first cut short by a kill (signal 9) |
| `v0/files/what.json` | `tests/golden/files-v1/what.json`: what the simulation put in each file |
| `v0/deeper/xeyes/` | `tests/golden/deeper-v1/session/xeyes/`: one recording, with the `DONE` and `recordings.json` of a finished session |
| `v0/deeper/what.json` | `tests/golden/deeper-v1/what.json` |

Left out: every `storage/` folder (video and patches). Nothing here reads video or patches
(spec section 3, non-goals).

`v0/files/` has no `DONE` and no `recordings.json`; `v0/deeper/xeyes/` has both.

`v0/deeper/xeyes/recordings.json` names a macOS temporary folder (`/private/var/folders/...`) as its
`session_folder` and `storage.root`. It names no person; the spec accepts it as written. Every other
text file was read through before it was committed (2026-12-19): none names a person or a home folder.

`*.bin` is git-ignored here; `.gitignore` excepts `tests/fixtures/xeyes/**/*.bin` so these are
committed.
