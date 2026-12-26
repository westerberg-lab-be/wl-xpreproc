"""Everything one activation's file is built from, read once (design spec
`2026-09-28-nwb-builder-design.md`).

**The one module in `wl_xsavefile/nwb/` that reads the database and the raw
ohDPI file.** Everything it returns is plain data -- dicts, lists and arrays
in session seconds, already trimmed to the activation's runs (section 5) --
so every writer is tested without either."""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable
from pathlib import Path

import numpy as np

from wl_xsavefile.contracts.paths import EYE_SYSTEMS, OPENIRIS_SYSTEM, XEYES_SYSTEM
from wl_xsavefile.eye.span import eye_span
from wl_xsavefile.listing import order
from wl_xsavefile.nwb.describe import task_name
from wl_xsavefile.nwb.eye_events import MEASUREMENTS
from wl_xsavefile.nwb.trim import BlockSet
# Where the wall-clock time of t = 0 comes from is the session clock's to
# answer (`timebase/clock.py`); these stay importable here, where
# `tests/nwb/test_clock.py` has always read them.
from wl_xsavefile.timebase.clock import BARCODE_EPOCH, CLOCK_DISAGREEMENT_S, clock_for, reference_from  # noqa: F401
from wl_xsavefile.timebase.clock import aware_utc as _aware_utc
from wl_xsavefile.timebase.clock import stored_reference

MASK_LABELS = ("blink", "invalid", "lost")


class Refused(Exception):
    """The activation cannot be built; the message is the reason (section 10)."""


@dataclasses.dataclass
class Gathered:
    session: dict
    systems: list[str]
    # The file's runs, and the measured blocks inside them (design spec
    # `2026-10-01-session-listing-and-run-requests-design.md` section 4).
    runs: list[dict]
    blocks: list[dict]
    trials: list[dict]
    events: list[dict]
    timebase: dict
    eye: dict | None  # None: no ohDPI recording in the session, or no sample of it in the runs
    # Every condition that ran in the file's trials, and why any trial's
    # condition or settings are unknown (design spec
    # `2026-09-29-nwb-publishing-design.md` section 2.1).
    conditions: list[dict] = dataclasses.field(default_factory=list)
    condition_notes: list[str] = dataclasses.field(default_factory=list)
    # Every probe the montage recorded or wl.works reported, and what the
    # file says about any probe it cannot place or join (design spec
    # `2026-09-30-nwb-probes-design.md` sections 3 and 5). See `_probes`.
    probes: list[dict] = dataclasses.field(default_factory=list)
    probe_notes: list[str] = dataclasses.field(default_factory=list)
    # The trials the canonical trial list leaves out: a number strobed again,
    # and one too large to store (design spec
    # `2026-10-01-runs-and-trials-design.md` sections 3.2 and 3.4); and, in a
    # canonical, the trials and blocks that start in its montage's window but
    # in no measured run (`_outside_runs_notes`).
    trial_notes: list[str] = dataclasses.field(default_factory=list)
    # What wl-xcon's record says the session was, for the file's `rig_record`
    # module and its description (design spec
    # `2026-10-14-session-kind-and-warnings-design.md` section 5); None for a
    # session wl-xcon did not run. See `_rig_record`.
    rig_record: dict | None = None
    # The rows of the `rig_record` module's tables read from the rig's own
    # files when the file is built, by table (`nwb/rig_record.py::TABLES`;
    # design spec `2026-11-07-rig-record-fields-design.md` section 2).
    rig_tables: dict[str, list[dict]] = dataclasses.field(default_factory=dict)
    # Under the NI with a sync box that recorded part of the session, the
    # covered span, the systems placed over it, and what it left out: the
    # stretches of session time outside it, whose
    # eye data the file does not hold, and each file none of whose barcodes the
    # NI recorded (design spec `2026-10-18-training-records-and-backup-clock-
    # design.md`, amendments 57, 58 and 63). Empty otherwise. See `_span_notes`.
    span_notes: list[str] = dataclasses.field(default_factory=list)
    # Each run, block and SpikeGLX file the file leaves out because it ends
    # before it starts, with both its times, as `GET /sessions` leaves it out
    # of the listing (design spec `2026-11-24-wl-works-requests-design.md`
    # section 4.5). See `_order_notes`.
    order_notes: list[str] = dataclasses.field(default_factory=list)
    # What a wl-xeyes session's file says of its recording (design spec
    # `2026-12-19-xeyes-reader-design.md` section 9): each piece's barcode
    # cross-check, each `core.EyeRecordingNote`, "session over", and any of
    # coarse's tables the file cannot hold. See `_xeyes_notes`. And, for either
    # tracker, each eye fault a person waived (`_waivers`). Empty for any
    # other session.
    eye_notes: list[str] = dataclasses.field(default_factory=list)


#: Why a session at tier D has no file. `build.discard_tier_d` finds those rows
#: by it, once a waiver has given the session another tier.
TIER_D_REFUSAL = "timing tier D: no trustworthy session time"


def _run_set(activation_key: dict, session_key: dict) -> list[dict]:
    """The file's runs (`request.ActivationRun`), measured (`core.Run`), with
    wl.works' id for each and the rig's name for its task (design spec
    `2026-10-01-session-listing-and-run-requests-design.md` section 4)."""
    from wl_xsavefile.schema import core, request

    numbers = {int(number) for number in (request.ActivationRun & activation_key).to_arrays("run_number")}
    works = {row["run_number"]: row["works_run_id"] for row in (core.RunAssertion & session_key).to_dicts()}
    tasks = {row["run_number"]: row["task"] for row in (core.RunRecord & session_key).to_dicts()}
    calibrations = {row["run_number"]: row["calibration_id"] for row in (core.RunCalibration & session_key).to_dicts()}
    rows = [{"run_number": row["run_number"], "start_s": float(row["run_start_time"]),
             "end_s": float(row["run_stop_time"]), "task_type": row["task_type"], "task": tasks.get(row["run_number"]),
             "works_run_id": works.get(row["run_number"]), "closed": bool(row["closed"]),
             "calibration": calibrations.get(row["run_number"])}
            for row in (core.Run & session_key).to_dicts()
            if row["run_number"] in numbers and not _reversed_run(row)]
    return sorted(rows, key=lambda row: row["start_s"])


def _reversed_run(row: dict) -> bool:
    return order.ends_before_start(row["run_start_time"], row["run_stop_time"])


def _reversed(row: dict, end: str = "stop_s") -> bool:
    """A measured block (`stop_s`) or a segment (`end_s`) that ends before it starts."""
    return order.ends_before_start(row["start_s"], row[end])


def _request_marks(activation_key: dict) -> dict[int, tuple[bool, str]]:
    """Each run wl.works' job request marks bad, `{run_number: (marked_bad,
    reason)}`, read from the stored request this activation came from (its
    `request_key`), so each file states its own request's marks (design spec
    `2026-11-24-wl-works-requests-design.md` section 4.1). A payload stored
    before the marks existed, or one holding no runs, reads as none; a run
    the request does not list is `(False, "")` at the caller."""
    from wl_xsavefile.schema import request

    request_key = (request.Activation & activation_key).fetch1("request_key")
    payload = (request.Request & {"idempotency_key": request_key}).fetch1("payload") or {}
    runs = (payload.get("metadata") or {}).get("runs") or []
    return {int(run["run_number"]): (bool(run.get("marked_bad", False)), run.get("bad_reason") or "")
            for run in runs}


def request_ethics(payload: dict) -> tuple[str | None, str | None]:
    """The ethics approval and NTS identifier as a stored request payload sent
    them (design spec `2026-12-03-ethics-approval-design.md` goal 4): a
    request stored before they existed has no key, and states none. Every
    writer stores the request's `model_dump(mode="json")`, a dict."""
    metadata = (payload or {}).get("metadata") or {}
    return metadata.get("ethics_approval"), metadata.get("nts_identifier")


def published_detail(detail: str | None, people: dict[str, str], as_json: bool = False) -> str | None:
    """A stored warning's sentence, or with `as_json` a control's `detail`,
    naming no one: cleaned as it was stored (`events/rigrecords.py`), and again
    here for a row stored before it was."""
    from wl_xsavefile.events.rigrecords import without_people

    if detail is None or not as_json:
        return without_people(detail, people)
    return json.dumps(without_people(json.loads(detail), people), sort_keys=True)


