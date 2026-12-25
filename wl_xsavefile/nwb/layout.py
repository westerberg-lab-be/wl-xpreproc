"""The layout number this code writes, and where a file keeps it (design spec
`2026-12-08-nwb-reader-design.md` sections 2 and 4).

A layout number describes the whole file as the builder writes it: any change
to what the builder writes, in shape or in meaning, is a new number, and the
reader (`read.py`) keeps a frozen branch for every number ever written. This
module imports nothing, so the reader can read it without the writer's
libraries."""

#: The layout the builder writes.
LAYOUT = 6

#: The one-row table that carries the layout number and the file's identity.
IDENTITY_TABLE = "file_identity"


def identity_module(layout: int) -> str:
    """The processing module that holds a file's identity, this package's name
    as the layout has it: wl-xpreproc's in layouts 1 to 3, wl-xsavefile's from
    layout 4 on (the rename of 2026-12-24)."""
    return "wl_xpreproc" if layout < 4 else "wl_xsavefile"


def identity_path(layout: int) -> str:
    """The identity table's path in a file of `layout`."""
    return f"/processing/{identity_module(layout)}/{IDENTITY_TABLE}"


#: Where the builder writes it, and every path a file may have it under, the newest first.
IDENTITY_MODULE = identity_module(LAYOUT)
IDENTITY_PATH = identity_path(LAYOUT)
IDENTITY_PATHS = tuple(dict.fromkeys(identity_path(number) for number in range(LAYOUT, 0, -1)))
