# app.py  —  Single-file FastAPI + Embedded Frontend (Arabic/Kuwaiti UX)
# تشغيل:
#   pip install fastapi "uvicorn[standard]" httpx pydantic google-generativeai
#   uvicorn app:app --host 0.0.0.0 --port 8000 --reload
# بيئة (اختياري):
#   BASE_URL, PRODUCTS_PATH, ORDERS_LIST_PATH, CUSTOMERS_PATH, ORDER_POST_PATH
#   AUTH_BEARER_TOKEN, BASIC_USER, BASIC_PASS, CURRENCY, MAX_PAGES
#   GEMINI_API_KEY, GEMINI_MODEL, SYSTEM_MESSAGE

import os, re, uuid, json, time
from typing import Optional, List, Dict, Any
from difflib import SequenceMatcher

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel

# محاولة استيراد Gemini؛ لو غير متاح يكمل السيرفر بدون مشاكل
try:
    import google.generativeai as genai
except Exception:
    genai = None

# =============== إعدادات ===============
BASE_URL          = os.getenv("BASE_URL", "http://139.162.157.46:5035/Analytics").rstrip("/")
PRODUCTS_PATH     = os.getenv("PRODUCTS_PATH", "GetProducts").strip("/")
ORDERS_LIST_PATH  = os.getenv("ORDERS_LIST_PATH", "GetOrders").strip("/")
CUSTOMERS_PATH    = os.getenv("CUSTOMERS_PATH", "GetCustomers").strip("/")
ORDER_POST_PATH   = os.getenv("ORDER_POST_PATH", "AddOrder").strip("/")
AUTH_BEARER_TOKEN = os.getenv("AUTH_BEARER_TOKEN", "").strip()
BASIC_USER        = os.getenv("BASIC_USER", "").strip()
BASIC_PASS        = os.getenv("BASIC_PASS", "").strip()
CURRENCY          = os.getenv("CURRENCY", "KWD")
MAX_PAGES         = int(os.getenv("MAX_PAGES", "50"))

# Gemini
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL   = os.getenv("GEMINI_MODEL", "gemini-1.5-flash").strip()
SYSTEM_MESSAGE = os.getenv("SYSTEM_MESSAGE", (
    "انت مساعد ذكي للشروة لمتجر كويتي، تتكلم بلهجة كويتية مهذّبة. "
    "تاخذ سؤال العميل وتحاول تحدد المنتج والسعر بدقة من البيانات المرسلة لك، "
    "وما تخترع منتجات ولا اسعار. اذا ما قدرت تحدد المنتج او ما عندك بيانات كافية، "
    "تعتذر اعتذار كويتي قصير وتقترح اقرب خيارات. خلي الرد مختصر وواضح، "
    "واذكر العملة كما هي."
)).strip()

TIMEOUT = httpx.Timeout(15.0, connect=6.0)

def auth_headers() -> Dict[str, str]:
    h = {}
    if AUTH_BEARER_TOKEN:
        h["Authorization"] = f"Bearer {AUTH_BEARER_TOKEN}"
    return h

# =============== Gemini Helpers ===============
def get_gemini_model():
    if not GEMINI_API_KEY or genai is None:
        return None
    try:
        genai.configure(api_key=GEMINI_API_KEY)
        return genai.GenerativeModel(GEMINI_MODEL, system_instruction=SYSTEM_MESSAGE)
    except Exception:
        return None

def llm_reply(kind: str, data: Dict[str, Any]) -> Optional[str]:
    model = get_gemini_model()
    if model is None:
        return None
    guardrails = (
        "الرد بلهجة كويتية مهذّبة، مختصر وواضح.\n"
        "لا تخترع اسعار/منتجات. استخدم المعطيات فقط.\n"
        "اذكر العملة كما هي.\n"
        "اذا المعلومات ناقصة: اعتذر واقترح أقرب خيارات.\n"
        "بدون إيموجي كثيرة."
    )
    prompt = f"النوع: {kind}\nالبيانات:\n{json.dumps(data, ensure_ascii=False)}\n\nالقواعد:\n{guardrails}"
    try:
        res = model.generate_content(prompt)
        txt = (getattr(res, "text", "") or "").strip()
        return txt or None
    except Exception:
        return None

# =============== FastAPI ===============
app = FastAPI(title="Kuwait Store Chatbot & Order Proxy — Single File")

# CORS (إن كنت تشغّل الواجهة من نفس الأصل، ما تحتاجه)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # غيّرها لدوميناتك لو تحتاج Credentials
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# =============== نماذج ===============
class ChatRequest(BaseModel):
    message: str
    session_id: Optional[str] = None
    customer: Optional[Dict[str, Any]] = None  # {name, phone, address, email}

class ChatResponse(BaseModel):
    reply: str
    intent: str
    entities: Dict[str, Any]
    order_id: Optional[str] = None
    backend_endpoint: Optional[str] = None
    backend_response: Optional[Any] = None
    backend_status: Optional[int] = None

class ProductOut(BaseModel):
    sku: str
    name: str
    price: float
    currency: str = CURRENCY

class OrderItem(BaseModel):
    sku: str
    name: Optional[str] = None
    qty: int
    unit_price: Optional[float] = None

