import os
import json
import torch
import torch.nn.functional as F
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from data import load_val_articles, load_test_articles
from eval_choice import model, score_articles

OPTIONS = {
    "original": ["World", "Sports", "Business", "Sci/Tech"],
    "renamed":  ["international news", "athletics and games",
               "economy and finance", "science and technology"],
}
CHECKPOINT_NAME = "v0"

BLUE, ORANGE = "#257de0", "#f47230"
TEXT, MUTED, GRID = "#1f1f1f", "#6b6b6b", "#e7e7e7"
MIN_COUNT = 10

def get_logits(split, articles, tag):
    path = f"results/{split}_logits_{tag}_{CHECKPOINT_NAME}.pt"
    if os.path.exists(path):
        return torch.load(path)
    logits = score_articles(model, articles, OPTIONS[tag])
    torch.save(logits, path)
    return logits

def labels_of(articles):
    return torch.tensor([label for _, label in articles])

def bin_stats(logits, true_labels, T=1.0, n_bins=10):
    probs = F.softmax(logits / T, dim=1)
    conf, pred = probs.max(dim=1)
    correct = (pred == true_labels).float()
    N = len(true_labels)

    ranges, confs, accs, counts, ece = [], [], [], [], 0.0
    for b in range(n_bins):
        low, high = b / n_bins, (b + 1) / n_bins
        mask = (conf > low) & (conf <= high)
        count = mask.sum().item()
        if count == 0:
            continue
        acc = correct[mask].mean().item()
        avg_conf = conf[mask].mean().item()
        ece += (count / N) * abs(acc - avg_conf)
        ranges.append((low, high))
        confs.append(avg_conf)
        accs.append(acc)
        counts.append(count)
    return ranges, confs, accs, counts, ece

def calibration_report(logits, true_labels, T=1.0, n_bins=10):
    ranges, confs, accs, counts, ece = bin_stats(logits, true_labels, T, n_bins)
    print(f"{'bin':<9} {'count':>6} {'conf':>7} {'acc':>7}")
    for (low, high), n, c, a in zip(ranges, counts, confs, accs):
        print(f"{low:.1f}-{high:.1f}  {n:>6} {c:>7.3f} {a:>7.3f}")
    print(f"ECE: {ece:.4f}")
    return ece

def fit_temperature(logits, true_labels):
    best_T, best_loss = 1.0, float("inf")
    for T in torch.linspace(0.5, 10, 96).tolist():
        loss = F.cross_entropy(logits / T, true_labels).item()
        if loss < best_loss:
            best_T, best_loss = T, loss
    return best_T

def plot_reliability(curves, path):
    """curves: list of (label, confs, accs, counts, ece, colour)."""
    fig, ax = plt.subplots(figsize=(6, 6), dpi=150)
    ax.plot([0, 1], [0, 1], linestyle="--", linewidth=1, color=MUTED, zorder=1,
            label="perfect calibration")

    for label, confs, accs, counts, ece, colour in curves:
        keep = [i for i, n in enumerate(counts) if n >= MIN_COUNT]
        ax.plot([confs[i] for i in keep], [accs[i] for i in keep],
                color=colour, linewidth=2, marker="o", markersize=7,
                markeredgecolor="white", markeredgewidth=1.5, zorder=3,
                label=f"{label}  (ECE {ece:.3f})")

    ax.set_xlim(0.2, 1.0)
    ax.set_ylim(0.2, 1.0)
    ax.set_xlabel("Average confidence in bin", color=TEXT)
    ax.set_ylabel("Accuracy in bin", color=TEXT)
    ax.set_title("Reliability diagram, AG News test set (v0)", color=TEXT, loc="left")
    ax.grid(color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(MUTED)
    ax.tick_params(colors=MUTED)
    ax.legend(frameon=False, loc="upper left", labelcolor=TEXT)
    ax.text(0.99, 0.21, "Below the dashed line = overconfident. Bins with < 10 predictions omitted.",
            color=MUTED, fontsize=8, ha="right", va="bottom")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)

if __name__ == "__main__":
    val_articles = load_val_articles()
    test_articles = load_test_articles()

    val_logits = get_logits("val", val_articles, "original")
    test_logits = get_logits("test", test_articles, "original")
    val_labels = labels_of(val_articles)
    test_labels = labels_of(test_articles)

    print(val_logits.shape, test_logits.shape)

    accuracy = (test_logits.argmax(dim=1) == test_labels).float().mean().item()
    print(f"test accuracy at T=1: {accuracy:.2%}")

    print("\n== test, T = 1 (uncalibrated) ==")
    ece_before = calibration_report(test_logits, test_labels, T=1.0)

    T = fit_temperature(val_logits, val_labels)
    print(f"\nfitted temperature (on validation): {T:.2f}")

    print("\n== test, fitted T ==")
    ece_after = calibration_report(test_logits, test_labels, T=T)

    print(f"\nECE: {ece_before:.4f} -> {ece_after:.4f}")

    _, c1, a1, n1, e1 = bin_stats(test_logits, test_labels, 1.0)
    _, c2, a2, n2, e2 = bin_stats(test_logits, test_labels, T)
    plot_reliability(
        [("T = 1 (uncalibrated)", c1, a1, n1, e1, ORANGE),
         (f"T = {T:.2f} (fitted)", c2, a2, n2, e2, BLUE)],
        "results/reliability_v0.png",
    )

    with open(f"checkpoints/{CHECKPOINT_NAME}/calibration.json", "w") as f:
        json.dump({"temperature": round(T, 2)}, f)

    # --- renamed labels: does calibration transfer? ---
    val_r  = get_logits("val", val_articles, "renamed")
    test_r = get_logits("test", test_articles, "renamed")

    accuracy_r = (test_r.argmax(dim=1) == test_labels).float().mean().item()
    print(f"renamed test accuracy at T=1: {accuracy_r:.2%}")

    print("\n== renamed, T = 1 ==")
    ece_r1 = calibration_report(test_r, test_labels, 1)

    print(f"\n== renamed, T = {T:.2f} (fitted on original labels) ==")
    ece_rT = calibration_report(test_r, test_labels, T)

    T_r = fit_temperature(val_r, val_labels)
    print(f"\nrenamed T (fitted on renamed validation): {T_r:.2f}")
    print(f"\n== renamed, T = {T_r:.2f} ==")
    ece_rTr = calibration_report(test_r, test_labels, T_r)

    print(f"\nrenamed ECE: {ece_r1:.4f} -> {ece_rT:.4f} (original T) -> {ece_rTr:.4f} (refit T)")