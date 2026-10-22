# Proposed sandbox fixture setup — awaiting owner review

Read-only inspection on 22 October 2026 verified that `slug.py` and `tests/test_slug.py` are absent from `Dileesha001/personal-dev-agent-sandbox` at `main`, commit `bf39e28b04a8e6c866629135f13601e98bad8dd6`. The remote tree was complete. The existing repository contains `app.py`, documentation and its sandbox workflow. The [first-job specification](../first-agent-job.md) requires fixture preparation as a separate reviewed setup change.

The exact [two-file patch](t17-slug-fixture.patch) adds the intentionally defective `make_slug` implementation and its one passing basic test. This provides the starting point for the later regression-and-fix acceptance run. Patch SHA-256: `e098e2d0cccbc6538fa7b22cd33b8b9b5665c75333ec307434a0c2783a279822`.

Proposed publication:

| Field | Exact proposal |
| --- | --- |
| Repository ID | `1418471514` |
| Installation ID | `173658251` |
| Base | `main` at `bf39e28b04a8e6c866629135f13601e98bad8dd6` |
| Unused branch to create | `agent/slug-fixture-setup` — must be verified absent before dispatch |
| Files | Add `slug.py` and `tests/test_slug.py` with the linked patch; mode `100644` |
| Commit summary | `Add deterministic slug-fix fixture` |
| PR title | `Add deterministic slug-fix fixture` |
| PR state | Draft |
| PR base/head | `main` / `agent/slug-fixture-setup` |

Proposed PR body:

> Add a deterministic Python fixture for the agent's first acceptance job. `make_slug` intentionally retains the whitespace defect, and the initial test verifies the existing simple-word behavior. A separate reviewed job will add regression coverage and fix the defect.
>
> Validation: `python -m unittest discover -s tests -v` passed one test in the isolated, network-disabled Python 3.14.7 worker (exit 0). Container cleanup was confirmed. This check covers the new fixture files; it does not claim execution of the sandbox's existing application workflow.

The [real worker receipt](../evidence/t17-fixture-check.json) records the file hashes, image ID, output, Python version and confirmed cleanup. No repository content was written, branch created or PR opened.

Before any live setup write, finish a separately approved durable setup plan, bind its exact resulting tree/commit and complete PR text, recheck the current base and absence of both paths/branch, and confirm the existing App's permission profile. The proposed permission change is **Contents write and Pull requests write**, preserving Metadata read and Issues read, the existing single selected private sandbox, and no events. Permission changes need owner authorization independently of an exact publication approval. If the base or patch changes, refresh this review.

This proposal authorizes nothing by itself. It requests only fixture setup and a draft PR; the later bug-fix publication needs its own exact review. It does not request a merge, branch deletion, settings change, paid plan or public repository conversion.
