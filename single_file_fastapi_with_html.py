import os, re, uuid, json
from typing import Optional, List, Dict, Any
from difflib import get_close_matches

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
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

# مفاتيح/إعدادات Gemini (اختياري)
# ✅ تصحيح: نقرأ من متغير بيئة اسمه GEMINI_API_KEY بدل ما يكون النص نفسه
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

# محاولة استيراد Gemini؛ لو غير متاح ما يطيح السيرفر
try:
    import google.generativeai as genai
except Exception:
    genai = None


def auth_headers() -> Dict[str, str]:
    h = {}
    if AUTH_BEARER_TOKEN:
        h["Authorization"] = f"Bearer {AUTH_BEARER_TOKEN}"
    return h

# ================== Gemini Helpers ==================
def get_gemini_model():
    """
    يجهّز موديل Gemini باستخدام الـ system message.
    يرجّع None إذا ما كان فيه مفتاح أو الباكدج مو مركّب أو صار خطأ.
    """
    if not GEMINI_API_KEY or genai is None:
        return None
    try:
        genai.configure(api_key=GEMINI_API_KEY)
        return genai.GenerativeModel(
            GEMINI_MODEL,
            system_instruction=SYSTEM_MESSAGE
        )
    except Exception:
        return None


def llm_reply(kind: str, data: Dict[str, Any]) -> Optional[str]:
    """
    يطلب صياغة بلهجة كويتية من Gemini مع حواجز بسيطة.
    يرجّع None عند الفشل عشان نستعمل الردود المحلية.
    """
    model = get_gemini_model()
    if model is None:
        return None

    guardrails = (
        "الرد يكون بلهجة كويتية مهذّبة، مختصر وواضح.\n"
        "لا تخترع اسعار/منتجات. استخدم الاشياء المعطاة لك فقط.\n"
        "اذكر العملة كما هي بالمدخلات.\n"
        "اذا المعلومات ناقصة او المنتج غير محدد: اعتذر اعتذار كويتي قصير واقترح أقرب خيارات.\n"
        "لا تستخدم ايموجي كثيرة، وخلك لبق."
    )

    prompt = f"النوع: {kind}\nالبيانات:\n{json.dumps(data, ensure_ascii=False)}\n\nالقواعد:\n{guardrails}"
    try:
        res = model.generate_content(prompt)
        txt = (getattr(res, "text", "") or "").strip()
        return txt or None
    except Exception:
        return None


# ================== FastAPI ==================
app = FastAPI(title="Kuwait Store Chatbot & Order Proxy (Single File)")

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

# ================== أدوات مساعدة (لهجة/منطق) ==================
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
    except Exception:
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
    uniq: Dict[tuple, Dict[str, Any]] = {}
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
    # تقدر تغيّر لـ "د.ك" لو تبي: f"{v:,.3f} د.ك"
    return f"{v:,.3f} {CURRENCY}".replace(",", "٬")

# ----- لهجة كويتية / دوال صياغة -----

