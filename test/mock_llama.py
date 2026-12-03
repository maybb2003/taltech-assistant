"""Stand-in for llama-server, for testing the assistant's code without models.

Embeddings: hashed character trigrams (so similar wording scores higher; no real semantics).
Chat: returns the documented steps from the system prompt, prefixed, so we can see the flow.
usage: mock_llama.py PORT
"""
import hashlib
import json
import math
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DIM = 512


def vec(text):
    t = f"  {text.lower()}  "
    v = [0.0] * DIM
    for i in range(len(t) - 2):
        h = int(hashlib.md5(t[i:i + 3].encode()).hexdigest(), 16)
        v[h % DIM] += 1.0
    n = math.sqrt(sum(x * x for x in v)) or 1
    return [x / n for x in v]


class H(BaseHTTPRequestHandler):
    def _send(self, obj):
        d = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(d)))
        self.end_headers()
        self.wfile.write(d)

    def do_GET(self):
        self._send({"status": "ok"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/v1/embeddings":
            inp = body["input"] if isinstance(body["input"], list) else [body["input"]]
            self._send({"data": [{"index": i, "embedding": vec(t)} for i, t in enumerate(inp)]})
        else:
            sysmsg = body["messages"][0]["content"]
            if "לנסח מחדש" in sysmsg:  # rewrite step: crude stand-in for the real model
                user = body["messages"][1]["content"]
                new = user.split("הודעה חדשה: ", 1)[-1].split("\n", 1)[0]
                sugg = user.rsplit("אולי התכוונת ל: ", 1)
                if len(sugg) == 2 and new.strip(" .!").startswith(("כן", "yes")):
                    new = sugg[1].split("\n", 1)[0].split(" / ")[0]
                elif "התכוונתי" in new:
                    new = new.split("התכוונתי", 1)[1].lstrip(" ל").strip()
                return self._send({"choices": [{"message": {"content": new}}]})
            steps = sysmsg.split("פתרון:\n", 1)[-1]
            self._send({"choices": [{"message": {"content": "[mock] " + steps}}]})

    def log_message(self, *a):
        pass


ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
