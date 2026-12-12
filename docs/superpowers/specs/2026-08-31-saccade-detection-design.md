# Saccade detection, and what seven detectors agreeing is worth

**Design spec, 2026-08-31.** Implements the second half of parent design spec
§7.2, which the eye spec
(`2026-08-30-eye-ohdpi-calibration-and-gaze-design.md`) deliberately excluded:
"Saccade detection is deliberately not in this spec."

Depends on the eye subsystem and the second-order calibration, both merged.
Gaze is a computation, never a stored array, and this spec does not change
that — but it does introduce the pipeline's **first stored derived array**, in
a form chosen so it is not a blob.

---

## 0. What this is for, and why it is not one number

Parent §7.2 states the purpose in one sentence: *"Their agreement rate is a
data-quality metric. Sessions where the two detectors diverge indicate
degraded tracking, surfaced automatically in the daily report rather than
discovered during analysis months later."*

That sentence was written for two detectors. **Seven run now** (ruled
2026-08-31), and that breaks the sentence's arithmetic completely: with two,
"they disagree" has one meaning; with seven there are twenty-one pairs, and
blending them into a single number destroys every reading that matters.

The reason is specific and known in advance. Parent §7.2 records it as a
caveat: *"U'n'Eye's pretrained weights come from datasets dominated by
video-based trackers. A dual-Purkinje tracker at 500 Hz has far lower noise,
so the input distribution differs meaningfully. Expect to fine-tune on
hand-labeled lab data (a post-January task)."* Until that fine-tuning
happens, U'n'Eye may disagree because **it** is miscalibrated for this rig,
not because tracking degraded — and a blended number would fire on every good
session in January, which is exactly when the metric needs to be trusted.

So agreement is a **suite**, computed pairwise, with the n-way blended number
kept beside it rather than instead of it. "Engbert–Kliegl and Otero-Millan
agree at 0.94 and both disagree with the CNN" is a diagnosis. "Agreement:
0.71" is not.

---

## 1. The label taxonomy

Eight labels per sample, assigned by **strict precedence**, because a sample
can qualify for several and an unstated overlap is how two definitions of one
fact are created.

| Order | Label | Where it comes from |
|---|---|---|
| 1 | `blink` | the pupil not found — what the tracker wrote (`ohdpi.TrackerLoss`) |
| 2 | `invalid` | any other validity-mask criterion (§2) |
| 3 | `saccade` *or* `microsaccade` | a detected event, split by amplitude at the threshold |
| 4 | `pso` | post-saccadic oscillation, in the window following a saccade (§2.5) |
| 5 | `pursuit` | a detected smooth-pursuit segment |
| 6 | `drift` | slow fixational motion, where a detector distinguishes it |
| 7 | `fixation` | everything else |

`saccade` and `microsaccade` share one precedence level deliberately: they are
a **split**, not a ranking. A sample inside a detected event is one or the
other by that event's amplitude — never both, and never in contention.

**`pso` sits below the saccade it follows and above everything slow**, which
is what makes lens wobble nameable instead of arriving as a spurious
microsaccade (§2.5). **`drift` and `pursuit` are refinements of what was
previously all `fixation`** — a still eye, a slowly drifting one and a
pursuing one are three states, and on a 500 Hz dual-Purkinje tracker the
difference is measurable rather than notional.

**Not every detector can emit every label**, and that is a first-class fact
rather than a wrinkle — see §3.1 and §6.1.

**`blink` outranks `invalid`, and the order is load-bearing.** A blink *is* a
validity failure, so generic-first would mean no sample is ever labelled
`blink` and the label would be dead code that looks alive.

**`blink` reads the rule `EyeQuality` reads,** `ohdpi.TrackerLoss`: a sample
whose pupil was not found. One rule, never two: a second blink definition free to drift from the one the daily report
already publishes is precisely the defect this repository names most often.
*Until 2026-10-11 both read `DataQuality` below 100 alone, which OpenIrisDPI
writes as 100 through every blink (`2026-10-11-eye-loss-design.md`); true when
written.*

**Microsaccade is an event property, not a sample property.** You cannot
classify a sample by amplitude; only an event has one. So detection runs
first, amplitude is measured second (§3), and every sample of an event
inherits the event's class. The threshold is a paramset parameter, default
1.0° — the conventional cut, and one this lab will want to move.

---

## 2. The validity mask, and why it gets its own table

OpenIrisDPI's tutorial notebook lists five criteria: eye open, gaze within a
plausible region, plausible speed, no frame discontinuity, and then invalid
regions expanded with short surviving epochs dropped. *Eye open is read since
2026-10-11 by `ohdpi.TrackerLoss`: a blink, or a lost reflection -- P1 or P4
written as 0, or `DataQuality` below 100 -- which is `invalid`
(`2026-10-11-eye-loss-design.md` §3 and amendment 8). Each blink's flanks are
padded as `invalid` too, 50 ms before the pupil is lost and 80 ms after it
returns (`2026-10-11-blink-padding-design.md`).*

**None of them involves a detector.** They depend on the raw recording and the
calibration alone. That is why the mask is its own Computed table
(`EyeValidity`) with its own `eye_validity` paramset, rather than living
inside each detector's paramset.

The alternative was considered and rejected: with mask parameters inside each
detection paramset, seven detectors can silently run against seven different
masks, and the agreement metric would then be comparing **masks as well as
detections** — measuring the thing it exists to hold constant. Sharing one
mask makes `invalid` and `blink` identical across every trace *by
construction*, so a disagreement can only be a detector disagreement. The
cost, stated: detection's primary key carries two paramset columns, and
detection rows multiply with validity paramsets. With one mask, seven
detectors and three traces that is 21 rows per session.

**Criterion 4 is implemented and unit-tested, and it cannot fire end to end
today.** `read_ohdpi` reports `frame_gaps` as `(row, n_missing)` pairs rather
than refusing a recording over a dropped frame — built 2026-08-31 for exactly
this consumer — and `eye/detect/validity.py` consumes them, widening the
excluded window to the velocity estimator's own `_HALF_WINDOW`
(`tests/eye/detect/test_validity.py` covers it). A velocity computed across a
gap is a spurious saccade, which is why detection must run per valid epoch
rather than over a trace with the gaps papered over.

*This paragraph claimed the opposite until 2026-09-01 — "criterion 4 already
has its input", full stop — and the whole-branch review is what caught it.*
The refusal `read_ohdpi` gave up did not disappear; it moved one layer out.
`timebase/extract.py::extract_ohdpi` raises `ValueError` on any non-empty
`frame_gaps`, `timebase/segments.py::scan_system` does not catch it, and
`schema/timebase.py::SystemTimebase.make()` wraps only `fit_rate` in its own
`try`. So a recording with one dropped frame gets no `SystemTimebase` row for
`ohdpi`, therefore no `core.Segment` — and `EyeValidity.key_source` requires
one. The only value `EyeValidity.make()` can ever hand `validity_labels` is
`frame_gaps=()`.

**That is a dependency on the timebase subsystem, not a gap in this one.**
`extract_ohdpi`'s own comment argues the refusal is correct *there*: a frame
index IS a time on that line, so every barcode edge after a gap would name a
sync time that never happened, and the alignment would be silently wrong for
the whole session rather than visibly absent. Whether a dropped frame should
therefore reject the whole recording — rather than the gap-aware segmentation
that same comment names as "a real option and a `core.Segment` decision" — was
put to the repository owner.

**Answered 2026-09-01: gap-aware segmentation.** Each contiguous run of frames
is decoded and fitted as its own segment, so a dropped frame costs the frames
around it rather than the session, and no edge is ever dated from an index
that crossed a gap. That is a timebase-subsystem change with its own design
questions — how a multi-segment recording presents to everything downstream
that assumes one segment per system, and what happens to a barcode straddling
a gap — so it gets its own spec and plan rather than being improvised into
this one. `extract_ohdpi`'s own comment asked for exactly that restraint.
**Criterion 4 becomes reachable when that work lands, and not before.**

The intermediate state is worth naming: until then a recording with one
dropped frame is refused by `extract_ohdpi` and leaves no `RejectedSegment`
row, so it exists only as a line in `run_once`'s error list. That is a second,
smaller defect in the same area, and it belongs to the same piece of work.

**Real data has not exercised it either.** The reference recording
(`OpenIris-2024Jul31-114628.txt`) has **zero** frame gaps across its 1,177,799
rows, measured 2026-09-01. So even a pipeline that admitted such recordings
would have nothing on file to test this criterion against.

Criterion 2's "plausible region" and criterion 3's speed ceiling are rig
parameters with no measured value yet; §11 records that.

**Added 2026-09-27: a sixth criterion, `non_finite`, which is not one of
OpenIrisDPI's five but a data-integrity guard.** A sample whose gaze, velocity
or quality flag is not a finite number is `invalid`.
- **Why it was needed.** Each of the five compares a value against a
  threshold, and a NaN compares false against all of them. Until this date a
  sample with no gaze at all was offered to every detector as usable. NSLR's
  final whole-branch review found it (NSLR spec §8 item 6).
- **Velocity is tested directly.** One NaN gaze sample spoils the velocity
  estimate two samples either side, and `dilate_samples` may be set below
  that.
- **A missing quality flag is `invalid`, not `blink`.** A blink is a failure
  the tracker declared, and a missing flag declares nothing.
- **It has its own column**, `EyeValidity.frac_non_finite`, so the
  bookkeeping does not blame region or speed for a missing value.
- **No versioning was needed.** No validity row existed outside test databases
  (the requester, 2026-09-27), so the criterion was added without a new
  paramset.
- **It changes nothing on the lab's data so far.** The reference recording has
  no non-finite gaze, velocity or quality value in either eye (measured
  2026-09-27), so its mask is unchanged.

