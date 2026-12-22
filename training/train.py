import torch
from torch.utils.data import DataLoader
from torch import nn

from transformers import AutoTokenizer, AutoModelForSequenceClassification
from data import load_pairs

device = "mps" if torch.backends.mps.is_available() else "cpu"

MODEL = "nreimers/MiniLM-L6-H384-uncased"
tokenizer = AutoTokenizer.from_pretrained(MODEL)

def collate(batch):
    texts, options, labels = zip(*batch)      # three tuples of 32 items each
    inputs = tokenizer(list(texts), list(options), padding=True,
                       truncation=True, max_length=128, return_tensors="pt")
    return inputs, torch.tensor(labels, dtype=torch.float)

def main():
    model = AutoModelForSequenceClassification.from_pretrained(MODEL, num_labels=1).to(device)
    train_pairs, val_pairs = load_pairs()
    train_loader = DataLoader(train_pairs, batch_size=32, shuffle=True, collate_fn=collate)

    loss_fn = nn.BCEWithLogitsLoss()
    optimizer = torch.optim.AdamW(model.parameters(), lr=3e-5)

    model.train()
    inputs, labels = next(iter(train_loader))
    inputs = inputs.to(device)
    labels = labels.to(device)

    for step in range(50):
        logits = model(**inputs).logits.squeeze(-1)
        loss = loss_fn(logits, labels)

        optimizer.zero_grad()
        loss.backward()
        optimizer.step()

        if step % 10 == 0 or step == 49:
            print(step, loss.item())

if __name__ == "__main__":
    main()