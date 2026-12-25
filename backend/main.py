import asyncio, json, os, secrets, re
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, HTTPException, Depends, Header, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from typing import Literal
from . import store, commerce as c
from .mcp_server import mcp
from .agent import run_turn

mcp_app=mcp.streamable_http_app()
@asynccontextmanager
async def lifespan(app):
    store.init()
    async with mcp.session_manager.run():yield
app=FastAPI(title="Twiggy Commerce",version="1.0.0",lifespan=lifespan)
origins=os.getenv("CORS_ORIGINS","http://localhost:5173,http://127.0.0.1:5173").split(",")
app.add_middleware(CORSMiddleware,allow_origins=origins,allow_methods=["*"],allow_headers=["*"],expose_headers=["Mcp-Session-Id","MCP-Protocol-Version"])

class Credentials(BaseModel):
    email:str=Field(min_length=3,max_length=254)
    password:str=Field(min_length=8,max_length=128)
class Signup(Credentials):
    profile:c.Profile=Field(default_factory=c.Profile)
class CartChange(BaseModel):
    dish_id:str;quantity:int=Field(1,ge=0,le=100)
    operation:Literal["add","set","remove","replace","new"]="add"
    replace_dish_id:str|None=None
    max_total:int|None=Field(None,ge=1)
    max_eta:int|None=Field(None,ge=1)
    diet:Literal["veg","jain","eggetarian","nonveg"]|None=None
    exclude_allergens:list[str]|None=None
class Preview(BaseModel):
    approval_id:str|None=None
class Confirm(BaseModel):
    confirmation_id:str
class ChatRequest(BaseModel):
    message:str=Field(min_length=1,max_length=2000)
def auth(authorization:str|None=Header(None)):
    if not authorization or not authorization.lower().startswith("bearer "): raise HTTPException(401,"Bearer token required")
    token=authorization.split(" ",1)[1];uid=store.identify(token)
    if not uid:raise HTTPException(401,"Invalid or expired bearer token")
    return uid,token
def uid(a=Depends(auth)):return a[0]
@app.get("/api/health")
def health():return {"status":"ok","restaurants":len(c.R),"dishes":len(c.D),"database":"postgresql" if store.PG else "sqlite"}
@app.get("/api/catalog")
def catalog():return {"cities":list(c.CITIES),"allergens":sorted(c.ALLERGENS),"cuisines":sorted({r["cuisine"] for r in c.R.values()})}
@app.post("/api/eval/token")
def eval_token(profile:c.Profile):
    if os.getenv("ENABLE_EVAL_TOKEN","true").lower()!="true":raise HTTPException(404)
    return {"token":store.create_user("eval-"+secrets.token_hex(16)+"@example.invalid",secrets.token_urlsafe(24),profile.model_dump())}
@app.post("/api/auth/signup")
def signup(body:Signup):
    email=body.email.strip().lower()
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",email):raise HTTPException(422,"Invalid email")
    try:return {"token":store.create_user(email,body.password,body.profile.model_dump())}
    except ValueError as e:raise HTTPException(409,str(e))
@app.post("/api/auth/login")
def login(body:Credentials):
    try:return {"token":store.login(body.email.strip().lower(),body.password)}
    except ValueError:raise HTTPException(401,"Invalid email or password")
@app.post("/api/auth/logout")
def logout(a=Depends(auth)):
    store.revoke(a[1]);return {"ok":True}
@app.get("/api/profile")
def get_profile(u=Depends(uid)):
    with store.state(u) as s:return s["profile"]
@app.put("/api/profile")
def set_profile(profile:c.Profile,u=Depends(uid)):
    with store.state(u,True) as s:
        s["profile"]=profile.model_dump()
        # Remove cart if new profile makes any item unsafe; old approvals always invalidated.
        if c.validate(s,s["cart"],s["constraints"]):s["cart"]={};s["constraints"]={}
        c.invalidate(s)
    return profile
