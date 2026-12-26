"""What a person may write in a preprocessing parameter set (design specs
`2026-08-26-phase-2b2-reader-and-chain-design.md` section 8.3 and `2026-12-25-neural-signals-design.md` section 3).

A parameter set is a hashed blob and nothing in its table knows its keys. For most types a misspelt key registers and
is never read. Here that would be a false record: `refrence_mode: none` would run the default reference, under a row
that says it did not. So these types have a model, and `schema/paramset.py::register` checks against it, where a
person is watching.

A type whose keys are not designed yet has no model and is left as it is: `MODELS` gains one with each stage."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Label = Literal["good", "dead", "noise", "out"]


class NotBuilt(NotImplementedError):
    """A choice the design has and the code has not yet. It can be registered, and nothing can be made with it:
    `ephys.choose_preprocessing` refuses it, and no row records it."""


class _Preprocessing(BaseModel):
    # Frozen, since a set is its content; and no infinities or NaN, which a threshold can never be crossed by.
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    #: Bad channels are looked for in this many stretches of this length, evenly spaced over the segment.
    n_stretches: int = Field(default=10, ge=1)
    stretch_s: float = Field(default=1.0, gt=0)
    #: How much less (dead) or more (noisy) alike the probe a channel is than the channels beside it.
    dead: float = -0.5
    noisy: float = 1.0
    #: How much less than wholly alike the probe the channels at its top are where they are out of the brain.
    outside: float = -0.75
    #: A person's own label for a channel, by the number the recording gives it (`reader.open_probe`'s `channel`).
    #: It stands over what was found.
    labels: dict[Annotated[int, Field(ge=0)], Label] = {}


class PreprocessingApParams(_Preprocessing):
    """The AP chain's (`paramset_type` "preprocessing_ap")."""

    #: SpikeInterface refuses one below 100 Hz, whose ringing would outlast the margins it reads.
    highpass_hz: float = Field(default=300.0, ge=100)
    reference_mode: Literal["global_cmr", "demux_cmr", "destripe", "local_cmr", "none"] = "global_cmr"
    #: Noise above 80% of the band, in uV^2/Hz, past which a channel is noisy.
    psd_hf_threshold: float = Field(default=0.02, gt=0)


class PreprocessingLfParams(_Preprocessing):
    """The LF chain's ("preprocessing_lf"): no high-pass, and by default no reference, since a slow field differs
    along the shank and far channels are no measure of its noise."""

    reference_mode: Literal["global_cmr", "demux_cmr", "destripe", "local_cmr", "none"] = "none"
    psd_hf_threshold: float = Field(default=1.4, gt=0)


MODELS: dict[str, type[_Preprocessing]] = {
    "preprocessing_ap": PreprocessingApParams,
    "preprocessing_lf": PreprocessingLfParams,
}


def built(params: _Preprocessing) -> None:
    """Raise NotBuilt for parameters that nothing can be made with yet."""
    if params.reference_mode not in ("global_cmr", "none"):
        raise NotBuilt(f"reference_mode {params.reference_mode} is in the design and not built")


def checked(paramset_type: str, params: dict) -> dict:
    """The parameters to register: as they are for a type without a model, and else every key of the model, with the
    defaults written out. The hash is then the same however a person wrote them, and a default that changes later
    makes another set. Raises pydantic's ValidationError, a ValueError, naming what is wrong."""
    model = MODELS.get(paramset_type)
    return params if model is None else model.model_validate(params).model_dump()
