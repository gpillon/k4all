# Lending a lab: the lab runner

Some tests of a k4all release need several nodes, more than GitHub's own
runners can hold. They run on a **lab runner**: one VM in your lab, which
takes jobs of this repository. The k4all nodes are VMs inside that VM.
Whichever lab is on takes the next job.

This page is for lab owners. The recipe is in
[`bootc/tests/lab/runner`](../bootc/tests/lab/runner).

## Minimum size

| Label | Nodes | vCPU | RAM | Disk |
|---|---|---|---|---|
| `lab-3node` | 3 | about 12 | about 48 GiB | about 400 GB |
| `lab-2node` | 2 | about 8 | about 32 GiB | about 280 GB |

The VM needs nested virtualization: turn it on in the hypervisor and give
the VM the host's CPU type. It also needs direct HTTPS access to the internet
(no proxy). Nothing has to reach the VM from the internet.

## What the lab gives away, and what it does not

- The VM is thrown away after each job: it takes one job, powers itself off,
  and your side puts it back to its template.
- It has no access to your hypervisor and holds no credential of the k4all
  release automation. It can never publish or push.
- Jobs start by dispatch or on a schedule, never for a pull request: see
  [Pull requests stay out](#pull-requests-stay-out).
- A job is root inside the VM, and the VM is a machine on your network. Put
  it on a network that reaches the internet only. The nested nodes cannot
  reach private addresses, but the VM can.
- The logs and artifacts are public. Your settings are redacted from them:
  see [What is redacted](#what-is-redacted).

## Pull requests stay out

A pull request of a fork can bring a workflow of its own that names the label
of the lab runners. Three things keep its code out of your lab. The first two
are both needed:

1. **A setting of the repository**: Settings > Actions > General > "Require
   approval for all external contributors". No workflow of an outside pull
   request starts before a maintainer approves it. If this setting is weaker,
   anybody can send jobs to your lab. Maintainers: keep it on, and read the
   workflow files of a pull request before you approve its run.
2. **The runner itself** checks the event before the first step
   ([`job-started.sh`](../bootc/tests/lab/runner/job-started.sh)). For any
   other event than a dispatch or a schedule it switches the VM off at once
   ([`end-machine.sh`](../bootc/tests/lab/runner/end-machine.sh)). To fail the
   job is not enough: GitHub's runner still runs the steps that have
   `if: always()`. The refused job ends as a lost runner on GitHub, and your
   reset loop puts the VM back to its template as after any other job.
3. **A test of the repository** checks that no workflow on `main` brings a
   pull request to a lab runner.

A template made before `end-machine.sh` existed does not have the second
barrier: build it again.

## Set it up

You need a VM with Ubuntu 24.04 (amd64) and a user with passwordless sudo and
your SSH key. On that VM:

```bash
git clone https://github.com/gpillon/k4all && cd k4all
cp bootc/tests/lab/runner/settings.env.example ~/settings.env
editor ~/settings.env
sudo bootc/tests/lab/runner/install.sh ~/settings.env
rm ~/settings.env
sudo poweroff
```

`install.sh` checks the size, installs the packages and GitHub's runner, and
names the machine `k4all-lab-runner`, because GitHub prints a runner's
machine name in every log. It copies the settings to
`/etc/k4all-lab/settings.env`, their only place.

With the VM off, take a snapshot named `template`. Don't boot the VM between
`install.sh` and the snapshot, and turn off its autostart: only the reset
loop starts it.

The reset loop runs in your lab, outside the VM, where your hypervisor's
commands work:

```bash
cp bootc/tests/lab/runner/reset-loop.conf.example ~/k4all-lab.conf
editor ~/k4all-lab.conf       # examples for libvirt and Proxmox VE
bootc/tests/lab/runner/reset-loop.sh ~/k4all-lab.conf
```

Whenever the VM is off, the loop resets it and starts it. To take your lab
away, stop the loop and shut the VM down.

Then a maintainer starts the **Lab** workflow (Actions > Lab > Run workflow).
Its smoke job installs one node from the Latest release and checks it.

Build the template again when GitHub's runner is too old to connect, or when
the recipe changes.

## Registration

`LAB_REGISTRATION` in the settings file says how the lab stays registered
with GitHub. It is the only line to change; then make a new template.

| | `ephemeral` (default) | `persistent` |
|---|---|---|
| Registered | again for each job | once, kept in the template |
| Jobs per registration | one, GitHub sees to it | one by our scripts. GitHub can hand over a second job while the VM stops, and that job fails |
| Needs | an administrator's credential on the lab's side, for a new token each time (a token lasts one hour) | one token, while `install.sh` runs (it reads it from stdin) |
| Lab off | GitHub removes the runner after 1 day; the loop registers it again | GitHub removes it after 14 days; then make a new template |
| A job could steal | nothing that lasts | the runner's own credentials, which can take later jobs |

A lab owner who does not administer the repository cannot use `ephemeral`
without a token from a maintainer for every job.

## What is redacted

[`lab-redact.py`](../bootc/tests/lab/lab-redact.py) replaces with `***`, in
the log and in every file before the upload:

- every value of the settings file, whole and in its parts, except the size
  and the registration mode;
- the VLAN number, where the text says it is one (`vlan 7`, `eth0.7`);
- the VM's own addresses, MACs, gateways, DNS servers and domain, found at
  run time.

A job whose settings cannot be redacted, for example a value shorter than 4
characters, uploads nothing. The size of the machine and its CPU model stay
visible. An encoded value (base64, for example) is not found: keep the
credentials of your lab out of the VM.

## The private network

The nested nodes are on a bridge inside the VM, behind NAT, with the same
addresses in every lab: `10.213.77.0/24`
([`network.env`](../bootc/tests/lab/network.env)). A job stops when your
network uses that range.

## The result of a run

The **report** job of the workflow runs on a GitHub runner and tells apart:

- **passed** and **failed**: a lab ran the test;
- **no-lab**: no lab took the job. GitHub drops a job after 24 hours in the
  queue. It says nothing about the release;
- **error**: a lab took the job and left no clear answer, for example because
  it was switched off.
