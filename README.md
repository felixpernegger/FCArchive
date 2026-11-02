# FC Archive

Verified proofs of statements from
[Formal Conjectures](https://github.com/google-deepmind/formal-conjectures).

Each proof is checked with comparator against FC's own statement at a pinned FC commit. A proof is
accepted only if it proves exactly that statement (same elaborated type, same definitions), uses only
`propext`, `Quot.sound` and `Classical.choice`, and passes the kernel. Results are recorded in an
append-only ledger.

**Status:** Phase 1 skeleton. Nothing is verified yet.

## Contributing a proof (once tooling lands)
You only touch three kinds of file:
- `entries/<fc path>.toml`: which FC theorems you prove, authors, provenance (including AI assistance).
- `FCArchive/Solutions/<fc path>.lean`: FC's local definitions copied verbatim, plus your proofs.
- `FCArchive/Lemmas/**.lean`: optional helper lemmas.

All other files are maintained by tooling or maintainers, and CI rejects changes to them in PRs.

## Pins
Lean `v4.33.1`; FC `7bdc4a42f24c0316f81c73b26121794b2bed96a3`. See `CLAUDE.md` and `docs/DESIGN.md`.
