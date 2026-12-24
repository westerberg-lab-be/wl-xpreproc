"""A nidq file that arrives after its session landed (design spec `2026-12-23-ni-checks-design.md` section 4): nothing
looks for it again, and `wlxpp add-nidq` adds it."""

from __future__ import annotations

import datetime
import shutil

import pytest

from tests.identities import new_animal, new_serial
from wl_xpreproc.contracts.paths import SessionLayout

AT = datetime.datetime(2026, 12, 23, 11, 30, tzinfo=datetime.UTC)
WHO = {"actor": "Adding Person", "reason": "the copy was late", "now": AT}


def _manifest(layout):
    from wl_xpreproc.contracts.manifest import SessionManifest

    return SessionManifest.from_yaml(layout.manifest_path.read_text(encoding="utf-8"))


class Late:
    """A generated session whose NI files are held back: landed and timed without them, as the rig's own."""

    def __init__(self, root, aside, prefix, *, declared: bool, probes: bool = False, recipe=None):
        from wl_xpreproc.ingest import landing
        from wl_xpreproc.synth.recipe import CI_RECIPE, SessionRecipe
        from wl_xpreproc.synth.session import generate_session

        recipe = recipe or SessionRecipe.model_validate({**CI_RECIPE.model_dump(), "systems": ["syncbox", "spikeglx"],
                                                         "runs": True})
        recipe = recipe.model_copy(update={"subject": new_animal().subject, "probe_serial": new_serial()})
        generate_session(root, recipe)
        self.root, self.prefix, self.aside = root, prefix, aside
        self.layout = SessionLayout(root, recipe.session_id)
        self.spikeglx = self.layout.system_dir("spikeglx")
        shutil.copytree(self.spikeglx, aside)
        if probes:
            for path in self.spikeglx.glob("*.nidq.*"):
                path.unlink()
            self.mark()
        else:
            shutil.rmtree(self.spikeglx)
        manifest = _manifest(self.layout)
        self.layout.manifest_path.write_text(manifest.model_copy(update={
            "synthetic": False, "expected_systems": ["syncbox", "spikeglx"] if declared else ["syncbox"],
        }).to_yaml(), encoding="utf-8")
        self.key = landing.manifest_session_key(manifest)

    def mark(self):
        from wl_xpreproc.synth.session import write_done_marker

        write_done_marker(self.spikeglx, "spikeglx", AT)

    def scan(self):
        from wl_xpreproc.ingest.watcher import scan_once

        return scan_once(self.root, prefix=self.prefix).outcomes[str(self.layout.dir)]

    def run(self):
        from tests.positions import passed
        from wl_xpreproc import daemon

        passed(daemon, self.prefix, self.key)

    def arrive(self):
        shutil.rmtree(self.spikeglx, ignore_errors=True)
        shutil.copytree(self.aside, self.spikeglx)

    def add(self):
        from wl_xpreproc.ingest.late_nidq import add_nidq

        return add_nidq(self.layout.dir, prefix=self.prefix, **WHO)

    def flags(self):
        from wl_xpreproc.listing.entry import session_entry
        from wl_xpreproc.timebase.ni_checks import CODES

        return [flag["code"] for flag in session_entry(self.key)["flags"] if flag["code"] in CODES]

    def segments(self):
        from wl_xpreproc.schema import core

        return len(core.Segment & self.key & {"system": "spikeglx"})

    def refused(self) -> str:
        from wl_xpreproc.ingest.without import Refused

        with pytest.raises(Refused) as caught:
            self.add()
        return str(caught.value)

    def delete(self):
        from wl_xpreproc.schema import ingest, pipeline

        (pipeline.Session & self.key).delete(prompt=False)
        for table in (ingest.LandedWithout, ingest.LateNidq):
            (table & self.key).delete(prompt=False)


@pytest.fixture
def late(tmp_path, dj_conn, prefix):
    """Makes one `Late` session; it is deleted afterwards."""
    from wl_xpreproc import daemon

    daemon.activate_all(prefix=prefix)
    made = []

    def make(**how):
        root = tmp_path / f"root{len(made)}"
        root.mkdir()
        made.append(Late(root, tmp_path / f"aside{len(made)}", prefix, **how))
        return made[-1]

    yield make
    for session in made:
        session.delete()


def _archived(key) -> None:
    from wl_xpreproc.schema import archive

    archive.ArchiveArtifact.insert1({
        **key, "archive_host": "h", "archive_share": "s", "archive_path": f"{key['subject']}/a.zarr", "codec": "c",
        "clevel": 1, "compressed_bytes": 1, "manifest_digest": "d", "compressed_at": AT.replace(tzinfo=None)})


