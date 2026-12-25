"""Durations in milliseconds for wl-xeyes, counted in samples at a recording's own rate (design spec
`2026-12-19-xeyes-reader-design.md` section 8, amendment 15.3).

wl-xeyes records at 500 or 1000 a second, so a rule stated in samples means one duration at one rate and another
at the other. Every rule that counts samples was checked one by one:

- **A rule whose meaning is a duration is stated in ms in wl-xeyes' own paramsets** (`DURATION_FIELDS`, at
  `XEYES_DURATIONS_MS`): the validity mask's `dilate_samples` and `min_epoch_samples`, Engbert-Kliegl's
  `min_duration_samples`, Otero-Millan's `min_isi_samples` and BMD's `gate_min_duration_samples`. Each ms value is
  today's samples at 500 a second, so at the rig's OpenIris rate it counts exactly today's samples
  (`tests/eye/detect/test_rate_rules.py`). The consensus' event tolerance is the metric's own, not a paramset's: 20
  ms for wl-xeyes (`event_f1_tolerance_samples`).
- **OpenIris keeps its paramsets in samples, unchanged**, so their hashes are what they were and nothing OpenIris
  produced is recomputed: a new OpenIris default would have made the daemon redo validity and detection for every
  stored session. A paramset naming no `eye_system` is OpenIris's (`paramset_eye_system`).
- **Rules that stay in samples:** the velocity's half window of 2, Engbert-Kliegl's five-point differentiator,
  which wl-xcon's contract fixtures pin (`velocity.py`); the registry's floor of 2, since a one-sample event has
  amplitude 0 (`registry.min_duration_samples`); and U'n'Eye's `MIN_PIECE_SAMPLES`, `WINDOW_SAMPLES` and
  `OVERLAP_SAMPLES`, all at its network's 500 Hz input, which it always reads (`uneye.py`).
- **Already durations:** REMoDNaV's odd windows, the blink pads, `max_glitch_ms`, `max_lost_ms`,
  `schema/eye.py::BLINK_MERGE_S` and BMD's `block_s`. The barcode decoder's 400 Hz floor passes 1000 Hz.

A stage builds its params from `at_rate(params, fs_hz)`, so every params class still reads samples. Pure: imports
nothing from `wl_xsavefile.schema`.
"""

from __future__ import annotations

from wl_xsavefile.contracts.paths import OPENIRIS_SYSTEM, XEYES_SYSTEM

#: Each rule counted in samples whose meaning is a duration, by the name of its ms field in wl-xeyes' paramsets.
DURATION_FIELDS = {
    "dilate_samples": "dilate_ms",
    "min_epoch_samples": "min_epoch_ms",
    "min_duration_samples": "min_duration_ms",
    "min_isi_samples": "min_isi_ms",
    "gate_min_duration_samples": "gate_min_duration_ms",
}

#: wl-xeyes' value of each, in ms: today's samples at 500 a second (Otero-Millan's reference's MINIPI is "20 ms at
#: 500 Hz", `otero_millan.py`).
XEYES_DURATIONS_MS = {
    "dilate_ms": 10.0,
    "min_epoch_ms": 20.0,
    "min_duration_ms": 12.0,
    "min_isi_ms": 20.0,
    "gate_min_duration_ms": 12.0,
}

#: `consensus.event_f1`'s matching window for wl-xeyes, in ms: OpenIris's 10 samples at 500 a second.
EVENT_F1_TOLERANCE_MS = 20.0

#: The key naming a paramset's eye system. Absent on OpenIris's, which were registered before it existed.
EYE_SYSTEM_KEY = "eye_system"


def samples_from_ms(ms: float, fs_hz: float) -> int:
    """`ms` counted in samples at `fs_hz`, rounded as the detectors that declare ms already round it."""
    return int(round(ms * fs_hz / 1000.0))


def paramset_eye_system(params: dict) -> str:
    """The eye system a paramset is for: its `eye_system`, or OpenIris's where it names none."""
    return params.get(EYE_SYSTEM_KEY, OPENIRIS_SYSTEM)


def at_rate(params: dict, fs_hz: float) -> dict:
    """`params` as a params class reads it, at `fs_hz`: `eye_system` dropped, and each ms field of
    `DURATION_FIELDS` replaced by its samples field. A dict in samples passes through unchanged. A dict naming one
    rule both ways is refused: it has two values and no answer which one counts."""
    by_ms = {ms: samples for samples, ms in DURATION_FIELDS.items()}
    both = sorted(samples for samples, ms in DURATION_FIELDS.items() if samples in params and ms in params)
    if both:
        raise ValueError(f"a paramset names {', '.join(both)} both in samples and in ms")
    return {by_ms.get(name, name): samples_from_ms(value, fs_hz) if name in by_ms else value
            for name, value in params.items() if name != EYE_SYSTEM_KEY}


def for_xeyes(params: dict) -> dict:
    """OpenIris's paramset dict `params` as wl-xeyes' default: each field of `DURATION_FIELDS` it has replaced by
    its ms field at `XEYES_DURATIONS_MS`, and `eye_system` named. Nothing else changes."""
    out = {DURATION_FIELDS.get(name, name): XEYES_DURATIONS_MS[DURATION_FIELDS[name]] if name in DURATION_FIELDS
           else value for name, value in params.items()}
    return {**out, EYE_SYSTEM_KEY: XEYES_SYSTEM}


def event_f1_tolerance_samples(eye_system: str, fs_hz: float) -> int:
    """`event_f1`'s matching window in samples for a recording of `eye_system` at `fs_hz`: OpenIris's 10, as
    always, and `EVENT_F1_TOLERANCE_MS` at the rate for wl-xeyes."""
    from wl_xsavefile.eye.detect.consensus import DEFAULT_EVENT_F1_TOLERANCE_SAMPLES

    if eye_system == OPENIRIS_SYSTEM:
        return DEFAULT_EVENT_F1_TOLERANCE_SAMPLES
    if eye_system == XEYES_SYSTEM:
        return samples_from_ms(EVENT_F1_TOLERANCE_MS, fs_hz)
    raise ValueError(f"no eye system {eye_system!r}: have {OPENIRIS_SYSTEM!r} and {XEYES_SYSTEM!r}")
