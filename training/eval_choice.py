import torch
from transformers import AutoTokenizer, AutoModelForSequenceClassification
from data import load_test_articles

device = "mps" if torch.backends.mps.is_available() else "cpu"
CHECKPOINT = "checkpoints/v0"

tokenizer = AutoTokenizer.from_pretrained(CHECKPOINT)
model = AutoModelForSequenceClassification.from_pretrained(CHECKPOINT).to(device)
model.eval()

def score_articles(model, articles, options):
    results = []
    for start in range(0, len(articles), 8):
        group = articles[start:start + 8]
        texts, opts = [], []
        for text, _ in group:
            for option in options:
                texts.append(text)
                opts.append(option)

        inputs = tokenizer(texts, opts, padding=True,
                               truncation=True, max_length=128, return_tensors="pt")
        inputs = inputs.to(device)

        with torch.no_grad():
            scores = model(**inputs).logits.squeeze(-1).view(-1, len(options))
        results.append(scores)

    return torch.cat(results).cpu()

def report(logits, articles, options):
    labels = torch.tensor([label for _, label in articles])
    preds = logits.argmax(dim=1)
    accuracy = (preds == labels).float().mean().item()
    print(f"accuracy: {accuracy:.2%}")

    matrix = [[0] * len(options) for _ in range(len(options))]
    for true, pred in zip(labels.tolist(), preds.tolist()):
        matrix[true][pred] += 1
    width = max(len(o) for o in options) + 2
    print(" " * width + "".join(f"{o[:10]:>12}" for o in options))
    for i, row in enumerate(matrix):
        print(f"{options[i]:<{width}}" + "".join(f"{n:>12}" for n in row))

if __name__ == "__main__":
    articles = load_test_articles()
    options = ["World", "Sports", "Business", "Sci/Tech"]

    logits = score_articles(model, articles, options)

    print("== original options ==")
    report(logits, articles, options)

    renamed = ["international news", "athletics and games",
               "economy and finance", "science and technology"]
    print("== renamed options ==")
    report(score_articles(model, articles, renamed), articles, renamed)