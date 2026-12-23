---
name: project-scaffold
description: Required first step for every new repository - generate it from the latest DevOps Copier template release with new-project. Also assesses and selectively adopts template components in an existing repository.
---

# Project scaffold

Every new repository starts from `gh:merlrwx/devops-template`, generated with `new-project` at the latest release tag. Use the `generic` project type when no Python type fits; it still provides Mise, `mise run check`, the suppression guard and agent guidance. Build by hand only when the user asks for that or Copier cannot run, and say which.

For the feature matrix and dependency rules, consult [selection rules](references/selection-rules.md).

## Choose features from evidence

Before choosing options, inspect the request and any available repository files. Identify the application type, language/runtime, development workflow, CI provider, packaging and deployment targets. Select the smallest valid feature combination that satisfies those requirements.

- Use the generated Mise tasks. Python templates provide pytest and Ruff; `generic` does not impose language-specific tooling. Select optional coverage gates and pre-commit/Commitizen hooks when required.
- Select `python-api` for a Python API, `python-api-with-ui` for a Python API with a separate UI, or `generic` when no Python application is required.
- Include containers when the application needs a container image or a reproducible container-based development path.
- Include Compose only for local multi-service development.
- Include GitHub Actions only when the project uses GitHub, and Forgejo Actions only when it uses Forgejo; set `forgejo_runner_label` to an existing runner. Both are available to every project type.
- Include a DevContainer only when an isolated editor environment is useful.
- Include Kubernetes only for a Kubernetes deployment; it requires container packaging. Include Flux only when that Kubernetes deployment is GitOps-managed; it also requires an explicit source repository URL and an existing Flux controller/reconciliation root. The generated bundle does not bootstrap or apply resources.
- Use `separate_packages` only when API and UI need independent packages; the default retains the compatible single package layout.
- Include SQLite persistence only when the application needs this storage model; review durable volumes and production storage requirements.
- Select security scanning for dependency, Python code, secret-history and container checks when required; it depends on GitHub Actions.
- Select Release Please when automatic version/release PRs are required. Select GHCR publishing only with containers, GitHub Actions and an explicit registry owner.
- Select GitOps promotion only with publishing and Flux, and an explicit matching external GitOps repository. Explain the required release/promotion tokens and review the generated bundle before external writes.
- Include k3d only for requested local Kubernetes development/testing. Generation does not create a cluster; teardown requires an explicit `--yes`.
- Do not infer a need for Kubernetes, Flux, cloud services, or infrastructure provisioning from their presence in the template.

If an option depends on another option, satisfy that dependency or leave the dependent feature out. Do not select unsupported combinations just to avoid asking a necessary product question.

## Create a new repository

1. Inspect the destination and project request. Preserve any existing files; never overwrite a non-empty destination without reviewing it.
2. Choose the project type and features from the rules above. Resolve required names, ports, namespaces, image names, and CI settings from explicit requirements or the source repository. Avoid inventing production values or credentials.
3. Write the selected answers to a temporary YAML file outside the destination. Do not edit `.copier-answers.yml` in the generated project.
4. Generate from the latest release. `new-project` resolves the newest `v*` tag, refuses a non-empty destination and passes the remaining options to `copier copy`; use `--vcs-ref TAG` only to reproduce an older release:

   ```sh
   new-project ./my-project \
     --data-file /tmp/project-scaffold-answers.yml \
     --defaults
   ```

5. Review the generated file list and configuration. Initialize Git, then run `mise install --locked`, `mise run setup` where defined, and `mise run check`. Extend `check` when you add a language or tool so it stays the single gate. Fix project-specific gaps and report any external credentials or manual configuration required.
6. Explain the chosen and omitted components, any manual changes, and the checks run.

## Assess an existing repository

For existing applications, first inspect the current architecture, conventions, working development setup, tests, CI, deployment, and any `.copier-answers.yml`. Skip Copier if the project is already suitably configured or the template would add little value.

When Copier can help, generate into a temporary directory using the template's update or copy workflow. Compare the result with the repository, then selectively apply reviewed changes. Keep the work on a clean Git branch, preserve working application configuration, and resolve conflicts deliberately. Never overwrite the repository wholesale, run infrastructure provisioning, configure production secrets, or deploy as part of scaffolding. Do not edit `.copier-answers.yml` manually.

## Report

Summarize which features were selected and why, what was left out, the files changed, the checks run, and any unresolved configuration. Explain meaningful deviations from the template's standard structure.