def _rig_record(session_key: dict, run_numbers: set[int], people: dict[str, str]) -> dict | None:
    """What wl-xcon's record says the session was (`core.SessionRecord`,
    `core.AcceptedWarning`), and its training records (`core.ParameterChange`,
    `core.RigControl`), or None when wl-xcon did not run it. The warnings are
    those accepted at the session's open and those for the file's own runs:
    one accepted for a run the file does not hold is about that run (design
    spec `2026-10-14-session-kind-and-warnings-design.md`, amendment 1). The
    training records are chosen by the same rule (design spec
    `2026-10-18-training-records-and-backup-clock-design.md`, amendment 10).
    Who acted is read by kind only: the file names no one (decision 3 of the
    first; decision 6 of the second). Each change's kind, act and the rest of
    what wl-xcon's engine build C3 adds are read from its stored line (design
    spec `2026-11-07-rig-record-fields-design.md` section 7), and what could
    not be read is in `change_notes`. `people` (`rigrecords.session_people`)
    are taken out of every detail's text."""
    from wl_xsavefile.events.rigrecords import change_fields
    from wl_xsavefile.schema import core

    def the_files(row: dict) -> bool:
        return row["run_index"] is None or row["run_number"] in run_numbers

    rows = (core.SessionRecord & session_key).to_dicts()
    if not rows:
        return None
    (row,) = rows
    changes = [change for change in (core.ParameterChange & session_key).to_dicts(order_by="change_line")
               if the_files(change)]
    fields, change_notes = change_fields([change["row"] for change in changes], people)
    recorded = any(row[column] is not None for column in ("calibration_id", "calibration_standard",
                                                          "calibration_measured_on"))
    return {
        "session_kind": row["session_kind"],
        "calibration": None if not recorded else {
            "id": row["calibration_id"],
            "standard": None if row["calibration_standard"] is None else bool(row["calibration_standard"]),
            "measured_on": row["calibration_measured_on"], "cones": row["calibration_cones"]},
        "warnings": [{"code": warning["code"], "detail": published_detail(warning["detail"], people),
                      "accepted_in": [kind for kind in (warning["accepted_in"] or "").split(",") if kind],
                      "how": warning["how"], "run_number": warning["run_number"], "at_local": warning["at_local"]}
                     for warning in (core.AcceptedWarning & session_key).to_dicts(order_by="warning_number")
                     if the_files(warning)],
        "parameter_changes": [
            {**{name: change[name] for name in ("session_time", "run_number", "name", "was", "now", "sequence",
                                                "by_kind")},
             "fields": these,
             "time_source": "" if change["session_time"] is None else (
                 "rig_clock" if these.strobed_nothing else "code")}
            for change, these in zip(changes, fields, strict=True)],
        "change_notes": change_notes,
        "controls": [
            {**{name: control[name] for name in ("session_time", "time_source", "at", "kind", "run_number",
                                                 "trial_index", "by_kind")},
             "detail": published_detail(control["detail"], people, as_json=True)}
            for control in (core.RigControl & session_key).to_dicts(order_by="control_line") if the_files(control)],
    }


def identifier_for(activation_key: dict, session_id: str) -> str:
    """`{subject}.{session_id}.montage-{m}.activation-{a}`. A session id is
    the sync box's date and index, not scoped to a subject, so two animals
    can share one (`archive/stage.py::nas_root_for_subject`; the final
    review's C1)."""
    return (f"{activation_key['subject']}.{session_id}.montage-{activation_key['montage_id']}"
            f".activation-{activation_key['activation_id']}")


def _paramsets(eye_system: str = OPENIRIS_SYSTEM) -> tuple[int, dict[str, int]]:
    """The eye_validity paramset and the eye_detection paramsets a file of a
    session of `eye_system` is built from: that system's registered defaults,
    as the stages pair them (`detect.register_default_paramsets`; xeyes
    reader design spec amendment 15.3). Registering is idempotent."""
    from wl_xsavefile.schema import detect, paramset

    detection_idx = detect.register_default_paramsets(eye_system)
    return paramset.register("eye_validity", detect.default_validity_params(eye_system)), detection_idx


def readiness(activation_key: dict) -> str | None:
    """`None` when everything the file is built from has been computed for
    the session, else what it is still waiting on (the final review's I4).
    Not a refusal: the stage records nothing and tries again next pass.

    A key of the session that a table's `key_source` holds but the table
    does not is one `populate()` has still to run, or one that errored. A
    file built now would silently leave it out and be recorded as final.
    Every table here writes a row for every key it is given, refusals
    included, so no key waits forever by design. Only the paramsets the
    file reads are waited on: a key of another paramset, one that can only
    ever error say, must not hold every file back."""
    from wl_xsavefile.schema import consensus, coverage, detect, ephys, timebase
    from wl_xsavefile.schema import eye as eye_schema

    session_key = {k: activation_key[k] for k in ("subject", "session_datetime")}
    if not timebase.TimingProvenance & session_key:
        return "waiting on TimingProvenance"
    # The file's t = 0 is read as stored, never worked out here, so that it
    # and `GET /sessions` agree.
    if not timebase.ClockReference & session_key:
        return "waiting on ClockReference: the wall-clock time of t = 0 is not stored yet"
    # The session's eye system as `core.Segment` records it, by which every
    # stage paired it with its paramsets.
    validity_idx, detection_idx = _paramsets(detect.segment_eye_system(session_key))
    detectors = ", ".join(str(idx) for idx in sorted(detection_idx.values()))
    read = {
        detect.EyeValidity: {"validity_paramset_idx": validity_idx},
        detect.CoarseValidity: {"validity_paramset_idx": validity_idx},
        detect.EyeDetection: f"validity_paramset_idx = {validity_idx} AND paramset_idx IN ({detectors})",
        consensus.DetectorAgreement: (f"validity_paramset_idx = {validity_idx} AND paramset_a IN ({detectors}) "
                                      f"AND paramset_b IN ({detectors})"),
    }
    # `ProbeCensus` for every SpikeGLX segment of the session, not only the
    # montage's: a segment not yet read has no extent to place it by. A
    # session with no SpikeGLX segment has nothing to wait for.
    # `ProbeClock` for every probe the census read, after it, since a segment
    # not yet read has no probe to name: the file's times of a probe's samples
    # go through it. Freeing scratch waits for the published file
    # (`archive/reclaim.py`), so it waits for the clock too, which can't be
    # made from the files once they are gone.
    # A wl-xeyes session's pieces' cross-checks, and its coarse map and mask,
    # which only it has (each table's `key_source` holds only its sessions).
    for table in (coverage.RunCoverage, coverage.TrialCoverage, ephys.ProbeCensus, ephys.ProbeClock,
                  eye_schema.EyeCalibration, detect.EyeValidity, detect.EyeDetection, consensus.DetectorAgreement,
                  timebase.XeyesCrossCheck, eye_schema.CoarseCalibration, detect.CoarseValidity):
        pending = (table().key_source & session_key & read.get(table, {})) - table.proj()
        if len(pending):
            return (f"waiting on {table.__name__}: {len(pending)} key(s) of this session not yet computed, "
                    f"first {pending.keys()[0]}")
    return None


def agreement_rows(rows: list[dict], names: dict) -> list[dict]:
    """`DetectorAgreement` rows between registered detectors, by name. A
    NULL score -- the metric undefined, nothing comparable or kappa's 0/0 --
    is written as NaN (the final review's I1)."""
    return [{"detector_a": names[row["paramset_a"]], "detector_b": names[row["paramset_b"]],
             "trace": row["trace"], "metric": row["metric"], "vocabulary": row["vocabulary"],
             "pso_as": row["pso_as"], "value": np.nan if row["value"] is None else float(row["value"]),
             "n_samples_compared": int(row["n_samples_compared"])}
            for row in rows if row["paramset_a"] in names and row["paramset_b"] in names]


def _subject(subject_id: str) -> dict:
    from wl_xsavefile.ingest.landing import SUBJECT_BIRTH_DATE_UNKNOWN
    from wl_xsavefile.schema import pipeline

    row = (pipeline.subject.Subject & {"subject": subject_id}).fetch1()
    species = [row["species"] for row in (pipeline.subject.Subject.Species & {"subject": subject_id}).to_dicts()]
    birth = row["subject_birth_date"]
    nickname = row["subject_nickname"]
    return {
        "subject_id": subject_id,
        "species": str(species[0]) if len(species) else None,
        "sex": row["sex"],
        "date_of_birth": None if birth in (None, SUBJECT_BIRTH_DATE_UNKNOWN) else birth,
        # The landing stub writes the subject id here; only a nickname
        # wl.works sent is one (design spec 2026-11-24 section 4.2).
        "nickname": None if nickname in (None, "", subject_id) else nickname,
    }


def described_subject(subject_id: str) -> dict:
    """The subject's current details as a file's description states them --
    `species`, `sex`, and `date_of_birth` as ISO text or None -- for comparing
    with what a file was built with (`build.resolved_invalid`,
    `correct.stale_files`)."""
    current = _subject(subject_id)
    return {"species": current["species"], "sex": current["sex"],
            "date_of_birth": None if current["date_of_birth"] is None else current["date_of_birth"].isoformat()}


def _coverage(table, key_field: str, session_key: dict) -> dict:
    by_item: dict = {}
    for row in (table & session_key).to_dicts():
        by_item.setdefault(row[key_field], {})[row["system"]] = (row["coverage"], float(row["covered_s"]))
    return by_item


def _runs(run_rows: list[dict], session_key: dict) -> list[dict]:
    """The file's runs, each with its per-system coverage (`RunCoverage`)."""
    from wl_xsavefile.schema import coverage

    cover = _coverage(coverage.RunCoverage, "run_number", session_key)
    return [{**row, "coverage": cover.get(row["run_number"], {})} for row in run_rows]


def _blocks(run_rows: list[dict], session_key: dict) -> list[dict]:
    """The measured blocks inside the file's runs (`core.BlockTime`), each with
    its run, its order there, its block type and whether it closed. A block
    that ends before it starts is left out, and `block_in_run` counts only the
    blocks the file holds, as the listing numbers them (`_order_notes`)."""
    from wl_xsavefile.events.runs import run_of
    from wl_xsavefile.schema import core, pipeline

    attributes: dict = {}
    for row in (pipeline.trial.Block.Attribute & session_key).to_dicts():
        attributes.setdefault(row["block_id"], {})[row["attribute_name"]] = row["attribute_value"]
    out, in_run = [], {}
    for row in sorted(core.measured_blocks(session_key), key=lambda row: row["start_s"]):
        run_number = run_of(row["start_s"], run_rows)
        if run_number is None or _reversed(row):
            continue
        in_run[run_number] = in_run.get(run_number, 0) + 1
        found = attributes.get(row["block_id"], {})
        out.append({"block_number": row["block_id"], "run_number": run_number, "block_in_run": in_run[run_number],
                    "block_type": found.get("block_type"), "start_s": float(row["start_s"]),
                    "stop_s": float(row["stop_s"]),
                    "closed": None if "closed" not in found else found["closed"] == "1"})
    return out


