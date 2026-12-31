# SPDX-License-Identifier: GPL-3.0-or-later
"""What every page of the status site shares (k4all#394): the layout, the
colours, the typeface and the signs, the escaping, the links that are allowed,
and the warning of a page that is out of date. The pages have no library and make no
request. The home page is at the root (home_html.py), the status pages are in the folder
releases/, and docs-site-add.sh adds docs/. All have the same bar at the top.

A page is made of tag(), which escapes every text that is not made by tag()
itself. So a text from outside can be passed on as it is, but it is never put
into a style, a script or an attribute with a meaning: a link goes through
Links, and every string of the facts through without_secrets().
"""

import base64
import hashlib
import html
import json
import os
import re
import urllib.parse

# A new page comes after the runs of the other jobs, and at two times of the day. GitHub
# starts all of them hours late, and leaves some out: a day without any means that it stopped.
OLD_AFTER_HOURS = 26

NAME = "k4all"
OURS = "https://github.com/gpillon/k4all"
RUNS = OURS + "/actions/workflows/status-page.yaml"
# The folder of the status pages. status.json and history.json stay above it: programs read
# them there, and the next run finds them there in the artifact.
FOLDER = "releases"
# The links at the end of each status page, by their key in the texts. docs/ is the documentation
# of the releases: docs-site-add.sh puts it there, or a page that says why it is not there.
FOOTER = (("repository", OURS), ("docs", "../docs/"),
          ("releases", OURS + "/releases"), ("wiki", OURS + "/wiki"), ("data", "../status.json"),
          ("runs", RUNS))


def place(name):
    """Where a file of the status site is, from the root of the site."""
    return "%s/%s" % (FOLDER, name) if name.endswith(".html") else name


# --- HTML ------------------------------------------------------------------------
class Html(str):
    """Text that is HTML already."""


def _flat(children):
    for child in children:
        if isinstance(child, (list, tuple)):
            yield from _flat(child)
        elif child is not None:
            yield child if isinstance(child, Html) else html.escape(str(child), quote=True)


def tag(name, /, *children, **attributes):
    """An element. children: elements, texts, lists of them, or None. An
    attribute is written class_ or data_made; True is one without a value, None
    is none."""
    given = []
    for key, value in attributes.items():
        key = key.rstrip("_").replace("_", "-")
        if value is True:
            given.append(" " + key)
        elif value is not None:
            given.append(' %s="%s"' % (key, html.escape(str(value), quote=True)))
    start = "<%s%s>" % (name, "".join(given))
    if name in ("br", "link", "meta"):
        return Html(start)
    return Html("%s%s</%s>" % (start, "".join(_flat(children)), name))


# --- what must not get out ---------------------------------------------------------
REMOVED = "[removed]"
# Private addresses, and names that only a private network knows. The lab
# redacts its own settings (bootc/tests/lab/lab-redact.py); this is for the
# texts that a page takes from elsewhere.
SECRET = re.compile(
    r"(?<![\d.])(?:(?:10|127)(?:\.\d{1,3}){3}"
    r"|(?:169\.254|192\.168|172\.(?:1[6-9]|2\d|3[01])|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))"
    r"(?:\.\d{1,3}){2})(?!\.?\d)(?:/\d{1,2})?"
    r"|(?<![\w:])f(?:[cd][0-9a-f]{2}|e[89ab][0-9a-f]):[0-9a-f:]+(?:/\d{1,3})?"
    r"|(?<![\w.-])(?:[\w-]+\.)+(?:lan|local|localdomain|internal|intranet|corp|home|home\.arpa)"
    r"(?![\w-]|\.\w)", re.I)


# Letters that nobody sees: control characters, and those that turn the
# direction of a text or have no width.
UNSEEN = re.compile("[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x7f-\\x9f\\u00ad\\u061c\\u200b-\\u200f"
                    "\\u2028-\\u202e\\u2060-\\u206f\\ufeff]")


def without_secrets(value):
    """``value``, with every private address and name in its texts replaced, and
    without the letters that could hide one."""
    if isinstance(value, str):
        return SECRET.sub(REMOVED, UNSEEN.sub("", value))
    if isinstance(value, list):
        return [without_secrets(each) for each in value]
    if isinstance(value, dict):
        return {key: without_secrets(each) for key, each in value.items()}
    return value


# --- links -------------------------------------------------------------------------------
LINK = re.compile(r"https://([a-z0-9.-]+)(/[A-Za-z0-9._~!$&()*+,;=:@%/-]*)"
                  r"(\?[A-Za-z0-9._~!$&()*+,;=:@%/?-]*)?(#[A-Za-z0-9._-]*)?")


