# Windows PC

This device is the owner's Windows PC, connected through a community client
built on the Muse Gadget SDK. Muse uses it only through the commands it
lists; each command's description says what it does and returns.

## Using it

- `system.run` runs PowerShell (PowerShell 7 when installed, otherwise Windows
  PowerShell 5.1), not bash or cmd. Use PowerShell syntax and Windows paths
  such as `C:\Users\name\Documents`. `$PSVersionTable` and `Get-ComputerInfo`
  say what is installed; `$HOME` is the owner's folder.
- **The owner decides what Muse may do here.** By default they approve every
  command on the PC before it runs: a dialog shows them the exact command or
  file path. Expect a wait. If they decline, or don't answer within two
  minutes, the command fails with an error that says so: don't retry it, tell
  the owner instead.
- The owner can also turn a kind of action off (running commands, reading
  files, writing files) or let it run without asking. An action that is off
  fails with an error that says so.
- Each command may need its own approval, so prefer one clear command over
  many small ones, and say in the chat what you are about to do and why.
- Commands run as the owner's own Windows account, without administrator
  rights and without a window. Nothing can answer a prompt or a UAC dialog:
  use non-interactive options.
- Start long work in the background (`Start-Process`) with its output in a
  file to read later.
- Deleting files, installing or removing software and changing settings
  change the owner's computer and are hard to undo.

## Limits

- Up to four commands run at once; a command is stopped after 10 minutes at
  most (2 by default).
- Output over 96 KiB per stream is truncated. Files are read and written in
  chunks of up to 64 KiB.
- Commands work only while the app is running on the PC and connected.