def _trials(run_rows: list[dict], session_key: dict) -> list[dict]:
    """The trials whose start lies in one of the file's runs, each with its
    run and its measured block: none, when the file leaves its block out
    because it ends before it starts."""
    from wl_xsavefile.events.runs import run_of
    from wl_xsavefile.schema import core, coverage, pipeline

    left_out = {row["block_id"] for row in core.measured_blocks(session_key) if _reversed(row)}
    block_of = {row["trial_id"]: row["block_id"] for row in (pipeline.trial.BlockTrial & session_key).to_dicts()
                if row["block_id"] not in left_out}
    cover = _coverage(coverage.TrialCoverage, "trial_id", session_key)
    trials = []
    for row in core.measured_trials(session_key):
        run_number = run_of(row["start_s"], run_rows)
        if run_number is None:
            continue
        trials.append({
            "trial_id": row["trial_id"], "start_s": float(row["start_s"]),
            "stop_s": float(row["stop_s"]), "outcome": row["trial_type"], "run_number": run_number,
            "block_id": block_of.get(row["trial_id"]), "coverage": cover.get(row["trial_id"], {}),
        })
    return trials


def _events(run_rows: list[dict], session_key: dict, session_clock) -> list[dict]:
    """The task events inside one of the file's runs, its ends included, read
    from the decoded stream with each one's code, trial and place in the
    stream (`event_rows.py`; design spec `2026-12-08-nwb-reader-design.md`
    section 4). Not from element-event's `Event`, which keeps no stream
    order, merges two identical events, and stores its times. The stream's
    times are measured doubles, so they are compared with the runs' own
    doubles, as `starts_inside` does: `event_bounds` rounds to element-event's
    stored 0.1 ms, and a bound rounded up drops the run's own RUN_START.
    The stream is `schema/events.py::session_stream`'s, which on a kiosk day
    is cut to the animal's day: its runs hold the other animals' trials too,
    interleaved (the kiosk intake's Task 6 review, Critical 1)."""
    from wl_xsavefile.nwb.event_rows import stream_rows
    from wl_xsavefile.schema.events import session_stream

    return stream_rows(session_stream(session_key, session_clock.session_dir, session_clock),
                       [(run["start_s"], run["end_s"]) for run in run_rows])


def _trial_notes(session_key: dict, run_rows: list[dict]) -> list[str]:
    """What the stored trials leave out, for this file's runs (design spec
    `2026-10-01-runs-and-trials-design.md` sections 3.2 and 3.4). Read from
    every strobed `TRIAL_NUMBER`, which `Event` keeps whether or not its trial
    was stored: a number strobed again after its first, and one above
    element-event's smallint `trial_id`."""
    import collections

    from wl_xsavefile.events.runs import event_bounds
    from wl_xsavefile.schema import pipeline
    from wl_xsavefile.schema.events import TRIAL_ID_MAX

    strobed = sorted(
        (float(row["event_start_time"]), int(row["attribute_value"]))
        for row in (pipeline.event.Event.Attribute & session_key
                    & {"event_type": "TRIAL_NUMBER", "attribute_name": "trial_id"}).to_dicts())
    counts = collections.Counter(number for _time_s, number in strobed)
    bounds = [event_bounds(run["start_s"], run["end_s"]) for run in run_rows]
    inside = [any(low <= time_s <= high for low, high in bounds) for time_s, _number in strobed]
    seen, repeated, too_large = set(), set(), 0
    for (_time_s, number), here in zip(strobed, inside, strict=True):
        first = number not in seen
        seen.add(number)
        if here and number > TRIAL_ID_MAX:
            too_large += 1
        elif here and not first:
            repeated.add(number)
    notes = [f"trial number {number} appears {counts[number]} times in the recording; only the first is stored"
             for number in sorted(repeated)]
    if too_large:
        notes.append(f"{too_large} trial(s) numbered above {TRIAL_ID_MAX:,} are not stored: element-event's "
                     "trial_id holds no larger number")
    return notes


def _outside_runs_notes(key: dict, session_key: dict, role: str) -> list[str]:
    """What a canonical leaves out because it lies in no measured run: the
    trials and blocks whose start lies in its montage's window but in no run
    of the session (Plan B's final review, M3). `GET /sessions` flags the
    same blocks `block_outside_runs`. A derivative names its runs and claims
    nothing else, so it carries no such note."""
    if role != "canonical":
        return []
    from wl_xsavefile.events.runs import run_of
    from wl_xsavefile.schema import core

    montage = (core.Montage & {name: key[name] for name in ("subject", "session_datetime", "montage_id")}).fetch1()
    runs = [{"run_number": row["run_number"], "start_s": row["run_start_time"], "end_s": row["run_stop_time"]}
            for row in (core.Run & session_key).to_dicts()]

    def outside(rows: list[dict]) -> int:
        return sum(1 for row in rows
                   if montage["start_s"] <= row["start_s"] < montage["end_s"] and run_of(row["start_s"], runs) is None)

    trials = outside(core.measured_trials(session_key))
    # A block that ends before it starts is named in `_order_notes` instead,
    # as the listing flags it `ends_before_start`, not `block_outside_runs`.
    blocks = outside([row for row in core.measured_blocks(session_key) if not _reversed(row)])
    if not trials and not blocks:
        return []
    return [f"{trials} trial(s) and {blocks} block(s) start in montage {key['montage_id']}'s window but in no "
            "measured run, so the file leaves them out: their run's RUN_START was lost, or they were strobed "
            "outside a run"]


def _order_notes(key: dict, session_key: dict, role: str, run_rows: list[dict]) -> list[str]:
    """Each run, block and SpikeGLX file the file leaves out because it ends
    before it starts, named with both its times (design spec
    `2026-11-24-wl-works-requests-design.md` section 4.5): every such file of
    the session, since the file's `timebase/segments` places every file; each
    such run the file would otherwise hold (its run set's, and in a canonical
    those whose start lies in its montage's window); and each such block
    whose start lies in one of the file's runs or, in a canonical, in its
    window. Files by start, runs by number, blocks by start, as the listing
    orders its flags."""
    from wl_xsavefile.events.runs import run_of
    from wl_xsavefile.schema import core, request

    notes = [order.segment_message(row["segment_id"], row["start_s"], row["end_s"], where="file")
             for row in sorted((core.Segment & session_key & {"system": "spikeglx"}).to_dicts(),
                               key=lambda row: (row["start_s"], row["segment_id"]))
             if _reversed(row, "end_s")]
    if role == "canonical":
        montage = (core.Montage & {name: key[name] for name in ("subject", "session_datetime", "montage_id")}).fetch1()

        def in_window(time_s: float) -> bool:
            return montage["start_s"] <= time_s < montage["end_s"]
    else:
        def in_window(time_s: float) -> bool:
            return False
    numbers = {int(number) for number in (request.ActivationRun & key).to_arrays("run_number")}
    notes += [order.run_message(row["run_number"], row["run_start_time"], row["run_stop_time"], where="file")
              for row in (core.Run & session_key).to_dicts(order_by="run_number")
              if _reversed_run(row) and (row["run_number"] in numbers or in_window(row["run_start_time"]))]
    for row in sorted(core.measured_blocks(session_key), key=lambda row: (row["start_s"], row["block_id"])):
        if not _reversed(row):
            continue
        run_number = run_of(row["start_s"], run_rows)
        if run_number is not None or in_window(row["start_s"]):
            notes.append(order.block_message(row["block_id"], run_number, float(row["start_s"]),
                                             float(row["stop_s"]), where="file"))
    return notes


def _rig_clock(session_key: dict) -> Callable[[float], float] | None:
    """The session time of an instant on the rig's clock, by the session's fit
    (`core.RigClock`), or None where none was fitted."""
    from wl_xsavefile.events.rigtiming import RigClock
    from wl_xsavefile.schema import core

    fits = (core.RigClock & session_key).to_dicts()
    if not fits:
        return None
    return RigClock(**{field.name: fits[0][field.name] for field in dataclasses.fields(RigClock)}).session_time


