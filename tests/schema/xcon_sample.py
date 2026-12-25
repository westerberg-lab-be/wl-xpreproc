"""A session wl-xcon made as a sample, landed whole as it was written and built
into its file: what `test_xcon_token_sample.py` and
`test_xcon_popout_sample.py` read."""

from __future__ import annotations

import contextlib
import shutil
from pathlib import Path

import pytest

SAMPLES = Path(__file__).resolve().parents[1] / "fixtures" / "xcon"


@contextlib.contextmanager
def built_sample(prefix, tmp_path_factory, sample: str, session_id: str):
    """The sample's session folder copied whole into a landing root, scanned,
    passed, and built over montage 0: its key and its `BuildResult`. Deleted
    on leaving, so no later module's reads meet it, nor another sample of the
    same animal on the same day."""
    from tests.schema.frozen_cases import kiosk_canonical
    from wl_xsavefile import daemon
    from wl_xsavefile.contracts.paths import SessionLayout
    from wl_xsavefile.ingest import watcher
    from wl_xsavefile.ingest.watcher import Outcome, scan_once
    from wl_xsavefile.nwb.build import build
    from wl_xsavefile.schema import ingest, pipeline

    daemon.activate_all(prefix=prefix)
    root = tmp_path_factory.mktemp(f"xcon-{sample}")
    shutil.copytree(SAMPLES / sample / session_id, root / session_id)
    layout = SessionLayout(root, session_id)
    # As in `test_xcon_manifest_demo.py`: a module fixture runs before the
    # per-test stand-in for this machine's free space.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(watcher, "scratch_headroom", lambda path: (4000, True))
        assert scan_once(root, prefix=prefix).outcomes[str(layout.dir)] is Outcome.INGESTED
    row = (ingest.Ingestion & {"session_dir": str(layout.dir)}).fetch1()
    key = {"subject": row["subject"], "session_datetime": row["session_datetime"]}
    try:
        daemon.run_once(prefix=prefix)
        result = build(kiosk_canonical(daemon, prefix, key, f"xcon-{sample}"), tmp_path_factory.mktemp(f"nwb-{sample}"))
        assert result.status == "written", (result.reason, result.findings)
        yield key, result
    finally:
        (pipeline.Session & key).delete(prompt=False)
