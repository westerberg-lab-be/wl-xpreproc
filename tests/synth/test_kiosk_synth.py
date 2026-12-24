"""The synthetic kiosk session (`synth/kiosk.py`): every later kiosk task's
tests build on it, so these pin the shapes wl-xcon's kiosk writes (its
`docs/pending-wl-preproc-amendments.md`, "What a kiosk's record adds, beside
a rig's", and `wl_xcon/kiosk.py`, at `3cbac978`)."""

from __future__ import annotations

import json

from wl_sync.log import CodeWord, read_log

from wl_xsavefile.contracts.done import DoneMarker, blake3_file
from wl_xsavefile.contracts.events import Escape, Marker, PayloadEvent, SimpleEvent, decode_stream
from wl_xsavefile.contracts.kiosk import KIOSK_DIRNAME
from wl_xsavefile.contracts.manifest import SessionManifest
from wl_xsavefile.synth.kiosk import KIOSK_SPEC, write_kiosk_session


def _rows(path):
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]


def _markers(kiosk):
    """Each marker in the synthetic kiosk, with the folder its files lie in."""
    found = [(kiosk / KIOSK_DIRNAME / "DONE", kiosk / KIOSK_DIRNAME), (kiosk / "syncbox" / "DONE", kiosk / "syncbox")]
    for animal in (*KIOSK_SPEC.animals, KIOSK_SPEC.drinker):
        found.append((kiosk / animal / "xcon" / "DONE", kiosk / animal / "xcon"))
    return found


def _stream(kiosk):
    words = []
    for segment in sorted((kiosk / "syncbox").glob("seg-*.log")):
        _, records = read_log(segment)
        words += [(record.tick_us / 1e6, record.word) for record in records if isinstance(record, CodeWord)]
    return words


def test_the_synthetic_kiosk_has_every_file_its_markers_list(tmp_path):
    kiosk = write_kiosk_session(tmp_path, KIOSK_SPEC)
    assert kiosk == tmp_path / KIOSK_SPEC.session_id
    for marker_path, directory in _markers(kiosk):
        marker = DoneMarker.from_yaml(marker_path.read_text("utf-8"))
        listed = {entry.path: entry for entry in marker.files}
        on_disk = {str(p.relative_to(directory)) for p in directory.rglob("*") if p.is_file() and p != marker_path}
        assert set(listed) == on_disk, marker_path
        for path, entry in listed.items():
            assert blake3_file(directory / path) == entry.blake3
            assert (directory / path).stat().st_size == entry.bytes
    kiosk_marker = DoneMarker.from_yaml((kiosk / KIOSK_DIRNAME / "DONE").read_text("utf-8"))
    assert kiosk_marker.system == "kiosk"
    assert {"session.jsonl", "words.jsonl", "clock.jsonl", "dose_intents.jsonl", "faces/x.png"} <= {
        entry.path for entry in kiosk_marker.files}


def test_each_animal_with_a_lane_has_a_manifest_naming_its_folder(tmp_path):
    kiosk = write_kiosk_session(tmp_path, KIOSK_SPEC)
    for animal in KIOSK_SPEC.animals:
        manifest = SessionManifest.from_yaml((kiosk / animal / "session_manifest.yaml").read_text("utf-8"))
        assert manifest.session_id == KIOSK_SPEC.session_id
        assert manifest.animal_folder == animal
        assert manifest.subject == animal.lower()
        assert manifest.expects_rig_record is True
        assert manifest.expected_systems == ["syncbox"]
        assert {p.name for p in (kiosk / animal / "xcon").iterdir()} == {
            "trials.jsonl", "trial_starts.jsonl", "runs.jsonl", "config.json", "doses.jsonl", "DONE"}
    drinker = kiosk / KIOSK_SPEC.drinker
    assert not (drinker / "session_manifest.yaml").exists()
    assert {p.name for p in (drinker / "xcon").iterdir()} == {"doses.jsonl", "DONE"}
    assert {row["kind"] for row in _rows(drinker / "xcon" / "doses.jsonl")} == {"attributed"}


