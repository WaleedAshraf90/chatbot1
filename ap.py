import os, re, uuid
from typing import Optional, List, Dict, Any
from difflib import get_close_matches, SequenceMatcher
from time import monotonic

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

# ================== الإعدادات ==================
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
CACHE_TTL         = int(os.getenv("PRODUCTS_TTL_SECONDS", "180"))
DEBUG             = os.getenv("DEBUG", "0") == "1"

# CORS وفق البيئة
_raw_origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
ALLOW_ALL = len(_raw_origins) == 0

TIMEOUT = httpx.Timeout(15.0, connect=6.0)

ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
PRICE_WORDS = {"سعر","جم","بجم","بكم","بكام","كم","ثمن","price","cost","فلوس","قيمة","شكثر","كم سعر","سعره","بشحال"}
ORDER_WORDS = {"اطلب","طلب","أطلب","ابي","ابي اطلب","ابي اشتري","اشتري","شراء","order","ابغي","ابغى","عايز","عيز","حجز","أبي أحجز","ابي احجز","وصل","وصّل"}

# ================== دوال مساعدة ==================
def auth_headers() -> Dict[str, str]:
    h: Dict[str, str] = {}
    if AUTH_BEARER_TOKEN:
        h["Authorization"] = f"Bearer {AUTH_BEARER_TOKEN}"
    return h

def make_client() -> httpx.AsyncClient:
    auth = (BASIC_USER, BASIC_PASS) if BASIC_USER and BASIC_PASS else None
    return httpx.AsyncClient(timeout=TIMEOUT, auth=auth, headers=auth_headers())

# ================== FastAPI ==================
app = FastAPI(title="Kuwait Store Chatbot & Order Proxy")

# CORS آمن
app.add_middleware(
    CORSMiddleware,
    allow_origins=_raw_origins if not ALLOW_ALL else ["*"],
    allow_credentials=False if ALLOW_ALL else True,  # لا يجوز credentials مع "*"
    allow_methods=["*"],
    allow_headers=["*"],
)

# واجهة ويب تجريبية جاهزة على "/" (لا تحتاج ملفات خارجية)
HTML_UI = r"""<!DOCTYPE html>
<html lang=\"ar\" dir=\"rtl\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>شات المتجر</title>
<style>body{font-family:system-ui,-apple-system,Segoe UI,Tahoma,Arial;background:#f6f7f9;margin:0}.wrap{max-width:760px;margin:24px auto;background:#fff;border-radius:16px;box-shadow:0 10px 30px rgba(0,0,0,.06);overflow:hidden}
header{padding:18px 22px;border-bottom:1px solid #eee;display:flex;align-items:center;gap:10px}header h1{font-size:18px;margin:0}.cfg{font-size:12px;color:#666;margin-inline-start:auto;display:flex;gap:8px;align-items:center}.cfg input{width:150px}
#log{padding:18px 22px;height:60vh;overflow:auto}.msg{margin:8px 0;padding:10px 14px;border-radius:12px;max-width:85%;line-height:1.6;white-space:pre-wrap}.me{background:#e9f3ff;margin-inline-start:auto}.bot{background:#f1f1f1}
form{display:flex;gap:8px;padding:10px;border-top:1px solid #eee}form input[type=text]{flex:1;padding:12px;border:1px solid #ddd;border-radius:10px;font-size:16px}form button{padding:12px 16px;border:0;border-radius:10px;background:#0d6efd;color:#fff;font-weight:600;cursor:pointer}
.small{font-size:12px;color:#666}
</style></head><body>
<div class=\"wrap\"><header><h1>شات المتجر</h1><div class=\"cfg\">API:<input id=\"api\" value=\"/\"/>Session:<input id=\"sid\"/></div></header>
<div id=\"log\"></div>
<form id=\"f\"><input id=\"inp\" type=\"text\" placeholder=\"اكتب سؤالك: بكم آيفون؟ أو: أبي أطلب سماعات 2\" autocomplete=\"off\"/><button>إرسال</button></form>
<div class=\"small\" style=\"padding:0 18px 18px 18px;\">واجهة تجريبية تتواصل مع <code>/api/chat</code>.</div></div>
<script>
const log=document.getElementById('log');const api=document.getElementById('api');const sid=document.getElementById('sid');const f=document.getElementById('f');const inp=document.getElementById('inp');
function rid(n=8){return[...crypto.getRandomValues(new Uint8Array(n))].map(x=>x.toString(16).padStart(2,'0')).join('').slice(0,n)}sid.value=rid();
function add(role,text){const el=document.createElement('div');el.className='msg '+(role==='me'?'me':'bot');el.textContent=text;log.appendChild(el);log.scrollTop=log.scrollHeight}
async function callChat(message){const base=api.value.replace(/\/+$/,'');const url=(base==='/'?'':base)+'/api/chat';const body={message,session_id:sid.value};
 try{const res=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),credentials:'omit'});
 if(!res.ok){add('bot','خطأ من الخادم: '+res.status+' '+res.statusText);return}
 const data=await res.json();add('bot',data.reply||'(بدون رد)');console.log('entities:',data.entities)}catch(e){add('bot','تعذّر الاتصال: '+e.message)} }
 f.addEventListener('submit',e=>{e.preventDefault();const t=inp.value.trim();if(!t)return;add('me',t);inp.value='';callChat(t)});
add('bot','هلا! اسأل عن الأسعار أو اطلب منتجك. مثال: \"بكم سماعات ابل؟\" أو \"ابي اطلب آيفون 15 برو 2\"');
</script></body></html>"""

