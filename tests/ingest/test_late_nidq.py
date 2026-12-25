"""What happens today to SpikeGLX's NI file when it arrives late (design spec `2026-12-23-ni-checks-design.md`
section 4). Before landing a declared SpikeGLX is waited for. After landing nothing looks for it again: taking it in
then is a later piece, and these tests change with it."""

from __future__ import annotations

import datetime
import shutil

import pytest

from tests.identities import new_animal, new_serial
from wl_xsavefile.contracts.paths import SessionLayout

AT = datetime.datetime(2026, 12, 23, 11, 30, tzinfo=datetime.UTC)


class Late:
    """A generated session whose NI files are held back; its manifest says the rig recorded it."""

    def __init__(self, root, aside, prefix, *, declared: bool, probes: bool):
        from wl_xsavefile.contracts.manifest import SessionManifest
        from wl_xsavefile.ingest import landing
        from wl_xsavefile.synth.recipe import CI_RECIPE, SessionRecipe
        from wl_xsavefile.synth.session import generate_session, write_done_marker

        recipe = SessionRecipe.model_validate({
            **CI_RECIPE.model_dump(), "systems": ["syncbox", "spikeglx"], "runs": True,
            "subject": new_animal().subject, "probe_serial": new_serial()})
        generate_session(root, recipe)
        self.root, self.aside, self.prefix = root, aside, prefix
        self.layout = SessionLayout(root, recipe.session_id)
        self.spikeglx = self.layout.system_dir("spikeglx")
        shutil.copytree(self.spikeglx, aside)
        if probes:
            for path in self.spikeglx.glob("*.nidq.*"):
                path.unlink()
            write_done_marker(self.spikeglx, "spikeglx", AT)
        else:
            shutil.rmtree(self.spikeglx)
        manifest = SessionManifest.from_yaml(self.layout.manifest_path.read_text(encoding="utf-8"))
        self.layout.manifest_path.write_text(manifest.model_copy(update={
            "synthetic": False, "expected_systems": ["syncbox", "spikeglx"] if declared else ["syncbox"],
        }).to_yaml(), encoding="utf-8")
        self.key = landing.manifest_session_key(manifest)

    def scan(self):
        from wl_xsavefile.ingest.watcher import scan_once

        return scan_once(self.root, prefix=self.prefix).outcomes[str(self.layout.dir)]

    def run(self):
        from tests.positions import passed
        from wl_xsavefile import daemon

        passed(daemon, self.prefix, self.key)

    def arrive(self):
        shutil.rmtree(self.spikeglx, ignore_errors=True)
        shutil.copytree(self.aside, self.spikeglx)

    def seen(self) -> tuple[int, bool]:
        """How many NI files are placed, and whether the listing says none was found."""
        from wl_xsavefile.listing.entry import session_entry
        from wl_xsavefile.schema import core

        return (len(core.Segment & self.key & {"system": "spikeglx"}),
                "nidq_missing" in [flag["code"] for flag in session_entry(self.key)["flags"]])


@pytest.fixture
def late(tmp_path, dj_conn, prefix):
    """Makes one `Late` session; it is deleted afterwards."""
    from wl_xsavefile import daemon
    from wl_xsavefile.schema import pipeline

    daemon.activate_all(prefix=prefix)
    made = []

    def make(**how):
        root = tmp_path / "root"
        root.mkdir()
        made.append(Late(root, tmp_path / "aside", prefix, **how))
        return made[-1]

    yield make
    for session in made:
        (pipeline.Session & session.key).delete(prompt=False)


@pytest.mark.parametrize("probes", [False, True], ids=["no folder", "a folder with no NI file"])
def test_after_landing_nothing_looks_for_it_again(late, probes):
    from wl_xsavefile.ingest.watcher import Outcome

    session = late(declared=probes, probes=probes)
    assert session.scan() is Outcome.INGESTED
    session.run()
    assert session.seen() == (0, True)
    session.arrive()
    assert session.scan() is Outcome.ALREADY
    session.run()
    assert session.seen() == (0, True)


def test_before_landing_a_declared_spikeglx_is_waited_for(late):
    from wl_xsavefile.ingest import landing
    from wl_xsavefile.ingest.watcher import Outcome

    session = late(declared=True, probes=False)
    assert session.scan() is not Outcome.INGESTED
    assert not landing.already_ingested(session.key, prefix=session.prefix)
    session.arrive()
    assert session.scan() is Outcome.INGESTED
    session.run()
    assert session.seen() == (1, False)