def _conditions(trials: list[dict], events: list[dict], runs: list[dict], record,
                directions: frozenset[str] = frozenset(), run_directions: dict[int, frozenset[str]] | None = None,
                session_trial_ids: set[int] | None = None, rig_clock: Callable[[float], float] | None = None,
                ) -> tuple[list[dict], list[str], dict[str, list[dict]]]:
    """Each trial's condition and the settings that varied, and each run's
    conditions and trial counts, from the rig's own record joined by trial
    number (design spec `2026-09-29-nwb-publishing-design.md` sections 2.1
    and 2.2). `record` is the session's `events/rigtrials.py::RigRecord`, or
    None; `directions` the settings its runs name as directions, each run's
    own in `run_directions` by run number, which shape that run's conditions
    alone (the rig record fields' final review, M5), the file's pooled
    summary taking those of the runs it holds. Returns the
    file's conditions, the notes on what did not join, and
    the stimulus tables' rows (design spec
    `2026-11-07-rig-record-fields-design.md` section 4), and the reward and
    token tables' (`nwb/rewards.py`), each reward timed by `rig_clock`, the
    session time of the rig's POSIX seconds, or None where none was fitted."""
    import collections

    from wl_xsavefile.nwb.conditions import block_conditions, join, long_names, stream_codes, trial_columns
    from wl_xsavefile.schema.main_sequence import CONDITION_WIDTH
    from wl_xsavefile.nwb.rewards import reward_rows
    from wl_xsavefile.nwb.stimuli import stimulus_rows
    from wl_xsavefile.nwb.trial_record import places, record_columns

    trials.sort(key=lambda trial: trial["start_s"])
    matched, notes = join(trials, record, session_trial_ids)
    codes = stream_codes(trials, events)
    names, settings = trial_columns(trials, matched, codes)
    columns, record_notes = record_columns(trials, matched, places(record))
    stimuli, stimulus_objects, stimulus_notes = stimulus_rows(trials, matched)
    rewards, reward_notes = reward_rows(trials, matched, rig_clock)
    notes += record_notes + stimulus_notes + reward_notes + long_names(matched, CONDITION_WIDTH)
    for position, trial in enumerate(trials):
        trial["condition"] = names[position]
        trial["settings"] = {key: values[position] for key, values in settings.items()}
        trial["record"] = {key: values[position] for key, values in columns.items()}
    if run_directions is not None:
        # The file pools its own runs' trials, so it takes their directions
        # alone (the minors' review, its issue 2).
        directions = frozenset().union(*(run_directions.get(run["run_number"], frozenset()) for run in runs))
    for run in runs:
        inside = [trial for trial in trials if trial["run_number"] == run["run_number"]]
        outcomes = collections.Counter(trial["outcome"] or "unknown" for trial in inside)
        run["trials"] = {"total": len(inside), "by_outcome": dict(sorted(outcomes.items()))}
        own = directions if run_directions is None else run_directions.get(run["run_number"], frozenset())
        run["conditions"] = block_conditions(inside, matched, codes, own)
    return (block_conditions(trials, matched, codes, directions), notes,
            {"stimuli": stimuli, "stimulus_objects": stimulus_objects, **rewards})


def _timebase(session_key: dict, provenance: dict, clock: dict, session_clock: str) -> dict:
    from wl_xsavefile.schema import core, timebase

    clocks = [{field: row[field] for field in ("system", "fit_status", "nominal_rate_hz", "fitted_rate_hz", "drift_ppm", "residual_us_rms", "time_source")}
              for row in (timebase.SystemTimebase & session_key).to_dicts()]
    for row in clocks:
        for field in ("nominal_rate_hz", "fitted_rate_hz", "drift_ppm", "residual_us_rms"):
            row[field] = np.nan if row[field] is None else float(row[field])
    segments = [{**{field: row[field] for field in ("system", "first_sample", "offset_s", "start_s", "end_s", "n_samples")},
                 "file_path": row["segment_id"]}
                for row in (core.Segment & session_key).to_dicts()
                if not (row["system"] == "spikeglx" and _reversed(row, "end_s"))]
    return {
        "provenance": {field: (np.nan if provenance[field] is None else provenance[field])
                       for field in ("tier", "n_systems_aligned", "n_segments", "n_rejected_segments",
                                     "worst_residual_us", "worst_drift_ppm")},
        "clocks": clocks,
        "segments": segments,
        "clock_reference": {
            "source": clock["source"],
            "reference_datetime": clock["reference_time"].isoformat(),
            "manifest_started_at": clock["manifest_started_at"].isoformat(),
            # None under the NI where no clock gave a time to differ from.
            "started_at_difference_s": (np.nan if clock["started_at_difference_s"] is None
                                        else clock["started_at_difference_s"]),
        },
        "clock": session_clock,
    }


def _span_notes(session_key: dict, provenance: dict) -> list[str]:
    """The covered span and what it left out of the file, from the span
    `TimingProvenance` stored (plan decision 1): under the NI, the span
    itself and the systems the NI's barcodes placed over it (amendment 63;
    ruling R12), whatever ran; where the eye tracker was placed, each stretch of session time outside the span, from
    the NI's first sample to the span's start and from its end to the NI's
    last, since its eye data is left out (amendment 58); and each file
    `outside_covered_span` (amendment 57). Empty where nothing was placed by
    the NI's barcodes, or under the sync box."""
    from wl_xsavefile.contracts.paths import EYE_SYSTEMS, OPENIRIS_SYSTEM
    from wl_xsavefile.schema import core, timebase
    from wl_xsavefile.timebase.segments import OUTSIDE_COVERED_SPAN

    start_s, end_s = provenance["covered_start_s"], provenance["covered_end_s"]
    if start_s is None or end_s is None:
        return []
    # A system left out is `unfittable` by barcode, not placed, so not named.
    placed = sorted(row["system"] for row in (timebase.SystemTimebase & session_key).to_dicts()
                    if (row["fit_status"], row["time_source"]) == ("fitted", "barcode"))
    named = (" and ".join(placed) if len(placed) < 3 else ", ".join(placed[:-1]) + " and " + placed[-1]) or "no system"
    notes = [f"the sync box's covered span is {start_s:.3f} s to {end_s:.3f} s; the NI's own barcodes placed {named} "
             "over it"]
    # Session time under the NI is its first file's, the one SpikeGLX
    # segment, from t = 0.
    # A file that ends before it starts is left out of the file (`_timebase`'s
    # rule), so its times do not bound the session.
    session = [row for row in (core.Segment & {**session_key, "system": "spikeglx"}).to_dicts()
               if not _reversed(row, "end_s")]
    # An eye file its analog copy placed is used past the span (amendment 81),
    # so nothing of it is left out. Only OpenIris has an analog copy.
    by_copy = timebase.SystemTimebase & session_key & {"system": OPENIRIS_SYSTEM, "time_source": "analog",
                                                       "fit_status": "fitted"}
    eye_segments = core.Segment & session_key & [{"system": system} for system in EYE_SYSTEMS]
    if session and eye_segments and not by_copy:
        first_s, last_s = min(row["start_s"] for row in session), max(row["end_s"] for row in session)
        notes += [f"eye data outside the sync box's covered span, {a:.3f} s to {b:.3f} s, is left out: no barcode "
                  "placed it" for a, b in ((first_s, start_s), (end_s, last_s)) if a < b]
    for row in (core.RejectedSegment & session_key & {"reason": OUTSIDE_COVERED_SPAN}).to_dicts(
            order_by=("system", "file_path")):
        notes.append(f"{row['system']} file {row['file_path']} is left out: none of its barcodes is one the NI "
                     f"recorded, so it lies outside the sync box's covered span, {start_s:.3f} s to {end_s:.3f} s")
    return notes


def _bridge_notes(session_key: dict) -> list[str]:
    """The sync box restart's timing notes (`nwb.timebase.bridge_notes`): each
    `TimingProvenance.Bridge` row joined to its first segment's file, and the
    segments placed through a later clock. `[]` for a session with no
    `Bridge` row, so a file with no restart gains nothing (ruling R17)."""
    from wl_xsavefile.nwb.timebase import bridge_notes
    from wl_xsavefile.schema import core, timebase

    bridges = (timebase.TimingProvenance.Bridge & session_key).to_dicts(order_by="box_clock")
    if not bridges:
        return []
    files = {row["segment_index"]: row["file_path"] for row in (timebase.SyncBoxSegment & session_key).to_dicts()}
    segments = [row for row in (core.Segment & session_key).to_dicts(order_by=("system", "segment_id"))
                if row["box_clock"] is not None]
    return bridge_notes([{**row, "file_path": files[row["first_segment"]]} for row in bridges], segments)


def _copy_notes(session_key: dict) -> list[str]:
    """How the eye tracker was placed where its analog copy was found
    (`SystemTimebase.Copy`; amendments 77-80), the lag's footing in words: no
    note where the copy was absent, and 3b-3's placement stands. Placed, the
    channel, the signal, the lag and, measured here, the barcodes that measured
    it (`Segment.n_barcodes` is 0 for a file the copy placed); any stretch
    dropped. Failed, the matcher's refusal as stored, and what placed the
    file instead."""
    from wl_xsavefile.contracts.paths import OPENIRIS_SYSTEM
    from wl_xsavefile.schema import timebase

    copies = (timebase.SystemTimebase.Copy * timebase.SystemTimebase.proj(
        "fit_status", "time_source", "n_barcodes_matched") & session_key & {"system": OPENIRIS_SYSTEM}).to_dicts()
    if not copies:
        return []
    (copy,) = copies
    if copy["outcome"] == "failed":
        if (copy["fit_status"], copy["time_source"]) == ("fitted", "barcode"):
            return ["the eye tracker's analog copy on the NI was refused, so the NI's own barcodes placed it over "
                    f"the covered span: {copy['refusal']}"]
        return ["the eye tracker's analog copy on the NI was refused, and no barcode placed the eye file, so it is "
                f"not placed: {copy['refusal']}"]
    if copy["outcome"] != "placed":
        return []
    note = (f"the eye tracker was placed by its analog copy on the NI, channel XA{copy['ni_channel']}'s "
            f"'{copy['signal']}', {copy['n_pairs']} pairs: ")
    lag_ms = f"{copy['lag_s'] * 1e3:.2f} ms"
    if not copy["lag_measured"]:
        note += ("lag 0 s, unmeasured, so its time may be off by the eye tracker's output latency and the copy's "
                 "filter, about 7 ms in all on the synthetic copy, until hardware check 17 measures it")
    elif copy["lag_source_datetime"] == session_key["session_datetime"]:
        note += f"lag {lag_ms}, measured in this session"
        if copy["n_barcodes_matched"]:
            note += f"; placed by its copy, {copy['n_barcodes_matched']} barcodes measured the lag"
    else:
        note += f"lag {lag_ms}, measured in session {copy['lag_source_datetime'].isoformat()}"
    if copy["dropped_stretches"]:
        note += (f"; the copy's windows at {copy['dropped_stretches']} of the eye's own time were off its line and "
                 "dropped, so the eye's time there is the line's")
    return [note]


