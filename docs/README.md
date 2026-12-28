# The documentation of k4all

**To run k4all, read [the documentation site](https://gpillon.github.io/k4all/docs/latest/).** It has these pages for
each release, as they are true for it. Here they are the ones of the next release.

What k4all is, and how to install it: [README.md](../README.md). What the words mean: [GLOSSARY.md](../GLOSSARY.md).

## I run a cluster

| Page | It answers |
|---|---|
| [upgrades.md](upgrades.md) | How does a new release reach my nodes? How do I start, delay or stop it? What do I do when it stops? How do I get a lost node back? |
| [upgrade-checks.md](upgrade-checks.md) | What does "Before you upgrade" say about my workloads, and what does each answer do? |
| [old-releases.md](old-releases.md) | My cluster is on a release before v2.8.0. What do I do by hand first? |
| [release-notes/](release-notes) | What is in a release? |
| [networking.md](networking.md) | How do I set the addresses, the CNI, the ingress, the load balancer, the firewall and the OVS bridge? |
| [node-settings.md](node-settings.md) | How do I change max pods, dedicated CPUs, hugepages or the IOMMU? |
| [topolvm.md](topolvm.md), [rook.md](rook.md), [nfs.md](nfs.md) | Where do volumes live: on the disk of the node, on Ceph, or on my NFS server? |
| [virtualization.md](virtualization.md), [guest-bridge.md](guest-bridge.md) | How do I run virtual machines, and look into them? |
| [velero.md](velero.md) | How do I back up what runs in the cluster? |
| [cloister.md](cloister.md) | How do I run Kubernetes clusters inside the cluster? |
| [headlamp-plugin.md](headlamp-plugin.md) | What can I do on the pages of the k4all addon in Headlamp? |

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
| [CONTRIBUTING.md](../CONTRIBUTING.md) | How do I propose a change, run the tests, or add a component? |
| [documentation-site.md](documentation-site.md) | Where does a text for [the documentation site](https://gpillon.github.io/k4all/docs/) go? How do I correct the documentation of a release that is out? |
| [adr/](adr) | Why is it like this? One decision in each file |
| [agents/](agents) | What an AI agent that works here has to know |
