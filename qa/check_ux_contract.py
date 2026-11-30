"""Static HTML/token checks only. Does not replace a rendered browser review."""
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
import re

root = Path(__file__).resolve().parents[1]


class Page(HTMLParser):
    def __init__(self):
        super().__init__();self.ids=[];self.scripts=[]

    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if attrs.get("id"):self.ids.append(attrs["id"])
        if tag=="script" and attrs.get("src"):self.scripts.append(attrs["src"])


page=Page();page.feed((root/"web/index.html").read_text(encoding="utf-8"))
assert all(count==1 for count in Counter(page.ids).values()), "Duplicate IDs"
required={"monitor-valid-count","monitor-buy-count","monitor-sell-count","monitor-watch-count",
          "monitor-facts-context","monitor-threshold-note","market-study-confidence"}
assert required <= set(page.ids), "Missing UI elements"
for script in page.scripts:assert (root/"web"/script.lstrip("/")).is_file(), "Missing script asset"
css=(root/"web/style.css").read_text(encoding="utf-8")
tokens=dict(re.findall(r"--([a-z-]+):\s*(#[a-fA-F0-9]{6})",css))


def luminance(color):
    channels=[int(color[i:i+2],16)/255 for i in [1,3,5]]
    linear=[value/12.92 if value<=.04045 else ((value+.055)/1.055)**2.4 for value in channels]
    return sum(value*weight for value,weight in zip(linear,[.2126,.7152,.0722]))


for text,background in [("ink","surface"),("muted","surface"),("accent","detail"),("control-ink","accent")]:
    light,dark=sorted([luminance(tokens[text]),luminance(tokens[background])],reverse=True)
    contrast=(light+.05)/(dark+.05)
    assert contrast>=4.5, "Token contrast below 4.5"
    print("{} / {}: {:.2f}:1".format(text,background,contrast))
print("Static UI contract: passed; rendered states, responsive layout and touch remain separate checks.")
