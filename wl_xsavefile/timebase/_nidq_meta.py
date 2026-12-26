"""The SpikeGLX `.meta` sidecar's one reader, for the fields extraction needs.

A `.meta` is `key=value` lines, plus `~`-prefixed keys whose values are
parenthesised tuple lists. Two fields matter to extraction -- the sampling rate
and the channel-type census -- and both are load-bearing:

* the **rate** converts native samples into native microseconds, and a rate
  assumed rather than read is a fit wrong by exactly the ratio nobody checked;
* the **census** (`snsMnMaXaDw`) says how many channels of each kind the
  interleaved binary holds, and the digital word is the last of them. Reshaping
  by a guessed channel count does not fail -- it silently reads a strided
  mixture of analog channels as if it were a digital line.

A third, `fileCreateTime`, places the NI's first sample on the wall clock when
the NI keeps a session's time (design spec
`2026-10-18-training-records-and-backup-clock-design.md`, amendment 46). It is
optional: extraction never needs it.

`spikeinterface`/`neo` parses all of this properly and the synth tests use it
as the format oracle. The timebase needs these few fields and stays with its
own reading of them: SpikeInterface takes over half a second to import.

Kept in its own module, separate from `extract.py`, so the sidecar's shape has
exactly one reader -- the same reason `_syncbox_log.py` and `_rhs_header.py`
exist.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from pathlib import Path

_SAMPLE_RATE_KEY = "niSampRate"
_CENSUS_KEY = "snsMnMaXaDw"
_CREATED_KEY = "fileCreateTime"
_TERMINATION_KEY = "niAiTermination"
_LINES_KEY = "niXDChans1"


@dataclass(frozen=True, slots=True)
class NidqMeta:
    """What a `.nidq.meta` says about the shape of its `.bin`.

    `n_digital_words` is 2 where the lines recorded reach P0.16 or above, as
    ours do: 16 lines to a word (`timebase/ni_lines.py`).

    `file_created` is SpikeGLX's `fileCreateTime`, "the local date and time
    on the recording machine" to the second, naive because SpikeGLX writes no
    zone; it marks the file's first sample. None where the `.meta` has none,
    or one that is not a naive ISO 8601 time.
    """

    sample_rate_hz: float
    n_analog_channels: int
    n_digital_words: int
    file_created: datetime.datetime | None = None
    # The census's XA count: the non-multiplexed analog channels, saved last
    # of the analog ones, after MN and MA, so at columns
    # `n_analog_channels - n_xa_channels` up to `n_analog_channels`. The eye
    # tracker's analog copy is looked for on them (amendment 78).
    n_xa_channels: int = 0
    # How the analog inputs were referenced, as SpikeGLX writes it: RSE, NRSE,
    # Differential, PseudoDifferential or Default. None where not stated. Read
    # to be checked (`timebase/ni_checks.py`), never to extract anything.
    ai_termination: str | None = None
    # The digital lines recorded, by number (`niXDChans1`); None where the
    # sidecar does not say. `timebase/ni_lines.py` finds a signal by them.
    digital_lines: tuple[int, ...] | None = None

    @property
    def n_channels(self) -> int:
        return self.n_analog_channels + self.n_digital_words


def _parse(path: Path) -> dict[str, str]:
    """`key=value` lines into a dict, keeping `~` keys verbatim.

    A line without exactly one `=` is skipped rather than raising: the `~`
    values contain no `=`, but SpikeGLX has added fields between versions and a
    reader that dies on an unfamiliar line is a reader that dies on next
    year's SpikeGLX. The fields this module needs are checked for explicitly
    below, so a genuinely unusable sidecar still fails -- by name.
    """
    fields: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        if sep and "=" not in value:
            fields[key] = value
    return fields


def read_nidq_meta(path: Path) -> NidqMeta:
    """The rate and channel census out of a `.nidq.meta`."""
    from wl_xsavefile.timebase.ni_lines import parse_lines

    fields = _parse(path)

    missing = [key for key in (_SAMPLE_RATE_KEY, _CENSUS_KEY) if key not in fields]
    if missing:
        raise ValueError(
            f"{path}: no {' or '.join(missing)}; this is not a SpikeGLX NI "
            f"sidecar (found {len(fields)} fields)"
        )

    try:
        sample_rate_hz = float(fields[_SAMPLE_RATE_KEY])
    except ValueError as exc:
        raise ValueError(
            f"{path}: {_SAMPLE_RATE_KEY}={fields[_SAMPLE_RATE_KEY]!r} is not a number"
        ) from exc
    if not sample_rate_hz > 0.0:
        raise ValueError(
            f"{path}: declares {sample_rate_hz} Hz, which cannot time anything"
        )

    # Multiplexed neural, multiplexed aux, non-muxed analog, digital words --
    # in that order, which is also their order within each interleaved sample.
    try:
        mn, ma, xa, dw = (int(part) for part in fields[_CENSUS_KEY].split(","))
    except ValueError as exc:
        raise ValueError(
            f"{path}: {_CENSUS_KEY}={fields[_CENSUS_KEY]!r} is not the four "
            "comma-separated counts MN,MA,XA,DW"
        ) from exc
    if dw < 1:
        raise ValueError(
            f"{path}: {_CENSUS_KEY} declares {dw} digital word channels, so "
            "this file carries no digital lines and cannot hold a barcode"
        )

    return NidqMeta(
        sample_rate_hz=sample_rate_hz,
        n_analog_channels=mn + ma + xa,
        n_digital_words=dw,
        file_created=_file_created(fields.get(_CREATED_KEY)),
        n_xa_channels=xa,
        ai_termination=fields.get(_TERMINATION_KEY, "").strip() or None,
        digital_lines=parse_lines(fields.get(_LINES_KEY)),
    )


def _file_created(text: str | None) -> datetime.datetime | None:
    """`fileCreateTime`, read but never required: a sidecar whose creation
    time is missing or unreadable still times its samples, and only the wall
    clock's second source under the NI is lost."""
    if text is None:
        return None
    try:
        created = datetime.datetime.fromisoformat(text.strip())
    except ValueError:
        return None
    return created if created.tzinfo is None else None
