import torch
from transformers import AutoTokenizer, AutoModelForSequenceClassification
from data import load_pairs

MODEL = "nreimers/MiniLM-L6-H384-uncased"
tokenizer = AutoTokenizer.from_pretrained(MODEL)
model = AutoModelForSequenceClassification.from_pretrained(MODEL, num_labels=1)
model.eval()

train_pairs, _ = load_pairs()

for pair in train_pairs[:4]:
    text, option, label = pair
    inputs = tokenizer(text, option, truncation=True, max_length=128, return_tensors="pt")

    with torch.no_grad():
        score = model(**inputs).logits.item()

    print(len(inputs["input_ids"][0]), "tokens")
    print(option, label, score)