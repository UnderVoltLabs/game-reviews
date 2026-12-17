---
name: new-feature
description: Build a feature from an idea, from a fresh branch to an open PR. Invoked as /new-feature <idea>.
argument-hint: <idea>
disable-model-invocation: true
---

Build this feature for Undervolt Review: **$ARGUMENTS**

Follow the steps below, always in this order. Do not reorder them, and do not skip a step
(only step 5 says when it does not apply).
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
- whether the design step (5) runs, and what it will dress;
- the tests the `tester` agent must cover.

**Stop and wait for approval.** Do not write code until the plan is approved; if it is changed,
show the new plan.

## 3. Code it

Follow every rule in `CLAUDE.md`, in particular:
- logic in `services.py`, thin views (call a service, then `render`);
- no module reads another module's models: go through its `services`;
- a one-line English docstring on every function, type hints everywhere;
- no secrets in code: a new variable goes in `.env` and, with a dummy value, in `.env.example`;
- UI text in French, code and comments in English.

Templates: write raw templates that work (they extend `base.html`, use the right context
variables, `{% url %}`, forms and `hx-*` attributes, and hold the final French text), with no
styling work. Never change `templates/base.html`, `frontend/` or `static/`: those belong to the
`design` agent.

If a model changes, start the database and create the migration:

```bash
docker compose up -d db
DJANGO_SETTINGS_MODULE=config.settings_test uv run manage.py makemigrations
```

## 4. How to run the agents

Each agent starts without this conversation. Give it what it needs: the feature in one or two
sentences, the module(s) and the files changed. Read its whole report before going on.

## 5. Design (only if templates or CSS changed)

Run `git status --porcelain --untracked-files=all`. If nothing is listed under `templates/`,
`frontend/` or `static/`, and the feature needs no change to `templates/base.html`, skip this
step and say so.

Otherwise run the `design` agent with the templates to dress, what each page shows, and any
change needed in `templates/base.html`, `frontend/` or `static/`. If it hands something back
(a context variable, a URL, a view change), make that change, then run `design` again.

## 6. Tester

Run the `tester` agent with the changed module(s). It writes the missing tests in `tests/`,
covering what the plan listed, and runs ruff, mypy and pytest.

When it reports a failure in the code (not in its tests), fix the code and run `tester` again,
until every check passes. Never silence a check (`# noqa`, `# type: ignore`, skipped test) to get
it green.

## 7. Security (must be PASS)

Run the `security` agent on the branch. Its first line is the verdict.

- `VERDICT: BLOCK`: fix every blocking finding, run `tester` again, then `security` again. Repeat
  until the verdict is `PASS`. Never go to the next step on `BLOCK`.
- `VERDICT: PASS`: fix the medium and low findings that are worth it; list the others in the PR
  description. If pip-audit could not run, say so in the PR description.

## 8. Review

Run the `reviewer` agent on the diff and fix each finding. If a fix changes code or templates,
run `tester` again, then `security` again (it must still answer `PASS`). If you disagree with a
finding, leave the code as it is and explain why in the PR description.

## 9. Commit, push, PR

Only when the last `tester` run passed and the last `security` verdict is `PASS`:

1. Commit with a message in English, with no `Co-Authored-By` line and no claude.ai link.
2. `git push -u origin feature/<short-name>`
3. `gh pr create --base main --assignee @me` with an English title and a description that
   summarizes the change, the tests the tester added, the security verdict, and any finding left
   open (security or reviewer).
4. Give the PR link.

**Never merge the PR**, and never commit or push to `main`.
