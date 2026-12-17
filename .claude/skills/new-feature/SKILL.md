---
name: new-feature
description: Build a feature from an idea, from a fresh branch to an open PR. Invoked as /new-feature <idea>.
argument-hint: <idea>
disable-model-invocation: true
---

Build this feature for Undervolt Review: **$ARGUMENTS**

Follow the steps below, always in this order. Do not reorder them, and do not skip a step
(only step 4 says when it does not apply).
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
- whether the design step (4) runs, and what it will dress;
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
`design` agent. No hook stops you there: this rule is yours to keep.

If a model changes, start the database and create the migration:

```bash
docker compose up -d db
DJANGO_SETTINGS_MODULE=config.settings_test uv run manage.py makemigrations
```

## Running the agents

Steps 4 to 7 run the `design`, `tester`, `security` and `reviewer` agents.

- Run each one as a sub-agent (the Agent tool), not as an agent-team teammate: the steps run one
  after the other, so a team adds nothing, and `design` gets its `frontend-design` skill
  preloaded only as a sub-agent. (The guard hooks cover both since `agent_identity.py`.)
- Each agent starts without this conversation. Give it the feature in one or two sentences, the
  module(s) and the files changed; give `tester` the plan's list of tests as well.
- Read its whole report before going on.

**After any fix**, whatever its source (tester, security or reviewer finding):
- a change to `templates/base.html`, `frontend/`, `static/`, or to the styling of a template
  `design` already dressed, goes to `design` (run it again with the finding);
- a missing or wrong test goes to `tester`;
- then run `tester` again, then `security` again, before going on. A `tester` run or a
  `security` verdict counts only if no file changed after it.

## 4. Design (only if templates or CSS changed)

Run `git status --porcelain --untracked-files=all`. If nothing is listed under `templates/`,
`frontend/` or `static/`, and the feature needs no change to `templates/base.html`, skip this
step and say so.

Otherwise run the `design` agent with the templates to dress, what each page shows, and any
change needed in `templates/base.html`, `frontend/` or `static/`. If it hands something back
(a context variable, a URL, a view change), make that change, then run `design` again.

## 5. Tester

Run the `tester` agent once per changed module (a template counts for the module that renders
it), or once with `all` when the change spans several modules. It writes the missing tests in
`tests/`, covering what the plan listed, and runs ruff, mypy and pytest.

When it reports a failure in the code (not in its tests), fix the code and run `tester` again,
until every check passes. Never silence a check (`# noqa`, `# type: ignore`, skipped test) to get
it green.

## 6. Security (must be PASS)

Run the `security` agent on the branch. Its first line is the verdict.

- `VERDICT: BLOCK`: fix every blocking finding (see **After any fix**), until the verdict is
  `PASS`. Never go to the next step on `BLOCK`.
- `VERDICT: PASS`: fix the medium and low findings that are worth it (see **After any fix**);
  list the others in the PR description. If pip-audit could not run, say so in the PR
  description.

## 7. Review

Run the `reviewer` agent on the diff and fix each finding (see **After any fix**). If you disagree
with a finding, leave the code as it is and explain why in the PR description. The reviewer runs
before the commit, so it cannot check the commit message: step 8 gives the rule.

## 8. Commit, push, PR

Only when the last `tester` run passed and the last `security` verdict is `PASS`, both with no
file changed since:

1. Commit with a message in English, with no `Co-Authored-By` line and no claude.ai link.
2. `git push -u origin feature/<short-name>`
3. `gh pr create --base main --assignee @me` with an English title and a description that
   summarizes the change, the tests the tester added, the security verdict, and any finding left
   open (security or reviewer).
4. Give the PR link.

**Never merge the PR**, and never commit or push to `main`.