def _usable_fraction(times: np.ndarray, stretches: list[tuple]) -> float | None:
    """The share of the file's samples of one eye that no withheld stretch
    covers (design spec `2026-09-29-nwb-publishing-design.md` section 2)."""
    if not len(times):
        return None
    withheld = np.zeros(len(times), dtype=bool)
    for start, stop, *_ in stretches:
        low, high = np.searchsorted(times, [start, stop], side="left")
        withheld[low:high] = True
    return float(1.0 - withheld.mean())


def _rig(session_dir: Path) -> str | None:
    """The rig the session's manifest names, or None if it cannot be read."""
    from wl_xsavefile.contracts.manifest import SessionManifest
    from wl_xsavefile.contracts.paths import MANIFEST_FILENAME

    try:
        return SessionManifest.from_yaml((session_dir / MANIFEST_FILENAME).read_text(encoding="utf-8")).rig
    except (OSError, ValueError):
        return None


@dataclasses.dataclass(frozen=True)
class Edges:
    """Session time where each row starts (`start[row]`), and where an
    exclusive run stopping at `stop` ends (`stop[stop]`): the next row's
    time within a piece, and one sample past a piece's last row at its end,
    never the next piece's first (design spec
    `2026-12-19-xeyes-reader-design.md` section 9). One piece's `stop` is the
    rows' times and one sample past the last, as it always was."""

    start: np.ndarray
    stop: np.ndarray


def _edges(times: np.ndarray, pieces: list) -> Edges:
    """`Edges` of the session's rows, `times` end to end over `pieces`
    (`eye.PlacedPiece`): each piece ends one of its own samples past its last
    row."""
    stop = np.append(times, 0.0)
    for one in pieces:
        segment = one.segment
        step = (segment["end_s"] - segment["start_s"]) / segment["n_samples"]
        stop[one.rows.stop] = times[one.rows.stop - 1] + step
    return Edges(start=times, stop=stop)


def eye_piece_rows(segments: list[dict]) -> list[tuple[float, float, str, str]]:
    """`eye_pieces`' rows (`nwb.eye.add_xeyes_tables`): each piece, from
    its own `core.Segment` (`segment_id`, `start_s`, `end_s`, one sample
    past its last), in `start_s` order, and each gap between two, `""` its
    segment id. Pieces that meet have no gap between them."""
    rows: list[tuple[float, float, str, str]] = []
    for segment in sorted(segments, key=lambda row: (row["start_s"], row["segment_id"])):
        if rows and segment["start_s"] > rows[-1][1]:
            rows.append((rows[-1][1], segment["start_s"], "gap", ""))
        rows.append((segment["start_s"], segment["end_s"], "piece", segment["segment_id"]))
    return rows


def cross_check_note(row: dict) -> str:
    """One piece's barcode cross-check (`timebase.XeyesCrossCheck`), in
    words: a warning, never used for timing (design spec
    `2026-12-19-xeyes-reader-design.md` section 7.4)."""
    said = f"eye piece {row['segment_id']}: wl-xeyes' promised times ({row['n_rows']} rows)"
    if row["within"] is None or row["max_residual_us"] is None:
        return f"{said} are too few to check against the barcode"
    if row["within"]:
        return f"{said} agree with the barcode within {row['max_residual_us'] / 1000:.3f} ms"
    return (f"{said} differ by up to {row['max_residual_us'] / 1000:.3f} ms, beyond the bound "
            f"{row['bound_us'] / 1000:.3f} ms: a warning, not used for timing")


#: What the notes say of a session whose record says it is over. Who said so
#: is never read (`eye.xeyes.session_over`), so never said.
SESSION_OVER_NOTE = "the session's record says it is over"


def xeyes_notes(checks: list[dict], recording_notes: list[dict], over: bool) -> list[str]:
    """The notes of a wl-xeyes session: each piece's cross-check
    (`cross_check_note`), each `core.EyeRecordingNote`'s text, after its
    place where it names one, and, where `over`, `SESSION_OVER_NOTE`."""
    notes = [cross_check_note(row) for row in checks]
    notes += [f"wl-xeyes, {row['note_where']}: {row['note_text']}" if row["note_where"]
              else f"wl-xeyes: {row['note_text']}" for row in recording_notes]
    return notes + ([SESSION_OVER_NOTE] if over else [])


def _waivers(session_key: dict) -> tuple[list[str], str]:
    """Each eye fault a person waived, in words, without the person's name or
    reason (`eye/waiver.py::left_out`), and the description's sentence of
    them all. Both empty for a session with no waiver."""
    from wl_xsavefile.eye import waiver
    from wl_xsavefile.schema import core

    rows = [row for rows in waiver.in_force([session_key]).values() for row in rows]
    placed = bool(len(core.Segment & session_key & [{"system": system} for system in EYE_SYSTEMS]))
    return [waiver.left_out(row) for row in rows], waiver.description_sentence(rows, placed=placed)


def _xeyes_notes(session_key: dict, session_dir: Path) -> list[str]:
    """`xeyes_notes` of the session: its pieces' cross-checks in `start_s`
    order, its `core.EyeRecordingNote` rows, and whether its `xeyes/` folder
    says it is over. Empty for a session with none of them.

    **Empty for a session whose eye pieces are not wl-xeyes'**
    (`detect.segment_eye_system`, the gate `eye.CoarseCalibration.key_source`
    and every detection stage use): landing records an `xeyes/` folder
    holding only `recordings.json` beside OpenIris's data, and that session
    is OpenIris's, so a `session_over` in that folder says nothing of it."""
    from wl_xsavefile.eye.xeyes import session_over
    from wl_xsavefile.schema import core, detect, timebase

    if detect.segment_eye_system(session_key) != XEYES_SYSTEM:
        return []
    checks = (timebase.XeyesCrossCheck * core.Segment.proj("start_s") & session_key).to_dicts(
        order_by=("start_s", "segment_id"))
    recording_notes = (core.EyeRecordingNote & session_key & {"system": XEYES_SYSTEM}).to_dicts(
        order_by=("note_code", "note_where"))
    return xeyes_notes(checks, recording_notes, session_over(session_dir / XEYES_SYSTEM))


#: What a wl-xeyes session's file says where coarse's map is not stored, or
#: one eye's mask: coarse is silent where fine refused for want of a placed
#: piece (Task 11's ruling), so fine's refusal says why.
COARSE_UNCALIBRATED_NOTE = ("wl-xeyes' coarse signal (pupil - P1) has no calibration, so the file has no "
                            "calibration_coarse, gaze_coarse or validity_coarse: see the fine calibration's refusal")


def coarse_unmasked_note(eye: str) -> str:
    return (f"wl-xeyes' coarse signal (pupil - P1) of the {eye} eye has no mask, so the file has no "
            f"validity_coarse_{eye}: see the fine mask's refusal")


def _rows_of(pieces: list, values) -> np.ndarray:
    """`values(piece)` of each piece, its rows end to end."""
    found = [values(one.piece) for one in pieces]
    return found[0] if len(found) == 1 else np.concatenate(found)


def _calibration_rows(eye: str, maps: list) -> list[dict]:
    """Every map of one eye (`eye.session_maps`), one it has none for
    included, with its reason, as `nwb.eye._calibration_table` takes them."""
    return [{**{k: v for k, v in entry.row.items() if k not in ("subject", "session_datetime")}, "eye": eye,
             "map_number": entry.number, "start_s": entry.start_s} for entry in maps]


def _xeyes(session_key: dict, pieces: list, keep: np.ndarray, edges: Edges, blocks: BlockSet, placed: list,
           validity_idx: int) -> tuple[dict, list[str]]:
    """What a wl-xeyes session's file adds to the eye (design spec
    `2026-12-19-xeyes-reader-design.md` section 9), over the kept rows
    `keep`: each eye's marks, coarse raw and through its own map, coarse's
    calibration and mask, and the pieces; and the notes naming what of
    coarse the database does not hold, which the file then leaves out,
    never refusing (Task 11's ruling)."""
    from wl_xsavefile.nwb.eye import EYES
    from wl_xsavefile.schema import detect
    from wl_xsavefile.schema import eye as eye_schema

    notes: list[str] = []
    marks = {eye: _rows_of(pieces, lambda piece, eye=eye: piece.marks(eye))[keep] for eye in EYES}
    raw = {eye: _rows_of(pieces, lambda piece, eye=eye: piece.coarse(eye))[keep] for eye in EYES}
    maps = {eye: eye_schema.session_maps(session_key, eye, "coarse") for eye in EYES}
    calibration = None
    gaze, validity = {}, {}
    if not any(maps.values()):
        notes.append(COARSE_UNCALIBRATED_NOTE)
    else:
        calibration = [row for eye in sorted(maps) for row in _calibration_rows(eye, maps[eye])]
    for eye in EYES:
        parts = detect.mapped(pieces, placed, maps[eye])
        if all(part.map_ is None for part in parts):
            continue
        gaze[eye] = _under_maps(raw[eye], keep, parts)
        masked = detect.CoarseValidity & {**session_key, "eye": eye, "paramset_type": "eye_validity",
                                          "validity_paramset_idx": validity_idx}
        if not masked:
            notes.append(coarse_unmasked_note(eye))
            continue
        runs = (detect.CoarseValidity.Run & masked.proj()).to_dicts()
        validity[eye] = _runs_to_intervals([(r["run_start"], r["run_stop"], r["label"]) for r in runs
                                            if r["label"] in MASK_LABELS], edges, blocks, placed)
    return {"marks": marks, "coarse": {"raw": raw, "gaze": gaze}, "calibration_coarse": calibration,
            "validity_coarse": validity, "pieces": eye_piece_rows([one.segment for one in pieces])}, notes


