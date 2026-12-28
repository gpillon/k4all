# SPDX-License-Identifier: GPL-3.0-or-later
"""The home page of k4all, at the root of the site that status-page.yaml publishes: what k4all
is, the release of today, how to get it, and what is in it, above all its own five consoles.

It follows the rules of the status pages (site.py): it loads nothing, only its own style and
script may run, and every text goes through tag(). The release comes from the state of the
status page. The links to the documentation go to docs/latest/, which leads to the release that
is Latest.

The pictures are drawings. For a real one, `drawing` is the place: it gets the name of the
console, and a picture needs its data in the page, or img-src 'self' in POLICY."""

import datetime

from release_planner import site
from release_planner.site import Html, tag

DOCS = "docs/latest/"
ADDONS = "https://github.com/kalik1/"

SENTENCE = "k4all turns a server or a virtual machine into a ready Kubernetes cluster."
LEAD = ("Boot one ISO and make a coffee. After the restart the network, the volumes, the ingress and "
        "a web console are there, and later releases arrive as one tested whole.")

STEPS = (
    ("Boot the ISO",
     "On a machine or a VM with 2 CPU cores and 4 GB of memory, or more. One ISO installs without a "
     "question, another one asks about the disk, the network and the features."),
    ("Wait for the restart",
     "The system comes as one image. At its first start it makes the cluster: 5 to 15 minutes, "
     "depending on the hardware."),
    ("Open the console",
     "Headlamp answers at port 32323 of the machine. Virtual machines, backups, storage and all the "
     "rest are switched on there."),
    ("Stay up to date",
     "A release has the system, Kubernetes and the components in versions that were tested "
     "together. It is installed from the console, one node after the other."),
)
WARNING = "The ISO that asks nothing erases the first disk of the machine that starts from it."

# name, what it is, a sentence, what one can do with it, how it comes, what the drawing shows
CONSOLES = (
    ("cloister", "Cloister", "Clusters inside the cluster",
     "A cluster for each team, for each test, or with another version of Kubernetes. Each has a control "
     "plane of its own, which runs here as pods.",
     ("Make, upgrade and delete a cluster in the browser",
      "Nodes as virtual machines, as pods or as physical machines, also side by side",
      "Decide who may see or manage each one, and hand out a kubeconfig that ends on a date",
      "Snapshots of a cluster, by a schedule or at once, and the way back"),
     "Its own switch in the settings", "Each cluster has its own control plane and its own nodes."),
    ("hangar", "Hangar", "Virtual machines",
     "The console of a classic virtualizer, on Kubernetes: folders, hosts and machines on one side, "
     "the live screen of a machine on the other.",
     ("Make a machine from an ISO, an image or a template, step by step",
      "Its screen, its serial console and a remote desktop, in the browser",
      "Move a running machine to another host, or empty a host for maintenance",
      "Snapshots, clones, disks, networks, and devices of the host for a machine"),
     "Comes with Virtualization", "Every machine has its screen, also in the browser."),
    ("cellar", "Cellar", "Backups",
     "It answers one question: can I get it back? Every backup is a mark on a line of time, and a run "
     "that was missed leaves a gap that nobody overlooks.",
     ("Back up namespaces, applications, virtual machines or the whole cluster",
      "Schedules from ready-made plans, or with times of your own",
      "Restore step by step, and see what came back and what did not",
      "See whether a backup survives the loss of the cluster"),
     "Comes with Backups", "A line for each schedule. The empty ring is a run that was missed."),
    ("galleria", "Galleria", "Applications",
     "A store for the cluster. It searches Artifact Hub, your own repositories and the catalogs of "
     "operators, and installs in the way that the cluster is run.",
     ("Find a chart or an operator, and see first what it asks the cluster for",
      "Install with Helm, with Argo CD, or as a commit to a Git repository",
      "See which application has a newer version, and what it brings",
      "Save what runs to Git, so that the repository can make the cluster again"),
     "Its own switch in the settings", "Three ways from the store into the cluster."),
    ("cairn", "Cairn", "Storage across the nodes",
     "For Ceph, which keeps each piece of data on several disks. Cairn says in one sentence whether the "
     "data is safe, and why.",
     ("Each warning of Ceph with what it means and what to do",
      "Take a disk or a host out for maintenance, and add new ones",
      "Block volumes, file systems and S3 buckets, with who uses them",
      "Every change is shown before it is made"),
     "Comes with Storage (Rook)", "Every cell is a part of the data. The yellow ones are being copied."),
)

