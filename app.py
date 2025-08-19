import os, re, uuid
from typing import Optional, List, Dict, Any
from difflib import get_close_matches

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# ================== الإعدادات (تقدر تغيّرها هنا أو عبر متغيّرات البيئة) ==================
BASE_URL          = os.getenv("BASE_URL", "http://139.162.157.46:5035/Analytics").rstrip("/")
PRODUCTS_PATH     = os.getenv("PRODUCTS_PATH", "GetProducts").strip("/")
ORDERS_LIST_PATH  = os.getenv("ORDERS_LIST_PATH", "GetOrders").strip("/")
CUSTOMERS_PATH    = os.getenv("CUSTOMERS_PATH", "GetCustomers").strip("/")
ORDER_POST_PATH   = os.getenv("ORDER_POST_PATH", "AddOrder").strip("/")   # مسار إنشاء الطلب الحقيقي
AUTH_BEARER_TOKEN = os.getenv("AUTH_BEARER_TOKEN", "").strip()            # اختياري Bearer
BASIC_USER        = os.getenv("BASIC_USER", "").strip()                   # اختياري Basic
BASIC_PASS        = os.getenv("BASIC_PASS", "").strip()
CURRENCY          = os.getenv("CURRENCY", "KWD")
MAX_PAGES         = int(os.getenv("MAX_PAGES", "50"))

TIMEOUT = httpx.Timeout(15.0, connect=6.0)

def auth_headers() -> Dict[str, str]:
    h = {}
    if AUTH_BEARER_TOKEN:
        h["Authorization"] = f"Bearer {AUTH_BEARER_TOKEN}"
    return h

# ================== FastAPI ==================
app = FastAPI(title="Kuwait Store Chatbot & Order Proxy")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], allow_credentials=True,
    allow_methods=["*"], allow_headers=["*"],
)

# ================== نماذج ==================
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

# ================== أدوات مساعدة ==================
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
    return {"sku": sku, "name": str(name), "price": price, "currency": CURRENCY}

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

async def fetch_all_products() -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        for i in range(1, MAX_PAGES + 1):
            page = await fetch_page(client, PRODUCTS_PATH, i)
            if not page: break
            items.extend(page)
            if len(page) < 5: break
    mapped = []
    for rec in items:
        m = map_product(rec)
        if m: mapped.append(m)
    uniq = {}
    for p in mapped:
        uniq[(p["sku"], p["name"])] = p
    return list(uniq.values())

def find_product(query: str, products: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    q = normalize(query)
    # SKU
    for p in products:
        if p["sku"].lower() in q: return p
    # اسم جزئي
    toks = [t for t in q.split() if t]
    for p in products:
        name_l = p["name"].lower()
        if name_l in q or any(tok in name_l for tok in toks):
            return p
    # تقريبية
    names = [p["name"] for p in products]
    close = get_close_matches(query, names, n=1, cutoff=0.55)
    if close:
        return next((p for p in products if p["name"] == close[0]), None)
    return None

def money(v: float) -> str:
    return f"{v:,.3f} {CURRENCY}".replace(",", "٬")

# ============== تمرير الطلب للباك إند الحقيقي ==============
async def post_order_to_backend(payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    يرسل الطلب إلى endpoint الخلفية المحدد ويرجع:
    {status_code, ok, endpoint, response}
    """
    url = f"{BASE_URL}/{ORDER_POST_PATH}"
    auth = None
    if BASIC_USER and BASIC_PASS:  # Basic Auth اختياري
        auth = (BASIC_USER, BASIC_PASS)
    async with httpx.AsyncClient(timeout=TIMEOUT, auth=auth) as client:
        r = await client.post(url, json=payload, headers=auth_headers())
        try:
            content = r.json()
        except Exception:
            content = r.text
        return {"status_code": r.status_code, "ok": r.status_code < 300, "endpoint": url, "response": content}

# ================== Endpoints عامة ==================
@app.get("/api/health")
async def health():
    return {"ok": True, "base": BASE_URL}

@app.get("/api/products", response_model=List[ProductOut])
async def list_products():
    prods = await fetch_all_products()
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

# ================== شات بوت ==================
@app.post("/api/chat", response_model=ChatResponse)
async def chat(req: ChatRequest):
    intent = detect_intent(req.message)
    qty = max(1, extract_qty(req.message))

    try:
        products = await fetch_all_products()
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"Backend unreachable: {e}")

    product = find_product(req.message, products)

    # محتاج تحديد المنتج
    if intent in {"price_inquiry", "place_order"} and not product:
        names = "، ".join([p["name"] for p in products[:10]])
        more = " ..." if len(products) > 10 else ""
        return ChatResponse(
            reply=f"ما حددت المنتج. من منتجاتنا: {names}{more}\nاكتب اسم/كود المنتج لو تكرمت.",
            intent="clarify_product",
            entities={"qty": qty}
        )

    # استعلام سعر
    if intent == "price_inquiry" and product:
        total = product["price"] * qty
        reply = f"سعر **{product['name']}** هو {money(product['price'])} للقطعة."
        if qty > 1:
            reply += f"\nالكمية المطلوبة: {qty} → الإجمالي: {money(total)}."
        return ChatResponse(
            reply=reply,
            intent="price_inquiry",
            entities={"product": product["name"], "sku": product["sku"], "qty": qty, "unit_price": product["price"], "currency": CURRENCY, "total": total}
        )

    # إنشاء طلب وتمريره للباك إند الحقيقي
    if intent == "place_order" and product:
        order_id = str(uuid.uuid4())[:8]
        total = product["price"] * qty
        payload = {
            "order_id": order_id,
            "customer": req.customer or {},      # مرر بيانات العميل لو موجودة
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

        note = "تم تمرير الطلب للنظام الداخلي." if backend.get("ok") else "حاولنا نمرر الطلب لكن الباك إند رجّع خطأ."
        reply = (
            f"تم إنشاء طلبك #{order_id} لـ {qty} × {product['name']}.\n"
            f"الإجمالي: {money(total)} — {note}"
        )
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
    return ChatResponse(
        reply="أقدر أفيدك بالأسعار أو تنفيذ طلب. اكتب اسم/كود المنتج والكمية.",
        intent="fallback",
        entities={}
    )

# ================== Endpoint مباشر لإنشاء طلب (غير الشات) ==================
@app.post("/api/order")
async def create_order(order: OrderIn):
    """
    Endpoint مباشر يستقبل الطلب (بدون لغة طبيعية) ويمرره للباك إند.
    """
    # لو الأسعار/الأسماء مش مرسلة، نكمّلها من المنتجات (اختياري)
    try:
        products = await fetch_all_products()
        by_sku = {p["sku"]: p for p in products}
        for it in order.items:
            if (not it.unit_price or not it.name) and it.sku in by_sku:
                if not it.name: it.name = by_sku[it.sku]["name"]
                if not it.unit_price: it.unit_price = by_sku[it.sku]["price"]
    except Exception:
        pass

    total = 0.0
    for it in order.items:
        total += (it.unit_price or 0) * max(1, it.qty)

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
