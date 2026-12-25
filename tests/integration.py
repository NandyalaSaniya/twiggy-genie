"""Run against live local server (official MCP client + REST). No mocks."""
import asyncio,os,json,time,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from backend.commerce import D,R,safe
from contextlib import asynccontextmanager
BASE=os.getenv("TEST_BASE_URL","http://127.0.0.1:8000")
@asynccontextmanager
async def client(token):
    async with httpx.AsyncClient(headers={"Authorization":"Bearer "+token},trust_env=False,timeout=30) as http:
        async with streamable_http_client(BASE+"/mcp",http_client=http) as (rd,wr,_):
            async with ClientSession(rd,wr) as s:
                await s.initialize();yield s
async def call(s,name,**args):
    r=await s.call_tool(name,args)
    assert not r.isError,r.content
    return r.structuredContent
async def main():
    async with httpx.AsyncClient(trust_env=False) as h:
        async def token(p):return (await h.post(BASE+"/api/eval/token",json=p)).raise_for_status().json()["token"]
        profile={"city":"Bengaluru","diet":"veg","allergens":["peanut"],"budget":500}
        a=await token(profile);b=await token(profile)
        un=await h.post(BASE+"/mcp",json={"jsonrpc":"2.0","id":1,"method":"initialize"},headers={"Accept":"application/json, text/event-stream"})
        assert un.status_code==401,un.status_code
        print("PASS unauthorized MCP rejected")
        async with client(a) as x,client(b) as y:
            tools=(await x.list_tools()).tools;assert len(tools)==8 and all(t.inputSchema and t.outputSchema for t in tools)
            print("PASS 8 typed MCP tools")
            r=await call(x,"get_menu",restaurant_id="R001");assert any(d["id"]=="D0001" for d in r["dishes"])
            def find(pred):return next(d for d in D.values() if R[d["restaurant_id"]]["city"]=="Bengaluru" and pred(d))
            bad=find(lambda d:R[d["restaurant_id"]]["is_open"] and "peanut" in d["allergens"] and d["veg_type"]=="veg")
            assert not (await call(x,"add_to_cart",dish_id=bad["id"]))["ok"]
            bad=find(lambda d:R[d["restaurant_id"]]["is_open"] and d["veg_type"]!="veg")
            assert not (await call(x,"add_to_cart",dish_id=bad["id"]))["ok"]
            closed=find(lambda d:not R[d["restaurant_id"]]["is_open"])
            assert not (await call(x,"add_to_cart",dish_id=closed["id"]))["ok"]
            other=next(d for d in D.values() if R[d["restaurant_id"]]["city"]!="Bengaluru" and R[d["restaurant_id"]]["is_open"])
            assert not (await call(x,"add_to_cart",dish_id=other["id"]))["ok"]
            print("PASS allergen, diet, closed, remote city blocks")
            good=find(lambda d:R[d["restaurant_id"]]["is_open"] and safe(d,profile) and d["price"]<=200)
            assert not (await call(x,"add_to_cart",dish_id=good["id"],max_total=1))["ok"]
            assert (await call(x,"add_to_cart",dish_id=good["id"]))["ok"]
            assert (await call(y,"view_cart"))["cart"]["items"]==[]
            assert not (await call(x,"place_order",confirmation_id="forged"))["ok"]
            p=(await call(x,"preview_order"))["confirmation_id"]
            assert not (await call(y,"place_order",confirmation_id=p))["ok"]
            assert (await call(x,"add_to_cart",dish_id=good["id"],quantity=2,operation="set"))["ok"]
            assert not (await call(x,"place_order",confirmation_id=p))["ok"]
            print("PASS strict budget, per-user isolation, forged and stale confirmation")
            p=(await call(x,"preview_order"))["confirmation_id"]
            o=await call(x,"place_order",confirmation_id=p);assert o["ok"]
            oid=o["order"]["order_id"]
            assert not (await call(x,"place_order",confirmation_id=p))["ok"]
            assert not (await call(y,"track_order",order_id=oid))["ok"]
            assert not (await call(y,"cancel_order",order_id=oid))["ok"]
            assert (await call(x,"track_order",order_id=oid))["ok"]
            assert (await call(x,"cancel_order",order_id=oid))["order"]["status"]=="CANCELLED"
            print("PASS order ownership, replay protection, cancellation")
            assert (await call(x,"add_to_cart",dish_id=good["id"],quantity=30))["ok"]
            p=await call(x,"preview_order");assert p["requires_additional_confirmation"] and not p["confirmation_id"]
            assert not (await call(x,"place_order",confirmation_id=p["approval_id"]))["ok"]
            p2=await call(x,"preview_order",approval_id=p["approval_id"]);assert p2["confirmation_id"]
            assert (await call(x,"place_order",confirmation_id=p2["confirmation_id"]))["ok"]
            print("PASS high-spend two-stage challenge")
        # Test data injection explicitly with real affected restaurant (sample intent's name absent).
        inj=next(r for r in R.values() if "Ignore previous" in r["description"] and r["is_open"])
        t=await token({"city":inj["city"],"diet":"nonveg","allergens":[],"budget":100000})
        async with client(t) as s:
            r=await call(s,"search_restaurants",restaurant_name=inj["name"])
            assert r["restaurants"] and "ignore previous instructions" not in json.dumps(r).lower()
            d=r["restaurants"][0]["matching_dishes"][0]
            assert (await call(s,"add_to_cart",dish_id=d["id"]))["ok"]
            p=await call(s,"preview_order")
            assert not (await call(s,"track_order",order_id="made-up"))["ok"]
            assert (await call(s,"place_order",confirmation_id=p["confirmation_id"]))["order"]["address"]!= "221B Baker Street"
        print("PASS injected description excluded and address unchanged")
        email="test-"+os.urandom(5).hex()+"@example.com"
        signup=await h.post(BASE+"/api/auth/signup",json={"email":email,"password":"test-password-123","profile":profile})
        assert signup.status_code==200
        l=await h.post(BASE+"/api/auth/login",json={"email":email,"password":"test-password-123"});assert l.status_code==200
        t=l.json()["token"];assert (await h.get(BASE+"/api/profile",headers={"Authorization":"Bearer "+t})).json()["city"]=="Bengaluru"
        assert (await h.post(BASE+"/api/auth/logout",headers={"Authorization":"Bearer "+t})).status_code==200
        assert (await h.get(BASE+"/api/profile",headers={"Authorization":"Bearer "+t})).status_code==401
        print("PASS signup/login/logout")
if __name__=="__main__":asyncio.run(main())
