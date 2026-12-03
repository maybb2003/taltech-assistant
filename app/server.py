"""TalTech assistant: a small offline web service.

GET  /             the test chat page (web/index.html)
GET  /api/health   status of the service and the index
POST /api/ask      {"question": "..."} -> answer, source, score

The Linux client can call /api/ask directly; the page is for testing.
"""
import csv
import json
import os
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# The portable Windows Python (embeddable) does not add the script's folder to the path.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kb  # noqa: E402

CFG = kb.load_config()
STATE = {"index": None, "vocab": set()}

# Greetings, thanks and "who are you" are answered without searching the documentation.
SMALL_TALK = [
    ("help", r"מי אתה|מה אתה (?:יודע|יכול)(?: לעשות)?|מה אתה|מה את|"
             r"איך (?:משתמשים|זה עובד|להשתמש)(?: בך| בזה| בעוזר)?|עזרה|הסבר|"
             r"who are you|what are you|what can you do|how does (?:this|it) work|help"),
    ("thanks", r"תודה(?: רבה)?|תנקס|thanks|thank you|thx"),
    ("bye", r"ביי|להתראות|יום טוב|bye|goodbye"),
    ("hello", r"היי+|הי|שלום|אהלן|הלו|בוקר טוב|צהריים טובים|ערב טוב|מה קורה|מה נשמע|מה המצב|מה שלומך|"
              r"hi|hello|hey|good morning"),
]
_PUNCT = r"[\s,.!?؟:;\-–—'\"]*"


def small_talk(question):
    """Returns (kind, rest): kind is set when the message starts with small talk;
    rest is whatever comes after it (a real question, or empty)."""
    q = question.strip()
    for kind, pattern in SMALL_TALK:
        m = re.match(rf"^{_PUNCT}(?:{pattern})(?![\w\u0590-\u05FF\-]){_PUNCT}", q, flags=re.I)
        if m:
            rest = q[m.end():].strip()
            # "שלום, אין תמונה" -> greeting + a real question; "מה קורה?" -> only a greeting
            if kind == "hello":
                rest = re.sub(rf"^(?:{SMALL_TALK[3][1]}){_PUNCT}", "", rest, flags=re.I).strip()
            return kind, rest
    return None, q
LOCK = threading.Lock()

SYSTEM_PROMPT = (
    "אתה עוזר טכני של מערכת טל-טק.\n"
    "כללים:\n"
    "- ענה רק עם השלבים שמופיעים בתיעוד שלמטה, באותו סדר. אל תוסיף שלבים, רכיבים או הסברים משלך.\n"
    "- אל תציע פעולות שלא כתובות בתיעוד, ובמיוחד לא איפוס או מחיקה.\n"
    "- תשובה קצרה, בשפה שבה נשאלה השאלה.\n\n"
    "תיעוד:\n"
)

REWRITE_PROMPT = (
    "תפקידך רק לנסח מחדש, לא לענות.\n"
    "לפניך שיחה בין משתמש לעוזר תמיכה, והודעה חדשה של המשתמש.\n"
    "כתוב את ההודעה החדשה כשאלה אחת שלמה, שמובנת גם בלי השיחה.\n"
    "- אם המשתמש מאשר הצעה של העוזר (למשל 'כן'), כתוב את ההצעה עצמה.\n"
    "- אם המשתמש מתקן (למשל 'לא, התכוונתי ל...'), כתוב את מה שהוא התכוון אליו.\n"
    "- אם ההודעה כבר מובנת לבד, החזר אותה כמו שהיא.\n"
    "- אל תוסיף פרטים שלא נאמרו. החזר רק את השאלה, בשורה אחת, בלי הסברים."
)


def standalone_question(question, history):
    """Turn a follow-up ('yes', 'no, I meant...') into a question that stands on its own.
    Only the search query changes; the threshold still decides whether to answer."""
    if not history or not CFG.get("rewrite", True) or CFG["answer_mode"] != "llm":
        return question
    turns = history[-2 * CFG.get("history_turns", 3):]
    convo = "\n".join(("משתמש: " if t.get("role") == "user" else "עוזר: ") + str(t.get("text", ""))[:500]
                       for t in turns)
    try:
        out = kb.chat(CFG, REWRITE_PROMPT, f"שיחה:\n{convo}\n\nהודעה חדשה: {question}\n\nשאלה מלאה:",
                      max_tokens=80)
    except Exception:
        return question  # model down: search with the original text
    out = out.splitlines()[0].strip() if out.strip() else ""
    out = out.removeprefix("שאלה מלאה:").strip().strip('"\'״׳').strip()
    return out if 0 < len(out) <= 300 else question