@app.get("/", response_class=HTMLResponse)
async def home_page():
    return HTMLResponse(content=HTML_UI)

# اختياري: مجلد ثابت لو حبيت تضع ملفاتك فيه
if os.path.isdir("web"):
    app.mount("/web", StaticFiles(directory="web", html=True), name="web")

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

# ================== أدوات مساعدة (لهجة/منطق) ==================

def normalize(text: str) -> str:
    t = text.strip().lower().translate(ARABIC_DIGITS)
    t = re.sub(r"[^\w\s\u0600-\u06FF]", " ", t)
    return re.sub(r"\s+", " ", t)

def to_float_price(v: Any) -> Optional[float]:
    s = str(v).strip()
    s = s.translate(ARABIC_DIGITS)  # أرقام عربية إلى إنجليزية
    s = s.replace("٬", "").replace("،", "").replace(",", "")
    s = s.replace("٫", ".")
    try:
        return float(s)
    except Exception:
        return None

def extract_qty(text: str) -> int:
    t = normalize(text)
    m = re.search(r"(\d+)", t)
    if m:
        try:
            return max(1, int(m.group(1)))
        except Exception:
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
        if k in d and d[k] not in (None, ""):
            return d[k]
        for key in d.keys():
            if key.lower() == k.lower() and d[key] not in (None, ""):
                return d[key]
    return None

