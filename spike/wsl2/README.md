# Spike: partsmith in a locked-down WSL2 distro (#38)

**Status:** spike, not for merge. Everything here and `src/stdio_main.py` is
throwaway.

## The question

Can someone with Claude Desktop on Windows, and no Docker, run partsmith with
real isolation: the CAD code inside a Linux VM that cannot see their files?

## What the spike builds

The `Spike WSL2` workflow runs on every push to a `spike/**` branch. It builds
the image from the branch, checks the stdio server in a container with a real
part (`smoke.py`), and uploads one artifact, `partsmith-wsl2-spike`:

| File | What it is |
|---|---|
| `partsmith-wsl2-rootfs.tar` | The image's file system, with `/etc/wsl.conf` and the launcher added. Imported with `wsl --import`. |
| `install.ps1` | Imports the distro, runs the lock-down checks, times each step, prints the Claude Desktop entry. |
| `README.md` | This file. |

The distro runs as the unprivileged `app` user, does not mount Windows
drives, and cannot start Windows programs (`wsl.conf`). Claude Desktop starts
the server with `wsl.exe -d <name> --exec /usr/local/bin/partsmith-stdio`.
Windows reads exports at `\\wsl.localhost\<name>\workspace`; nothing is
mounted the other way.

## Running it

Use a Windows machine that is as close to a stranger's as you have: ideally
one where WSL has never been installed.

1. Download the `partsmith-wsl2-spike` artifact from the workflow run and unzip it.
2. In PowerShell, in that folder:
   `powershell -ExecutionPolicy Bypass -File install.ps1 -Tar .\partsmith-wsl2-rootfs.tar`
3. Add the printed entry to Claude Desktop's configuration and restart it.
4. In Claude Desktop, ask for a part: "Using partsmith, make a 40 x 20 x 5 mm
   plate with two 4 mm holes, check it is printable, render it and export an STL."
5. Open `\\wsl.localhost\partsmith-spike\workspace` in Explorer and find the STL.

Remove it afterwards with `wsl --unregister partsmith-spike`.

## What to record

Paste the `RESULTS` block the script prints, then answer:

1. **Was WSL already there?** If not: what did enabling it take (administrator
   prompt, reboot, BIOS virtualization setting, minutes)?
2. **How many steps and how long**, from download to the first rendered part?
3. **Did every lock-down check pass?**
4. **Did Claude Desktop list the 21 tools** and complete step 4 without a
   protocol error? Any stray output corrupting the stream?
5. **First-call delay.** How long did the first tool call take (the CAD stack
   loads then)? Did the client time out?
6. **Could you get the STL out** without instructions beyond step 5?
7. **Idle cost.** With Claude Desktop open and partsmith idle, how much memory
   does `vmmem` hold?
8. **Anything a stranger would not get past.**

## What a pass looks like

All five checks pass, step 4 completes, and the answers to 1 and 2 describe an
install you would be willing to hand to someone you have never met. Anything
else is a finding, and a "no" on question 1 for a typical machine is the one
most likely to end this approach.

## Known limits, by design of WSL2

- Outbound network cannot be cut for one distro; the script records that it is
  reachable. With no user files mounted there is little to send, but this is
  weaker than the gateway deployment, where the container has no route out.
- All WSL2 distros on a machine share one VM and kernel.
- Models are lost when the server process exits, as in the container.
