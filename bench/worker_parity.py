#!/usr/bin/env python
"""Check that the worker returns the same probabilities as the offline model.

    cd training && uv run python ../bench/worker_parity.py [http://127.0.0.1:9002]
"""
import json
import sys
import urllib.request
from pathlib import Path

import torch

TRAINING = Path(__file__).resolve().parent.parent / "training"
sys.path.insert(0, str(TRAINING))
from data import load_test_articles  # noqa: E402

N = 200
TEMPERATURE = 1.6
OPTIONS = ["World", "Sports", "Business", "Sci/Tech"]  # column order of the cached logits
MAX_DIFF = 1e-4

url = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:9002") + "/decide"
articles = load_test_articles()[:N]
logits = torch.load(TRAINING / "results" / "test_logits_original_v0.pt")[:N]
expected = torch.softmax(logits / TEMPERATURE, dim=1).tolist()
offline_answers = [OPTIONS[j] for j in logits.argmax(dim=1).tolist()]

worst, worst_i, correct, mismatches = 0.0, 0, 0, []
for i, ((text, label), want) in enumerate(zip(articles, expected)):
    body = {"input": text, "question": {"type": "choice", "options": OPTIONS}}
    request = urllib.request.Request(
        url, json.dumps(body).encode(), {"content-type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        reply = json.load(response)
    got = reply["probabilities"]
    assert set(got) == set(OPTIONS), f"article {i}: wrong options {list(got)}"
    for option, p in zip(OPTIONS, want):
        diff = abs(got[option] - p)
        if not diff <= worst:  # also catches NaN
            worst, worst_i = diff, i
    correct += reply["answer"] == OPTIONS[label]
    if reply["answer"] != offline_answers[i]:
        mismatches.append(i)

accuracy = correct / N
offline_accuracy = sum(a == OPTIONS[l] for a, (_, l) in zip(offline_answers, articles)) / N
ok = worst < MAX_DIFF and not mismatches
print(f"articles:           {N}")
print(f"largest difference: {worst:.2e} (article {worst_i}, limit {MAX_DIFF:.0e})")
print(f"answers differing:  {len(mismatches)} {mismatches[:10]}")
print(f"accuracy:           {accuracy:.2%} (offline, same articles: {offline_accuracy:.2%})")
print("PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
