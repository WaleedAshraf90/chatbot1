import os
import requests
import json
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from dotenv import load_dotenv

# تحميل متغيرات البيئة
load_dotenv()
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")

BASE_PRODUCT_API = "http://139.162.157.46:5035/Analytics/GetProducts?pageIndex=1"

app = FastAPI()

# السماح بالاتصال من أي مكان (CORS)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],   # أو ["http://localhost:5500", "https://shrwaa.com"]
    allow_credentials=True,
    allow_methods=["*"],   # السماح بكل الميثودز (GET, POST, OPTIONS...)
    allow_headers=["*"],   # السماح بكل الهيدرز
)

class ChatRequest(BaseModel):
    message: str

def analyze_message(message: str):
    url = "https://api.openai.com/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {OPENAI_API_KEY}",
        "Content-Type": "application/json"
    }
    payload = {
        "model": "gpt-4o-mini",
        "messages": [
            {
                "role": "system",
                "content": "You are a chatbot that extracts intent and entities from customer messages for an e-commerce store. Respond ONLY in JSON like: {\"intent\":..., \"entities\":{...}}"
            },
            {"role": "user", "content": message}
        ],
        "temperature": 0
    }

    response = requests.post(url, headers=headers, json=payload)
    data = response.json()

    try:
        content = data["choices"][0]["message"]["content"]
        return json.loads(content)
    except Exception:
        return {"intent": "unknown", "entities": {}}

def search_products(entities: dict):
    url = BASE_PRODUCT_API
    if "name" in entities:
        url += f"&name={entities['name']}"
    if "color" in entities:
        url += f"&color={entities['color']}"

    res = requests.get(url)
    if res.status_code == 200:
        return res.json()
    return []

@app.post("/chat")
async def chat(req: ChatRequest):
    analysis = analyze_message(req.message)

    reply = ""
    results = []
    if analysis["intent"] == "search_product":
        products = search_products(analysis.get("entities", {}))
        if products and len(products) > 0:
            reply = f"وجدت {len(products)} منتج/منتجات مطابقة:"
            for p in products:
                results.append({
                    "name": p.get("name", "بدون اسم"),
                    "price": p.get("price", "غير متاح"),
                    "image": p.get("imageUrl", "https://via.placeholder.com/100")
                })
        else:
            reply = "لم أجد أي منتجات مطابقة لبحثك."
    else:
        reply = "لم أفهم طلبك. هل يمكنك إعادة صياغته؟"

    return {"analysis": analysis, "reply": reply, "products": results}