def test_the_stream_carries_each_trial_number_in_spec_order(tmp_path):
    kiosk = write_kiosk_session(tmp_path, KIOSK_SPEC)
    decoded = decode_stream(_stream(kiosk))
    numbers = [(event.words[0] << 16) | event.words[1] for event in decoded
               if isinstance(event, PayloadEvent) and event.escape is Escape.TRIAL_NUMBER]
    assert numbers == [number for _, number, _, _ in KIOSK_SPEC.trials]
    # left and animal_changed are both strobed TRIAL_ABORT (wl-xcon's codes.py).
    aborts = [event for event in decoded if isinstance(event, SimpleEvent) and event.code == Marker.TRIAL_ABORT]
    assert len(aborts) == sum(1 for *_, outcome in KIOSK_SPEC.trials if outcome in ("left", "animal_changed"))


def test_the_kiosk_words_are_the_stream_word_for_word(tmp_path):
    kiosk = write_kiosk_session(tmp_path, KIOSK_SPEC)
    words = _rows(kiosk / KIOSK_DIRNAME / "words.jsonl")
    assert [row["word"] for row in words] == [word for _, word in _stream(kiosk)]
    # One process before the restart and one after, each counting n from 0.
    for process in (0, 1):
        ns = [row["n"] for row in words if row["process"] == process]
        assert ns == list(range(len(ns))) and ns
    clock = _rows(kiosk / KIOSK_DIRNAME / "clock.jsonl")
    assert [(row["process"], row["kind"]) for row in clock if row["kind"] != "pair"] == [
        (0, "open"), (1, "open"), (1, "close")]


def test_wire_runs_and_blocks_are_session_wide_and_skip_one_each_at_the_restart(tmp_path):
    kiosk = write_kiosk_session(tmp_path, KIOSK_SPEC)
    decoded = decode_stream(_stream(kiosk))
    runs = [event.words[0] for event in decoded if isinstance(event, PayloadEvent) and event.escape is Escape.RUN_START]
    blocks = [event.words[0] for event in decoded
              if isinstance(event, PayloadEvent) and event.escape is Escape.BLOCK_START]
    assert runs == [1, 2, 4, 5]
    assert blocks == [1, 2, 4, 5]
    log = _rows(kiosk / KIOSK_DIRNAME / "session.jsonl")
    numbered = {(row["animal"], row["level"], row["own"]): row["wire"] for row in log if row["kind"] == "numbered"}
    assert numbered == {
        ("monkA", "run", 1): 1, ("monkB", "run", 1): 2, ("monkA", "block", 1): 1, ("monkB", "block", 1): 2,
        ("monkA", "run", 2): 4, ("monkB", "run", 2): 5, ("monkA", "block", 2): 4, ("monkB", "block", 2): 5}
    (restarted,) = [row for row in log if row["kind"] == "restarted"]
    assert restarted["skipped"] == {"run": 3, "block": 3}
    assert [row["kind"] for row in log][0] == "opened" and [row["kind"] for row in log][-1] == "closed"
    assert [row["day"] for row in log if row["kind"] == "lab_day"] == ["2027-03-15"]
    assert [row["animal"] for row in log if row["kind"] == "lane_stopped"] == ["monkB"]


def test_each_lane_line_carries_its_kiosk_fields(tmp_path):
    kiosk = write_kiosk_session(tmp_path, KIOSK_SPEC)
    for animal in KIOSK_SPEC.animals:
        lines = [row for row in _rows(kiosk / animal / "xcon" / "trials.jsonl") if row.get("kind") != "gap"]
        expected = [(number, day, outcome) for who, number, day, outcome in KIOSK_SPEC.trials if who == animal]
        assert [(line["trial_number"], line["lab_day"], line["outcome"]) for line in lines] == expected
        counted = [line["trial_in_animal"] for line in lines if line["outcome"] != "animal_changed"]
        assert counted == list(range(1, len(counted) + 1))
        assert all(line["trial_in_animal"] is None for line in lines if line["outcome"] == "animal_changed")
        assert all(line["subject"] == animal for line in lines)
        for line in lines:
            assert line["identity_source"] in ("camera", "staff_asserted")
            assert (line["asserted_by"] is None) == (line["identity_source"] == "camera")
        starts = _rows(kiosk / animal / "xcon" / "trial_starts.jsonl")
        assert [(row["trial_number"], row["lab_day"]) for row in starts] == [(n, d) for n, d, _ in expected]
        assert all({"at", "at_local"} <= set(row) for row in starts)
    lines = [row for animal in KIOSK_SPEC.animals for row in _rows(kiosk / animal / "xcon" / "trials.jsonl")]
    assert any(line.get("identity_source") == "staff_asserted" for line in lines)


