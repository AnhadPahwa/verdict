from datasets import load_dataset

labels = {0: "World", 1: "Sports", 2: "Business", 3: "Sci/Tech"}

def clean_text(article):
    return article.replace("\\", " ").replace("#39;", "'")

def make_pairs(text, label_id, labels):
    pairs = []
    for topic_id, name in labels.items():
        is_correct = topic_id == label_id
        pairs.append((text, name, 1 if is_correct else 0))
    return pairs

def load_pairs():
    ds = load_dataset("fancyzhx/ag_news")
    assert ds["train"].features["label"].names == ['World', 'Sports', 'Business', 'Sci/Tech']

    sample = ds["train"].shuffle(seed=42).select(range(10_000))
    train_articles = sample.select(range(9_000))
    val_articles = sample.select(range(9_000, 10_000))

    train_pairs = []
    for row in train_articles:
        text = clean_text(row["text"])
        train_pairs.extend(make_pairs(text, row["label"], labels))

    val_pairs = []
    for row in val_articles:
        text = clean_text(row["text"])
        val_pairs.extend(make_pairs(text, row["label"], labels))
    return (train_pairs, val_pairs)

def load_test_articles():
    ds = load_dataset("fancyzhx/ag_news")
    assert ds["test"].features["label"].names == ['World', 'Sports', 'Business', 'Sci/Tech']
    test_articles = ds["test"]
    assert len(test_articles) == 7600

    articles = []
    for row in test_articles:
        articles.append((clean_text(row["text"]), row["label"]))
    return articles

def load_val_articles():
    ds = load_dataset("fancyzhx/ag_news")
    assert ds["train"].features["label"].names == ['World', 'Sports', 'Business', 'Sci/Tech']
    val_articles = ds["train"].shuffle(seed=42).select(range(9_000, 10_000))
    assert len(val_articles) == 1000
    
    articles = []
    for row in val_articles:
        articles.append((clean_text(row["text"]), row["label"]))
    return articles


if __name__ == "__main__":
    train_pairs, val_pairs = load_pairs()
    print(len(train_pairs), len(val_pairs))
    print(sum(label for _, _, label in train_pairs) / len(train_pairs))
    print(train_pairs[:4])
    