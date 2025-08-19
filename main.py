from fastapi import FastAPI, Request
import httpx
import uvicorn

app = FastAPI()

# رابط الـ API
PRODUCTS_API = "http://139.162.157.46:5035/Analytics/GetProducts?pageIndex={}"

# جلسات العملاء
sessions = {}

# كاش للمنتجات
all_products = []

async def fetch_all_products():
    """جلب كل المنتجات من API بجميع الصفحات"""
    global all_products
    page = 1
    products = []
    async with httpx.AsyncClient(timeout=30) as client:
        while True:
            url = PRODUCTS_API.format(page)
            r = await client.get(url)
            if r.status_code != 200:
                print("❌ مشكلة في الاتصال:", r.status_code)
                break
            data = r.json()
            if not data.get("Success") or not data.get("Result"):
                break
            products.extend(data["Result"])
            page += 1
    all_products = products
    print(f"✅ تم تحميل {len(all_products)} منتج")

def search_product(query: str):
    """بحث عن منتج بالاسم أو الكود"""
    query = query.lower()
    for p in all_products:
        if query in p.get("Name", "").lower() or query in p.get("Sku", "").lower():
            return p
    return None

@app.on_event("startup")
async def startup_event():
    await fetch_all_products()

@app.post("/chat")
async def chat(req: Request):
    data = await req.json()
    user_id = data.get("user_id", "guest")
    message = data.get("message", "").strip()

    # إنشاء جلسة جديدة
    if user_id not in sessions:
        sessions[user_id] = {"step": "ask_name"}

    session = sessions[user_id]

    # المنطق الحواري
    if session["step"] == "ask_name":
        session["step"] = "ask_phone"
        return {"reply": "اتفضل حضرتك بتسأل عن ايه؟ بس الأول ممكن أعرف اسم حضرتك؟"}

    elif session["step"] == "ask_phone":
        session["name"] = message
        session["step"] = "ask_query"
        return {"reply": f"تشرفنا يا {message} 😊، ممكن رقم الموبايل عشان أسجل طلبك؟"}

    elif session["step"] == "ask_query":
        session["phone"] = message
        session["step"] = "chatting"
        return {"reply": f"تمام يا {session['name']} 👍، اتفضل قول لي حضرتك بتسأل عن ايه؟"}

    elif session["step"] == "chatting":
        product = search_product(message)
        if product:
            name = product.get("Name", "منتج غير معروف")
            price = product.get("Price", "غير متوفر")
            sku = product.get("Sku", "")
            pic = product.get("PictureUrl", "")

            reply = f"📦 المنتج: {name}\n💰 السعر: {price} KWD\n🔢 الكود: {sku}"
            if pic:
                reply += f"\n🖼 الصورة: {pic}"
            return {"reply": reply}
        else:
            return {"reply": "⚠️ آسف مش لاقي المنتج ده، ممكن تكتب الاسم أو الكود بشكل أوضح؟"}

    return {"reply": "⚠️ حصل خطأ في المحادثة"}

if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