def test_gap_rows_lie_between_an_animals_trials_and_are_no_trials(tmp_path):
    kiosk = write_kiosk_session(tmp_path, KIOSK_SPEC)
    rows = _rows(kiosk / "monkA" / "xcon" / "trials.jsonl")
    gaps = [row for row in rows if row.get("kind") == "gap"]
    assert gaps
    for gap in gaps:
        assert not {"index", "run", "trial_number"} & set(gap)
        position = rows.index(gap)
        assert rows[position + 1]["trial_number"] == gap["before_trial"]
    # Trial 1 (monkA), then monkB's trial 2, then monkA's trial 3.
    assert gaps[0]["after_trial"] == 1 and gaps[0]["before_trial"] == 3 and gaps[0]["others"] == {"monkB": 1}
    crossing = next(gap for gap in gaps if gap["before_trial"] == 5)
    assert crossing["restarts"] == 1 and crossing["lab_days"] == ["2027-03-15"]


def test_no_person_is_named_anywhere(tmp_path):
    """Actors are placeholders (the repository is public)."""
    kiosk = write_kiosk_session(tmp_path, KIOSK_SPEC)
    for path in kiosk.rglob("*.jsonl"):
        for row in _rows(path):
            for actor in _actors(row):
                assert actor["kind"] in ("person", "system")
                if actor["kind"] == "person":
                    assert actor["name"].startswith("staff-")


def _actors(value):
    if isinstance(value, dict):
        if set(value) == {"kind", "name"}:
            yield value
        for inner in value.values():
            yield from _actors(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _actors(inner)


def test_a_resumed_lane_opens_at_its_animals_next_trial(tmp_path):
    """wl-xcon rebuilds a lane after a restart as its animal next arrives
    (`Kiosk.resume`), so its new run starts just before that trial, here on
    the second lab day, and never on the day of the restart."""
    kiosk = write_kiosk_session(tmp_path, KIOSK_SPEC)
    for animal in KIOSK_SPEC.animals:
        starts = [row for row in _rows(kiosk / animal / "xcon" / "runs.jsonl") if row["event"] == "start"]
        assert [row["at_local"][:10] for row in starts] == ["2027-03-14", "2027-03-15"]
    log = _rows(kiosk / KIOSK_DIRNAME / "session.jsonl")
    kinds = [(row["kind"], row.get("animal"), row.get("resumed")) for row in log]
    day = kinds.index(("lab_day", None, None))
    assert kinds.index(("lane_opened", "monkA", True)) > day
    assert kinds.index(("lane_opened", "monkB", True)) > day
    decoded = decode_stream(_stream(kiosk))
    for wire, trial in ((4, 5), (5, 6)):
        start = next(i for i, e in enumerate(decoded)
                     if isinstance(e, PayloadEvent) and e.escape is Escape.RUN_START and e.words[0] == wire)
        number = next(i for i, e in enumerate(decoded)
                      if isinstance(e, PayloadEvent) and e.escape is Escape.TRIAL_NUMBER and e.words[1] == trial)
        between = decoded[start + 1:number]
        assert [type(e).__name__ for e in between] == ["PayloadEvent", "SimpleEvent"]  # BLOCK_START, TRIAL_START
        assert between[0].escape is Escape.BLOCK_START and between[0].words[0] == wire


def test_the_restart_strobes_session_resumed_once_and_counts_as_wl_xcon_does(tmp_path):
    """`SESSION_RESUMED` (4137) goes out once, through the kiosk's word log,
    as the new process opens; `issued` is the trial counter and `doses` the
    reward counter (wl-xcon's `_issued` and `_issued_doses`)."""
    kiosk = write_kiosk_session(tmp_path, KIOSK_SPEC)
    words = _rows(kiosk / KIOSK_DIRNAME / "words.jsonl")
    assert [row["word"] for row in words].count(4137) == 1
    first = next(row for row in words if row["process"] == 1)
    assert first["n"] == 0 and first["word"] == 4137
    assert [word for _, word in _stream(kiosk)].count(4137) == 1
    (restarted,) = [row for row in _rows(kiosk / KIOSK_DIRNAME / "session.jsonl") if row["kind"] == "restarted"]
    assert (restarted["issued"], restarted["doses"]) == (4, 2)
