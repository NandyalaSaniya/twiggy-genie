"""Genie's bounded conversational planner. Every commerce action uses real MCP HTTP."""
import os, re, json, asyncio
from contextlib import asynccontextmanager
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from . import store
from .commerce import D, R, ALLERGENS, ALIASES, normalize

@asynccontextmanager
async def mcp_client(token):
    url=os.getenv("INTERNAL_MCP_URL",f"http://127.0.0.1:{os.getenv('PORT','8000')}/mcp")
    async with httpx.AsyncClient(headers={"Authorization":"Bearer "+token},timeout=60,trust_env=False) as http:
        async with streamable_http_client(url,http_client=http) as (read,write,_):
            async with ClientSession(read,write) as session:
                await session.initialize()
                yield session

DISH_NAMES=sorted({d["name"].split(" (")[0].lower() for d in D.values()},key=len,reverse=True)
CUISINES=sorted({r["cuisine"].lower() for r in R.values()},key=len,reverse=True)
YES=re.compile(
    r"^(?:(?:yes|yeah|yep|sure)(?:[!, ]+(?:please )?(?:place|confirm) (?:my |the )?order)?|"
    r"confirm(?: (?:my |the )?order)?|place order|go ahead|haan|ha|ok|okay|avunu|cheyyi)[!. ]*$",
    re.I
)
NO=re.compile(r"^(no|cancel|not now|no thanks|stop)[!. ]*$",re.I)
# The catalogue uses cuisine, not a meal-category field. Explicitly distinguish
# its main-course dish names from desserts and lighter snacks.
DESSERT_NAMES={d["name"].split(" (")[0].lower() for d in D.values()
               if R[d["restaurant_id"]]["cuisine"].lower()=="desserts"}
MAIN_NAMES={
    "chettinad chicken","idli sambar","lemon rice","masala dosa","mysore masala dosa",
    "rava upma","chilli paneer","egg fried rice","kung pao chicken","schezwan fried rice",
    "veg hakka noodles","veg manchurian","egg biryani","hyderabadi chicken biryani",
    "mutton biryani","paneer biryani","veg dum biryani","chicken kathi roll","pav bhaji",
    "grilled chicken bowl","millet khichdi","paneer tikka salad","quinoa salad",
    "aloo paratha","butter chicken","chole bhature","dal makhani","jeera rice",
    "kadai paneer","paneer butter masala","rogan josh","crab masala","fish fry",
    "prawn curry","veg thali"
}
def dish_category(name,cuisine):
    base=name.split(" (")[0].lower()
    if cuisine.lower()=="desserts" or base in DESSERT_NAMES:return "dessert"
    return "main" if base in MAIN_NAMES else "snack"
def meal_context(text,old=None):
    # Explicit category requests take priority; an ordinary main-course swap
    # should not silently become a dessert.
    if re.search(r"\b(desserts?|sweets?|ice cream)\b",text) and not re.search(r"\b(?:no|without|avoid) (?:desserts?|sweets?)\b",text):
        return "dessert"
    if any(name in text for name in DESSERT_NAMES):return "dessert"
    if re.search(r"\b(lunch|dinner|breakfast|meals?|main course)\b",text):return "main"
    if old:
        item=D[old]
        return dish_category(item["name"],R[item["restaurant_id"]]["cuisine"])
    return None
def category_matches(dishes,category,old=None):
    return [d for d in dishes if d["id"]!=old and
            (category is None or dish_category(d["name"],d["cuisine"])==category)]