def is_kw_phone(phone: str) -> bool:
    if not phone: return False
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
    return {"ok": True, "base": BASE_URL, "gemini": bool(GEMINI_API_KEY and genai)}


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
        near = [p["name"] for p in products[:3]]
        reply_llm = llm_reply("clarify_product", {
            "user_message": req.message,
            "suggestions": near,
            "note": "الرجاء تحديد المنتج بالاسم أو الكود."
        })
        reply = reply_llm or kw_clarify(products)
        return ChatResponse(
            reply=reply,
            intent="clarify_product",
            entities={"qty": qty}
        )

    # استعلام سعر
    if intent == "price_inquiry" and product:
        total = product["price"] * qty
        reply_llm = llm_reply("price_inquiry", {
            "product_name": product["name"],
            "sku": product["sku"],
            "unit_price": product["price"],
            "qty": qty,
            "total": total,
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

    # إنشاء طلب وتمريره للباك إند الحقيقي (مع تعبئة بيانات العميل خطوة-ب-خطوة)
    if intent == "place_order" and product:
        order_id = str(uuid.uuid4())[:8]
        total = product["price"] * qty
        customer = req.customer or {}
        name = (customer.get("name") or "").strip()
        phone = (customer.get("phone") or "").strip()
        address = (customer.get("address") or "").strip()

        # Slot filling قبل إرسال الطلب الحقيقي
        if not name:
            reply_llm = llm_reply("ask_name", {
                "product_name": product["name"], "qty": qty,
                "total": total, "currency": CURRENCY
            })
            reply = reply_llm or kw_ask_name(product["name"], qty, total)
            return ChatResponse(
                reply=reply,
                intent="place_order",
                entities={"need": "name", "product": product["name"], "qty": qty, "total": total}
            )
        if not is_kw_phone(phone):
            reply_llm = llm_reply("ask_phone", {"name": name})
            reply = reply_llm or kw_ask_phone(name)
            return ChatResponse(
                reply=reply,
                intent="place_order",
                entities={"need": "phone", "product": product["name"], "qty": qty, "total": total, "name": name}
            )
        if not address:
            reply_llm = llm_reply("ask_address", {"name": name, "phone": phone})
            reply = reply_llm or kw_ask_address()
            return ChatResponse(
                reply=reply,
                intent="place_order",
                entities={"need": "address", "product": product["name"], "qty": qty, "total": total, "name": name, "phone": phone}
            )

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
    apology_llm = llm_reply("apology_fallback", {
        "hint": "اكتب اسم/كود المنتج والكمية. مثال: بجم آيفون 14؟"
    })
    fallback_reply = apology_llm or "سامحنا ما ضبط معانا نحدد طلبك. اكتب اسم/كود المنتج والكمية، مثال: «بجم آيفون؟»"
    return ChatResponse(
        reply=fallback_reply,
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
        total += float(it.unit_price or 0) * max(1, int(it.qty))

    def model_to_dict(m: BaseModel) -> Dict[str, Any]:
        return m.model_dump() if hasattr(m, "model_dump") else m.dict()

    payload = {
        "order_id": str(uuid.uuid4())[:8],
        "customer": order.customer,
        "items": [model_to_dict(it) for it in order.items],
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


# ================== واجهة HTML بسيطة (صفحة واحدة) ==================
INDEX_HTML = """
<!doctype html>
<html lang=ar dir=rtl>
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>متجر الكويت — تجربة الشات</title>
    <style>
      body{font-family: system-ui, -apple-system, Segoe UI, Roboto, Tahoma; background:#f7f7f8; margin:0}
      header{background:#111827;color:#fff;padding:16px 20px;font-weight:600}
      main{max-width:900px;margin:24px auto;padding:0 16px}
      .card{background:#fff;border:1px solid #e5e7eb;border-radius:14px;box-shadow:0 1px 2px rgba(0,0,0,.05);padding:16px;margin-bottom:18px}
      .row{display:flex; gap:12px; flex-wrap:wrap}
      .col{flex:1 1 250px}
      label{display:block;font-size:14px;margin-bottom:6px;color:#374151}
      input, textarea{width:100%;padding:10px 12px;border:1px solid #d1d5db;border-radius:10px;outline:none}
      input:focus, textarea:focus{border-color:#6366f1; box-shadow:0 0 0 3px rgba(99,102,241,.15)}
      button{padding:10px 14px;border:0;border-radius:10px;background:#111827;color:#fff;cursor:pointer}
      button.secondary{background:#2563eb}
      .actions{display:flex; gap:10px; flex-wrap:wrap}
      pre{background:#0b1021;color:#e1e5ff;padding:12px;border-radius:10px;overflow:auto}
      .muted{color:#6b7280;font-size:13px}
    </style>
  </head>
  <body>
    <header>متجر الكويت — واجهة تجريبية</header>
    <main>
      <div class="card">
        <div class="row">
          <div class="col">
            <label>رسالتك (مثال: بجم آيفون 14 عدد 2؟)</label>
            <textarea id="msg" rows="3" placeholder="اكتب استفسارك..."></textarea>
          </div>
        </div>
        <div class="row">
          <div class="col">
            <label>الاسم</label>
            <input id="name" placeholder="مثال: علي أحمد" />
          </div>
          <div class="col">
            <label>موبايل كويتي (8 أرقام يبدأ 5/6/9)</label>
            <input id="phone" placeholder="9xxxxxxx" />
          </div>
          <div class="col">
            <label>العنوان</label>
            <input id="address" placeholder="سالمية، قطعة 1، شارع 2، بيت 10" />
          </div>
        </div>
        <div class="actions" style="margin-top:12px">
          <button onclick="askPrice()">استعلام سعر</button>
          <button class="secondary" onclick="placeOrder()">تنفيذ طلب</button>
          <button onclick="loadProducts()">عرض منتجات (تجريبي)</button>
        </div>
      </div>

      <div class="card">
        <div class="muted">النتيجة</div>
        <pre id="out">—</pre>
      </div>

      <div class="card">
        <div class="muted">أول 10 منتجات</div>
        <pre id="prods">—</pre>
      </div>
    </main>

    <script>
      function val(id){return document.getElementById(id).value.trim()}
      function show(id, data){
        const el = document.getElementById(id);
        try{ el.textContent = typeof data === 'string' ? data : JSON.stringify(data, null, 2); }
        catch(e){ el.textContent = String(data) }
      }

      async function askPrice(){
        const body = { message: val('msg') };
        const res = await fetch('/api/chat', {
          method:'POST', headers:{'Content-Type':'application/json'},
          body: JSON.stringify(body)
        });
        const data = await res.json();
        show('out', data);
      }

      async function placeOrder(){
        const body = {
          message: val('msg'),
          customer: { name: val('name'), phone: val('phone'), address: val('address') }
        };
        const res = await fetch('/api/chat', {
          method:'POST', headers:{'Content-Type':'application/json'},
          body: JSON.stringify(body)
        });
        const data = await res.json();
        show('out', data);
      }

      async function loadProducts(){
        const res = await fetch('/api/products');
        const data = await res.json();
        show('prods', data.slice(0,10));
      }
    </script>
  </body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
async def index():
    return HTMLResponse(INDEX_HTML)


# ============== تشغيل مباشر ==============
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
