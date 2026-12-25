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
    "wrongClock": "The clock of this device is wrong: compare the date yourself.",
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
               "orange": ("1 thing waits for you", "{count} things wait for you")},
    "answers": {"nothing": "No. Everything goes on by itself.",
                "look": ("No. 1 thing is worth a look.", "No. {count} things are worth a look."),
                "not-known": "Not known: some facts could not be read."},

    # --- the colours: (symbol, words) ---
    "colours": {"red": ("✕", "Stopped: only you can move it"),
                "orange": ("?", "Waits for you"),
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
    "todayIssue": "Open the ticket on GitHub",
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
            "do": ("Open the ticket. For each problem, ship the repaired version, or write down "
                   "why it does not matter for k4all.", "{again}"),
            "go": "Open the ticket on GitHub"},
        "lab-release": {
            "title": "Release {version} failed a test in the lab",
            "say": ("It is the release that users have. The test ran on {last}, on a cluster of "
                    "several computers.",),
            "do": "Open the run: its summary says what went wrong. Start the same test again "
                  "once. If it fails again, repair the problem and make the next release.",
            "go": "Open the run"},
        # the same, when users have a later one with the system of that release
        "lab-release-image": {
            "title": "Release {version} failed a test in the lab",
            "say": ("Users have {newest}, and the system of its computers is the one of {version}. "
                    "The test ran on {last}, on a cluster of several computers.",),
            "do": "Open the run: its summary says what went wrong. Start the same test again "
                  "once. If it fails again, repair the problem and make the next system release.",
            "go": "Open the run"},
        "weekly-failed": {
            "title": "The newest release failed its weekly test",
            "say": ("The test of {last} installed the release that users have, and it went wrong. "
                    "k4all did not change since, so something outside did: a download, for example.",),
            "do": "Open the run: its summary says which step failed. If a second try fails too, "
                  "new installations are probably broken.",
            "go": "Open the run"},
        # the same, when it ran before the newest release was there
        "weekly-before": {
            "title": "The weekly test of {last} failed",
            "say": ("It tested the release before {version}.",),
            "do": ("Open the run: its summary says which step failed.",
                   "Start it again, to test {version}."),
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
            "do": ("Open it on GitHub and press \"Run workflow\".", "{form}"),
            "go": "Open the job"},
        "off": {
            "title": "{machine} is switched off",
            "say": ("GitHub does that after a long quiet time, or a person did it.",),
            "do": "Open it on GitHub and press \"Enable workflow\".", "go": "Open the job"},
        "end-of-life-over": {
            "title": "{product} {version} gets no more fixes since {end}",
            "say": ("Every k4all release is built on it, so a new security problem in it stays "
                    "open.",),
            "do": "Make the next big release, with a newer {product}.",
            "go": "Open the ticket on GitHub"},
        "changed-files": {
            "title": "The files of the release that users have are not the tested ones",
            "say": ("Somebody changed them after the tests, and users get them now.",),
            "do": "If the change is a mistake, take the release back. If it is right, write that "
                  "down. The steps are in the docs.",
            "go": "Open it on GitHub"},
        "published-files": {
            "title": "A published file is not right",
            "say": ("Clusters that still need it wait, and nothing tells their owners.",),
            "do": ("Open the ticket: it names the file, and says how to put it back.", "{again}"),
            "go": "Open the ticket on GitHub"},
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
            "go": "Open the ticket on GitHub"},
        "refused": {
            "title": ("1 update does not fit: {names}", "{count} updates do not fit: {names}"),
            "say": ("The new package refuses our settings, or takes something away.",),
            "do": ("Open the ticket: it says what does not fit.", "{again}"),
            "go": "Open the ticket on GitHub"},
        "unchecked": {
            "title": ("{machine} could not check 1 thing",
                      "{machine} could not check {count} things"),
            "say": ("What it could not read may hide a problem.",),
            "do": ("Open the ticket: it says what could not be read. Often a second run is "
                   "enough.", "{again}"),
            "go": "Open the ticket on GitHub"},
        "not-known-long": {
            "title": "Some facts could not be read for more than a day",
            "say": ("Not known since {since}: {missing}.",),
            "do": "Open the job that makes this page: its last run says what it could not read.",
            "go": "Open the job"},
        "updates-not-known-long": {
            "title": "Not known since {since}: is there anything new for {names}?",
            "say": ("The place that lists the versions gives no answer.",
                    "So nobody sees a new version, or a repaired security problem."),
            "do": "Look whether that place has moved. If so, write the new address into the rules "
                  "of the bot.",
            "go": "Open it on GitHub"},
        "asked": {
            "title": "{machine} asks for you",
            "say": ("It stopped on something that this page has no words for.",),
            "do": ("Open the ticket on GitHub and read it.", "{again}"),
            "go": "Open the ticket on GitHub"},

        "withdrawn": {
            "title": "The release that users have is withdrawn",
            "say": ("Somebody marked {version} as not good, so no cluster takes it any more. The "
                    "ones that have it stay on it.",),
            "do": "Make the next release: the steps are in the docs.", "go": "Open the steps"},
        "pull": {
            "title": "The bot has prepared updates",
            "say": ("One pull request moves them together: {what}",),
            "do": "Merge it for a yes. Close it for a no: the next update run asks again.",
            "go": "Open the pull request"},
        "pull-held": {
            "title": "A person stopped the prepared updates",
            "say": ("The bot put them in one pull request: {what}", "{stopped}"),
            "do": "Take that back when they may go on. Or close the pull request: the next update "
                  "run then makes a new one.",
            "go": "Open the pull request"},
        "pull-stuck": {
            "title": "The prepared updates do not move",
            "say": ("The bot put them in one pull request: {what}", "{stuck}"),
            "do": "Open it and look. Or close it: the next update run then makes a new one.",
            "go": "Open the pull request"},
        "candidate-lab": {
            "title": "Release {version}: was it tested in the lab?",
            "say": ("It is published, but users do not get it yet. This page cannot see a test in "
                    "the lab for it.",),
            "do": "Look at the last runs of the lab first. If one tested the published files of "
                  "{version} and passed, go on in the docs after that step. If not, start it: the "
                  "docs say how.",
            "go": "Open the last runs of the lab"},
        "candidate-no-lab": {
            "title": "Release {version}: no result from the lab",
            "say": ("It is published since {since}. Users get it only after a test on a cluster of "
                    "several computers.", "{noResult}", "{runsNow}", "{alsoYou}"),
            "do": "{labDo}", "go": "Open the last runs of the lab"},
        "candidate-ready": {
            "title": "Release {version} is built, and waits for you",
            "say": ("It is published, but users do not get it yet: a person has to make it the "
                    "newest release.",),
            "do": "{labDone} Go on in the docs after that step.",
            "go": "Open the steps"},
        "candidate-person": {
            "title": "Release {version} waits for a test by you",
            "say": ("{untestedWhy}", "It waits since {since}. Until you give it to the users, they "
                    "do not get it, and the bot takes no other updates in."),
            "do": ("{untestedDo}", "{thenDo}"),
            "go": "Open the Thursday release on GitHub"},
        "candidate-big": {
            "title": "Release {version} is ready, and it is a big one",
            "say": ("It is built and published, but users do not get it yet: a big release always "
                    "waits for you.",),
            "do": "Open the Thursday release, press \"Run workflow\", write {version}, and switch "
                  "the dry run off.",
            "go": "Open the Thursday release on GitHub"},
        "decision": {
            "title": "{update}",
            "say": ("{what}", "You have {from} now. The new version is out since {released}.",
                    "{line}", "{whys}", "These newer versions wait too: {also}.",
                    "You said \"not now\" until {ended}. That time is over.",
                    "Nobody decided for 14 days, so the weekly check is red since {overdueFrom}.",
                    "If nobody decides, the weekly check turns red on {askUntil}."),
            "do": "Read what is new, then choose."},
        "by-hand": {
            "title": "{update}",
            "say": ("{what}", "You have {from} now. The new version is out since {released}.",
                    "This update needs more than a new number, so the bot cannot prepare it."),
            "do": "Make a pull request with the new version. The rules of the bot say what else "
                  "it needs: look for {key} there.",
            "go": "Open the rules of the bot"},
        "by-hands": {
            "title": ("The bot cannot prepare 1 update", "The bot cannot prepare {count} updates"),
            "say": ("It needs more than a new number, so a person has to bring it.",
                    "Whether that is done is not known here now: the list of new versions could "
                    "not be read."),
            "do": "Open the ticket: it says which one, and what it needs. Make a pull request with "
                  "the new version.",
            "go": "Open the ticket on GitHub"},
        "system-due": {
            "title": "It is time for the next system release",
            "say": ("{readyOnes}", "New for the system of the computers: {system}.",
                    "The oldest version that was skipped is from {skipped}: 90 days ago, or more.",
                    "{highs}"),
            "do": "Make the next system release: the steps are in the docs. One release takes all "
                  "of these.",
            "go": "Open the steps"},
        "merged-long": {
            "title": ("1 update is ready and waits for a release",
                      "{count} updates are ready and wait for a release"),
            "say": ("{changes}.", "This is in our code already, but users do not get it before a "
                                  "person makes the release. It waits since {since}: 14 days or "
                                  "more."),
            "do": "Make the next release: the steps are in the docs. One release takes all that "
                  "is ready.",
            "go": "Open the steps"},
        "end-of-life": {
            "title": "{product} {version} gets no more fixes after {end}",
            "say": ("Every k4all release is built on it. A new {product} needs a big release, and "
                    "that takes time.",),
            "do": "Plan the next big release, with a newer {product}.",
            "go": "Open the ticket on GitHub"},
        "lab-other": {
            "title": "Release {version} failed a test in the lab",
            "say": ("It is not the release that users get now. The test ran on {last}.",),
            "do": "Open the run: its summary says what went wrong. If it does not matter any more, "
                  "test the newest release: this page looks at the last test.",
            "go": "Open the run"},
        "decisions": {
            "title": ("1 update waits for your decision",
                      "{count} updates wait for your decision"),
            "say": ("Which ones is not known here now: the list of new versions could not be "
                    "read.",),
            "do": "Open the ticket: it lists them, and says how to decide.",
            "go": "Open the ticket on GitHub"},

        "not-known": {
            "title": "Some facts could not be read",
            "say": ("Not known now: {missing}.", "The next page tries again. If this stays for "
                                                 "days, look at the job that makes the page.")},
        "updates-not-known": {
            "title": "Not known: is there anything new for {names}?",
            "say": ("The place that lists the versions gave no answer. The next page tries again.",)},
        "candidate-not-known": {
            "title": "Release {version}: not known how far it is",
            "say": ("It is newer than the release that users have. {unsure}",)},
        "candidate-lab-waits": {
            "title": "Release {version} waits for a lab",
            "say": ("It is published since {since}. Users get it only after a test on a cluster of "
                    "several computers.", "{noResult}", "{runsNow}", "{alsoYou}",
                    "If there is no result after three days, this page asks you."),
            "go": "Open the last runs of the lab"},
        "candidate-lab-again": {
            "title": "Release {version} is tested in the lab a second time",
            "say": ("It passed the first test. Then a person started another one, and users get the "
                    "release only after that one ended.",
                    "If no lab takes it, GitHub stops it after a day, and the first test counts.",
                    "{alsoYou}"),
            "go": "Open the second test"},
        "candidate-early": {
            "title": "Release {version} comes a week later",
            "say": ("All its tests passed. But it was published less than a day before the next "
                    "Thursday release, so that one does not take it yet.",
                    "The one after it, on {later}, looks at it again."),
            "go": "Open the release"},
        "candidate-overtaken": {
            "title": "Release {version} waits too",
            "say": ("It is published, but users do not get it yet. Release {newer} is newer, and on "
                    "its way: it takes the place of this one.",),
            "go": "Open the release"},
        "pull-waits": {
            "title": "The prepared updates wait for release {release}",
            "say": ("The bot put them in one pull request: {what}", "Its tests passed. But the bot "
                    "takes nothing in while a release is on its way.",
                    "When users have that release, the next update run takes this in."),
            "go": "Open the pull request"},
        "system-soon": {
            "title": "{systemTitle}",
            "say": ("{highs}", "{readyOnes}", "New for the system of the computers: {system}.",
                    "{starts}", "This page asks you for it on {asks}."),
            "go": "Open the steps"},
        "merged": {
            "title": ("1 update is ready and waits for a release",
                      "{count} updates are ready and wait for a release"),
            "say": ("{changes}.", "This is in our code already, but users do not get it before a "
                                  "person makes the release. It waits since {since}.",
                    "This page asks you for it on {asks}."),
            "go": "Open the steps"},
        "security-unsure": {
            "title": ("1 security problem: does our version have it?",
                      "{count} security problems: does our version have them?"),
            "say": (("The weekly check of {checked} found it in the security list of {lists}. It is "
                     "rated \"high\".",
                     "The weekly check of {checked} found them in the security list of {lists}. "
                     "They are rated \"high\"."),
                    ("The list does not say for which versions, so our program cannot tell whether "
                     "our version has it: a person has to look.",
                     "The list does not say for which versions, so our program cannot tell whether "
                     "our version has them: a person has to look."),
                    "A new release does not end this. It ends when somebody writes down why it "
                    "does not matter for k4all, or when the list changes.")},
        "security-part": {
            "title": ("1 security problem in {names}", "{count} security problems in {names}"),
            "say": (("The weekly check of {checked} found it in the security list of Kubernetes. It "
                     "is rated \"high\".",
                     "The weekly check of {checked} found them in the security list of Kubernetes. "
                     "They are rated \"high\"."),
                    ("That is not the worst rating, so it waits for the release that brings the "
                     "repaired version.",
                     "That is not the worst rating, so they wait for the release that brings the "
                     "repaired versions."))},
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
            "say": ("{what}", "It is out since {released}. Your \"not now\" ends on {until}, and "
                              "then this page asks you again.",
                    "{line}", "Your reason was: {reason}"),
            "go": "Open the list of updates on hold"},
        "answered": {
            "title": ("{machine} asked you about 1 thing. It is done",
                      "{machine} asked you about {count} things. All are done"),
            "say": ("Its next run, on {next}, closes the ticket if it finds nothing new.",),
            "go": "Open the ticket on GitHub"},
        "no-result": {
            "title": "{machine} of {last} ended without a result",
            "say": ("Somebody stopped it, or it took too long. So nobody knows what it would have "
                    "found.", "{nextRun}"),
            "go": "Open the run"},
        # the same in the lab, where a person starts them
        "no-result-lab": {
            "title": "A test in the lab of {last} ended without a result",
            "say": ("Somebody stopped it, it took too long, no lab took it, or what a person asked "
                    "for did not fit. So it says nothing about a release.",),
            "go": "Open the run"},
        "lab-extra": {
            "title": "One more test of release {version} failed in the lab",
            "say": ("It ran on {last}. It is not the test that decides about this release, so it "
                    "does not hold it.",),
            "go": "Open the run"},
        "lab-failed": {
            "title": "A test in the lab failed on {last}",
            "say": ("A person started it. Its name does not say that it tested a release.",
                    "If you broke it on purpose, there is nothing to do. If not, open the run."),
            "go": "Open the run"},

        "candidate-runs": {
            "group": "The next release", "title": "Release {version}", "note": "{stepNow}"},
        "pull-runs": {
            "group": "The prepared updates", "title": "{what}",
            "note": ("{merges}", "{testing}")},
        "next-update": {
            "group": "The update run of {next} prepares these", "title": "{update}",
            "note": "you have {from} now"},
        "security-later": {
            "group": "The weekly check looks at this next",
            "title": "The security problems of {version} are not looked up yet",
            "note": "The weekly check does it on {next}"},
        "system": {
            "group": "The next system release brings these", "title": "{brings}",
            "note": ("{starts}", "This page asks you on {asks}")},
        "together": {
            "group": "These wait for another part, and move together with it", "title": "{update}",
            "note": "waits for {with}"},
        "too-new": {
            "group": "Too new: a version has to be 7 days old first", "title": "{update}",
            "note": "can be used from {counts}"},
        "on-hold": {
            "group": "You said \"not now\"", "title": "{update}",
            "hint": "This page asks you again when the time is over. To say yes earlier, make a "
                    "pull request that changes the version.",
            "go": "Open the list of updates on hold",
            "note": ("out since {released}, not now until {until}", "{what}", "{line}",
                     "Your reason: {reason}")},
    },

    "never": "It never ran.",
    "noQuestion": "It left no ticket for you, so the job itself is broken.",
    "line": "The first version of this line is out since {first}.",
    "nextRun": "The next one is on {next}.",
    # why it is not known how far the next release is
    "unsure": {"tests": "What became of its tests could not be read.",
               "promotion": "Its tests passed. Whether the Thursday release takes it is not known "
                            "here."},
    # what one repairs is only seen by the next run of the same job
    "again": {"watch": "Then start the weekly check again: it closes the ticket.",
              "cluster": "Then start the update run again: it closes the ticket.",
              "node": "Then start the system release again: it closes the ticket.",
              "promotion": "The Thursday release closes the ticket when it finds nothing wrong."},
    # the forms on GitHub that ask for something
    "form": {"promotion": "It asks for a version. With the dry run on it changes nothing, and "
                          "that is enough here."},
    # how a person stopped the pull request of the bot, and why it does not move
    "held": {"label": "It has the label \"hold\".", "draft": "It is a draft.",
             "changes": "A review asks for changes."},
    "stuck": {"conflict": "It does not fit the newest code any more, so nobody can merge it.",
              "tests": "Not all of its tests gave a result.",
              "open": "All its tests passed some hours ago, and it is still open."},
    "stepNow": {"building": "it is being built", "testing": "it is being tested",
                "lab": "it is being tested in the lab",
                "lab-waits": "it waits for its test in the lab, which starts by itself",
                "waiting": "all tests passed; users get it on {next}"},
    # of a release that waits for the lab
    "noResult": {"waits": "That test starts by itself when a lab is free. It has no result yet.",
                 "stuck": "The last test gave no result, and no other one starts by itself."},
    "runsNow": "One runs right now.",
    # a release with a new version of something that no automatic test runs
    "untested": {"why": "It passed the tests that run by themselves. But it may change something "
                        "in {names}, and none of those tests runs {names}.",
                 "do": "Test it on a cluster with {names}.",
                 "whyNot": "It passed the tests that run by themselves, and they do not test all "
                           "that it changes.",
                 "doNot": "Open the last Thursday release: it says what you have to test.",
                 "command": "Then give it to the users with this command:",
                 "form": "Then open the Thursday release, press \"Run workflow\", write {version}, and "
                         "switch the dry run off.",
                 "alsoYou": "It may also change something in {names}, and no automatic test runs "
                            "{names}. So it needs a test by you too, on a cluster with {names}: you "
                            "can begin now."},
    # what these are tested with: the operator sets the values of Cilium
    "testedAs": {"cilium-cli": "Cilium", "k4all-operator": "Cilium"},
    "labDo": {"now": "Wait for the end of this one. If it gives no result either, open it: it says "
                     "why.",
              "none": "Open the last run of the lab: it says why there was no result. Look whether "
                      "a lab is on, and start the test again."},
    "labDone": {"passed": "The test in the lab passed.",
                "not-needed": "It needs no test in the lab."},
    # the updates of the system, and its security problems that do not make a check red
    "systemTitle": {"soon": "The next system release is due soon",
                    "ready": ("1 update of the system is ready and waits for a release",
                              "{count} updates of the system are ready and wait for a release"),
                    "high": ("The system of the computers has a known security problem",
                             "The system of the computers has known security problems")},
    "ready": ("{ready} is ready: only the release is missing. It waits since {sinceReady}.",
              "{ready} are ready: only the release is missing. They wait since {sinceReady}."),
    "starts": {"person": "A person starts the next system release, for now.",
               "itself": "The next system release starts by itself."},
    "highs": ("The weekly check of {checked} found 1 security problem {found} that is rated "
              "\"high\". That is not the worst rating, so it waits for the next system release.",
              "The weekly check of {checked} found {count} security problems that are rated "
              "\"high\": {found}. That is not the worst rating, so they wait for the next system "
              "release."),
    "listOf": {"Kubernetes": "Kubernetes", "the kernel": "the kernel"},
    "part": ("{name} {version}", "is repaired in {fixed}"),
    "highGo": "Open the run of the weekly check",
    "highSteps": "When one does not matter for k4all: how to write that down",
    "labRun": "Open the run in the lab",
    "stepsLink": "Open the steps in the docs",
    "highIn": {"Kubernetes": ("in Kubernetes", "{count} in Kubernetes"),
               "the kernel": ("in the kernel", "{count} in the kernel")},
    "merges": "goes in by itself when its tests pass",
    "testing": "its tests are running",
    # where to look when the Thursday release does not take it
    "heldRuns": "Open the Thursday release on GitHub",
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
        "held": ("It is built and published, but the Thursday release does not take it: a check is "
                 "missing or red.",
                 "Look there which check it is. Repair that, or make the next release."),
        "slow": ("Its build runs for more than 6 hours, and that is too long.",
                 "Open the run and look which job does not end. Stop it, and start that job "
                 "again."),
        "published-tests": ("The published files failed a test.",
                            "Open the run: its summary says which test. Start it again once. If it "
                            "fails again, repair the problem and make the next release."),
        "no-lab": ("It needs a test in the lab, and no lab is on.",
                   "Switch a lab on, and start the test in the lab again."),
        "publish": ("It is built and tested, but publishing it failed.",
                    "Open the run and start the red job again."),
        "unknown": ("The reason is not known here.", "Open the run and read its summary."),
    },

    # --- what users have, and the next release ---
    "latestTitle": "What users have now",
    "latest": "k4all {version}, published on {date}.",
    "notes": "What is in it",
    "notKnown": "Not known.",
    "noCandidate": "No new release is on its way.",
    "candidateNotKnown": "Is a new release on its way? Not known.",
    "candidate": "On its way: {version}",
    "steps": {"built": "Built", "tested": "Tested", "lab": "Tested in the lab",
              "thursday": "Waits for Thursday", "yes": "Waits for you to make it the newest",
              "out": "Users get it"},
    "marks": {"done": ("✓", "done"), "now": ("▸", "now"), "next": ("·", "not yet"),
              "stopped": ("✕", "stopped here"), "waits": ("?", "waits for you"),
              "waits-by-itself": ("▸", "waits, and starts by itself"),
              "not-needed": ("–", "not needed"),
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
    "last": "Last run: {last}.",
    "results": {"fine": "It went well.", "asked": "It asks for you.",
                "answered": "It asked you something, and that is done.",
                "failed": "It ended with an error.", "late": "It did not run when it should.",
                "on-purpose": "It was broken on purpose, and the test saw that.",
                "off": "It is switched off.", "never": "It has not run yet.",
                "not-built": "Not automatic yet: you do this by hand.",
                "not-known": "Not known.", "running": "It runs right now."},
    "unfinished": "The one of {unfinished} ended without a result.",
    "next": "Next: {next}.",
    "nextNotKnown": "Next: not known.",
    "byHand": "It runs when a person starts it.",
    "onRelease": "It starts by itself when a release waits for it. A person can start it too.",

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
    "withdrawn": "Withdrawn: no cluster takes it any more.",
    "labNote": "A test in the lab is listed only when its run says which release it tested.",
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
        "change-fragment": "the note for the release text is there",
        "release pins (report only)": "every file that it names can be downloaded",
        "published-kind-e2e": "a small test cluster with the published files",
        "published-vm-sync": "the update of a running cluster with the published files",
        "published-vm-test": "new and upgraded computers with the published files",
        "test": "our own web pages", "helm-template": "our own web pages can be installed",
    },
    "testResults": {"passed": ("✓", "passed"), "failed": ("✕", "failed"),
                    "running": ("▸", "running"), "not-run": ("–", "not done"),
                    "not-needed": ("–", "not needed"), "not-known": ("?", "not known")},

    # --- facts that can be missing ---
    "facts": {
        "releases": "the list of releases", "tags": "the versions that were started",
        "graph": "what kind of release each one is", "candidate": "how far the next release is",
        "issues": "the open tickets", "pulls": "the pull request of the bot",
        "upstream": "the new versions of the parts", "holds": "your \"not now\" list",
        "workflows": "whether each job is switched on",
        "runs-watch": "the runs of the weekly check", "runs-cluster": "the update runs",
        "runs-node": "the runs of the system release",
        "runs-promotion": "the runs of the Thursday release",
        "promotion": "what the Thursday release does next",
        "runs-vm-weekly": "the runs of the weekly test", "runs-lab": "the tests in the lab",
        "merged": "which updates wait for a release",
        "previous": "since when that is so", "advisories": "the security problems of the system",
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