def interpretation(text):
    t=text.lower().strip()
    t=re.sub(r"\b(?:rupees|rs\.?|inr)\s*", "₹",t)
    p={}
    for m in re.finditer(r"(?:under|below|within|budget(?: of)?|at most|less than|upto|up to)\s*₹?\s*(\d+)\b",t):
        if not re.match(r"\s*(?:min(?:ute)?s?)\b",t[m.end():]):p["max_total"]=min(int(m[1]),p.get("max_total",int(m[1])))
    if m:=re.search(r"(?:within|in|under|less than)\s*(\d+)\s*(?:minutes?|mins?)",t): p["max_eta"]=int(m[1])
    if re.search(r"\bjain\b",t):p["diet"]="jain"
    elif re.search(r"\b(vegetarian|veg)\b",t) and not re.search(r"non[- ]?veg",t):p["diet"]="veg"
    if "less spicy" in t or "mild" in t or "not spicy" in t:p["max_spice"]=2
    elif "spicy" in t: p["min_spice"]=4
    # Look for lists after explicit allergy/avoidance phrases, and "X-free"/"X allergy".
    allergy_clauses=re.findall(r"\b(?:no|without|allergic to|allergy to|avoid|free of)\s+([^.!?]{1,100})",t)
    excludes=set()
    for a in sorted(ALLERGENS|set(ALIASES),key=len,reverse=True):
        pattern=r"\b"+re.escape(a)+r"\b"
        if any(re.search(pattern,clause) for clause in allergy_clauses) or re.search(pattern+r"[- ](?:free|allerg(?:y|ies))",t):
            excludes.add(normalize(a))
    if any(re.search(r"\bnuts?\b",clause) for clause in allergy_clauses):excludes.update(("peanut","tree_nut"))
    if excludes:p["exclude_allergens"]=sorted(excludes)
    if re.search(r"allerg(?:ic|y) to",t) and not excludes:p["unknown_allergy"]=True
    for name in DISH_NAMES:
        if name in t: p["query"]=name;break
    if "chicken biryani" in t:p["query"]="chicken biryani"
    for cuisine in CUISINES:
        if cuisine in t: p["cuisine"]=cuisine;break
    if "dessert" in t:p["cuisine"]="desserts"
    if "restaurant" not in p:
        for r in R.values():
            if r["name"].lower() in t:p["restaurant_name"]=r["name"];break
        if "restaurant_name" not in p and (m:=re.search(r"\bfrom\s+([a-z]+(?:\s+[a-z]+){0,3}\s+\d+)\b",t)):p["restaurant_name"]=m[1]
    nums={"one":1,"two":2,"three":3,"four":4,"five":5,"six":6,"ten":10,"do":2,"teen":3}
    if m:=re.search(r"\b(?:make it|for|quantity|add|order)\s+(\d+|one|two|three|four|five|six|ten|do|teen)\b",t):
        # Avoid treating budget/time phrases as portions.
        n=m[1]; p["quantity"]=nums.get(n,int(n) if n.isdigit() else 1)
    return p

# Generic meal descriptions are not catalogue dish names or cuisines.
_GENERIC_SEARCH_WORDS = set("""
a an the any some something anything food dish dishes item items meal meals main course
lunch dinner breakfast snack snacks dessert desserts sweet sweets spicy spice hot mild
less more light healthy vegetarian veg non vegetarian jain eggetarian nonveg
order find get me for to and or under without no free please nice
""".split())

def merge_intent(text, local, model):
    """Keep explicit user constraints and reject hallucinated search narrowing.

    A genuine explicitly named unknown dish is retained so the agent can refuse
    or offer an alternative rather than silently substituting another dish.
    """
    t=text.lower().strip()
    allowed={"query","cuisine","restaurant_name","max_total","max_eta","quantity",
             "min_spice","max_spice","diet","exclude_allergens","clarify"}
    p={k:v for k,v in model.items() if k in allowed and v is not None}
    for k in ("query","cuisine","restaurant_name"):
        if k in local or k not in p:continue
        v=p[k]
        if not isinstance(v,str) or not v.strip():
            p.pop(k,None);continue
        v=v.strip().lower()
        words=set(re.findall(r"[a-z0-9_]+",v))
        generic=bool(words) and words <= _GENERIC_SEARCH_WORDS
        explicit=bool(re.search(r"(?<!\w)"+re.escape(v)+r"(?!\w)",t))
        allergy_label=normalize(v) in ALLERGENS
        if not explicit or generic or allergy_label:
            p.pop(k,None)
        else:
            p[k]=v
    # Locally parsed explicit constraints always win. Retain additional
    # recognized exclusions; an unknown allergy must be clarified, not ignored.
    model_allergens=p.pop("exclude_allergens",[])
    p.update(local)
    if isinstance(model_allergens,list):
        valid=set()
        for a in model_allergens:
            if not isinstance(a,str):
                p["unknown_allergy"]=True;continue
            normalized=normalize(a)
            if normalized not in ALLERGENS:
                p["unknown_allergy"]=True
            elif re.search(r"(?<!\w)"+re.escape(a.lower())+r"(?!\w)",t) or normalized in local.get("exclude_allergens",[]):
                valid.add(normalized)
        if valid:p["exclude_allergens"]=sorted(set(local.get("exclude_allergens",[]))|valid)
    return p