def _under_maps(raw: np.ndarray, keep: np.ndarray, parts: list) -> np.ndarray:
    """`raw`, a signal in pixels at the kept rows (`keep`, over every row), in
    degrees under each row's own part's map (`detect.mapped`), NaN where the
    part has none."""
    from wl_xsavefile.eye.calibration import apply_map

    out, start = np.full(raw.shape, np.nan), 0
    for part in parts:
        stop = start + int(np.count_nonzero(keep[part.rows]))
        if part.map_ is not None:
            out[start:stop] = apply_map(part.map_, raw[start:stop])
        start = stop
    return out


def _pupil(pieces: list, eye: str) -> np.ndarray:
    """One eye's pupil columns (`EyePiece.pupil`), one row per sample, the
    pieces' end to end."""
    found = []
    for one in pieces:
        columns = one.piece.pupil(eye)
        found.append(np.column_stack([columns[name] for name in one.piece.pupil_columns(eye)]))
    return found[0] if len(found) == 1 else np.concatenate(found)


def _cut_to(start: int, stop: int, parts: list) -> tuple[int, int]:
    """`[start, stop)`, which lies in one piece, cut to that piece's rows
    inside the covered span (`detect.Covered`)."""
    for part in parts:
        if part.rows.start <= start < part.rows.stop:
            return max(start, part.inside.start), min(stop, part.inside.stop)
    return start, start


def _runs_to_intervals(runs, edges: Edges, blocks: BlockSet, parts: list | None = None) -> list[tuple]:
    """`(start_row, stop_row, *rest)` runs, as clipped `(start_s, stop_s, *rest)`.
    With `parts`, each piece's rows and those inside the covered span
    (`detect.Covered`), each run is first cut to the rows inside of its own
    piece, so no stretch reaches a sample outside it (amendment 58): its stop
    is at most one sample past the span's last."""
    out = []
    for start, stop, *rest in runs:
        if parts is not None:
            start, stop = _cut_to(start, stop, parts)
            if stop <= start:
                continue
        out.extend((a, b, *rest) for a, b in blocks.clip(float(edges.start[start]), float(edges.stop[stop])))
    return out


def _eye(session_key: dict, session_dir: Path, blocks: BlockSet, validity_idx: int, detection_idx: dict,
         span: tuple[float, float] | None = None) -> dict | None:
    """The eye tracker's samples, tables and events in the file's blocks and,
    with `span`, the covered span (amendment 58): every eye stage used only
    the samples inside it, and the file holds only those. `None` is the whole
    session: under the sync box, and for an eye file placed by its analog copy
    (amendment 81), which places every frame."""
    from wl_xsavefile.eye.detect.labels import true_runs
    from wl_xsavefile.eye.detect.validity import ValidityParams
    from wl_xsavefile.eye.span import inside_span
    from wl_xsavefile.nwb.eye import EYES
    from wl_xsavefile.schema import consensus, detect, paramset
    from wl_xsavefile.schema import eye as eye_schema

    # Every piece, on one timestamps array of session seconds, the pieces'
    # times end to end and the gaps between them empty (design spec
    # `2026-12-19-xeyes-reader-design.md` section 9). At two rates every eye
    # stage refused, in these words.
    try:
        pieces = eye_schema.session_pieces(session_key, session_dir)
    except eye_schema.PiecesRefused as refused:
        raise Refused(str(refused)) from None
    if not pieces:
        return None
    piece = pieces[0].piece
    times = eye_schema.session_row_times(pieces)
    edges = _edges(times, pieces)
    placed = detect.covered(pieces, span)
    bounds = [one.rows for one in pieces]
    keep = blocks.contains(times)
    if not keep.any():
        # The tracker started after, or stopped before, these blocks (the
        # final review's I2): nothing to write, and HDF5 cannot chunk it.
        return {"no_samples": True}
    keep &= inside_span(times, span)
    if not keep.any():
        # The blocks hold samples, but none inside the span: nothing to write,
        # and the notes name the stretch left out (`_span_notes`), so the
        # description says nothing of it (amendment 63).
        return {"no_samples": True, "outside_span": True}
    # Each duration counted in samples at the piece's rate, as the mask counted it.
    validity_params = ValidityParams(**detect.at_piece_rate((paramset.ParamSet & {
        "paramset_type": "eye_validity", "paramset_idx": validity_idx}).fetch1("params"), piece))

    gaze, pupil, calibration, validity, repairs, calibrated = {}, {}, [], {}, {}, []
    for eye in EYES:
        pupil[eye] = _pupil(pieces, eye)[keep]
        maps = eye_schema.session_maps(session_key, eye)
        parts = detect.mapped(pieces, placed, maps)
        if all(part.map_ is None for part in parts):
            gaze[eye] = None
            continue
        calibrated.append(eye)
        calibration += _calibration_rows(eye, maps)
        # The gaze the mask and every detector read: each map's rows under it,
        # repaired over the span's rows alone, part by part
        # (`detect.session_gaze`).
        repaired_gaze, repaired = detect.session_gaze(pieces, parts, eye, piece.fs_hz, validity_params)
        gaze[eye] = repaired_gaze[keep]
        # Each piece's repairs alone, so none reaches across a gap.
        repairs[eye] = _runs_to_intervals([(bound.start + start, bound.start + stop) for bound in bounds
                                           for start, stop in true_runs(repaired[bound])], edges, blocks, placed)
        mask_runs = (detect.EyeValidity.Run & {**session_key, "eye": eye, "paramset_type": "eye_validity",
                                               "validity_paramset_idx": validity_idx}).to_dicts()
        # The mask withholds every row outside the span as `invalid`; cut to
        # the span, those stretches are gone with the samples they withheld.
        validity[eye] = _runs_to_intervals([(r["run_start"], r["run_stop"], r["label"]) for r in mask_runs
                                            if r["label"] in MASK_LABELS], edges, blocks, placed)

    names = {idx: name for name, idx in detection_idx.items()}
    detections, sources = [], []
    detection_key = {**session_key, "validity_paramset_type": "eye_validity", "validity_paramset_idx": validity_idx,
                     "paramset_type": "eye_detection"}
    for name, idx in detection_idx.items():
        params = (paramset.ParamSet & {"paramset_type": "eye_detection", "paramset_idx": idx}).fetch1("params")
        for trace in ("left", "right", "conjunction"):
            where = {**detection_key, "paramset_idx": idx, "trace": trace}
            master = (detect.EyeDetection & where).to_dicts()
            if not master or master[0]["status"] != "computed":
                continue
            rows = (detect.EyeDetection.Run & where).to_dicts()
            # Every run's start tested against the blocks at once, not one call
            # per row (design spec `2026-11-14-scaling-long-sessions-design.md`
            # section 4.9).
            inside = blocks.contains([float(edges.start[row["run_start"]]) for row in rows])
            # Each detector read each piece's rows inside the span alone
            # (amendment 58), so its events lie inside them; one that did not
            # would be left out, not cut, since a cut event is not the one the
            # detector measured.
            inside &= np.array([_cut_to(row["run_start"], row["run_stop"], placed)
                                == (row["run_start"], row["run_stop"]) for row in rows], dtype=bool)
            runs = [{"start_s": float(edges.start[row["run_start"]]), "stop_s": float(edges.stop[row["run_stop"]]),
                     "label": row["label"], **{field: row.get(field) for field in MEASUREMENTS}}
                    for row, kept in zip(rows, inside, strict=True) if kept and row["label"] not in MASK_LABELS]
            detections.append({"name": f"{name}_{trace}",
                               "description": f"{name}, the {trace} trace; eye_detection paramset {idx}: {params}",
                               "runs": runs})
            if trace == "conjunction":
                source_rows = (detect.EyeDetection.Source & where).to_dicts()
                sources.append({"name": f"{name}_source",
                                "description": f"{name}: which eye each stretch of the both-eyes trace came from.",
                                "runs": _runs_to_intervals([(r["source_start"], r["source_stop"], r["source"])
                                                            for r in source_rows], edges, blocks, placed)})

    agreement = agreement_rows(
        # In the key's order, stated: MySQL reads by whichever index it likes.
        (consensus.DetectorAgreement & {**session_key, "validity_paramset_idx": validity_idx}).to_dicts(
            order_by=consensus.DetectorAgreement.primary_key), names)

    out = {"system": piece.system, "times": times[keep], "gaze": gaze, "pupil": pupil, "calibration": calibration,
           "validity": validity, "repairs": repairs, "detections": detections, "sources": sources,
           "agreement": agreement, "missing_eyes": [eye for eye in EYES if eye not in calibrated],
           "usable_fraction": {eye: _usable_fraction(times[keep], validity[eye]) if eye in validity else None
                               for eye in EYES}}
    if piece.system == XEYES_SYSTEM:
        out["xeyes"], out["notes"] = _xeyes(session_key, pieces, keep, edges, blocks, placed, validity_idx)
    return out


def _electrodes(config_hash: str, probe_type: str) -> list[dict]:
    """One configuration's sites, in the probe model's own frame (um)."""
    from wl_xsavefile.schema import ephys

    config = {"electrode_config_hash": config_hash, "probe_type": probe_type}
    rows = ((ephys.ElectrodeConfig.Electrode & config) * ephys.ProbeType.Electrode).to_dicts(order_by="electrode")
    return [{"electrode": int(row["electrode"]), "shank": int(row["shank"]), "x": float(row["x_coord"]),
             "y": float(row["y_coord"])} for row in rows]


