---
name: new-feature
description: Build a feature from an idea, from a fresh branch to an open PR. Invoked as /new-feature <idea>.
argument-hint: <idea>
disable-model-invocation: true
---

Build this feature for Undervolt Review: **$ARGUMENTS**

Follow the steps below, always in this order. Do not skip a step and do not reorder them.
If `$ARGUMENTS` is empty, ask for the idea and stop.

## 1. Fresh branch from main

1. Run `git status --porcelain`. If anything is listed, stop and ask what to do with those changes:
   never stash, discard or commit them on your own.
2. `git switch main && git pull`
3. Pick a short kebab-case name from the idea (2 to 4 words, e.g. `review-search`), then
   `git switch -c feature/<short-name>`. If that branch already exists, ask before reusing it.

## 2. Plan, then wait

Read `CLAUDE.md`, and `DESIGN.md` if the feature touches templates or CSS. Then show a plan:
- which module(s) in `modules/<app>/` the change goes in, and why;
- the services to add or change (name, keyword-only arguments, return type), and any frozen
  dataclass returned across a module boundary;
- model changes and their migration, views, URLs, templates;
- the tests you will write.

**Stop and wait for approval.** Do not write code until the plan is approved; if it is changed,
show the new plan.

## 3. Code it

Follow every rule in `CLAUDE.md`, in particular:
- logic in `services.py`, thin views (call a service, then `render`);
- no module reads another module's models: go through its `services`;
- a one-line English docstring on every function, type hints everywhere;
- no secrets in code: a new variable goes in `.env` and, with a dummy value, in `.env.example`;
- UI text in French, code and comments in English; UI changes follow `DESIGN.md`.

If a model changes, start the database and create the migration:

```bash
docker compose up -d db
DJANGO_SETTINGS_MODULE=config.settings_test uv run manage.py makemigrations
```

## 4. Tests

Add or update pytest tests in `tests/` for every new or changed service and view, including the
error cases (validation, missing object).

## 5. Checks until green

```bash
docker compose up -d db
uv run ruff check . && uv run ruff format .
uv run mypy .
uv run pytest
```

Fix every failure and run all three again until they pass. Never silence a check
(`# noqa`, `# type: ignore`, skipped test) to get it green.

## 6. Review

Run the `reviewer` agent on the diff. Fix each finding, then run step 5 again. If you disagree
with a finding, leave the code as it is and explain why in the PR description.

## 7. Commit, push, PR

1. Commit with a message in English, with no `Co-Authored-By` line and no claude.ai link.
2. `git push -u origin feature/<short-name>`
3. `gh pr create --base main --assignee @me` with an English title and a description that
   summarizes the change, the tests and any reviewer finding left open.
4. Give the PR link.

**Never merge the PR**, and never commit or push to `main`.
