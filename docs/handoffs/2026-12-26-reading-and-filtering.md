# Reading and filtering every probe

Branch `feat/neural-filters`. Design: `docs/superpowers/specs/2026-12-25-neural-signals-design.md`, sections 2 and 3,
on `2026-08-26-phase-2b2-reader-and-chain-design.md`; plan:
`docs/superpowers/plans/2026-12-26-neural-signals-2-reading-and-filtering.md`.

| Where | What |
|---|---|
| `ephys/reader.py` | `open_probe`, `open_intan`: a recording in microvolts, with its sites. `check_sites` against the database |
| `ephys/params.py` | What may stand in a `preprocessing_ap` or `preprocessing_lf` parameter set |
| `ephys/chain.py` | `find_labels`, `filtered`: the filters and the bad channels, on a recording and no table |
| `ephys/preprocessing.py` | `look`: one probe in one segment, its channels or the reason there are none |
| `ephys.Preprocessing` | One row for each probe, segment, band and parameter set, and a `Channel` for each electrode |
| `ephys.PreprocessingChoice` | A person's own parameters for one probe in one segment |
| `ephys.held_preprocessing(key, band)` | **Which row holds.** The later parts ask here and no other way |
| `ephys.filtered_recording(key)` | **What the later parts call** for the filtered samples, in float32 microvolts |

## For the person who looks at the first real recording

The labels have only been tried on synthetic noise. Row 45 of `docs/hardware-checks.md` is the check. **These are not
found, and nothing warns of them:** the channels outside the brain pass as `good`, and go into the median, where

- less than about a fifth of the probe is in the brain;
- the whole probe is outside it;
- one shank of four is outside it, since the sites are taken in order of depth across all shanks.

A probe with no channel labelled `out` is ordinary. It has no warning, so it does not tell these apart from a probe
that is wholly in the brain. And in the LF band sites in the brain may be labelled `out`, where the field turns over
along the probe. There only one thing follows from it: a dead channel among them is not interpolated.

**To put a label right,** in Python, for one probe in one segment:

    from wl_xsavefile.schema import ephys
    ephys.activate()
    key = (ephys.SegmentConfig & {...}).fetch1("KEY")
    ephys.choose_preprocessing(key, "ap", {"labels": {17: "out", 18: "out"}})

The numbers are the recording's channels, not electrodes. What is left out is as in the default set, so give both the
labels and any threshold in one call. The next daemon pass looks again. The first row stays. There is no `wlxsf`
command for it, as there is none for any parameter set.

## How it behaves

- **Which row holds:** the choice made last for that band, by its time, or the default set. To go back, choose the
  older set again, or `{}` for the default. A choice holds from the moment it is made: until the next pass its row is
  not there, and the default's must not be used for it.
- **A `problem` and no channels:** sites that disagree with the database, a file that cannot be read, a segment
  shorter than one stretch, no sites, no good channel left, a reference that is not built, a label for a channel the
  probe lacks, an Intan that stimulated. The probe's other band and the other probes have rows of their own: a
  Neuropixels 1.0 without its LF file has its AP band.
- **Files that are gone, and every fault of the machine, raise and record nothing,** as for `ProbeClock`. The key then
  stands in `error` until a person clears it.
- The daily report names each `problem` that holds, for the week after the session landed. The listing for wl.works
  does not, and no NWB file waits for these rows.
- **Freeing scratch waits for it**, by a condition of its own, `bad_channels_looked_for`. A force overrides it. A row
  with a `problem` is done; a key in `error` is not. A probe that no insertion was placed for is not waited for.
- The stage runs after the link stage of the same pass, since that places the probes. It does not wait for a clock
  found by the wave: labels do not depend on time.
- **A link that changes takes the rows with it,** and the next pass looks at the probe it now names. Not where a
  person has made a choice: then the correction stops with an error, on every pass, until the choice is deleted.
- A file that two insertions share is looked at once for each.
- The samples are not kept. SpikeInterface makes them from the raw files when they are read, by the version installed
  then; `software` says which version found the labels.
- Both chains are the same however a recording is cut up to be read, but for the first and last few milliseconds of a
  file: to 0.1 uV where no channel's offset is over 1 mV. The difference grows with the offset, which the margins of
  the first filter cut off. Measured on synthetic noise, at most 0.09 uV in the AP band and 0.04 uV in the LF band at
  1 mV, and by the review's measurement 0.28 uV and 0.14 uV at 5 mV.

## Chosen on the way

- SpikeInterface's own SpikeGLX reader is not used: it joins two runs of one folder, has wrong gains for a part of the
  channels, and gives the LF file the AP file's channels.
- SpikeInterface aligns the LF band of a Neuropixels 1.0 by thirteenths of a sample. Here it is twelfths, as in CatGT's
  source, by SpikeGLX's author: thirteen is the AP band's count (`ephys/reader.py`). The difference is 28 us at most,
  between the first and the last channel of a converter.
- An Intan says nothing of its sites, and its channels' sample times are not aligned (at most about 25 us apart).
- A channel is `good` if it was good in at least half the stretches. Otherwise it is the bad label it was given most
  often, and in a tie the first of `dead`, `noise` and `out`. So a channel that is dead in five stretches and noisy in
  the other five is `dead`.
- A bad channel without a live neighbour keeps its samples and stays out of the median.
- `check_sites` cannot see two channels swapped among the same electrodes.

## Left for later

- **No stage places an Intan's probe,** so an Intan session has no row, stimulated or not, and nobody is told of one.
  The `problem` for a stimulated one is there for when it is placed.
- Artifacts of stimulation (piece 2b-4), and the references `demux_cmr`, `destripe` and `local_cmr`.
- The AP chain takes 0.47 s for a second of 384 channels on one thread and 0.20 s on four; the labels 6 to 8 s for
  each probe and segment, in 2.3 GB for 8 hours.
