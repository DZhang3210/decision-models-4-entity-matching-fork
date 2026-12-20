# Grouped matching: progress

**Question:** when one record is checked against several candidates in a single request, how large can the group get before the answers or the confidence scores get worse?

**How we work:** for each topic, go toy example -> read how the authors did it -> write a short spec -> David builds it. David writes the code; Claude explains and reviews.

## Status

Next step: topic 1, step 1 (write five lines to `practice.jsonl`).

| # | Topic | Toy file | Their version | Toy | Read theirs | Spec | Built |
|---|---|---|---|---|---|---|---|
| 1 | Save, read back, skip finished | `toy_files.py` | `run_cell` in `src/run.py` | [ ] | [ ] | [ ] | [ ] |
| 2 | Build and send one request | `toy_request.py` | `payload` in `src/protocol.py`, `request` in `src/run.py` | [ ] | [ ] | [ ] | [ ] |
| 3 | Errors, retries, timing | `toy_errors.py` | `request` in `src/run.py` | [ ] | [ ] | [ ] | [ ] |
| 4 | 16 threads | `toy_threads.py` | `run_cell` in `src/run.py` | [ ] | [ ] | [ ] | [ ] |
| 5 | Group pairs by record | `toy_groups.py` | `select_body` in `runners/pplx_batching_cost_test.py` | [ ] | [ ] | [ ] | [ ] |
| 6 | Command arguments | `toy_args.py` | `main` in `src/run.py` | [ ] | [ ] | [ ] | [ ] |

Toy files go in `practice/`. The real script will be `runners/grouped_matching.py`.

### Topic 1 steps

1. [ ] Write one line for each ID `A` to `E`
2. [ ] Read them back and print the IDs
3. [ ] On a rerun, skip the IDs already saved (second run skips 5; delete two lines by hand and it adds back only those two)

## Experiment design

- **Model:** PPLX v1.2 (`perplexity/pplx-decider-v1.2`) through OpenRouter, locked to one provider. No frontier models.
- **Data:** WDC test set, the 463 left-hand records with 5 or more candidates (2,887 pairs, 282 matches).
- **Setups:** one pair per request (baseline), then grouped yes/no per candidate at sizes 2, 3 and 5. Same records in every setup. Size 10 is too big for WDC (only 15 records).
- **Not included for now:** "pick one winner", which is what ComEM calls select.
- **Order:** candidates shuffled with a fixed seed. Leftover smaller groups are sent as they are, with their real size saved.
- **Repeats:** 3 runs. Rerun the baseline instead of relying only on the authors' October answers.
- **Sending:** 16 threads, in alternating blocks of baseline and grouped.
- **Cost:** estimated well under $1.

## What each saved line holds

- **Asked:** request ID, record ID, candidate IDs in order, group size, run number
- **Came back:** full probability per candidate, model version, provider, raw response
- **Cost:** input tokens, output tokens, billed dollars (unknown stays unknown, not 0)
- **Time:** start time, seconds per attempt, thread count, errors and retries

Time is measured with our own timer and reported as end-to-end latency, including the network. The total time of each block is saved separately, for throughput.

## Rules for saving and resuming

- Only the main thread writes, one line as soon as each answer arrives.
- Request ID = setup + run number + record ID + candidate IDs in order.
- Only successes count as done. Failures go to a separate file and are retried on the next run.
- If the last line is half-written after a crash, drop it and redo that request.
- 30-second timeout. Stop if failures pile up or the spending limit is reached.

## Later: analysis

F1, calibration, and whether mistakes still fall on the pairs the model is unsure about.
