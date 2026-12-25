# SPDX-License-Identifier: GPL-3.0-or-later
"""What every page of the status site shares (k4all#394): the layout and the
colours, the escaping, the links that are allowed, and the warning of a page
that is too old. The site is a folder of pages with no picture, no library and
no request; index.html is today's page (release_planner/status_html.py).

A page is made of tag(), which escapes every text that is not made by tag()
itself. So a text from outside can be passed on as it is, but it is never put
into a style, a script or an attribute with a meaning: a link goes through
Links, and every string of the facts through without_secrets().
"""

import base64
import hashlib
import html
import re
import urllib.parse

# A new page comes every 12 hours, and GitHub can start a run hours late.
OLD_AFTER_HOURS = 26

NAME = "k4all"
OURS = "https://github.com/gpillon/k4all"
RUNS = OURS + "/actions/workflows/status-page.yaml"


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
# The four colours stay apart for people who do not see red or green, by their
# lightness and by the blue in the green one: the tests measure it. on-X is the
# colour of the words on X, edge the line around everything coloured.
PALETTE = {
    "light": {"page": "#f4f5f7", "card": "#ffffff", "text": "#1b1f24", "quiet": "#4f5863",
              "link": "#0a4fa8", "edge": "#6b7280",
              "red": "#a80f1e", "on-red": "#ffffff", "orange": "#e0700a", "on-orange": "#111111",
              "yellow": "#ffe45c", "on-yellow": "#111111", "green": "#0b6b75",
              "on-green": "#ffffff"},
    "dark": {"page": "#101418", "card": "#1c2127", "text": "#e8ebef", "quiet": "#aab3be",
             "link": "#8fc1ff", "edge": "#8b949e",
             "red": "#d92f3f", "on-red": "#ffffff", "orange": "#ffa345", "on-orange": "#111111",
             "yellow": "#fff3a0", "on-yellow": "#111111", "green": "#2fa5a8",
             "on-green": "#111111"},
}


def _variables(mode):
    return "".join("--%s:%s;" % pair for pair in PALETTE[mode].items())


STYLE = ":root{color-scheme:light dark;" + _variables("light") + """}
@media (prefers-color-scheme:dark){:root{""" + _variables("dark") + """}}
*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--text);
font:1rem/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;overflow-wrap:anywhere}
header,main,footer{max-width:46rem;margin:0 auto;padding:1rem}
header{display:flex;flex-wrap:wrap;gap:.25rem 1rem;align-items:baseline;padding-bottom:0}
header>p{margin:0;font-weight:700}
nav{display:flex;gap:1rem}
nav a[aria-current]{color:var(--text);font-weight:700;text-decoration:none}
a{color:var(--link)}
a:focus-visible,summary:focus-visible{outline:3px solid var(--link);outline-offset:2px}
h1{margin:0;font-size:1.6rem;line-height:1.25}
h2{margin:2rem 0 .75rem;font-size:1.2rem;line-height:1.3}
h3{margin:0 0 .35rem;font-size:1.05rem;line-height:1.35}
p{margin:.35rem 0}
ul,ol{margin:.35rem 0;padding:0;list-style:none}
.quiet,footer{color:var(--quiet);font-size:.92rem}
.question{margin:0 0 .25rem;font-size:1rem;font-weight:400}
.card{background:var(--card);border:1px solid var(--edge);border-left-width:.6rem;
border-radius:.5rem;padding:.8rem 1rem;margin:.75rem 0}
.plain{border-left-width:1px}
.red{border-left-color:var(--red)}
.orange{border-left-color:var(--orange)}
.yellow{border-left-color:var(--yellow)}
.green{border-left-color:var(--green)}
.answer{border-left-width:1.2rem;padding:1.1rem 1.2rem}
.mark{display:inline-block;min-width:1.6em;padding:0 .3em;margin-right:.35em;text-align:center;
font-weight:700;border:1px solid var(--edge);border-radius:.3em}
.mark.red{background:var(--red);color:var(--on-red)}
.mark.orange{background:var(--orange);color:var(--on-orange)}
.mark.yellow{background:var(--yellow);color:var(--on-yellow)}
.mark.green{background:var(--green);color:var(--on-green)}
.rows>li{padding:.55rem 0;border-top:1px solid var(--edge)}
.rows>li:first-child{border-top:0}
.buttons{display:flex;flex-wrap:wrap;gap:.6rem;margin:.7rem 0 .35rem}
.button{display:inline-block;min-width:5.5rem;padding:.5rem 1rem;text-align:center;font-weight:700;
text-decoration:none;color:var(--text);background:var(--card);border:2px solid var(--edge);
border-radius:.4rem}
.button.first{background:var(--link);border-color:var(--link);color:var(--card)}
.unseen{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
.ai{margin:.7rem 0 .2rem;padding:.4rem .8rem;border-left:3px dashed var(--edge)}
summary{cursor:pointer;padding:.4rem 0}
#age:not(:empty)::before{content:"\\00b7\\00a0"}
#old{border:3px solid var(--red);border-left-width:1.2rem}
.old .answer{border-left-color:var(--red)}
.old .answer .mark{display:none}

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


POLICY = ("default-src 'none'; script-src %s; style-src %s; img-src data:; base-uri 'none'; "
          "form-action 'none'" % (_hash(SCRIPT), _hash(STYLE)))


# --- a page --------------------------------------------------------------------------------------------
def made_at(texts, made):
    return texts["made"].format(day=day(texts, made.date(), None, weekday=True),
                                time=made.strftime("%H:%M"))


def page(texts, made, title, content, pages=(), current=None):
    """The whole document. made: a datetime in UTC. content: elements for the
    main part. pages: ((file, name), ...) of the site, for the header; it has
    links when there is more than one."""
    links = [tag("a", name, href=file, aria_current="page" if file == current else None)
             for file, name in pages]
    head = tag(
        "head", tag("meta", charset="utf-8"),
        tag("meta", http_equiv="Content-Security-Policy", content=POLICY),
        tag("meta", name="viewport", content="width=device-width, initial-scale=1"),
        tag("meta", name="referrer", content="no-referrer"),
        tag("link", rel="icon", href="data:,"),     # else a browser asks for /favicon.ico
        tag("title", "%s: %s" % (texts["site"], title)),
        tag("style", Html(STYLE)))
    old = tag("div", tag("p", tag("strong", texts["oldTitle"])),
              tag("p", texts["oldText"].format(made=made_at(texts, made)), " ",
                  tag("a", texts["oldLink"], href=RUNS)),
              class_="card", id="old", role="alert", hidden=True)
    body = tag(
        "body",
        tag("header", tag("p", texts["site"]), tag("nav", links) if links[1:] else None,
            tag("div", made_at(texts, made), " ",
                tag("span", id="age", data_new=texts["ageNew"], data_hours=texts["ageHours"],
                    data_days=texts["ageDays"], data_clock=texts["wrongClock"]),
                tag("noscript", tag("p", texts["madeNote"])), class_="quiet")),
        tag("main", old, content),
        tag("footer",
            tag("p", texts["madeNote"]),
            tag("p", texts["about"], " ", tag("a", texts["aboutLink"], href=RUNS))),
        tag("script", Html(SCRIPT)))
    return "<!doctype html>\n%s\n" % tag(
        "html", head, body, lang=texts["lang"], data_made=made.strftime("%Y-%m-%dT%H:%M:%SZ"),
        data_old="%s: %s" % (texts["site"], texts["oldAnswer"]))