class Links:
    """The places a page may link to: everything of gpillon on GitHub, and
    ``places``, {(host, start of the path)}."""

    def __init__(self, places=()):
        self.places = {("github.com", "/gpillon/")} | set(places)

    def safe(self, link):
        """``link`` when it goes to one of the places, else None."""
        match = LINK.fullmatch(link) if isinstance(link, str) else None
        if not match:
            return None
        host, path = match.group(1), match.group(2)
        # a browser goes up one folder for .. and for %2e%2e
        parts = [urllib.parse.unquote(part) for part in path.split("/")]
        if any(part in (".", "..") or "/" in part or "\\" in part for part in parts):
            return None
        plain = urllib.parse.unquote(link)
        if without_secrets(plain) != plain:
            return None
        if any(host == known and path.startswith(start) for known, start in self.places):
            return link
        return None


def is_ours(link):
    return Links().safe(link) is not None


# --- dates --------------------------------------------------------------------------------
def day(texts, date, today, weekday=False):
    """``date`` in words; the year only when it is not the one of ``today``."""
    words = "%d %s" % (date.day, texts["months"][date.month - 1])
    if weekday:
        words = "%s %s" % (texts["weekdays"][date.weekday()], words)
    return words if today is not None and date.year == today.year else "%s %d" % (words, date.year)


# --- the look -----------------------------------------------------------------------------------
# page and card are the two grounds, link the blue of the release line, of the links
# and of the filled button. The four colours of a state stay apart for people who do
# not see red or green, by their lightness and by the blue in the green one: the
# tests measure it. on-X is the colour of what is drawn on X, edge the line around
# the yellow and the neutral signs.
PALETTE = {
    "light": {"page": "#ffffff", "card": "#edf3fa", "text": "#10243e", "quiet": "#4a5c72",
              "link": "#1d4ed0", "edge": "#64768c", "rule": "#ccd8e5",
              "red": "#b3121f", "on-red": "#ffffff", "orange": "#dd6a06", "on-orange": "#10243e",
              "yellow": "#ffd83d", "on-yellow": "#10243e", "green": "#0b6b75",
              "on-green": "#ffffff"},
    "dark": {"page": "#0b1829", "card": "#13263f", "text": "#e9f0f8", "quiet": "#a9bacf",
             "link": "#8db4ff", "edge": "#7f93ab", "rule": "#2b4160",
             "red": "#ff6b6e", "on-red": "#0b1829", "orange": "#ff9f3f", "on-orange": "#0b1829",
             "yellow": "#fff08a", "on-yellow": "#0b1829", "green": "#35a7a8",
             "on-green": "#0b1829"},
}


def _variables(mode):
    return "".join("--%s:%s;" % pair for pair in PALETTE[mode].items())


# Sofia Sans 4.101, drawn for the signs and the timetables of the city of Sofia.
# fonts/README.md says how the file was made; its licence is next to it.
FONT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts", "SofiaSans.woff2")


def _typeface():
    """The @font-face with the font in it: a page loads nothing. Without the
    file, the page has the typeface of the device."""
    try:
        with open(FONT, "rb") as fh:
            data = base64.b64encode(fh.read()).decode()
    except OSError:
        return ""
    return ('@font-face{font-family:"Sofia Sans";font-weight:400 800;font-display:block;'
            'src:url(data:font/woff2;base64,%s) format("woff2")}\n' % data)


# The signs: (outline, what is drawn in it). A state has its own outline, so it is
# never its colour alone that tells it; the others are rings. The words are always
# next to a sign, so a screen reader passes over it.
_RING = "M10 2a8 8 0 1 0 0 16 8 8 0 0 0 0-16z"
SIGNS = {
    "red": ("M6.3 1h7.4L19 6.3v7.4L13.7 19H6.3L1 13.7V6.3z", "M7 7l6 6M13 7l-6 6"),
    "orange": ("M10 .6 19.4 10 10 19.4.6 10z", "M8 7v6M12 7v6"),
    "yellow": ("M3.5 1.5h13a2 2 0 0 1 2 2v13a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2v-13a2 2 0 0 1 2-2z",
               "M10 9.4V14M10 6v.1"),
    "green": ("M10 1a9 9 0 1 0 0 18 9 9 0 0 0 0-18z", "M5.9 10.4l2.8 2.8 5.4-5.8"),
    "ring": (_RING, None), "running": (_RING, "M8.4 6.9l4.8 3.1-4.8 3.1z"),
    "clock": (_RING, "M10 6v4.2l2.7 1.6"), "hold": (_RING, "M8.2 7.4v5.2M11.8 7.4v5.2"),
    "dash": (_RING, "M7 10h6"), "check": (_RING, "M6.8 10.2l2.2 2.2 4.2-4.5"),
    "cross": (_RING, "M7.4 7.4l5.2 5.2M12.6 7.4l-5.2 5.2"), "unknown": (_RING, None),
}


