Desktop spike kit
=================

Compares terminal stacks for the desktop app against your own devbox gateway. Takes about 15 minutes, plus
5 minutes of checks by hand at the end.

1. Unpack it, open a terminal in the unpacked folder.
2. macOS only, because nothing here is signed:   xattr -dr com.apple.quarantine .
3. Run:   ./kit
4. Enter the gateway's address and an access token. The token is hidden, is kept in memory and goes only to
   that gateway.
5. Leave the test windows uncovered, plugged in to power, and don't type until the kit asks you to.

It starts up to 8 scratch sessions named kit-... on the gateway at a time and kills them again, also after Ctrl+C.
It doesn't touch your other sessions. If it can't kill one, it says so.

results.json holds only numbers, versions, your answers, and the operating system, processor and graphics card.
It has no address, token or session name. Please read it before you share it.

A gateway behind Cloudflare Access can't be reached with a token alone; use its LAN address.
