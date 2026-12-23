"""Shared pieces: config, reading the Excel knowledge base, talking to the local model servers.

Uses only the Python standard library plus openpyxl (shipped in app/vendor),
so it runs on the offline server without pip.
"""
import difflib
import json
import re
import math
import os
import sys
import time
import urllib.request

APP_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(APP_DIR)
sys.path.insert(0, os.path.join(APP_DIR, "vendor"))

from openpyxl import load_workbook  # noqa: E402

USER_ROLE = "משתמש"
FAULT_COLS = {
    "id": "מזהה",
    "category": "קטגוריה",
    "symptom": "תסמין",
    "phrasings": "ניסוחי משתמשים",
    "steps": "פתרון (שלבים)",
    "who": "מי מבצע",
    "source": "מקור",
    "approved": "מאושר",
}
TEST_COLS = {"id": "מזהה", "question": "שאלה", "expected": "תקלה צפויה (או 'אין')"}
# Columns a workbook may have but doesn't need (older workbooks still load).
OPTIONAL_FAULT_COLS = {"steps_en": "פתרון באנגלית", "opening": "משפט פתיחה", "opening_en": "משפט פתיחה באנגלית"}


def load_config():
    with open(os.path.join(APP_DIR, "config.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    # Settings of this installation (e.g. "show_details": false on the server) live in
    # app/config.local.json, which updates never contain, so they survive every update.
    local = os.path.join(APP_DIR, "config.local.json")
    if os.path.exists(local):
        with open(local, encoding="utf-8-sig") as f:
            for k, v in json.load(f).items():
                cfg[k] = {**cfg[k], **v} if isinstance(v, dict) and isinstance(cfg.get(k), dict) else v
        print("הגדרות מקומיות נטענו מ-config.local.json")
    for key in ("kb_path", "index_path", "log_path"):
        cfg[key] = os.path.join(ROOT, cfg[key])
    # The real knowledge base (data/kb.xlsx) is kept out of git.
    # Until it exists, fall back to the public sample that ships with the repo.
    if not os.path.exists(cfg["kb_path"]):
        sample = os.path.join(os.path.dirname(cfg["kb_path"]), "kb.sample.xlsx")
        if os.path.exists(sample):
            print("kb.xlsx לא נמצא – משתמש במאגר הדוגמה kb.sample.xlsx")
            cfg["kb_path"] = sample
    return cfg


def _rows(ws, cols, optional=None):
    header = [str(c.value).strip() if c.value is not None else "" for c in ws[1]]
    missing = [name for name in cols.values() if name not in header]
    if missing:
        raise ValueError(f"בגיליון '{ws.title}' חסרות העמודות: {', '.join(missing)}")
    pos = {key: header.index(name) for key, name in cols.items()}
    pos.update({key: header.index(name) for key, name in (optional or {}).items() if name in header})
    for row in ws.iter_rows(min_row=2, values_only=True):
        rec = {k: ("" if i >= len(row) or row[i] is None else str(row[i]).strip()) for k, i in pos.items()}
        for k in (optional or {}):
            rec.setdefault(k, "")
        if rec["id"]:
            yield rec


def load_faults(path, only_approved=False):
    wb = load_workbook(path, read_only=True, data_only=True)
    faults = list(_rows(wb["תקלות"], FAULT_COLS, OPTIONAL_FAULT_COLS))
    if only_approved:
        faults = [f for f in faults if f["approved"] == "כן"]
    return faults


def load_page_patterns(path):
    """Optional sheet "דפוסי לוג": text that shows up in the page's errors -> the fault it points to.
    A pattern is a regular expression (case ignored); if it isn't a valid one, it's matched as plain text."""
    wb = load_workbook(path, read_only=True, data_only=True)
    if "דפוסי לוג" not in wb.sheetnames:
        return []
    ws = wb["דפוסי לוג"]
    header = [str(c.value).strip() if c.value is not None else "" for c in ws[1]]
    if "דפוס" not in header or "תקלה" not in header:
        raise ValueError("בגיליון 'דפוסי לוג' צריכות להיות העמודות: דפוס, תקלה")
    ip, it = header.index("דפוס"), header.index("תקלה")
    out = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        pat = str(row[ip] or "").strip() if ip < len(row) else ""
        fid = str(row[it] or "").strip() if it < len(row) else ""
        if not pat or not fid:
            continue
        try:
            rx = re.compile(pat, re.I)
        except re.error:
            rx = re.compile(re.escape(pat), re.I)
        out.append({"pattern": pat, "rx": rx, "fault": fid})
    return out


def load_tests(path):
    wb = load_workbook(path, read_only=True, data_only=True)
    return list(_rows(wb["שאלות בדיקה"], TEST_COLS))


def search_text(fault):
    """What gets embedded for a fault: the symptom plus every way users describe it."""
    phr = fault["phrasings"].replace(";", "\n")
    return f"{fault['symptom']}\n{phr}"


_WORD = re.compile(r"[A-Za-z\u0590-\u05FF0-9][A-Za-z\u0590-\u05FF0-9\-\.']*")


def vocabulary(entries):
    """Every word that appears in the knowledge base (symptoms and user phrasings)."""
    vocab = set()
    for e in entries:
        vocab.update(w.lower() for w in _WORD.findall(search_text(e)))
    return vocab


_PREFIXES = ("וה", "שה", "וב", "ול", "ומ", "שב", "של", "ה", "ב", "ל", "מ", "ש", "ו", "כ")


def apply_synonyms(text, synonyms):
    """Replaces everyday words with the words the knowledge base uses
    ('הפלאפון' -> 'הטלפון', 'בטרייה' -> 'סוללה'). Hebrew prefixes are kept."""
    if not synonyms:
        return text
    syn = {k.lower(): v for k, v in synonyms.items()}

    def repl(m):
        w = m.group(0)
        lw = w.lower()
        if lw in syn:
            return syn[lw]
        for p in _PREFIXES:
            if lw.startswith(p) and lw[len(p):] in syn:
                return w[:len(p)] + syn[lw[len(p):]]
        return w
    return _WORD.sub(repl, text)


# Everyday words that are spelled correctly even though the knowledge base doesn't use them -
# never "correct" these (otherwise 'בבקשה' becomes 'בקשה').
COMMON_WORDS = set("""
בבקשה תודה סליחה שלום היי אוקיי אוקי בסדר נכון בדיוק אבל אולי עכשיו כבר עדיין שוב פעם כמה למה איך מתי איפה
מישהו משהו מישהי אנחנו אתם אתן הם הן אותו אותה אותי אותך שלי שלך שלו שלה שלנו שלכם לבד ביחד מאוד ממש קצת
יכול יכולה רוצה רוצים צריך צריכה אפשר אסור חייב חייבת עושה עושים עשיתי ניסיתי רואה רואים כותב כותבת
אומר אומרת מבין מבינה יודע יודעת חושב חושבת היום אתמול מחר בוקר ערב לילה שבוע תמיד אף פעם כלום הכל
please thanks thank sorry hello maybe already again still always never nothing everything something someone
""".split())


def fix_spelling(text, vocab, cutoff=0.8):
    """Replaces words that are not in the knowledge base with a very close word that is
    (for example 'אייפו' -> 'אייפון'). Short words and numbers are left alone."""
    def repl(m):
        w = m.group(0)
        lw = w.lower()
        if len(lw) < 4 or lw in vocab or lw in COMMON_WORDS or any(ch.isdigit() for ch in lw):
            return w
        close = difflib.get_close_matches(lw, vocab, n=1, cutoff=cutoff)
        return close[0] if close else w
    return _WORD.sub(repl, text)


# ---------- model servers (llama-server, OpenAI-compatible API) ----------

def _post(url, payload, timeout=180):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def wait_for(url, name, timeout=180):
    """Waits until a llama-server answers /health (the model may take a while to load)."""
    start = time.time()
    while time.time() - start < timeout:
        try:
            with urllib.request.urlopen(url + "/health", timeout=5) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(2)
    raise RuntimeError(f"השרת '{name}' לא עלה בכתובת {url}. בדקי שהוא פועל.")


def normalize(v):
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def embed(cfg, texts, batch=16):
    out = []
    for i in range(0, len(texts), batch):
        res = _post(cfg["embed_url"] + "/v1/embeddings", {"input": texts[i:i + batch], "model": "embed"})
        data = sorted(res["data"], key=lambda d: d["index"])
        out.extend(normalize(d["embedding"]) for d in data)
    return out


def chat(cfg, system, user, max_tokens=None):
    res = _post(cfg["chat_url"] + "/v1/chat/completions", {
        "model": "chat",
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": 0,
        "max_tokens": max_tokens or cfg["max_tokens"],
    })
    text = res["choices"][0]["message"]["content"]
    # Some chat templates add a reasoning block; it is never part of the answer.
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    return text.strip()


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


# ---------- index ----------

# A fixed sentence whose vector identifies the embedding model the index was built with.
PROBE = "בדיקת מודל החיפוש – embedding model check"


def _probe(cfg):
    return [round(x, 4) for x in embed(cfg, [PROBE])[0][:16]]


INDEX_FORMAT = 2  # 2 = several vectors per fault


def build_index(cfg):
    faults = load_faults(cfg["kb_path"], cfg["only_approved"])
    if not faults:
        raise ValueError("לא נמצאו תקלות במאגר (או שאין תקלות מאושרות).")
    # Each fault gets several vectors: the symptom, every user phrasing on its own, and
    # all of them together. A question is compared with each one and the best counts,
    # so adding phrasings never "dilutes" the others.
    texts, owner = [], []
    for i, f in enumerate(faults):
        parts = [f["symptom"]] + [p.strip() for p in f["phrasings"].split(";") if p.strip()]
        for t in dict.fromkeys(parts + [search_text(f)]):
            texts.append(t)
            owner.append(i)
    flat = embed(cfg, texts)
    vectors = [[] for _ in faults]
    for i, v in zip(owner, flat):
        vectors[i].append(v)
    index = {
        "format": INDEX_FORMAT,
        "built": time.strftime("%Y-%m-%d %H:%M:%S"),
        "kb_mtime": os.path.getmtime(cfg["kb_path"]),
        "only_approved": cfg["only_approved"],
        "probe": _probe(cfg),
        "entries": [dict(f, vectors=v) for f, v in zip(faults, vectors)],
    }
    with open(cfg["index_path"], "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False)
    return index


def load_or_build_index(cfg):
    path = cfg["index_path"]
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            index = json.load(f)
        fresh = (index.get("format") == INDEX_FORMAT
                 and index.get("kb_mtime") == os.path.getmtime(cfg["kb_path"])
                 and index.get("only_approved") == cfg["only_approved"])
        if fresh:
            # Rebuild if the embedding model changed (e.g. the test stand-in was used before):
            # vectors from two different models can't be compared.
            stored, now = index.get("probe") or [], _probe(cfg)
            if len(stored) == len(now) and all(abs(a - b) < 1e-3 for a, b in zip(stored, now)):
                return index, False
            print("מודל החיפוש השתנה מאז שהאינדקס נבנה – בונה אותו מחדש.")
    return build_index(cfg), True


CLOSE_CALL = 0.03  # two faults this close are a tie, not a clear winner


def prefer_self_help(top):
    """On a near-tie between an admin-only fault and one the user can fix
    ("freezes" vs "keeps freezing even after Reset Stream"), try self-help first.
    Returns the list re-ordered; the other fault stays in it as a suggestion."""
    if len(top) < 2:
        return top
    (s1, e1), (s2, e2) = top[0], top[1]
    if s1 - s2 < CLOSE_CALL and e1.get("who") != USER_ROLE and e2.get("who") == USER_ROLE:
        return [top[1], top[0]] + list(top[2:])
    return top


def rank(index, qvec, k=3, combined_weight=0.0):
    """Score of a fault = its best-matching phrasing. With combined_weight > 0 the score is
    blended with the whole-fault vector (the last one), so a single short, generic phrasing
    can't carry an unrelated question over the threshold on its own."""
    w = combined_weight or 0.0

    def score(e):
        best = max(dot(qvec, v) for v in e["vectors"])
        return best if not w else (1 - w) * best + w * dot(qvec, e["vectors"][-1])
    scored = [(score(e), e) for e in index["entries"]]
    scored.sort(key=lambda t: t[0], reverse=True)
    return scored[:k]
