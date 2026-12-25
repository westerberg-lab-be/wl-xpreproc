"""An `xeyes` session timed in the database (design spec
2026-12-19-xeyes-reader-design.md section 7, and section 15.4's rate warning).

Each piece is placed by its barcodes, under the sync box's or the NI's clock,
and never by an analog copy. A refused piece is a rejected segment in its
words. A fitted rate more than 1000 ppm from `live.json`'s is a note, never a
refusal. Every session here is generated, hand-landed and taken through one
daemon pass; the tests without a database come first.
"""

from __future__ import annotations

import json
import os

import pytest

from tests.identities import new_animal, new_serial
from wl_xsavefile.contracts.paths import OPENIRIS_SYSTEM, XEYES_SYSTEM

# Under the NI's clock, as `test_partial_sync_box.py` holds OpenIris: the box
# stops inside the session, so the NI keeps time and its own barcodes place
# the eye tracker, which drifts so its fit finds a rate of its own.
NI_STOP_S = 9.0
NI_DRIFT_PPM = 30.0
# Section 15.4: past `events/rigtiming.py::RIG_CLOCK_DRIFT_LIMIT_PPM`, and well
# within it. At 500 a second over this session a fit resolves about 143 ppm
# (`synth/recipe.py`'s DRIFT_RECIPE note), so 1500 is seen and 18 is not.
RATE_OFF_PPM = 1500.0
RATE_NEAR_PPM = 18.0
# The words a refused piece is refused in, in the session whose extractor is
# made to refuse.
REFUSED_WORDS = "x"


def _write_xeyes_session(root, recipe=None):
    """A session folder holding only the synthetic `xeyes/` folder. The session folder."""
    from wl_xsavefile.synth.recipe import RECIPES
    from wl_xsavefile.synth.timeline import build_timeline
    from wl_xsavefile.synth.xeyes import write_xeyes

    recipe = recipe or RECIPES["xeyes"]
    session_dir = root / recipe.session_id
    xeyes = session_dir / XEYES_SYSTEM
    xeyes.mkdir(parents=True)
    write_xeyes(xeyes, recipe, build_timeline(recipe), drift_ppm=recipe.drift_ppm)
    return session_dir


# --- Without a database -------------------------------------------------------------------------------------------


def test_placement_inputs_change_when_live_bin_changes(tmp_path):
    """`bridges.placement_inputs` stats each recording's `live.bin` and `live.json`, never the pieces' virtual
    paths, which no file is named: a changed file is a changed input."""
    from wl_xsavefile.timebase.bridges import placement_inputs

    session_dir = _write_xeyes_session(tmp_path)
    recording = session_dir / XEYES_SYSTEM / "1"
    before = placement_inputs(session_dir)
    with (recording / "live.bin").open("ab") as live:
        live.write(b"\0")
    after_bin = placement_inputs(session_dir)
    assert after_bin != before
    status = (recording / "live.json").stat()
    os.utime(recording / "live.json", ns=(status.st_atime_ns, status.st_mtime_ns + 1_000_000_000))
    assert placement_inputs(session_dir) != after_bin


def test_a_piece_that_contradicts_itself_is_refused_in_its_words_with_no_scan(tmp_path):
    """A refused piece gets no `RecordingScan`: it is listed apart, with wl-xeyes' words as the reader gave
    them, and `scan_system` gives the scans alone."""
    import math

    from wl_xsavefile.eye.xeyes import open_recording
    from wl_xsavefile.synth.recipe import RECIPES
    from wl_xsavefile.timebase.segments import RefusedPiece, scan_system, scan_system_and_refusals

    # A good mark with no number beside it: a mark and its number disagree.
    recipe = RECIPES["xeyes"].model_copy(update={"xeyes_edits": (("left_fine_x", 10, 11, math.nan),)})
    session_dir = _write_xeyes_session(tmp_path, recipe)
    xeyes = session_dir / XEYES_SYSTEM
    with pytest.raises(ValueError) as raised:
        open_recording(xeyes / "1").pieces()[0].offsets()
    scans, refused = scan_system_and_refusals(XEYES_SYSTEM, xeyes)
    assert scans == [] and refused == [RefusedPiece(xeyes / "1" / "0", str(raised.value))]
    assert "a mark and its number disagree" in refused[0].words
    assert scan_system(XEYES_SYSTEM, xeyes) == []