def log_question(question, best, score, outcome, searched=""):
    path = CFG["log_path"]
    with LOCK:
        if os.path.exists(path):  # a log from the older 5-column format is kept aside
            with open(path, encoding="utf-8-sig") as f:
                header = next(csv.reader(f), [])
            if "חיפוש בפועל" not in header:
                os.replace(path, path.replace(".csv", ".old.csv"))
    new = not os.path.exists(path)
    with LOCK, open(path, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["זמן", "שאלה", "חיפוש בפועל", "תקלה קרובה", "ציון", "תוצאה"])
        w.writerow([time.strftime("%Y-%m-%d %H:%M:%S"), question, searched or question, best,
                    f"{score:.3f}", outcome])


def answer(question, history=None):
    index = STATE["index"]
    kind, rest = small_talk(question)
    if kind and len(rest.split()) < 2:  # only small talk (maybe one stray word)
        log_question(question, "", 0.0, "שיחה")
        return {"answer": CFG["small_talk"][kind], "outcome": "chat", "score": None, "source": None}
    if kind:
        question = rest  # "שלום, אין תמונה" -> answer the actual question
    searched = standalone_question(question, history or [])
    searched = kb.fix_spelling(searched, STATE["vocab"])
    extra = {"searched": searched} if searched != question else {}
    qvec = kb.embed(CFG, [searched])[0]
    top = kb.rank(index, qvec, k=3)
    best_score, best = top[0]
    t = CFG["threshold"]

    if best_score < t:
        suggestions = [{"id": e["id"], "symptom": e["symptom"], "score": round(s, 3)}
                       for s, e in top if s >= t - CFG["suggest_margin"]]
        log_question(question, best["id"], best_score, "אין תשובה", searched)
        return {"answer": CFG["no_answer_message"], "outcome": "no_answer",
                "score": round(best_score, 3), "suggestions": suggestions, "source": None, **extra}

    source = {"id": best["id"], "symptom": best["symptom"], "source": best["source"]}

    if best["who"] != kb.USER_ROLE:
        log_question(question, best["id"], best_score, "הפניה למנהל", searched)
        return {"answer": f"{best['symptom']}: {CFG['admin_message']} (מזהה {best['id']})",
                "outcome": "admin", "score": round(best_score, 3), "source": source, **extra}

    source["steps"] = best["steps"]
    doc = f"תקלה: {best['symptom']}\nפתרון:\n{best['steps']}"
    mode = CFG["answer_mode"]
    text = best["steps"]
    if mode == "llm":
        try:
            text = kb.chat(CFG, SYSTEM_PROMPT + doc, searched)
        except Exception as e:  # model server down: still give the documented steps
            mode = f"direct (המודל לא זמין: {type(e).__name__})"
    log_question(question, best["id"], best_score, "נענתה", searched)
    return {"answer": text, "outcome": "answered", "mode": mode,
            "score": round(best_score, 3), "source": source, **extra}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            with open(os.path.join(kb.APP_DIR, "web", "index.html"), "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        if self.path == "/logo.png":
            # Optional unit emblem - kept out of git (see .gitignore).
            logo = os.path.join(kb.APP_DIR, "web", "logo.png")
            if os.path.exists(logo):
                with open(logo, "rb") as f:
                    return self._send(200, f.read(), "image/png")
            return self._send(404, {"error": "no logo"})
        if self.path == "/api/health":
            idx = STATE["index"]
            return self._send(200, {"ok": True, "entries": len(idx["entries"]), "built": idx["built"],
                                    "threshold": CFG["threshold"], "answer_mode": CFG["answer_mode"]})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/api/ask":
            return self._send(404, {"error": "not found"})
        try:
            n = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            q = str(body.get("question", "")).strip()[:1000]
            if not q:
                return self._send(400, {"error": "שאלה ריקה"})
            history = body.get("history") or []
            if not isinstance(history, list):
                history = []
            self._send(200, answer(q, history[-20:]))
        except Exception as e:
            self._send(500, {"error": f"{type(e).__name__}: {e}"})

    def log_message(self, fmt, *args):
        pass


def main():
    print("ממתין לשרת החיפוש...")
    kb.wait_for(CFG["embed_url"], "embed")
    if CFG["answer_mode"] == "llm":
        print("ממתין לשרת המודל...")
        try:
            kb.wait_for(CFG["chat_url"], "chat")
        except RuntimeError as e:
            print(f"אזהרה: {e}\nהעוזר יעלה בכל זאת, ויציג את שלבי התיעוד ישירות עד שהמודל יעלה.")
    STATE["index"], rebuilt = kb.load_or_build_index(CFG)
    STATE["vocab"] = kb.vocabulary(STATE["index"]["entries"])
    print(("נבנה אינדקס חדש" if rebuilt else "האינדקס עדכני") + f": {len(STATE['index']['entries'])} תקלות")
    srv = ThreadingHTTPServer((CFG["app_host"], CFG["app_port"]), Handler)
    print(f"העוזר פועל: http://127.0.0.1:{CFG['app_port']}  (לעצירה: Ctrl+C)")
    srv.serve_forever()


if __name__ == "__main__":
    main()
