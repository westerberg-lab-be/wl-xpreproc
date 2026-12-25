# wl-xeyes recordings, version 1, for the xeyes reader

Each folder holds a recording as wl-xeyes wrote it, copied byte for byte. The reader tests read them
as wl-xeyes wrote them, and never edit them to fit: the record is what the format means. They are the
test files of wl-xeyes' `xeyes-files` format at version 1, which it froze on 2026-12-21; the reader
accepts version 1 and no other.

Source: wl-xeyes commit `7660a049f72deb92f1192e6775c30e1d0941f5c9`, taken with `git archive` from the
commit itself (not from a working tree), its `tests/golden/files-v1/` and `tests/golden/deeper-v1/`.
**The commit is the pin.** wl-xeyes' generator does not write the same bytes twice (recording ids, lab
times and the patches kept differ, its XY-088), so a golden made again is another golden.

| folder here | from, in wl-xeyes |
|---|---|
| `v1/files/1000/xeyes/`, `v1/files/500/xeyes/` | `tests/golden/files-v1/1000/xeyes/`, `.../500/xeyes/`: one recording each, at 1000 and 500 rows a second |
| `v1/files/killed/xeyes/` | `.../killed/xeyes/`: two recordings, the first cut short by a kill (signal 9) |
| `v1/files/pieces/xeyes/` | `.../pieces/xeyes/`: recording 1 with a count that starts over (two pieces of 2.2 s) and rows whose barcode is unknown; recording 2 of 2.2 s, with wl-xcon's `session_over` |
| `v1/files/absent/xeyes/` | `.../absent/xeyes/`: 11 s with no image from either camera, one `absent` |
| `v1/files/missed/xeyes/` | `.../missed/xeyes/`: recording 1 with a trigger both cameras missed and one the left alone did; recording 2 with the right camera's clock set back (`camera_clock_set`) |
| `v1/files/what.json` | `tests/golden/files-v1/what.json`: what the simulation put in each file |
| `v1/deeper/xeyes/` | `tests/golden/deeper-v1/session/xeyes/`: one recording, with the `DONE` and `recordings.json` of a finished session |
| `v1/deeper/what.json` | `tests/golden/deeper-v1/what.json` |

Left out: every `storage/` folder (video and patches). Nothing here reads video or patches
(spec section 3, non-goals).

`v1/files/` has no `DONE` and no `recordings.json`; `v1/deeper/xeyes/` has both.

`v1/deeper/xeyes/recordings.json` names a macOS temporary folder (`/private/var/folders/...`) as its
`session_folder` and `storage.root`. It names no person; the spec accepts it as written. Every other
text file was read through before it was committed (2026-12-23): none names a person, a home folder or
a host.

`*.bin` is git-ignored here; `.gitignore` excepts `tests/fixtures/xeyes/**/*.bin` so these are
committed.