def test_an_unreadable_recording_is_refused_in_its_words(tmp_path):
    """Task 4's ruling: a recording that cannot be read is listed as `<n>/0`, and its extractor raises
    `XeyesUnreadable`; that is a refused piece too, never an error of the stage."""
    from wl_xsavefile.timebase.segments import scan_system_and_refusals

    session_dir = _write_xeyes_session(tmp_path)
    live_json = session_dir / XEYES_SYSTEM / "1" / "live.json"
    about = json.loads(live_json.read_text(encoding="utf-8"))
    live_json.write_text(json.dumps({**about, "version": 99}), encoding="utf-8")
    scans, refused = scan_system_and_refusals(XEYES_SYSTEM, session_dir / XEYES_SYSTEM)
    assert scans == [] and [piece.path.relative_to(session_dir / XEYES_SYSTEM).as_posix() for piece in refused] == [
        "1/0"]
    assert "version 99" in refused[0].words


def test_only_xeyes_pieces_are_refused_apart(tmp_path, monkeypatch):
    """Every other system's reader error is the stage's, as it was: nothing is caught for it."""
    from wl_xsavefile.eye.xeyes import PieceRefused
    from wl_xsavefile.timebase import extract
    from wl_xsavefile.timebase.segments import scan_system_and_refusals

    eye = tmp_path / OPENIRIS_SYSTEM
    eye.mkdir()
    (eye / "s.txt").write_text("", encoding="utf-8")

    def refuses(path):
        raise PieceRefused(REFUSED_WORDS)

    monkeypatch.setitem(extract.EXTRACTORS, OPENIRIS_SYSTEM, refuses)
    with pytest.raises(PieceRefused):
        scan_system_and_refusals(OPENIRIS_SYSTEM, eye)


# --- Through the daemon -------------------------------------------------------------------------------------------


class _Landed(dict):
    report: dict

    def recipe(self, name):
        return self[name][0]

    def truth(self, name):
        return self[name][1]

    def key(self, name):
        return self[name][2]

    def session_dir(self, name):
        return self[name][3]


