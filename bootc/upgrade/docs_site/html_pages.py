# SPDX-License-Identifier: GPL-3.0-or-later
"""The small pages of the documentation site that belong to no release. No package makes them,
so the list can change without a build: a release becomes Latest, and only these change.

    docs/index.html                 all releases
    docs/latest/<page>/index.html   leads to the same page of the Latest release
    docs/next/<page>/index.html     the same for the next one
    404.html                        for an address of the site that has no page
    docs/index.html                 also when the documentation could not be fetched
"""

import datetime
import json

from docs_site import BASE, REPOSITORY, STATUS
from release_planner import site
from release_planner.site import PALETTE, Html, tag

KINDS = {"latest": "The Latest release", "next": "The next release, in test",
         "before": "An older release", "back": "Taken back: no cluster gets it any more"}
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December")


def _colours(mode):
    return "".join("--%s:%s;" % pair for pair in PALETTE[mode].items())


STYLE = site._typeface() + ":root{color-scheme:light dark;" + _colours("light") + """}
@media (prefers-color-scheme:dark){:root{""" + _colours("dark") + """}}
*,::before,::after{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--text);
font:400 1.0625rem/1.5 "Sofia Sans",system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
.wide{width:min(46rem,100% - 2.25rem);margin-inline:auto}
header{background:var(--card);padding-block:1.4rem 1.75rem}
header p{margin:0;color:var(--quiet)}
header p b{color:var(--text);font-weight:800}
h1{margin:1.5rem 0 0;font-size:2.25rem;font-weight:800;line-height:1.12;letter-spacing:-.025em}
main{padding-block:1.75rem 3rem}
main p{margin:0 0 .8rem}
a{color:var(--link);text-underline-offset:.18em;text-decoration-thickness:1px}
a:hover{text-decoration-thickness:2px}
a:focus-visible{outline:3px solid var(--link);outline-offset:3px;border-radius:2px}
ol{margin:0;padding:0;list-style:none}
li{position:relative;padding:0 0 1.75rem 3rem}
li::before{content:"";position:absolute;left:.5625rem;top:1rem;height:100%;width:.625rem;
background:var(--link)}
li:last-child::before{display:none}
li.next::before{left:.75rem;width:.25rem;opacity:.7;background:repeating-linear-gradient(
var(--edge) 0 .4rem,transparent .4rem .8rem)}
li::after{content:"";position:absolute;left:.25rem;top:.45rem;width:1.25rem;height:1.25rem;
border:.3rem solid var(--link);border-radius:50%;background:var(--page)}
li.next::after{border:.15rem solid var(--edge)}
li.back::after{border-color:var(--red)}
li.latest::after{left:0;top:.2rem;width:1.75rem;height:1.75rem;background:var(--link);
box-shadow:inset 0 0 0 .25rem var(--page)}
li a{font-size:1.5rem;font-weight:800;letter-spacing:-.02em;line-height:1.4}
li span{display:block;color:var(--quiet)}
"""


def page(title, *content, head=()):
    """A whole page. content: elements for the main part."""
    return "<!doctype html>\n%s\n" % tag(
        "html", tag("head", tag("meta", charset="utf-8"),
                    tag("meta", name="viewport", content="width=device-width, initial-scale=1"),
                    tag("meta", name="referrer", content="no-referrer"),
                    tag("link", rel="icon", href="data:,"), head,
                    tag("title", "%s | k4all documentation" % title), tag("style", Html(STYLE))),
        tag("body", tag("header", tag("div", tag("p", tag("b", "k4all"), " documentation"),
                                      tag("h1", title), class_="wide")),
            tag("main", content, class_="wide")), lang="en")


def _day(date):
    one = datetime.date.fromisoformat(date)
    return "%d %s %d" % (one.day, MONTHS[one.month - 1], one.year)


def releases(rows):
    """docs/index.html: the releases, the newest first, on their line."""
    return page("All releases", tag("ol", [tag(
        "li", tag("a", one["version"], href=one["version"] + "/"),
        tag("span", "%s, published on %s" % (KINDS[one["kind"]], _day(one["date"]))),
        class_=one["kind"]) for one in rows]),
        tag("p", tag("a", "Release status", href=STATUS), ": which release is coming, and what "
            "it waits for."))


def leads_on(page_name, version):
    """A page of docs/latest/ or docs/next/. The script keeps the anchor and the question of the
    address, which the plain way loses."""
    up = "../" * (page_name.count("/") + 2 if page_name else 1)
    target = up + version + "/" + (page_name + "/" if page_name else "")
    script = "location.replace(%s+location.search+location.hash)" % json.dumps(target)
    return "<!doctype html>\n%s\n" % tag(
        "html", tag("head", tag("meta", charset="utf-8"),
                    tag("title", "k4all documentation"),
                    tag("meta", name="robots", content="noindex"),
                    tag("script", Html(script)),
                    tag("noscript", tag("meta", http_equiv="refresh", content="0; url=" + target))),
        tag("body", tag("p", tag("a", "The page for %s" % version, href=target))), lang="en")


def not_found():
    """404.html: GitHub Pages shows it for every address of the site without a page. Its links
    begin at the root: nobody knows how deep the address is."""
    return page(
        "No such page", tag("p", "There is no page at this address. A release has only the pages "
                            "that were there when it was made."),
        tag("p", tag("a", "The documentation of the Latest release", href=BASE + "/latest/")),
        tag("p", tag("a", "All releases", href=BASE + "/")),
        tag("p", tag("a", "Release status", href=STATUS)))


def not_here(anywhere=False):
    """docs/index.html, or 404.html, while the documentation could not be fetched."""
    return page(
        "Not here for the moment", tag("p", "The last publication of this site could not fetch "
                                       "the documentation. The next one brings it back, in 12 "
                                       "hours at the latest as a rule."),
        tag("p", "The text is on GitHub too: ", tag("a", "docs", href=REPOSITORY + "/tree/main/docs"),
            " has the one of the next release, and the page of each ",
            tag("a", "release", href=REPOSITORY + "/releases"), " leads to its own files."),
        tag("p", tag("a", "Release status", href=STATUS if anywhere else "../")))