def sign(name, *classes):
    """A sign as an element of its own, drawn in the colours of its classes."""
    outline, inside = SIGNS[name]
    return tag("svg", tag("path", class_="outline", d=outline),
               tag("path", class_="inside", d=inside) if inside else None,
               viewBox="0 0 20 20", aria_hidden="true",
               class_=" ".join(("sign", name) + classes))


# What the home page and the small pages of the documentation have too.
BASIS = _typeface() + ":root{color-scheme:light dark;" + _variables("light") + """}
@media (prefers-color-scheme:dark){:root{""" + _variables("dark") + """}}
*,::before,::after{box-sizing:border-box}
html{-webkit-text-size-adjust:100%;text-size-adjust:100%}
body{margin:0;background:var(--page);color:var(--text);
font:400 1.0625rem/1.5 "Sofia Sans",system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
overflow-wrap:break-word}
.wide{width:min(72rem,100% - 3rem);margin-inline:auto}
a{color:var(--link);text-underline-offset:.18em;text-decoration-thickness:1px}
a:hover{text-decoration-thickness:2px}
a:focus-visible,summary:focus-visible{outline:3px solid var(--link);outline-offset:3px;
border-radius:2px}
.bar{display:flex;flex-wrap:wrap;gap:0 2rem;align-items:center;justify-content:space-between;
padding-block:1rem}
.bar .name{color:var(--text);font-size:1.5rem;font-weight:800;line-height:1.2;letter-spacing:-.02em;
text-decoration:none}
.bar .doors-of{display:flex;gap:0 1.6rem}
.bar .doors-of a{padding:.2rem 0;border-bottom:.1875rem solid transparent;text-decoration:none}
.bar .doors-of a:hover{border-color:var(--rule)}
.bar .doors-of a[aria-current]{color:var(--text);font-weight:700;border-color:var(--link)}
@media (max-width:60rem){
body{font-size:1rem}
.wide{width:calc(100% - 2.25rem)}
.bar{padding-block:.75rem}
.bar .doors-of{gap:0 1.1rem}
}
"""

