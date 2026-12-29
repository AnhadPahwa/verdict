from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

import torch

from transformers import AutoTokenizer,AutoModelForSequenceClassification

from starlette.concurrency import run_in_threadpool

import json
import time
import os
from pathlib import Path

MAX_INPUT_BYTES = 8192

DEFAULT_MODEL_DIR = Path(__file__).resolve().parent.parent / "training" / "checkpoints" / "v0"
MODEL_DIR = Path(os.environ.get("MODEL_DIR", DEFAULT_MODEL_DIR))

device = os.environ.get("DEVICE", "cpu")
tokenizer = AutoTokenizer.from_pretrained(MODEL_DIR)
model = AutoModelForSequenceClassification.from_pretrained(MODEL_DIR).to(device)
model.eval()

with open(f"{MODEL_DIR}/calibration.json") as f:
    TEMPERATURE = json.load(f)["temperature"]

print(f"worker: model {MODEL_DIR}, device {device}, T={TEMPERATURE}", flush=True)

class Invalid(Exception):
    pass

def error(status: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": message})

def reject_constant(name):
    raise ValueError(f"{name} is not valid JSON")

def is_int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)

def check_unique_non_empty(items, what):
    if not isinstance(items, list):
        raise Invalid(f"{what}s must be a list")
    seen = set()
    for item in items:
        if not isinstance(item, str) or not item:
            raise Invalid(f"each {what} must be a non-empty string")
        if item in seen:
            raise Invalid(f'duplicate {what}: "{item}"')
        seen.add(item)

def validate(data) -> tuple[str, list[str], list[str]]:
    """Return (question_type, keys, texts) or raise Invalid(message)."""
    if not isinstance(data, dict):
        raise Invalid("body must be a JSON object")

    text = data.get("input")
    if not isinstance(text, str):
        raise Invalid("input must be a string")
    n = len(text.encode("utf-8"))
    if not 1 <= n <= MAX_INPUT_BYTES:
        raise Invalid(f"input must be 1-{MAX_INPUT_BYTES} bytes, got {n}")

    question = data.get("question")
    if not isinstance(question, dict):
        raise Invalid("question must be an object")
    qtype = question.get("type")

    # --- yes_no ---
    if qtype == "yes_no":
        return qtype, ["yes", "no"], ["yes", "no"]

    # --- choice ---
    if qtype == "choice":
        options = question.get("options")
        check_unique_non_empty(options, "option")
        if not 2 <= len(options) <= 32:
            raise Invalid(f"choice needs 2-32 options, got {len(options)}")
        return qtype, options, options

    # --- score ---
    if qtype == "score":
        lo, hi = question.get("min"), question.get("max")
        if not (is_int(hi) and is_int(lo)):
            raise Invalid(f"min and max must be integers, got min {lo}, max {hi}")
        if not (-128 <= lo <= 127 and -128 <= hi <= 127):
            raise Invalid(f"min and max must be between -128 and 127, got min {lo}, max {hi}")
        if hi <= lo:
            raise Invalid(f"min must be less than max, got min {lo}, max {hi}")
        if hi - lo > 10:
            raise Invalid(f"score range must be at most 11 points, got {hi - lo + 1}")
        keys = [str(i) for i in range(lo, hi + 1)]
        labels = question.get("labels")
        if labels is None:
            texts = keys
        else:
            check_unique_non_empty(labels, "label")
            if len(labels) != len(keys):
                raise Invalid(f"labels must have {len(keys)} entries, got {len(labels)}")
            texts = labels
        return qtype, keys, texts

    raise Invalid("question.type must be choice, yes_no or score")

def predict(text: str, texts: list[str]) -> list[float]:
    n = len(texts)
    batch = tokenizer(
        [text] * n,
        texts,
        padding=True, truncation=True, max_length=128, return_tensors="pt",
    ).to(device)
    with torch.inference_mode():
        logits = model(**batch).logits.squeeze(-1)
    probs = torch.softmax(logits / TEMPERATURE, dim=0)
    return probs.tolist()

app = FastAPI()

@app.post("/decide")
async def decide(request: Request):
    content_type = request.headers.get("content-type", "")
    media_type = content_type.split(';')[0].strip().lower()
    if media_type != "application/json":
        return error(415, "content-type must be application/json")
    body = await request.body()
    try:
        data = json.loads(body, parse_constant=reject_constant)
    except ValueError:
        return error(400, "body is not valid JSON")
    try:
        qtype, keys, texts = validate(data)
    except Invalid as e:
        return error(422, str(e))
    
    start = time.perf_counter()

    probs = await run_in_threadpool(predict, data["input"], texts)
    probabilities = dict(zip(keys, probs))
    answer = max(keys, key=lambda k: probabilities[k])

    response = {
        "type": qtype,
        "probabilities": probabilities,
        "answer": answer,
        "model": "verdict-v0",
    }
    if qtype == "score":
        response["expected"] = sum(int(k) * p for k, p in probabilities.items())

    response["latency_ms"] = (time.perf_counter() - start) * 1000
    return response