**Added 2026-09-28: tracker glitches are repaired before the mask is built**
(the requester's decision; handoff `docs/handoffs/2026-09-28-gaze-glitches.md`).
A glitch is gaze that leaves and comes back in under `max_glitch_ms` (10 ms),
each jump faster than criterion 3's own speed ceiling, sample to sample.
It is replaced by the straight line between the samples either side
(`eye/detect/glitch.py`).
- **Why criterion 3 missed them.** It reads the shared five-point velocity,
  which reports a one-sample excursion of `A` degrees as about `A * fs / 6`:
  a 10° glitch at 500 Hz reads about 830 °/s, under 1000 °/s.
- **Why they mattered.** On the reference recording about 2,000 passed the
  mask per eye, inside 1–20% of each detector's saccades, depending on the
  detector. Those saccades sat far above the main sequence: median +1.8 to
  +2.5 sd for Engbert–Kliegl and Nyström–Holmqvist, +1.0 sd for BMD.
- **Why repaired, not withheld.** Withheld and widened like the other
  criteria, each glitch dropped the saccade it fell inside, real ones
  included. Repaired, the saccades containing one sit close to the main
  sequence (median +0.3 to +0.6 sd for all three), and saccades that were
  only a glitch disappear.
- **It is not a criterion.** Repaired samples stay usable. The share is
  stored as `EyeValidity.frac_glitch_repaired`: 0.93% (left) and 0.76%
  (right) on the reference recording.
- **One place.** `EyeValidity` and `EyeDetection` read gaze through one
  function, `schema/detect.py::_repaired_gaze`, so the mask and every
  detector see the same repaired gaze.
- **Its cost.** Stored gaze-derived values at a repaired sample, including an
  event's start or end position, are interpolated, not measured.

---

## 2.5 Post-saccadic oscillation is not an edge case on this instrument

**Measured on a dual-Purkinje tracker, against a scleral search coil.** Deubel
& Bridgeman recorded saccades simultaneously with both and found "considerable
dynamic deviations during and immediately after the saccade, which we ascribe
to the movements of the eye lens relative to the optical axis of the eye",
with retinal image displacement from lens movement alone "as large as 0.5 deg"
— larger at near accommodation, smaller in older subjects
(*Vision Research* 1995, [10.1016/0042-6989(94)00146-d](https://doi.org/10.1016/0042-6989(94)00146-d)).

That is this rig's instrument and P4 is this pipeline's signal. **0.5° is half
the default microsaccade threshold**, so lens ringing after every real saccade
lands squarely in microsaccade territory. A detector that does not model it
will report those samples as a microsaccade, and it will do so immediately
after every saccade, systematically, in a way no amount of averaging removes.

**And the disagreement it causes is arbitrary rather than informative.**
Nyström & Holmqvist found glissades in "about half of the saccades", mean
duration close to 24 ms, and concluded that researchers "must actively choose
whether to assign the glissades to saccades or fixations; the choice affects
dependent variables such as fixation and saccade duration significantly.
Current algorithms do not offer this choice, and their assignments of each
glissade are largely arbitrary" (*Behavior Research Methods* 2010,
[10.3758/BRM.42.1.188](https://doi.org/10.3758/BRM.42.1.188)).

Two consequences for this design, and they are the reason `pso` is a label
rather than a footnote:

1. **The assignment is an explicit parameter, never a default.** Whether a
   `pso` run counts as saccade or as fixation is stated per comparison (§6.1),
   which is precisely the choice Nyström & Holmqvist say algorithms fail to
   offer.
2. **Without it, the agreement metric measures glissade-handling conventions
   rather than tracking quality** — in half of all saccades. The metric exists
   to flag degraded tracking; a systematic artifact of the instrument firing it
   on every good session would make it worthless in exactly the month it is
   needed.

The refractory window has an empirical basis rather than a guessed one: ~24 ms
mean glissade duration, against ≤0.5° of lens displacement. Its value is a
paramset parameter and the lab's own recordings settle it, since Deubel &
Bridgeman found the magnitude varies with accommodation and with age.

---

## 3. The detector interface

A registry, following `timebase/extract.py::EXTRACTORS`' precedent, whose set
equality against the registered paramsets is this subsystem's completeness
claim:

```python
DETECTORS: dict[str, Detector]              # name -> callable + declared vocabulary
def detect(gaze_deg, velocity, valid, params) -> list[LabelledInterval]
```

> **Amended 2026-09-06 by the Nystrom-Holmqvist build.** The signature above
> is stale. `Detector.detect` (and every registered `DetectFn`) is now
>
> ```python
> def detect(gaze_deg, velocity, valid, fs_hz, params) -> list[LabelledInterval]
> ```
>
> `fs_hz` — the recording's own sampling rate — sits between `valid` and
> `params`, added because Nystrom-Holmqvist's own durations are Table 2's
> milliseconds, not samples, and converting one to the other needs the rate.
> Engbert-Kliegl and Otero-Millan already express their minimum durations in
> samples, so both accept the argument and ignore it; NSLR and REMoDNaV are
> expected to need it for the identical reason once written (`registry.py`'s
> own `DetectFn` docstring names both).
>
> **Positional, not a paramset key — a deliberate choice, not an oversight.**
> A paramset is immutable and content-addressed, so a value stored on one is
> part of what makes two paramsets the same or different. The sampling rate
> is a property of the RECORDING, not of a detector's own tuning: two
> sessions recorded at different rates should be free to share one
> `eye_detection` paramset, and an `fs_hz` field on that paramset would force
> a new paramset per rate for parameters that never actually changed.
> Recorded here, where a reader of this interface's own shape will look
> first; `registry.py::DetectFn`'s own docstring carries the identical
> reasoning where the type itself lives.

**Velocity is computed once, upstream, and passed in.** Every
threshold-based method inherits its differentiator, and if each filtered its
own way the agreement metric would compare *differentiators* as well as
detections — the same argument as measuring amplitude centrally, one level
further upstream. The validity mask's speed criterion needs velocity anyway
(§2), so it exists before any detector runs. **This is the single most
consequential preprocessing decision in this spec**: it is what makes a
disagreement attributable to a method rather than to a smoothing window.

**Detectors return labelled intervals. Shared code measures them.** Amplitude,
peak velocity and duration are computed once, downstream, identically for all
seven, so a disagreement is never a disagreement about measurement.

> *Amended 2026-09-27 (the requester's decision, design spec
> `2026-09-27-nslr-design.md` §4).* Shared code still measures every
> detector's intervals, but no longer identically for NSLR's per-eye
> saccade runs. NSLR's runs end one sample before the eye lands, so each is
> measured up to its landing sample. A run under 10 ms is stored with no
> amplitude or peak velocity. The landing rule is declared on the detector's
> registry entry and the floor in its paramset;
> `eye/detect/measure.py::measure_event_run` applies both. Every other
> detector, and every conjunction trace, is measured exactly as before.
> *Corrected 2026-09-27, the same day: by the requester's second decision
> NSLR's conjunction takes its 10 ms floor too, though not its landing
> rule. Every other detector's traces are measured exactly as before.*

### 3.1 Seven detectors, and what each can say

| Detector | Vocabulary it can emit | Source |
|---|---|---|
| Engbert–Kliegl | saccade / microsaccade | reimplemented |
| Otero-Millan | saccade / microsaccade | reimplemented (see below) |
| Nyström–Holmqvist | saccade / pso / fixation | reimplemented |
| NSLR | saccade / pso / pursuit / fixation | reimplemented |
| REMoDNaV | saccade / pso / pursuit / fixation | reimplemented |
| Bayesian microsaccade detection | microsaccade / drift | reimplemented |
| U'n'Eye | saccade | **vendored** (§8) |

> *Amended 2026-09-26: REMoDNaV is registered — spec
> `2026-09-26-remodnav-design.md`. Its fidelity check proves it labels every
> sample as `remodnav` 1.1.2 does, given that package's own signals, on five
> synthetic traces (500 Hz seeds 1–3, 1000 Hz seeds 4–5).*

> *Amended 2026-09-27: NSLR is registered — spec
> `2026-09-27-nslr-design.md`.*

> *Amended 2026-09-27: Bayesian microsaccade detection is registered — spec
> `2026-09-27-bmd-design.md`. Its vocabulary is `saccade / microsaccade /
> drift`, not the `microsaccade / drift` this table gives it: BMD analyses
> only the fixation stretches between Engbert–Kliegl's saccades, and stores
> those saccades as its own `saccade` (BMD spec §3.1, §4).*

> **Corrected 2026-09-01, by reading the reference implementation.** This
> table gave Otero-Millan `microsaccade` alone and called its source "ported
> from a BSD-3 reference". Both were wrong, and the download settles it.
>
> The package (`otero-millan_et_al_microsaccade_detection.1.1.zip`, from the
> Martinez-Conde lab) exposes `recording.FindSaccades()` on classes named
> `SaccadeDetector` / `SaccadeDetectorCluster` — *"Implementation of the
> saccade detection method"*. **The only amplitude threshold in the algorithm
> is a lower noise floor**: a candidate cluster is accepted as saccadic when
> its mean displacement exceeds 0.2°. There is no upper bound and no 1° cut
> anywhere in the package. The "microsaccade" framing comes from the bundled
> `Example.m`, whose main-sequence plot sets `xlim [0 1]` and whose legend
> reads "Microsaccades" — the use case, not the detector.
>
> So its vocabulary matches Engbert–Kliegl's exactly, which makes that pair
> the cleanest possible first exercise of §6: two independent methods with the
> same expressive power, comparable with no coarsening and no exclusion.
>
> The reliability claim below survives. `silhouette()` is inherently
> per-observation; the reference computes it per peak and keeps only
> `mean(...)` as a session statistic, so a per-detection value is available in
> the method and this project's reimplementation retains it — which is what
> `EyeDetection.Run.reliability` was reserved for.

> **Added 2026-09-02, from implementing it: this method's cluster count is
> DECIDED by its stopping rule, not converged to.** Otero-Millan runs k-means
> for 2, 3, ... clusters and stops as soon as the mean silhouette fails to
> improve by more than 1%, with that silhouette computed on the BINARISED
> partition `min(index, 2)` — saccades against everything else. Splitting the
> slow mass finer leaves the binarised partition unchanged, so the count grows
> only while the FAST cluster's membership is still moving.
>
> Measured on the reimplementation, over 200 (fixture, seed) pairs: **167 have
> a cluster count that changes if the 1% margin is moved to 0% or 20%.** An
> independent measurement over a different fixture mix put it at 173 of 200;
> the exact count depends on the fixtures, the ~85% does not. The margin is not
> a rounding guard — it picks the answer on most traces.
>
> Two consequences this spec has to carry. **A real but small population is
> lost rather than partially kept**: it never gets its own cluster, and is then
> judged by the mean displacement of whichever cluster absorbs it. That floor
> is a cluster MEAN, so a cluster's sub-floor members ride in on its average —
> measured, 17 of 180 synthetic traces store an event below the 0.2° floor, the
> smallest 0.027°, and `reliability` does not reliably flag them. And **this is
> faithful**: it is the reference's own rule, reimplemented, not a defect
> introduced here. That is exactly the situation §3.2 warns about, one level
> deeper than it anticipated — the method itself, not only a reimplementation
> of it, can produce a disagreement that looks like a finding. Any validation
> of this detector against the paper's reported statistics has to be read with
> the margin's sensitivity in hand.

**Vocabularies differ, and that is a first-class fact.** A detector that
cannot emit `pso` is not disagreeing with one that can; it has nothing to say.
Each registry entry therefore declares the labels it produces, and §6.1 makes
every comparison happen in a vocabulary both sides can express.

The three that were in this spec's first draft carry their original
justification: **Engbert–Kliegl** is the zero-dependency baseline every other
method is benchmarked against; **Otero-Millan** is threshold-free with a
per-detection reliability index, by the author of OpenIris itself; **U'n'Eye**
is a CNN at human-level accuracy validated on *Macaca mulatta*. The four added
2026-08-31 each close a specific gap:

- **Nyström–Holmqvist** ([10.3758/BRM.42.1.188](https://doi.org/10.3758/BRM.42.1.188))
  — adaptive thresholds, settings-free, and the first method here that names
  glissades at all. On this instrument that is not a refinement (§2.5).
- **NSLR** ([10.1038/s41598-017-17983-x](https://doi.org/10.1038/s41598-017-17983-x))
  — segmented linear regression that "simultaneously denoises the signal and
  determines event boundaries", O(n), adding pursuit and PSO.
- **REMoDNaV** ([10.3758/s13428-020-01428-x](https://doi.org/10.3758/s13428-020-01428-x))
  — adaptive, robust to temporally varying noise, saccades/PSO/fixation/pursuit.
- **Bayesian microsaccade detection**
  ([10.1167/17.1.13](https://doi.org/10.1167/17.1.13)) — the only probabilistic
  member. It "returns probabilities rather than binary judgments", models
  **drift** as an explicit state, and was validated on Dual Purkinje Image
  data, "whose higher precision justifies defining the inferred microsaccades
  as ground truth"; at EyeLink-comparable noise it recovered true microsaccades
  with 54% fewer errors than velocity thresholding. Its posteriors are what
  let the consensus suite carry soft measures rather than hard-label votes
  alone.

### 3.2 Reimplemented, not vendored — and the risk that carries

**Everything except U'n'Eye is this project's own code.** The principle:
vendor what cannot be reproduced, reimplement what a paper fully specifies. A
trained CNN's weights are the artifact and cannot be rewritten from the paper,
which is why U'n'Eye is vendored and nothing else is. Three things this buys:
one shared velocity estimator across all seven rather than seven private ones;
no licence question in any code that runs (NSLR's classification half is
AGPL-3.0 and its segmentation half declares no licence — reimplementing
dissolves that entirely); and no dependency on repositories last touched in
2019 and 2020.

> **Corrected 2026-09-27, by reading both repositories' own `LICENSE` files
> and PyPI's release metadata (design spec `2026-09-27-nslr-design.md`, its
> preamble, before §0).** This paragraph said NSLR's "segmentation half
> declares no licence." Both halves are AGPL-3.0: `gitlab.com/nslr/nslr`'s and
> `gitlab.com/nslr/nslr-hmm`'s `LICENSE` files are each the GNU Affero
> General Public License, version 3, and `slow_nslr.py` itself opens
> "Released under AGPL-3.0". PyPI's `nslr` 0.0.5 does leave its licence field
> empty — its `PKG-INFO` prints `License: UNKNOWN` and `setup.py`'s `setup()`
> call sets no `license` key — which is plausibly what this paragraph read.
> Reimplementing still dissolves the question, as the sentence above argues;
> what it dissolves is a real AGPL-3.0 obligation on both halves, not a
> licence-free one on either.

**The risk it carries is specific and must be designed against: a buggy
reimplementation is indistinguishable from a genuine detector disagreement.**
Seven methods whose whole purpose is to be compared, six of them written here,
means a reimplementation defect does not look like a defect — it looks like a
finding, and it looks like exactly the finding this subsystem exists to
surface. Mitigation is not optional:

- **Published output statistics are checkable predictions.** Nyström &
  Holmqvist report glissades in about half of saccades at ~24 ms mean
  duration; a reimplementation that produces neither is wrong regardless of
  whether it runs.
- **Permissively licensed implementations are test-time oracles**, the pattern
  this repository already uses when SpikeInterface validates the synthetic
  generator's output. REMoDNaV is MIT and on PyPI: a development dependency
  used to check our output, never a runtime dependency and never shipped.

  > **Corrected 2026-09-01.** This bullet also named Otero-Millan's reference
  > as BSD-3-Clause and therefore a usable oracle. It is neither. The archive
  > is **MATLAB**, so it cannot be a dependency of a Python suite at all; and
  > it contains **no licence file**, with the download page stating no terms —
  > absent a grant, all rights are reserved, so it is not permissively
  > licensed either. Otero-Millan therefore falls into the same bucket as BMD
  > below: validated against the paper's own reported statistics. The MATLAB
  > remains readable as a specification of the algorithm, which is how the
  > vocabulary error above was found; reading it is not redistributing it.
- **BMD has no usable oracle** — its reference is C++ and unlicensed — so it
  is validated against the paper's own simulated-data claims instead, and its
  rows are marked provisional until it is.

  > *Superseded for BMD, 2026-09-27 (spec `2026-09-27-bmd-design.md`,
  > preamble and §5.1).* The requester has the authors' permission to use
  > their code and data for testing. The tests build their C++ and hold this
  > implementation to it change point for change point. So BMD now has an
  > exact oracle, and nothing of the authors' is committed or shipped. **Its
  > rows stay provisional on the other ground**: an exact reimplementation
  > cannot show that the model fits monkey data, and only a calibrated
  > session can (BMD spec §4).

  > **Added 2026-09-02: Otero-Millan's rows are provisional on the same
  > terms, and this is not a suspicion about the reimplementation.** It was
  > measured against its paper (§11 item 5) and the result is that **no
  > oracle-free statistic yet found discriminates it on an uncalibrated
  > recording.** The microsaccade rate passes and is worth keeping, but it is
  > a *band*: a detector finding the right number of wrong spans clears it
  > identically. The main-sequence check that was supposed to do the
  > discriminating was withdrawn as invalid — a random-span null scores higher
  > than the detector on it, and a detector with both acceptance gates removed
  > higher still.
  >
  > **The rule that episode establishes, which applies to BMD next: an
  > oracle-free statistic is worthless until a null has been run against it.**
  > A statistic adopted because it "is a property of real X that no artefact
  > reproduces" is a claim about a null, and building the null is cheap.
  > Build it before the check, not after.
  >
  > **What would lift the marking**, in order of value: a **calibrated
  > session**, which is what the paper's own strongest validation display —
  > the bimodality of the amplitude distribution — needs in order to place its
  > modes; or hand-labelled ground truth, which the paper's 62%/78% error
  > reductions need. Both detectors named here are blocked on the same missing
  > thing, so one calibrated recording unblocks both.

Each detector is one `ParamSet` row of type `eye_detection`, using the
existing `(paramset_type, paramset_idx)` table. Parent §7.2 puts revisability
here deliberately: *"Detection lives in its own Computed table keyed by
`paramset_idx`, so detection parameters are revisable per project without
recomputing gaze or touching anything upstream."*

**Detection reads gaze as a computation** — the raw `.txt` plus the
calibration map, through `gaze_trace`, never a stored trace. A session whose
calibration was `refused` has no gaze, so detection is refused too, with its
own stated reason, in the same first-class-refusal discipline the rest of
`eye/` uses.

---

> *Amended 2026-09-28 (the requester's decision; handoff
> `docs/handoffs/2026-09-28-runs-stay-on-usable-data.md`): **no stored run
> covers a sample the validity mask withheld.** `registry.Detector.detect`
> holds every detector to it, after the vocabulary check:
> - a run with withheld samples only at its ends is trimmed back to its
>   usable stretch;
> - a run spanning a withheld stretch, with usable data on both sides, is
>   dropped;
> - a glissade whose saccade was dropped or end-trimmed is dropped with it.
>
> Nyström–Holmqvist's saccade edges walked into blinks on the reference
> recording: 10% of its left-eye and 19% of its right-eye saccades. No
> other registered detector emitted such a run.*

## 4. Per eye, and the conjunction

Engbert & Kliegl's binocular criterion — an event must appear in both eyes
with temporal overlap — is the method's noise-suppression mechanism, not an
optional extra, and microsaccades are conventionally required to be binocular.
But every eye table here is keyed per eye, calibration can succeed for one eye
and be refused for the other, and running only binocularly would throw away a
one-eye session entirely.

So **both**, in one table: `trace : enum('left','right','conjunction')`.
Named `trace` rather than `eye` because a conjunction is honestly not an eye.

`key_source` yields `(session, validity_paramset, detection_paramset)` and a
single `make()` computes all three traces, mirroring `EyeCalibration.make()`,
which already computes both eyes in one call for the same reason: the raw
file is read once.

The conjunction is derived, never independently detected: an event survives
when the two eyes' events of the same detector overlap in time. A session with
one usable eye yields `left` or `right` and a **refused** `conjunction` row,
with the reason recorded — never a silent monocular fallback wearing a
binocular name.

> **Amended 2026-09-05 by the conjunction-shape design.** "An event survives
> when the two eyes' events of the same detector overlap in time" understates
> the criterion: it is not enough that the detector be the same, because
> stage 2's detectors can emit more than one kind of label apiece. The
> binocular criterion intersects runs **of the same kind**, where `saccade`
> and `microsaccade` are one kind and every other emitted label is its own.
> `fixation` is not intersected at all — `_insert_trace`'s fill paints it
> regardless of whether an intersection claimed the sample
> (2026-09-05 conjunction-shape design, §1, §1.2).

> *Amended 2026-09-28 (spec `2026-09-28-both-eyes-fallback-design.md`, the
> requester's decisions): "never a silent monocular fallback wearing a
> binocular name" still holds for a session with a refused eye, which keeps
> its refused conjunction row. Within a session where both eyes calibrated,
> the conjunction now falls back to the usable eye where the other's data is
> withheld, and a one-eye event the other eye could not have seen is kept
> whole. The fallback is not silent: `EyeDetection.Source` names the eye
> each stretch came from, `both`, `left`, `right` or `neither`.*

> *Decided 2026-09-28 (the requester): a two-eye event is at least as long
> as the detector's own declared minimum -- Engbert–Kliegl's 6 samples,
> Nyström–Holmqvist's and REMoDNaV's 10 ms, counted as they count it (5
> samples at 498.55 Hz) -- and never a single sample, for any detector
> (`schema/detect.py::_min_duration_samples`; handoff
> `2026-09-28-conjunction-floor.md`).*

---

## 5. Storage: runs as rows

This is the pipeline's first stored derived array, and it lands on the
guardrail this repository states most emphatically. From
`tests/schema/test_guardrails.py`: *"under DataJoint 2.x a bare `longblob`
declares a raw binary column, an inserted numpy array is stored as its string
repr — elided by numpy above ~1000 elements — and nothing raises on insert or
on fetch. Measured: 31,488 float32 values stored as 488 bytes,
unrecoverable."*

**So the trace is stored as runs, as rows** — `(run_start_row, run_end_row,
label)` — which is the same information losslessly, since a label trace is
piecewise constant. The per-sample array is `np.repeat`. Three consequences,
each of which is why this beats a blob:

- **No blob at all**, so the guardrail is satisfied by construction rather
  than by a round-trip test someone has to remember to write.
- **Queryable.** "Total microsaccade time this month", "sessions where
  `invalid` exceeds 20%" are `WHERE` clauses instead of a full-table scan and
  a decode. This is the same argument §4 of the second-order spec made for
  naming coefficient columns rather than storing a blob, and it held.
- **A structural invariant.** Runs must tile `[0, n_samples)` exactly, with no
  gap and no overlap, checkable on insert. A blob has no such property.

And a run of a `saccade` or `microsaccade` label **is** an event, so the run
row carries `amplitude_deg`, `peak_velocity_deg_s` and a nullable
`reliability` (Otero-Millan's; null for the other two). *(Amended 2026-09-27:
except an NSLR saccade run under 10 ms, per-eye or conjunction, which
carries neither measurement; see §3's amendment.)* The runs table is
therefore strictly more informative than the per-sample trace it encodes, not
a lossy substitute for it.

*Amended 2026-09-28 (spec `2026-09-28-saccade-geometry-design.md`): each event
row also carries `start_x_deg`, `start_y_deg`, `end_x_deg`, `end_y_deg` and
`direction_deg`. These are the gaze at the two samples its amplitude reads,
and the direction from one to the other, counterclockwise from rightward in
degrees. They are on exactly the rows that carry an amplitude.*

**Size, and a number that was an estimate and is now measured too.** The
reference recording is 1,177,799 rows — 39.4 minutes at the **498.55 Hz**
`read_ohdpi` derives from its own frame span, not the nominal 500 Hz quoted
elsewhere in this repository; the measurement below reports both, and the
row count that drives the size math is the same either way. As a uint8
per-sample array that is 1.18 MB per eye per detector — for contrast, the
gaze array the eye spec refused to store is ~38 MB, so the label trace is
~32× smaller and the objection does not transfer at the same magnitude.

This section's first draft reasoned from a typical rate — 3 detected events
per second, saccades and microsaccades together, each contributing its own
run plus the fixation run that follows it — to roughly **14,000 runs per eye
per detector, so ~294,000 rows per session across three traces and seven
detectors**, and called that figure extrapolated rather than measured, since
nothing had run a detector on a real recording yet.

**Measured 2026-09-01, against the reference recording itself** — the same
`OpenIris-2024Jul31-114628.txt` every other "1,177,799" in this spec already
names — through the real `validity_labels`/`velocity`/registered-detector
code, not a reimplementation
(`tests/schema/test_detect_populate.py::test_the_run_count_measured_against_the_reference_recording`).
One detector (Engbert–Kliegl, this subsystem's zero-dependency baseline),
three traces: **12,767 runs (left), 12,631 (right), 10,703 (conjunction) —
36,101 rows, one session, one detector.** That is about 14% below the
estimate's own implied single-detector figure (3 × 14,000 = 42,000), and
scaling the measured total up by seven detectors — 7 × 36,101 ≈ 252,700 rows
per session — lands about 14% below the original ~294,000 by that same
ratio. **The two "14% below" figures are not independent confirmations**;
scaling by seven is a linear rescaling of the one number actually measured,
not a second measurement. What they show is narrower but still real: the
original 3-events/second guess was the right order of magnitude for the one
detector now measured, and the runs-as-rows decision does not need
revisiting on the strength of this number — a few hundred thousand rows per
session is unremarkable for a relational table, which was the entire
argument for rows over a blob in the first place.

**And the split, measured beside the count.** Those runs carry
2,499/3,473 saccade/microsaccade on the left trace, 2,069/3,523 on the right
and **1,731/2,819 on the conjunction** — the conjunction's being the one that
depends on §5.1's rule as well as on the calibration scale, since its label
is `classify` over the intersection's own amplitude.

> **The conjunction figures were corrected 2026-09-01, twice, and it is worth
> saying why rather than overwriting them.** This section first stated
> **11,444 (conjunction) — 36,842 rows**, and §11's own recap repeated the
> total. Those were measured before the binocular intersection inherited the
> detector's `min_duration_samples` floor (whole-branch review, finding H3),
> which drops 402 of 4,952 raw intersections and 741 stored runs with them:
> re-measured, **10,703 and 36,101**, which is what stands above. The left
> and right figures never moved, then or since. The conjunction's SPLIT moved
> separately and for a different reason — 1,731/2,819 originally, 2,209/2,341
> under the precedence rule §5.1 records, and back to **1,731/2,819** now that
> the label comes from the intersection's own amplitude again. The run COUNT
> did not move with either label change, which is what makes these two
> independent facts rather than one restated.

**Why a number could be measured at all without a validated calibration for
this recording.** No `.bhv2` file and no known fixation-target positions
exist for it, so nothing has fit or validated a real `CalibrationMap` here.
What makes the run count measurable anyway:
`engbert_kliegl.py::detect_engbert_kliegl` thresholds
`(v_x/eta_x)**2 + (v_y/eta_y)**2` against 1, where each `eta` is
`lambda_ * _median_scale(v)`. `velocity()` is linear in gaze and
`_median_scale` is homogeneous of degree 1, so scaling gaze by any positive
constant scales `v` and both `eta`s by that same constant — the ratio, and
therefore the detected event set, is unchanged. **Verified directly, not
only argued**: the same fixed validity mask, with velocity built from the
same raw geometry at two scales three-fold apart, produces byte-identical
detected spans (same test, above). So a `CalibrationMap` with a plausible,
stated, but unvalidated scale — chosen so the recording's own 99th-percentile
gaze excursion lands at 15°, inside the mask's own ±20°/±15° region — is
enough to measure the COUNT honestly, even though it is not enough to trust
any one event's exact amplitude.

**That margin is thinner than it looks, on the axis that binds.** The
heuristic pins whichever raw axis is LARGER to 15°. Here that is x, landing
at 15.0° against a 20° width limit — a 25% margin. But y lands at 14.3°
against the tighter 15° HEIGHT limit, a margin of 4.4%. Comfortable on the
axis that was pinned; thin on the axis that actually constrains. That ordering
is a property of this recording's aspect ratio rather than of the heuristic: a
recording whose y excursion exceeded its x would pin the tighter limit at zero
margin, and the heuristic would need replacing with one that scales against
both limits rather than one. The count is stable across the sweep below, so
the thin margin does not move this measurement — but it is not a margin the
code guarantees for the next recording.

**What the scale is not free of.** `validity_labels`' region and speed
criteria are absolute-degree thresholds, not scale-invariant, so a
sufficiently wrong scale changes which samples the mask claims and therefore
what the detector ever sees. Swept across a plausible range (0.25×–2× the
chosen scale, mask recomputed at each point, left eye): the run count moved
between 8,804 and 13,746 against 12,767 at the chosen scale — bounded, not a
cliff, as long as the scale stays within roughly a factor of two of a value
that puts the bulk of the trace inside the plausible region. Push it further
(4× the chosen scale puts 96% of the trace outside the REGION specifically,
and 97% outside by all five validity criteria together, leaving 843 runs) and the count
collapses — the mask doing its job on a scale that is no longer plausible,
not a flaw in the count.

**What remains uncertain, now that the count itself is not.** This measured
one detector of seven — the other six may move the per-detector average, in
either direction, by more than the ~14% the one measured detector agrees
with the original estimate by, and nothing here should be read as evidence
about them. And the saccade/microsaccade SPLIT, unlike the run count, is
*not* scale-invariant: `classify` thresholds an absolute degree amplitude,
so which runs are `saccade` versus `microsaccade` depends on exactly the
calibration scale this recording does not have — measured directly, the same
5,972 left-eye events split 2,499/3,473 at the chosen scale and 3,981/1,991
at three times it. The run COUNT does not move with that choice; the LABEL
on any one run can.

### 5.1 The conjunction trace measures a shorter interval, and is not poolable

**A conjunction event's amplitude is smaller than the same event's amplitude
on either eye — systematically, by construction — and that is a property of
the trace rather than a caveat.** A conjunction event is the *intersection* of
the two eyes' events (§4), so its `[run_start, run_stop)` is contained in the
left eye's own event for that saccade, and its `amplitude_deg`,
`peak_velocity_deg_s` and duration are all measured over that shorter
interval, on the left eye's gaze. One eye is named rather than the two
averaged because no cyclopean trace has ever been calibrated in this
repository; an average would measure a position nothing here validated.

Measured on the reference recording, Engbert–Kliegl at default parameters:
the conjunction's **median event amplitude is 0.584° over 11 samples, against
0.607° over 14 samples on the left-eye trace it is measured from** (same test
as §5's run counts, Part 3).

That makes the conjunction *coherent* — its boundaries, its measurement and
its label all describe one interval — and it makes it a **different
population** from either eye's. **Conjunction rows must not be pooled with
per-eye rows when §6.5 fits a main sequence**: mixing two amplitude scales
biases the fit toward the shorter one, and a saturating fit is where that bias
is least visible in the residuals. `SaccadeMainSequence` is keyed per `trace`
(§6.5.2), so the shipped tables cannot make this mistake by themselves; an
ad-hoc query that groups across traces is where it bites.

**The label follows the same interval, under the detector's own rule.** For a
detector declaring the whole amplitude split, a conjunction run's `label` is
`classify` applied to that run's own stored `amplitude_deg` — derived once,
from the number that is stored, so a stored label cannot contradict the
amplitude stored beside it, and it is literally the rule that detector labels
its own per-eye intervals with. Not the two eyes' labels combined: that ranks
the `saccade`/`microsaccade` pair §1 calls a split rather than a ranking, and
defaults the `pso` assignment §2.5 says must never be defaulted. Where a
detector's declared vocabulary is **not** a split by amplitude — any
vocabulary containing `pso`, `pursuit`, `drift` or `fixation` — the
conjunction's label is **not decided**, and `EyeDetection.make()` raises
rather than choosing one: that choice belongs in §6.1's `pso_as` parameter,
stated per comparison.

> **Amended 2026-09-05 by the conjunction-shape design.** The paragraph
> above is superseded: a conjunction's label is now decided for every kind,
> not only for the saccadic amplitude split, and `EyeDetection.make()` no
> longer raises on a vocabulary containing `pso`, `pursuit`, `drift` or
> `fixation`. Each non-saccadic kind labels itself — when both eyes
> independently call a stretch the same kind, that agreement supplies the
> label, with no detector rule and no arbitration to apply. A binocular
> glissade is stored as `pso`, exactly as a binocular saccade is stored as
> `saccade`, and `pso_as` is not consulted at storage time at all: it
> remains a comparison-only parameter (§6.1, unchanged). The conjunction
> trace's vocabulary is therefore the detector's vocabulary, not a subset of
> it. The degenerate-split reasoning immediately below is unchanged and
> still applies to the saccadic kind specifically
> (2026-09-05 conjunction-shape design, §1, §3, §7).

**Where a detector declares HALF the split, the cut is not made at all and
the conjunction takes that half.** §3.1 gives U'n'Eye `saccade` alone, and
Bayesian microsaccade detection `microsaccade / drift`. (It gave Otero-Millan
`microsaccade` alone until 2026-09-01; see §3.1's correction — that detector
declares the whole split and is not an example of this rule.) `classify` answers both sides of the cut
for any detector, so applying it to their conjunctions stores a label the
detector declares it cannot emit — and a conjunction interval is the
intersection, systematically shorter and smaller in amplitude than either
eye's event (this section, above), so short intersections cross the cut
routinely. Three things break at once, which is why the rule is stated here
rather than left to the implementation: `registry.Detector.detect` refuses
that same label from the detector itself one step earlier; §6.1's coarsening
lattice reads the **declaration** and coarsens the **stored** labels into it,
and its only amplitude-split rule runs `microsaccade → saccade`, so a stored
`saccade` on a trace declared `{microsaccade}` has no rule to place it and
the pair is scored in a vocabulary that trace does not speak; and both eyes'
own traces already carry the detector's single class for that event, so a
conjunction disagreeing with both about a class neither eye can express is
not a binocular finding. The split is degenerate for such a detector, and a
degenerate split has one answer. A paramset's `microsaccade_max_deg` is
therefore not read for these detectors — no value of it could change a row.

> **Recorded 2026-09-01, from a whole-branch re-review.** This was a live
> defect in the shipped code, unreachable only because stage 1 registers one
> detector and it declares the whole split. Reproduced directly: a detector
> declaring `{microsaccade}` returned `Run(100, 130, saccade)` for a 2.9°
> intersection, with `label in detector.vocabulary` False. Two of §3.1's
> seven would have hit it the day they landed.

> **Recorded 2026-09-01, after a rule that shipped briefly and was wrong.**
> `_overlapping` first combined the two eyes' labels through a precedence
> tuple, which fired on 593 of 4,550 binocular intersections (13.0%). Because
> the label then came from the two eyes' *full-event* amplitudes while the
> amplitude came from the intersection, **518 of 2,209 stored `saccade` rows
> carried an amplitude below the cut and 40 of 2,341 `microsaccade` rows
> carried one at or above it — 12.3% of conjunction event rows, against 0 of
> 5,972 on the left trace and 0 of 5,592 on the right.** Under the rule above,
> the same measurement reports 0 of 4,550. Kept on record rather than quietly
> replaced: both halves of the old rule were individually defensible, only the
> pair was wrong, and that is not obvious in hindsight.

---

> **Column names corrected 2026-09-01, during implementation.** This spec's
> first draft wrote `run_start_row` / `run_end_row` and named `EyeValidity`'s own
> paramset `paramset_idx`. The shipped schema uses `run_start` / `run_stop`,
> mirroring `eye/detect/labels.py::Run`'s own `start` / `stop` — which is what
> `make()` translates from — and `run_end_row` never paired symmetrically with
> `run_start_row` in the first place. `EyeValidity.validity_paramset_idx` is
> renamed once, at the table that owns it, rather than at every table that
> references it. Corrected here rather than in the code because the code's
> choice is the better one, and because a spec and a schema that disagree about
> a column name is exactly the drift the January migration window makes
> expensive.

## 6. The consensus suite

```python
CONSENSUS_METRICS: dict[str, Metric]
```

A registry, so **adding a metric after January is a registry entry and new
rows, never a schema migration**. The migration window closes in January
(second-order spec §4.1); a metrics registry is how this subsystem stays
extensible past that date without one.

### 6.1 Comparisons happen in a vocabulary both sides can express

With seven detectors emitting between one and four label classes each (§3.1),
the naive comparison is broken before it starts: Engbert–Kliegl saying
`saccade` where NSLR says `pso` is not a disagreement about the data, it is
Engbert–Kliegl having no word for what NSLR saw. Scored literally, the most
capable detectors would look like the least reliable ones.

So every pair is compared in the **coarsest vocabulary both declare**, and the
row records which vocabulary that was. The coarsening lattice:

```
microsaccade -> saccade          (the amplitude split collapses)
drift        -> fixation         (slow motion is still not an event)
pursuit      -> fixation         (where one side cannot see pursuit)
pso          -> saccade | fixation      <-- a stated parameter, never a default
```

**The `pso` coarsening is the one that is deliberately not defaulted.** It is
exactly the choice Nyström & Holmqvist say current algorithms fail to offer
and assign "largely arbitrarily", affecting saccade and fixation durations
significantly (§2.5). Making it a comparison parameter means the arbitrary
choice becomes a stated one, and a pair can be scored both ways to show how
much of the disagreement was only ever a convention.

Two consequences worth stating plainly. A pair scored in a coarse vocabulary
is **not** comparable to a pair scored in a fine one, so the vocabulary is in
the row and any report that aggregates across pairs must group by it. And
`n_samples_compared` excludes samples either side called `blink` or `invalid`,
since those come from the shared mask (§2) and are identical by construction —
counting them would inflate every score toward agreement for reasons no
detector is responsible for.

**Coarsening is not enough on its own, because two different things look
alike.** Added 2026-09-01, while designing the first pair.

A detector can be *coarser* than another — U'n'Eye calls a microsaccade a
`saccade` because it does not split — or it can be *narrower in scope*, having
no word for a whole class of event because it never looks for one. Coarsening
handles the first and mishandles the second, because its edges run
`microsaccade → saccade`: applied to a detector that only ever emits
`microsaccade`, it does not narrow the comparison, it **widens that detector's
apparent claim** to cover saccades it never sought. Every large saccade the
other detector found then scores as disagreement.

That is the mirror of the case this section opens with, and the same answer
applies: *it has nothing to say*. So the lattice does double duty, and the
direction of its edges is what separates the two cases.

**The rule.** A stored label is COMPARABLE against another detector when it
already sits in that detector's declaration, or can reach a member of it by
following coarsening edges. Otherwise that sample is EXCLUDED from
`n_samples_compared`, exactly as `blink` and `invalid` are, and for the same
reason: the other side is not responsible for it.

Worked, on the two pairs that show the difference:

| Pair | a `saccade` stored by Engbert–Kliegl | a `microsaccade` stored by Engbert–Kliegl |
|---|---|---|
| ↔ U'n'Eye `{saccade}` | in its declaration | `microsaccade → saccade` ✓ | 
| ↔ BMD `{microsaccade, drift}` | **no edge reaches either** → excluded | in its declaration |

U'n'Eye expresses a microsaccade more coarsely; BMD cannot express a large
saccade at all. The EK↔BMD row is therefore a microsaccade-scale score and
records its vocabulary as such — a fact any reader comparing it against an
EK↔U'n'Eye row needs, and the reason vocabulary is already in the key.

> *Amended 2026-09-27 (spec `2026-09-27-bmd-design.md` §4): BMD as built
> declares `{saccade, microsaccade, drift}`, because it stores Engbert–Kliegl's
> saccades as its own. So an Engbert–Kliegl `saccade` is now in BMD's
> declaration, and the EK↔BMD row is no longer a microsaccade-scale score
> alone. Its agreement on `saccade` is total by construction and says
> nothing; its agreement on `microsaccade` is genuine. So the requester chose
> the same day to leave the copied saccades out of that pair: every sample
> Engbert–Kliegl stored as `saccade` is excluded from EK↔BMD agreement (BMD
> spec §4, amended). The same change means
> BMD and U'n'Eye now share `saccade`, so that pair no longer illustrates
> the disjoint-declarations gap below. The gap in the rule stands for any
> pair that is disjoint.*

`fixation` is implicitly a member of every vocabulary — it is what a sample is
when no detector claims it — so it is never what makes a sample incomparable.

**Known gap, recorded 2026-09-01: the rule above is wrong for a pair whose
declarations are DISJOINT.** "The coarsest vocabulary both declare" reads
plainly as the intersection of the two declarations, and that is what the
implementation computes — correctly for both worked examples above. It fails
for U'n'Eye `{saccade}` against BMD `{microsaccade, drift}`, and both are
entries in §3.1's own table.

U'n'Eye declares `{saccade}` because it does not SPLIT, so it labels a
microsaccade `saccade`. Their declarations share nothing, so the intersection
is empty and the pair is scored in `{fixation}` alone. Yet
`coarsen(microsaccade, {saccade})` is `saccade`: BMD's label travels UP the
lattice into U'n'Eye's vocabulary without difficulty. **The two detectors,
having found the same small event, meet perfectly at `{saccade, fixation}` —
and the rule excludes every such sample**, because U'n'Eye's `saccade` cannot
travel DOWN an edge into BMD's declaration.

The error is in requiring each side's label to reach the OTHER's declaration,
when what a comparison needs is one common vocabulary both sides' labels map
INTO. Those coincide whenever the declarations overlap, which is why the
worked examples above do not expose it. A correct rule chooses the finest
vocabulary reachable from both — `{microsaccade, fixation}` for
Engbert–Kliegl against BMD, where the finer choice is what lets the exclusion
do its work; `{saccade, fixation}` for U'n'Eye against BMD, where no finer
common ground exists.

Deliberately not fixed here. Stage 2A registers Engbert–Kliegl and
Otero-Millan, which declare the same vocabulary and exercise neither
coarsening nor exclusion, so a fix now would be designed against detectors
that do not exist and could not be validated by anything that runs. It belongs
with whichever detector first makes such a pair reachable. It is recorded
executably as well as here —
`tests/eye/detect/test_consensus.py::test_disjoint_vocabularies_should_meet_at_their_common_coarsening`
is a STRICT `xfail`, so the suite fails the moment the rule is fixed and this
paragraph goes stale.

**A pair whose vocabularies are equal needs neither mechanism**, which is
where §6's first implementation starts: Engbert–Kliegl and Otero-Millan both
declare `saccade / microsaccade` (§3.1, corrected 2026-09-01), so their rows
are compared directly, and any disagreement is about method rather than about
coverage or convention. That is the comparison §0 says this suite exists for,
available from the second detector onward.

Two arities, kept in two places rather than in one table with nullable halves:

**Pairwise**, keyed `(session, trace, validity_paramset_idx, paramset_a,
paramset_b, metric, vocabulary, pso_as)` with a canonical `a < b` ordering,
since both shipped metrics are symmetric. The validity paramset belongs in the key for the same
reason it belongs in `EyeDetection`'s: two traces are comparable only if they
were masked identically, and a key omitting it could not say which mask a
score was computed under. Ships with:

- `event_f1` — events matched within a tolerance window. What the U'n'Eye
  paper itself reports, so the numbers are comparable to published benchmarks
  rather than only to each other. **The tolerance is the metric's own
  parameter, not a detection paramset's**: it describes how the comparison is
  made, not how either trace was produced, and putting it in a detection
  paramset would make every detector's rows depend on a number no detector
  uses.
- `cohen_kappa` — per-sample and chance-corrected, computed on the stored
  labels directly. It catches boundary disagreement that `event_f1`'s
  tolerance window hides, which is why both ship rather than one.

Each row records `n_samples_compared`, so a pair computed over a
heavily-invalid session is not read as though it were computed over a whole
one.

**N-way**: a per-session `blended_agreement`, kept because parent §7.2 asks
for it, sitting beside the pairwise rows. It is the number an untuned U'n'Eye
will drag down, and the pairwise Engbert–Kliegl ↔ Otero-Millan row is what
stays readable when it does.

> **Amended 2026-10-08 by `2026-10-08-seven-way-agreement-design.md`.** The blended score is
> Krippendorff's α across all registered detectors, per trace and glissade convention, in the
> vocabulary all of them share (`{saccade, fixation}` today), a detector that copies another's
> saccades abstaining on them (the requester's decision). Measured on the reference recording,
> untuned U'n'Eye pulls it down by 0.006–0.015, and it falls from 0.68 to 0.44 under added noise
> the validity mask does not catch (that document's §1).

---

## 6.5 Saccade vigor

**Vigor is peak velocity relative to what the main sequence predicts for that
amplitude**, and it costs almost nothing to add here because both inputs are
already columns on every saccade run row (§5), measured centrally so they are
comparable across all seven detectors.

It is worth having as more than a curiosity. Shadmehr et al. frame vigor as "a
new, real-time metric with which to quantify subjective utility", where
"expectation of reward increases speed of saccadic eye movements, whereas
expectation of effort decreases this speed"
([10.1016/j.tins.2019.02.003](https://doi.org/10.1016/j.tins.2019.02.003)).
And Choi, Vaswani & Shadmehr measured saccadic vigor "as much as 50% greater
in one subject than another"
([10.1523/JNEUROSCI.2798-13.2014](https://doi.org/10.1523/JNEUROSCI.2798-13.2014))
— so it is a between-individual trait as well as a within-session state, and
what it is normalised against decides which of the two you can see.

### 6.5.1 Store the fit, compute the vigor

The main-sequence fit is stored; **per-saccade vigor is not**. Vigor is a pure
function of `(amplitude, peak_velocity, fit)` and all three are stored, so this
is the same call gaze already gets.

That is not only tidiness. A fit pooled across a subject's sessions would be a
row needing **recomputation every time a new session lands**, and DataJoint
never recomputes a populated key — the permanence trap `EyeCalibration.
key_source` already documents at length. Storing per-session fits sidesteps it
completely: any pooled or rolling normalisation remains computable, forever,
without a single recompute.

Fitted per **trace** and per **detection paramset**, which makes the main
sequence another consensus axis at no extra cost: seven detectors disagreeing
about a subject's main sequence is a different and more interesting signal than
seven disagreeing about individual events.

### 6.5.2 Three grains, and a degenerate-fit guard that is not new

> **Amended 2026-10-07 by `2026-10-07-main-sequence-design.md`** (its §9). Measured on the
> reference recording, a two-parameter fit over a block's or a condition's 20–100 saccades is
> 12–55% wrong at the median, so **only the session is fitted**. Blocks and conditions store a
> gain against the session's own curve (the requester's decision). The session fit's guard adds
> a middle-80% size range, and refuses a fit that does not converge, or whose V_max or C has a
> standard error of `max_relative_se` (0.5 by default) of its value or more (that document's
> amendment 1); it stores standard errors. Saccades are selected by size, from 1°, which
> replaces the microsaccade switch below, and lasting at most 150 ms. The fit paramset is in the key. The per-detector measurement asked for below is that
> document's §1. Read it before this section.

Fits at three grains — **session, block, and trial condition** — as a master
and two parts, mirroring `EyeCalibration`/`BlockResidual`:

| Table | Key | |
|---|---|---|
| `SaccadeMainSequence` | `(session, trace, validity_ps, detection_ps)` | the session-level fit |
| `.Block` | `+ block_id` | per block |
| `.Condition` | `+ block_id, condition` | per condition |

Each row holds `v_max`, the saturation constant, `n_saccades`,
`amplitude_min_deg`, `amplitude_max_deg`, `r_squared`, and a
`fit_status`/`reason` pair.

**The finest grain will often be underpowered, and that is handled by refusing
rather than by fitting anyway.** A saturating two-parameter fit over twenty
saccades spanning 6–9° returns a plausible-looking `v_max` that means nothing —
which is this project's signature defect, and one it has already solved once in
a different costume. **The amplitude span of a set of saccades is the
conditioning of a main-sequence fit**, exactly as the spread of a target
constellation is the conditioning of a calibration: a narrow span cannot pin
the saturation constant for the same reason collinear targets cannot pin an
affine map, and least squares returns a confident answer in both cases.

So the guard has the same shape as `eye/calibration.py`'s, deliberately: a
minimum saccade count **and** a minimum amplitude span, checked in that order,
with a refusal carrying a stated reason. A refused fit is a first-class outcome
here too, never a fabricated one, and `amplitude_min_deg`/`amplitude_max_deg`
are stored so a reader can judge a fit that passed.

Two parameters, both stated rather than assumed: the **fit form** (a saturating
exponential by default) and whether **microsaccades join the fit**. Including
them extends the amplitude range downward and stabilises the saturation
constant; excluding them matches the classical saccade literature. It is a
paramset choice because it changes what the number means.

> **A third parameter is now needed, and it is a floor rather than a switch
> (added 2026-09-02).** This fit runs over *stored rows*, and measurement
> against the reference recording found that a fifth of the rows Otero-Millan
> stores are below the 0.2° floor they were accepted by — **18.2% of left-eye
> and 20.4% of right-eye events, 17 of them at exactly 0.0°**, and one
> accepted event running **702 ms**. That is faithful to the reference (the
> floor is a cluster *mean*, so sub-floor members ride in on the average —
> §3.1), which means it is not a bug to be fixed upstream; it is a population
> this fit will be dragged through unless it excludes them.
>
> A 0.0° event is the sharpest case: it contributes `log(0)` to a log-log fit
> and a divide-by-zero to a ratio. But the 702 ms event matters as much and
> is easier to miss — it is not a saccade at any amplitude, and a **duration
> ceiling** is a second guard the amplitude floor does not provide.
>
> **The "include microsaccades" switch does not cover this.** That switch is
> about whether a genuine sub-1° *event class* joins the fit; this is about
> rows whose own detector's acceptance rule they do not satisfy. Both guards
> belong in the paramset, stored with the fit, so a reader can tell which
> rows a `v_max` was fitted through — the same discipline
> `amplitude_min_deg`/`amplitude_max_deg` already serve.
>
> **And this is measured on one detector of seven.** Whoever builds
> `SaccadeMainSequence` should measure the sub-floor and long-duration
> fractions for each detector before choosing defaults, rather than inheriting
> Otero-Millan's numbers.

**`trace` is in the key for a reason that is not only symmetry** — §5.1: the
conjunction's amplitudes are measured over the intersection and are
systematically smaller than the same events' amplitudes on either eye, so a
fit pooled across traces mixes two amplitude scales.

### 6.5.3 Two consequences worth naming

**PSO handling decides whether vigor means anything.** If a detector's saccade
offset runs into the glissade, the amplitude is inflated and the whole main
sequence shifts. §2.5 was argued from the agreement metric; vigor is a second,
independent reason it matters, and one that bites even if only a single
detector were ever used.

**The synthetic generator cannot express a trial condition yet.**
`Escape.CONDITION` exists in the protocol and `schema/events.py` stores a
`condition` trial attribute, but that module records the gap directly:
"checked: `synth/timeline.py` builds no CONDITION payload". So the
condition-grain fit has nothing to test against until the generator emits
conditions — the same shape as the gap that `SessionRecipe.eye_fixations`
closed for calibration, and it is fixed the same way: correct the fixture.

> **Amended 2026-10-07 by `2026-10-07-main-sequence-design.md`** (its §4.3 and §8). A trial's
> condition is resolved as the NWB export resolves it: the rig record's name first
> (`xcon/trials.jsonl`), which the generator already writes
> (`synth/peripherals.py::write_rig_trials`), then the stream's `CONDITION` number. So the
> condition grain is testable by name. The stream's number is not testable end to end until
> wl-xcon sends it (its XC-197), and the generator does not send it either.

---

## 7. Schema

| Table | Key | Holds |
|---|---|---|
| `EyeValidity` | `(subject, session_datetime, eye, validity_paramset_idx)` | the mask, as runs; per-criterion rejected fractions |
| `EyeDetection` | `(subject, session_datetime, trace, validity_paramset_idx, paramset_idx)` | status, reason, event counts, label fractions |
| `EyeDetection.Run` | `+ run_index` | `run_start, run_stop, label, amplitude_deg, peak_velocity_deg_s, reliability, start_x_deg, start_y_deg, end_x_deg, end_y_deg, direction_deg` (the last five amended 2026-09-28) |
| `DetectorAgreement` | `(…, trace, validity_paramset_idx, paramset_a, paramset_b, metric, vocabulary, pso_as)` | `value, n_samples_compared` |
| `DetectionQuality` | `(subject, session_datetime)` | `blended_agreement`, session summary |
| `SaccadeMainSequence` | `(…, trace, validity_paramset_idx, paramset_idx)` | `v_max`, saturation constant, `n_saccades`, amplitude span, `r_squared`, `fit_status`, `reason` |
| `SaccadeMainSequence.Block` | `+ block_id` | the same, per block |
| `SaccadeMainSequence.Condition` | `+ block_id, condition` | the same, per condition |

> **Amended 2026-10-07 by `2026-10-07-main-sequence-design.md`** (its §3).
> `SaccadeMainSequence`'s key also carries the fit paramset (`fit_paramset_type`,
> `fit_paramset_idx`). It stores standard errors and the recording rate durations were counted
> at. `.Block` and `.Condition` hold a gain, its saccade count and size range, and a status and
> reason, not a fit.
>
> **Amended 2026-10-08 by `2026-10-08-seven-way-agreement-design.md`** (its §3).
> `DetectionQuality` is keyed per session, trace, validity paramset, metric, vocabulary and
> `pso_as`, and holds `value`, `n_samples_compared` and the detectors blended.

Every one is a `dj.Computed` and every one joins `daemon._computed_tables()` —
the sweep that exists because `TrialCoverage` was once missing from it and
silently returned tier D for every session.

A refused detection is a first-class outcome with a stated reason, never an
error and never a fabricated event list, exactly as `EyeCalibration`'s
`refused` is.

---

## 8. U'n'Eye: the one thing that cannot be reimplemented

**Measured 2026-08-31 against the repository itself**, not assumed:
`berenslab/uneye` declares **`license: null`** — no licence file, no licence
statement in the README. Its last commit is `f97ca88`, 2020-02-29, six and a
half years ago. It has **zero tags or releases**, which is what parent §7.2
means by "no version pins". It is **not on PyPI** (404). The package is
~57 KB of Python (`classifier.py`, `functions.py`) plus six pretrained weight
files of 82–85 KB in `training/`.

**Ruled 2026-08-31: vendor it at that pinned commit anyway** — and it is the
ONLY vendored detector (§3.2). The principle that separates it from the other
six is that its weights are the artifact: an architecture can be rewritten
from a paper, a trained network cannot. Recorded here as a
deliberate departure rather than an oversight, because this repository has
already ruled the other way on the same facts: `eye/bhv2.py` records refusing
to commit 6.5 KB of real `.bhv2` test data because the mirror "declares no
licence… so redistribution rights are unclear". The next person to find both
decisions will otherwise read the difference as an accident. The distinction
being drawn is that the `.bhv2` files were data this project could synthesize
instead, whereas U'n'Eye is the method itself and has no substitute.

- Vendored to `wl_preproc/eye/vendor/uneye/` with a `PROVENANCE.md` recording
  the source URL, the commit, the fetch date, the absent licence, the paper as
  the citation, and that this copy is never redistributed.

  > **Corrected 2026-12-12.** This repository is public on GitHub, so the copy
  > is redistributed. The owner ruled that day that the repository stays public
  > and the copy stays while U'n'Eye's authors are asked for a licence or
  > permission. `PROVENANCE.md` carries the current state.

- Vendored code is excluded from this repository's own linting and formatting:
  it is third-party, and reformatting it destroys the ability to diff against
  upstream.
- **`torch` is declared in both `wl.yaml` and `pyproject.toml`.** It is
  installed at 2.13.0 today and declared in neither — it arrives transitively
  — which is exactly the case `wlo stack` gets wrong silently. `wl.yaml` gets
  `where: serv` with a `why`, following `kilosort`'s precedent: a CNN detector
  belongs on the preprocessing server, not a rig.
- The weight file is a paramset parameter defaulting to `weights_1+2+3`, and
  which one produced a row is recorded on it. All six are video-tracker
  trained; the distribution-shift caveat lives in the code beside the default.

**Environment isolation is noted, not solved.** Parent §7.2 records that
U'n'Eye and Kilosort are two independently-pinned PyTorch dependents and that
§6.6.1 resolves this with one container per stage. Containers are 2b-1 and
hardware-blocked. Today only one of those two dependents exists, so the
conflict is not live; when Kilosort lands, containers will exist too.

---

## 9. The daily report

A detection section beside the existing eye section, showing the **pairwise**
agreement rows per detector pair, the sessions whose detection was refused
with their stated reasons, and the fraction of each session's samples labelled
`invalid` or `blink`.

> **Amended 2026-10-08 by `2026-10-08-seven-way-agreement-design.md`** (its §5). The section
> also shows each session's seven-way agreement per eye, under both glissade conventions, beside
> the median of the same animal's earlier sessions (the requester's decision).

**Per session and per EYE**, not pooled across the two. `EyeValidity` is keyed
per eye and the pooled figure hides the case the number exists to surface: one
eye at 90% blink beside a clean one averages to a mild-looking 45%. This
sentence read "each session's" until 2026-09-01 and the implementation chose
the finer grain deliberately; the spec is corrected to match rather than the
code coarsened to obey a wording that loses information.

**Vigor appears here as a session-versus-history line**, not as a bare number:
this session's fitted main sequence against the median of that subject's prior
sessions. That comparison is computed at report time from stored per-session
fits (§6.5.1), which is exactly why the fits are stored per session and the
normalisation is not — a subject-pooled reference changes with every new
session, and a stored one would go stale the moment it was written. A session
whose vigor drops against its own subject's history is fatigued, disengaged, or
mis-tracked, and the point of putting it beside the agreement rows is that
those three look different from each other there.

> **Amended 2026-10-07 by `2026-10-07-main-sequence-design.md`** (its §5; the requester's
> decisions). Vigor is worked out per saccade: its peak speed over the median of the earlier
> sessions' curves at its size, using only curves whose fitted range covers that size. A
> session's figure is the median ratio. One line per session per eye shows every detector's
> figure, needing at least 3 earlier sessions and 30 saccades. The both-eyes trace is left out
> of the report.

Computed in `build_report`, never `gather_readings` — that runs on every
wl.works poll under the lock that also serialises job accepts, and the
responder reads none of these.

---

## 10. Testing

**The synthetic generator can already hold gaze at a stated position**
(`SessionRecipe.eye_fixations`, 2026-08-31), which is what makes a detection
fixture possible at all: a session that holds, steps, and holds again has
ground-truth saccade onsets. That is the fixture this subsystem is tested
against, and the generator gains a step primitive if holds alone prove too
coarse.

**Detection tests must assert event times against planted truth**, not merely
that events were found. The eye plan shipped a suite in which gutting the
entire session-time-to-row alignment left every test green, precisely because
nothing asserted a fitted map was numerically correct; a detector suite that
only counts events has the same hole.

**The tiling invariant is a test, not only an insert check** — runs covering
`[0, n_samples)` exactly, on every trace of every fixture.

**Agreement must be tested against a known answer**: two identical traces
score 1.0, two disjoint traces score 0.0, and a trace offset by less than the
tolerance window scores 1.0 on `event_f1` while scoring below 1.0 on
`cohen_kappa` — which is the specific difference the two metrics exist to
expose.

**U'n'Eye is exercised on both interpreters.** The local suite runs 3.11
alone; CI runs 3.11 and 3.13, and a 2020 package that pins nothing is exactly
the kind that breaks on one and not the other.

**The main sequence is tested against a planted one.** The generator's held
fixations (`SessionRecipe.eye_fixations`) already let a fixture step the gaze
between known positions; giving those steps known peak velocities plants a
main sequence whose parameters the fit must recover — the same
recover-a-known-map discipline the calibration round-trip uses, and the only
thing that distinguishes a fit from a plausible number.

**The degenerate-fit guard needs its own fixture**: a condition whose saccades
all span 6-9 degrees must be REFUSED with a stated reason, not fitted. Without
that test the guard is the kind of code that looks alive and never fires.

**Condition-grain fits cannot be tested until the generator emits conditions**
(§6.5.3). That fixture gap is part of this work, not a prerequisite someone
else supplies.

> **Amended 2026-10-07 by `2026-10-07-main-sequence-design.md`** (its §7). The planted main
> sequence and the 6–9° refusal are that document's tests. The condition grain is tested
> through the rig record's names, which the generator already writes (§6.5.3's amendment).

---

## 11. Open questions

1. **The plausible-region and speed-ceiling values** (§2, criteria 2 and 3)
   have no measured value for this rig. The reference recording can supply a
   first estimate; the lab's own geometry settles it.
2. **U'n'Eye CPU inference time** over a 1.18M-sample recording is unmeasured,
   and this machine has no CUDA. If it is minutes rather than seconds, the
   detector belongs behind the same "slow" marker `test_kilosort_defaults_
   split_units.py` already uses.
3. ~~The run-count estimate in §5 is not a measurement.~~ **Measured
   2026-09-01** (§5): 36,101 rows for one session, one detector, three
   traces — about 14% below the ~294,000 §5 itself reasoned to (this item's
   own "~126,000" never matched §5's "~294,000" in the first place; that was
   drift within this document rather than a second estimate, and §5's figure
   is the one the measurement was checked against). The first figure recorded
   here was 36,842, measured before the conjunction's duration floor; §5's own
   note carries that correction and the second, later one to the conjunction's
   saccade/microsaccade split. Still open: six of the seven detectors,
   unmeasured.
4. **~~Post-saccadic oscillation.~~ Addressed 2026-08-31**, in §2.5 and as
   the `pso` label — after Deubel & Bridgeman's ≤0.5° lens displacement
   measured on a DPI turned it from a refinement into the artifact most likely
   to poison the metric. What remains open is its magnitude *on this rig*:
   that figure came from a fifth-generation tracker and varies with
   accommodation and age.
5. **Six reimplementations are six opportunities to disagree with the
   literature rather than with each other** (§3.2). Each needs validating
   against published statistics or a permissively-licensed oracle before its
   rows are trusted. **Two have no usable oracle, not one** (corrected
   2026-09-01): BMD's reference is C++ and unlicensed, and Otero-Millan's is
   MATLAB and carries no licence at all — see §3.2. Both are validated against
   their papers' own reported statistics instead. REMoDNaV (MIT, on PyPI)
   remains a genuine runnable oracle.

   > **Otero-Millan measured against its paper, 2026-09-02.**
   > `tests/eye/detect/test_otero_millan_validation.py`, against the reference
   > recording (1,177,799 rows, 498.55 Hz, 39.4 min), both eyes, detectors at
   > their defaults, gaze at the *chosen* p99→15° scale heuristic. **Two of
   > the three checks planned pass. The third was WITHDRAWN as invalid** —
   > not relaxed, not marked expected-to-fail — because measurement showed it
   > rejects working detectors and licenses broken ones. It was also, on
   > reading the paper, not a paper statistic at all. The configuration is
   > stated with every figure because this document has twice carried a number
   > that was measured correctly and written down wrongly.
   >
   > **The paper first, read on 2026-09-02 rather than recalled**
   > ([10.1167/14.2.18](https://doi.org/10.1167/14.2.18), PMID 24569984;
   > abstract from PubMed, body from the ARVO version of record — ARVO's site
   > refuses automated fetches, and the paper is **not in PMC**, so the body
   > was reached through a repository copy).
   >
   > **Read that PDF rendered, not extracted.** Its font encoding maps `°` to
   > `8` and silently drops minus signs, so text extraction alone yields
   > numbers that are wrong without looking wrong — "0.28" for "0.2°". Every
   > figure below was confirmed against the rendered page. A future task
   > reading this paper will hit the same trap.
   >
   > Its data are
   > 20 human subjects, 24 recordings, EyeLink II/1000 at 500 Hz, fixating a
   > target at 57 cm — a calibrated video tracker on a fixation task, against
   > this repository's uncalibrated DPI over 39 unconstrained minutes. Three
   > things it does *not* contain, each of which changes what this task could
   > check:
   >
   > - **No measured microsaccade rate.** The abstract's "once or twice per
   >   second during attempted visual fixation" and the Methods' "typically
   >   between one and four per second" are both the literature's range as
   >   this paper states it, not this paper's own measurement.
   > - **No main sequence at all.** The phrase does not occur; no
   >   amplitude/peak-velocity correlation is reported in any space, and the
   >   paper's own validation displays are the *bimodality* of the amplitude
   >   and peak-velocity distributions and cluster scatterplots of peak
   >   velocity against initial acceleration peak.
   > - **The five-per-second in the paper is the candidate budget**, not a
   >   detected rate — independent confirmation of `otero_millan.py`'s
   >   `_PEAK_BUDGET_PER_MIN_ISI`, which Task 3 derived from the MATLAB.
   >
   > | check | left | right | verdict |
   > |---|---|---|---|
   > | microsaccade rate /s | **1.181** | **1.204** | inside the paper's own 1–2/s |
   > | main sequence log-log *r* | **0.8213** | **0.7750** | measured; **bound withdrawn** |
   > | `event_f1` vs Engbert–Kliegl | **0.8012** | **0.7834** | inside (0.5, 1.0) |
   >
   > **The rate is the one real pass, and it is robust to the free
   > parameter.** Across a scale sweep of ×0.5/×1/×2 (mask and both detectors
   > recomputed per scale) the microsaccade rate moves only 1.310 → 1.181 →
   > 1.072 /s. Since the saccade/microsaccade split is `classify` cutting at an
   > absolute 1.0°, and this recording's degrees-per-pixel is chosen rather
   > than fitted, a rate that held only at the chosen scale would be a fact
   > about the heuristic. This one is not. What it establishes: the detector
   > emits events at a physiologically possible density over 39 real minutes.
   > What it does not: that they are the right events — a detector finding the
   > right *number* of wrong spans passes identically.
   >
   > **The main-sequence bound is withdrawn, and four measurements say why.**
   > It was asserted for one commit (`d608f1e`) and removed in the next. The
   > correlation is still measured and printed, so a calibrated session can
   > watch it move; nothing asserts on it. Widening it, or marking it
   > `xfail`, would have left a threshold in the tree for a future reader to
   > nudge until it passed — which is the failure the finding is about:
   >
   > 1. **Engbert–Kliegl scores lower on the identical trace** — 0.7536 /
   >    0.7415, same mask, same `measure` call. A bound the always-on baseline
   >    fails harder is not evidence about the reimplementation under test.
   > 2. **A random-span null out-correlates the detector, and one variant of
   >    it clears the withdrawn bound outright.** Duration-matched to the
   >    detector's own events: 0.8719 / 0.8537. Drawn instead with durations
   >    spread uniformly over the detector's range: **0.9004** — arbitrary
   >    spans of this recording pass a bound the working detector fails. An
   >    independent measurement by this plan's author, at a configuration not
   >    recorded here, put the same pair at **0.657 detector / 0.905 random
   >    spans**. The values move with configuration; the ordering does not.
   >    The bound's stated justification was that the main sequence is "a
   >    property of real saccades that no clustering artefact reproduces" —
   >    and the null reproduces it.
   >
   >    (The control is drawn from this recording, so above ~0.2° it is not a
   >    clean null: nothing but a saccade moves the eye that far in the median
   >    event's 34 ms. It is a clean null *below* the floor, and there detected
   >    events are ~4× faster than controls at matched amplitude — median peak
   >    velocity 52.4 against 12.8 °/s in the 0.05–0.1° bin, from a
   >    10×-resampled left-eye control measured alongside the test rather than
   >    by it.)
   > 3. ***r* is itself scale-dependent** on an uncalibrated recording —
   >    0.574 at ×0.25 to 0.881 at ×1.5, left eye, a wider sweep than the
   >    shipped test's ×0.5/×1/×2 and so likewise not reproduced by it —
   >    because the scale decides which events the 0.2° floor and the validity
   >    mask admit.
   >
   > 4. **And a mutation settles it: on this recording the bound runs
   >    backwards.** Removing *both* of `_accept`'s gates together — accepting
   >    the noise cluster and dropping the 0.2° floor, which is the genuinely
   >    broken detector — gives 11,590 left-eye events where the correct one
   >    gives 4,700, a microsaccade rate of 4.208/s, and ***r* = 0.9491 /
   >    0.9398** against the correct detector's 0.8213 / 0.7750. **The broken
   >    detector passes this bound and the correct one fails it.** Same
   >    mechanism as the control: admitting events down to the noise floor
   >    extends the amplitude range downward, and extending a predictor's
   >    range raises a correlation whether or not the added points are real.
   >
   >    What *r* does establish: detected events span a wide amplitude range
   >    with a monotone velocity relation, left-eye log-log slope 0.586 (0.716
   >    above the 0.2° floor). What it does not: that the count, the
   >    boundaries, or the event identities are right — and, measured, not
   >    even that the detector is unbroken.
   >
   > **The mechanism, measured rather than assumed — and it is two channels,
   > not one.** Worth stating precisely, because a mechanism recorded
   > confidently and wrongly is worse than none:
   >
   > - **Span-length spread inflates *r*.** Widening the control's duration
   >   range (sd of log duration 0.502 → 0.910) lifts it 0.8719 → 0.9004. A
   >   longer span has both a larger endpoint displacement and a higher
   >   maximum velocity, mechanically, whether or not anything saccade-shaped
   >   happened inside it. A real detector's events are duration-*selected*,
   >   which compresses that spread and lowers *r* — so on this axis the
   >   statistic rewards unselective detection. That is why 11,590 spans of
   >   every length beat 4,700 chosen ones.
   > - **But duration is not the whole story.** Partialling log duration out
   >   of the duration-matched control barely moves it (0.8719 → 0.8670), and
   >   within narrow duration strata the control still beats the detector at
   >   *every* stratum: 0.816 vs 0.747, 0.865 vs 0.832, 0.880 vs 0.842, 0.898
   >   vs 0.581 over spans of 10–14, 14–18, 18–24 and 24–32 samples. Holding
   >   duration fixed does not rescue the statistic. The residue is the direct
   >   coupling — over any span, endpoint displacement and peak speed are both
   >   monotone in how far the eye moved.
   >
   > **So the rule to carry is the weaker, more useful one: an oracle-free
   > statistic is worthless until a null has been run against it.** A
   > statistic adopted because it "is a property of real X that no artefact
   > reproduces" is a claim *about a null*, and the null is cheap: draw spans
   > the detector did not choose, measure the same statistic, check the
   > detector actually beats them. **BMD is in this same no-oracle bucket
   > (§3.2) — build its null before its check, not after.**
   >
   > **What the mutation says about the other two checks.** The rate check
   > kills that combination cleanly (4.208/s against its 3.0/s ceiling);
   > `event_f1` kills it on the right eye (0.4592) and lets the left through
   > (0.5028). Each gate removed *alone* is a no-op on this recording —
   > numbers identical to the correct detector's — because whichever gate
   > remains does the other's job. That is the "one rule silently covering for
   > another" pattern Task 3 found on synthetic fixtures, now confirmed on
   > real data.
   >
   > **The paper's one reported output statistic is measured but not
   > asserted.** It reports that ">90%" of the microsaccades in its recordings
   > "were larger than 0.2°"; here the fraction at or above 0.2° is **0.818 /
   > 0.796**, against Engbert–Kliegl's **0.818 / 0.800** — the two detectors
   > track each other to within half a point — and it runs 0.73 at half the
   > reference scale to 0.92 at double it. A bound on it would be a bound on
   > the chosen scale, passing or failing for both detectors together. The
   > shortfall is nonetheless the predicted one: §3.1's cluster-mean finding,
   > on real data. 855 of 4,700 left-eye events (18.2%) and 884 of 4,334
   > right-eye events (20.4%) sit below the 0.2° floor they were accepted by,
   > 17 of them at exactly 0.0° — events whose endpoints coincide.
   >
   > **The overlap check passes and bounds the relationship, not the
   > accuracy.** Below 1.0, so the reimplementation has not collapsed into the
   > baseline and §6's rows comparing the pair are not vacuous; above 0.5, so
   > two methods sharing one velocity estimator, one mask and one measurement
   > are finding the same recording's events. Two detectors wrong in the same
   > way would also agree.
   >
   > **Still owed, and the bar the passing checks clear is lower than it
   > looks.** The rate band has demonstrated power — it kills a detector with
   > both acceptance gates removed — but it is a *band*, and a detector that
   > found the right number of wrong spans clears it identically. `event_f1`
   > bounds the pair's *relationship*, not its accuracy, and killed that same
   > mutation on one eye of two (0.4592 right, 0.5028 left). The two
   > statistics with real discriminating potential — the amplitude
   > distribution's bimodality, which is the paper's *own* validation display,
   > and the 62%/78% error reductions — need respectively a calibration this
   > recording does not have and labelled ground truth nobody has produced.
   >
   > **So Otero-Millan's rows now carry the same provisional marking §3.2
   > gives BMD's, and §3.2 records it** — not because the reimplementation is
   > suspect, but because nothing yet found discriminates it on an
   > uncalibrated recording. **A calibrated session is the single
   > highest-value unblock**, and it unblocks BMD at the same time.
6. **Whether seven detectors is too many to run nightly.** Seven per eye plus
   three conjunctions, over a 1.18M-sample recording, on every session. The
   plan must measure total runtime before this is a nightly stage rather than
   an on-demand one.

   *Amended 2026-09-27: BMD took 261–308 s (left) and 280–363 s (right)
   per eye on the 39-minute reference recording, over three runs: 13 to 18
   minutes per eye for a two-hour session (spec `2026-09-27-bmd-design.md`
   §5.4).*
7. **Fine-tuning U'n'Eye** on hand-labelled lab data is post-January, per
   parent §7.2. Until then its rows are provisional and the pairwise design
   is what keeps that from contaminating the readable metrics.

---

## 12. Explicitly not in this spec

- **Fine-tuning or retraining U'n'Eye**, and the hand-labelling workflow it
  needs. Parent §7.2 and the phase-4 timeline both place it after January.
- **Drift correction.** Per-block residual measures drift; correcting it is a
  later decision from that evidence, and unchanged by this spec.
- **Gaze-corrected receptive field mapping** (parent §8), which consumes
  detection but is its own subsystem.
- **An eighth OFFLINE detector.** The registry makes one cheap, and adding one
  is now a demonstrated operation rather than a claimed one — four were added
  to this spec on the day it was written. Nothing here argues for another.

  **But an eighth entry is accepted, and it is not an offline detector.**
  Ruled 2026-08-31, on wl-expcontroller's offer: their **online** detector —
  the one actually in the control loop — joins the registry in stage 2. Its
  output is already recorded as `SACCADE_ONSET` events on the shared clock, so
  it needs no new transport, and §3.1's vocabulary declaration already
  accommodates a detector that emits one class.

  What it yields that nothing else here can: **how often the detector that
  actually controlled the experiment agreed with the offline consensus.** That
  is a data-quality metric about the *control loop* rather than about
  tracking, and no repository can see it alone — theirs holds the online
  decisions, this one holds the offline consensus. It also sits naturally in
  §6.1's coarsening lattice, since a single-class vocabulary compares against
  any other in the coarsest shared vocabulary.

  It does not change what the offline suite means. The seven remain an offline
  consensus for data quality; this eighth is a different kind of thing,
  compared against them rather than averaged into them.
- **Tremor.** The third fixational eye movement, alongside microsaccades and
  drift. At 500 Hz it sits at or below the sampling limit, and none of the
  seven detectors claims it.
- **Deconvolving lens wobble from P1 − P4.** Deubel & Bridgeman characterise
  the artifact well enough that modelling it is conceivable; that is research,
  not a pipeline stage. §2.5 excludes the affected window instead.

---

## 13. References

Every figure quoted in this spec was verified against PubMed on 2026-08-31
rather than recalled — this repository's own history records a quotation that
appears in no source, and these numbers drive design decisions.

- Deubel & Bridgeman (1995), *Fourth Purkinje image signals reveal eye-lens
  deviations and retinal image distortions during saccades*, Vision Research
  35(4):529–38. [10.1016/0042-6989(94)00146-d](https://doi.org/10.1016/0042-6989(94)00146-d)
- Nyström & Holmqvist (2010), *An adaptive algorithm for fixation, saccade,
  and glissade detection in eyetracking data*, Behavior Research Methods
  42(1):188–204. [10.3758/BRM.42.1.188](https://doi.org/10.3758/BRM.42.1.188)
- Mihali, van Opheusden & Ma (2017), *Bayesian microsaccade detection*,
  Journal of Vision 17(1):13. [10.1167/17.1.13](https://doi.org/10.1167/17.1.13)
- Pekkanen & Lappi (2017), *A new and general approach to signal denoising and
  eye movement classification based on segmented linear regression*,
  Scientific Reports 7(1):17726.
  [10.1038/s41598-017-17983-x](https://doi.org/10.1038/s41598-017-17983-x)
- Dar, Wagner & Hanke (2021), *REMoDNaV: robust eye-movement classification
  for dynamic stimulation*, Behavior Research Methods 53(1):399–414.
  [10.3758/s13428-020-01428-x](https://doi.org/10.3758/s13428-020-01428-x)
- Bellet, Bellet, Nienborg, Hafed & Berens (2019), *Human-level saccade
  detection performance using deep neural networks*, J Neurophysiol.
  [10.1152/jn.00601.2018](https://doi.org/10.1152/jn.00601.2018) — cited by
  parent §7.2; not re-verified here.
- Shadmehr, Reppert, Summerside, Yoon & Ahmed (2019), *Movement Vigor as a
  Reflection of Subjective Economic Utility*, Trends in Neurosciences
  42(5):323-336. [10.1016/j.tins.2019.02.003](https://doi.org/10.1016/j.tins.2019.02.003)
- Choi, Vaswani & Shadmehr (2014), *Vigor of movements and the cost of time in
  decision making*, J Neurosci 34(4):1212-23.
  [10.1523/JNEUROSCI.2798-13.2014](https://doi.org/10.1523/JNEUROSCI.2798-13.2014)
- Engbert & Kliegl (2003) and Otero-Millan et al. (2014)
  [10.1167/14.2.18](https://doi.org/10.1167/14.2.18) — both cited by parent
  §7.2; not re-verified here.

Licence and maintenance facts (§3.2, §8) were read from the GitHub and PyPI
APIs on 2026-08-31, not assumed.

## Amendment, 2026-11-06: lost data and the screen region

§2 and §11's open question 1 is superseded where a paramset carries lost data (`max_lost_ms` above 0), as
the default does since 2026-11-06 (design spec `2026-11-06-eye-lost-data-and-region-design.md`, the requester's
decisions of that day): a sample not offered as measured is lost (a lost reflection, a value that is not a
number, an impossible speed, a repaired glitch, the four velocities a dropped frame spans, which take no margin)
or invalid (a blink with its padding, gaze off the screen), a saccade is carried across a short loss, and the
screen region is each session's recorded visible field plus 2 degrees, the placeholder only where none was
recorded. A paramset stored before masks as it did.