STYLE = BASIS + """
h1,h2,h3,p,ul,ol,dl,dd,table{margin:0;padding:0}
ul,ol{list-style:none}
h2{font-size:1.625rem;font-weight:700;line-height:1.2;letter-spacing:-.01em}
h3{font-size:1.25rem;font-weight:700;line-height:1.3}
.quiet{color:var(--quiet)}
.unseen{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);
white-space:nowrap}

.sign{width:1.25em;height:1.25em;flex:none;fill:none;stroke:var(--edge);stroke-width:1.7;
stroke-linecap:round;stroke-linejoin:round}
.sign .inside{stroke-width:2.2}
.running .inside{fill:var(--edge);stroke-width:1}
.sign.unknown .outline{stroke-dasharray:2.6 2.45;stroke-linecap:butt}
.sign.red .outline{fill:var(--red);stroke:none}
.sign.red .inside{stroke:var(--on-red)}
.sign.orange .outline{fill:var(--orange);stroke:none}
.sign.orange .inside{stroke:var(--on-orange)}
.sign.yellow .outline{fill:var(--yellow);stroke-width:1}
.sign.yellow .inside{stroke:var(--on-yellow)}
.sign.green .outline{fill:var(--green);stroke:none}
.sign.green .inside{stroke:var(--on-green)}
.state{display:flex;gap:.45em;align-items:flex-start}
.state .sign{margin-top:.07em}

.head{background:var(--card);overflow:hidden}
.mast{display:flex;flex-wrap:wrap;gap:.15rem 2rem;align-items:baseline;
justify-content:space-between;padding-block:1rem 0}
.mast h1{font-size:1.75rem;font-weight:400;line-height:1.2}
.mast p,.mast .made{color:var(--quiet)}
.mast nav{display:flex;flex-wrap:wrap;gap:0 1.6rem}
.mast nav a{text-decoration:none;padding:.2rem 0;border-bottom:.1875rem solid transparent}
.mast nav a:hover{border-color:var(--rule)}
.mast nav a[aria-current]{color:var(--text);font-weight:700;border-color:var(--link)}
.mast .made{flex-basis:100%;margin-top:.35rem}

.condition{display:flex;gap:.5em;align-items:flex-start;margin-top:2.25rem;font-size:2.25rem;
font-weight:700;line-height:1.15;letter-spacing:-.015em;text-wrap:balance}
.condition .sign{width:1.1em;height:1.1em;margin-top:.02em}
.counts{display:flex;flex-wrap:wrap;gap:.2rem 1.5rem;margin-top:.6rem;padding-left:3.7rem}

.lead{color:var(--quiet);margin-top:.35rem;padding-bottom:1.75rem;max-width:44rem}

.line{--rail:.625rem;--stop:1.75rem;display:grid;grid-template-columns:20rem 14.5rem minmax(0,1fr);
margin-top:2.1rem;padding-bottom:2rem}
.line.first{grid-template-columns:20rem minmax(0,1fr)}
.line h2{font-size:1.0625rem;font-weight:400;line-height:1.5;letter-spacing:0;color:var(--quiet)}
.line .version{height:3.75rem;font-size:3.5rem;font-weight:800;line-height:3.5rem;
letter-spacing:-.035em;white-space:nowrap}
.line .version.none{font-size:1.625rem;font-weight:400;letter-spacing:0;color:var(--quiet)}
.stops{display:grid;grid-auto-flow:column;grid-auto-columns:1fr}
.before .stops{margin-top:3.75rem}
.stop{position:relative;padding:calc(var(--stop) + .9rem) .75rem 0 0;font-size:1rem;line-height:1.35}
.stop:last-child{padding-right:0}
.stop b{display:block}
.stop span{color:var(--quiet)}
.stop .sign,.station .sign{position:absolute;z-index:1;top:.35rem;left:0;width:var(--stop);
height:var(--stop)}
.stop::before,.station::before,.stops.empty::before{content:"";position:absolute;left:0;right:0;
top:calc(.35rem + var(--stop)/2 - var(--rail)/2);height:var(--rail);background:var(--link)}
.before .stop:first-child::before{left:-50vw}
.before .stop{padding-right:.5rem}
.before .sign{top:calc(.35rem + var(--stop)/2 - .5rem);width:1rem;height:1rem}
.before .outline,.station .outline{fill:var(--card);stroke:var(--link)}
.before .outline{stroke-width:4}
.station{position:relative;height:calc(var(--stop) + .9rem)}
.station .outline{stroke-width:4.5}
.line.first .station::before{left:.5rem}
.stop.done .sign.check .outline{fill:var(--link);stroke:var(--link)}
.stop.done .sign.check .inside{stroke:var(--card)}
.stop.here .sign{--stop:2.25rem;top:.1rem}
.stop.here b,.stop.here span{color:var(--text)}
.stop.here span{font-weight:600}
.sign.live .outline{fill:var(--green);stroke:var(--green)}
.sign.live .inside{stroke:var(--on-green);fill:none}
.sign.live.running .inside{fill:var(--on-green)}
.stop.ahead .sign{fill:var(--card)}
.stop.here::before,.stop.ahead::before,.stops.empty::before{background:repeating-linear-gradient(
90deg,var(--edge) 0 .5rem,transparent .5rem 1rem);opacity:.55;height:.25rem;
top:calc(.35rem + var(--stop)/2 - .125rem)}
.stop:last-child::before{display:none}
.before .stop:last-child::before{display:block}
.stops.empty{position:relative;height:calc(var(--stop) + .9rem)}
.stops.empty::before{right:40%}
.line .said{line-height:1.45}
.now .said{padding-right:1.5rem}
.now .said p+p,.now .said details{margin-top:.1rem}
.now .links{margin-top:.6rem}
.next .thing{margin-top:1.75rem;padding:0;grid-template-columns:23.75rem 1fr;gap:.35rem 1.25rem}
.next dl div{display:block}
.next dl div+div{margin-top:.5rem}

main>.wide>section{margin-top:2.5rem}
main>.wide>section>h2+*{margin-top:.6rem}
main>.wide>section>h2+.things{margin-top:.8rem}
.thing{display:grid;grid-template-columns:7fr 5fr;gap:.35rem 3rem;padding:1.35rem 0}
.thing:first-child{padding-top:0}
.thing+.thing{border-top:1px solid var(--rule)}
.thing h3{display:flex;gap:.6em;align-items:flex-start;grid-column:1/-1}
.thing h3 .sign{margin-top:.03em}
.thing.open h3{font-size:1.4375rem;line-height:1.25}
.thing .said{max-width:44rem}
.thing h3~*{padding-left:2.3rem}
.thing.open h3~*{padding-left:2.65rem}
.notes{display:grid;grid-template-columns:1fr 1fr;gap:1.5rem 3rem}
.notes .thing{display:block;padding:0;border:0}
.notes dl{margin-top:.15rem}
.notes dl div{display:flex;gap:0 .75rem}
.step{margin-top:.6rem}
.notes .step{margin-top:.15rem}
.step b{margin-right:.25rem}
.links{display:flex;flex-wrap:wrap;gap:.6rem 1.1rem;align-items:center;margin-top:.9rem}
.notes .links{margin-top:.35rem}
.links+.quiet{margin-top:.6rem}
blockquote{margin:.6rem 0 0;padding:.5rem .9rem;background:var(--card)}
code{font:600 .9375rem/1.5 ui-monospace,Consolas,monospace;background:var(--card);
padding:.35rem .6rem;display:inline-block;margin-top:.5rem;user-select:all}
.next code{background:var(--page)}
dl div{display:grid;grid-template-columns:8.5rem 1fr;gap:0 1rem;padding-block:.12rem}
dt{color:var(--quiet)}
dd,.state span{min-width:0}
summary{cursor:pointer;list-style:none;display:flex;gap:.5rem;align-items:flex-start;
width:fit-content}
summary::-webkit-details-marker{display:none}
summary::after{content:"";flex:none;width:.42em;height:.42em;margin-top:.38em;
border:solid var(--quiet);border-width:0 2px 2px 0;transform:rotate(45deg)}
details[open]>summary::after{margin-top:.6em;transform:rotate(225deg)}
.more{padding:.35rem 0 .25rem;color:var(--quiet)}

table{width:100%;table-layout:fixed;border-collapse:collapse;font-size:1rem;line-height:1.4}
th,td{padding:.34rem 1.25rem .34rem 0;text-align:left;vertical-align:top;font-weight:400}
th:last-child,td:last-child{padding-right:0}
thead th{padding-top:0;color:var(--quiet);border-bottom:2px solid var(--text)}
tbody tr{border-bottom:1px solid var(--rule)}
.label{display:none}
th>div>.quiet{margin-left:.2rem}
main>.wide>table,.releases{margin-top:1.5rem}
table~.quiet{margin-top:.9rem}
.c-component{width:28%}
.c-from,.c-to{width:15.5%}
.c-state{width:30.5%}
.c-released{width:10.5%}
.c-machine{width:42%}
.c-last{width:12%}
.c-result{width:23%}

.preparation h3{font-size:1.625rem;line-height:1.2}
.preparation h4,.preparation h5{margin:0;font-size:inherit}
.preparation h4{font-size:1.25rem;line-height:1.3}
.preparation h5{font-weight:400;color:var(--quiet)}
.preparation article{padding:1.35rem 0;border-bottom:1px solid var(--rule)}
.preparation dl{margin-top:.3rem}
.part{display:grid;grid-template-columns:8.5rem 1fr;gap:0 1rem;padding-block:.12rem}
.part>div{min-width:0}
.part li{padding-block:.1rem;max-width:44rem}
.part summary{font-weight:600;margin-top:.35rem}
.part .more{color:inherit}
.part .more p{margin-top:.35rem;color:var(--quiet)}

.releases{--rail:.625rem;--stop:1.75rem}
.release{position:relative;display:grid;grid-template-columns:11rem 1fr;gap:0 2rem;
padding:0 0 2.5rem 3rem}
.release::before{content:"";position:absolute;left:calc(var(--stop)/2 - var(--rail)/2);top:.9rem;
bottom:-.9rem;width:var(--rail);background:var(--link)}
.release:last-child::before{bottom:0}
.release>.sign{position:absolute;left:.25rem;top:.55rem;width:1.25rem;height:1.25rem}
.release>.sign .outline{fill:var(--page);stroke:var(--link);stroke-width:4}
.release.current>.sign{left:0;top:.3rem;width:var(--stop);height:var(--stop)}
.release.coming>.sign{left:0;top:.3rem;width:var(--stop);height:var(--stop)}
.release.coming>.sign .outline{stroke:var(--edge);stroke-width:1.7}
.release.coming::before{width:.25rem;left:calc(var(--stop)/2 - .125rem);opacity:.55;
background:repeating-linear-gradient(var(--edge) 0 .5rem,transparent .5rem 1rem)}
.release h3{font-size:1.625rem;font-weight:800;line-height:1.35;letter-spacing:-.025em}
.release.current h3,.release.coming h3{font-size:2.25rem;line-height:1.05}
.what{padding-top:.35rem;min-width:0}
.summary{max-width:44rem;margin-bottom:.5rem}
.about{display:flex;flex-wrap:wrap;gap:.1rem 2rem}
.about div{display:flex;gap:.6rem;padding:0}
.about a .sign{vertical-align:-.25em;margin-right:.4em}
.highlights{display:flex;flex-wrap:wrap;gap:.75rem 2.5rem;margin-top:.75rem}
.highlights>div{flex:1 1 17rem;max-width:32rem}
.highlights>div:only-child{max-width:none}
.highlights>div:only-child ul{columns:22rem 2;column-gap:2.5rem}
.highlights li{break-inside:avoid}
.selection{font-size:1rem;margin-top:.4rem}
.highlights h4{margin:0;font-size:1rem;color:var(--quiet);font-weight:400}
.highlights li{padding-left:1rem;text-indent:-1rem;line-height:1.4;padding-block:.1rem}
.highlights li::before{content:"";display:inline-block;width:.35rem;height:.35rem;
margin-right:.65rem;border-radius:50%;background:var(--edge);vertical-align:.15em}
.what>details,.what>.quiet{margin-top:.75rem}
.what summary{font-weight:600}
.what .about summary,.told summary{font-weight:400}
.changes{max-width:44rem;color:var(--text)}
.c-part{width:46%}

.release.day{padding-bottom:1.75rem}
.release.day h3{font-size:1.25rem;font-weight:700;letter-spacing:-.01em;line-height:1.75}
.day>.sign{top:.4rem}
.events>li{display:grid;grid-template-columns:3.25rem 1fr;gap:0 .75rem;padding-block:.45rem}
.events>li+li{border-top:1px solid var(--rule)}
.events.dated>li{grid-template-columns:13rem 1fr}
.events li div{min-width:0}
.told{display:flex;flex-wrap:wrap;gap:0 1.5rem;padding-left:1.7rem;font-size:1rem;max-width:52rem}
.told ul{columns:16rem 2;column-gap:2rem}
.events>.note{display:block;color:var(--quiet)}
.release.note{display:block;padding-bottom:1.75rem}
.release.fold{display:block;padding:0 0 1.5rem}
.fold>.sign{top:.2rem}
.fold>details>summary{margin-left:3rem;font-size:1.0625rem}
.fold>details>summary b{font-size:1.25rem;letter-spacing:-.01em;margin-right:.6rem}
.fold .releases{margin-top:1.5rem}
.fold:last-child:not(:has(>details[open]))::before{display:none}
.truth{margin-top:1rem}
.differences{margin-top:.6rem}
section>.changes{margin-top:1.25rem}

.button{display:inline-block;padding:.5rem 1.1rem;font-weight:600;line-height:1.4;
text-decoration:none;color:var(--link);border:2px solid var(--link);border-radius:.25rem}
.button.first{background:var(--link);color:var(--page)}
.button:hover{text-decoration:underline;text-decoration-thickness:2px}

.old-note{background:var(--red);color:var(--on-red);padding-block:1rem}
.old-note a{color:inherit}
.old-note[hidden]{display:none}
.old .condition .sign,.old .condition .word,.old .counts{display:none}

.foot{border-top:1px solid var(--rule);margin-top:2.75rem;padding-block:1.5rem 1.75rem;
color:var(--quiet)}
.foot .wide{display:grid;grid-template-columns:7fr 5fr;gap:1rem 3rem}
.foot p{max-width:42rem}
.foot ul{columns:2;column-gap:2rem}
.foot li{padding-bottom:.35rem;break-inside:avoid}
@media (min-width:60.01rem) and (max-width:78rem){
.line{grid-template-columns:12.5rem 13rem minmax(0,1fr)}
.before .stop:first-child:nth-last-child(3){display:none}
.before .stop:first-child:nth-last-child(3)+.stop::before{left:-50vw}
.line .version{font-size:3rem}
.next .thing{display:block}
.next dl{margin-top:.9rem}
}
@media (max-width:60rem){
.mast{padding-top:.5rem}
.condition{margin-top:1.25rem;font-size:1.5rem;line-height:1.15}
.condition .sign{margin-top:0}
.counts{gap:.1rem .8rem;padding:0;font-size:1rem}
.line,.line.first{--stop:1.5rem;--rail:.5rem;--left:2.35rem;display:block;margin-top:1.25rem;
padding-bottom:1.75rem}
.line>section{position:relative;padding-left:var(--left)}
.line .version{height:auto;font-size:2.25rem;line-height:1.2}
.line .version.none{font-size:1.375rem}
.now,.next{display:flex;flex-wrap:wrap;gap:0 .7rem;align-items:baseline}
.line>.now>*,.line>.next>*{flex:0 0 100%}
.line>section>.version{order:-2;flex:0 1 auto}
.line>.now>h2,.line>.next>h2{order:-1;flex:0 1 auto}
.stops{display:block}
.stop{display:flex;gap:.6rem;padding:.12rem 0;font-size:1.0625rem}
.next .stop b{flex:0 0 8rem}
.stop .sign,.station .sign{left:calc(-1*var(--left));top:calc(.12rem + .72rem - var(--stop)/2)}
.stop.here .sign{--stop:1.9rem;top:-.12rem;left:calc(-1*var(--left) - .2rem)}
.before h2{position:absolute;clip-path:inset(50%)}
.before .stop:not(:last-child){display:none}
.before .stops{margin:0}
.before .sign{top:.35rem;left:calc(-1*var(--left) + .25rem)}
.station{position:absolute;top:.6rem;left:0;height:0}
.station .sign{top:0;left:0}
.stop::before,.station::before,.stops.empty::before{display:none!important}
.next .stop:first-child::before{display:block!important;height:6rem;top:auto;bottom:50%;opacity:1;
right:auto;left:calc(-1*var(--left) + var(--stop)/2 - var(--rail)/2);width:var(--rail);
background:var(--link)}
.before::before,.now::before,.next.idle::before,.stop:not(:last-child)::after{content:"";position:absolute;
left:calc(var(--stop)/2 - var(--rail)/2);width:var(--rail);background:var(--link)}
.before::before{top:-1.25rem;bottom:0}
.now::before{top:0;bottom:0}
.line.first .now::before{top:1rem}
.next.idle::before{height:2.75rem;opacity:.55;width:.25rem;left:calc(var(--stop)/2 - .125rem);
background:repeating-linear-gradient(var(--edge) 0 .4rem,transparent .4rem .8rem)}
.stop:not(:last-child)::after{left:calc(-1*var(--left) + var(--stop)/2 - var(--rail)/2);top:50%;
height:100%}
.stop.here:not(:last-child)::after,.stop.ahead:not(:last-child)::after{width:.25rem;opacity:.55;
left:calc(-1*var(--left) + var(--stop)/2 - .125rem);
background:repeating-linear-gradient(var(--edge) 0 .4rem,transparent .4rem .8rem)}
.before .stop::after{display:none}
.stops.empty{height:.5rem}
.now .said{display:flex;flex-wrap:wrap;gap:0 .9rem;padding:0 0 .35rem;font-size:.9688rem}
.now .links{margin:0}
.line>.next>.thing{flex-basis:calc(100% + var(--left));margin-top:.9rem;margin-left:calc(-1*var(--left))}
.thing,.next .thing,.notes,.foot .wide{display:block}
.thing+.thing{margin-top:0}
.notes .thing+.thing{margin-top:1.1rem}
.thing dl{margin-top:.6rem}
dl div{grid-template-columns:7.5rem 1fr}
.part{display:block;margin-top:.6rem}
.foot ul{margin-top:1rem}
.release{display:block;padding:0 0 2rem 2.35rem}
.when{display:flex;flex-wrap:wrap;gap:0 .7rem;align-items:baseline}
.about{gap:0 1.2rem}
.highlights{display:block;margin-top:.5rem}
.highlights>div+div{margin-top:.5rem}
.release.day{padding-bottom:1.25rem}
.events.dated>li{display:block}
.release.note{padding-bottom:1.25rem}
.fold>details>summary{margin-left:2.35rem;font-size:1rem}
.events>li{grid-template-columns:2.6rem 1fr;gap:0 .5rem;padding-block:.35rem}
.told{gap:0 .9rem;padding-left:0;font-size:.9375rem;line-height:1.4}
.updates,.machines{font-size:.9375rem;border-top:2px solid var(--text)}
:is(.updates,.machines) :is(tbody,th,td){display:block;width:auto;padding:0}
:is(.updates,.machines) thead{display:none}
:is(.updates,.machines) tbody tr{display:flex;flex-wrap:wrap;gap:.05rem .75rem;padding:.55rem 0}
:is(.updates,.machines) b{font-size:1rem}
:is(.updates,.machines) .state b{font-size:inherit}
.updates th,.updates .c-state{flex-basis:100%}
td>.label{display:inline;color:var(--quiet);margin-right:.3em}
td>.label+div{display:inline}
:is(.c-state,.c-result,.c-old,.c-new)>.label{display:none}
:is(.c-state,.c-result)>div{display:block}
.machines tr::after{content:"";flex-basis:100%;order:-1}
.machines .c-machine,.c-machine>div{display:contents}
.c-machine b{order:-2}
.c-machine .quiet{order:1;flex-basis:100%;margin:0}
.c-result{order:-2;margin-left:auto}
:is(.updates,.machines) td.empty{display:none}
main>.wide>section{margin-top:2.1rem}
.mast .made{font-size:.9375rem;order:1}
.links{gap:.6rem .95rem}
.button{padding-inline:1rem}
.mast nav{order:2;flex-basis:100%;gap:0 .5rem;margin-top:.35rem;font-size:.9rem;
justify-content:space-between}
.next dl{margin-top:.6rem}
.next dl div{display:flex;flex-wrap:wrap;gap:0 .75rem}
}
"""