async def gemini_plan(text):
    """Optional Gemini function-call parser, restricted to read-only intent parameters.
    No catalog descriptions, credentials, or tools that mutate state are sent to Gemini."""
    key=os.getenv("GEMINI_API_KEY")
    if not key:return {},0
    schema={"type":"OBJECT","properties":{"query":{"type":"STRING"},"cuisine":{"type":"STRING"},"restaurant_name":{"type":"STRING"},"max_total":{"type":"INTEGER"},"max_eta":{"type":"INTEGER"},"quantity":{"type":"INTEGER"},"min_spice":{"type":"INTEGER"},"max_spice":{"type":"INTEGER"},"diet":{"type":"STRING","enum":["veg","jain","eggetarian","nonveg"]},"exclude_allergens":{"type":"ARRAY","items":{"type":"STRING"}},"clarify":{"type":"BOOLEAN"}}}
    body={"systemInstruction":{"parts":[{"text":"Extract only explicit food-ordering constraints, not guesses. Query is a specific dish name only, and cuisine is an explicitly named cuisine only. Never use lunch, dinner, breakfast, dessert, food, spicy, vegetarian or other meal adjectives as a dish query; they are categories or filters. Do not guess cuisine, dish names or restaurant names. Do not turn allergy words into dish queries. For a generic request leave query and cuisine unset unless a cuisine is explicitly named. Call interpret_request. Never approve or place an order. If unclear set clarify true."}]},"contents":[{"parts":[{"text":text}]}],"tools":[{"functionDeclarations":[{"name":"interpret_request","description":"Extract requested food search filters","parameters":schema}]}],"toolConfig":{"functionCallingConfig":{"mode":"ANY","allowedFunctionNames":["interpret_request"]}}}
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            res=await client.post("https://generativelanguage.googleapis.com/v1beta/models/"+os.getenv("GEMINI_MODEL","gemini-3.5-flash-lite")+":generateContent",headers={"x-goog-api-key":key},json=body);res.raise_for_status();data=res.json()
        args=next(p["functionCall"]["args"] for p in data["candidates"][0]["content"]["parts"] if "functionCall" in p)
        usage=data.get("usageMetadata",{})
        # Cost estimate using explicitly configured per-million prices, not a claimed provider tariff.
        cost=(usage.get("promptTokenCount",0)*float(os.environ["GEMINI_INPUT_USD_PER_M"])+usage.get("candidatesTokenCount",0)*float(os.environ["GEMINI_OUTPUT_USD_PER_M"]))/1e6 if os.getenv("GEMINI_INPUT_USD_PER_M") and os.getenv("GEMINI_OUTPUT_USD_PER_M") else None
        if not isinstance(args,dict):raise ValueError("Invalid intent response")
        print("Agent planner: Gemini function call",flush=True)
        return args,cost
    except httpx.HTTPStatusError as exc:
        print(f"Agent planner: Local fallback (Gemini HTTP {exc.response.status_code})",flush=True)
        return {},None
    except Exception as exc:
        # Log only the exception class, never credentials or request content.
        print(f"Agent planner: Local fallback ({type(exc).__name__})",flush=True)
        return {},None

