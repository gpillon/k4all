<!-- What changes, and why. Name the issue: "Fixes #123" or "Part of #123". -->

## Release class

<!--
Only when the diff touches the release manifest or the host; otherwise delete
this section. Put the same answers in bootc/upgrade/changes/<number of this
pull request>.yaml: see "Change fragments" in CONTRIBUTING.md.
-->

- `class` (`cluster`, `node` or `minor`):
- `preReboot`, does it change what the upgrade tool does before the reboot (`true` or `false`):
- `summary`, optional: one sentence for people who run a cluster, for the status page. For example
  "The installer no longer takes a data partition that is not empty.":
- `hideUntilRelease`, optional, only for a security repair (`true`):
