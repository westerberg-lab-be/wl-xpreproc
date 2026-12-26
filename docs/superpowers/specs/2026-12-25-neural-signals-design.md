# Neural signals without a graphics card: reading recordings, LFP and MUA

**Status:** approved by the owner on 2026-12-25: "Approve but 1 kHz for the mua. And I assume we will do spike sorting as
a next step." The median is taken off before the MUA (section 4), also the owner's choice. Spike sorting is the next
piece after this one; it needs the server with a graphics card.

The owner ruled on 2026-12-23 that this half of Phase 2b comes before the containers and before the server: reading
recordings, filtering, LFP and MUA. Spike sorting, quality measures and stimulation artifacts stay where they were.

**What stands and is not repeated here:** `2026-08-26-phase-2b2-reader-and-chain-design.md`, sections 4, 5 and 8 (the
reader, the order of the steps, where parameters and bad channels are recorded), and the parent design's section 8.1.1
(500 Hz for everything continuous; the MUA is now 1 kHz). This document adds what was missing, and corrects one mistake.

## 1. The mistake: a probe has a clock of its own

The parent design's section 4.5 says "SpikeGLX handles imec-NI sync internally". It does not, for the files it saves.
Its own documentation ([sync edges](https://billkarsh.github.io/SpikeGLX/help/syncEdges/Sync_edges/),
[sync tab](https://billkarsh.github.io/SpikeGLX/Sgl_help/SyncTab_Help.html)), read 2026-12-25:

- Every headstage and the NI card are streams with clocks of their own. Files start aligned, only if sync is on, and
  then drift: "their alignment may slowly degrade". Nothing is resampled.
- Between two calibrated clocks 0.3 Hz is "realistic": 10 ppm, which is 0.29 s after 8 hours.
- The remedy is one 1 Hz square wave recorded by all of them. A PXI base station can make it. Every probe then has it
  by itself (the SY word, bit 6); the NI card needs a wire from the base station's SMA to one of its inputs.

**Built to that sentence, spikes and LFP would sit up to a third of a second away from the events**, and nothing would
say so. No code places a probe's samples yet, so nothing is wrong today. No test could have shown it: the synthetic recording gives a probe the NI card's clock and leaves its SY word at zero.

**What is built:**

1. The synthetic recording gives each probe its own drift and the wave, on the probe and on the NI card.
2. `ephys.ProbeClock`, one row per probe and segment: the map from the probe's samples to the NI card's, made from the
   paired edges. It is piecewise linear between edges and not one straight line, because clocks follow temperature. It
   records the number of edges, the largest residual, and the measured rate. The NI card's own map to session time,
   from the barcode, is unchanged.
3. Edges are paired by time within a quarter of a period, starting from the files' own start. A count that differs, a gap
   or a jump is a problem that is named, never a pairing by order.
4. **Without the wave** the two starts and the two rates in the headers place the probe. The row says `header`, the
   file and the listing say so, and the timing counts as uncertain. Its accuracy is stated by nobody.
5. A check for the daily report, beside the other NI checks: a recording with a probe and no wave, on either side.

**The wire.** It was in no plan of the lab. The owner decided on 2026-12-25 that the new breakout board gets an input for
the wave: a digital one on the recording card, one of P0.0 to P0.7. The board's design uses P0.7
(reviewed; being built into the board files). SpikeGLX's line list becomes `7:31`, its sync bit 7.
Feeding the barcode to the base station instead, so that each probe records it, stays possible later; it needs an
isolating adapter and a bench test.

**The lines our reader knows.** Recording P0.0 to P0.7 as well moves nothing: SpikeGLX puts line k at bit k % 16 of
digital word k // 16, however many lines are recorded. Looking into it showed that our reader expected the barcode, the
strobe and the event codes on lines the board does not use. That is corrected on its own
(`wl_xsavefile/timebase/ni_lines.py`), and the wave's line is added there once it is chosen.

### 1.1 The Intan, which loses its strobe

Revision B of the breakout board sends the Intan the barcode, the stimulation trigger and the two photodiode waveforms,
and no event strobe (wl-sync 195654d). While the sync box runs, the barcode places the Intan as it does now. When it does
not, we place the Intan by the strobes (amendment 49 of the backup-clock design), and that no longer works: our reader
takes the stimulation trigger for the strobe, finds no match and leaves the Intan out of the session. It refuses rather
than guesses, so nothing is mistimed.

- **In its place, the photodiodes.** Both devices record the same two waveforms, about 0.15 us apart by the board's
  design. The first one follows the task's own patch, whose changes are as irregular as the task, so their pattern says
  which change is which, as the strobes' did. The second flips with every frame: too regular to find the place by, and
  good for the rate once the first has found it.
- **Waveform against waveform,** each crossing timed between its samples. Never against the digital edges on P0.30 and
  P0.31: the waveforms come through the booth hub about 186 us after the light, the edges about 4.5 us after it
  (calculated, not measured).
- **It needs the board and the hub to have power.** With both off nothing but the recording's start time relates the
  two, and the Intan is left out and named, as now. A session that stimulates also shares the trigger, which serves as
  a check.
- **The strobe count as a second witness goes.** Every session has the NI's own record of the codes, which is stronger.
- **Built** before the first session with the Intan, on synthetic recordings with the task patch's real timing. Whether
  the pattern is dense enough for the present matcher, which was built for bursts of strobes, is measured first.

## 2. Reading

As in the earlier design's section 4: one recording per segment, in µV, with the sites that were recorded. Added:

- SpikeInterface becomes a dependency of the software and not only of its tests.
- What is read is the scratch copy, or a restored one. The compressed archive is not read directly.
- A probe whose sites disagree with the recorded configuration stops that probe, by name. The others go on.

## 3. Filtering

The steps and their order are the earlier design's section 5: align the channels' sample times, high-pass at 300 Hz
(AP only), find bad channels, interpolate the dead and the noisy ones, subtract the median of all live channels (AP only).
Channels outside the brain keep their samples and stay out of the median.

Bad channels are found once per probe and segment, on ten stretches of a second spread over it, and kept in
`ephys.Preprocessing`. A person can override a channel with a new parameter set, never by editing a row.

## 4. LFP and MUA

| | LFP | MUA |
|---|---|---|
| From | the LF band (Neuropixels 1.0); else the wide band | the wide band after section 3 |
| Reference | none | the median, before rectifying |
| Steps | low-pass 200 Hz, keep one sample in n | band 500 to 5000 Hz, rectify, low-pass 400 Hz, keep one in n |
| Kept at | 500 Hz | 1 kHz |

- **The MUA's low-pass is 400 Hz**, the same part of its rate as the LFP's 200 Hz is of 500. At 200 Hz the higher rate
  would hold nothing more. *My call.*
- **Filters run forward and backward**, so they add no delay. Each stretch is read with a margin, so that a block's
  edge is no filter's edge. At the start and end of a segment there is no margin: that half second is marked.
- **The MUA has the median taken off** because chewing, licking and the reward pump reach all sites of a head-fixed
  animal alike. Spikes of different neurons do not line up at 30 kHz, so little of the wanted signal is in the median.
  It is a parameter, and the file states it. The owner's choice, 2026-12-25.
- **Samples stay the probe's own, and each has its time.** Taking one in n leaves a rate that is 500 Hz only to some
  parts per million. The file gives each sample its session time (section 1). Nothing is interpolated in time. That
  is 12 KB a second a probe, a column for each signal.
- **Whole numbers with a scale.** 16-bit, scaled per probe so that nothing clips and a step is far below the noise.
- **The published method it follows** was read on 2026-12-26: Chen et al. 2022, 1024 channels in macaque V1 and V4 (DOI
  10.1038/s41597-022-01180-1): "the raw data were filtered between 0.5 and 9 kHz. A full-wave rectification was performed
  on the filtered signal, followed by a low-pass filter of 200 Hz", Butterworth of order 4, kept at 1 kHz. Their LFP is
  low-passed at 150 Hz and kept at 500 Hz. They do not say whether the filters ran both ways, or that a reference was
  taken off. Supèr & Roelfsema (2005), which the parent design names, could not be read openly.
- **Where ours differs:** the band ends at 5 kHz, as the parent design has it; the low-pass is 400 Hz; the median is taken
  off first. **A person who wants their 200 Hz filters our MUA once more**, which gives nearly the same signal. The other way
  round is not possible, so the wider one is kept.

## 5. Where it goes

- **Worked out once** for each probe, segment and parameter set, on scratch, and freed with the session. An activation's
  file copies the part that falls in its blocks. Two montages of one session do not filter it twice.
- **In the NWB file**, layout 8 or later: `processing/ecephys`, with `LFP` and a `MUA` series for each probe, tied to the
  electrodes the file already has. Each electrode gains `label` and `interpolated`, for each signal apart.
- **The file waits for its signals.** If they fail, it is published without them and says why. When they work later, it
  is replaced as any correction is.
- **Intan** goes the same way, with one difference: a session with stimulation gets neither signal until artifacts are
  removed (piece 2b-4). It says so, and is not silently spoilt.

**Size:** 384 sites, 16-bit, LFP at 500 Hz and MUA at 1 kHz: 4.1 GB an hour a probe before compression. For the first year's
two rigs, 20 hours each a week and four probes, about 660 GB a week and 33 TB in 50 weeks. The owner was shown 22 TB,
for 500 Hz. This stays online for good, and
section 11 of the storage design does not count it. How far it compresses is measured in the first task.

**Measured on 2026-12-25**, on 20 s of one synthetic probe (384 sites, 30 kHz, whole chain, 32-bit numbers), on a shared
16-core Linux workstation with no graphics card. Real recordings may differ in both.

- **Speed:** 1.09 s of work for a second of one probe on one thread, 0.33 s on four. Four probes then take 1.3 times the
  recording's length on four threads: about 11 hours for an 8-hour session. Finding the bad channels is not in it.
- **As built, up to the median** (`ephys/chain.py`, 2026-12-26, the same workstation with other work on it): 0.47 s for a
  second of one probe on one thread and 0.20 s on four, read from a file in pieces of one second. That is the AP chain of
  section 3; the LFP's and the MUA's own filters come on top. Finding the bad channels takes 6 to 8 s a probe and
  segment, however long it is. Memory stayed at 2.3 GB on an 8-hour recording with four threads.
- **Compression:** gzip with shuffled bytes keeps 51% of the LFP and 46% of the MUA, so about 16 TB a year in place of 33.

**Time:** an hour of four probes is about 360 GB to read. The first task also measures how long that takes on this
software's machine, without a graphics card. Kilosort shares that machine.

## 6. Order of building

1. The synthetic recording with clocks of its own and the wave; measurements of size and speed.
2. `ProbeClock`, the check, and the correction of the parent design.
3. The reader and the filters, with `Preprocessing`.
4. LFP and MUA on scratch.
5. The NWB file, its reader and the listing.

Real recordings then confirm it: the bad channels, the median for MUA, and the wave itself.

## 7. How it is tested

- A planted event sits at the same session time on the probe and on the NI card after 8 simulated hours at 10 ppm, to
  within 0.1 ms. **With the wave ignored, the same test must fail.**
- A wave that is missing, late, doubled or interrupted is named and never paired wrongly.
- A sine at 40 Hz comes through LFP with its height and phase; one at 400 Hz does not appear at a false frequency.
- MUA rises where planted units fire more, and has no delay against their spikes.
- Dead and noisy sites that were planted are found. A slow gradient along the probe survives in the LFP.
- Two stretches worked out apart are the same, sample for sample, as one.

## 8. Decided before, so not asked again

500 Hz for the LFP; no reference for LFP; bad channels interpolated and outside channels kept; nothing filtered is
kept but these two signals. A project that needs a faster LFP makes its own from the archive with another parameter set.

## 9. What the file must say (added 2026-12-26, after wl-xcon's answer)

wl-xgameover is the first program outside this one to read these signals. It asked for four things, and each helps any
analysis:

- **Reading is lazy.** Opening a file's view loads no samples. One call takes a probe, a signal, channels and a time span,
  and gives the samples with their times.
- **The clock is named.** Sample times are the file's session time, the same as the trials' and events', and a field says
  so. No sample is made up for a gap: samples are missing there, their times jump, and a table lists each gap.
- **Why a signal isn't there is a code and not a sentence:** the session recorded no probe; the signals failed, with a
  second field for the reason; the probe was stimulated. A file of a layout before 8 has no such field, and the reader
  answers for it.
- **The filters' edges:** the filters run both ways, so their delay is zero, and the file says so. It also gives, for each
  signal, how long after a start, before an end and on each side of a gap the values aren't to be trusted. That length is
  measured in a test, and not only calculated.

- **What a filter run both ways does to an onset** (wl-xcon's caution): it has no delay, and it spreads a sharp change
  backward as well as forward, so a response can seem to begin before it did. For each signal the file gives every filter
  (kind, order, corner frequencies, run both ways) and the width of this in ms, with the sentence that an onset finer than
  that needs the spikes or the raw data. Measured on 2026-12-26 for a sudden step, with the fourth-order low-pass:

  | | reaches 10% of the step | small ripple (over 1%) from | half height |
  |---|---|---|---|
  | LFP, 200 Hz | 1.1 ms early | 6 ms early | on time |
  | MUA, 400 Hz | 0.6 ms early | 3 ms early | on time |

  The MUA's band-pass before it adds about 0.6 ms at 5% of a spike's peak. The numbers in the file come from the filters as
  built, by a test.

**The test file** for layout 8 has two probes, a dead channel that was interpolated, one that could not be, a gap, and a
second activation whose signals failed. wl-xcon gets it, and the format, before the merge.
