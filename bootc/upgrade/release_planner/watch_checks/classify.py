# SPDX-License-Identifier: GPL-3.0-or-later
"""What the cluster track and the node track would ship from main today
(`release-planner.py classify`).

Never red: until the tracks publish, their red reasons are lines of the
summary (k4all#245). Facts: classify-*.json, written by
watch-facts/classify.sh.
"""

from release_planner import classifier

TITLE = "What main would ship"


def check(facts):
    lines = []
    for track in classifier.TRACKS:
        name = "%s track" % track.capitalize()
        try:
            result = classifier.classify(track, facts)
        except Exception as exc:    # an exception here would turn the watch red
            lines.append("%s, **RED**: could not check: %s: %s"
                         % (name, type(exc).__name__, exc))
            continue
        lines += classifier.lines(result)
        lines += ["%s, **RED**: %s" % (name, reason) for reason in result["red"]]
    return [], lines
