import base64
import json
import subprocess
import time
import urllib.request
from websockets.sync.client import connect

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"

class Browser:
    def __init__(self, profile, port=9333, size=(1366, 768), headless=True):
        args = [CHROME, "--remote-debugging-port=%d" % port, "--user-data-dir=" + profile,
                "--window-size=%d,%d" % size, "--hide-scrollbars", "--no-first-run", "--disable-gpu",
                "--force-device-scale-factor=1", "--autoplay-policy=no-user-gesture-required", "about:blank"]
        if headless:
            args.insert(1, "--headless=new")
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                tabs = json.load(urllib.request.urlopen("http://127.0.0.1:%d/json" % port))
                break
            except OSError:
                time.sleep(.1)
        page = next(t for t in tabs if t["type"] == "page")
        self.ws = connect(page["webSocketDebuggerUrl"], max_size=200_000_000)
        self.n = 0
        self.frames = None          # screencast frames (timestamp, base64 jpeg) while recording
        self.call("Page.enable"); self.call("Runtime.enable")
        self.size = size
        self.call("Emulation.setDeviceMetricsOverride", width=size[0], height=size[1], deviceScaleFactor=1, mobile=False)

    def _event(self, msg):
        """Keep screencast frames and acknowledge them (Chrome stops sending until each frame is acknowledged)."""
        if msg.get("method") == "Page.screencastFrame":
            params = msg["params"]
            if self.frames is not None:
                self.frames.append((params["metadata"]["timestamp"], params["data"]))
            self.n += 1
            self.ws.send(json.dumps(dict(id=self.n, method="Page.screencastFrameAck", params={"sessionId": params["sessionId"]})))

    def call(self, method, **params):
        self.n += 1; ident = self.n
        self.ws.send(json.dumps(dict(id=ident, method=method, params=params)))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == ident:
                if "error" in msg: raise RuntimeError(msg["error"])
                return msg.get("result", {})
            self._event(msg)

    def pump(self, seconds):
        """Wait while still receiving (and acknowledging) screencast frames."""
        end = time.time() + seconds
        while True:
            left = end - time.time()
            if left <= 0:
                return
            try:
                self._event(json.loads(self.ws.recv(timeout=left)))
            except TimeoutError:
                return

    def start_screencast(self, every=5, quality=82):
        self.frames = []
        self.call("Page.startScreencast", format="jpeg", quality=quality, maxWidth=self.size[0],
                  maxHeight=self.size[1], everyNthFrame=every)

    def stop_screencast(self):
        self.call("Page.stopScreencast")
        frames, self.frames = self.frames or [], None
        return frames

    def js(self, code, await_promise=False):
        r = self.call("Runtime.evaluate", expression=code, returnByValue=True, awaitPromise=await_promise)
        if "exceptionDetails" in r: raise RuntimeError(r["exceptionDetails"])
        return r.get("result", {}).get("value")

    def goto(self, url, wait=1.5):
        self.call("Page.navigate", url=url); time.sleep(wait)

    def wait_for(self, expr, timeout=20):
        end = time.time() + timeout
        while time.time() < end:
            if self.js(expr): return True
            time.sleep(.15)
        raise TimeoutError(expr)

    def shot(self, path=None):
        data = base64.b64decode(self.call("Page.captureScreenshot", format="png")["data"])
        if path: open(path, "wb").write(data)
        return data

    def close(self):
        try: self.call("Browser.close")
        except Exception: pass
        self.proc.terminate()
