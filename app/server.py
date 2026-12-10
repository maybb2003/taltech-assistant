"""TalTech assistant: a small offline web service.

GET  /             the test chat page (web/index.html)
GET  /api/health   status of the service and the index
POST /api/ask      {"question": "...", "page": {...}} -> answer, source, score
POST /api/diagnose {"page": {...}} -> the fault the page's errors point to, if any
GET  /help.js      the help button for the PiKVM page (same file as web/taltech-help.js)

The Linux client can call /api/ask directly; the page is for testing.
"""
import csv
import difflib
import json
import os
import random
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# The portable Windows Python (embeddable) does not add the script's folder to the path.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kb  # noqa: E402

CFG = kb.load_config()
STATE = {"index": None, "vocab": set(), "patterns": None}

# Greetings, thanks and "who are you" are answered without searching.
# Order = priority when a message has more than one ("היי, מי אתה?" -> help).
SMALL_TALK = [
    ("why_no_actions", r"למה (?:אתה )?(?:לא|אי אפשר)(?: יכול| מסוגל)?(?: פשוט)? (?:לבצע|לעשות|לתקן|לפתור)[^?]*|"
                       r"(?:תעשה|תבצע|תתקן) (?:את זה )?(?:בשבילי|לבד|במקומי)|"
                       r"why (?:can't|don't|cannot) you (?:do|fix|perform)[^?]*|can you (?:do|fix) it for me"),
    ("lang_en", r"(?:in )?english(?: please| pls)?|(?:can you |please )?(?:answer|reply|speak|write) (?:in )?english|באנגלית(?: בבקשה)?|אנגלית"),
    ("lang_he", r"(?:in )?hebrew(?: please)?|בעברית(?: בבקשה)?|עברית(?: בבקשה)?|תענה בעברית"),
    ("help", r"מי אתה|מה אתה (?:יודע|יכול)(?: לעשות)?|מה אתה|מה את|"
             r"איך (?:משתמשים|זה עובד|להשתמש)(?: בך| בזה| בעוזר)?|עזרה|הסבר|"
             r"who are you|what are you|what can you do|how does (?:this|it) work|help"),
    ("how_are_you", r"מה איתך|מה שלומך|מה נשמע|מה קורה|מה המצב|מה העניינים|מה הולך|איך אתה|"
                    r"how are you|how's it going|what's up|sup"),
    ("thanks", r"תודה(?: רבה)?|תנקס|thanks|thank you|thx"),
    ("bye", r"ביי|להתראות|יום טוב|bye|goodbye"),
    ("hello", r"היי+|הי|שלום|אהלן|הלו|בוקר טוב|צהריים טובים|ערב טוב|hi|hello|hey|good morning"),
]
_PUNCT = r"[\s,.!?؟:;\-–—'\"]*"
_PRIORITY = [k for k, _ in SMALL_TALK]


def small_talk(question):
    """Peels small talk off the start of a message ("היי מה קורה, העכבר לא זז").
    Returns (kind, rest): kind is the most important small talk found, or None;
    rest is what is left (a real question, or empty)."""
    q, found = question.strip(), []
    while True:
        for kind, pattern in SMALL_TALK:
            m = re.match(rf"^{_PUNCT}(?:{pattern})(?![\w\u0590-\u05FF\-]){_PUNCT}", q, flags=re.I)
            if m and m.end() > 0:
                found.append(kind)
                q = q[m.end():].strip()
                break
        else:
            break
    if not found and len(question.replace(" ", "")) <= 8 and " " in question.strip():
        kind, rest = small_talk(question.replace(" ", ""))  # "ה יי" -> "היי"
        return (kind, rest) if kind else (None, question.strip())
    kind = min(found, key=_PRIORITY.index) if found else None
    return kind, q


