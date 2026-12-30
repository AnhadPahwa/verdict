# verdict

Rust serving platform for a from-scratch, calibrated decision model, built and measured in stages to explore system design trade-offs.

> **Status:** M1 complete (Rust gateway + fake worker, benchmarked). Decision model v0 trained, evaluated, calibrated and served: 88.5% test accuracy on AG News, calibration error cut from 0.065 to 0.022, and a Python worker that passes all 46 contract tests through the gateway. Next: benchmark the real model against the fake worker.

## What it is

Most language models generate text. This one makes **decisions**: you send some input plus a set of declared answer options, and it returns a probability for each option in a single forward pass.

```
"Customer says the payment failed twice and they need it fixed today."
  → billing: 0.87   technical: 0.11   account: 0.02
```

The project has two halves:

1. **The serving system** — a Rust gateway in front of a pool of inference workers, with caching, load balancing, health checks, rate limiting and dynamic batching. Built first against fake workers, then deployed to the cloud.
2. **The model** — a cross-encoder that scores each `(input, option)` pair and turns the scores into calibrated probabilities. Version 0 fine-tunes a small pretrained encoder in PyTorch and is served by a Python worker behind the same contract the fake workers use. A model trained from scratch replaces it later, behind the same contract; a Rust ([`candle`](https://github.com/huggingface/candle)) worker is a possible later step.

Every design decision is measured. The [design doc](docs/DESIGN.md) records what was built, which alternatives were rejected, and the numbers behind each choice.

## Architecture

```mermaid
flowchart LR
    C[Clients] --> G[Gateway<br/>Rust]
    G --> RL[Rate limiter]
    G --> CA[(Cache)]
    G --> B[Batcher]
    B --> W1[Worker 1]
    B --> W2[Worker 2]
    B --> W3[Worker 3]
    G -. health checks .-> W1
    G -. health checks .-> W2
    G -. health checks .-> W3
```

Workers are interchangeable behind the `/decide` contract:

| Stage | Worker implementation |
| --- | --- |
| Now | Fake worker (Rust) — simulates single-pass latency that scales with input length and option count |
| Now | Decision model v0 (Python, `worker-model/`) — MiniLM-L6 cross-encoder fine-tuned in PyTorch, temperature-calibrated, served on CPU |
| Later | From-scratch transformer with a decision head, behind the same contract |

## The `/decide` contract (v1)

This contract stays fixed when workers are swapped, so the gateway never changes. Workers and the gateway both speak it.

`POST /decide` with `content-type: application/json`.

### Request

```json
{
  "input": "Customer says the payment failed twice and they need it fixed today.",
  "question": {
    "type": "choice",
    "options": ["billing", "technical", "account"]
  }
}
```

| Field | Rules |
| --- | --- |
| `input` | String, 1–8,192 bytes (UTF-8) |
| `question.type` | One of `choice`, `yes_no`, `score` |

Unknown fields are ignored, so optional fields can be added later without breaking older clients.

### Question types

| Type | Fields | Options, in declared order | Example |
| --- | --- | --- | --- |
| `choice` | `options`: 2–32 unique, non-empty strings | As listed | Which team should handle this ticket? |
| `yes_no` | None | `yes`, `no` | Is this message urgent? |
| `score` | `min`, `max`: integers (may be negative), with 1 ≤ `max` − `min` ≤ 10. Optional `labels`: exactly `max` − `min` + 1 strings, one per point from `min` upwards | Each integer from `min` to `max` | How positive is this review? |

Score request:

```json
{
  "input": "Arrived a day late but works perfectly. Would buy again.",
  "question": {
    "type": "score",
    "min": 1,
    "max": 5,
    "labels": ["terrible", "bad", "ok", "good", "great"]
  }
}
```

`labels` describe what each point means. They are passed to the model and do not change the response shape.

### Response

```json
{
  "type": "choice",
  "probabilities": {
    "billing": 0.87,
    "technical": 0.11,
    "account": 0.02
  },
  "answer": "billing",
  "model": "fake-v0",
  "latency_ms": 212
}
```

| Field | Rules |
| --- | --- |
| `type` | Same as the request's `question.type` |
| `probabilities` | One entry per option, each between 0 and 1, summing to 1 (±0.001). For `score`, keys are the integers as strings, e.g. `"1"` … `"5"` |
| `answer` | The most probable option, always a string that is a key of `probabilities`. Ties go to the first option in declared order: the first listed for `choice`, `yes` for `yes_no`, the lowest value for `score` |
| `expected` | `score` only. The probability-weighted mean of the scale, as a number |
| `model` | Non-empty string naming the model that answered |
| `latency_ms` | Time the worker spent on the request, in milliseconds, as a non-negative number |

Score response:

```json
{
  "type": "score",
  "probabilities": { "1": 0.02, "2": 0.03, "3": 0.10, "4": 0.45, "5": 0.40 },
  "answer": "4",
  "expected": 4.18,
  "model": "fake-v0",
  "latency_ms": 198
}
```

`answer` is the single most likely value; `expected` summarises the whole distribution. When they disagree a lot, for example on a split 1-or-5 opinion, read `probabilities`.

### Errors

Every error response has the body `{"error": "<human-readable message>"}`.

| Status | When |
| --- | --- |
| `400 Bad Request` | The body is not valid JSON |
| `415 Unsupported Media Type` | `content-type` is not `application/json` |
| `422 Unprocessable Entity` | Valid JSON that breaks a rule above: wrong field types, an unknown `type`, `min` ≥ `max`, a range over 11 points, a `labels` length mismatch, fewer than 2 or more than 32 options, duplicate or empty options, or `input` outside 1–8,192 bytes |
| `502 Bad Gateway` | Gateway only: no worker could be reached |
| `504 Gateway Timeout` | Gateway only: the worker did not answer in time |

### Clarifications

- **`expected`** is computed from the probabilities as returned, so a client can reproduce it from the response. It must match within ±0.001. It is absent, not `null`, for `choice` and `yes_no`.
- **Ties** are exact equality only: 0.4 and 0.40000001 are not tied.
- **`input` length** is measured in UTF-8 bytes of the decoded string, not characters: 4,096 `é` is 8,192 bytes.
- **`min` and `max`** must be between -128 and 127
- **`min` and `max`** must be JSON integers; `1.0` is rejected with 422.
- **Duplicate options** are exact, case-sensitive matches: `"Billing"` and `"billing"` are different options.
- **`labels`** must be non-empty and unique. `"labels": null` is the same as leaving the field out.
- **Missing required fields** (`input`, `question`, `options`, `min`, `max`) are rejected with 422.
- **Unknown fields** are ignored everywhere, including an `options` field on a `yes_no` question.
- **`content-type`** parameters are accepted: `application/json; charset=utf-8` is valid.
- **Key order** in `probabilities` is not meaningful. "Declared order" only decides ties.
- **When several rules break**, the first applicable error wins: 415, then 400, then 422.
- **Error responses** are served as `application/json` and always contain a non-empty `error` string. Other fields may be added later; clients should ignore fields they don't recognise.

## Roadmap

### Phase 1 — Rust foundations
- [x] Rust Book (core chapters) and Tokio tutorial

### Phase 2 — Local systems project
- [x] **M1** Gateway forwards to one fake worker; baseline throughput and p50/p99 latency
- [ ] **M2** Response cache with expiry
- [ ] **M3** Three workers, round-robin load balancing, health checks
- [ ] **M4** Dynamic batching
- [ ] **M5** Token-bucket rate limiter
- [ ] **M6** Containerised with Docker Compose
- [ ] Design doc v1

M2 onwards resumes once v0 is served behind `/decide`.

### Decision model v0 (in progress)
A pretrained encoder (MiniLM-L6) fine-tuned as a cross-encoder in PyTorch: each `(input, option)` pair gets a score, and scores are normalised into probabilities across the declared options.
- [x] Base model and data: AG News reshaped into `(article, topic, label)` pairs
- [x] Fine-tuning loop in PyTorch
- [x] Offline evaluation: held-out accuracy against a trivial baseline, plus a label-wording study
- [x] Calibration: reliability diagram, expected calibration error, temperature scaling, and whether it transfers to reworded options
- [x] Python worker behind `/decide`; all 46 contract tests passing directly and through the gateway, and a parity check against offline scoring
- [ ] M1 benchmark re-run: fake worker vs real model through the same gateway
- [ ] Add question–passage relevance data (Yes/No) and retrain

Known v0 limitations:
- Accuracy depends heavily on how options are worded: renaming the four labels drops test accuracy from 88.5% to 67.0%.
- The fitted temperature only helps for the trained wording; for the renamed options it made calibration worse (ECE 0.048 → 0.123). See [DESIGN entry 5](docs/DESIGN.md).
- `score` questions without `labels` give the model no text to score: probabilities come out near uniform.
- Inputs are truncated to 128 tokens (about the first 100 words), the length used in training; the rest of a longer input is ignored.

### Phase 3 — Cloud
- [ ] **M7** Single-VM deployment
- [ ] **M8** Gateway and workers split across machines
- [ ] Design doc v2

### Phase 4–5 — The from-scratch model
- [ ] Pretrain a tiny transformer
- [ ] Decision head and fine-tuning on Choice / Yes-No / Score data
- [ ] Calibration, compared with v0
- [ ] Replace v0 behind `/decide`; re-run all benchmarks
- [ ] Optional: Rust worker via `candle`

## Results

Filled in as each milestone completes. No numbers appear here until they've been measured.

| Milestone | Metric | Result |
| --- | --- | --- |
| M1 Baseline | Throughput / p50 / p99 | 4,219 req/s, p50 30.1 ms, p99 35.1 ms through the gateway at 128 clients (`choice_short`). Gateway adds 0.3–1.4 ms p50 depending on load (lowest at 1 and 128 clients, highest at 32) and costs <5% throughput vs the worker alone. [Full results](bench/results/m1-20261115-034553/summary.md) |
| v0 Accuracy | AG News test set (7,600 articles, 4 options) | 88.50% (trivial baseline 25%); 67.04% with reworded options. [Details](docs/DESIGN.md) |
| v0 Calibration | Expected calibration error, test set | 0.0646 uncalibrated → 0.0224 with temperature scaling (T = 1.6, fitted on validation); accuracy unchanged. [Reliability diagram](training/results/reliability_v0.png) |
| M2 Cache | p50 at 0% / 50% / 90% hit rate | — |
| M3 Failure | Error rate and recovery time when a worker dies | — |
| v0 Worker | Single worker on CPU, `choice_short` through the gateway (10 s runs) | 115 req/s, p50 8 ms at 1 client; 127 req/s, p50 121 ms, p99 184 ms at 16 clients. Throughput is CPU-bound, so extra clients mostly queue. Full benchmark to follow |
| M4 Batching | Throughput vs p99 across batch wait times | — |
| M5 Rate limiting | p99 for normal traffic under overload | — |
| M7–M8 Cloud | Local vs single-VM vs multi-machine | — |

## Running locally

Requires Rust. For benchmarks, also [`oha`](https://github.com/hatoo/oha) and `jq`.

```bash
git clone https://github.com/AnhadPahwa/verdict
cd verdict
cargo build --release
./target/release/worker-fake   # terminal 1: worker on :9001
./target/release/gateway       # terminal 2: gateway on :8080

bash bench/contract_test.sh http://127.0.0.1:8080   # 46 contract checks
bash bench/m1.sh                                    # M1 benchmark (~6 min)
```

Gateway settings: `WORKER_URL` (default `http://127.0.0.1:9001`) and `UPSTREAM_TIMEOUT_MS` (default 700).

### Training and evaluating v0

Requires [`uv`](https://docs.astral.sh/uv/). Uses Apple-silicon GPU (MPS) if available.

```bash
cd training
uv sync
uv run python train.py         # one epoch, ~10 min on an M-series Mac; saves checkpoints/v0
uv run python eval_choice.py   # test accuracy and confusion matrix
uv run python calibration.py   # ECE, temperature fit, reliability diagram
```

Checkpoints are not committed; `train.py` recreates them.

### Serving v0

Needs the checkpoint from `train.py` and `calibration.json` from `calibration.py`.

```bash
uv run --project worker-model uvicorn main:app --app-dir worker-model --port 9002   # terminal 1
WORKER_URL=http://127.0.0.1:9002 ./target/release/gateway                          # terminal 2

bash bench/contract_test.sh http://127.0.0.1:8080             # 46 contract checks
cd training && uv run python ../bench/worker_parity.py        # worker vs offline scoring
```

Worker settings: `MODEL_DIR` (default `training/checkpoints/v0`) and `DEVICE` (default `cpu`; `mps` is faster for large requests but slow on each new input shape).

A Docker Compose setup arrives with M6.

## Repository layout

```
Cargo.toml      Workspace root
CLAUDE.md       Rules for Claude Code in this repo
gateway/        Rust gateway: routing, cache, rate limiting, batching
worker-fake/    Rust fake worker implementing /decide
bench/          Contract tests, load-test scripts and results
training/       Python: data preparation, fine-tuning, evaluation, calibration
worker-model/   Python worker serving the trained model behind /decide (v0)
docs/           Design doc and diagrams
```

## Tech stack

- **Rust** — gateway and fake worker (`tokio`, `axum`)
- **Python** — model training (PyTorch, Hugging Face `transformers` and `datasets`) and serving (FastAPI, uvicorn)
- **Docker Compose** — local multi-service setup
- **AWS** — cloud deployment

## How this was built

Core logic (request forwarding, caching, rate limiting, batching and model code) is written by hand. [Claude Code](https://claude.com/claude-code) is used for configuration, Dockerfiles, CI, test and benchmark scripts, infrastructure, and code review. The split is enforced in [`CLAUDE.md`](CLAUDE.md).

## License

MIT