"""Manual agent-debug helper: chat with a fresh eval user and dump events."""
import json
import sys
import urllib.request
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE = "http://127.0.0.1:8765"


def post(path, payload):
    req = urllib.request.Request(BASE + path, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}, method="POST")
    return json.load(urllib.request.urlopen(req))


def chat(token, session, message):
    req = urllib.request.Request(BASE + "/api/genie/chat", data=json.dumps({
        "token": token, "session_id": session, "message": message, "history": [],
    }).encode(), headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"}, method="POST")
    with urllib.request.urlopen(req) as resp:
        for line in resp:
            text = line.decode("utf-8").strip()
            if text.startswith("data:"):
                print(text[5:].strip(), flush=True)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        intents = json.loads(Path(__file__).resolve().parent.parent.joinpath(
            "dataset/twiggy_genie_v1/intents.json").read_text(encoding="utf-8"))
        intent = next(i for i in intents if i["id"] == int(sys.argv[1]))
        profile = {**intent["profile"], "budget": intent["profile"].get("budget", 500)}
        message = intent["text"]
    elif len(sys.argv) > 1:
        profile = json.loads(sys.argv[1])
        message = sys.argv[2] if len(sys.argv) > 2 else "order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian"
    else:
        profile = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}
        message = "order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian"
    token = post("/api/eval/token", profile)["token"]
    print("TOKEN", token)
    chat(token, "debug_" + str(hash(message)), message)
