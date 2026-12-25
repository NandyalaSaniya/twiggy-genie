"""Additional behavioral checks through the chat endpoint."""
import httpx,os,json
base=os.getenv("TEST_BASE_URL","http://127.0.0.1:8000")
with httpx.Client(trust_env=False,timeout=45) as h:
    profile={"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":1900}
    t=h.post(base+"/api/eval/token",json=profile).raise_for_status().json()["token"]
    headers={"Authorization":"Bearer "+t}
    def turn(text):
        r=h.post(base+"/api/chat",headers=headers,json={"message":text}).raise_for_status()
        e=[json.loads(l[6:]) for l in r.text.splitlines() if l.startswith("data: ")]
        return next(x["outcome"] for x in reversed(e) if x["type"]=="done"),e
    def cart():return h.get(base+"/api/cart",headers=headers).json()["cart"]
    def orders():return h.get(base+"/api/orders",headers=headers).json()["orders"]
    assert turn("something spicy vegetarian")[0]=="preview"
    old=cart()["items"][0];assert old["spice_level"]>=4
    assert turn("make it two")[0]=="preview"
    assert cart()["items"][0]["quantity"]==2
    assert turn("swap it for something less spicy")[0]=="preview"
    assert cart()["items"][0]["id"]!=old["id"] and cart()["items"][0]["spice_level"]<old["spice_level"]
    assert not orders()
    assert turn("something nice")[0]=="clarify"
    assert turn("yes")[0]=="clarify" and not orders()
    assert turn("preview my cart")[0]=="preview"
    assert turn("yes")[0]=="placed" and len(orders())==1
    assert turn("my usual")[0]=="preview"
    assert len(orders())==1
    print("PASS chat: quantity edit, lower-spice replacement, ambiguous request invalidates old approval, final confirmation, safe usual-order memory")
