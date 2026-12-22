from data import load_val_articles
from eval_choice import model, score_articles, report

SPORTS_NAMES = [
    "Sports",                        # reference: the trained label
    "athletics and games",           # reference: the renaming that failed on test
    "athletics",
    "athletic",
    "football",
    "teams, players and matches",
    "games and tournaments",
]

def compare_sports_names(articles):
    for name in SPORTS_NAMES:
        options = ["international news", name, "economy and finance", "science and technology"]
        print(f"\n== Sports as {name!r} ==")
        report(score_articles(model, articles, options), articles, options)

if __name__ == "__main__":
    articles = load_val_articles()
    compare_sports_names(articles)