@pytest.mark.parametrize("probes", [False, True], ids=["no folder", "a folder with no NI file"])
def test_a_late_file_is_not_seen_until_it_is_added(late, probes):
    from wl_xpreproc.ingest.watcher import Outcome
    from wl_xpreproc.schema import archive, core, coverage, ingest, timebase

    session = late(declared=probes, probes=probes)
    assert session.scan() is Outcome.INGESTED
    session.run()
    tier = (timebase.TimingProvenance & session.key).fetch1("tier")
    assert session.flags() == ["nidq_missing"]
    assert "no NI file" in session.refused()

    # What happens today: the file is there, and neither the watcher nor the daemon looks.
    session.arrive()
    assert session.scan() is Outcome.ALREADY
    session.run()
    assert (session.segments(), session.flags()) == (0, ["nidq_missing"])

    _archived(session.key)
    added = session.add()
    assert added.tier == (timebase.TimingProvenance & session.key).fetch1("tier") != "D"
    assert (tier, added.tier) == ("D" if probes else "B", "A")
    assert session.segments() == 1 and "nidq_missing" not in session.flags()
    assert not len(archive.ArchiveArtifact & session.key), "an archive made without the file must not free scratch"
    row = (ingest.LateNidq & session.key).fetch1()
    assert (row["actor"], row["reason"], row["landed_without"]) == (WHO["actor"], WHO["reason"], None)
    assert (ingest.Ingestion & session.key).fetch1("topology")["spikeglx"] == "present"
    # A second time finishes nothing new, and the daemon goes on with it.
    assert session.add().tier == added.tier and len(ingest.LateNidq & session.key) == 1
    session.run()
    assert "nidq_missing" not in session.flags()
    assert len(coverage.RunCoverage & session.key & {"system": "spikeglx"}) == len(core.Run & session.key) > 0


def test_a_session_landed_without_spikeglx_takes_it_back(late, capsys):
    from wl_xpreproc.cli.main import main
    from wl_xpreproc.ingest import landing
    from wl_xpreproc.ingest.watcher import Outcome
    from wl_xpreproc.ingest.without import land_without
    from wl_xpreproc.schema import ingest

    session = late(declared=True)
    assert session.scan() is not Outcome.INGESTED
    assert land_without(session.layout.dir, "spikeglx", actor="Landing Person", reason="gave up", prefix=session.prefix,
                        now=AT) is Outcome.INGESTED
    session.run()
    assert session.flags() == ["nidq_missing"]
    command = ["add-nidq", "--session", str(session.layout.dir), "--actor", "A", "--reason", "r", "--prefix",
               session.prefix]
    assert main(command) == 1 and "refusing: there is no NI file" in capsys.readouterr().out
    session.arrive()
    assert main(command) == 0 and "timing tier A" in capsys.readouterr().out
    assert landing.waived_systems(session.key, prefix=session.prefix) == frozenset()
    kept = (ingest.LateNidq & session.key).fetch1("landed_without")
    assert "Landing Person" in kept and "gave up" in kept
    assert "nidq_missing" not in session.flags()


def test_what_it_refuses(late):
    from wl_xpreproc.contracts.paths import DONE_MARKER_FILENAME
    from wl_xpreproc.ingest.watcher import Outcome
    from wl_xpreproc.schema import core, ingest

    session = late(declared=False)
    session.arrive()
    assert "not landed" in session.refused()
    shutil.rmtree(session.spikeglx)
    assert session.scan() is Outcome.INGESTED
    session.arrive()
    (nidq,) = session.spikeglx.glob("*.nidq.bin")
    whole = nidq.read_bytes()
    nidq.write_bytes(whole[:-2])
    assert "size" in session.refused()
    nidq.write_bytes(whole)
    done = session.spikeglx / DONE_MARKER_FILENAME
    text = done.read_text(encoding="utf-8")
    done.unlink()
    assert "DONE" in session.refused()
    done.write_text("", encoding="utf-8")
    assert "DONE" in session.refused()
    done.write_text(text, encoding="utf-8")
    assert not len(ingest.LateNidq & session.key) and not len(core.AcquisitionSystem & session.key
                                                             & {"system": "spikeglx"})
    # Not timed yet: it is added, and the daemon times all of it at once.
    assert session.add().tier is None
    session.run()
    assert session.segments() == 1 and "nidq_missing" not in session.flags()


def test_a_session_that_has_its_nidq_is_left_alone(late):
    session = late(declared=False)
    session.arrive()
    assert str(session.scan()) == "ingested"
    session.run()
    assert "already" in session.refused()


def test_a_session_on_lab_time_is_refused(late):
    from wl_xpreproc.schema import timebase

    session = late(declared=False)
    session.scan()
    session.run()
    timebase.SessionClock.update1({**session.key, "source": "lab"})
    session.arrive()
    assert "lab time" in session.refused()


def test_a_session_with_an_accepted_request_is_refused(late):
    from tests.positions import job
    from wl_xpreproc.responder.jobs import accept

    session = late(declared=False)
    session.scan()
    session.run()
    accept(job(session.key, f"{session.key['subject']}-late", 1), prefix=session.prefix)
    session.arrive()
    assert "request" in session.refused()
