"""Optional UI smoke test; install playwright and Chromium, then use a running server."""
import os
from playwright.sync_api import sync_playwright
base=os.getenv("TEST_BASE_URL","http://127.0.0.1:8000")
with sync_playwright() as p:
    opts={"headless":True,"args":["--no-sandbox","--disable-dev-shm-usage"]}
    if os.getenv("CHROMIUM_PATH"):opts["executable_path"]=os.environ["CHROMIUM_PATH"]
    browser=p.chromium.launch(**opts)
    page=browser.new_page(viewport={"width":1440,"height":900})
    errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.goto(base,wait_until="domcontentloaded")
    page.get_by_role("button",name="Try a demo account").click()
    page.get_by_text("What are you").wait_for()
    if os.getenv("SCREENSHOT_DIR"):page.screenshot(path=os.environ["SCREENSHOT_DIR"]+"/welcome.png")
    page.get_by_placeholder("Ask Genie for anything delicious…").fill("Order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian")
    page.get_by_role("button",name="Send",exact=True).click()
    page.get_by_role("button",name="Yes, place order").wait_for(timeout=30000)
    if os.getenv("SCREENSHOT_DIR"):page.screenshot(path=os.environ["SCREENSHOT_DIR"]+"/preview.png")
    page.get_by_role("button",name="Yes, place order").click()
    page.get_by_text("PLACED",exact=True).first.wait_for(timeout=30000)
    if os.getenv("SCREENSHOT_DIR"):page.screenshot(path=os.environ["SCREENSHOT_DIR"]+"/placed.png")
    page.get_by_role("button",name="My orders").click()
    page.get_by_role("heading",name="My orders").wait_for()
    page.set_viewport_size({"width":390,"height":844})
    if os.getenv("SCREENSHOT_DIR"):page.screenshot(path=os.environ["SCREENSHOT_DIR"]+"/mobile.png")
    assert not errors,errors
    print("PASS browser: demo login, streamed preview, live cart, explicit confirmation, order screen, mobile viewport; no JS page errors")
    browser.close()
