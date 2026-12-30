<!--
Every ready PR needs exactly one release label (the "Release label" check fails otherwise):
- release:minor  a new feature, setting, command, or API route or field a user can see; a breaking change in 0.x
- release:patch  a bug fix, a speed-up, or an internal change that ships
- release:major  a breaking change from 1.0
- release:skip   only docs, tests, CI, or desktop/

A PR that does several takes the highest. A PR that changes desktop/ and also something that ships
with the gateway (app/, plugins/, the image) is judged by that second part. See
docs/operations/README.md, "Releasing".
-->
