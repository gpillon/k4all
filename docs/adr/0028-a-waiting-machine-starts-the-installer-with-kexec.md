# A waiting machine starts the k4all installer with kexec, and the kickstart goes with it

A physical machine that shall join this cluster starts from a boot media of Cloister, an ISO
or the network. The media is the same for every machine and holds no access to a cluster. Its
live system, Fedora CoreOS, shows the machine in the list of hosts and waits for an approval.
What makes the machine a node of k4all is another system: the installer, with its rules for
the disks and the network. After the approval something has to lead from the one into the
other, with nobody at the machine.

So:

- **The live system starts the installer itself, with `kexec`.** It fetches the installer's
  kernel and initrd from the boot server, over HTTPS with Cloister's CA pinned, and starts
  them in its own place. The firmware, its boot order and the media have no part in it. So
  the way is one and the same for UEFI, UEFI with Secure Boot and BIOS, from the ISO and from
  the network.
- **The kickstart travels inside the initrd.** It is made for one approved machine and holds
  the data for the join. The live system fetches it like the other files, adds it to the
  initrd, and the installer reads it as a file. Neither the join data nor an address where
  they can be had is on a kernel's command line, in a DHCP answer or in the plain HTTP of a
  network start.
- **Cloister's CA goes into the initrd with it**, so the installer checks the boot server
  from its first download on. No check of a certificate is turned off.
- **A release with an OS image publishes the files of its installer** for each architecture,
  with their SHA-256: `vmlinuz`, `initrd.img`, `install.img`, `product.img` and
  `k4all_updates.img`, 1.2 GB together. The boot server keeps those of the OS image that the
  cluster runs. A cluster patch has no OS image, so it has no such files either.
- **The checksums come with the approval.** Secure Boot covers the kernel and nothing else.
  The live system checks kernel and initrd before it starts them. The installer fetches
  `install.img` itself, so for that file the boot server checks the sum when it takes it
  from the release, and HTTPS covers the rest of the way.
- **The installer reports, and silence has a limit.** It runs with `text --non-interactive`,
  says that it started, and says why it stopped. A kickstart that Anaconda refuses is only
  on the screen, so an approved machine that says nothing for some minutes counts as stopped.

## Considered options

- A restart into the installer. Rejected: something would have to be there for the firmware
  to start. The media cannot be it, because it is the same for all machines and an ISO is
  read-only. A small system on the disk would write to it before the installer has looked at
  the disks. From the network the DHCP server would have to answer differently for this one
  machine, and it belongs to the owner of the network. Each firmware would be a case of its
  own.
- The live system writes the image itself, with `bootc install`. Rejected: the rules for the
  disks, the network and the first settings of a node are in the installer. They would be
  there twice, and a node would depend on which way it came.
- The address of the kickstart on the kernel's command line. Rejected: every program on the
  machine can read that line, and whoever has the address has the data for the join.

## Consequences

- The machine needs 4 GiB of memory for the installer.
- Under Secure Boot the running kernel takes only a kernel with a signature that it trusts.
  Fedora signs both. A k4all kernel that somebody else signs would end this way there.
- `kexec` leaves the hardware as the live system had it: the firmware does not set it up
  again. A driver that cannot take that fails here, and would not after a restart. A machine
  like that is installed from the ISO of k4all.
- The installer leaves a copy of the kickstart on the node. The first boot has to remove it,
  and the data for the join must be short-lived.
- When the installer stops halfway, the old content of the disk is gone and the machine
  stays on. Somebody starts it from the media again, and it waits for a new approval.
- A network start needs nothing of k4all in the DHCP server: that one leads to Cloister's
  live system, and from there on both ways are the same. Under Secure Boot the loader that it
  names must have a signature that the firmware trusts.