@app.get("/api/restaurants")
def search(city:str|None=None,cuisine:str|None=None,query:str|None=None,restaurant_name:str|None=None,max_price:int|None=None,min_rating:float|None=None,max_eta:int|None=None,veg:bool|None=None,diet:Literal["veg","jain","eggetarian","nonveg"]|None=None,u=Depends(uid)):
    return c.search(u,city=city,cuisine=cuisine,query=query,restaurant_name=restaurant_name,max_price=max_price,min_rating=min_rating,max_eta=max_eta,veg=veg,diet=diet)
@app.get("/api/restaurants/{restaurant_id}/menu")
def menu(restaurant_id:str,u=Depends(uid)):return c.menu(u,restaurant_id)
@app.get("/api/cart")
def cart(u=Depends(uid)):return c.view(u)
@app.post("/api/cart")
def add(body:CartChange,u=Depends(uid)):return c.add(u,**body.model_dump())
@app.post("/api/orders/preview")
def preview(body:Preview,u=Depends(uid)):return c.preview(u,body.approval_id)
@app.post("/api/orders")
def place(body:Confirm,u=Depends(uid)):return c.place(u,body.confirmation_id)
@app.get("/api/orders")
def orders(u=Depends(uid)):return c.orders(u)
@app.get("/api/orders/{order_id}")
def track(order_id:str,u=Depends(uid)):return c.track(u,order_id)
@app.post("/api/orders/{order_id}/cancel")
def cancel(order_id:str,u=Depends(uid)):return c.cancel(u,order_id)
@app.get("/api/orders/{order_id}/stream")
async def order_stream(order_id:str,request:Request,u=Depends(uid)):
    async def gen():
        prev=None
        while not await request.is_disconnected():
            r=c.track(u,order_id)
            if not r.ok:yield "data: "+r.model_dump_json()+"\n\n";break
            if r.order.status!=prev:
                yield "data: "+r.model_dump_json()+"\n\n";prev=r.order.status
            if prev in ("DELIVERED","CANCELLED"):break
            await asyncio.sleep(2)
    return StreamingResponse(gen(),media_type="text/event-stream",headers={"Cache-Control":"no-cache","X-Accel-Buffering":"no"})
# One simultaneous Genie turn per user in a process. DB guards also prevent replay across workers.
locks={}
@app.post("/api/chat")
async def chat(body:ChatRequest,a=Depends(auth)):
    user,token=a
    async def gen():
        lock=locks.setdefault(user,asyncio.Lock())
        if lock.locked():
            yield "data: "+json.dumps({"type":"delta","text":"Please wait for your current message to finish."})+"\n\n";yield 'data: {"type":"done","outcome":"busy"}\n\n';return
        async with lock:
            q=asyncio.Queue()
            async def emit(event):await q.put(event)
            async def run():
                try:await run_turn(token,user,body.message,emit)
                except Exception as exc:
                    import logging
                    logging.getLogger(__name__).exception("Genie turn failed")
                    await emit({"type":"delta","text":"I couldn't complete that request. Please retry or review your cart."})
                    await emit({"type":"done","outcome":"error","cost_usd":None})
                finally:await q.put(None)
            task=asyncio.create_task(run())
            try:
                while (event:=await q.get()) is not None:yield "data: "+json.dumps(event,ensure_ascii=False)+"\n\n"
            finally:
                if not task.done():task.cancel()
                await asyncio.gather(task,return_exceptions=True)
    return StreamingResponse(gen(),media_type="text/event-stream",headers={"Cache-Control":"no-cache","X-Accel-Buffering":"no"})
# Production frontend can be served same-origin. Mount MCP last so /mcp stays exact.
dist=Path(__file__).resolve().parents[1]/"frontend"/"dist"
if dist.exists():
    app.mount("/assets",StaticFiles(directory=dist/"assets"),name="assets")
    @app.get("/")
    def index():return FileResponse(dist/"index.html")
else:
    @app.get("/")
    def index():return {"app":"Twiggy Genie","docs":"/docs","mcp":"/mcp","frontend":"Start Vite or build frontend/dist"}
app.mount("/",mcp_app)