# Looks at the clock of the reader: nothing else can tell that a page is old
# when the job that makes it stopped. A time that cannot be read is old too. A
# page from the future shows that this clock is behind, so it cannot tell.
SCRIPT = """(function () {
  var root = document.documentElement;
  var made = Date.parse(root.getAttribute("data-made"));
  function get(id) { return document.getElementById(id); }
  function look() {
    var hours = (Date.now() - made) / 36e5, age = get("age"), answer = get("answer");
    if (hours < -1) { age.textContent = age.getAttribute("data-clock"); }
    if (!(hours <= %d)) {
      root.className = "old";
      get("old").hidden = false;
      document.title = root.getAttribute("data-old");
      if (answer) { answer.textContent = answer.getAttribute("data-old"); }
    }
    if (hours >= -1) {
      age.textContent = hours < 2 ? age.getAttribute("data-new")
        : hours < 48 ? age.getAttribute("data-hours").replace("{n}", Math.floor(hours))
        : age.getAttribute("data-days").replace("{n}", Math.floor(hours / 24));
    }
  }
  look();
  setInterval(look, 60000);
})();
""" % OLD_AFTER_HOURS


def _hash(text):
    return "'sha256-%s'" % base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()


def policy(script, style):
    """Only this script and this style may run, and nothing may be loaded."""
    return ("default-src 'none'; script-src %s; style-src %s; img-src data:; base-uri 'none'; "
            "font-src data:; form-action 'none'" % (_hash(script), _hash(style)))


