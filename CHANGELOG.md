# Changelog

## 1.0.0 — 2026-12-30

First public, portable release.

- Extracted the local single-delivery workflow from a personal Codex skill into a standalone MIT project.
- Removed personal machine names, user paths, and version-pinned Store paths. Added discovery of official WindowsApps executables and `DOT_CODEX_CLI` override.
- Added explicit portability controls for profile, receipts, and CLI path while retaining the cross-profile guard and primary-thread checks.
- Added English and Chinese usage guides, a portable agent skill, and 14 offline standard-library tests.