@pytest.fixture(scope="module")
def landed(dj_conn, prefix, tmp_path_factory):
    """Each session by name, `(recipe, truth, key, session_dir)`, after one daemon pass:

    - `xeyes` and `xeyes-1000`, the recipes as they are, under the sync box's clock;
    - `ni`, the NI with a sync box that stops at `NI_STOP_S` and the eye tracker drifting `NI_DRIFT_PPM`;
    - `dead_ni_line`, the same with the NI's barcode line dead, so no barcode places the piece;
    - `refused`, `xeyes` with its extractor made to refuse the piece in `REFUSED_WORDS`;
    - `rate_off` and `rate_near`, `xeyes` with the eye tracker drifting `RATE_OFF_PPM` and `RATE_NEAR_PPM`, and
      `rate_near`'s recording not closed, so its recording has a note;
    - `lab`, lab time with the eye tracker.

    Deleted afterwards."""
    from wl_xsavefile import daemon
    from wl_xsavefile.eye.xeyes import PieceRefused
    from wl_xsavefile.schema import pipeline
    from wl_xsavefile.synth.recipe import LAB_TIME_RECIPE, NI_CLOCK_RECIPE, RECIPES
    from wl_xsavefile.synth.session import generate_session
    from wl_xsavefile.timebase import extract

    from tests.schema.test_eye_populate import _land
    from tests.schema.test_partial_sync_box import _clear_the_ni_barcode_line

    daemon.activate_all(prefix=prefix)
    serial = new_serial()
    sessions = _Landed()
    ni = {"systems": ("syncbox", "spikeglx", XEYES_SYSTEM), "syncbox_stop_s": NI_STOP_S,
          "system_drift_ppm": ((XEYES_SYSTEM, NI_DRIFT_PPM),)}

    def land(name: str, base, **update):
        session = new_animal().session()
        recipe = base.model_copy(update={"subject": session.subject, "session_id": session.session_id,
                                         "probe_serial": serial, **update})
        root = tmp_path_factory.mktemp(name)
        truth = generate_session(root, recipe)
        session_dir = root / recipe.session_id
        if name == "dead_ni_line":
            _clear_the_ni_barcode_line(session_dir)
        if name == "rate_near":
            live_json = session_dir / XEYES_SYSTEM / "1" / "live.json"
            about = json.loads(live_json.read_text(encoding="utf-8"))
            live_json.write_text(json.dumps({**about, "closed": None}), encoding="utf-8")
        key = _land(root, recipe, session.session_datetime, acquisition_systems=recipe.systems)
        sessions[name] = (recipe, truth, key, session_dir)

    land("xeyes", RECIPES["xeyes"])
    land("xeyes-1000", RECIPES["xeyes-1000"])
    land("ni", NI_CLOCK_RECIPE, **ni)
    land("dead_ni_line", NI_CLOCK_RECIPE, **ni)
    land("refused", RECIPES["xeyes"])
    land("rate_off", RECIPES["xeyes"], system_drift_ppm=((XEYES_SYSTEM, RATE_OFF_PPM),))
    land("rate_near", RECIPES["xeyes"], system_drift_ppm=((XEYES_SYSTEM, RATE_NEAR_PPM),))
    land("lab", LAB_TIME_RECIPE, systems=(XEYES_SYSTEM,))

    refused_dir = sessions.session_dir("refused")
    extract_xeyes = extract.EXTRACTORS[XEYES_SYSTEM]

    def refusing(path):
        if refused_dir in path.parents:
            raise PieceRefused(REFUSED_WORDS)
        return extract_xeyes(path)

    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(extract.EXTRACTORS, XEYES_SYSTEM, refusing)
        sessions.report = daemon.run_once(prefix=prefix)
    yield sessions
    for _recipe, _truth, key, _session_dir in sessions.values():
        (pipeline.Session & key).delete(prompt=False)


def _fit(key) -> dict:
    from wl_xsavefile.schema import timebase

    return (timebase.SystemTimebase & key & {"system": XEYES_SYSTEM}).fetch1()


def _notes(key, code: str) -> list[dict]:
    from wl_xsavefile.schema import core

    return (core.EyeRecordingNote & key & {"system": XEYES_SYSTEM, "note_code": code}).to_dicts()


def _timing_errors(landed, name: str) -> list[str]:
    """The pass's errors naming this session's animal in the timing stages (the daemon writes
    `f"{table} {key}: {error}"`), or naming no session."""
    subject = landed.key(name)["subject"]
    timing = ("SessionClock", "ClockReference", "SyncBoxSegment", "SystemTimebase", "Segment", "TimingProvenance")
    return [error for error in landed.report["errors"]
            if error.startswith(timing) and (subject in error or "'subject'" not in error)]


@pytest.mark.parametrize("profile", ["xeyes", "xeyes-1000"])
def test_an_xeyes_session_is_placed_by_its_barcodes(landed, profile):
    """Section 7.2: under the sync box's clock the piece is fitted by its barcodes, its rate is `live.json`'s
    `rate_hz`, and its offset carries the recording's start, `PRE_ROLL_S` before session time's, to within one
    image. Its samples are the pulse span, with no holes in a synthetic recording."""
    from wl_xsavefile.schema import core
    from wl_xsavefile.synth.xeyes import PRE_ROLL_S, row_count

    key, recipe = landed.key(profile), landed.recipe(profile)
    assert not _timing_errors(landed, profile)
    seg = (core.Segment & key & {"system": XEYES_SYSTEM}).fetch1()
    fit = _fit(key)
    assert seg["segment_id"] == "1/0" and fit["fit_status"] == "fitted" and fit["time_source"] == "barcode"
    assert fit["nominal_rate_hz"] == recipe.xeyes_rate_hz
    assert abs(seg["offset_s"] - -PRE_ROLL_S) < 1 / recipe.xeyes_rate_hz
    assert seg["n_samples"] == row_count(recipe) and seg["n_frame_gaps"] == 0 and seg["n_barcodes"] > 0
    assert not len(core.RejectedSegment & key & {"system": XEYES_SYSTEM})
    assert not _notes(key, "rate_off")


