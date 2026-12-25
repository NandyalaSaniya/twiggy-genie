"""All safety rules are enforced here, independently of any language model."""
import json, math, time, secrets, os, re
from pathlib import Path
from typing import Literal
from pydantic import BaseModel, Field, field_validator, model_validator
from . import store

DATA=Path(__file__).resolve().parents[1]/"data"/"twiggy_genie_v1"
R={x["id"]:x for x in json.loads((DATA/"restaurants.json").read_text())}
D={x["id"]:x for x in json.loads((DATA/"dishes.json").read_text())}
MENUS={rid:[] for rid in R}
for d in D.values(): MENUS[d["restaurant_id"]].append(d)
CITIES={"Bengaluru":(12.9716,77.5946),"Mumbai":(19.076,72.8777),"Delhi":(28.6139,77.209),"Hyderabad":(17.385,78.4867),"Chennai":(13.0827,80.2707),"Pune":(18.5204,73.8567)}
ALLERGENS={"peanut","tree_nut","dairy","egg","gluten","soy","shellfish"}
ALIASES={"peanuts":"peanut","groundnut":"peanut","groundnuts":"peanut","nuts":"tree_nut","tree nuts":"tree_nut","tree_nuts":"tree_nut","milk":"dairy","lactose":"dairy","eggs":"egg","wheat":"gluten","prawns":"shellfish","shrimp":"shellfish","soya":"soy","crab":"shellfish"}
def normalize(a): return ALIASES.get(a.strip().lower(),a.strip().lower().replace("-","_"))

class Profile(BaseModel):
    diet: Literal["veg","jain","eggetarian","nonveg"]="veg"
    allergens: list[str]=Field(default_factory=list,max_length=30)
    city: str="Bengaluru"
    budget: int=Field(500,ge=1,le=100000)
    address: str=Field("",max_length=300)
    lat: float|None=Field(None,ge=-90,le=90)
    lng: float|None=Field(None,ge=-180,le=180)
    @field_validator("city")
    @classmethod
    def city_valid(cls,v):
        return next((c for c in CITIES if c.lower()==v.strip().lower()),None) or (_ for _ in ()).throw(ValueError("Unsupported city"))
    @field_validator("allergens")
    @classmethod
    def allergies(cls,v):
        values=sorted(set(map(normalize,v)))
        if any(x not in ALLERGENS for x in values): raise ValueError("Unsupported allergen; choose dataset allergen labels")
        return values
    @model_validator(mode="after")
    def coordinates(self):
        if (self.lat is None)!=(self.lng is None): raise ValueError("Provide both lat and lng")
        return self

class Dish(BaseModel):
    id:str; restaurant_id:str; name:str; veg_type:str; jain_friendly:bool
    spice_level:int; allergens:list[str]; price:int; prep_minutes:int; rating:float; eta_minutes:int
    restaurant_name:str; cuisine:str; city:str; is_open:bool
class Restaurant(BaseModel):
    id:str; name:str; city:str; cuisine:str; rating:float; is_open:bool
    open_hours:str; price_band:int; eta_minutes:int; min_price:int; distance_km:float
    matching_dishes:list[Dish]=Field(default_factory=list)
class CartItem(Dish):
    quantity:int; line_total:int
class Cart(BaseModel):
    items:list[CartItem]; subtotal:int; delivery_fee:int; total:int; eta_minutes:int
    budget:int; over_budget:bool; high_total:bool; revision:int; currency:str="INR"
class Order(BaseModel):
    order_id:str; status:str; created_at:float; cart:Cart; address:str; city:str
class Result(BaseModel):
    ok:bool=True; error:str|None=None; message:str|None=None
    restaurants:list[Restaurant]|None=None; dishes:list[Dish]|None=None
    cart:Cart|None=None; order:Order|None=None; orders:list[Order]|None=None
    confirmation_id:str|None=None; expires_at:float|None=None; approval_id:str|None=None
    requires_additional_confirmation:bool=False
def fail(msg,**kw): return Result(ok=False,error=msg,**kw)
def coords(p): return (p["lat"],p["lng"]) if p.get("lat") is not None else CITIES[p["city"]]
def distance(r,p):
    a,b=map(math.radians,coords(p)); c,d=map(math.radians,(r["lat"],r["lng"]))
    h=math.sin((c-a)/2)**2+math.cos(a)*math.cos(c)*math.sin((d-b)/2)**2
    return 6371*2*math.asin(min(1,math.sqrt(h)))
def eta(d,p): return d["prep_minutes"]+math.ceil(distance(R[d["restaurant_id"]],p)*1.25/28*60)+3
def dish_view(d,p):
    r=R[d["restaurant_id"]]
    return Dish(**d,eta_minutes=eta(d,p),restaurant_name=r["name"],cuisine=r["cuisine"],city=r["city"],is_open=r["is_open"])