def _probe(serial: str, probe_type: str | None, insertion_number: int | None, report: dict | None,
           electrodes: list[dict], session_key: dict, named_by: str) -> dict:
    """One probe's entry: what the recording says, the insertion its
    montage places it at, and what wl.works' report of that insertion adds.
    The label is the latest assignment, else the aim, else `unknown` (the
    requester's decision 1 of 2026-09-30)."""
    from wl_xsavefile.schema import ephys

    target = assignment = None
    if report is not None:
        if report["target_area"] is not None:
            target = {"area": report["target_area"], "atlas": report["target_atlas"],
                      "atlas_level": int(report["target_atlas_level"])}
        latest = (ephys.AreaAssignment & session_key & {"insertion_number": report["insertion_number"]}).to_dicts(
            order_by="asserted_at DESC", limit=1)
        if latest:
            assignment = {"area": latest[0]["area"], "source": latest[0]["source"],
                          "asserted_at": _aware_utc(latest[0]["asserted_at"])}
    area_from = "assignment" if assignment else "target" if target else "unknown"
    return {
        "serial": serial,
        # Who named the serial: a SpikeGLX file's `.meta`, or, for an Intan
        # probe no header names, wl.works' report (the older minors' a27).
        "named_by": named_by,
        "probe_type": probe_type,
        "insertion_number": insertion_number,
        "trajectory_id": None if report is None else report["trajectory_id"],
        "target": target,
        "assignment": assignment,
        "area_from": area_from,
        "area": {"assignment": (assignment or {}).get("area"), "target": (target or {}).get("area"),
                 "unknown": "unknown"}[area_from],
        "electrodes": electrodes,
    }


def _stored_montages(session_key: dict):
    """The session's montages and shared groups as the montage stage stored
    them (`montage/stored.py`), the one copy the build reads (design spec
    `2026-11-24-montages-design.md` section 5). `Refused` without one:
    `accept()` admits no request before the session is derived."""
    from wl_xsavefile.montage.stored import read_stored

    stored = read_stored([session_key]).get((session_key["subject"], session_key["session_datetime"]))
    if stored is None:
        raise Refused("no stored montages: the montage stage has not derived this session")
    return stored


def _probes(key: dict, session_key: dict, run_rows: list[dict], stored) -> tuple[list[dict], list[str]]:
    """Every probe the SpikeGLX segments under the file's runs recorded, at
    the insertion its montage places it at, joined to wl.works' report of
    that insertion, and the notes the file carries about what could not be
    placed or joined (design specs `2026-09-30-nwb-probes-design.md`
    sections 3 and 5, and `2026-11-24-montages-design.md` sections 4.3 and
    4.7).

    **The insertion is the serial's `MontageProbe` row in the file's montage**
    (`stored`, `read_stored`'s), one by construction, so a probe that moved
    carries each montage's insertion, and its area, in that montage's files.
    Its site map is that row's too: the selection its sortable runs in the
    montage share. The census (`ProbeCensus`) says which probes the file's
    own segments recorded, and `InsertionReport` and `AreaAssignment` add the
    areas: one path then covers a joined probe and one that cannot be.

    **A probe recording two site maps under the file's runs is built, no
    longer refused** (section 4.3): the montage cuts at every change between
    runs, so the change is inside a run, which the montage leaves out of the
    probe's sortable runs. The note names that run: each file run whose
    overlapping segments record two maps for the serial, the listing's
    `bank_change_in_run`. The segments are those the file's own runs overlap,
    so a derivative on one side of the change says nothing of it."""
    from wl_xsavefile.schema import core, ephys

    montage_id = key["montage_id"]
    segments = {
        row["segment_id"]: row
        for row in (core.Segment & session_key & {"system": "spikeglx"}).to_dicts()
        if not _reversed(row, "end_s")
        and any(row["start_s"] < run["end_s"] and row["end_s"] > run["start_s"] for run in run_rows)
    }
    parts = [{**part, "problem": ephys.probe_problem(part["problem"])}
             for part in (ephys.ProbeCensus.Probe & session_key).to_dicts(order_by=("segment_id", "stream"))
             if part["segment_id"] in segments]
    reports = {(report["probe_serial"], int(report["insertion_number"])): report
               for report in (ephys.InsertionReport & session_key).to_dicts()}
    recorded_anywhere = {serial for serial in (ephys.ProbeCensus.Probe & session_key).to_arrays("probe_serial") if serial}
    (montage,) = [montage for montage in stored.montages if montage["montage_id"] == montage_id]
    in_montage = {probe["serial"]: probe for probe in montage["probes"]}
    positioned = {position["serial"] for position in stored.placed}
    probes, notes, by_serial = [], [], {}
    for part in parts:
        if part["probe_serial"]:
            by_serial.setdefault(part["probe_serial"], []).append(part)
        else:
            notes.append(f"{segments[part['segment_id']]['segment_id']} {part['stream']}: {part['problem']}; the "
                         "probe it recorded is unknown")
    for serial, recorded in by_serial.items():
        listed = in_montage.get(serial)
        config_hash = None if listed is None else listed["electrode_config_hash"]
        electrodes = [] if config_hash is None else _electrodes(config_hash, listed["probe_type"])
        problems = sorted({part["problem"] for part in recorded if part["problem"]})
        if problems:
            notes.append(f"probe {serial}: {'; '.join(problems)}"
                         + ("" if electrodes else "; it has no electrodes in this file"))
        changed = []
        if listed is not None and len({part["electrode_config_hash"] for part in recorded
                                       if part["electrode_config_hash"] is not None}) > 1:
            changed = _changed_inside(serial, run_rows, segments, recorded)
        unsortable = f"it has no sortable run in montage {montage_id}, so it has no electrodes in this file"
        for run in changed:
            notes.append(f"probe {serial} records two site maps under this file's runs, the change inside run {run}"
                         + (f": the file gives it the site map its sortable runs in montage {montage_id} share, and "
                            f"run {run} is not sorted for it" if listed["sortable_runs"] else f"; {unsortable}"))
        if listed is not None and not listed["sortable_runs"] and not changed:
            # Left out for another reason, such as an edge inside its one run: the file still says why.
            notes.append(f"probe {serial} has no sortable run in montage {montage_id}, so it has no electrodes in "
                         "this file")
        report = None
        if listed is None and serial not in positioned:
            notes.append(f"probe {serial} is named by no position from wl.works, so its insertion and area are "
                         "unknown")
        elif listed is None:
            notes.append(f"probe {serial} holds no position over montage {montage_id}'s runs, so its insertion and "
                         "area are unknown")
        else:
            report = reports.get((serial, listed["insertion_number"]))
            if report is None:
                notes.append(f"probe {serial} (insertion {listed['insertion_number']}) has no report from wl.works, "
                             "so its area is unknown")
        probes.append(_probe(serial, recorded[0]["part_number"], None if listed is None else listed["insertion_number"],
                             report, electrodes, session_key, named_by="meta"))
    intan = bool(core.AcquisitionSystem & session_key & {"system": "rhs"})
    for serial, listed in in_montage.items():
        if serial in by_serial:
            continue
        number = listed["insertion_number"]
        if serial in recorded_anywhere:
            notes.append(f"probe {serial} (insertion {number}) is in montage {montage_id}, and no SpikeGLX file under "
                         "this file's runs records it, so it has no electrodes in this file")
            continue
        if intan:
            notes.append(f"probe {serial} (insertion {number}) is listed from wl.works' report alone: no SpikeGLX "
                         "recording names it, and an Intan (RHS) header does not name its probe")
            probes.append(_probe(serial, None, number, reports.get((serial, number)), [], session_key,
                                 named_by="report"))
        else:
            notes.append(f"insertion {number} names probe {serial}, which no recording in this session names, so "
                         "the report is not joined")
    probes.sort(key=lambda probe: (probe["insertion_number"] is None, probe["insertion_number"] or 0, probe["serial"]))
    return probes, notes


def _changed_inside(serial: str, run_rows: list[dict], segments: dict[str, dict], recorded: list[dict]) -> list[int]:
    """The file's runs, in order, whose overlapping segments record two site
    maps for `serial`: `listing/entry.py`'s `bank_change_in_run` rule."""
    hashes: dict[str, set[str]] = {}
    for part in recorded:
        if part["electrode_config_hash"] is not None:
            hashes.setdefault(part["segment_id"], set()).add(part["electrode_config_hash"])
    changed = []
    for run in run_rows:
        found = set().union(*(found for segment_id, found in hashes.items()
                              if segments[segment_id]["start_s"] < run["end_s"]
                              and segments[segment_id]["end_s"] > run["start_s"]))
        if len(found) > 1:
            changed.append(run["run_number"])
    return changed


def _shared_groups_sentence(montage_id: int, stored) -> str:
    """The canonical's one fixed sentence about shared groups, or "" when no
    stored group touches its montage. It names no group by id: a built file is
    written once and a positions reopen can retire a group, so an id there
    would go false (reopening design spec `2026-11-28-reopen-positions-design.md`
    section 4.3, plan decision D14, which reversed the montages spec's
    section 4.7 call)."""
    if not any(montage_id in group["montage_ids"] for group in stored.groups):
        return ""
    return (" Electrodes it shares with other montages at one position are also sorted across those montages,"
            " in shared-group files that name the montages they span.")