def map_product(rec: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    name = pick(rec, ["name","Name","productName","ProductName","title","Title","arabicName","ArabicName"])
    price = pick(rec, ["price","Price","unitPrice","UnitPrice","salePrice","SalePrice"])
    sku   = pick(rec, ["sku","SKU","Sku","productCode","ProductCode","code","Code","id","Id","ProductId"])
    if name is None or price is None:
        return None
    price_f = to_float_price(price)
    if price_f is None:
        return None
    sku = str(sku) if sku is not None else str(name)
    return {"sku": sku, "name": str(name), "price": price_f, "currency": CURRENCY}

async def fetch_page(client: httpx.AsyncClient, path: str, page_index: int) -> List[Dict[str, Any]]:
    url = f"{BASE_URL}/{path}"
    r = await client.get(url, params={"pageIndex": page_index})
    r.raise_for_status()
    data = r.json()
    if isinstance(data, list):
        return data
    for key in ["items","data","results","Records","records"]:
        if isinstance(data, dict) and key in data and isinstance(data[key], list):
            return data[key]
    if isinstance(data, dict):
        for v in data.values():
            if isinstance(v, list):
                return v
    return []

async def fetch_all_products() -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    async with make_client() as client:
        for i in range(1, MAX_PAGES + 1):
            page = await fetch_page(client, PRODUCTS_PATH, i)
            if not page:
                break
            items.extend(page)
            if len(page) < 5:
                break
    mapped: List[Dict[str, Any]] = []
    for rec in items:
        m = map_product(rec)
        if m:
            mapped.append(m)
    uniq: Dict[Any, Dict[str, Any]] = {}
    for p in mapped:
        uniq[(p["sku"], p["name"]) ] = p
    return list(uniq.values())

_PRODUCTS_CACHE: Dict[str, Any] = {"ts": 0.0, "items": []}
async def fetch_all_products_cached() -> List[Dict[str, Any]]:
    if _PRODUCTS_CACHE["items"] and (monotonic() - _PRODUCTS_CACHE["ts"] < CACHE_TTL):
        return _PRODUCTS_CACHE["items"]
    items = await fetch_all_products()
    _PRODUCTS_CACHE["items"] = items
    _PRODUCTS_CACHE["ts"] = monotonic()
    return items

# اختيار منتج بتحسين بسيط عبر سكور
def find_product(query: str, products: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    q = normalize(query)
    best = None
    best_score = -1
    toks = set(q.split())
    for p in products:
        name_l = p["name"].lower()
        score = 0
        if p["sku"].lower() in q:
            score += 100
        score += sum(3 for t in toks if t and t in name_l)
        score += int(SequenceMatcher(None, q, name_l).ratio() * 10)
        if score > best_score:
            best_score, best = score, p
    return best

# تنسيقات

def money(v: float) -> str:
    return f"{v:,.3f} {CURRENCY}".replace(",", "٬")

# ----- لهجة كويتية / دوال صياغة -----

def is_kw_phone(phone: str) -> bool:
    if not phone:
        return False
    digits = re.sub(r"\D+", "", phone)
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

# ============== تمرير الطلب للباك إند الحقيقي ==============
async def post_order_to_backend(payload: Dict[str, Any]) -> Dict[str, Any]:
    url = f"{BASE_URL}/{ORDER_POST_PATH}"
    async with make_client() as client:
        r = await client.post(url, json=payload)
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
    try:
        prods = await fetch_all_products_cached()
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"Backend unreachable: {e}")
    return [ProductOut(**p) for p in prods]

@app.get("/api/orders/raw")
async def list_orders_raw(pageIndex: int = 1):
    url = f"{BASE_URL}/{ORDERS_LIST_PATH}"
    async with make_client() as client:
        r = await client.get(url, params={"pageIndex": pageIndex})
        r.raise_for_status()
        return r.json()

@app.get("/api/customers/raw")
async def list_customers_raw(pageIndex: int = 1):
    url = f"{BASE_URL}/{CUSTOMERS_PATH}"
    async with make_client() as client:
        r = await client.get(url, params={"pageIndex": pageIndex})
        r.raise_for_status()
        return r.json()

# ================== شات بوت ==================
@app.post("/api/chat", response_model=ChatResponse)
async def chat(req: ChatRequest):
    intent = detect_intent(req.message)
    qty = max(1, extract_qty(req.message))

    try:
        products = await fetch_all_products_cached()
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"Backend unreachable: {e}")

    product = find_product(req.message, products)

    # محتاج تحديد المنتج
    if intent in {"price_inquiry", "place_order"} and not product:
        return ChatResponse(
            reply=kw_clarify(products),
            intent="clarify_product",
            entities={"qty": qty}
        )

    # استعلام سعر
    if intent == "price_inquiry" and product:
        reply = kw_price_reply(product["name"], product["price"], qty)
        total = product["price"] * qty
        return ChatResponse(
            reply=reply,
            intent="price_inquiry",
            entities={
                "product": product["name"], "sku": product["sku"],
                "qty": qty, "unit_price": product["price"],
                "currency": CURRENCY, "total": total
            }
        )

    # إنشاء طلب وتمريره للباك إند الحقيقي (مع تعبئة بيانات العميل خطوة-ب-خطوة)
    if intent == "place_order" and product:
        total = product["price"] * qty
        customer = req.customer or {}
        name = (customer.get("name") or "").strip()
        phone = (customer.get("phone") or "").strip()
        address = (customer.get("address") or "").strip()

        # Slot filling قبل إرسال الطلب الحقيقي
        if not name:
            return ChatResponse(
                reply=kw_ask_name(product["name"], qty, total),
                intent="place_order",
                entities={"need": "name", "product": product["name"], "qty": qty, "total": total}
            )
        if not is_kw_phone(phone):
            return ChatResponse(
                reply=kw_ask_phone(name),
                intent="place_order",
                entities={"need": "phone", "product": product["name"], "qty": qty, "total": total, "name": name}
            )
        if not address:
            return ChatResponse(
                reply=kw_ask_address(),
                intent="place_order",
                entities={"need": "address", "product": product["name"], "qty": qty, "total": total, "name": name, "phone": phone}
            )

        # كل البيانات جاهزة الآن → ننشئ رقم الطلب ثم نرسل
        order_id = str(uuid.uuid4())[:8]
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
            backend_response=backend.get("response") if DEBUG else None,
            backend_status=backend.get("status_code"),
        )

    # Fallback
    return ChatResponse(
        reply="حياك! أساعدك بالأسعار والطلبات. اكتب اسم/كود المنتج والكمية، أو قل: «بجم آيفون؟»",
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
        products = await fetch_all_products_cached()
        by_sku = {p["sku"]: p for p in products}
        for it in order.items:
            if (not it.unit_price or not it.name) and it.sku in by_sku:
                if not it.name:
                    it.name = by_sku[it.sku]["name"]
                if not it.unit_price:
                    it.unit_price = by_sku[it.sku]["price"]
    except Exception:
        pass

    total = 0.0
    for it in order.items:
        total += (it.unit_price or 0) * max(1, it.qty)

    payload = {
        "order_id": str(uuid.uuid4())[:8],
        "customer": order.customer,
        "items": [it.model_dump() for it in order.items],  # Pydantic v2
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
        "backend_response": backend.get("response") if DEBUG else None,
        "payload_sent": payload if DEBUG else {"order_id": payload["order_id"], "total": payload["total"], "currency": payload["currency"]},
    }
