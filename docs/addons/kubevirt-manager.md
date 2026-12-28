# kubevirt-manager

kubevirt-manager is a web console for virtual machines that older releases of k4all installed. This release does not have
it: [Hangar](hangar.md) takes its place.

On a cluster that had it, k4all removes the console and its roles. The virtual machines stay as they are. What is still in
use stays too: a priority class that a VM names, images in its catalog, and your own objects in its namespace. In Headlamp,
**k4all → Components** with **Show removed** says what was kept.

Its own site:
[github.com/kubevirt-manager](https://github.com/kubevirt-manager/kubevirt-manager).
