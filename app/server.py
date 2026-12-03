"""TalTech assistant: a small offline web service.

GET  /             the test chat page (web/index.html)
GET  /api/health   status of the service and the index
POST /api/ask      {"question": "..."} -> answer, source, score

The Linux client can call /api/ask directly; the page is for testing.
"""
import csv
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# The portable Windows Python (embeddable) does not add the script's folder to the path.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kb  # noqa: E402

CFG = kb.load_config()
STATE = {"index": None}
LOCK = threading.Lock()

SYSTEM_PROMPT = (
    "אתה עוזר טכני של מערכת טל-טק.\n"
    "כללים:\n"
    "- ענה רק עם השלבים שמופיעים בתיעוד שלמטה, באותו סדר. אל תוסיף שלבים, רכיבים או הסברים משלך.\n"
    "- אל תציע פעולות שלא כתובות בתיעוד, ובמיוחד לא איפוס או מחיקה.\n"
    "- תשובה קצרה, בשפה שבה נשאלה השאלה.\n\n"
    "תיעוד:\n"
)


def log_question(question, best, score, outcome):
    new = not os.path.exists(CFG["log_path"])
    with LOCK, open(CFG["log_path"], "a", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["זמן", "שאלה", "תקלה קרובה", "ציון", "תוצאה"])
        w.writerow([time.strftime("%Y-%m-%d %H:%M:%S"), question, best, f"{score:.3f}", outcome])


def answer(question):
    index = STATE["index"]
    qvec = kb.embed(CFG, [question])[0]
    top = kb.rank(index, qvec, k=3)
    best_score, best = top[0]
    t = CFG["threshold"]

    if best_score < t:
        suggestions = [{"id": e["id"], "symptom": e["symptom"], "score": round(s, 3)}
                       for s, e in top if s >= t - CFG["suggest_margin"]]
        log_question(question, best["id"], best_score, "אין תשובה")
        return {"answer": CFG["no_answer_message"], "outcome": "no_answer",
                "score": round(best_score, 3), "suggestions": suggestions, "source": None}

    source = {"id": best["id"], "symptom": best["symptom"], "source": best["source"]}

    if best["who"] != kb.USER_ROLE:
        log_question(question, best["id"], best_score, "הפניה למנהל")
        return {"answer": f"{best['symptom']}: {CFG['admin_message']} (מזהה {best['id']})",
                "outcome": "admin", "score": round(best_score, 3), "source": source}

    source["steps"] = best["steps"]
    doc = f"תקלה: {best['symptom']}\nפתרון:\n{best['steps']}"
    mode = CFG["answer_mode"]
    text = best["steps"]
    if mode == "llm":
        try:
            text = kb.chat(CFG, SYSTEM_PROMPT + doc, question)
        except Exception as e:  # model server down: still give the documented steps
            mode = f"direct (המודל לא זמין: {type(e).__name__})"
    log_question(question, best["id"], best_score, "נענתה")
    return {"answer": text, "outcome": "answered", "mode": mode,
            "score": round(best_score, 3), "source": source}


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
            self._send(200, answer(q))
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
    print(("נבנה אינדקס חדש" if rebuilt else "האינדקס עדכני") + f": {len(STATE['index']['entries'])} תקלות")
    srv = ThreadingHTTPServer((CFG["app_host"], CFG["app_port"]), Handler)
    print(f"העוזר פועל: http://127.0.0.1:{CFG['app_port']}  (לעצירה: Ctrl+C)")
    srv.serve_forever()


if __name__ == "__main__":
    main()