def safe(d,p,diet=None,exclude=()):
    # Additional request diet may narrow profile, never loosen it.
    for v in {p["diet"],diet}:
        if v=="jain" and (d["veg_type"]!="veg" or not d["jain_friendly"]): return False
        if v=="veg" and d["veg_type"]!="veg": return False
        if v=="eggetarian" and d["veg_type"] not in ("veg","egg"): return False
    declared=set(map(normalize,d["allergens"]))
    # Obvious named allergens are conservatively treated as present even if data has omissions.
    name=d["name"].lower()
    for a,words in {"peanut":["peanut","groundnut"],"egg":["egg"],"shellfish":["prawn","shrimp","crab"],"dairy":["paneer","butter","rasmalai","custard","makhani"],"soy":["soy","soya"]}.items():
        if any(w in name for w in words): declared.add(a)
    return not (declared & (set(p["allergens"])|set(map(normalize,exclude))))
def match(d,p,*,query=None,diet=None,exclude_allergens=None,max_price=None,min_rating=None,max_eta=None,min_spice=None,max_spice=None,jain_friendly=False,veg=None,veg_type=None):
    if not safe(d,p,"jain" if jain_friendly else "veg" if veg is True else diet,exclude_allergens or []): return False
    if veg_type and d["veg_type"]!=veg_type: return False
    if diet and not safe(d,p,diet,exclude_allergens or []): return False
    if query and not all(w in d["name"].lower() for w in query.lower().split()): return False
    return (max_price is None or d["price"]<=max_price) and (min_rating is None or d["rating"]>=min_rating) and (max_eta is None or eta(d,p)<=max_eta) and (min_spice is None or d["spice_level"]>=min_spice) and (max_spice is None or d["spice_level"]<=max_spice)
def search(uid,city=None,cuisine=None,query=None,restaurant_name=None,diet=None,exclude_allergens=None,max_price=None,min_rating=None,max_eta=None,min_spice=None,max_spice=None,jain_friendly=False,veg=None,veg_type=None,open_only=True,limit=20):
    with store.state(uid) as s: p=s["profile"]
    if exclude_allergens and any(normalize(a) not in ALLERGENS for a in exclude_allergens): return fail("Unsupported allergen restriction")
    if city and city.lower()!=p["city"].lower(): return fail("Search city must match delivery profile")
    out=[]
    for r in R.values():
        if r["city"]!=p["city"] or (open_only and not r["is_open"]): continue
        if cuisine and cuisine.lower() not in r["cuisine"].lower(): continue
        if restaurant_name and restaurant_name.lower() not in r["name"].lower(): continue
        if min_rating is not None and r["rating"]<min_rating: continue
        q=None if query and query.lower() in r["name"].lower() else query
        ds=[dish_view(d,p) for d in MENUS[r["id"]] if match(d,p,query=q,diet=diet,exclude_allergens=exclude_allergens,max_price=max_price,max_eta=max_eta,min_spice=min_spice,max_spice=max_spice,jain_friendly=jain_friendly,veg=veg,veg_type=veg_type)]
        if ds:
            ds.sort(key=lambda d:(-d.rating,d.price,d.eta_minutes))
            out.append(Restaurant(**{k:r[k] for k in ("id","name","city","cuisine","rating","is_open","open_hours","price_band")},eta_minutes=min(d.eta_minutes for d in ds),min_price=min(d.price for d in ds),distance_km=round(distance(r,p),2),matching_dishes=ds))
    out.sort(key=lambda r:(-r.rating,r.eta_minutes,r.id))
    return Result(restaurants=out[:max(1,min(limit,120))])
def menu(uid,restaurant_id,**filters):
    with store.state(uid) as s: p=s["profile"]
    r=R.get(restaurant_id)
    if any(normalize(a) not in ALLERGENS for a in (filters.get("exclude_allergens") or [])): return fail("Unsupported allergen restriction")
    if not r: return fail("Restaurant not found")
    # Menu lookup is permitted across cities, but add/order enforces city.
    return Result(dishes=[dish_view(d,p) for d in MENUS[restaurant_id] if match(d,p,**filters)])
def cart_of(s,cart=None):
    p=s["profile"]; cart=s["cart"] if cart is None else cart
    items=[CartItem(**dish_view(D[id],p).model_dump(),quantity=q,line_total=D[id]["price"]*q) for id,q in cart.items()]
    total=sum(i.line_total for i in items)
    return Cart(items=items,subtotal=total,delivery_fee=0,total=total,eta_minutes=max((i.eta_minutes for i in items),default=0),budget=p["budget"],over_budget=total>p["budget"],high_total=total>2000,revision=s["revision"])
def validate(s,cart,cons):
    p=s["profile"]
    for id,q in cart.items():
        d=D.get(id)
        if not d or not isinstance(q,int) or not 1<=q<=100: return "Invalid dish or quantity"
        r=R[d["restaurant_id"]]
        if not r["is_open"]: return "Restaurant is closed"
        if r["city"]!=p["city"]: return "Restaurant is outside your delivery city"
        if not safe(d,p,cons.get("diet"),cons.get("exclude_allergens",[])): return "Dish violates diet or allergen restrictions"
        if cons.get("max_eta") is not None and eta(d,p)>cons["max_eta"]: return "Delivery ETA exceeds requested limit"
    if cons.get("max_total") is not None and cart_of(s,cart).total>cons["max_total"]: return "Cart exceeds requested maximum total"