POLICY = policy(SCRIPT, STYLE)


# --- a page --------------------------------------------------------------------------------------------
def made_at(texts, made):
    return texts["made"].format(day=day(texts, made.date(), None), time=made.strftime("%H:%M"))


def bar(root, current):
    """The bar at the top of every page of k4all: the name leads to the home page, and there is a
    link to each part. root: the way to the root of the site. current: the part of this page."""
    return tag("header", tag("a", NAME, href=root or "./", class_="name"), tag("nav", [
        tag("a", name, href=link, aria_current="true" if name == current else None)
        for name, link in (("Documentation", root + "docs/latest/"), ("Releases", "%s%s/" % (root, FOLDER)),
                           ("GitHub", OURS))], class_="doors-of", aria_label=NAME), class_="bar wide")


def forward(target, words):
    """A small page that leads to another one. The script keeps the anchor and the question of the
    address, which the plain way loses."""
    script = "location.replace(%s+location.search+location.hash)" % json.dumps(target)
    return "<!doctype html>\n%s\n" % tag(
        "html", tag("head", tag("meta", charset="utf-8"), tag("title", NAME),
                    tag("meta", name="robots", content="noindex"),
                    tag("script", Html(script)),
                    tag("noscript", tag("meta", http_equiv="refresh", content="0; url=" + target))),
        tag("body", tag("p", tag("a", words, href=target))), lang="en")