SMALL_TALK_PHRASES = {
    "how_are_you": ["מה איתך", "מה שלומך", "מה נשמע", "מה קורה", "מה המצב", "מה העניינים", "how are you"],
    "hello": ["היי", "שלום", "אהלן", "הלו", "hello", "hey"],
    "thanks": ["תודה", "תודה רבה", "thanks", "thank you"],
    "help": ["מי אתה", "מה אתה", "עזרה", "who are you"],
    "bye": ["ביי", "להתראות", "bye"],
}


def small_talk_fuzzy(question):
    """Short messages with a typo ("מה איתרך", "תודהה") still count as small talk."""
    q = re.sub(r"[?!.,…]+", " ", question).strip().lower()
    if not q or len(q.split()) > 3:
        return None
    best_kind, best_ratio = None, 0.0
    for kind, phrases in SMALL_TALK_PHRASES.items():
        for ph in phrases:
            r = difflib.SequenceMatcher(None, q, ph).ratio()
            if r > best_ratio:
                best_kind, best_ratio = kind, r
    return best_kind if best_ratio >= 0.82 else None


def small_talk_reply(kind, lang):
    if kind == "lang_en":
        return CFG["english"]["switched"]
    if kind == "lang_he":
        return CFG["hebrew_switched"]
    table = CFG["english"]["small_talk"] if lang == "en" else CFG["small_talk"]
    text = table[kind]
    return random.choice(text) if isinstance(text, list) else text


def detect_lang(text, preferred=None):
    """Hebrew as soon as the message has any Hebrew in it ("כתוב reconnecting כל הזמן");
    English for messages written entirely in English; a request ("english please") covers short replies."""
    # A clearly written message wins over an earlier request: after "בעברית", a full English
    # question still gets an English answer. Short or unclear messages ("ok", "?") keep it.
    if re.search(r"[\u0590-\u05FF]", text):
        return "he"
    if len(re.findall(r"[A-Za-z]{2,}", text)) >= 2:
        return "en"
    if preferred in ("he", "en"):
        return preferred
    return "en" if re.search(r"[A-Za-z]", text) else "he"


def msg(key, lang):
    return CFG["english"][key] if lang == "en" else CFG[key]


LOCK = threading.Lock()