# (page of the documentation, name, what it does)
ALWAYS = (("calico", "Calico", "network of the pods"), ("cilium", "Cilium", "the same, when it is chosen instead"),
          ("metallb", "MetalLB", "addresses for services"), ("traefik", "Traefik", "ingress"),
          ("cert-manager", "cert-manager", "certificates"), ("topolvm", "TopoLVM", "volumes on the local disk"),
          ("headlamp", "Headlamp", "the web console"), ("metrics-server", "metrics-server", "use of CPU and memory"),
          ("nmstate", "nmstate", "network settings of the nodes"))
WANTED = (("kubevirt", "KubeVirt", "virtual machines"), ("rook-ceph", "Rook and Ceph", "storage across the nodes"),
          ("csi-driver-nfs", "NFS", "volumes on an NFS server"), ("velero", "Velero", "backups"),
          ("argocd", "Argo CD", "applications from Git"), ("multus-cni", "Multus", "more than one network for a pod"),
          ("ovs-cni", "OVS-CNI", "networks on a bridge, with VLANs"),
          ("kube-vip", "kube-vip", "one address for several control planes"))

# The signs of the five, in a square of 24.
SIGNS = {
    "cloister": "M2.5 20.5h19M3 5.5h18M4 20V12a2.7 2.7 0 0 1 5.3 0v8M9.3 20V12a2.7 2.7 0 0 1 5.4 0v8M14.7 20V12"
                "a2.7 2.7 0 0 1 5.3 0v8",
    "hangar": "M2.5 20.5h19M3.5 20v-8.5C3.5 7 7.3 4 12 4s8.5 3 8.5 7.5V20M7.5 20v-6.5h9V20M7.5 16.7h9",
    "cellar": "M3.5 20.5V11.5a8.5 7.5 0 0 1 17 0v9zM8 12.2v.01M12 12.2v.01M16 12.2v.01M8 16.5v.01M12 16.5"
              "v.01M16 16.5v.01",
    "galleria": "M3 9.5 5 4.5h14l2 5M3 9.5a3 3 0 0 0 6 0 3 3 0 0 0 6 0 3 3 0 0 0 6 0M5 13v7.5h14V13M10 20v-4.5h4V20",
    "cairn": "M4 18.3a8 2.7 0 1 0 16 0 8 2.7 0 1 0-16 0M6.5 12.4a5.5 2.5 0 1 0 11 0 5.5 2.5 0 1 0-11 0"
             "M8.6 7a3.4 2.1 0 1 0 6.8 0 3.4 2.1 0 1 0-6.8 0",
}