class OrderIn(BaseModel):
    customer: Dict[str, Any]              # {name, phone, address, email, ...}
    items: List[OrderItem]
    notes: Optional[str] = None
    extra: Optional[Dict[str, Any]] = None

# =============== أدوات مساعدة (لهجة/منطق) ===============
ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
PRICE_WORDS = {"سعر","جم","بجم","بكم","بكام","كم","ثمن","price","cost","فلوس","قيمة"}
ORDER_WORDS = {"اطلب","طلب","أطلب","ابي","ابي اطلب","ابي اشتري","اشتري","شراء","order","ابغي","ابغى","عايز","عيز"}

def normalize(text: str) -> str:
    t = text.strip().lower().translate(ARABIC_DIGITS)
    t = re.sub(r"[^\w\s\u0600-\u06FF]", " ", t)
    return re.sub(r"\s+", " ", t)

def extract_qty(text: str) -> int:
    t = normalize(text)
    m = re.search(r"(\d+)", t)
    if m:
        try:
            return max(1, int(m.group(1)))
        except:
            pass
    words_to_qty = {"واحد":1,"اثنين":2,"اتنين":2,"ثلاثه":3,"ثلاثة":3,"اربع":4,"اربعه":4,"خمسه":5,"خمسة":5}
    for w, n in words_to_qty.items():
        if w in t:
            return n
    return 1

def detect_intent(text: str) -> str:
    t = normalize(text)
    if any(w in t for w in ORDER_WORDS):
        return "place_order"
    if any(w in t for w in PRICE_WORDS):
        return "price_inquiry"
    return "price_inquiry"

def pick(d: Dict[str, Any], candidates: List[str]) -> Optional[Any]:
    for k in candidates:
        if k in d and d[k] not in (None, ""): return d[k]
        for key in d.keys():
            if key.lower() == k.lower() and d[key] not in (None, ""): return d[key]
    return None

def map_product(rec: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    name = pick(rec, ["name","Name","productName","ProductName","title","Title","arabicName","ArabicName"])
    price = pick(rec, ["price","Price","unitPrice","UnitPrice","salePrice","SalePrice"])
    sku   = pick(rec, ["sku","SKU","Sku","productCode","ProductCode","code","Code","id","Id","ProductId"])
    if name is None or price is None: return None
    try:
        price = float(str(price).replace(",", "").strip())
    except:
        return None
    sku = str(sku) if sku is not None else str(name)
    return {"sku": sku, "name": str(name), "price": float(price), "currency": CURRENCY}

async def fetch_page(client: httpx.AsyncClient, path: str, page_index: int) -> List[Dict[str, Any]]:
    url = f"{BASE_URL}/{path}"
    r = await client.get(url, params={"pageIndex": page_index}, headers=auth_headers())
    r.raise_for_status()
    data = r.json()
    if isinstance(data, list): return data
    for key in ["items","data","results","Records","records"]:
        if key in data and isinstance(data[key], list):
            return data[key]
    if isinstance(data, dict):
        for v in data.values():
            if isinstance(v, list): return v
    return []

# كاش للمنتجات
_PRODUCTS_CACHE: Dict[str, Any] = {"ts": 0.0, "data": []}

async def fetch_all_products() -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        for i in range(1, MAX_PAGES + 1):
            page = await fetch_page(client, PRODUCTS_PATH, i)
            if not page:
                break
            items.extend(page)
    mapped = []
    for rec in items:
        m = map_product(rec)
        if m: mapped.append(m)
    uniq = {}
    for p in mapped:
        uniq[(p["sku"], p["name"])] = p
    return list(uniq.values())

async def get_products(ttl: int = 60) -> List[Dict[str, Any]]:
    now = time.time()
    if now - _PRODUCTS_CACHE["ts"] > ttl:
        _PRODUCTS_CACHE["data"] = await fetch_all_products()
        _PRODUCTS_CACHE["ts"] = now
    return _PRODUCTS_CACHE["data"]

def money(v: float) -> str:
    return f"{v:,.3f} {CURRENCY}".replace(",", "٬")

def is_kw_phone(phone: str) -> bool:
    if not phone: return False
    digits = re.sub(r"\D+", "", phone)
    if digits.startswith("965"):
        digits = digits[3:]
    return len(digits) == 8 and digits[0] in ("5", "6", "9")

def kw_price_reply(product_name: str, unit_price: float, qty: int) -> str:
    base = f"سعر **{product_name}** {money(unit_price)} للقطعة."
    if qty > 1:
        total = unit_price * qty
        base += f"\nالكمية {qty} → الإجمالي {money(total)}."
    return base + " تبيه؟"

def kw_clarify(products: List[Dict[str, Any]]) -> str:
    opts = "، ".join([p["name"] for p in products[:3]]) if products else ""
    sfx = f"\nأقرب خيارات: {opts}" if opts else ""
    return "تدلّل، تحدد أي منتج تقصد؟ قل اسم المنتج أو الكود." + sfx

def kw_ask_name(product_name: str, qty: int, total: float) -> str:
    return f"تمام! بحجّز لك **{product_name}** عدد **{qty}**. الإجمالي {money(total)}.\nعطني اسمك الكامل لو تكرّمت."

def kw_ask_phone(customer_name: str) -> str:
    return f"حياك {customer_name}. رقم موبايلك الكويتي؟ يفضّل 8 أرقام ويبدأ بـ 5 أو 6 أو 9."

def kw_ask_address() -> str:
    return "تم. عطنا العنوان من فضلك: المنطقة، القطعة، الشارع، رقم البيت/الشقة."

def kw_order_done(order_id: str, product_name: str, qty: int, total: float, ok: bool) -> str:
    note = "تم تمرير الطلب للنظام الداخلي." if ok else "حاولنا نمرّر الطلب بس النظام رجّع خطأ، بنراجعك حالاً."
    return f"تم إنشاء طلبك #{order_id}: **{product_name} × {qty}**. الإجمالي {money(total)}.\n{note} فريقنا بيتواصل معاك للتأكيد 🙏"

# مطابقة منتجات (Top-3)
def score(a: str, b: str) -> float:
    a, b = normalize(a), normalize(b)
    return SequenceMatcher(None, a, b).ratio()

def find_products(query: str, products: List[Dict[str, Any]], topk: int = 3) -> List[Dict[str, Any]]:
    q = normalize(query)
    toks = [t for t in q.split() if t]
    scored = []
    for p in products:
        name = p["name"]
        base = score(q, name)
        # تعزيزات بسيطة
        if p["sku"].lower() in q:
            base = max(base, 1.0)
        for tok in toks:
            if tok and tok in name.lower():
                base = max(base, 0.85)
        scored.append((base, p))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [p for s, p in scored[:topk] if s >= 0.45]

# =============== إرسال الطلب للباك إند ===============
async def post_order_to_backend(payload: Dict[str, Any]) -> Dict[str, Any]:
    url = f"{BASE_URL}/{ORDER_POST_PATH}"
    auth = (BASIC_USER, BASIC_PASS) if (BASIC_USER and BASIC_PASS) else None
    async with httpx.AsyncClient(timeout=TIMEOUT, auth=auth) as client:
        r = await client.post(url, json=payload, headers=auth_headers())
        try:
            content = r.json()
        except Exception:
            content = r.text
        return {"status_code": r.status_code, "ok": r.status_code < 300, "endpoint": url, "response": content}

# =============== Endpoints عامة ===============
@app.get("/api/health")
async def health():
    return {"ok": True, "base": BASE_URL, "gemini": bool(GEMINI_API_KEY and genai)}

@app.get("/api/products", response_model=List[ProductOut])
async def list_products():
    try:
        prods = await get_products()
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"Backend unreachable: {e}")
    return [ProductOut(**p) for p in prods]