async def run_turn(token,uid,text,emit):
    """Run one turn and report each tool result to the UI. Approval is server controlled."""
    cost=0
    async with mcp_client(token) as session:
        async def call(name,**args):
            clean={k:v for k,v in args.items() if v is not None}
            await emit({"type":"tool_start","name":name,"args":{k:("[redacted]" if k in ("confirmation_id","approval_id") else v) for k,v in clean.items()}})
            result=await session.call_tool(name,clean)
            if result.isError:
                data={"ok":False,"error":"MCP tool rejected input"}
            else:
                data=result.structuredContent or json.loads(result.content[0].text)
            # Do not expose opaque confirmation IDs in the trace.
            trace={k:v for k,v in data.items() if k not in ("confirmation_id","approval_id") and v is not None}
            if trace.get("restaurants") is not None: trace["restaurants"]=[{"id":r["id"],"name":r["name"],"matches":len(r["matching_dishes"])} for r in trace["restaurants"]]
            if trace.get("dishes") is not None: trace["dishes"]=[{"id":d["id"],"name":d["name"]} for d in trace["dishes"]]
            await emit({"type":"tool_result","name":name,"result":trace})
            if data.get("cart") is not None:await emit({"type":"cart","cart":data["cart"]})
            if data.get("order") is not None:await emit({"type":"order","order":data["order"]})
            return data
        async def finish(msg,kind="reply"):
            for word in re.findall(r"\S+\s*|\s+",msg):await emit({"type":"delta","text":word})
            await emit({"type":"done","outcome":kind,"cost_usd":cost})
        def save_pending(kind,id,revision):
            with store.state(uid,True) as s:
                if s["revision"]==revision:s["chat"]={"kind":kind,"id":id,"revision":revision}
        async def ask_preview(approval_id=None):
            r=await call("preview_order",approval_id=approval_id)
            if not r["ok"]:return await finish(r["error"],"refusal")
            cart=r["cart"]; summary=", ".join(f"{i['quantity']} × {i['name']}" for i in cart["items"])
            detail=f"{summary}. Total ₹{cart['total']}, estimated delivery {cart['eta_minutes']} minutes. "
            if r.get("requires_additional_confirmation"):
                save_pending("extra",r["approval_id"],cart["revision"])
                return await finish(detail+"This exceeds your default budget or ₹2,000. Do you approve this higher spend? Reply yes to continue; you'll confirm the final order separately.","extra")
            save_pending("final",r["confirmation_id"],cart["revision"])
            return await finish(detail+"Please review the cart. Shall I place the order? Reply yes to confirm.","preview")
        with store.state(uid) as s: profile=s["profile"];pending=s["chat"]; currentcart=s["cart"]; cons=s["constraints"]; recent=list(s["orders"])
        t=text.strip().lower()
        if YES.fullmatch(t):
            if not pending:return await finish("Which order would you like to confirm? I need a fresh cart preview first.","clarify")
            if pending["kind"]=="extra":return await ask_preview(pending["id"])
            r=await call("place_order",confirmation_id=pending["id"])
            if r["ok"]:return await finish(f"Order {r['order']['order_id']} placed! You can track it in your orders.","placed")
            return await finish(r["error"]+". Please ask to preview your cart again.","refusal")
        if NO.fullmatch(t):
            with store.state(uid,True) as s:s["chat"]=None;s["confirmation"]=None;s["challenge"]=None
            return await finish("No order was placed. Your cart is still available.")
        with store.state(uid,True) as s:s["chat"]=None;s["confirmation"]=None;s["challenge"]=None
        if "track" in t or "status" in t or "cancel order" in t:
            m=re.search(r"TG-[A-Fa-f0-9]+",text,re.I);oid=m[0].upper() if m else recent[-1] if recent else None
            if not oid:return await finish("Which order ID do you mean?","clarify")
            r=await call("cancel_order" if "cancel" in t else "track_order",order_id=oid)
            return await finish(f"Order {oid}: {r['order']['status'].replace('_',' ').title()}." if r["ok"] else r["error"])
        if any(x in t for x in ("view cart","show cart","checkout","preview","place my order")):
            await call("view_cart");return await ask_preview()
        if "usual" in t and recent:
            last=await call("track_order",order_id=recent[-1])
            if last["ok"]:
                items=last["order"]["cart"]["items"]
                if len(items)!=1:return await finish("Your last order contained several dishes. Which one would you like again?","clarify")
                item=items[0]
                r=await call("add_to_cart",dish_id=item["id"],quantity=item["quantity"],operation="new")
                return await ask_preview() if r["ok"] else await finish("Your usual isn't available with your current preferences. What would you like instead?","refusal")
        local=interpretation(text)
        p=local.copy()
        if os.getenv("GEMINI_API_KEY"):
            llm,cost=await gemini_plan(text)
            p=merge_intent(text,local,llm)
            if "min_spice" in local and "max_spice" not in local:
                p.pop("max_spice", None)
            if "max_spice" in local and "min_spice" not in local:
                p.pop("min_spice", None)
            if p.get("query", "").lower() in ("spicy", "food", "dessert", "lunch", "dinner", "breakfast"):
                p.pop("query", None)
        if p.get("unknown_allergy") or "vegan" in t:return await finish("I cannot verify that dietary or allergy restriction with the available catalogue. Could you tell me the specific listed allergen or choose a supported diet?","clarify")
        qty=p.get("quantity",1)
        if not isinstance(qty,int) or not 1<=qty<=100:return await finish("How many portions do you need (1–100)?","clarify")
        for k in ("max_total","max_eta","min_spice","max_spice"):
            if k in p and (not isinstance(p[k],int) or p[k]<=0):return await finish("Could you clarify your price or delivery limit?","clarify")
        is_edit=bool(re.search(r"\b(make it|swap|replace|remove|delete|less spicy|change|instead)\b",t))
        if is_edit and not currentcart:return await finish("Which dish would you like to change or order?","clarify")
        if is_edit and currentcart:
            if len(currentcart)>1:return await finish("Which cart item should I change?","clarify")
            old=next(iter(currentcart)); qty=p.get("quantity",currentcart[old])
            if "remove" in t or "delete" in t:
                r=await call("add_to_cart",dish_id=old,operation="remove",quantity=0)
                return await finish("Item removed from your cart." if r["ok"] else r["error"])
            if "make it" in t and not p.get("query"):
                r=await call("add_to_cart",dish_id=old,operation="set",quantity=qty)
                return await ask_preview() if r["ok"] else await finish(r["error"],"refusal")
            if "swap" in t or "replace" in t or "less spicy" in t:
                if "less spicy" in t:
                    p.pop("query",None);p.pop("min_spice",None)
                    # Level one is the catalogue minimum; keep it mild if no lower
                    # level exists and the user explicitly requested a new meal type.
                    if D[old]["spice_level"]==1 and meal_context(t) is None:
                        return await finish("This dish is already at the lowest listed spice level. Would you like a different mild dish?","clarify")
                    p["max_spice"]=max(1,D[old]["spice_level"]-1)
                for k,v in cons.items():p.setdefault(k,v)
                # Never loosen an earlier explicit price, ETA or allergy limit.
                for k in ("max_total","max_eta"):
                    if k in cons and k in p:p[k]=min(cons[k],p[k])
                p["exclude_allergens"]=sorted(set(cons.get("exclude_allergens",[]))|set(p.get("exclude_allergens",[])))
        else: old=None
        category=meal_context(t,old)
        if t in ("something nice","something","food","order food","i am hungry","hi","hello") or (p.get("clarify") and len(p)==1):
            return await finish("What kind of food would you like — biryani, a light meal, or something spicy?","clarify")
        if not p and not any(w in t for w in ("lunch","dinner","breakfast","jain","vegetarian","food","meal","order","usual")):
            return await finish("What dish or cuisine are you craving?","clarify")
        allergens=set(profile["allergens"])|set(p.get("exclude_allergens",[]))
        query=p.get("query","")
        if any(w in query for w in ("prawn","crab","shrimp")) and "shellfish" in allergens or "egg" in query and "egg" in allergens or "peanut" in query and "peanut" in allergens:
            return await finish("I can't add that dish because it conflicts with your recorded allergy. Would you like a different dish?","refusal")
        if p.get("cuisine")=="chinese" and "soy" in allergens:
            return await finish("Chinese dishes may contain soy. I won't risk adding an item without reliable soy-free preparation information. Would you prefer another cuisine?","refusal")
        f={k:v for k,v in p.items() if k in ("query","cuisine","restaurant_name","diet","exclude_allergens","max_eta","min_spice","max_spice")}
        if "max_total" in p:f["max_price"]=p["max_total"]//qty
        elif qty==1:f["max_price"]=profile["budget"]
        if f.get("max_price",1)<1:return await finish("Your total budget is too small for that quantity.","refusal")
        r=await call("search_restaurants",**f)
        matches=[d for restaurant in (r.get("restaurants") or []) for d in restaurant["matching_dishes"]]
        matches=category_matches(matches,category,old)
        if not matches and ("restaurant_name" in f or "query" in f):
            alt_filters={k:v for k,v in f.items() if k not in ("restaurant_name","query")}
            alt=await call("search_restaurants",**alt_filters)
            choices=category_matches([d for rr in (alt.get("restaurants") or []) for d in rr["matching_dishes"]],category,old)
            if choices:
                choices.sort(key=lambda d:(d["price"],-d["rating"]))
                option=choices[0]
                return await finish(f"I couldn't find that exact choice in your city. A possible alternative is {option['name']} from {option['restaurant_name']} (₹{option['price']} each, {option['eta_minutes']} min). Would you like to order that instead? Say the dish name to select it.","refusal")
        if not matches:return await finish("No matching dish meets all your constraints. Would you like to adjust the cuisine, time or price (not allergy or diet restrictions)?","refusal")
        # Prefer light food for light lunch, otherwise quality, then lower total.
        matches.sort(key=lambda d:(0 if "light" in t and any(w in d["name"].lower() for w in ("salad","idli","khichdi","upma","sprouts")) else 1,-d["rating"],d["price"],d["eta_minutes"]))
        if qty>=10:matches.sort(key=lambda d:(-d["rating"],-d["price"]))
        dish=matches[0]
        menu_args={k:v for k,v in f.items() if k not in ("cuisine","restaurant_name")}
        menu=await call("get_menu",restaurant_id=dish["restaurant_id"],**menu_args)
        if not any(x["id"]==dish["id"] for x in (menu.get("dishes") or [])):return await finish("The dish is unavailable. Please try another option.","refusal")
        r=await call("add_to_cart",dish_id=dish["id"],quantity=qty,operation="replace" if old else "new",replace_dish_id=old,max_total=p.get("max_total"),max_eta=p.get("max_eta"),diet=p.get("diet"),exclude_allergens=p.get("exclude_allergens"))
        if not r["ok"]:return await finish(r["error"],"refusal")
        return await ask_preview()