STYLE = site.BASIS + """
html{scroll-behavior:smooth}
body{overflow-x:hidden}
h1,h2,h3,p,ul,ol,dl,dd,figure{margin:0;padding:0}
ul,ol{list-style:none}
h2{font-size:2.25rem;font-weight:800;line-height:1.1;letter-spacing:-.025em}
h3{font-size:1.375rem;font-weight:700;line-height:1.25;letter-spacing:-.01em}
.quiet,figcaption{color:var(--quiet)}

.hero{background:var(--card)}
.open{display:grid;grid-template-columns:minmax(0,1fr) 17rem;gap:2rem 4rem;align-items:end;
padding-block:4.25rem 3.5rem}
h1{font-size:clamp(2.375rem,1.2rem + 3.7vw,4.25rem);font-weight:800;line-height:1.02;letter-spacing:-.038em;
text-wrap:balance}
.lead{max-width:39rem;margin-top:1.35rem;font-size:1.25rem;line-height:1.5}
.ways{display:flex;flex-wrap:wrap;gap:.75rem 1rem;margin-top:1.85rem}
.button{padding:.65rem 1.4rem;border:2px solid var(--link);border-radius:.25rem;font-weight:700;
text-decoration:none}
.button.first{background:var(--link);color:var(--page)}
.button:hover{text-decoration:underline}
.release b{display:block;font-size:2.75rem;font-weight:800;line-height:1.1;letter-spacing:-.035em}
.release a{display:inline-block;margin-top:.35rem}

.places{--rail:.75rem;--plate:5rem;position:relative;padding-bottom:3rem}
.places::before{content:"";position:absolute;left:0;right:0;top:calc(var(--plate)/2 - var(--rail)/2);
height:var(--rail);background:var(--link);transform-origin:left;animation:line 1.1s cubic-bezier(.6,0,.2,1) both}
@keyframes line{from{transform:scaleX(0)}}
.places ol{position:relative;display:grid;grid-template-columns:repeat(5,1fr);gap:1.5rem}
.places a{display:block;color:var(--text);text-decoration:none}
.places b{display:block;margin-top:.8rem;font-size:1.5rem;font-weight:800;line-height:1.2;letter-spacing:-.02em}
.places a:hover b{text-decoration:underline;text-decoration-thickness:2px;text-underline-offset:.18em}
.places a>span:last-child{color:var(--quiet)}
.plate{display:grid;place-items:center;width:var(--plate);height:var(--plate);border:.3rem solid var(--card);
border-radius:.9rem;background:var(--link);color:var(--page)}
.plate svg{width:62%;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round}
.plate .cellar{stroke-width:1.9}

.part{padding-top:4.5rem}
.steps{display:grid;grid-template-columns:repeat(4,1fr);gap:1.75rem 2rem;margin-top:1.75rem;counter-reset:step}
.steps li{counter-increment:step;border-top:.25rem solid var(--link);padding-top:.8rem}
.steps h3::before{content:counter(step) ". "}
.steps p{margin-top:.35rem}
.after{display:flex;flex-wrap:wrap;gap:.5rem 2rem;margin-top:1.75rem}
.after p:first-child{display:flex;gap:.55rem;align-items:flex-start}
.after svg{flex:none;width:1.25rem;height:1.25rem;margin-top:.15rem;fill:none;stroke:var(--on-orange);
stroke-width:2.2;stroke-linecap:round}
.after svg :first-child{fill:var(--orange);stroke:none}

.intro{max-width:42rem;margin-top:.7rem;font-size:1.125rem}
.consoles{--rail:.75rem;--plate:4.5rem;margin-top:2.5rem}
.consoles>li{position:relative;display:grid;grid-template-columns:minmax(0,1fr) 27rem;gap:1rem 4rem;
padding:0 0 4.5rem 7rem}
.consoles>li::before{content:"";position:absolute;left:calc(var(--plate)/2 - var(--rail)/2);top:0;bottom:0;
width:var(--rail);background:var(--link)}
.consoles>li:first-child::before{top:1rem}
.consoles>li:last-child{padding-bottom:0}
.consoles>li:last-child::before{bottom:auto;height:1rem}
.consoles .plate{position:absolute;left:0;top:-.3rem;border-color:var(--page)}
.consoles h3{font-size:2rem;font-weight:800;line-height:1.1;letter-spacing:-.025em}
.consoles h3+p{font-size:1.125rem;color:var(--quiet)}
.said>p{max-width:36rem;margin-top:.7rem}
.said ul{max-width:36rem;margin-top:.8rem}
.said li{position:relative;padding:.16rem 0 .16rem 1.3rem}
.said li::before{content:"";position:absolute;left:0;top:.72rem;width:.55rem;height:.25rem;background:var(--link)}
.said .links{display:flex;flex-wrap:wrap;gap:.2rem 1.5rem;margin-top:1rem}
.said .links a:first-child{font-weight:700}
figure svg{display:block;width:100%;border-radius:.5rem;background:var(--card)}
figcaption{margin-top:.55rem;font-size:1rem;line-height:1.4}
figure text{font-size:13px;fill:var(--quiet)}
.l{fill:var(--link)}.p{fill:var(--page)}.c{fill:var(--card)}.r{fill:var(--rule)}.y{fill:var(--yellow)}
.g{fill:var(--green)}.o{fill:none;stroke:var(--link);stroke-width:5;stroke-linecap:round;stroke-linejoin:round}
.n{fill:none;stroke:var(--edge);stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.w{fill:var(--page);stroke:var(--link);stroke-width:4}

.others{display:grid;grid-template-columns:1fr 1fr;gap:2rem 4rem;margin-top:1.75rem}
.others h3{padding-bottom:.5rem;border-bottom:2px solid var(--text)}
.others li{display:grid;grid-template-columns:9.5rem 1fr;gap:0 1rem;padding-block:.42rem;
border-bottom:1px solid var(--rule)}
.others+p{margin-top:1.25rem}

.doors{margin-top:5rem;background:var(--card);padding-block:3rem}
.doors ul{display:grid;grid-template-columns:repeat(3,1fr);gap:1.5rem 3rem}
.doors a{font-size:1.75rem;font-weight:800;letter-spacing:-.02em}
.foot{padding-block:1.5rem 2rem;color:var(--quiet)}

@media (max-width:68rem){
.consoles>li{grid-template-columns:minmax(0,1fr)}
figure{max-width:30rem}
.steps{grid-template-columns:1fr 1fr}
}
@media (max-width:48rem){
h2{font-size:1.875rem}
.open{display:block;padding-block:2.25rem 2rem}
.lead{font-size:1.125rem}
.release{margin-top:2rem}
.release b{display:inline;font-size:1.75rem}
.places{--plate:3.75rem;padding-bottom:2rem}
.places::before{right:auto;bottom:0;width:var(--rail);height:auto;top:0;
left:calc(1.125rem + var(--plate)/2 - var(--rail)/2);transform-origin:top;animation-name:down}
@keyframes down{from{transform:scaleY(0)}}
.places ol{display:block}
.places a{display:grid;grid-template-columns:var(--plate) 1fr;gap:0 1rem;padding-block:.3rem}
.places .plate{grid-row:1/3}
.places b{margin:.25rem 0 0;align-self:end;font-size:1.375rem}
.part{padding-top:3rem}
.steps,.others,.doors ul{display:block}
.steps li+li,.others div+div{margin-top:1.5rem}
.consoles{--plate:3.25rem;--rail:.5rem;margin-top:2rem}
.consoles>li{padding:0 0 3rem 4.25rem}
.consoles .plate{border-width:.2rem;border-radius:.65rem}
.consoles h3{font-size:1.75rem}
figure{margin-left:-4.25rem;position:relative;z-index:1}
figcaption{padding-left:4.25rem}
figure svg{border:.4rem solid var(--page);width:calc(100% + .8rem);margin-left:-.4rem}
.others li{grid-template-columns:8rem 1fr}
.doors{margin-top:3.5rem;padding-block:2rem}
.doors li+li{margin-top:1.25rem}
}
@media (prefers-reduced-motion:reduce){
html{scroll-behavior:auto}
.places::before{animation:none}
}
"""