def page(texts, made, title, content, pages=(), current=None, band=None):
    """The whole document. made: a datetime in UTC. title: of the tab, after the
    name of the site. content: elements for the main part, and band: the ones
    before them, on the ground of the head. pages: ((file, name), ...) of the
    site; the head has links when there is more than one."""
    links = [tag("a", name, href=file, aria_current="page" if file == current else None)
             for file, name in pages]
    head = tag(
        "head", tag("meta", charset="utf-8"),
        tag("meta", http_equiv="Content-Security-Policy", content=POLICY),
        tag("meta", name="viewport", content="width=device-width, initial-scale=1"),
        tag("meta", name="referrer", content="no-referrer"),
        tag("meta", name="description", content=texts["description"]),
        tag("link", rel="icon", href="data:,"),     # else a browser asks for /favicon.ico
        tag("title", "%s: %s" % (texts["site"], title)),
        tag("style", Html(STYLE)))
    old = tag("div", tag("div", tag("p", tag("strong", texts["oldTitle"])),
                         tag("p", texts["oldText"].format(made=made_at(texts, made)), " ",
                             tag("a", texts["oldLink"], href=RUNS)), class_="wide"),
              class_="old-note", id="old", role="alert", hidden=True)
    mast = tag(
        "div", tag("h1", texts["name"][1]),
        tag("nav", links, aria_label=texts["navigation"]) if links[1:] else None,
        tag("div", made_at(texts, made), " ",
            tag("span", id="age", data_new=texts["ageNew"], data_hours=texts["ageHours"],
                data_days=texts["ageDays"], data_clock=texts["wrongClock"]),
            tag("noscript", tag("p", texts["madeNote"])), class_="made"),
        class_="mast wide")
    foot = tag("footer", tag(
        "div", tag("div", tag("p", texts["madeNote"]), tag("p", texts["source"])),
        tag("ul", [tag("li", tag("a", texts["footer"][key], href=link)) for key, link in FOOTER]),
        class_="wide"), class_="foot")
    body = tag("body", old, tag("div", bar("../", "Releases"), mast, class_="head"),
               tag("main", tag("div", tag("div", band, class_="wide"), class_="head") if band
                   else None, tag("div", content, class_="wide")),
               foot, tag("script", Html(SCRIPT)))
    return "<!doctype html>\n%s\n" % tag(
        "html", head, body, lang=texts["lang"], data_made=made.strftime("%Y-%m-%dT%H:%M:%SZ"),
        data_old="%s: %s" % (texts["site"], texts["oldAnswer"]))
