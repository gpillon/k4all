# Release notes

One file per release, named after its tag (`v2.7.0.md`): the hand-written part
of the GitHub release. The release job of `.github/workflows/build.yaml` writes
the release body as `bootc/upgrade/release-body.md` (image, ISOs, how to
update) followed by this file (`release-checks.py body`), so the release
appears with its notes. Add the file in the release commit, before the tag.

For a minor release, `release-planner.py acceptances --notes <tag>` prints the
section on the CRD changes that were accepted for it (see "CRD changes in a
minor" in [CONTRIBUTING.md](../../CONTRIBUTING.md)).

A cluster patch has notes too, named the same way. Its body starts with
`bootc/upgrade/release-body-cluster-patch.md`, which has no ISO table and
names the release that has the ISOs (`release-path.py body`).

A final release is published before it is promoted. Until then its body says "In
test" after the title, and it ends with a place for "What was tested". Comments
mark both (`<!-- k4all:... -->`), and the promotion fills or removes them
(`release-planner.py release-text`). Leave the comments when you edit a release.

Without a file the release is published without notes, and the job warns.
A file whose name is not a release of `bootc/upgrade/releases.yaml` fails the
checks. A published release keeps its body: to change it later, use
`gh release edit <tag> --notes-file <file>`.

The short `notes` of `bootc/upgrade/releases.yaml` are something else: they go
into the upgrade graph, where the addon's Upgrades page shows them.
