---
name: deploy
description: Use when the owner says deploy, release or ship. Always merges to main first, then deploys in Coolify.
---

# Deploy

The order never changes: **commit → push → pull request → green CI → merge to `main` → Coolify**.
The Coolify apps build from `main` and hold the owner's temporary production data, so deploy only when the owner says so.

## 1. Test (before committing)

- Always: the tests for what changed, plus typecheck and lint (backend tests one run at a time: they share the test database).
- The full local suites (backend `pytest`, frontend `npm run check`) only when the owner asks, or when it is unclear what a change
  touches. CI runs everything (backend, migration job, restricted role, frontend, both Playwright suites) on clean machines before
  the merge, and the merge waits for it to be green, so a full local run first only repeats it (owner decision 2026-12-22; the two
  Playwright suites stay with CI since 2026-12-17; run one spec locally only when the change targets it).
- A release with a migration still needs the verified backup in step 3.

A failure stops the release.

## 2. Merge to main

1. Update `CHANGELOG.md` and `TODO.md`.
2. `git status --short`, then stage files **by name** (never `git add -A`: the repo is public). Commit on a branch, not `main`.
3. Push, open a pull request to `main`, wait for CI to pass (about 12 minutes), merge. CI runs even for a minor change.

## 3. Deploy in Coolify

API calls, keys and resource order: [deploy/coolify/README.md](../../../deploy/coolify/README.md). Never print or `source` the keys.

1. If the release has a migration: a verified backup first. No backup, no deploy.
2. `migrate` → `backend` → `worker` → `frontend`, each only after the previous one finished. Deploy all four.
3. Check that each deployment reports `finished` on the merge commit.

## 4. Report

What was tested and what was skipped, the merge commit, the four deployment results, and what the owner should look at.
