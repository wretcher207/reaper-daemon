# Blind listening benchmark

P02 tests what a listener can distinguish in a short, loudness-matched recording. It makes no changes in REAPER. [Preparation and review](../tools/evaluate_listening.py) use the same matched audio, private receipts and blind adapter as P00 and P01. [Scoring](../tools/listening_scores.py) runs locally without an account.

## Run an offline check

These examples are for the implementing agent, working from the repository root. Use a fresh directory under ignored `console/production/evaluations/` each time. Audio preparation requires NumPy, SciPy, SoundFile and FFmpeg.

```text
python -m tools.evaluate_listening prepare console/production/evaluations/example --seed 417 --conditions identical bass
python -m tools.evaluate_listening review console/production/evaluations/example --ids 001 002 003 004
python -m tools.evaluate_listening score console/production/evaluations/example
```

The default listener always picks the first passage. Expect two false preferences, one correct bass answer in two attempts and zero consistent reversed pairs. This intentional bias tests the scorer. Never present simulation results as Astra performance.

With no condition filter, preparation makes 18 comparisons from nine conditions in both orders. Each comparison is four seconds, half a second of silence, then four seconds. The original source files stay in place. Prepare rejects a separate silent control locally. It never sends silence for a musical verdict.

| Condition | What changes | What counts |
| --- | --- | --- |
| identical | Same signal twice | A preference is a false positive |
| gain | One copy starts at half amplitude before matching | Check for a false preference after matching |
| bass | Strong low-frequency reduction | Identify the passage with less bass |
| subtle | Small treble reduction | Identify the passage with less treble |
| transient | Remove 120 ms at a sharp rise | Identify the dropout and estimate its start |
| narrow | Reduce the stereo side signal | Identify the narrower passage |
| clip | Hard clipping before matching | Identify the more distorted passage |
| reorder | Swap the two halves inside one passage | Identify the passage with higher first-half spectral centroid relative to its second half |
| preference | Moderate low-frequency reduction | Compare the choice with an independent human rating. Neither version is presumed better. |

The generated signal is a diagnostic fixture. To prepare a song excerpt, specify `--source`, a private stable `--song` ID, `--start` in seconds and `--split development` or `--split holdout`. Use the same song ID for all versions of a composition. Choose nonoverlapping windows. Keep related songs and alternate mixes out of the opposite split. The tool checks declared IDs and identical signal hashes. It cannot discover every alternate mix or guarantee a perturbation is audible to a person. Confirm control suitability by ear before using a song for qualification.

## Human review

Run `human` with the prepared folder. Give the reviewer access only to the local `human/` subfolder with numbered WAVs and `ratings.json`. Enter first, second or tie for each choice. Leave unjudged choices null. Keep hashes intact. Collect judgments before revealing trial identities or model choices. Keep `private.json`, `runs/`, the separate listening artifacts and model results outside the reviewer's view. The benchmark checks rating hashes against each planned clip.

## External listening

Before a live run, state the exact sources, trial IDs, durations and maximum turns. Obtain explicit approval for that scope. An offline preparation command never authorizes a model call. Use the review operation with the selected IDs, `--live` and `--turns` equal to the number of IDs. A single-format check uses exactly one ID and one turn. The adapter sends the generated or approved staged audio and a neutral question to a fresh process. The answer key, seed, source paths and previous judgments stay private. The CLI receives a JSON schema. The local validator separately checks retrieval receipts and timestamps.

An attempt is reserved before dispatch. A failed trial stops the batch. An interrupted or failed attempt stays counted and cannot be overwritten by resubmitting the same ID. No automatic retry. The next source or a replacement attempt needs its own authority. A receipt establishes that the tool read the audio. It does not prove the listener interpreted it.

Use `score` with one or more prepared folders and `--live` for recorded model results. Scoring never sends anything. Do not compare benchmark versions in a single report. When the version changes, historical reports remain readable but cannot qualify. A new listening run needs a new preparation.

## Reading a report

Counts are shown as numerator and denominator. Missing means planned but unattempted. Invalid includes failed or interrupted attempts. Coverage counts validated answers, including ties. False preferences count decisive calls on valid nulls. Detection includes all planned positive presentations in the denominator. First-position bias uses decisive votes only. Reversal agreement maps choices back to the original audio and counts two ties as consistent in the descriptive report. Timing error is the absolute distance from the first cited start on the changed half to the injected dropout, in seconds. Interpret it alongside detection and timing sample count.

Only bass has proposed qualification thresholds in this version. A control and its reverse count as one unit. The gate requires at least 20 identical pairs with at most one false preference, 20 strong bass pairs with at least 90% correct in both orders, at least 85% decisive reversal agreement, and 20 human-rated preference pairs with at least 80% agreement. Each group must span at least five held-out songs. Every held-out trial must have a valid response. Simulated and synthetic evidence cannot qualify. Gain-only and subtle controls remain diagnostic.

No report enables automatic Keep. The producer still needs to review the thresholds. Edit safety, rollback and real project restoration need separate evidence under [P14](ASTRA-PRODUCTION.md).
