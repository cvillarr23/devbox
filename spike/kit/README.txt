Desktop spike kit
=================

Compares terminal stacks for the desktop app against your own devbox gateway. Takes about 25 minutes, plus
5 minutes of checks by hand at the end.

1. Unpack it, open a terminal in the unpacked folder.
2. macOS, because Apple hasn't checked any of this:   xattr -dr com.apple.quarantine .
   Arch:            sudo pacman -S --needed webkit2gtk-4.1 libxkbcommon-x11 ttf-dejavu
   Mint, Ubuntu:    sudo apt install libwebkit2gtk-4.1-0 libxkbcommon-x11-0 fonts-dejavu-core
3. Run:             ./kit
   Without the checks by hand:   ./kit --no-checks
4. Enter the gateway's address and an access token. The token is hidden, is kept in memory and goes only to
   that gateway.
5. Leave the test windows uncovered, plugged in to power, and don't type until the kit asks you to.

It starts up to 21 scratch sessions named kit-... on the gateway at a time and kills them again, also after Ctrl+C.
They run shells only, no agents, and need about 1 GB of memory there while the background test runs.
It doesn't touch your other sessions. If it can't kill one, it says so.

On a Mac it also stores one keychain item called dev.devbox.kit.update, reads it back and removes it, to see
whether an updated app still may read it.

Optional, on a Mac with Xcode: sign in to Xcode with a free Apple account (Settings, Accounts), choose Manage
Certificates and add an Apple Development certificate. The kit then tests that one too. macOS asks once whether
codesign may use its key.

results.json holds only numbers, versions, your answers, and the operating system, processor and graphics card.
It has no address, token or session name. Please read it before you share it.

A gateway behind Cloudflare Access can't be reached with a token alone; use another address of it that takes the token.