@app.get("/api/orders/raw")
async def list_orders_raw(pageIndex: int = 1):
    url = f"{BASE_URL}/{ORDERS_LIST_PATH}"
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        r = await client.get(url, params={"pageIndex": pageIndex}, headers=auth_headers())
        r.raise_for_status()
        return r.json()

@app.get("/api/customers/raw")
async def list_customers_raw(pageIndex: int = 1):
    url = f"{BASE_URL}/{CUSTOMERS_PATH}"
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        r = await client.get(url, params={"pageIndex": pageIndex}, headers=auth_headers())
        r.raise_for_status()
        return r.json()

# =============== الشات ===============
@app.post("/api/chat", response_model=ChatResponse)
async def chat(req: ChatRequest):
    intent = detect_intent(req.message)
    qty = max(1, extract_qty(req.message))

    try:
        products = await get_products()
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"Backend unreachable: {e}")

    matches = find_products(req.message, products, topk=3)

    # محتاج تحديد المنتج
    if intent in {"price_inquiry", "place_order"} and not matches:
        near = [p["name"] for p in products[:3]]
        reply_llm = llm_reply("clarify_product", {
            "user_message": req.message,
            "suggestions": near,
            "note": "الرجاء تحديد المنتج بالاسم أو الكود."
        })
        reply = reply_llm or kw_clarify(products)
        return ChatResponse(reply=reply, intent="clarify_product", entities={"qty": qty})

    # أكثر من خيار → نطلب تحديد
    if len(matches) > 1:
        names = [p["name"] for p in matches]
        reply_llm = llm_reply("clarify_product_choices", {
            "user_message": req.message,
            "candidates": names,
            "note": "اختر واحد من الثلاثة."
        })
        reply = reply_llm or f"وضح أي واحد تقصد؟ الخيارات: { '، '.join(names) }"
        return ChatResponse(reply=reply, intent="clarify_product", entities={"qty": qty, "candidates": names})

    # الآن أكيد واحد
    product = matches[0]

    # استعلام سعر
    if intent == "price_inquiry":
        total = product["price"] * qty
        reply_llm = llm_reply("price_inquiry", {
            "product_name": product["name"], "sku": product["sku"],
            "unit_price": product["price"], "qty": qty, "total": total,
            "currency": CURRENCY
        })
        reply = reply_llm or kw_price_reply(product["name"], product["price"], qty)
        return ChatResponse(
            reply=reply,
            intent="price_inquiry",
            entities={
                "product": product["name"], "sku": product["sku"],
                "qty": qty, "unit_price": product["price"],
                "currency": CURRENCY, "total": total
            }
        )

    # إنشاء طلب وتمريره للباك إند الحقيقي (Slot Filling)
    if intent == "place_order":
        order_id = str(uuid.uuid4())[:8]
        total = product["price"] * qty
        customer = req.customer or {}
        name = (customer.get("name") or "").strip()
        phone = (customer.get("phone") or "").strip()
        address = (customer.get("address") or "").strip()

        if not name:
            reply_llm = llm_reply("ask_name", {"product_name": product["name"], "qty": qty, "total": total, "currency": CURRENCY})
            reply = reply_llm or kw_ask_name(product["name"], qty, total)
            return ChatResponse(reply=reply, intent="place_order",
                                entities={"need": "name", "product": product["name"], "qty": qty, "total": total})

        if not is_kw_phone(phone):
            reply_llm = llm_reply("ask_phone", {"name": name})
            reply = reply_llm or kw_ask_phone(name)
            return ChatResponse(reply=reply, intent="place_order",
                                entities={"need": "phone", "product": product["name"], "qty": qty, "total": total, "name": name})

        if not address:
            reply_llm = llm_reply("ask_address", {"name": name, "phone": phone})
            reply = reply_llm or kw_ask_address()
            return ChatResponse(reply=reply, intent="place_order",
                                entities={"need": "address", "product": product["name"], "qty": qty, "total": total, "name": name, "phone": phone})

        payload = {
            "order_id": order_id,
            "customer": {"name": name, "phone": phone, "address": address, **{k:v for k,v in customer.items() if k not in ("name","phone","address")}},
            "items": [{
                "sku": product["sku"],
                "name": product["name"],
                "qty": qty,
                "unit_price": product["price"],
                "currency": CURRENCY
            }],
            "total": total,
            "currency": CURRENCY,
            "source": "chatbot"
        }
        backend = await post_order_to_backend(payload)
        reply = kw_order_done(order_id, product["name"], qty, total, backend.get("ok", False))
        return ChatResponse(
            reply=reply,
            intent="place_order",
            entities=payload,
            order_id=order_id,
            backend_endpoint=backend.get("endpoint"),
            backend_response=backend.get("response"),
            backend_status=backend.get("status_code"),
        )

    # Fallback
    apology_llm = llm_reply("apology_fallback", {"hint": "اكتب اسم/كود المنتج والكمية. مثال: بجم آيفون 14؟"})
    fallback_reply = apology_llm or "سامحنا ما ضبط معانا نحدد طلبك. اكتب اسم/كود المنتج والكمية، مثال: «بجم آيفون؟»"
    return ChatResponse(reply=fallback_reply, intent="fallback", entities={})

