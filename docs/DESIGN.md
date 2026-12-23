# Design

Why verdict is built the way it is. Each entry records a decision, the
alternatives considered, and the evidence. The contract itself is in the
[README](../README.md#the-decide-contract-v1).

## 1. The /decide contract

**Context:** The gateway has to work with a fake worker now and a trained model later, and the two need to be benchmarked against each other.

**Decision (fixed contract):** The `/decide` contract is fixed, so worker implementations can be swapped without touching the gateway, and each side can be built and tested independently of the other. Because every worker accepts the same requests and returns the same response shape, benchmarks are directly comparable: any difference in latency comes from the worker, not the interface.

**Decision (strict validation):** Any request that breaks a contract rule is rejected with a 422 and a clear error, never corrected or guessed at. A bug in the caller's code then shows up straight away instead of producing plausible but wrong results. For example, a request with `min >= max` is rejected rather than corrected.

**Alternatives (strict validation):**
- Correcting bad input, e.g. swapping `min` and `max`: hides bugs in the caller's code, doesn't handle `min == max`, and leaves the labels describing the wrong values.

**Decision (ties):** When options share the highest probability, `answer` is the first in declared order: the first listed for `choice`, `yes` for `yes_no`, the lowest value for `score`. This creates a positional bias, which is acceptable because exact ties are very rare with a real model.

**Alternatives (ties):**
- Alphabetical: moves the bias from list position to options starting with "a".
- Random: not deterministic, so tests become flaky and cached answers could differ from the worker's.
- Random, seeded from a hash of the input: deterministic, but more complex to implement and harder to document.
- Reporting the tie: honest, but every caller would have to handle a tie case, so `answer` would no longer be a simple branch.

**Decision (`min` and `max`):** `min` and `max` are `i8`, so they must be between −128 and 127; serde rejects anything outside that range with a 422 before validation runs. The scale's width is computed in `i16`, because two `i8` values can be up to 255 apart, which would overflow `i8`.

**Alternatives (`min` and `max`):**
- A wider type such as `i32`: allows larger values, but only moves the overflow problem to extreme inputs; the subtraction would still need care.
- `checked_sub` in `i8`: also safe, but turns overflow into a `None` that has to be handled as a separate error, which is more code than widening.

**Consequences:**
- The trained model in Phase 5 can replace the fake worker without any gateway changes. The cost is that any change to the contract means updating every worker and client together.
- Callers get precise errors, but the API is unforgiving: a client with a small bug gets a 422 instead of an answer.
- Callers can't use scales with values outside −128 to 127. No realistic rating scale needs them, and the limit is documented in the contract's Clarifications.

## 2. Fake worker model

**Context:** The real model doesn't exist yet, but the gateway needs something behind it to build and benchmark against. The fake worker implements the full `/decide` contract and simulates a model's behaviour.

**Decision (latency model):** Each request sleeps for a simulated forward-pass cost:

latency = base + (input bytes × per-byte cost) + (options × per-option cost)

- Base: 20 ms, the fixed cost of any forward pass, whatever the input.
- Per byte: 10 µs, because reading a longer input takes longer.
- Per option: 2 ms, the cost of scoring each declared option.

These values were chosen to give realistic-looking latencies in the tens of milliseconds. They are not measured from a real model.

**Alternatives (latency):**
- Fixed latency for every request: `choice_short` and `choice_long` would cost exactly the same, so benchmarks couldn't show how payload size affects throughput and latency, which the M6 batching results depend on.

**Decision (probabilities):** Each option's weight comes from hashing the input together with the option, and weights are normalised so the probabilities sum to 1. The same request always gets the same probabilities; changing one character of the input reshuffles them.

**Alternatives (probabilities):**
- Random probabilities: the worker would give a different answer every time it is asked. Once the M2 cache exists, a cache hit and a cache miss would then return different answers to the same request, so the cache would change the system's behaviour rather than only its speed. Results would also not be reproducible across test and benchmark runs.

**Decision (fast rejects):** Invalid requests are rejected before the simulated forward pass, without sleeping, because a real model server would reject them before running inference.

**Consequences:**
- The probabilities are nearly flat: the first `choice_short` test with 3 options gave 0.31, 0.34 and 0.35. A real model is usually more decisive.
- `DefaultHasher` is stable between runs of the same build, but not guaranteed across Rust versions, so the exact probabilities may change after a toolchain upgrade.
- In a real transformer, attention cost grows roughly with the square of the input length (in tokens), so a linear per-byte cost understates the latency of long inputs.
- Benchmarks should mostly use valid requests: invalid ones measure validation code, not the simulated model.

**Evidence:** For `choice_short.json` (42 bytes, 3 options) the formula predicts 20 + (42 × 0.01) + (3 × 2) = 26.42 ms. Two identical requests measured 27.80 ms and 28.11 ms, about 1.4–1.7 ms above the prediction. The gap comes from Tokio's timer, which works at roughly 1 ms resolution so sleeps round up, plus the time the handler spends hashing, building the response and serializing it. The 0.3 ms difference between the two identical requests is run-to-run jitter, which is why benchmarks report p50 and p99 over many requests rather than single measurements.

## 3. Gateway and M1 baseline

**Context:** M1 puts a gateway in front of one worker and measures it against direct access to the worker. The result is the baseline that later milestones (cache, load balancing, batching) are compared against.

**Decision (raw-byte forwarding):** The gateway forwards the request body unchanged, together with the client's `content-type` header, and returns the worker's status code, `content-type` and body unchanged. It does not parse requests; the worker enforces the contract. All 46 contract tests pass through the gateway exactly as they do against the worker directly, including 400, 415 and 422 cases, so the gateway is transparent to clients.

**Alternatives (raw-byte forwarding):**
- Parse into `DecideRequest` and re-serialize: lets the gateway reject bad requests before the network hop, and is needed later for cache keys based on meaning and for batching. Rejected for M1 because a baseline should measure the minimum forwarding cost, and it would duplicate the contract types in the gateway.
- **Revisit at M2:** with raw bytes as cache keys, two requests that differ only in whitespace or key order get different keys, which may lower the hit rate. The M2 hit-rate numbers will show whether this matters.

**Decision (shared HTTP client):** One `reqwest::Client` is created at startup and shared through axum state, so connections to the worker are pooled and reused. A client per request would open a new TCP connection every time, and the baseline would measure connection setup rather than the gateway.

**Decision (timeouts and errors):** Connecting to the worker times out after 200 ms. The whole request (sending and reading the body) times out after 700 ms by default, configurable with `UPSTREAM_TIMEOUT_MS`. A timeout returns 504; any other failure to reach the worker or read its reply returns 502. Both use the contract's JSON error body.

The 700 ms default is about 4× the fake worker's worst legitimate latency: 20 ms + (8,192 bytes × 10 µs) + (32 options × 2 ms) ≈ 166 ms. The headroom covers queueing under load.

Tests: a worker that accepts the connection and never answers (`nc -l`) returns 504 once the timeout fires; a stopped worker returns 502; with `UPSTREAM_TIMEOUT_MS=10`, every valid request returns 504 because the worker's shortest possible latency is about 24 ms. That last test shows the cost of a timeout set too short: a healthy worker, with every request that does real work failing.

**Alternatives (timeouts):**
- No timeout: a stuck worker would hold a gateway task, a connection and a waiting client indefinitely, gradually draining capacity.
- A shorter timeout: the highest measured p99 was 53 ms, so 200–300 ms would fit the "a few times p99" rule of thumb. Not chosen because the benchmarks did not include the worst-case payload (8 KB, 32 options, about 166 ms). To be revisited when the real model replaces the fake worker.

**Evidence:** Release builds, all three processes (load generator, gateway, worker) on one 8-core Apple Silicon laptop, `oha` closed-loop for 15 s per run after a 3 s warm-up. Results in `bench/results/`; the runs below are at commit `ea02fbd`.

`choice_short`, second run:

| Clients | Worker req/s | Gateway req/s | Worker p50 | Gateway p50 | Gateway overhead (p50) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 34 | 34 | 28.64 ms | 29.09 ms | 0.45 ms |
| 8 | 276 | 270 | 28.79 ms | 29.51 ms | 0.72 ms |
| 32 | 1,089 | 1,049 | 29.37 ms | 30.54 ms | 1.17 ms |
| 128 | 4,282 | 4,219 | 29.67 ms | 30.13 ms | 0.46 ms |

- **Gateway cost:** 0.3–1.4 ms p50 across both runs and all three payloads, and at most 4.5% of throughput.
- **Little's Law holds:** throughput ≈ clients ÷ latency at every level (e.g. 128 ÷ 29.67 ms ≈ 4,318 req/s predicted, 4,282 measured). Throughput was still scaling linearly at 128 clients, so the system's limit was not reached.
- **The tail moves first:** from 1 to 128 clients, worker p50 rose by about 1 ms but p99 by about 4 ms (30.3 → 34.3 ms in the first run).
- **The latency model holds:** every payload measured about 2.3 ms above the formula in Entry 2 (timer resolution and handler overhead), e.g. `choice_long` predicted 42.4 ms, measured 44.8 ms.
- **Open-loop at 500 req/s:** gateway overhead 0.31 ms p50 and 0.35 ms p99, the cleanest overhead measurement. p99 was no worse than closed-loop, as expected at about 12% of capacity: with no queueing there are no stalls for coordinated omission to hide. A run near capacity would be needed to see a difference.

**Open question:** gateway overhead peaks at 32 clients (1.39 ms and 1.17 ms in two runs) and is lower at both 8 and 128. It reproduced, so it is not random noise, but the cause is unknown. One hypothesis: at moderate load the gateway's threads repeatedly go idle and must be woken, while at 128 clients there is always work queued. Profiling would be needed to confirm it.

**Consequences:**
- The baseline for later milestones is about 30 ms p50 and 4,200 req/s through the gateway at 128 clients for `choice_short`.
- The load generator shares the laptop's CPUs with the servers, so these numbers are a lower bound on what the gateway and worker could do alone.
- `ErrorBody` is duplicated in the worker and the gateway. Shared types could move to a common crate when there is more to share.

## 4. Decision model v0: training and evaluation

**Context:** The fake worker's probabilities are deterministic but unrelated to the input's meaning. v0 is the first real model behind `/decide`: a pretrained encoder fine-tuned in PyTorch. Because the contract lets callers declare any options, the model has to score options it may never have seen.

**Decision (architecture):** A cross-encoder that scores each `(input, option)` pair with one logit. Softmax then turns the logits into probabilities across options. This fits the current `/decide` contract because the option text is part of the model's input, so the model can score any set of options handed to it.

**Alternatives (architecture):** 
- A fixed 4-label classifier. This was rejected as it is fixed onto its four given labels, which would break `/decide` because callers declare their own options, and a fixed classifier can only answer its four. 
- A bi-encoder which turns the input and each option into vectors separately and compares them. This option is cheaper at scale, since each option's vector can be computed once and reused while serving, but it is usually less accurate since the input and option never "see" each other. 

**Decision (base model):** `nreimers/MiniLM-L6-H384-uncased` model with ~22M parameters was used, since it is a good balance of accuracy and speed for training and serving. It is also a common base for compact sentence and search models.

**Alternatives (base model):**
- `prajjwal1/bert-mini`. ~11M parameters, so it is faster to train but less accurate.
- `distilbert-base-uncased`. ~66M parameters, so it is more accurate, but about 3x slower to train and serve than MiniLM.

**Consequence (base model):** Since the model is "uncased", the options are case-insensitive, meaning "Sports" and "sports" mean the exact same thing to the model.

**Decision (data):** A shuffled (`seed=42`) sample of 10,000 training articles from the 120,000-article `fancyzhx/ag_news` set. This sample size was chosen because it is small enough to iterate on quickly. 9,000 articles were used for training and 1,000 for validation. The 7,600-article test split was untouched during training and was used only for final evaluation. Each article became four pairs, one for each topic: one positive (its true topic) and three negatives, so 25% of pairs are positive. That gives 36,000 training pairs and 4,000 validation pairs. Text was cleaned using `clean_text(article)` which replaced backslashes with spaces and `#39;` with an apostrophe.

**Decision (training):** Binary cross-entropy on logits, `AdamW` with a learning rate of 3e-5, batch size 32 and a maximum length of 128 tokens. The learning rate is in the range typical for fine-tuning (2e-5 to 5e-5), since larger steps risk overwriting what the model learned in pretraining. Training ran for one epoch on an Apple Silicon GPU (MPS). Before the full run, the model was trained repeatedly on a single batch to confirm the setup could learn at all, resuling in the loss falling from 0.692 to 0.092 in 50 steps.

**Evidence (training):** Validation loss fell from 0.691 before training to 0.145 after one epoch. The average training loss over the epoch was 0.274 (it is higher than validation loss because it includes the early batches, before the model had learned anything). The epoch took 599 s (0.53 s per step). Results are in `training/results/`. 

**Evidence (test set):** 88.50% accuracy on the 7,600-article test split, against a 25% baseline (random guessing, or always predicting one topic, since the test set is balanced). For context, published results for fully fine-tuned BERT-sized models on AG News are around 94–95%, with the full 120,000 articles, larger models and more epochs.

| Topic | Accuracy |
| --- | ---: |
| Sports | 96.5% |
| World | 89.8% |
| Sci/Tech | 83.9% |
| Business | 83.8% |

The main confusion is between Business and Sci/Tech (371 of the 874 errors), which overlap in the data, eg: articles about technology companies' earnings.

**Evidence (renamed options):** With the four labels reworded (World → "international news", Sports → "athletics and games", Business → "economy and finance", Sci/Tech → "science and technology"), test accuracy fell to 67.04%. Almost all of the drop came from Sports, which fell from 96.5% to 21.6%; 1,243 of the 1,900 Sports articles were predicted as "science and technology". "economy and finance" scored higher than "Business" (86.2%).

To see whether a different wording would work, Sports label alternatives were compared on the 1,000 validation articles (other labels fixed as above). The failed renaming scored 23.7% on validation against 21.6% on test, so validation was a reliable stand-in.

| Sports label | Sports accuracy (of 262) |
| --- | ---: |
| "Sports" (trained label) | 96.2% |
| "football" | 81.3% |
| "athletic" | 61.5% |
| "athletics and games" | 23.7% |
| "games and tournaments" | 18.3% |
| "athletics" | 15.3% |
| "teams, players and matches" | 13.7% |

**Consequences:**
- Accuracy depends heavily on how the options are worded, for some topics more than others: Sports fell from 96.2% to between 13.7% and 81.3% depending on its label, while "economy and finance" scored higher than "Business". This suggests the model learned the trained label strings more than their meaning. A possible fix is to train with several phrasings per topic and evaluate on phrasings held out from training.
- The hypothesis that the word "games" caused the Sports failure was tested and rejected: "teams, players and matches" (13.7%) scored lower than "games and tournaments" (18.3%), the label that kept "games".
- When the Sports label is weak, most misclassified Sports articles go to "science and technology" rather than spreading across the other topics. The cause is unknown.

**Limitations:**
- Only one epoch was tried.
- Training took place with the same four labels for every article.
- Results come from a single training run. A different random seed (different shuffling and a different starting output layer) could change accuracy, and with one run the size of that variation is unknown.
- Training used 9,000 of the 120,000 available articles, which is part of why accuracy is below published results for the full dataset.

**Method:** Label alternatives were compared on the validation set only. The test set was used once, for the original and renamed labels, so that no choice was tuned on it. **Update:** The test set was later reused in entry 5 for calibration only. T was fitted on validation, and no choice was made from the test results.

## 5. Calibration of v0

**Context:** Callers act on the probabilities like "route automatically above 0.9", which only works if 0.9 really means about 90%. v0 was trained per pair with a sigmoid (binary cross-entropy), but the contract's probabilities come from a softmax across options. Training never directly optimised the softmax probabilities, so there was no reason to expect them to be calibrated.

**Decision (measurement):** Confidence is the top softmax probability for each article. Calibration is measured with a reliability diagram and expected calibration error (ECE): predictions are grouped into 10 equal-width confidence bins, and each bin's gap between accuracy and confidence is weighted by its share of predictions. The baseline is the test set at T = 1.

**Decision (temperature scaling):** Divide the logits by a single value, T, before the softmax. Accuracy does not change, because the top option stays the top option. T was fitted on the 1,000 validation articles by grid search (0.5 to 10, step 0.1), minimising cross-entropy, then evaluated on the test set. T is saved in `checkpoints/v0/calibration.json`, alongside the model, for the worker to apply.

**Alternatives:**
- Ship the raw softmax: simpler, but overconfident.
- A separate correction per confidence range, e.g. histogram binning or isotonic regression: can fix errors that go in different directions, but has more to fit from only 1,000 validation articles, so it risks overfitting. Temperature scaling was chosen for its simplicity and single parameter.

**Evidence:** The fitted temperature was T = 1.6. Results on the 7,600-article test set:

| | Before (T = 1) | After (T = 1.6) |
| --- | ---: | ---: |
| ECE | 0.0646 | 0.0224 |
| 0.8–0.9 bin: claimed → actual | 85.5% → 68.2% | 85.6% → 83.2% |
| 0.9–1.0 bin: claimed → actual | 99.2% → 93.5% | 97.4% → 95.3% |
| Accuracy | 88.50% | 88.50% |

![Reliability diagram](../training/results/reliability_v0.png)

- **Before:** the model was overconfident in every bin but one. The top bin held 85% of predictions, and the 0.8–0.9 bin had the largest gap, at 17 points.
- **After:** ECE fell by about 65%. The top bin is still slightly overconfident, while the 0.4–0.6 range is now slightly underconfident (e.g. 55.1% claimed, 59.0% actual).

**Evidence (does it transfer to other wordings?):** The same test articles were scored with the renamed options from Entry 4 ("international news", "athletics and games", "economy and finance", "science and technology"), chosen before any calibration results were seen. The original T = 1.6 was applied unchanged, and a separate T was fitted on the renamed validation logits.

| Renamed options (accuracy 67.04%) | ECE |
| --- | ---: |
| T = 1 | 0.0484 |
| T = 1.6 (fitted on original labels) | 0.1234 |
| T = 0.9 (refit on renamed validation) | 0.0405 |

- With harder options, the model lowered its confidence roughly in step with its accuracy: only 1,345 predictions reached the top bin, against 6,485 with the original labels. Uncalibrated ECE was therefore lower than for the original labels, despite accuracy being 21 points lower. Low ECE means the probabilities are honest, not that the answers are right.
- The renamed probabilities are underconfident at the top (the 0.8–0.9 bin claims 85.0% and gets 93.2%) and overconfident in the low-middle range (the 0.4–0.5 bin claims 45.4% and gets 36.7%). A temperature above 1 lowers confidence further, so T = 1.6 made calibration about 2.5× worse. The refit temperature fell below 1, and even it removed little of the error, because the errors go in opposite directions.

**Consequences:**
- With the original four labels, a confidence above 0.9 now means about what it says: those predictions are right 95.3% of the time.
- The worker applies T = 1.6, because it is the measured improvement for the wording the model was trained on. For any other wording, calibration is unvalidated, and in the one case tested the saved T was harmful.
- The right temperature depends on the option wording, and in this contract the caller chooses the wording. Making the model robust to wording, e.g. training on varied phrasings of each label, is a training problem for the next model version, not something calibration can fix.
- T belongs to this checkpoint: retraining means refitting it.

**Limitations:**
- Transfer was tested with one alternative wording only. The direction of the effect (a lower T for the renamed options) may not hold for other wordings.
- Every article had exactly four options. The contract allows up to 32, and calibration at other option counts is untested.
- ECE can hide bad behaviour in small bins: before scaling, the 0.8–0.9 bin's 17-point gap contributed only 0.008 to the ECE, yet a threshold of 0.8 relies on exactly that range. Per-bin results should be read alongside it.
- One parameter can't fix errors in opposite directions. This shows as a small mismatch with the original labels, and as a large one with the renamed options.