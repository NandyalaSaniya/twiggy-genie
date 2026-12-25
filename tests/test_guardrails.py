"""White-box invariants requiring no network, including exact expiry and concurrent writes."""
import os,tempfile,unittest,time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
tmp=tempfile.TemporaryDirectory()
os.environ["DATABASE_URL"]="sqlite:///"+str(Path(tmp.name)/"unit.db")
from backend import store,commerce as c
class Guardrails(unittest.TestCase):
    @classmethod
    def setUpClass(cls):store.init()
    def setUp(self):
        import secrets
        self.p=c.Profile(city="Bengaluru",diet="veg",allergens=["peanut"],budget=500).model_dump()
        self.uid=store.identify(store.create_user(secrets.token_hex(8)+"@example.com","password123",self.p))
        self.d=next(d for d in c.D.values() if c.R[d["restaurant_id"]]["city"]=="Bengaluru" and c.R[d["restaurant_id"]]["is_open"] and c.safe(d,self.p) and d["price"]<250)
        self.assertTrue(c.add(self.uid,self.d["id"]).ok)
    def test_confirmation_expiry(self):
        p=c.preview(self.uid)
        with store.state(self.uid,True) as s:s["confirmation"]["expires"]=time.time()-1
        self.assertFalse(c.place(self.uid,p.confirmation_id).ok)
    def test_concurrent_replay(self):
        p=c.preview(self.uid)
        with ThreadPoolExecutor(2) as ex:results=list(ex.map(lambda _:c.place(self.uid,p.confirmation_id),range(2)))
        self.assertEqual(sum(x.ok for x in results),1)
    def test_profile_revalidation(self):
        p=c.preview(self.uid)
        with store.state(self.uid,True) as s:s["profile"]["city"]="Delhi"
        self.assertFalse(c.place(self.uid,p.confirmation_id).ok)
    def test_etaminimum_and_total(self):
        c.add(self.uid,self.d["id"],operation="new",quantity=1,max_eta=1)
        self.assertEqual(c.view(self.uid).cart.items[0].quantity,1)
        self.assertFalse(c.add(self.uid,self.d["id"],operation="set",quantity=2,max_total=1).ok)
    def test_lifecycle(self):
        o=c.place(self.uid,c.preview(self.uid).confirmation_id).order
        for i,stage in enumerate(c.STAGES):
            with store.state(self.uid,True) as s:s["orders"][o.order_id]["created_at"]=time.time()-i*12-0.1
            self.assertEqual(c.track(self.uid,o.order_id).order.status,stage)
        self.assertFalse(c.cancel(self.uid,o.order_id).ok)
    def test_unknown_allergen(self):
        self.assertFalse(c.add(self.uid,self.d["id"],exclude_allergens=["unknown"]).ok)
    def test_jain_and_egg(self):
        self.assertFalse(c.safe(self.d,{**self.p,"diet":"jain"}) if not self.d["jain_friendly"] else False)
        egg=next(d for d in c.D.values() if d["veg_type"]=="egg")
        self.assertFalse(c.safe(egg,self.p))
        self.assertTrue(c.safe(egg,{**self.p,"diet":"eggetarian","allergens":[]})) 
if __name__=="__main__":unittest.main(verbosity=2)
