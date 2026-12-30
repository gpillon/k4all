# The documentation of k4all

**To run k4all, read [the documentation site](https://gpillon.github.io/k4all/docs/latest/).** It has these pages for
each release, as they are true for it. Here they are the ones of the next release.

What k4all is, and how to install it: [README.md](../README.md). What the words mean: [GLOSSARY.md](../GLOSSARY.md).

## I run a cluster

| Page | It answers |
|---|---|
| [install.md](install.md) | How does a machine become a cluster, and with which ISO? |
| [add-and-remove-nodes.md](add-and-remove-nodes.md) | How does a node join the cluster, and how does it leave? |
| [join-volume.md](join-volume.md) | How do I install a node that joins by itself, with nothing typed on it? |
| [upgrades.md](upgrades.md) | How does a new release reach my nodes? |
| [upgrade-several-nodes.md](upgrade-several-nodes.md), [upgrade-drains.md](upgrade-drains.md) | In which order do the nodes go, and what holds a drain? |
| [upgrade-stopped.md](upgrade-stopped.md), [upgrade-reinstall.md](upgrade-reinstall.md) | What do I do when an upgrade stops, or a node is lost? |
| [upgrade-settings.md](upgrade-settings.md), [upgrade-cluster-patches.md](upgrade-cluster-patches.md), [upgrade-internals.md](upgrade-internals.md) | How do I start, delay or stop an upgrade, and what happens in it? |
| [upgrade-checks.md](upgrade-checks.md) | What does "Before you upgrade" say about my workloads, and what does each answer do? |
| [old-releases.md](old-releases.md) | My cluster is on a release before v2.8.0. What do I do by hand first? |
| [release-notes/](release-notes) | What is in a release? |
| [networking.md](networking.md) | How do I set the addresses, the CNI, the ingress, the load balancer, the firewall and the OVS bridge? |
| [kube-vip.md](kube-vip.md), [keepalived-to-kube-vip.md](keepalived-to-kube-vip.md) | How does the API stay reachable with several control planes? |
| [metallb.md](metallb.md), [proxy.md](proxy.md) | Which addresses do Services get, and how do I work behind a proxy? |
| [node-settings.md](node-settings.md) | How do I change max pods, dedicated CPUs, hugepages or the IOMMU? |
| [topolvm.md](topolvm.md), [rook.md](rook.md), [nfs.md](nfs.md) | Where do volumes live: on the disk of the node, on Ceph, or on my NFS server? |
| [virtualization.md](virtualization.md), [guest-bridge.md](guest-bridge.md) | How do I run virtual machines, and look into them? |
| [velero.md](velero.md) | How do I back up what runs in the cluster? |
| [cloister.md](cloister.md) | How do I run Kubernetes clusters inside the cluster? |
| [headlamp-plugin.md](headlamp-plugin.md) | What can I do on the pages of the k4all addon in Headlamp? |
| [addons/](addons) | What does each addon and component do, and how do I turn it on? |

## I make releases of k4all

| Page | It answers |
|---|---|
| [releasing.md](releasing.md) | How does a normal week look? What waits for me? How do I stop it, cut a release, or take one back? |
| [release-automation.md](release-automation.md) | Which workflow does what, what may it do, and what does it need on GitHub? |
| [lab-tests.md](lab-tests.md) | What is a release tested on, and why is a lab test red? |
| [lab-runner.md](lab-runner.md) | How do I set up the lab, and keep it going? |
| [security-advisories.md](security-advisories.md) | What does the watch do with an advisory? |
| [release-history.md](release-history.md), [status-page-ai-texts.md](status-page-ai-texts.md) | What do the history and the status page keep and say, and from where? |

## I change k4all

| Page | It answers |
|---|---|
| [how-k4all-is-built.md](how-k4all-is-built.md) | What are the parts, where is each one, and how does a change get from a commit to a node? |
| [CONTRIBUTING.md](../CONTRIBUTING.md) | How do I propose a change, run the tests, or add a component? |
| [documentation-site.md](documentation-site.md) | Where does a text for [the documentation site](https://gpillon.github.io/k4all/docs/) go? How do I correct the documentation of a release that is out? |
| [adr/](adr) | Why is it like this? One decision in each file |
| [agents/](agents) | What an AI agent that works here has to know |