# =============== Endpoint مباشر لإنشاء طلب (غير الشات) ===============
@app.post("/api/order")
async def create_order(order: OrderIn):
    # لو الأسعار/الأسماء مش مرسلة، نكمّلها من المنتجات (اختياري)
    try:
        products = await get_products()
        by_sku = {p["sku"]: p for p in products}
        for it in order.items:
            if (not it.unit_price or not it.name) and it.sku in by_sku:
                if not it.name: it.name = by_sku[it.sku]["name"]
                if not it.unit_price: it.unit_price = by_sku[it.sku]["price"]
    except Exception:
        pass

    total = 0.0
    for it in order.items:
        total += float(it.unit_price or 0) * max(1, int(it.qty))

    payload = {
        "order_id": str(uuid.uuid4())[:8],
        "customer": order.customer,
        "items": [it.dict() for it in order.items],
        "notes": order.notes,
        "extra": order.extra,
        "total": total,
        "currency": CURRENCY,
        "source": "api"
    }
    backend = await post_order_to_backend(payload)
    return {
        "ok": backend.get("ok"),
        "endpoint": backend.get("endpoint"),
        "status": backend.get("status_code"),
        "backend_response": backend.get("response"),
        "payload_sent": payload
    }

# =============== تشخيص بسيط (بدلاً من diag.py المنفصل) ===============
@app.get("/api/diag", response_class=PlainTextResponse)
async def diag():
    import sys
    lines = []
    lines.append(f"python: {sys.version}".strip())
    # باقات أساسية
    for name in ["fastapi","uvicorn","httpx","pydantic","google.generativeai"]:
        try:
            __import__(name.replace("-", "_"))
            state = "OK"
        except Exception as e:
            state = f"MISS ({e.__class__.__name__})"
        lines.append(f"pkg {name}: {state}")
    # متغيرات مهمة
    lines.append(f"ENV BASE_URL={BASE_URL}")
    lines.append(f"ENV PRODUCTS_PATH={PRODUCTS_PATH}")
    lines.append(f"ENV ORDER_POST_PATH={ORDER_POST_PATH}")
    lines.append(f"ENV AUTH_BEARER_TOKEN={'****' if AUTH_BEARER_TOKEN else 'None'}")
    lines.append(f"ENV GEMINI_API_KEY={'SET' if GEMINI_API_KEY else 'NOT_SET'}")
    # فحوصات API محلية
    base = ""
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            r = await client.get("http://localhost:8000/api/health")
            base += f"/api/health: {r.status_code} {str(r.text)[:120]}\n"
            r = await client.get("http://localhost:8000/api/products")
            base += f"/api/products: {r.status_code} {str(r.text)[:120]}"
    except Exception as e:
        base += f"ERR local fetch: {e}"
    lines.append(base)
    return "\n".join(lines)

