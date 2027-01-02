---
versions: ">=2.8.0 <2.8.6"
page: upgrades
section: "What happens by itself"
action: notice
title: "v2.8.6 is the last release that a cluster with the default settings takes by itself"
---
From v2.8.6 the default is `mode: manual`: a person starts each upgrade. A node without the file
`/etc/k4all-upgrade.yaml` still takes v2.8.6 by itself, and after that it only says that a new release is there. Nothing has
to be done for that.

To keep the automatic patches, write the file on **each** node, before or after the update to v2.8.6:

```bash
printf 'mode: auto\n' | sudo tee /etc/k4all-upgrade.yaml     # this replaces the file
```

A file that says `mode: auto`, or has `window` or `autoAllow` and no `mode`, goes on as before.
