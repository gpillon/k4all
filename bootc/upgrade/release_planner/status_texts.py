# SPDX-License-Identifier: GPL-3.0-or-later
"""Every sentence of the status site (k4all#394). Another language is another
dictionary with the same keys; nothing else has a sentence.

Write for somebody who does not know the words of GLOSSARY.md: what happened,
what it means, what to do. A test refuses our own words (track, hop, ...).

{name} is a fact. A sentence with a fact that is not known, or does not apply,
is left out, so a sentence needs no "if". A pair is (for one, for {count}).
"""

EN = {
    "lang": "en",
    "site": "k4all releases",
    "weekdays": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
    "months": ("January", "February", "March", "April", "May", "June", "July", "August",
               "September", "October", "November", "December"),
    "and": "{first} and {last}",
    "more": "{first} and {count} more",

    # --- the age ---
    "made": "Made on {day} at {time} UTC",
    "ageNew": "less than 2 hours ago",
    "ageHours": "{n} hours ago",
    "ageDays": "{n} days ago",
    "madeNote": "A new page comes every 12 hours. If this one is more than a day old, something is "
                "broken: do not trust it.",
    "oldTitle": "This page is too old. Do not trust it.",
    "oldText": "{made}. A new one comes every 12 hours, so the job that makes it has stopped.",
    "oldLink": "Look at that job on GitHub",
    "oldAnswer": "Not known: this page is too old.",
    "about": "k4all looks for updates, tests them and prepares its releases by itself. A program "
             "makes this page from public facts on GitHub. The page does nothing by itself. "
             "Programs can read the same facts in status.json, next to it.",
    "aboutLink": "The job that makes this page",

    # --- the answer ---
    "question": "Does it need you?",
    "yes": "Yes: {counts}.",
    "counts": {"red": ("1 thing is stopped", "{count} things are stopped"),
               "orange": ("1 thing waits for your yes", "{count} things wait for your yes")},
    "answers": {"nothing": "No. Everything goes on by itself.",
                "look": ("No. 1 thing is worth a look.", "No. {count} things are worth a look."),
                "not-known": "Not known: some facts could not be read."},

    # --- the colours: (symbol, words) ---
    "colours": {"red": ("✕", "Stopped: only you can move it"),
                "orange": ("?", "Ready: waits for your yes"),
                "yellow": ("!", "Goes on by itself, but have a look"),
                "green": ("✓", "Goes on by itself")},
    "noColour": "–",
    "folded": "{count} things need nothing from you",
    "do": "What to do:",
    "ai": "Written by an AI, may be wrong:",
    "tested": "Tests:",
    "allPassed": "Tests: all passed ({names}).",
    "notTested": "Tests: none yet. They run on the pull request that brings the update.",
    "testsNotKnown": "Tests: not known.",
    "news": "What is new in it",
    "choices": {"accept": "Accept", "later": "Later", "no": "No"},
    "buttons": "The buttons open GitHub. Nothing happens before you confirm it there.",
    "accept": "Accept opens the prepared change: merging it is your yes.",
    "today": "How to say yes or no today: for a yes, make a pull request that changes the "
             "version, and merge it. For \"not now\", add the update to the list of updates on "
             "hold, with a reason and an end date.",
    "todayIssue": "Open the question on GitHub",
    "todayHolds": "Open the list of updates on hold",
    "go": "Open it on GitHub",

    # --- why an update is not taken without a yes ---
    "why": {"major": "It is a new main version: things may work in another way.",
            "feature": "It brings new features, not only repairs.",
            "package": "Its settings may have changed too.",
            "step": "Older clusters need one more stop on the way to it.",
            "always": "Every update of this one is yours to decide."},

    # --- the things, by kind ---
    # title, say (the sentences), do, go (the words of the link). A green one
    # is a line in the list of its group: group, title, note.
    "kinds": {
        "stopped": {
            "title": "Release {version} is stopped",
            "say": ("{stoppedWhy}", "Nobody gets this release until you act. Users stay on the "
                                    "one before it."),
            "do": "{stoppedDo}", "go": "Open the run that failed"},
        "security": {
            "title": ("1 security problem in the release that users have",
                      "{count} security problems in the release that users have"),
            "say": ("The weekly check found it. It is serious enough not to wait.",),
            "do": "Open the question. For each problem, ship the repaired version, or write down "
                  "why it does not matter for k4all.",
            "go": "Open the question on GitHub"},
        "weekly-failed": {
            "title": "The newest release failed its weekly test",
            "say": ("The test of {last} installed the release that users have, and it went wrong. "
                    "k4all did not change since, so something outside did: a download, for example.",),
            "do": "Open the run: its summary says which step failed. If a second try fails too, "
                  "new installations are probably broken.",
            "go": "Open the run"},
        "run-failed": {
            "title": "{machine} ended with an error",
            "say": ("It ran on {last}.", "{noQuestion}"),
            "do": "Open the run and start it again. If it fails again, it needs a repair.",
            "go": "Open the run"},
        "late": {
            "title": "{machine} did not run when it should",
            "say": ("Its last run was on {last}.", "{never}",
                    "Nobody looked since then, so this page may miss something."),
            "do": "Open it on GitHub and press \"Run workflow\".", "go": "Open the job"},
        "off": {
            "title": "{machine} is switched off",
            "say": ("GitHub does that after a long quiet time, or a person did it.",),
            "do": "Open it on GitHub and press \"Enable workflow\".", "go": "Open the job"},
        "end-of-life": {
            "title": "{product} {version} gets no more fixes after {end}",
            "say": ("Every k4all release is built on it. A new {product} needs a big release, and "
                    "that takes time.",),
            "do": "Plan the next big release, with a newer {product}.",
            "go": "Open the question on GitHub"},
        "published-files": {
            "title": "A published file is not right",
            "say": ("Clusters that still need it wait, and nothing tells their owners.",),
            "do": "Open the question: it names the file, and says how to put it back.",
            "go": "Open the question on GitHub"},
        "pull-failed": {
            "title": "The prepared updates failed a test",
            "say": ("The bot put them in one pull request: {what}",),
            "do": "Open it: the red line says which test failed. Repair it there, or close it and "
                  "the next update run makes a new one.",
            "go": "Open the pull request"},
        "own-work": {
            "title": "A person changed the pull request of the bot",
            "say": ("So the bot leaves it alone, and prepares no other updates.",),
            "do": "Merge it or close it. The next update run then makes a new one.",
            "go": "Open the question on GitHub"},
        "by-hand": {
            "title": "{update}",
            "say": ("{what}", "You have {from} now.",
                    "This update needs more than a new number, so the bot cannot prepare it."),
            "do": "Make a pull request with the new version. The rules of the bot say what else "
                  "it needs: look for {key} there.",
            "go": "Open the rules of the bot"},
        "refused": {
            "title": ("1 update does not fit", "{count} updates do not fit"),
            "say": ("The new package refuses our settings, or takes something away.",),
            "do": "Open the question: it says what does not fit.",
            "go": "Open the question on GitHub"},
        "unchecked": {
            "title": ("{machine} could not check 1 thing",
                      "{machine} could not check {count} things"),
            "say": ("What it could not read may hide a problem.",),
            "do": "Open the question: it says what could not be read. Often a second run is "
                  "enough.",
            "go": "Open the question on GitHub"},
        "asked": {
            "title": "{machine} asks for you",
            "say": ("It stopped on something that this page has no words for.",),
            "do": "Open the question on GitHub and read it.", "go": "Open the question on GitHub"},

        "pull": {
            "title": "The bot has prepared updates",
            "say": ("One pull request moves them together: {what}",),
            "do": "Merge it for a yes. Close it for a no: the next update run asks again.",
            "go": "Open the pull request"},
        "candidate-ready": {
            "title": "Release {version} is built, and waits for you",
            "say": ("It is published, but users do not get it yet: a person has to make it the "
                    "newest release.",),
            "do": "Follow the steps in the docs, in their order: first the test in the lab, on the "
                  "published files. Only when it passed, make it the newest release.",
            "go": "Open the steps"},
        "candidate-big": {
            "title": "Release {version} is ready, and it is a big one",
            "say": ("It is built and published, but users do not get it yet: a big release always "
                    "waits for you.",),
            "do": "Open the Thursday release, press \"Run workflow\", write {version}, and switch "
                  "the dry run off.",
            "go": "Open the Thursday release on GitHub"},
        "decision": {
            "title": "{update}",
            "say": ("{what}", "You have {from} now. The new version is out since {since}.",
                    "{whys}", "These newer versions wait too: {also}.",
                    "You said \"not now\" until {ended}. That time is over.",
                    "Nobody decided for 14 days, so the weekly check is red from {overdueFrom} on.",
                    "If nobody decides, the weekly check turns red on {askUntil}."),
            "do": "Read what is new, then choose."},
        "decisions": {
            "title": ("1 update waits for your yes", "{count} updates wait for your yes"),
            "say": ("Which ones is not known here now: the list of new versions could not be "
                    "read.",),
            "do": "Open the question: it lists them, and says how to decide.",
            "go": "Open the question on GitHub"},

        "not-known": {
            "title": "Some facts could not be read",
            "say": ("Not known now: {missing}.", "The next page tries again. If this stays for "
                                                 "days, look at the job that makes the page.")},
        "updates-not-known": {
            "title": "Not known: is there anything new for {names}?",
            "say": ("The place that lists the versions gave no answer. The next page tries again.",)},
        "candidate-not-known": {
            "title": "Release {version}: not known how far it is",
            "say": ("It is newer than the release that users have, and its tests could not be "
                    "read.",)},
        "needs-lab": {
            "title": "{update}",
            "say": ("{what}", "You have {from} now. The update run of {next} prepares the new one.",
                    "It also needs a test in the lab, so a lab must be on before users can get "
                    "it.")},
        "asks-soon": {
            "title": "{update}",
            "say": ("{what}", "It is new since {released}. It is a bigger step, so it needs your "
                              "yes: this page asks you from {counts} on.")},
        "hold-ends": {
            "title": "{update}",
            "say": ("{what}", "It is out since {since}. Your \"not now\" ends on {until}, and "
                              "then this page asks you again.",
                    "Your reason was: {reason}"),
            "go": "Open the list of updates on hold"},
        "system-by-hand": {
            "title": "{update}",
            "say": ("{what}", "You have {from} now. It belongs to the system of the computers, so "
                              "it comes with the next system release. A person still starts "
                              "that one.")},
        "answered": {
            "title": "{machine} still has an open question, but it is answered",
            "say": (("It asked about 1 thing on {last}. That is decided or done now.",
                     "It asked about {count} things on {last}. All of them are decided or done "
                     "now."),
                    "Its next run, on {next}, closes the question."),
            "go": "Open the question on GitHub"},
        "lab-failed": {
            "title": "The last test in the lab failed",
            "say": ("A person started it, on {last}. Some of these tests fail on purpose, to see "
                    "that a problem is noticed.",),
            "go": "Open the run"},

        "candidate-runs": {
            "group": "The next release", "title": "Release {version}", "note": "{stepNow}"},
        "pull-runs": {
            "group": "The prepared updates", "title": "{what}",
            "note": ("{merges}", "{testing}")},
        "next-update": {
            "group": "The update run of {next} prepares these", "title": "{update}",
            "note": "you have {from} now"},
        "next-system": {
            "group": "The next system release brings these", "title": "{update}",
            "note": "you have {from} now"},
        "together": {
            "group": "These wait for another part, and move together with it", "title": "{update}",
            "note": "waits for {with}"},
        "too-new": {
            "group": "Too new: a version has to be 7 days old first", "title": "{update}",
            "note": "counts from {counts} on"},
        "on-hold": {
            "group": "You said \"not now\"", "title": "{update}",
            "hint": "This page asks you again when the time is over. To say yes earlier, make a "
                    "pull request that changes the version.",
            "go": "Open the list of updates on hold",
            "note": ("out since {since}, not now until {until}", "{what}",
                     "Your reason: {reason}")},
    },

    "never": "It never ran.",
    "noQuestion": "It left no question for you, so the job itself is broken.",
    "stepNow": {"building": "it is being built", "testing": "it is being tested",
                "lab": "it is being tested in the lab", "waiting": "all tests passed; users get it "
                                                                   "on {next}"},
    "merges": "goes in by itself when its tests pass",
    "testing": "its tests are running",
    # why a release is stopped, and what to do
    "stopped": {
        "build": ("It could not be built.",
                  "Open the run and start the red jobs again. If they fail again, repair the "
                  "problem and make the next release: this one stays unused."),
        "tests": ("It is built, but a test failed.",
                  "Open the run: its summary says which test. Start it again once. If it fails "
                  "again, repair the problem and make the next release."),
        "lab": ("The test in the lab, on a real cluster of several computers, failed.",
                "Open the run: its summary says what went wrong. Start the test again once. If it "
                "fails again, repair the problem and make the next release."),
        "no-lab": ("It needs a test in the lab, and no lab is on.",
                   "Switch a lab on, and start the test in the lab again."),
        "publish": ("It is built and tested, but publishing it failed.",
                    "Open the run and start the red job again."),
        "unknown": ("The reason is not known here.", "Open the run and read its summary."),
    },

    # --- what users have, and the next release ---
    "latestTitle": "What users have now",
    "latest": "k4all {version}, since {date}.",
    "notes": "What is in it",
    "notKnown": "Not known.",
    "noCandidate": "No new release is on its way.",
    "candidateNotKnown": "Is a new release on its way? Not known.",
    "candidate": "On its way: {version}",
    "steps": {"built": "Built", "tested": "Tested", "lab": "Tested in the lab",
              "thursday": "Waits for Thursday", "yes": "Waits for your yes",
              "out": "Users get it"},
    "marks": {"done": ("✓", "done"), "now": ("▸", "now"), "next": ("·", "not yet"),
              "stopped": ("✕", "stopped here"), "not-needed": ("–", "not needed"),
              "not-known": ("?", "not known")},

    # --- the machines: (name, what it does) ---
    "machinesTitle": "What runs by itself",
    "machines": {
        "watch": ("The weekly check", "looks for updates that need you, security problems, and "
                                      "parts that get no more fixes"),
        "cluster": ("The update run", "prepares the small updates, every two weeks"),
        "node": ("The system release", "a new system image with all fixes, every three months"),
        "promotion": ("The Thursday release", "gives a release that passed its tests to all users"),
        "vm-weekly": ("The weekly test", "installs and upgrades the release that users have"),
        "lab": ("The lab", "tests on a cluster of several computers"),
    },
    "results": {"fine": "went well", "asked": "asks for you",
                "answered": "asked for you, and that is answered",
                "failed": "ended with an error", "late": "did not run when it should", "off": "is switched off",
                "never": "has not run yet", "not-built": "Not built yet: a person does this.",
                "not-known": "Not known.", "running": "Runs right now."},
    "last": "Last run: {last}, {result}.",
    "state": "It {result}.",
    "next": "Next: {next}.",
    "nextNotKnown": "Next: not known.",
    "byHand": "It runs when a person starts it.",

    # --- the last releases ---
    "historyTitle": "The last releases",
    "historyDate": "{version}, {date}",
    "releaseKinds": {
        "minor": "A big release: no cluster can skip it, and every computer restarts once.",
        "node": "A new system image: every computer restarts once.",
        "cluster": "Only programs inside the cluster: no computer restarts.",
    },
    "changed": "Changed: {changes}.",
    "nothingChanged": "No part got a new version.",
    "changesNotKnown": "What changed: not known.",
    "by": {"bot": "Made by the bot.", "hand": "Made by hand."},
    "byNotKnown": "Made by the bot or by hand: not known.",
    "labNote": "Tests in the lab are not listed here yet: nothing says which release they tested.",
    "otherIssues": ("1 more ticket on GitHub is marked for a person. It is not a problem that "
                    "these checks found.",
                    "{count} more tickets on GitHub are marked for a person. They are not "
                    "problems that these checks found."),
    "otherLink": "See the list",

    # --- the tests: those of a release, and the checks of a pull request ---
    "tests": {
        "code": "our own code", "install": "a new installation",
        "upgrade": ("an upgrade from {from}", "an upgrade"), "sync": "the update of a running cluster",
        "lab": "the lab", "lint-and-test": "our own code",
        "chart-pins": "the new packages fit our settings",
        "coupled-pins": "parts that belong together moved together",
        "kind-e2e": "a small test cluster runs with it",
    },
    "testResults": {"passed": ("✓", "passed"), "failed": ("✕", "failed"),
                    "running": ("▸", "running"), "not-run": ("–", "not done"),
                    "not-needed": ("–", "not needed"), "not-known": ("?", "not known")},

    # --- facts that can be missing ---
    "facts": {
        "releases": "the list of releases", "tags": "the versions that were started",
        "graph": "what kind of release each one is", "candidate": "how far the next release is",
        "issues": "the open questions", "pulls": "the pull request of the bot",
        "upstream": "the new versions of the parts", "holds": "your \"not now\" list",
        "workflows": "whether each job is switched on",
        "runs-watch": "the runs of the weekly check", "runs-cluster": "the update runs",
        "runs-node": "the runs of the system release",
        "runs-promotion": "the runs of the Thursday release",
        "runs-vm-weekly": "the runs of the weekly test", "runs-lab": "the tests in the lab",
    },

    # a version, where a package has numbers of its own
    "versions": {"plain": "{version}", "package": "package {version}",
                 "both": "{app} (package {version})"},

    # --- the parts of k4all: (name, what it is) ---
    # One line for each entry of bump-policy.yaml.
    "components": {
        "calico": ("Calico", "Calico is one of the two networks for the programs in the cluster."),
        "cilium": ("Cilium", "Cilium is one of the two networks for the programs in the cluster."),
        "cilium-cli": ("The Cilium tool", "The Cilium tool installs Cilium and looks at its state."),
        "metallb": ("MetalLB", "MetalLB gives services an address on your network."),
        "gateway-api": ("Gateway API", "Gateway API is a standard way to publish web applications."),
        "nmstate": ("nmstate", "nmstate changes the network settings of the computers."),
        "kube-vip": ("kube-vip", "kube-vip keeps one address for the cluster when it has several "
                                 "control computers."),
        "traefik": ("Traefik", "Traefik brings web requests from outside to the right program."),
        "multus-cni": ("Multus", "Multus gives a program or a virtual machine more than one "
                                 "network."),
        "ovs-cni": ("OVS CNI", "OVS CNI connects programs and virtual machines to network bridges."),
        "topolvm": ("TopoLVM", "TopoLVM gives programs space on the disks of their own computer."),
        "snapshot-controller": ("The snapshot controller", "The snapshot controller takes pictures "
                                                           "of volumes, for backups."),
        "rook-ceph": ("Rook", "Rook runs Ceph, the storage that spans several computers."),
        "ceph": ("Ceph", "Ceph is the storage that spans several computers."),
        "ceph-csi-drivers": ("The Ceph drivers", "The Ceph drivers connect programs to Ceph."),
        "cephcsi": ("The Ceph driver image", "The Ceph driver image connects programs to Ceph."),
        "csi-driver-nfs": ("The NFS driver", "The NFS driver gives programs space on NFS servers."),
        "velero": ("Velero", "Velero makes the backups of the cluster."),
        "velero-server": ("Velero", "Velero makes the backups of the cluster."),
        "velero-plugin-for-aws": ("Velero's S3 part", "Velero's S3 part puts backups in S3 "
                                                      "storage."),
        "kubevirt-velero-plugin": ("Velero's VM part", "Velero's VM part makes backups of virtual "
                                                       "machines."),
        "cert-manager": ("cert-manager", "cert-manager makes and renews the certificates for "
                                         "HTTPS."),
        "headlamp": ("Headlamp", "Headlamp is the web page of the cluster."),
        "metrics-server": ("metrics-server", "metrics-server measures processor and memory use."),
        "argocd": ("Argo CD", "Argo CD installs applications from Git."),
        "kubevirt": ("KubeVirt", "KubeVirt runs virtual machines in the cluster."),
        "cdi": ("CDI", "CDI brings disk images into the cluster for virtual machines."),
        "k4all-operator": ("The k4all operator", "The k4all operator installs and updates all the "
                                                 "other parts."),
        "k4all-addon": ("The k4all pages", "The k4all pages are k4all's part of Headlamp."),
        "hangar": ("Hangar", "Hangar is the console for virtual machines."),
        "cairn": ("Cairn", "Cairn is the console for storage."),
        "cellar": ("Cellar", "Cellar is the console for backups."),
        "cloister": ("Cloister", "Cloister runs whole clusters inside the cluster."),
        "galleria": ("Galleria", "Galleria is the application store."),
        "kubernetes": ("Kubernetes", "Kubernetes is the base of the cluster."),
        "yq": ("yq", "yq is a small tool that reads settings files."),
        "helm": ("Helm", "Helm is the tool that installs packages."),
    },
}

LANGUAGES = {"en": EN}