# =============== واجهة HTML مدمجة ===============
INDEX_HTML = """<!doctype html>
<html lang="ar" dir="rtl">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>واجهة متجر الكويت – ملف واحد</title>
  <script>
    // Tailwind CDN (اختياري فقط للفونت/المسافات، دون استخدام @apply)
    // يمكنك إزالته إن رغبت؛ اعتمدنا CSS يدوي أدناه
  </script>
  <style>
    body{font-family: system-ui, -apple-system, Segoe UI, Roboto, Arial; background:#f5f5f5; color:#111}
    .wrap{max-width:1280px;margin:0 auto;padding:16px}
    .card{background:#fff;border-radius:1rem;box-shadow:0 4px 16px rgba(0,0,0,.06);padding:1rem}
    .btn{display:inline-flex;align-items:center;justify-content:center;gap:.5rem;border-radius:.75rem;padding:.5rem 1rem;cursor:pointer}
    .btn-primary{background:#2563eb;color:#fff}.btn-primary:hover{background:#1d4ed8}
    .btn-ghost{border:1px solid #e5e7eb;background:#fff}
    .chip{padding:.125rem .5rem;border-radius:.5rem;font-size:.75rem;background:#f3f4f6;color:#374151}
    .input{width:100%;border-radius:.75rem;border:1px solid #d1d5db;padding:.5rem .75rem}
    .input:focus{outline:2px solid #3b82f6;outline-offset:2px}
    .grid{display:grid;gap:1rem}
    .grid-3{grid-template-columns:1fr}
    @media(min-width:1024px){ .grid-3{grid-template-columns:2fr 1fr} }
    .sticky{position:sticky;top:0;background:rgba(255,255,255,.8);backdrop-filter:blur(8px);border-bottom:1px solid #e5e7eb;z-index:20}
    .row{display:flex;align-items:center;justify-content:space-between;gap:.5rem;padding:.5rem 0;border-bottom:1px solid #eee}
    .row:last-child{border-bottom:0}
    .muted{color:#6b7280}
    .danger{background:#fef2f2;color:#dc2626}
    .ok{background:#ecfdf5;color:#047857}
    .cart-row{display:flex;align-items:center;gap:.5rem;border:1px solid #eee;border-radius:.75rem;padding:.5rem}
  </style>
</head>
<body>
  <header class="sticky">
    <div class="wrap" style="display:flex;align-items:center;gap:.75rem;padding:.75rem 0">
      <span style="font-size:24px">🛍️</span>
      <h1 style="font-weight:700;font-size:18px">واجهة متجر الكويت (ملف واحد)</h1>
      <div style="margin-inline-start:auto;display:flex;gap:.5rem;font-size:12px">
        <span id="health-chip" class="chip">غير متصل</span>
        <span id="gemini-chip" class="chip" style="display:none">Gemini</span>
      </div>
    </div>
  </header>

  <main class="wrap grid grid-3">
    <!-- Chat -->
    <section class="card" style="height:70vh;display:flex;flex-direction:column">
      <div style="display:flex;align-items:center;gap:.5rem;margin-bottom:.75rem">
        <span style="font-size:20px">💬</span><h2 style="font-weight:600">الدردشة</h2>
      </div>
      <div id="chat-list" style="flex:1;overflow:auto;display:flex;flex-direction:column;gap:.5rem;padding-inline-end:.25rem">
        <div style="max-width:90%;padding:.75rem;border-radius:1rem;background:#f3f4f6">حيّاك.. جرّب الحين: اكتب "بجم آيفون؟"</div>
      </div>
      <div style="margin-top:.75rem;display:flex;gap:.5rem">
        <input id="chat-input" class="input" placeholder="اكتب سؤالك..." />
        <button id="chat-send" class="btn btn-primary">أرسل</button>
      </div>
    </section>

    <aside class="grid" style="height:70vh;overflow:auto">
      <!-- Products -->
      <div class="card">
        <div style="display:flex;align-items:center;gap:.5rem;margin-bottom:.75rem">
          <span style="font-size:20px">📦</span><h2 style="font-weight:600">المنتجات</h2>
        </div>
        <input id="prod-filter" class="input" placeholder="بحث عن منتج..." />
        <div id="products" style="max-height:16rem;overflow:auto"></div>
        <div id="products-empty" class="muted" style="text-align:center;padding:1rem;display:none">ما في منتجات حالياً.</div>
        <div id="products-loading" class="muted" style="text-align:center;padding:1rem;display:none">جاري التحميل...</div>
      </div>

      <!-- Cart -->
      <div class="card">
        <div style="display:flex;align-items:center;gap:.5rem;margin-bottom:.75rem">
          <span style="font-size:20px">🛒</span><h2 style="font-weight:600">السلة</h2>
        </div>
        <div id="cart-empty" class="muted" style="text-align:center;padding:1rem">سلتك فاضية.</div>
        <div id="cart-list" style="display:flex;flex-direction:column;gap:.75rem"></div>
        <div id="cart-total" style="display:none;align-items:center;justify-content:space-between;border-top:1px solid #eee;padding-top:.5rem;margin-top:.5rem">
          <div class="muted" style="font-size:12px">الإجمالي</div>
          <div id="total-text" style="font-weight:700">0.000 KWD</div>
        </div>
        <button id="checkout-btn" class="btn" style="width:100%;background:#059669;color:#fff;display:none">إتمام الطلب</button>
      </div>

      <!-- Settings -->
      <div class="card">
        <div style="display:flex;align-items:center;gap:.5rem;margin-bottom:.75rem">
          <span style="font-size:20px">⚙️</span><h2 style="font-weight:600">الإعدادات</h2>
        </div>
        <label class="muted" style="font-size:12px">رابط الـ Backend</label>
        <input id="api-base" class="input" placeholder="http://localhost:8000" />
        <div class="grid">
          <div>
            <label class="muted" style="font-size:12px">اسمك</label>
            <input id="cust-name" class="input" />
          </div>
          <div>
            <label class="muted" style="font-size:12px">موبايلك</label>
            <input id="cust-phone" class="input" placeholder="6xxxxxxx / 5xxxxxxx / 9xxxxxxx" />
          </div>
          <div>
            <label class="muted" style="font-size:12px">العنوان</label>
            <textarea id="cust-addr" class="input" rows="2"></textarea>
          </div>
        </div>
      </div>
    </aside>
  </main>

  <!-- Checkout Modal -->
  <div id="checkout-modal" style="position:fixed;inset:0;background:rgba(0,0,0,.3);display:none;align-items:center;justify-content:center;padding:1rem;z-index:30">
    <div style="background:#fff;border-radius:1rem;box-shadow:0 10px 30px rgba(0,0,0,.2);width:100%;max-width:560px;padding:1.25rem">
      <h3 style="font-weight:600;margin-bottom:.75rem">إتمام الطلب</h3>
      <div class="grid">
        <div>
          <label class="muted" style="font-size:12px">اسمك</label>
          <input id="co-name" class="input" />
        </div>
        <div>
          <label class="muted" style="font-size:12px">موبايلك</label>
          <input id="co-phone" class="input" placeholder="6xxxxxxx / 5xxxxxxx / 9xxxxxxx" />
        </div>
        <div>
          <label class="muted" style="font-size:12px">العنوان</label>
          <textarea id="co-addr" class="input" rows="3"></textarea>
        </div>
      </div>
      <div style="display:flex;align-items:center;justify-content:space-between;margin-top:1rem">
        <div class="muted" style="font-size:12px">الإجمالي</div>
        <div id="co-total" style="font-weight:700">0.000 KWD</div>
      </div>
      <div style="display:flex;gap:.5rem;margin-top:1rem">
        <button id="co-cancel" class="btn btn-ghost" style="flex:1">إلغاء</button>
        <button id="co-confirm" class="btn" style="flex:1;background:#059669;color:#fff">تأكيد</button>
      </div>
      <div id="co-hint" class="danger" style="font-size:12px;margin-top:.5rem;display:none">تأكد من رقمك: 8 أرقام ويبدأ بـ 5 أو 6 أو 9</div>
    </div>
  </div>

  <!-- Toast -->
  <div id="toast" style="position:fixed;bottom:1rem;left:50%;transform:translateX(-50%);z-index:40;display:none">
    <div id="toast-box" style="border-radius:.75rem;box-shadow:0 10px 30px rgba(0,0,0,.2);padding:.5rem 1rem;color:#fff"></div>
  </div>

  <footer style="padding:1.5rem 0;text-align:center;font-size:12px;color:#6b7280">واجهة تجريبية — مربوطة على /api/* لنفس الخادم</footer>

  <script>
    // ====== State ======
    const state = {
      apiBase: localStorage.getItem('apiBase') || window.location.origin,
      sessionId: localStorage.getItem('sessionId') || (Math.random().toString(16).slice(2,10)),
      name: localStorage.getItem('cust_name') || '',
      phone: localStorage.getItem('cust_phone') || '',
      addr: localStorage.getItem('cust_addr') || '',
      products: [],
      currency: 'KWD',
      cart: [],
    };

    // ====== DOM ======
    const elApiBase = document.getElementById('api-base');
    const elHealthChip = document.getElementById('health-chip');
    const elGeminiChip = document.getElementById('gemini-chip');
    const elProducts = document.getElementById('products');
    const elProductsEmpty = document.getElementById('products-empty');
    const elProductsLoading = document.getElementById('products-loading');

    const elChatList = document.getElementById('chat-list');
    const elChatInput = document.getElementById('chat-input');
    const elChatSend = document.getElementById('chat-send');

    const elCartEmpty = document.getElementById('cart-empty');
    const elCartList = document.getElementById('cart-list');
    const elCartTotal = document.getElementById('cart-total');
    const elTotalText = document.getElementById('total-text');
    const elCheckoutBtn = document.getElementById('checkout-btn');

    const elName = document.getElementById('cust-name');
    const elPhone = document.getElementById('cust-phone');
    const elAddr = document.getElementById('cust-addr');

    const elModal = document.getElementById('checkout-modal');
    const elCoName = document.getElementById('co-name');
    const elCoPhone = document.getElementById('co-phone');
    const elCoAddr = document.getElementById('co-addr');
    const elCoTotal = document.getElementById('co-total');
    const elCoCancel = document.getElementById('co-cancel');
    const elCoConfirm = document.getElementById('co-confirm');
    const elCoHint = document.getElementById('co-hint');

    const elToast = document.getElementById('toast');
    const elToastBox = document.getElementById('toast-box');

    // ====== Utils ======
    const fmt = (v) => new Intl.NumberFormat('ar-KW', {minimumFractionDigits:3, maximumFractionDigits:3}).format(v) + ' ' + (state.currency || 'KWD');
    const isKwPhone = (v) => {
      const d = (v||'').replace(/\\D+/g, '');
      const x = d.startsWith('965') ? d.slice(3) : d;
      return x.length === 8 && ['5','6','9'].includes(x[0]);
    };
    const toast = (msg, ok=true) => {
      elToastBox.textContent = msg;
      elToastBox.style.background = ok ? '#059669' : '#dc2626';
      elToast.style.display = 'block';
      setTimeout(()=> elToast.style.display='none', 2200);
    };
    const api = (p) => (state.apiBase.replace(/\\/$/, '') + p);

    // ====== Persistence bindings ======
    elApiBase.value = state.apiBase;
    elApiBase.addEventListener('change', () => {
      state.apiBase = elApiBase.value.trim() || window.location.origin;
      localStorage.setItem('apiBase', state.apiBase);
      loadHealth(); loadProducts();
    });

    elName.value = state.name; elPhone.value = state.phone; elAddr.value = state.addr;
    ['input','change'].forEach(ev => {
      elName.addEventListener(ev, ()=>{ state.name = elName.value; localStorage.setItem('cust_name', state.name); });
      elPhone.addEventListener(ev, ()=>{ state.phone = elPhone.value; localStorage.setItem('cust_phone', state.phone); });
      elAddr.addEventListener(ev, ()=>{ state.addr = elAddr.value; localStorage.setItem('cust_addr', state.addr); });
    });

    // ====== Health & Products ======
    async function loadHealth(){
      try{
        const r = await fetch(api('/api/health'));
        const j = await r.json();
        elHealthChip.textContent = j.ok ? 'متصل' : 'غير متصل';
        elHealthChip.className = 'chip ' + (j.ok ? 'ok' : '');
        if (typeof j.gemini !== 'undefined'){
          elGeminiChip.style.display = 'inline-block';
          elGeminiChip.textContent = j.gemini ? 'Gemini On' : 'Gemini Off';
          elGeminiChip.className = 'chip ' + (j.gemini ? 'ok' : '');
        }
      }catch(e){
        elHealthChip.textContent = 'غير متصل';
        elHealthChip.className = 'chip';
      }
    }

    async function loadProducts(){
      elProducts.innerHTML = '';
      elProductsLoading.style.display = 'block';
      elProductsEmpty.style.display = 'none';
      try{
        const r = await fetch(api('/api/products'));
        const list = await r.json();
        state.products = Array.isArray(list) ? list : [];
        state.currency = state.products[0]?.currency || 'KWD';
        renderProducts();
      }catch(e){
        state.products = [];
        renderProducts();
      }finally{
        elProductsLoading.style.display = 'none';
      }
    }

    function renderProducts(){
      const q = (document.getElementById('prod-filter').value||'').trim().toLowerCase();
      const arr = state.products.filter(p => !q || p.name.toLowerCase().includes(q) || p.sku.toLowerCase().includes(q));
      elProducts.innerHTML = '';
      if(!arr.length){ elProductsEmpty.style.display='block'; return; }
      elProductsEmpty.style.display='none';
      for(const p of arr){
        const row = document.createElement('div');
        row.className = 'row';
        row.innerHTML = \`
          <div>
            <div style="font-weight:600">\${p.name}</div>
            <div class="muted" style="font-size:12px">\${p.sku}</div>
          </div>
          <div style="text-align:right">
            <div style="font-weight:700;font-size:14px">\${fmt(p.price)}</div>
            <button class="btn" style="margin-top:.25rem;background:#111;color:#fff">أضف للسلة</button>
          </div>
        \`;
        row.querySelector('button').addEventListener('click', ()=> addToCart(p, 1));
        elProducts.appendChild(row);
      }
    }
    document.getElementById('prod-filter').addEventListener('input', renderProducts);

    // ====== Cart ======
    function recalc(){
      const total = state.cart.reduce((s,it)=> s + it.unit_price * it.qty, 0);
      if(state.cart.length){
        elCartEmpty.style.display='none';
        elCartTotal.style.display='flex';
        elCheckoutBtn.style.display='block';
        elTotalText.textContent = fmt(total);
      }else{
        elCartEmpty.style.display='block';
        elCartTotal.style.display='none';
        elCheckoutBtn.style.display='none';
        elCartList.innerHTML = '';
      }
    }
    function renderCart(){
      elCartList.innerHTML = '';
      for(const it of state.cart){
        const row = document.createElement('div');
        row.className = 'cart-row';
        row.innerHTML = \`
          <div style="min-width:0">
            <div style="font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">\${it.name}</div>
            <div class="muted" style="font-size:12px">\${it.sku}</div>
            <div class="muted" style="font-size:12px;margin-top:.25rem">\${fmt(it.unit_price)}</div>
          </div>
          <div style="display:flex;align-items:center;gap:.25rem">
            <button class="btn-ghost" data-act="-1">➖</button>
            <span style="width:2rem;text-align:center">\${it.qty}</span>
            <button class="btn-ghost" data-act="1">➕</button>
          </div>
          <div style="font-weight:700;width:7rem;text-align:right">\${fmt(it.qty * it.unit_price)}</div>
          <button class="btn-ghost danger" data-del>حذف</button>
        \`;
        row.querySelector('[data-act="-1"]').addEventListener('click', ()=> updateQty(it.sku, -1));
        row.querySelector('[data-act="1"]').addEventListener('click', ()=> updateQty(it.sku, 1));
        row.querySelector('[data-del]').addEventListener('click', ()=> removeItem(it.sku));
        elCartList.appendChild(row);
      }
      recalc();
    }
    function addToCart(p, qty){
      qty = Number(qty||1)||1;
      const i = state.cart.findIndex(x=> x.sku===p.sku);
      if(i>=0){ state.cart[i].qty += qty; }
      else { state.cart.push({ sku:p.sku, name:p.name, qty, unit_price:Number(p.price) }); }
      renderCart(); toast('تمت الإضافة: ' + p.name, true);
    }
    function updateQty(sku, delta){
      state.cart = state.cart.map(it => it.sku===sku? {...it, qty: Math.max(1, it.qty + delta)} : it);
      renderCart();
    }
    function removeItem(sku){
      state.cart = state.cart.filter(it => it.sku!==sku);
      renderCart();
    }

    // ====== Chat ======
    function pushMsg(role, text){
      const b = document.createElement('div');
      b.style.maxWidth='90%'; b.style.padding='.75rem'; b.style.borderRadius='1rem';
      if(role==='user'){ b.style.background='#2563eb'; b.style.color='#fff'; b.style.marginInlineStart='auto'; }
      else{ b.style.background='#f3f4f6'; b.style.color='#111'; }
      b.textContent = text;
      elChatList.appendChild(b);
      elChatList.scrollTop = elChatList.scrollHeight;
    }
    async function sendChat(){
      const msg = (elChatInput.value||'').trim();
      if(!msg) return;
      pushMsg('user', msg);
      elChatInput.value = '';
      try{
        const body = { message: msg, session_id: state.sessionId, customer: { name: state.name, phone: state.phone, address: state.addr } };
        const r = await fetch(api('/api/chat'), { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)});
        const j = await r.json();
        pushMsg('assistant', j.reply || '');
        const ent = j?.entities||{};
        if (ent.sku && ent.product && (ent.unit_price || ent.unitPrice)){
          const unit = Number(ent.unit_price ?? ent.unitPrice);
          const qty = Number(ent.qty||1) || 1;
          addToCart({ sku: ent.sku, name: ent.product, price: unit }, qty);
        }
      }catch(e){
        pushMsg('assistant', 'سامحنا، صار عندنا مشكلة بالاتصال. جرّب بعد شوي أو تأكد من السيرفر.');
      }
    }
    elChatSend.addEventListener('click', sendChat);
    elChatInput.addEventListener('keydown', (e)=>{ if(e.key==='Enter'){ sendChat(); }});

    // ====== Checkout ======
    document.getElementById('checkout-btn').addEventListener('click', ()=>{
      if(!state.cart.length){ return; }
      elCoName.value = state.name; elCoPhone.value = state.phone; elCoAddr.value = state.addr;
      const total = state.cart.reduce((s,it)=> s + it.unit_price*it.qty, 0);
      elCoTotal.textContent = fmt(total);
      elCoHint.style.display='none';
      elModal.style.display='flex';
    });
    elCoCancel.addEventListener('click', ()=>{ elModal.style.display='none'; });

    elCoConfirm.addEventListener('click', async ()=>{
      const name = elCoName.value.trim();
      const phone = elCoPhone.value.trim();
      const addr = elCoAddr.value.trim();
      const d = phone.replace(/\\D+/g,''); const x = d.startsWith('965')? d.slice(3): d;
      if(!name || !addr || !(x.length===8 && ['5','6','9'].includes(x[0]))){
        elCoHint.style.display='block'; return;
      }
      try{
        const body = { customer: { name, phone, address: addr }, items: state.cart.map(c=>({ sku:c.sku, qty:c.qty })), notes:'from-single-file', extra:{ ui:'single-html' } };
        const r = await fetch(api('/api/order'), { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)});
        const j = await r.json();
        const orderId = (j?.payload_sent?.order_id) || j?.order_id || '-';
        toast('تم إنشاء طلبك #' + orderId, true);
        state.cart = []; renderCart();
        state.name = name; state.phone = phone; state.addr = addr;
        localStorage.setItem('cust_name', name);
        localStorage.setItem('cust_phone', phone);
        localStorage.setItem('cust_addr', addr);
        elModal.style.display='none';
      }catch(e){
        toast('تعذر إنشاء الطلب، حاول مرة ثانية.', false);
      }
    });

    // ====== Init ======
    async function boot(){
      await loadHealth();
      await loadProducts();
    }
    boot();
  </script>
</body>
</html>
"""

@app.get("/", response_class=HTMLResponse)
async def index():
    return HTMLResponse(INDEX_HTML)
