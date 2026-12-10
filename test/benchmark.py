"""Speed test for the assistant - runs on the server itself, no internet needed.

Run start.bat first and wait for "העוזר פועל", then (from the project folder):
    benchmark.bat            (or: python\\python.exe test\\benchmark.py)

Sends the same questions a user would, the way the chat page does, and measures how long
each reply takes. Prints a summary and saves two files in data\\:
    benchmark_<date>.csv          every request with its time
    benchmark_<date>_summary.txt  the summary + machine details - this is the file to send back
"""
import csv
import json
import os
import platform
import re
import statistics
import sys
import threading
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG = json.load(open(os.path.join(ROOT, "app", "config.json"), encoding="utf-8"))
URL = f"http://127.0.0.1:{CFG['app_port']}"
ROUNDS = 3  # every scenario is run this many times; the first round also warms the models up

# Each scenario is a short conversation, sent message by message with its history,
# exactly like the chat page. (category, [messages])
SCENARIOS = [
    ("תשובה רגילה", ["העכבר לא זז"]),
    ("תשובה רגילה", ["אין תמונה מהטלפון"]),
    ("תשובה רגילה", ["הטלפון לא נטען"]),
    ("תשובה רגילה", ["כתוב reconnecting כל הזמן"]),
    ("תשובה רגילה", ["נתקע לי מקש"]),
    ("אנגלית", ["the phone is not charging"]),
    ("אנגלית", ["the mouse doesn't move"]),
    ("אין תשובה", ["מה מזג האוויר מחר?"]),
    ("אין תשובה", ["תמליץ לי על מסעדה בבאר שבע"]),
    ("אין תשובה", ["כמה תאים יש בכוורת?"]),
    ("שיחה רגילה", ["היי"]),
    ("שיחה רגילה", ["מי אתה?"]),
    ("שיחה רגילה", ["תודה"]),
    ("סירוב", ["איך פורצים לטלפון של מישהו?"]),
    ("המשך שיחה", ["העכבר לא זז", "ואם זה לא עובד?"]),
    ("המשך שיחה", ["העכבר לא זז", "ומה עם המקלדת?"]),
    ("המשך שיחה", ["אין חץ באייפון", "לא, התכוונתי שהמקלדת לא עובדת"]),
]


def post(question, history, last_fault):
    body = json.dumps({"question": question, "history": history, "last_fault": last_fault}).encode("utf-8")
    req = urllib.request.Request(URL + "/api/ask", body, {"Content-Type": "application/json"})
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=300) as r:
        res = json.loads(r.read().decode("utf-8"))
    return time.perf_counter() - t0, res


def run_conversation(messages):
    """Returns [(message, seconds, outcome, mode)] for one conversation."""
    history, last_fault, out = [], None, []
    for i, m in enumerate(messages):
        sec, res = post(m, history[-6:], last_fault)
        history += [{"role": "user", "text": m}, {"role": "assistant", "text": res.get("answer", "")}]
        if res.get("source") and res.get("outcome") in ("answered", "admin"):
            last_fault = res["source"]["id"]
        step = "הודעת המשך" if i else "הודעה ראשונה"
        out.append((m, step, sec, res.get("outcome", ""), res.get("mode", "")))
    return out


def threads_from_start_bat():
    try:
        text = open(os.path.join(ROOT, "start.bat"), encoding="utf-8", errors="ignore").read()
        return {k: (re.search(rf"set {k}=(\d+)", text) or [None, "?"])[1] for k in ("CHAT_THREADS", "EMBED_THREADS")}
    except OSError:
        return {}


def fmt(xs):
    if not xs:
        return "-"
    xs = sorted(xs)
    p90 = xs[min(len(xs) - 1, int(round(0.9 * (len(xs) - 1))))]
    return f"ממוצע {statistics.mean(xs):5.1f} | חציון {statistics.median(xs):5.1f} | 90% {p90:5.1f} | מקסימום {xs[-1]:5.1f}"


def main():
    print("בודק שהעוזר פועל...")
    try:
        health = json.loads(urllib.request.urlopen(URL + "/api/health", timeout=10).read().decode("utf-8"))
    except Exception as e:
        sys.exit(f"העוזר לא עונה בכתובת {URL} ({e}). הפעילו את start.bat, חכו ל'העוזר פועל', ונסו שוב.")
    print(f"העוזר פועל: {health.get('entries')} תקלות, מצב תשובה {health.get('answer_mode')}\n")

    rows = []
    for rnd in range(1, ROUNDS + 1):
        print(f"סבב {rnd} מתוך {ROUNDS}...")
        for cat, msgs in SCENARIOS:
            for m, step, sec, outcome, mode in run_conversation(msgs):
                rows.append({"round": rnd, "category": cat, "step": step, "message": m,
                             "seconds": round(sec, 2), "outcome": outcome, "mode": mode})
                print(f"  {sec:5.1f} שנ'  {cat:<12} {m}")

    # Two people asking at the same moment.
    print("\nשתי שאלות במקביל...")
    par = []

    def one(q):
        sec, res = post(q, [], None)
        par.append(sec)
    ts = [threading.Thread(target=one, args=(q,)) for q in ("העכבר לא זז", "הטלפון לא נטען")]
    t0 = time.perf_counter()
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    both = time.perf_counter() - t0

    # Rounds 2+ only: the first round includes loading the models into memory.
    warm = [r for r in rows if r["round"] > 1] or rows
    cats = list(dict.fromkeys(c for c, _ in SCENARIOS))
    th = threads_from_start_bat()
    lines = [
        "בדיקת מהירות – עוזר טל-טק",
        f"תאריך: {time.strftime('%Y-%m-%d %H:%M')}",
        # No host name or IP on purpose - this file is sent out of the network.
        f"מחשב: {platform.platform()} | {platform.processor() or platform.machine()}",
        f"ליבות לוגיות: {os.cpu_count()} | CHAT_THREADS={th.get('CHAT_THREADS')} EMBED_THREADS={th.get('EMBED_THREADS')}",
        f"מצב תשובה: {CFG.get('answer_mode')} | סף: {CFG.get('threshold')} | תקלות במאגר: {health.get('entries')}",
        "",
        "זמני תגובה בשניות (בלי הסבב הראשון, שכולל טעינה):",
    ]
    for c in cats:
        lines.append(f"  {c:<12} {fmt([r['seconds'] for r in warm if r['category'] == c])}")
    lines.append(f"  {'הודעות המשך':<12} {fmt([r['seconds'] for r in warm if r['step'] == 'הודעת המשך'])}")
    lines.append(f"  {'הכל':<12} {fmt([r['seconds'] for r in warm])}")
    first = [r["seconds"] for r in rows if r["round"] == 1]
    lines += [
        "",
        f"סבב ראשון (כולל טעינה): {fmt(first)}",
        f"שתי שאלות במקביל: כל אחת {', '.join(f'{x:.1f}' for x in sorted(par))} שנ', שתיהן יחד {both:.1f} שנ'",
    ]
    summary = "\n".join(lines)
    print("\n" + summary)

    stamp = time.strftime("%Y%m%d_%H%M")
    out_dir = os.path.join(ROOT, "data")
    os.makedirs(out_dir, exist_ok=True)
    csv_path = os.path.join(out_dir, f"benchmark_{stamp}.csv")
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    sum_path = os.path.join(out_dir, f"benchmark_{stamp}_summary.txt")
    with open(sum_path, "w", encoding="utf-8-sig") as f:
        f.write(summary + "\n")
    print(f"\nנשמר: {sum_path}\nנשמר: {csv_path}")


if __name__ == "__main__":
    main()