def test_under_the_ni_an_xeyes_piece_is_fitted_by_the_nis_barcodes(landed):
    """Section 7.2's last line: under the NI's clock `xeyes` is fitted by its barcodes against the NI's own, as
    OpenIris is (`test_partial_sync_box.py`), and its offset carries the true time of its first barcode onto the
    time the NI sampled it, to within one image."""
    from wl_xsavefile.schema import core, timebase
    from wl_xsavefile.synth.spikeglx import SPIKEGLX_PRE_ROLL_S
    from wl_xsavefile.synth.timeline import apply_drift
    from wl_xsavefile.synth.xeyes import PRE_ROLL_S
    from wl_xsavefile.timebase import segments

    key = landed.key("ni")
    assert not _timing_errors(landed, "ni")
    assert (timebase.SessionClock & key).fetch1("source") == "nidq"
    fit = _fit(key)
    assert (fit["fit_status"], fit["time_source"]) == ("fitted", "barcode")
    assert fit["n_barcodes_matched"] > 0
    rate = segments.rate_fit_from_row(fit)
    (scan,) = segments.scan_system(XEYES_SYSTEM, landed.session_dir("ni") / XEYES_SYSTEM)
    first = min(scan.barcodes, key=lambda barcode: barcode.start_us)
    truth_s = dict(landed.truth("ni").barcodes)
    seg = (core.Segment & key & {"system": XEYES_SYSTEM}).fetch1()
    assert seg["segment_id"] == "1/0"
    native_s = apply_drift(truth_s[first.value], NI_DRIFT_PPM) + PRE_ROLL_S
    assert native_s / rate.scale + seg["offset_s"] == pytest.approx(
        truth_s[first.value] + SPIKEGLX_PRE_ROLL_S, abs=1.0 / fit["nominal_rate_hz"])
    assert not len(core.RejectedSegment & key & {"system": XEYES_SYSTEM})


def test_an_xeyes_piece_is_never_placed_by_an_analog_copy(landed):
    """Section 7.3: under the NI, with one eye file, no copy is looked for, whether its barcodes place it or
    not. Where none does, the piece is rejected for the existing reason, never placed by copy."""
    from wl_xsavefile.schema import core, timebase
    from wl_xsavefile.timebase import segments

    for name in ("ni", "dead_ni_line"):
        assert not len(timebase.SystemTimebase.Copy & landed.key(name)), name
    key = landed.key("dead_ni_line")
    assert (timebase.SessionClock & key).fetch1("source") == "nidq"
    assert (_fit(key)["fit_status"], _fit(key)["time_source"]) == ("unfittable", "none")
    assert not len(core.Segment & key & {"system": XEYES_SYSTEM})
    rows = (core.RejectedSegment & key & {"system": XEYES_SYSTEM}).to_dicts()
    assert [(row["file_path"], row["reason"]) for row in rows] == [("1/0", segments.UNFITTED_SYSTEM)]


