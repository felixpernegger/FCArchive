# FC archive ledger

Append-only verification records, one JSON file per record under `records/<YYYY-MM>/`.

This branch is written only by the main-branch workflow of the archive (`scripts/fcarchive ledger-record`).
Records are never modified or deleted; a status change (`stale`, `needs-repair`, `superseded`) is a new
record whose `supersedes` names the previous one. Every push is checked with `fcarchive ledger-check`,
and the branch is protected against force-pushes and deletion. Schema: `docs/DESIGN.md` on `main`.
