# Running Eric inside Windows Sandbox (OS-level isolation)

Windows Sandbox is a disposable Windows VM built into Windows 11 Pro. Everything inside is erased when the window closes.
It gives Eric a boundary that Windows itself enforces, which the Python guard alone cannot.

## What the VM is allowed to do
| | |
|---|---|
| Network | **None** (no TCP, no DNS) |
| Devices | No GPU, audio, camera, printers, clipboard sharing |
| Folders it can see | Three mounts: project (read-only), Python (read-only), results (read-write). Cycle mode adds the inbox (read-only). Nothing else from this laptop or any share. |
| What leaves | Only `.json`, `.txt`, `.log` files from `runs`, `alerts/outbox`, `logs` (counts only). Databases, work copies and inbox files stay in the VM and are erased. |

**Status:** enabled by IT and verified on the demo laptop on 2026-11-06 (verify mode and cycle mode both PASS). Only one Windows
Sandbox window can run at a time: close it between runs.

## One-time setup (needs an administrator; nobody else can do this for you)
1. Open **PowerShell as Administrator** and run:
```
Enable-WindowsOptionalFeature -Online -FeatureName "Containers-DisposableClientVM" -All
```
2. Restart the computer.
3. Check: `python tools/sandbox_vm.py check-host` should print `PASS`.

Requirements: Windows 11 Pro, virtualization turned on in firmware (this laptop reports a hypervisor present), a normal
python.org Python (not the Microsoft Store one). Project files are copied to `%LOCALAPPDATA%\ERIC_VM` because Windows Sandbox cannot mount a network share such as `S:`.

## Prove the isolation (verify mode)
```
python tools/sandbox_vm.py prepare --mode verify
python tools/sandbox_vm.py launch --mode verify
```
Wait for the window to say **Eric sandbox run finished**, then on the laptop:
```
python tools/sandbox_vm.py check-results --mode verify
```
Expected: every line `PASS` (no TCP, no DNS, project/Python mounts read-only, host folders invisible, no other drives,
host profile absent, no data files in user profiles, unit tests pass inside the VM, scripted demo passes inside the VM) and `RESULT: PASS`.

## Run Eric on data inside the VM (cycle mode)
```
python tools/sandbox_vm.py prepare --mode cycle --inbox PATH_TO_FOLDER_OF_APPROVED_FILES
python tools/sandbox_vm.py launch --mode cycle
python tools/sandbox_vm.py check-results --mode cycle
python tools/sandbox_vm.py collect
```
`collect` copies the counts-only results into `sandbox/` so the Claude Code agent can read them there. The agent never touches the
inbox or the databases. Only files named `PATIENT_MEASURE_<name>.txt` that are on the approved list are loaded; anything else is
reported as skipped with a safe display name. Add `--with-demo-approvals` to include this machine's temporary demo approvals.

## What this does and does not change
- The Python guard still runs inside the VM too, so there are two independent layers.
- The live Claude Code agent runs on the laptop, not in the VM (the VM has no network, so it cannot reach Claude). Its protection is the
  hook (strict mode) plus the fact that, in cycle mode, the data never exists on the laptop side of the boundary.
- Results are only as trustworthy as the approved list. Review changes to `approved_sources.json` like code.

## If something looks wrong
- `launch` says not installed: do the one-time setup.
- A line says `FAIL  no network`: the VM is not isolated. Do not use it; send the output to the engineer.
- Window closed before `finished`: run `prepare` and `launch` again; the VM starts clean every time.
