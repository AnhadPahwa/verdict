import torch
import torch.nn.functional as F
from transformers import AutoTokenizer, AutoModelForSequenceClassification


device = "mps" if torch.backends.mps.is_available() else "cpu"
CHECKPOINT = "checkpoints/v0"

tokenizer = AutoTokenizer.from_pretrained(CHECKPOINT)
model = AutoModelForSequenceClassification.from_pretrained(CHECKPOINT).to(device)
model.eval()

with torch.no_grad():
    emb = model.bert.embeddings.word_embeddings.weight          # (vocab size, 384)
    idx = tokenizer.convert_tokens_to_ids("sports")
    sims = F.cosine_similarity(emb[idx].unsqueeze(0), emb)      # one similarity per token

    values, indices = sims.topk(30)
    for score, token in zip(values.tolist(), tokenizer.convert_ids_to_tokens(indices.tolist())):
        if not token.startswith("##"):
            print(f"{token:<15} {score:.3f}")