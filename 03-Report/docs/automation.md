# Optional automation and evaluation

The issue workflow generates a candidate for manual review. Publishing is a separate local action. The workflow has no write permission and never calls the publishing code.

## Trigger a candidate from a GitHub issue

1. Put the project and its trusted `target_repo/` directory on the repository’s default branch. Keep the Actions workflow in `.github/workflows/prcrew.yml`.
2. In **Settings → Secrets and variables → Actions**, add two repository secrets. Set `PRCREW_BASE_URL` to the HTTPS API base of your compatible model service and `PRCREW_API_KEY` to its access key. Keep both out of source control. Set the optional repository variable `PRCREW_MODEL` if the service uses a different model ID.
3. Set a spending cap at the provider. To also enforce an estimated per-run budget, set `PRCREW_PRICE_PER_MILLION` to a conservative maximum token price and `PRCREW_LIMIT_USD` to the allowed amount. These are repository **variables**. A positive USD cap requires a positive price. Every new run receives a fresh per-run budget.
4. Set the repository **variable** `PRCREW_AUTO` to `true`. Create the label `prcrew:solve` and have someone with write, maintain, or admin access apply it to an open issue. Removing and reapplying the label starts another run.
5. In **Actions → PR Crew issue review**, inspect the job and download the candidate artifact within three days. A completed run can produce `change.patch` and `result.json`. A failed run might provide only partial evidence. Review both the diff and actual test results before applying anything.

The event title and body are read from GitHub’s JSON event file as untrusted text. They never appear in a shell command. The checked-out code comes from the default branch and both model secrets are set only on the solver step. The hosted model receives issue text and selected project excerpts. Enable this path only for data approved for that provider. Anyone able to download an artifact can read the patch. Set `PRCREW_AUTO` to `false` to disable new automatic runs.

## A draft pull request on a personal fork

Use a trusted checkout of a personal GitHub fork, Git and an authenticated GitHub CLI. Enable issues on the fork to read them with `prcrew solve --github-issue 'OWNER/REPO#17'`. For a real project, target the root of the project where the paths in the patch are relative. A patch for `src/example.py` applies to a fork with `src/example.py` at the same path.

The locally reviewed fix should be one clean, non-merge commit directly above the fork’s current base. The fresh snapshot created during solving has its own Git history. Stage the reviewed patch on a copy of the trusted fork checkout before previewing it. The following example only prepares local files and shows the plan. Supply a new staging output path each time.

```sh
prcrew stage --base ../trusted-fork --patch ../candidate/change.patch --out ../review-copy
prcrew publish --repo ../review-copy --number 17 --fork your-account/your-fork --base main
```

Inspect `git -C ../review-copy show HEAD`, including every added line. A path filter cannot recognize every possible secret. The preview does no network I/O. Passing `--confirm` to `prcrew publish` authorizes external writes. The implementation first checks the authenticated GitHub account, writable personal fork, and remote base revision. It recreates the file delta through the GitHub API, creates a new branch, and opens a draft pull request whose base is **in that same fork**. The remote commit has its own SHA. There is no upstream push, force-push, merge, or branch deletion. If publication fails midway, inspect the fork’s branches and open drafts before retrying.

The uploader accepts ordinary UTF-8 text changes up to 50 files, 512 KiB per file and 1 MB of changed file contents. It rejects dot paths, symbolic links, binary changes, and common private-key filenames.

## Interpret comparisons

Use a single issue, two configurations and the same starting snapshot per trial. The runner alternates A/B and B/A to reduce ordering effects. `prcrew.experiments.compare` records each trial’s highest consecutive milestone.

| Level | Evidence required |
| --- | --- |
| 0 | No confirmed target |
| 1 | Target file located |
| 2 | Syntactically valid patch applied |
| 3 | Public regression suite passed |
| 4 | External oracle passed after the public suite |

When expected file paths are supplied, `location_check=labeled` records the stricter check against those paths. With `candidate_only`, level 1 means the scout proposed a file and the system lacks independent localization labels. A public pass can occur even when the new reproducer fails or a reviewer rejects the change. Read the `reproduced` and `accepted` fields alongside the milestones.

For `n` runs and `c` successes, Pass@k is `1 − C(n−c,k) / C(n,k)` for `1 ≤ k ≤ n`. The two metrics use different success criteria. `public_pass_at_k` counts level 3 or higher. `oracle_pass_at_k` counts only level 4 and is `null` when required grades are missing. For instance, two public successes in five trials give public Pass@2 of 0.7. This example is illustrative.

An optional grader runs after inference has finished for **both** configurations. The isolated Docker adapter uses the locally built `prcrew-sandbox:1.0` image, read-only sibling mounts in `/eval` and no network. Only an exit code is consumed. Configure a trusted evaluator with exit code 0 for passing tests, 1 for failing tests and other codes for errors. Keep the evaluation directory outside the candidate. Never provide the evaluation directory to a model or a retrieval index.

## Optional offline query expansion

The [SmolLM2-135M-Instruct quantized ONNX model](https://huggingface.co/HuggingFaceTB/SmolLM2-135M-Instruct/blob/a91318be21aeaf0879874faa161dcb40c68847e9/onnx/model_quantized.onnx) produces up to ten search terms on CPU. The loader verifies the pinned hashes for the tokenizer and model. Download once to a directory **outside** the target project.

```sh
python -m pip install '.[semantic]'
python -m prcrew.local ../smollm2
PRCREW_TEST_SMOLLM=../smollm2 python -m pytest tests/test_experiments_local.py -q
```

Pass `--local-dir ../smollm2` to `prcrew solve` or `prcrew compare` to extract keywords from the issue title. This runs only the search expansion locally. The other agents still use the solver’s configured model endpoint. The generated terms are lexical hints only. They have no tool permissions.
