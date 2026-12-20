# Git hooks

Enable once per clone: `git config core.hooksPath .githooks`

`pre-commit` checks only what you staged: file/secret guards, Python syntax, a migration check when models change,
and the test files related to the changed apps (at most 15, CI runs the rest).
Emergency skip: `SKIP_HOOKS=1 git commit ...`
