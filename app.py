"""WhatsApp order & booking chatbot (WhatsApp Cloud API + Claude)."""
import json
import os
import re
from datetime import datetime

import anthropic
import requests
from dotenv import load_dotenv
from flask import Flask, request

load_dotenv()

VERIFY_TOKEN = os.environ["VERIFY_TOKEN"]            # any secret string you choose
WHATSAPP_TOKEN = os.environ["WHATSAPP_TOKEN"]        # from Meta developer dashboard
PHONE_NUMBER_ID = os.environ["PHONE_NUMBER_ID"]      # from Meta developer dashboard
OWNER_NUMBER = os.environ.get("OWNER_NUMBER", "")    # optional: your number, e.g. 15551234567
MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-5-5")

# ---- EDIT THIS: your business details ---------------------------------------
BUSINESS = """
Business name: Sunny Bakery
Hours: Mon-Sat 8am-6pm, closed Sunday
Menu (prices in USD):
- Chocolate cake (whole) - 25
- Cupcakes (box of 6) - 12
- Croissant - 3
- Sourdough loaf - 7
Delivery: free over 30, otherwise 4. Pickup is also available.
Bookings: custom cake consultations, 30 minutes, Mon-Fri 10am-4pm.
"""
# -----------------------------------------------------------------------------

SYSTEM_PROMPT = f"""You are a friendly WhatsApp assistant that takes orders and bookings.
Business info:
{BUSINESS}

Rules:
- Keep replies short and chatty (this is WhatsApp). No markdown.
- Only offer items, times and prices from the business info. Never invent any.
- Collect: items/service, quantity, name, pickup or delivery (plus address), date/time if needed.
- Before finalizing, summarize everything and ask the customer to confirm.
- Once the customer clearly confirms, thank them and end your message with one final line exactly like:
ORDER_CONFIRMED: {{"type":"order"|"booking","name":"...","details":"...","total":"...","when":"...","address":"..."}}
- Never include that line until the customer has confirmed.
- If asked something you can't answer, say the owner will follow up."""

app = Flask(__name__)
claude = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY
histories: dict[str, list] = {}  # in-memory; use a database for production


def send_whatsapp(to: str, text: str) -> None:
    requests.post(
        f"https://graph.facebook.com/v21.0/{PHONE_NUMBER_ID}/messages",
        headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"},
        json={"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": text}},
        timeout=15,
    )


def save_order(customer: str, data: dict) -> None:
    data.update({"customer_number": customer, "received": datetime.now().isoformat(timespec="seconds")})
    with open("orders.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(data) + "\n")
    if OWNER_NUMBER:
        send_whatsapp(
            OWNER_NUMBER,
            f"New {data.get('type', 'order')} from {data.get('name', customer)} ({customer})\n"
            f"{data.get('details', '')}\nTotal: {data.get('total', '-')}\nWhen: {data.get('when', '-')}\n"
            f"Address: {data.get('address', '-')}",
        )


def reply_for(customer: str, text: str) -> str:
    history = histories.setdefault(customer, [])
    history.append({"role": "user", "content": text})
    response = claude.messages.create(
        model=MODEL, max_tokens=500, system=SYSTEM_PROMPT, messages=history[-20:]
    )
    answer = response.content[0].text.strip()
    history.append({"role": "assistant", "content": answer})

    match = re.search(r"ORDER_CONFIRMED:\s*(\{.*\})", answer, re.DOTALL)
    if match:
        try:
            save_order(customer, json.loads(match.group(1)))
        except json.JSONDecodeError:
            pass
        answer = answer[: match.start()].strip()
        histories[customer] = []  # start fresh for the next order
    return answer


@app.get("/webhook")
def verify():
    if request.args.get("hub.verify_token") == VERIFY_TOKEN:
        return request.args.get("hub.challenge", ""), 200
    return "Forbidden", 403


@app.post("/webhook")
def incoming():
    data = request.get_json(silent=True) or {}
    try:
        for entry in data.get("entry", []):
            for change in entry.get("changes", []):
                for msg in change["value"].get("messages", []):
                    sender = msg["from"]
                    if msg.get("type") == "text":
                        send_whatsapp(sender, reply_for(sender, msg["text"]["body"]))
                    else:
                        send_whatsapp(sender, "Sorry, I can only read text messages for now.")
    except Exception as e:  # always return 200 so Meta doesn't retry endlessly
        print("Error:", e)
    return "ok", 200


if __name__ == "__main__":
    app.run(port=int(os.environ.get("PORT", 5000)))