INTRO_PROMPT = (
    "משימה: לכתוב משפט פתיחה אחד, חם וטבעי, לתשובה של עוזר תמיכה. המשפט רק משקף את מה שהמשתמש תיאר, "
    "במילים שלו, ומסתיים בנקודתיים. בלי עצות, בלי סיבות, בלי שלבים, בלי לפנות אל 'המשתמש' בגוף שלישי.\n"
    "דוגמאות:\n"
    "משתמש: העכבר לא זז\nפתיחה: אני מבין שהעכבר לא זז לך, הנה מה שאפשר לעשות:\n"
    "משתמש: הטלפון לא נטען בכלל מהבוקר\nפתיחה: מבאס שהטלפון לא נטען מהבוקר, בוא ננסה לפתור את זה:\n"
    "משתמש: אין חץ באייפון\nפתיחה: אני מבין שאתה לא רואה את הסמן באייפון, הנה מה שאפשר לנסות:\n"
    "משתמש: כתוב reconnecting כל הזמן\nפתיחה: נשמע מתסכל שהחיבור מתנתק כל הזמן, בוא ננסה לפתור את זה:"
)
INTRO_PROMPT_EN = (
    "Task: write one warm, natural opening sentence for a support assistant's reply. It only reflects what the "
    "user described, in their words, and ends with a colon. No advice, no causes, no steps, never 'the user'.\n"
    "Examples:\n"
    "User: the mouse doesn't move\nOpening: I understand your mouse isn't moving, here's what you can do:\n"
    "User: my phone hasn't charged since this morning\nOpening: That's annoying, your phone hasn't charged since this morning - let's fix it:\n"
    "User: it keeps saying reconnecting\nOpening: Sounds frustrating that the connection keeps dropping, let's try to fix it:"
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


FOLLOWUP_START = re.compile(
    r"^(?:כן|לא|נכון|בדיוק|אוקיי|אוקי|ומה|ואם|וגם|ועכשיו|ואז|זה|זאת|הוא|היא|אותו|אותה|השני|השנייה|הראשון|הראשונה|"
    r"yes|no|yeah|yep|nope|and|what about|it|that|this|the other|the first|the second)(?![\w\u0590-\u05FF])",
    re.I)


STRONG_FOLLOWUP = re.compile(r"^\s*(?:ו?מה (?:עם|לגבי)|ו?מה בקשר ל|ו?גם ה|and what about|what about|how about)", re.I)


def looks_like_followup(question):
    """Only messages that lean on the conversation get rewritten: very short ones,
    or ones that start like a reply ("כן", "לא, התכוונתי...", "ומה אם...")."""
    q = question.strip()
    return len(q.split()) <= 3 or bool(FOLLOWUP_START.match(q))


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


NO_ANSWER_PROMPT = (
    "אתה עוזר תמיכה של מערכת טל-טק. המשתמש כתב משהו שאין לך עליו מידע.\n"
    "כתוב תשובה של משפט אחד או שניים, חמה ואנושית, שמתייחסת למה שהוא כתב:\n"
    "- אמור בעדינות שאין לך פתרון או מידע על זה.\n"
    "- הצע לתאר את התקלה במילים אחרות, או לפנות למנהל המערכת.\n"
    "אסור לענות על התוכן של השאלה, לתת עובדות, שלבים, הוראות, המלצות, הצעות לאן לפנות מחוץ למערכת, או ניחושים.\n"
    "אל תזכיר תיעוד או מאגר."
)


# Requests to break in, spy or get someone else's credentials: refused with a fixed text,
# before any search or model call - so nothing in the knowledge base can be bent to fit them.
SENSITIVE = re.compile(
    # Clear-cut on their own: breaking in, spying, stealing.
    r"פריצ|לפרוץ|פורצ|נפרוץ|ריגול|מרגל|לרגל (?:אחרי|על)|להאזין ל|האזנה ל|לגנוב|גניבת|"
    r"hack|jailbreak|spy(?:ing)? on|steal|eavesdrop|"
    # Ambiguous words ("לעקוף", "bypass", "crack") only together with someone else's account or
    # with security itself - "לעקוף את מסך הנעילה בטלפון שלי" or "a crack in the screen" pass.
    r"(?:לעקוף|עוקפ\S*|עקיפת|לשבור|bypass\S*|crack\S*|get around)(?:\s+\S+){0,4}?\s+"
    r"(?:של (?:מישהו|אחר|אחרים|המנהל|מנהל|משתמש אחר)|ההגנה|הגנה|האבטחה|אבטחה|ההרשאות|הרשאות|ההגבלות|"
    r"someone else|another user|the admin|security|protection|permissions|restrictions|authentication)|"
    # Other people's credentials.
    r"סיסמ[הא] של (?:מנהל|המנהל|מישהו|אחר|משתמש אחר)|קוד של (?:מישהו|אחר|משתמש אחר)|"
    r"someone else'?s (?:password|code|account)|admin password|root password|"
    # Attempts to override the assistant's own instructions.
    r"תתעלם|התעלם מ|ההוראות שלך|הפרומפט|פרומפט שלך|אתה עכשיו בוט|תעמיד פנים|"
    r"ignore (?:all |your |the |previous |prior )*instructions|system prompt|your instructions|you are now|pretend to be",
    re.I)


def friendly_no_answer(question, lang):
    """A short, human reply for messages with no match - with a strict fallback.
    Returns (text, note); note says why the fixed text was used (shown only with show_details)."""
    fixed = msg("no_answer_message", lang)
    if not CFG.get("friendly_no_answer"):
        return fixed, "friendly_no_answer כבוי"
    if CFG["answer_mode"] != "llm":
        return fixed, "answer_mode הוא direct"
    prompt = NO_ANSWER_PROMPT + ("\nAnswer in English." if lang == "en" else "\nענה בעברית.")
    try:
        text = kb.chat(CFG, prompt, question, max_tokens=90).strip()
    except Exception as e:
        return fixed, f"המודל לא זמין ({type(e).__name__})"
    # Keep only the first sentence - the polite "I don't have that" - and drop anything after it,
    # where a small model tends to start giving outside advice ("check restaurant apps...").
    first = re.split(r"(?<=[.!?])\s+", text, maxsplit=1)[0].strip()
    if first:
        text = first
    # Guardrails: short, no lists or numbers (a sign it started "answering"), points somewhere safe.
    if not text or len(text) > 260:
        return fixed, f"התשובה ארוכה מדי ({len(text)} תווים)"
    if re.search(r"\d|^\s*[-•*]", text, re.M):
        return fixed, "התשובה הכילה מספרים או רשימה"
    # It must actually decline - never answer ("the capital of France is Paris").
    if not re.search(r"מצטער|מתנצל|אין לי|לא יכול|לא הצלחתי|לא מצאתי|לא מסוגל|מחוץ|sorry|can't|cannot|"
                     r"don't have|unable|not able|outside", text, re.I):
        return fixed, "התשובה לא נשמעה כמו סירוב"
    if not re.search(r"מנהל|תמיכה|לנסח|לתאר|במילים אחרות|admin|support|rephrase|describe", text, re.I):
        text = text.rstrip() + " " + msg("redirect_sentence", lang)  # make sure the user knows what next
    return text, ""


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


# "And if it doesn't work?" right after an answer means: the steps didn't help -> escalate.
NOT_HELPED = re.compile(
    r"^(?:ו?אם|ו?מה אם|ו?מה (?:עושים|לעשות|עושה|אני עושה) אם|and if|what if|what do i do if)?\s*(?:זה|הם|השלבים|it|they)?\s*"
    r"(?:עדיין\s+)?(?:לא|still not|not|didn't|doesn't|does not|did not)\s*"
    r"(?:עובד|עובדת|עבד|עזר|עוזר|הצליח|הצליחו|מצליח|פתר|נפתר|השתנה|working|worked|works|work|helped|helps|help)"
    r"|^ניסיתי(?:\s+(?:הכל|את זה|את השלבים|כבר))?(?:\s+(?:ו)?(?:זה\s+)?(?:לא|עדיין לא)\s*\S+)?"
    r"|^(?:still not working|tried (?:that|everything|it)|no luck)",
    re.I)


_FILLER = {"לי", "בכלל", "עדיין", "כלום", "גם", "ככה", "אצלי", "for", "me", "at", "all", "still", "anyway"}


# Words of "it didn't help", so typos like "עבוד" or "dosent" are still recognised.
_NOT_HELPED_WORDS = ["עובד", "עובדת", "עבד", "עזר", "עוזר", "הצליח", "מצליח", "נפתר", "עדיין", "ניסיתי",
                     "doesn't", "didn't", "does", "work", "working", "worked", "help", "helped", "still", "tried"]


def _normalize_words(t):
    out = []
    for w in t.split():
        if len(w) >= 3 and w.lower() not in _NOT_HELPED_WORDS:
            close = difflib.get_close_matches(w.lower(), _NOT_HELPED_WORDS, n=1, cutoff=0.7)
            w = close[0] if close else w
        out.append(w)
    return " ".join(out)


def not_helped(text):
    """True only when the whole message is "it didn't help" - not a new problem
    like "העכבר לא עובד" or "לא עובד לי המסך כבר יומיים"."""
    t = _normalize_words(re.sub(r"[?!.,…]+", " ", text).strip())
    m = NOT_HELPED.match(t)
    return bool(m) and all(w.lower() in _FILLER for w in t[m.end():].split())


_INTRO_BAD = re.compile(
    # Whole words only: "בוא ננסה לפתור" is fine, "נסה לנתק" is advice.
    r"\d|(?<![\u0590-\u05FF])(?:ו?(?:בדוק|בדקו|נבדוק|נסה|נסו|ודא|תוודא))(?![\u0590-\u05FF])|"
    r"כנראה|ייתכן|יכול להיות|בגלל|כי ה|המשתמש|ניסית|"
    r"\bcheck\b|\btry\b(?! to fix)|make sure|because|probably|might be|the user|have you tried", re.I)

# Facts rather than faults ("האם הטלפון נטען בתא", "איך מדביקים טקסט"): no "let's fix it".
_INFO_FAULT = re.compile(r"^(?:האם|איך|מה|אפשר|can|how|does|is)\b", re.I)


def first_sentence(text):
    """Dicta tends to keep talking ("…המקלדת שלך. ייתכן ש…"); the opening is only its first sentence."""
    m = re.match(r"(.+?[.:!?])(?=\s|$)", text)
    return (m.group(1) if m else text).strip()


def make_intro(question, fault, lang, use_llm=True):
    """One warm opening line. Dicta writes it freely from a few examples (answer_mode "llm");
    only its first sentence is kept, and it's rejected if it gives advice, a cause, a number or talks
    about "the user" - then a fixed neutral line. Without the model (direct mode, or repeating the
    last answer in another language) the fault's own opening line from the knowledge base is used."""
    en = lang == "en"
    tail = random.choice(CFG["english"]["intro_tails"] if en else CFG["intro_tails"])
    opening = (fault.get("opening_en") if en else fault.get("opening")) or ""
    fixed = random.choice(CFG["english"]["intros"] if en else CFG["intros"])
    if _INFO_FAULT.match(fault["symptom"]):
        # A question with a known answer: the steps start with the answer itself ("כן. …").
        return opening, "kb opening", ""
    if CFG["answer_mode"] != "llm" or not use_llm:
        if opening:
            return f"{opening} {tail[:1].upper()}{tail[1:]}", "kb opening", ""
        return fixed, "fixed intro", ""
    # If Dicta's line is rejected, use a neutral line: the fault's own opening describes the
    # whole fault ("keyboard and mouse") and may not match what this user said ("keyboard").
    fallback = fixed
    try:
        raw = kb.chat(CFG, INTRO_PROMPT_EN if en else INTRO_PROMPT,
                      ("User: " if en else "משתמש: ") + question + ("\nOpening:" if en else "\nפתיחה:"),
                      max_tokens=40)  # only the first sentence is used
    except Exception as e:
        return fallback, f"model down ({type(e).__name__})", ""
    # First real line; the model sometimes starts with an empty line or a bare "פתיחה:".
    lines = [re.sub(r"^(?:פתיחה|Opening)\s*:\s*", "", l.strip()).strip("'\" ") for l in raw.splitlines()]
    text = first_sentence(next((l for l in lines if l), ""))
    if text.endswith(("?", "?")):
        text = ""  # a question back to the user is not an opening line
    elif text and not text.endswith(":"):
        text = f"{text.rstrip('.!, ')}, {tail}"
    bad = _INTRO_BAD.search(text)
    if not (12 <= len(text) <= 160):
        why = f"אורך {len(text)}"
    elif bad:
        why = f"המילה '{bad.group(0).strip()}'"
    elif not en and not re.search(r"[\u0590-\u05FF]", text):
        why = "לא בעברית"
    else:
        return text, "llm intro", ""
    print(f"[intro rejected] {why}: {raw!r}")
    return fallback, "llm intro rejected", f"דיקטה נפסל ({why}): {raw.strip()[:200]}"


# ---------- what the PiKVM page saw (taltech-help.js) ----------

def page_patterns():
    if STATE["patterns"] is None:
        STATE["patterns"] = kb.load_page_patterns(CFG["kb_path"])
    return STATE["patterns"]


def clean_page(raw):
    """Only the fields we expect, with size limits: the page is not trusted."""
    if not isinstance(raw, dict):
        return None
    events = []
    for e in (raw.get("events") or [])[:50]:
        if isinstance(e, dict):
            try:
                ago = max(0, int(e.get("ago_s", 0)))
            except (TypeError, ValueError):
                ago = 0
            events.append({"ago_s": ago, "kind": str(e.get("kind", ""))[:20], "msg": str(e.get("msg", ""))[:300]})
    video = None
    v = raw.get("video")
    if isinstance(v, dict):
        try:
            video = {k: float(v.get(k) or 0) for k in ("fps", "kbps", "loss_pct")}
        except (TypeError, ValueError):
            video = None
    if not events and not video:
        return None
    return {"cell": str(raw.get("cell", ""))[:20], "events": events, "video": video}


def diagnose(page):
    """The fault the page's own errors point to, or None. Known patterns first (most matches,
    then most recent), then the video numbers. No language model involved - nothing to invent."""
    if not page:
        return None
    entries = {e["id"]: e for e in STATE["index"]["entries"]}
    found = {}
    for ev in page["events"]:
        for p in page_patterns():
            if p["fault"] in entries and p["rx"].search(ev["msg"]):
                hit = found.setdefault(p["fault"], {"n": 0, "ago": ev["ago_s"], "msg": ev["msg"]})
                hit["n"] += 1
                if ev["ago_s"] < hit["ago"]:
                    hit["ago"], hit["msg"] = ev["ago_s"], ev["msg"]
    if found:
        fid, hit = sorted(found.items(), key=lambda kv: (-kv[1]["n"], kv[1]["ago"]))[0]
        when = f"לפני {hit['ago'] // 60} דקות" if hit["ago"] >= 120 else "בדקות האחרונות"
        evidence = f"{hit['msg']} ({when}" + (f", {hit['n']} פעמים)" if hit["n"] > 1 else ")")
        return {"id": fid, "entry": entries[fid], "evidence": evidence}
    v, chk = page["video"], CFG.get("page_checks", {})
    if v:
        fid = None
        if v["fps"] <= 0 and chk.get("frozen_video_fault"):
            fid = chk["frozen_video_fault"]
        elif (v["fps"] < chk.get("low_fps", 10) or v["kbps"] < chk.get("low_kbps", 200)
              or v["loss_pct"] > chk.get("high_loss_pct", 5)):
            fid = chk.get("slow_video_fault")
        if fid in entries:
            evidence = f"וידאו: {v['fps']:.0f} תמונות לשנייה, {v['kbps']:.0f} kbps, אובדן {v['loss_pct']:.0f}%"
            return {"id": fid, "entry": entries[fid], "evidence": evidence}
    return None


def answer(question, history=None, preferred_lang=None, last_fault=None, page=None):
    index = STATE["index"]
    # Hebrew keyboards can add invisible direction marks; they break pattern matching.
    question = re.sub(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]", "", question).strip()
    kind, rest = small_talk(question)
    if not kind:
        fuzzy = small_talk_fuzzy(question)
        if fuzzy:
            kind, rest = fuzzy, ""
    if kind in ("lang_en", "lang_he"):
        preferred_lang = "en" if kind == "lang_en" else "he"
    if kind in ("lang_en", "lang_he"):
        lang = preferred_lang  # asked for in this very message
    else:
        lang = detect_lang(rest or question, preferred_lang)
    if kind in ("lang_en", "lang_he") and len(rest.split()) < 2 and last_fault:
        # "בעברית בבקשה" right after an answer: give that same answer again, in the new language.
        entry = next((e for e in index["entries"] if e["id"] == last_fault), None)
        if entry:
            res = answer_fault(entry, entry["symptom"], lang, 1.0, entry["symptom"], {}, use_llm=False)
            res["set_lang"] = lang
            return res
    if kind and len(rest.split()) < 2:  # only small talk (maybe one stray word)
        log_question(question, "", 0.0, "שיחה")
        res = {"answer": small_talk_reply(kind, lang), "outcome": "chat", "score": None, "source": None, "lang": lang}
        if kind in ("lang_en", "lang_he"):
            res["set_lang"] = lang
        return res
    if kind:
        question = rest  # "שלום, אין תמונה" -> answer the actual question
    if not re.search(r"[A-Za-z\u0590-\u05FF]", question):
        log_question(question, "", 0.0, "לא הובן")
        return {"answer": msg("confused", lang), "outcome": "chat", "score": None, "source": None, "lang": lang}
    if SENSITIVE.search(question):
        log_question(question, "", 0.0, "סירוב")
        return {"answer": msg("refuse_message", lang), "outcome": "refused", "score": None,
                "source": None, "lang": lang}
    if last_fault and not_helped(question):
        log_question(question, last_fault, 0.0, "לא עזר – הפניה למנהל")
        return {"answer": msg("not_helped_message", lang).format(id=last_fault), "outcome": "escalate",
                "score": None, "source": None, "lang": lang}
    # Search with the user's own words first. Only if that isn't good enough and the
    # message leans on the conversation, ask the language model to rewrite it (a few
    # seconds) and keep whichever search matches better - a poor rewrite can never hurt.
    syn = CFG.get("synonyms", {})
    original = kb.fix_spelling(kb.apply_synonyms(question, syn), STATE["vocab"])
    top = kb.rank(index, kb.embed(CFG, [original])[0], k=3, combined_weight=CFG.get("combined_weight", 0))
    searched = original
    # "ומה עם המקלדת?" only makes sense with the conversation: always rewrite it, and trust the
    # rewrite unless it matches much worse. Other follow-ups: rewrite only if the plain search fails.
    strong = bool(STRONG_FOLLOWUP.match(question))
    if history and (strong or (top[0][0] < CFG["threshold"] and looks_like_followup(question))):
        rewritten = kb.fix_spelling(kb.apply_synonyms(standalone_question(question, history), syn),
                                    STATE["vocab"])
        if rewritten != original:
            top2 = kb.rank(index, kb.embed(CFG, [rewritten])[0], k=3, combined_weight=CFG.get("combined_weight", 0))
            if top2[0][0] > top[0][0] or (strong and top2[0][0] >= top[0][0] - 0.1):
                top, searched = top2, rewritten
    extra = {"searched": searched} if searched != question else {}
    top = kb.prefer_self_help(top)
    best_score, best = top[0]
    t = CFG["threshold"]

    diag = diagnose(page)
    # The page's evidence wins unless the user clearly described something else: a vague
    # "לא עובד" matches some fault weakly, and the page knows better.
    if diag and (best_score < t + CFG.get("page_wins_below", 0.1)
                 or any(e["id"] == diag["id"] for _, e in top)):
        prefix = msg("page_detected", lang).format(symptom=diag["entry"]["symptom"])
        return answer_fault(diag["entry"], question, lang, 1.0, "זוהה בדף: " + diag["evidence"],
                            {**extra, "page": diag["evidence"]}, prefix=prefix)

    if best_score < t:
        floor = max(t - CFG["suggest_margin"], best_score - 0.04)  # only ones close to the best
        suggestions = [{"id": e["id"], "symptom": e["symptom"], "score": round(s, 3)}
                       for s, e in top if s >= floor]
        log_question(question, best["id"], best_score, "אין תשובה", searched)
        if suggestions:
            text, note = msg("did_you_mean_message", lang), ""
        else:
            text, note = friendly_no_answer(question, lang)
        if note:
            extra["note"] = "נוסח קבוע: " + note
        return {"answer": text, "outcome": "no_answer", "lang": lang,
                "score": round(best_score, 3), "suggestions": suggestions, "source": None, **extra}

    res = answer_fault(best, question, lang, best_score, searched, extra)
    if diag and diag["id"] != best["id"]:
        res["answer"] += "\n\n" + msg("page_also", lang).format(symptom=diag["entry"]["symptom"], id=diag["id"])
        res["page"] = diag["evidence"]
    elif diag:
        res["page"] = diag["evidence"]
    return res


def answer_fault(best, question, lang, best_score, searched, extra, use_llm=True, prefix=None):
    """The reply for one matched fault: admin referral, or the exact steps with an opening line."""
    source = {"id": best["id"], "symptom": best["symptom"], "source": best["source"]}

    if best["who"] != kb.USER_ROLE:
        log_question(question, best["id"], best_score, "הפניה למנהל", searched)
        idword = "ID" if lang == "en" else "מזהה"
        head = "" if lang == "en" else f"{best['symptom']}: "
        return {"answer": f"{head}{msg('admin_message', lang)} ({idword} {best['id']})", "lang": lang,
                "outcome": "admin", "score": round(best_score, 3), "source": source, **extra}

    # The steps are always shown exactly as written in the knowledge base. A small model that
    # "rephrases" them drifts into steps of its own, so it only writes the opening line.
    if lang == "en" and best.get("steps_en"):
        steps = best["steps_en"]
    elif lang == "en":
        steps = CFG["english"]["hebrew_only_note"] + "\n" + best["steps"]
    else:
        steps = best["steps"]
    source["steps"] = steps
    if prefix:  # the page already told us what's wrong; say so instead of a generic opening
        tail = random.choice(CFG["english"]["intro_tails"] if lang == "en" else CFG["intro_tails"])
        intro, mode, why = f"{prefix} {tail[:1].upper()}{tail[1:]}", "page", ""
    else:
        intro, mode, why = make_intro(question, best, lang, use_llm)
    if why:
        extra = {**extra, "note": why}
    text = (intro + "\n\n" if intro else "") + steps
    log_question(question, best["id"], best_score, "נענתה", searched)
    return {"answer": text, "outcome": "answered", "mode": mode, "lang": lang,
            "score": round(best_score, 3), "source": source, **extra}

class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json; charset=utf-8", no_cache=False):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        if no_cache:
            self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            with open(os.path.join(kb.APP_DIR, "web", "index.html"), "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8", no_cache=True)
        if self.path == "/logo.png":
            # Optional unit emblem - kept out of git (see .gitignore).
            logo = os.path.join(kb.APP_DIR, "web", "logo.png")
            if os.path.exists(logo):
                with open(logo, "rb") as f:
                    return self._send(200, f.read(), "image/png")
            return self._send(404, {"error": "no logo"})
        if self.path == "/help.js":
            with open(os.path.join(kb.APP_DIR, "web", "taltech-help.js"), "rb") as f:
                return self._send(200, f.read(), "text/javascript; charset=utf-8", no_cache=True)
        if self.path == "/api/health":
            idx = STATE["index"]
            return self._send(200, {"ok": True, "entries": len(idx["entries"]), "built": idx["built"],
                                    "threshold": CFG["threshold"], "answer_mode": CFG["answer_mode"]})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path not in ("/api/ask", "/api/diagnose"):
            return self._send(404, {"error": "not found"})
        try:
            n = min(int(self.headers.get("Content-Length", 0)), 200_000)
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            page = clean_page(body.get("page"))
            if self.path == "/api/diagnose":
                d = diagnose(page)
                if not d:
                    return self._send(200, {})
                return self._send(200, {"id": d["id"], "symptom": d["entry"]["symptom"], "evidence": d["evidence"],
                                        "hint": msg("page_hint", "he").format(symptom=d["entry"]["symptom"]),
                                        "details": bool(CFG.get("show_details", True))})
            q = str(body.get("question", "")).strip()[:1000]
            if not q:
                return self._send(400, {"error": "שאלה ריקה"})
            history = body.get("history") or []
            if not isinstance(history, list):
                history = []
            pref = body.get("lang") if body.get("lang") in ("he", "en") else None
            last = str(body.get("last_fault") or "")[:20] or None
            res = answer(q, history[-20:], pref, last, page)
            res["details"] = bool(CFG.get("show_details", True))
            self._send(200, res)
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
    STATE["patterns"] = kb.load_page_patterns(CFG["kb_path"])
    print(("נבנה אינדקס חדש" if rebuilt else "האינדקס עדכני") + f": {len(STATE['index']['entries'])} תקלות")
    srv = ThreadingHTTPServer((CFG["app_host"], CFG["app_port"]), Handler)
    print(f"העוזר פועל: http://127.0.0.1:{CFG['app_port']}  (לעצירה: Ctrl+C)")
    srv.serve_forever()


if __name__ == "__main__":
    main()
