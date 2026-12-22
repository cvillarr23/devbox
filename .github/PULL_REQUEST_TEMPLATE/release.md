## Release vX.Y.Z

Release gate (see "Release gate" in `docs/operations/README.md`). Complete every step before rolling the release out to a deployment that has live sessions.

- [ ] Deployed the release candidate to a staging instance
- [ ] Started 2+ sessions there, at least one Claude
- [ ] Restarted the pod: `kubectl -n devbox rollout restart deploy/devbox`
- [ ] Confirmed each session came back connected, with its conversation resumed
