# Pull Request Guidance

## Before opening a PR

1. Ensure your branch is up to date with `main`.
2. Run the test suite locally and confirm all tests pass:
   ```bash
   uv run pytest
   ```
3. Run linting and formatting checks:
   ```bash
   uv run ruff check .
   uv run ruff format --check .
   ```
4. Confirm pre-commit hooks pass:
   ```bash
   pre-commit run --all-files
   ```

## Branch naming (internal contributors)

Internal contributors should follow Gitflow conventions:

- `feature/<short-description>` for new functionality
- `bugfix/<short-description>` for bug fixes
- `hotfix/<short-description>` for urgent production fixes
- `release/<version>` for release preparation

External contributors can use any descriptive branch name.

## Commit messages

Use [Conventional Commits](https://www.conventionalcommits.org/):

- `feat:` new feature
- `fix:` bug fix
- `docs:` documentation only
- `test:` adding or updating tests
- `chore:` maintenance, dependencies, CI
- `refactor:` code restructuring without behaviour change

## PR checklist

- [ ] Title is concise and describes the change
- [ ] Description explains *why* the change is needed
- [ ] Tests are added or updated for any behaviour change
- [ ] No secrets, credentials, or `.env` files are included
- [ ] Breaking changes are documented in the description
- [ ] Linked to a relevant issue (if applicable)

## Review process

- All PRs require at least one approving review before merge.
- CI checks (tests, linting, security scanning) must pass.
- Squash-merge into `main` is preferred for a clean history.

## Releasing

Releases are managed via GitHub Actions:

- **Release candidates**: automatically created when commits are pushed to `main`.
- **Stable releases**: triggered by pushing a version tag (`v1.0.0`) or manually running the release workflow.