def kiosk_notes(cut: dict) -> list[str]:
    """A kiosk lab day's notes from its `events.KioskCut` row, one plain
    sentence each: what cutting the kiosk's shared stream down to the day
    left out, decode errors no day holds and words the box never recorded
    where there are any, and a shortfall the kiosk's End declared final,
    naming its files (design spec `2026-12-13-kiosk-intake-design.md`
    sections 5.7 and 6.5, "counted in the session's notes"; the final
    review's I3)."""
    notes = [f"this kiosk lab day was cut from its kiosk session's shared sync-box stream: {cut['kept']} event(s) "
             f"kept; left out, {cut['other_trials']} trial(s) of another animal or another lab day, "
             f"{cut['own_unlined']} trial(s) of this animal's own on this day with a start and no trial line, and "
             f"{cut['unattributed']} code(s) given to no animal"]
    if cut["stray_decode_errors"]:
        notes.append(f"{cut['stray_decode_errors']} decode error(s) of the kiosk session's stream fall in no trial, "
                     "so no animal's day holds them")
    if cut["unrecorded_words"]:
        notes.append(f"{cut['unrecorded_words']} word(s) the kiosk logged were never recorded by the sync box "
                     "(before its first word, after its last, or while it was down), so they are in no day's stream")
    if cut["behind"]:
        notes.append(f"the kiosk's End declared this animal's record left short, final: {cut['behind']} lack rows "
                     "it wrote")
    return notes


def _kiosk_notes(session_key: dict) -> list[str]:
    """`kiosk_notes` for a kiosk lab day; none for a rig's session, which has
    no `events.KioskCut` row."""
    from wl_xsavefile.schema import events

    rows = (events.KioskCut & session_key).to_dicts()
    return kiosk_notes(rows[0]) if rows else []


def _kiosk_names(session_dir: Path) -> dict:
    """`kiosk_session` and `lab_day` (ISO) for a kiosk animal's lab day, from
    its `kiosk-day.json`; none for a rig's session."""
    from wl_xsavefile.contracts.kiosk import read_kiosk_day

    day = read_kiosk_day(session_dir)
    return {} if day is None else {"kiosk_session": day.session_id, "lab_day": day.lab_day.isoformat()}


def gather(activation_key: dict) -> Gathered:
    """One activation's data, or `Refused` with the reason (section 10)."""
    from wl_xsavefile.schema import core, detect, ingest, request, timebase

    key = {k: activation_key[k] for k in ("subject", "session_datetime", "montage_id", "activation_id")}
    session_key = {k: key[k] for k in ("subject", "session_datetime")}
    activation = (request.Activation & key).fetch1()

    provenance = (timebase.TimingProvenance & session_key).to_dicts()
    if not provenance:
        raise Refused("no TimingProvenance row: the session has no session time yet")
    if provenance[0]["tier"] == "D":
        raise Refused(TIER_D_REFUSAL)
    run_rows = _run_set(key, session_key)
    if not run_rows:
        raise Refused(f"no runs in the {activation['role']} activation's run set")
    marks = _request_marks(key)
    for row in run_rows:
        row["marked_bad"], row["bad_reason"] = marks.get(row["run_number"], (False, ""))
    extent = BlockSet.of(run_rows)
    stored_montages = _stored_montages(session_key)
    probes, probe_notes = _probes(key, session_key, run_rows, stored_montages)
    sorted_runs: dict[str, list[int]] = {}
    for row in (request.ActivationProbeRun & key).to_dicts(order_by=("probe_serial", "run_number")):
        sorted_runs.setdefault(row["probe_serial"], []).append(row["run_number"])
    for probe in probes:
        probe["sorted_runs"] = sorted_runs.get(probe["serial"], [])

    session_dir = Path((ingest.Ingestion & session_key).fetch1("session_dir"))
    session_clock = clock_for(session_key, session_dir)
    # The wall-clock time of t = 0 as the daemon stored it, which `GET
    # /sessions` lists too; `readiness` waits until it is.
    stored = (timebase.ClockReference & session_key).to_dicts()
    if not stored:
        raise Refused("no ClockReference row: the wall-clock time of t = 0 is not stored yet")
    clock = stored_reference(stored[0], key["session_datetime"])
    validity_idx, detection_idx = _paramsets(detect.segment_eye_system(session_key))
    eye = _eye(session_key, session_dir, extent, validity_idx, detection_idx, eye_span(session_key, session_dir))
    # Samples in these runs, but none inside the covered span: the notes say
    # so, and the description gains nothing (amendment 63).
    no_eye_samples = eye is not None and eye.get("no_samples", False) and not eye.get("outside_span", False)
    if eye is not None and eye.get("no_samples", False):
        eye = None

    session_id = session_dir.name
    tasks = sorted({task_name(row["task_type"], row["task"]) for row in run_rows})
    description = (f"wl-xsavefile {activation['role']} NWB for session {session_id}, montage {key['montage_id']}: "
                   f"runs {', '.join(str(row['run_number']) for row in run_rows)} ({', '.join(tasks)}).")
    if eye is not None and eye["missing_eyes"]:
        description += " No calibration for the " + " and ".join(eye["missing_eyes"]) + " eye, so its gaze is absent."
    if no_eye_samples:
        description += " The eye recording has no sample in these runs, so the file has no eye data."
    # What a person published the session without (design spec
    # `2026-12-23-eye-waiver-design.md` section 6). Named here, not by
    # `_xeyes_notes`, which is silent where no piece was accepted.
    waiver_notes, waiver_sentence = _waivers(session_key)
    description += waiver_sentence
    if activation["role"] == "canonical":
        description += _shared_groups_sentence(key["montage_id"], stored_montages)
    requested_by, payload = (request.Request & {"idempotency_key": activation["request_key"]}).fetch1(
        "requested_by", "payload")
    ethics_approval, nts_identifier = request_ethics(payload)
    run_out = _runs(run_rows, session_key)
    systems = sorted({system for row in run_out for system in row["coverage"]})
    trials = _trials(run_rows, session_key)
    events = _events(run_rows, session_key, session_clock)
    blocks = _blocks(run_rows, session_key)
    for block in blocks:
        block["n_trials"] = sum(1 for trial in trials if trial["block_id"] == block["block_number"])
    from wl_xsavefile.events.eyemaps import read_eye_maps
    from wl_xsavefile.events.rigrecords import session_people
    from wl_xsavefile.events.rigruns import read_rig_runs
    from wl_xsavefile.events.rigtrials import read_rig_trials
    from wl_xsavefile.nwb.eye import map_notes
    from wl_xsavefile.nwb.rig_record import eye_map_rows
    from wl_xsavefile.nwb.run_record import run_record
    from wl_xsavefile.nwb.trial_record import places

    record = read_rig_trials(session_dir, key["subject"])
    rig_runs = read_rig_runs(session_dir, key["subject"])
    run_directions = {} if rig_runs is None else {rig.number: frozenset(rig.directions) for rig in rig_runs.runs}
    directions = frozenset().union(*run_directions.values())
    # Every trial of the session, so a rig line is said to join nothing only
    # where none of them has its number (the older minors' final review, C1).
    session_trial_ids = {int(row["trial_id"]) for row in core.measured_trials(session_key)}
    conditions, condition_notes, rig_tables = _conditions(trials, events, run_out, record, directions, run_directions,
                                                          session_trial_ids, _rig_clock(session_key))
    run_tables, run_notes = run_record(run_out, blocks, rig_runs, places(record))
    rig_tables.update(run_tables)
    condition_notes += run_notes
    map_log = read_eye_maps(session_dir)
    rig_tables["eye_map_log"] = eye_map_rows(map_log)
    if map_log is not None:
        condition_notes += [f"the rig's eye-map record, {problem}, so it is left out" for problem in map_log.problems]
    rig_record = _rig_record(session_key, {row["run_number"] for row in run_rows}, session_people(session_dir))
    if rig_record is not None:
        condition_notes += rig_record["change_notes"]
    if eye is not None:
        condition_notes += map_notes(eye.get("calibration", []))
    # A demo says it is one, at the end of its description (the demo marking).
    demo = next(({"gaze": row["gaze"], "noise_deg": row["noise_deg"],
                  "stand_in_housings": None if row["stand_in_housings"] is None else bool(row["stand_in_housings"])}
                 for row in (core.SessionDemo & session_key).to_dicts()), None)
    if demo is not None:
        from wl_xsavefile.nwb.describe import demo_sentence

        description += " " + demo_sentence(demo)
    return Gathered(
        session={
            "identifier": identifier_for(key, session_id),
            "session_id": session_id,
            "session_datetime": _aware_utc(key["session_datetime"]),
            "montage_id": key["montage_id"],
            "activation_id": key["activation_id"],
            "role": activation["role"],
            "supersedes_activation_id": activation["supersedes"],
            "rig": _rig(session_dir),
            "timing_tier": provenance[0]["tier"],
            "description": description,
            "reference_time": clock["reference_time"],
            "experimenter": requested_by or None,
            "demo": demo,
            "ethics_approval": ethics_approval,
            "nts_identifier": nts_identifier,
            "subject": _subject(key["subject"]),
            "clock": clock,
            "session_clock": session_clock.source,
            # A kiosk animal's lab day names its kiosk session and the day
            # (design spec `2026-12-13-kiosk-intake-design.md` section 6.9).
            **_kiosk_names(session_dir),
        },
        systems=systems,
        runs=run_out,
        blocks=blocks,
        trials=trials,
        events=events,
        timebase=_timebase(session_key, provenance[0], clock, session_clock.source),
        eye=eye,
        conditions=conditions,
        condition_notes=condition_notes,
        probes=probes,
        probe_notes=probe_notes,
        trial_notes=(_trial_notes(session_key, run_rows) + _outside_runs_notes(key, session_key, activation["role"])
                     + _kiosk_notes(session_key)),
        rig_record=rig_record,
        rig_tables=rig_tables,
        span_notes=[*_span_notes(session_key, provenance[0]), *_copy_notes(session_key),
                    *_bridge_notes(session_key)],
        order_notes=_order_notes(key, session_key, activation["role"], run_rows),
        eye_notes=[*waiver_notes, *_xeyes_notes(session_key, session_dir), *((eye or {}).get("notes") or [])],
    )
