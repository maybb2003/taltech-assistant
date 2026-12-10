"""Runs the test questions from the 'שאלות בדיקה' sheet and shows how each threshold performs.

For every threshold it counts:
  correct  - a question with an expected fault found that fault, above the threshold
  wrong    - found a different fault above the threshold (the worst case: a confident wrong answer)
  missed   - had an expected fault, but stayed below the threshold ("I don't know")
  blocked  - a question with no answer ('אין') stayed below the threshold (good)
  leaked   - a question with no answer passed the threshold (would get an unrelated answer)
Writes data/evaluation.csv with one row per question.
"""
import csv
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kb  # noqa: E402


def main():
    cfg = kb.load_config()
    kb.wait_for(cfg["embed_url"], "embed")
    index, _ = kb.load_or_build_index(cfg)
    tests = kb.load_tests(cfg["kb_path"])
    if not tests:
        print("אין שאלות בגיליון 'שאלות בדיקה'.")
        return
    # Same normalization as the live assistant: synonyms, then spelling.
    vocab = kb.vocabulary(index["entries"])
    syn = cfg.get("synonyms", {})
    qvecs = kb.embed(cfg, [kb.fix_spelling(kb.apply_synonyms(t["question"], syn), vocab) for t in tests])
    rows = []
    for t, qv in zip(tests, qvecs):
        top = kb.prefer_self_help(kb.rank(index, qv, k=3, combined_weight=cfg.get("combined_weight", 0)))
        (s1, e1), (s2, e2) = top[0], top[1] if len(top) > 1 else (0.0, {"id": ""})
        rows.append({"id": t["id"], "question": t["question"], "expected": t["expected"],
                     "found": e1["id"], "score": s1, "second": e2["id"], "second_score": s2})

    print(f"{'סף':>5} {'נכון':>6} {'שגוי':>6} {'פוספס':>6} {'נחסם':>6} {'דלף':>6}")
    best = None
    for i in range(30, 81, 5):
        th = i / 100
        c = dict(correct=0, wrong=0, missed=0, blocked=0, leaked=0)
        for r in rows:
            above = r["score"] >= th
            if r["expected"] == "אין":
                c["leaked" if above else "blocked"] += 1
            elif not above:
                c["missed"] += 1
            else:
                c["correct" if r["found"] == r["expected"] else "wrong"] += 1
        # prefer no confident mistakes, then the most correct answers
        key = (-(c["wrong"] + c["leaked"]), c["correct"])
        if best is None or key > best[0]:
            best = (key, th)
        print(f"{th:>5.2f} {c['correct']:>6} {c['wrong']:>6} {c['missed']:>6} {c['blocked']:>6} {c['leaked']:>6}")
    print(f"\nסף מומלץ לפי הבדיקה: {best[1]:.2f} (הכי הרבה תשובות נכונות, עם הכי מעט תשובות שגויות או דולפות)")
    print(f"הסף שמוגדר עכשיו ב-config.json: {cfg['threshold']}")

    out = os.path.join(kb.ROOT, "data", "evaluation.csv")
    with open(out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["מזהה", "שאלה", "צפוי", "נמצא", "ציון", "שני", "ציון שני"])
        for r in rows:
            w.writerow([r["id"], r["question"], r["expected"], r["found"], f"{r['score']:.3f}",
                        r["second"], f"{r['second_score']:.3f}"])
    print("פירוט לכל שאלה נשמר ב:", out)


if __name__ == "__main__":
    main()