# The overview of the status page was here, and links to its parts are out there.
SCRIPT = """if (/^#(red|orange|yellow|upcoming)$/.test(location.hash)) {
  location.replace("%s/" + location.hash);
}
""" % site.FOLDER
POLICY = site.policy(SCRIPT, STYLE)


# --- the drawings ------------------------------------------------------------------------------
def _box(x, y, wide, high, kind, round_=3):
    return tag("rect", x=x, y=y, width=wide, height=high, rx=round_, class_=kind)


def _dot(x, y, radius, kind):
    return tag("circle", cx=x, cy=y, r=radius, class_=kind)


def _way(points, kind="o"):
    return tag("path", d=points, class_=kind)


def _word(x, y, text, anchor="middle"):
    return tag("text", text, x=x, y=y, text_anchor=anchor)


def _cloister():
    parts = [_way("M40 58V44a20 20 0 0 1 40 0v14" + "".join(
        "M%d 58V44a20 20 0 0 1 40 0v14" % x for x in range(80, 400, 40)), "n"), _way("M20 60h400M20 16h400", "n")]
    for at, (name, kind) in enumerate((("virtual machines", 0), ("pods", 1), ("physical machines", 2))):
        middle = 86 + at * 134
        parts += [_box(middle - 58, 78, 116, 136, "p", 8),
                  _way("M%d 108v34M%d 108 %d 142M%d 108 %d 142" % (middle, middle, middle - 34, middle, middle + 34)),
                  _dot(middle, 106, 13, "l"), _way("M%d 106l4 4 7-8" % (middle - 5), "n")]
        for x in (middle - 34, middle, middle + 34):
            if kind == 0:
                parts += [_box(x - 13, 146, 26, 19, "w"), _way("M%d 173h14" % (x - 7), "n")]
            elif kind == 1:
                parts += [_dot(x, 158, 11, "w")]
            else:
                parts += [_box(x - 11, 144, 22, 34, "w"), _way("M%d 153h8M%d 161h8" % (x - 4, x - 4), "n")]
        parts.append(_word(middle, 202, name))
    return parts