def invalidate(s):
    s["revision"]+=1;s["confirmation"]=None;s["challenge"]=None;s["chat"]=None
def view(uid):
    with store.state(uid) as s: return Result(cart=cart_of(s))
def add(uid,dish_id,quantity=1,operation="add",replace_dish_id=None,max_total=None,max_eta=None,diet=None,exclude_allergens=None):
    with store.state(uid,True) as s:
        if dish_id not in D: return fail("Dish not found")
        if quantity<0 or quantity>100: return fail("Quantity must be 0–100")
        if operation not in ("add","set","remove","replace","new"): return fail("Invalid cart operation")
        cart=dict(s["cart"] if operation!="new" else {})
        cons=dict(s["constraints"] if cart else {})
        if max_total is not None: cons["max_total"]=min(max_total,cons.get("max_total",max_total))
        if max_eta is not None: cons["max_eta"]=min(max_eta,cons.get("max_eta",max_eta))
        if diet: 
            prior=cons.get("diet")
            # Retain the stricter diet; veg and Jain are narrower than eggetarian.
            levels={"nonveg":0,"eggetarian":1,"veg":2,"jain":3}
            cons["diet"]=max((prior or "nonveg",diet),key=levels.get)
        if exclude_allergens and any(normalize(a) not in ALLERGENS for a in exclude_allergens): return fail("Unsupported allergen restriction")
        if exclude_allergens: cons["exclude_allergens"]=sorted(set(cons.get("exclude_allergens",[]))|set(map(normalize,exclude_allergens)))
        if operation=="replace":
            if replace_dish_id not in cart: return fail("Replacement item is not in cart")
            cart.pop(replace_dish_id)
        q=cart.get(dish_id,0)+quantity if operation=="add" else quantity
        if operation=="remove" or quantity==0: cart.pop(dish_id,None)
        else: cart[dish_id]=q
        error=validate(s,cart,cons)
        if error: return fail(error,cart=cart_of(s))
        s["cart"]=cart;s["constraints"]=cons if cart else {};invalidate(s)
        return Result(cart=cart_of(s))
def preview(uid,approval_id=None):
    with store.state(uid,True) as s:
        c=cart_of(s)
        if not c.items: return fail("Cart is empty",cart=c)
        if error:=validate(s,s["cart"],s["constraints"]): return fail(error,cart=c)
        now=time.time(); challenge=s["challenge"]
        if c.high_total or c.over_budget:
            if not (challenge and approval_id and secrets.compare_digest(approval_id,challenge["id"]) and challenge["revision"]==s["revision"] and challenge["expires"]>now):
                challenge={"id":secrets.token_urlsafe(24),"revision":s["revision"],"expires":now+300}
                s["challenge"]=challenge;s["confirmation"]=None
                return Result(cart=c,approval_id=challenge["id"],requires_additional_confirmation=True,message="Total exceeds ₹2,000 or profile budget. Ask for explicit additional approval before requesting final confirmation.")
            s["challenge"]=None
        conf={"id":secrets.token_urlsafe(32),"revision":s["revision"],"expires":now+300}
        s["confirmation"]=conf
        return Result(cart=c,confirmation_id=conf["id"],expires_at=conf["expires"],message="Show this cart and ask the user to explicitly confirm before placing.")
def place(uid,confirmation_id):
    with store.state(uid,True) as s:
        c=s["confirmation"]
        if not c or not confirmation_id or not secrets.compare_digest(c["id"],confirmation_id) or c["revision"]!=s["revision"] or c["expires"]<=time.time(): return fail("Invalid, expired, used or stale confirmation ID")
        if not s["cart"]: return fail("Cart is empty")
        if error:=validate(s,s["cart"],s["constraints"]): return fail(error)
        p=s["profile"]; order=Order(order_id="TG-"+secrets.token_hex(6).upper(),status="PLACED",created_at=time.time(),cart=cart_of(s),address=p["address"] or p["city"]+" (demo city centre)",city=p["city"])
        s["orders"][order.order_id]=order.model_dump();s["cart"]={};s["constraints"]={};invalidate(s)
        return Result(order=order,cart=cart_of(s))
STAGES=["PLACED","ACCEPTED","PREPARING","OUT_FOR_DELIVERY","DELIVERED"]
def current(order):
    if order["status"]!="CANCELLED":
        elapsed=max(0,time.time()-order["created_at"]); step=max(1,int(os.getenv("ORDER_STEP_SECONDS","12")))
        order["status"]=STAGES[min(4,int(elapsed//step))]
    return Order(**order)
def track(uid,order_id):
    with store.state(uid) as s:
        o=s["orders"].get(order_id)
        return Result(order=current(o)) if o else fail("Order not found")
def orders(uid):
    with store.state(uid) as s: return Result(orders=[current(o) for o in reversed(list(s["orders"].values()))])
def cancel(uid,order_id):
    with store.state(uid,True) as s:
        o=s["orders"].get(order_id)
        if not o: return fail("Order not found")
        if current(o).status not in ("PLACED","ACCEPTED"): return fail("Order can only be cancelled before preparation")
        o["status"]="CANCELLED";return Result(order=Order(**o))
