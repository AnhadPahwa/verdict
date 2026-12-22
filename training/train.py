import torch
from torch.utils.data import DataLoader
from torch import nn
import time

from transformers import AutoTokenizer, AutoModelForSequenceClassification
from data import load_pairs

device = "mps" if torch.backends.mps.is_available() else "cpu"

MODEL = "nreimers/MiniLM-L6-H384-uncased"
tokenizer = AutoTokenizer.from_pretrained(MODEL)

EPOCHS = 1


def collate(batch):
    texts, options, labels = zip(*batch)      # three tuples of 32 items each
    inputs = tokenizer(list(texts), list(options), padding=True,
                       truncation=True, max_length=128, return_tensors="pt")
    return inputs, torch.tensor(labels, dtype=torch.float)


def overfit_one_batch(model, train_loader, loss_fn, optimizer):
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


def train_one_epoch(model, train_loader, loss_fn, optimizer):
    model.train()
    total_loss = 0.0
    for i, (inputs, labels) in enumerate(train_loader, start=1):
        inputs = inputs.to(device)
        labels = labels.to(device)

        logits = model(**inputs).logits.squeeze(-1)
        loss = loss_fn(logits, labels)

        optimizer.zero_grad()
        loss.backward()
        optimizer.step()

        total_loss += loss.item()
        if i % 100 == 0 or i == len(train_loader):
            print(f"  batch {i}/{len(train_loader)}: avg loss {total_loss / i:.4f}")

    return total_loss / len(train_loader)


def evaluate(model, loader, loss_fn):
    model.eval()
    total_loss = 0.0

    with torch.no_grad():
        for inputs, labels in loader:
            inputs = inputs.to(device)
            labels = labels.to(device)

            logits = model(**inputs).logits.squeeze(-1)
            loss = loss_fn(logits, labels)

            total_loss += loss.item()

    model.train()
    return total_loss / len(loader)


def main():
    model = AutoModelForSequenceClassification.from_pretrained(MODEL, num_labels=1).to(device)
    train_pairs, val_pairs = load_pairs()
    train_loader = DataLoader(train_pairs, batch_size=32, shuffle=True, collate_fn=collate)
    val_loader = DataLoader(val_pairs, batch_size=32, shuffle=False, collate_fn=collate)

    loss_fn = nn.BCEWithLogitsLoss()
    optimizer = torch.optim.AdamW(model.parameters(), lr=3e-5)

    baseline = evaluate(model, val_loader, loss_fn)
    print(f"before training: validation loss {baseline:.4f}")

    for epoch in range(EPOCHS):
        start = time.perf_counter()
        training_loss = train_one_epoch(model, train_loader, loss_fn, optimizer)
        elapsed = time.perf_counter() - start
        validation_loss = evaluate(model, val_loader, loss_fn)
        print(f"EPOCH: {epoch + 1}")
        print(f"training loss: {training_loss:.4f}, validation loss: {validation_loss:.4f}, time elapsed: {elapsed:.1f}")

    model.save_pretrained("checkpoints/v0")
    tokenizer.save_pretrained("checkpoints/v0")


if __name__ == "__main__":
    main()