def _hangar():
    screens = [_way("M24 216V124C24 58 108 26 220 26s196 32 196 98v92"), _way("M12 217h416")]
    for at, x in enumerate((62, 170, 278)):
        screens += [_box(x, 108, 100, 68, "w", 5), _way("M%d 178v14M%d 194h40" % (x + 50, x + 30), "n")]
        if at == 0:
            screens += [_way("M%d 126l7 6-7 6M%d 139h22M%d 154h48" % (x + 14, x + 28, x + 14), "n")]
        elif at == 1:
            screens += [_box(x + 10, 118, 48, 32, "r"), _box(x + 36, 130, 54, 36, "l"), _box(x + 36, 130, 54, 8, "y", 2)]
        else:
            screens += [_box(x + 5, 113, 90, 58, "r"), _way("M%d 134v10" % (x + 50), "n"),
                        _way("M%d 137a10 10 0 1 0 12 0" % (x + 44), "n")]
    return screens


def _cellar():
    parts, days = [], ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    parts += [_way("M%d 36V190" % (112 + at * 46), "n") for at in range(7)]
    parts += [_word(112 + at * 46, 214, day) for at, day in enumerate(days)]
    for y, name, step in ((62, "every 12 h", 23), (112, "each night", 46), (162, "each week", 276)):
        parts += [_word(20, y + 5, name, "start"), _box(108, y - 3, 296, 6, "r")]
        for at, x in enumerate(range(112, 396, step)):
            missed = name == "each night" and at == 3
            parts.append(_dot(x, y, 8, "w") if missed else _dot(x, y, 8.5, "l"))
    return parts


def _galleria():
    parts = []
    for at, x in enumerate((24, 84, 144)):
        y = 74
        parts += [_box(x, y, 50, 76, "p"), _box(x + 9, y + 30, 32, 28, ("l", "y", "g")[at], 5),
                  _way("M%d %da8 8 0 0 0 17 0 8 8 0 0 0 16 0 8 8 0 0 0 17 0V%dh-50z" % (x, y + 6, y - 12), "l")]
    parts += [_way("M12 151h196", "n"),
              _way("M214 112h24c26 0 18-60 44-60h30c26 0 22 60 48 60h8"), _way("M214 112h154"),
              _way("M214 112h24c26 0 18 60 44 60h30c26 0 22-60 48-60h8"), _dot(384, 112, 22, "w"),
              _way("M375 112l6 6 12-13", "n")]
    return parts + [_word(297, 41, "Helm"), _word(297, 101, "Argo CD"), _word(297, 195, "Git")]


def _cairn():
    parts = [tag("ellipse", cx=88, cy=y, rx=wide, ry=high, class_=kind) for y, wide, high, kind in (
        (184, 66, 21, "l"), (143, 47, 18, "w"), (108, 34, 15, "l"), (79, 21, 12, "w"))]
    copied = {(3, 9), (3, 10), (4, 8), (4, 9), (4, 10), (5, 9)}
    return parts + [_way("M14 206h148", "n")] + [
        _box(184 + column * 17, 44 + row * 18, 13, 14, "y" if (row, column) in copied else "l", 2)
        for row in range(9) for column in range(14)]


DRAWINGS = {"cloister": _cloister, "hangar": _hangar, "cellar": _cellar, "galleria": _galleria, "cairn": _cairn}


def drawing(name, about):
    """The picture of a console: today a drawing of its idea."""
    return tag("figure", tag("svg", DRAWINGS[name](), viewBox="0 0 440 232", aria_hidden="true"),
               tag("figcaption", about))


# --- the page -------------------------------------------------------------------------------------------
def _plate(name):
    return tag("span", tag("svg", tag("path", d=SIGNS[name]), viewBox="0 0 24 24", class_=name),
               class_="plate", aria_hidden="true")


def _release(state, texts, kubernetes):
    """The release of today, or None: it is not known."""
    latest, candidate = state["latest"], (state["candidate"] or {}).get("version")
    if not latest:
        return None
    day = site.day(texts, datetime.date.fromisoformat(latest["date"][:10]), None)
    return tag("div", tag("p", "The current release"), tag("b", latest["version"]), " ",
               tag("p", "Published on %s%s." % (day, ", with Kubernetes " + kubernetes if kubernetes else "")),
               tag("a", "%s is next" % candidate if candidate else "All releases", href=site.FOLDER + "/"),
               class_="release")


