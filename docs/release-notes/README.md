# Release notes

One file per release, named after its tag (`v2.7.0.md`): the hand-written part
of the GitHub release. The release job of `.github/workflows/build.yaml` writes
the release body as `bootc/upgrade/release-body.md` (image, ISOs, how to
update) followed by this file (`release-checks.py body`), so the release
appears with its notes. Add the file in the release commit, before the tag.

For a minor release, `release-planner.py acceptances --notes <tag>` prints the
section on the CRD changes that were accepted for it (see "CRD changes in a
minor" in [CONTRIBUTING.md](../../CONTRIBUTING.md)).

`release-planner.py release-notes` writes the parts that nobody has to write by
hand. The release automation uses them, and they are good for any release:

- `changes` prints the component versions from -> to with links to upstream's
  notes, and the new component images, for clusters that pull from a mirror. It
  reads the release manifests of the release before and of this one, and the
  rendered charts: `plan` says which, and `bootc/upgrade/chart-facts.sh` fetches
  them (it needs the `helm` of the node image). The images that a component
  starts by itself are in no chart: `moreImages` in
  `bootc/upgrade/bump-policy.yaml` has a text for each minor that somebody looked
  up, and a version without a text is an error, here and in the tests.
- `tests` prints what was tested and what was not, and that arm64 had no VM test.

`release-planner.py release-ladder` writes the rows of the automatic patches in
the table of [upgrades.md](../upgrades.md): one row for each stream, made from
the entries with `automatic: true` in `bootc/upgrade/releases.yaml`. Do not edit
these rows by hand. Every other release has a row of its own, by hand.

A cluster patch has notes too, named the same way. Its body starts with
`bootc/upgrade/release-body-cluster-patch.md`, which has no ISO table and
names the release that has the ISOs (`release-path.py body`).

The cluster track writes the whole file, the entry in `releases.yaml` and the row
in `upgrades.md` for a cluster patch that it cuts by itself
([releasing.md](../releasing.md#the-cluster-track-cuts-a-cluster-patch)).
`release-planner.py entry` writes the same three files for a person. Once a person
changed one of them, that person makes the release, and tags it.

A final release is published before it is promoted. Until then its body says "In
test" after the title, and it ends with a place for "What was tested". Comments
mark both (`<!-- k4all:... -->`). The promotion removes the first, fills the second,
and changes nothing else (`release-planner.py release-text`). Leave the comments
when you edit a release: without the first ones the notice stays.

Without a file the release is published without notes, and the job warns.
A file whose name is not a release of `bootc/upgrade/releases.yaml` fails the
checks. A published release keeps its body: to change it later, use
`gh release edit <tag> --notes-file <file>`.

The short `notes` of `bootc/upgrade/releases.yaml` are something else: they go
into the upgrade graph, where the addon's Upgrades page shows them.