def test_a_refused_piece_is_a_rejected_segment_in_its_words(landed):
    """The plan's ruling C18: a refused piece has no segment; its rejection is `xeyes_refused`, and its words
    are an `EyeRecordingNote` `piece_refused` where the piece is."""
    from wl_xsavefile.schema import core
    from wl_xsavefile.timebase import segments

    key = landed.key("refused")
    assert not _timing_errors(landed, "refused")
    assert not len(core.Segment & key & {"system": XEYES_SYSTEM})
    rows = (core.RejectedSegment & key & {"system": XEYES_SYSTEM}).to_dicts()
    assert [(row["file_path"], row["reason"]) for row in rows] == [("1/0", segments.XEYES_REFUSED)]
    assert segments.XEYES_REFUSED in segments.REJECTION_REASONS
    assert [(note["note_where"], note["note_text"]) for note in _notes(key, "piece_refused")] == [
        ("1/0", REFUSED_WORDS)]


def test_a_session_whose_pieces_are_all_refused_states_live_jsons_rate(landed):
    """With no piece accepted, `SystemTimebase` is unfittable, never `no_recording` (the recording is there,
    and `Segment` must still name its refusal), and its nominal rate is the first recording's `live.json`
    `rate_hz`."""
    key = landed.key("refused")
    about = json.loads((landed.session_dir("refused") / XEYES_SYSTEM / "1" / "live.json").read_text("utf-8"))
    fit = _fit(key)
    assert fit["fit_status"] == "unfittable"
    assert fit["nominal_rate_hz"] == about["rate_hz"] == landed.recipe("refused").xeyes_rate_hz
    assert (fit["fitted_rate_hz"], fit["drift_ppm"]) == (None, None)


def test_a_lab_time_session_with_xeyes_is_held_at_tier_d(landed):
    """`timebase/clock.py::unplaced_devices`: lab time places no system, so the eye tracker's piece is left
    out and named, and holds the session at tier D until part 4c."""
    from wl_xsavefile.schema import core, timebase
    from wl_xsavefile.timebase import segments

    key = landed.key("lab")
    assert not _timing_errors(landed, "lab")
    assert (timebase.SessionClock & key).fetch1("source") == "lab"
    rows = (core.RejectedSegment & key).to_dicts()
    assert [(row["system"], row["file_path"], row["reason"]) for row in rows] == [
        (XEYES_SYSTEM, "1/0", segments.NOT_ON_LAB_TIME)]
    assert (timebase.TimingProvenance & key).fetch1("tier") == "D"
    assert (timebase.SessionClock & key).fetch1("reason").startswith(
        f"tier D until part 4c places its devices ({XEYES_SYSTEM}) on lab time; ")


def test_a_fitted_rate_off_by_more_than_1000_ppm_is_a_note_not_a_refusal(landed):
    """Section 15.4: the fit stands, and one note, where `""`, says both rates and how far apart they are."""
    from wl_xsavefile.schema import core

    key = landed.key("rate_off")
    assert not _timing_errors(landed, "rate_off")
    fit = _fit(key)
    assert fit["fit_status"] == "fitted" and fit["drift_ppm"] == pytest.approx(RATE_OFF_PPM, abs=200)
    assert len(core.Segment & key & {"system": XEYES_SYSTEM}) == 1
    (note,) = _notes(key, "rate_off")
    assert note["note_where"] == ""
    for said in (f"{fit['nominal_rate_hz']:g}", f"{fit['fitted_rate_hz']:.3f}", f"{fit['drift_ppm']:+.0f} ppm"):
        assert said in note["note_text"], said


def test_a_fitted_rate_within_1000_ppm_has_no_note(landed):
    key = landed.key("rate_near")
    fit = _fit(key)
    assert fit["fit_status"] == "fitted" and abs(fit["drift_ppm"]) < 1000
    assert not _notes(key, "rate_off")


def test_a_scanned_recordings_notes_are_stored(landed):
    """`Segment.make` stores each note of a recording whose pieces it scanned (here, a recording not closed),
    where its reader says, beside the piece's segment."""
    from wl_xsavefile.schema import core

    key = landed.key("rate_near")
    assert len(core.Segment & key & {"system": XEYES_SYSTEM}) == 1
    assert [note["note_where"] for note in _notes(key, "not_closed")] == ["recording 1"]