def _console(name, title, what, about, functions, comes, shows):
    return tag(
        "li", _plate(name),
        tag("div", tag("h3", title), tag("p", what), tag("p", about), tag("ul", [tag("li", one) for one in functions]),
            tag("p", comes + ".", class_="quiet"),
            tag("p", tag("a", "How to use " + title, href="%saddons/%s/" % (DOCS, name)),
                tag("a", title + " on GitHub", href=ADDONS + name), class_="links"), class_="said"),
        drawing(name, shows), id=name)


def _others(title, rows):
    return tag("div", tag("h3", title), tag("ul", [tag(
        "li", tag("a", name, href="%saddons/%s/" % (DOCS, page)), tag("span", what)) for page, name, what in rows]))


def page(state, texts, kubernetes=None):
    """index.html. kubernetes: the version in the release of today, or None."""
    latest = state["latest"]
    notes = "%s/releases%s" % (site.OURS, "/tag/" + latest["version"] if latest else "")
    hero = tag(
        "div", site.bar("", None),
        tag("div", tag("div", tag("h1", SENTENCE), tag("p", LEAD, class_="lead"),
                       tag("p", tag("a", "Install k4all", href=DOCS + "install/", class_="button first"),
                           tag("a", "Read the documentation", href=DOCS, class_="button"), class_="ways")),
            _release(state, texts, kubernetes), class_="wide open"),
        tag("nav", tag("ol", [tag("li", tag("a", _plate(name), tag("b", title), tag("span", what), href="#" + name))
                              for name, title, what, *_ in CONSOLES], class_="wide"),
            class_="places", aria_label="The consoles of k4all"), class_="hero")
    get = tag(
        "section", tag("h2", "From an ISO to a cluster"),
        tag("ol", [tag("li", tag("h3", title), tag("p", text)) for title, text in STEPS], class_="steps"),
        tag("div", tag("p", tag("svg", tag("path", d="M10 .6 19.4 10 10 19.4.6 10z"), tag("path", d="M10 5.8v5M10 14v.1"),
                                viewBox="0 0 20 20", aria_hidden="true"), tag("span", WARNING)),
            tag("p", tag("a", "Which ISO, and what it does", href=DOCS + "install/")),
            tag("p", tag("a", "Download", href=notes)), class_="after"), class_="part wide", id="install")
    consoles = tag(
        "section", tag("h2", "Five consoles, made for k4all"),
        tag("p", "Each is a part of Headlamp, the web console of the cluster, and is there when it is wanted. "
            "They are free software, and run on other clusters too.", class_="intro"),
        tag("ol", [_console(*one) for one in CONSOLES], class_="consoles"), class_="part wide", id="consoles")
    others = tag(
        "section", tag("h2", "Built on known projects"),
        tag("p", "k4all installs them, connects them, and brings each new version when it was tested with "
            "all the others.", class_="intro"),
        tag("div", _others("In every cluster", ALWAYS), _others("Switched on when wanted", WANTED), class_="others"),
        tag("p", tag("a", "All components of the current release, with their versions",
                     href=DOCS + "in-this-release/")), class_="part wide", id="components")
    doors = tag("nav", tag("ul", [tag("li", tag("a", name, href=link), tag("p", what)) for name, link, what in (
        ("Documentation", DOCS, "How to install it, run it, upgrade it and repair it, for each release."),
        ("Releases", site.FOLDER + "/", "What is new, what comes next, and how the tests went."),
        ("GitHub", site.OURS, "The source, the issues, and the place for a question."))], class_="wide"),
        class_="doors", aria_label="More about k4all")
    head = tag(
        "head", tag("meta", charset="utf-8"), tag("meta", http_equiv="Content-Security-Policy", content=POLICY),
        tag("script", Html(SCRIPT)),
        tag("meta", name="viewport", content="width=device-width, initial-scale=1"),
        tag("meta", name="referrer", content="no-referrer"), tag("meta", name="description", content=SENTENCE),
        tag("link", rel="icon", href="data:,"), tag("title", "k4all: a ready Kubernetes cluster from one ISO"),
        tag("style", Html(STYLE)))
    return "<!doctype html>\n%s\n" % tag("html", head, tag(
        "body", tag("main", hero, get, consoles, others), doors,
        tag("footer", tag("p", "The pictures are drawings. k4all is free software, under the GPL 3.0 or later.",
                          class_="wide"), class_="foot")), lang=texts["lang"])
