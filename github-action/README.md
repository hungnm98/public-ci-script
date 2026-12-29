# GitHub Actions

Shared composite actions that keep test reports and dependency caches in MinIO.

| Action | Use |
|---|---|
| `minio-artifacts` | in every test job or shard: publish one page with failure screenshots, every JUnit test with its state, time and error (searchable), HTML reports inline, all files linked |
| `minio-artifacts-index` | in one job after all tests: publish one page for the run with totals per suite, failed and retried tests, links to every shard |
| `minio-cache` | restore and save a directory, such as gems, `node_modules` or the Go module cache |

- [Supported test reports](#supported-test-reports)
- [Setup](#setup)
- [Publish test reports](#publish-test-reports)
- [Cache dependencies](#cache-dependencies)
- [Reference](#reference)
- [Troubleshooting](#troubleshooting)

This folder is independent of the CircleCI scripts in the rest of the repository.

> **The artifacts bucket is publicly readable.** Anyone who can reach the endpoint can open the files. Do not
> publish from a repository whose screenshots or logs may hold customer data, keys or tokens.

## Supported test reports

Support depends on the file format, not on the language. Totals and failed tests come from **JUnit XML** only, so
any tool that writes it works:

| Language | Tool | Totals | Failure message | File or group shown |
|---|---|---|---|---|
| Ruby | RSpec with `rspec_junit_formatter` | yes | yes | file |
| Ruby | Cucumber with `--format junit` | yes | yes | no |
| Node.js | Jest with `jest-junit` | yes | yes | only with its `addFileAttribute` option |
| Node.js | Mocha with `mocha-junit-reporter` | yes | yes | no |
| Node.js | cucumber-js, JSON converted by `cucumber-js-formater/json-to-junit.js` | yes | yes | file |
| Go | `gotestsum --junitfile`, `go-junit-report` | yes | yes | no |

| Other files | Shard page | Run page |
|---|---|---|
| `*.html` (Cucumber, RSpec, `go tool cover -html`) | shown inline | not read |
| JUnit `*.xml` | every test, by package or file, failures first | totals and failed tests |
| Images below `capybara/`, and Detox folders marked with `✗` | shown first, as failures | listed as retried when the shard has no failed test |
| Other images, logs, text, any other file | linked under *All files* | not read |
| `cucumber.json`, `go test -json`, coverage data | linked under *All files* | not read; convert test results to JUnit |

Cypress and Playwright screenshots are published and linked, but not recognized as failures.

A Go test that failed and then passed under `gotestsum --rerun-fails` counts as one test and is listed as
retried, not failed; one that never passed counts as one failure. This applies to Go only: in other languages two
tests may share a name, and merging them could hide a real failure.

## Setup

Once, by an admin:

1. In this repository: Settings → Actions → General → Access → *Accessible from repositories in the
   organization*. Callers then need no PAT, SSH key or checkout of this repository. A public repository
   cannot use these actions while this one is private.
2. In the organization, or in each repository, define the values below and give the calling repositories access.

| Name | Kind | Value |
|---|---|---|
| `MINIO_ENDPOINT_URL` | variable | MinIO URL with its scheme |
| `MINIO_ARTIFACTS_BUCKET` | variable | bucket for browsable artifacts; empty skips publishing |
| `MINIO_BUCKET` | variable | bucket for caches; only `minio-cache` reads it. Never use the public artifacts bucket |
| `MINIO_ACCESS_KEY_ID` | secret | key that can list, read and write the buckets above |
| `MINIO_SECRET_ACCESS_KEY` | secret | its secret |

The job image needs `bash`, `awk` and the `aws` CLI. Reports also need `python3` (standard library only), and
`minio-cache` needs `tar` and `gzip`.

## Publish test reports

An action cannot read secrets by itself, so the workflow passes the values through `env`:

```yaml
name: CI
on: push

permissions:
  contents: read

env:
  MINIO_ENDPOINT_URL: ${{ vars.MINIO_ENDPOINT_URL }}
  MINIO_ARTIFACTS_BUCKET: ${{ vars.MINIO_ARTIFACTS_BUCKET }}
  MINIO_BUCKET: ${{ vars.MINIO_BUCKET }}
  MINIO_ACCESS_KEY_ID: ${{ secrets.MINIO_ACCESS_KEY_ID }}
  MINIO_SECRET_ACCESS_KEY: ${{ secrets.MINIO_SECRET_ACCESS_KEY }}

jobs:
  rspec:
    runs-on: linux-medium
    strategy:
      fail-fast: false
      matrix:
        shard: [0, 1]
    steps:
      - uses: actions/checkout@v5

      # ... run the shard's tests, writing JUnit XML, HTML and logs to test_results/ ...

      - name: Publish test artifacts
        if: always()
        continue-on-error: true
        uses: remitano/public-ci-script/github-action/minio-artifacts@<ref>
        with:
          path: test_results
          name: rspec/${{ matrix.shard }}
          title: RSpec shard ${{ matrix.shard }}
          failed: ${{ job.status != 'success' }}

      # Hands the JUnit XML to the report job.
      - uses: actions/upload-artifact@v6
        if: always()
        with:
          name: rspec-${{ matrix.shard }}
          path: test_results
          retention-days: 3

  report:
    needs: rspec
    if: ${{ !cancelled() }}
    runs-on: linux-medium
    steps:
      - uses: actions/download-artifact@v7
        continue-on-error: true
        with:
          pattern: rspec-*
          path: reports

      - name: Publish artifact index
        continue-on-error: true
        uses: remitano/public-ci-script/github-action/minio-artifacts-index@<ref>
        with:
          reports: reports
```

Replace `<ref>` with a commit SHA of `master`, or with a release tag once one exists. A SHA cannot be moved,
so prefer it in repositories that handle wallets, keys or KYC.

### Names must match

The index joins JUnit totals to pages by name: GitHub artifact `rspec-3` belongs to the page `rspec/3`. An
artifact without a trailing number belongs to shard 0, so `rspec-flaky` needs the page name `rspec-flaky/0`.

### Write JUnit XML

```sh
# RSpec
bundle exec rspec --format progress --format RspecJunitFormatter --out test_results/rspec.xml
# Cucumber (Ruby)
bundle exec cucumber --format junit --out test_results --format html --out test_results/cucumber.html
# Jest
JEST_JUNIT_OUTPUT_DIR=test_results npx jest --reporters=default --reporters=jest-junit
# Go
gotestsum --junitfile test_results/junit.xml ./...
```

## Cache dependencies

Restore before installing and save after it. The same `env` block as above is needed.

```yaml
- name: Restore gems
  id: gems
  uses: remitano/public-ci-script/github-action/minio-cache@<ref>
  with:
    operation: restore
    path: vendor/bundle
    key: my-repo/ruby-3.3-bookworm/gems/${{ hashFiles('Gemfile.lock') }}

- run: bundle install
  env:
    BUNDLE_PATH: vendor/bundle

- name: Save gems
  if: steps.gems.outputs.cache-hit != 'true'
  uses: remitano/public-ci-script/github-action/minio-cache@<ref>
  with:
    operation: save
    path: vendor/bundle
    key: my-repo/ruby-3.3-bookworm/gems/${{ hashFiles('Gemfile.lock') }}
```

| Language | `path` | Put in the key |
|---|---|---|
| Ruby | `vendor/bundle` | OS, Ruby version, hash of `Gemfile.lock` |
| Node.js | `node_modules`, or the npm or Yarn cache folder | OS, Node.js version, hash of the lockfile |
| Go | the folder from `go env GOMODCACHE` | hash of `go.sum` |

How it behaves:

- **Keys are matched exactly.** There is no fallback like `restore-keys` of `actions/cache`.
- **Caches are immutable.** Saving an existing key does nothing, so the key must change with the content.
  `overwrite: "true"` replaces the object; use it only for small data such as test timings.
- **Start the key with the repository name.** Repositories sharing a bucket also share its keys, so equal keys
  would mix their caches.
- **`scope` is only a folder**: `lts` for lockfile-based dependencies, `sts` for data of one commit. This action
  never deletes anything; expiry needs a bucket lifecycle rule.
- **An unreachable MinIO is a miss**, with a warning. Missing settings, a missing `path` on save, or a damaged
  archive do fail the step.
- **Anyone holding the key can write any cache in the bucket**, and a cache is code that later jobs run. Give
  repositories that handle wallets, keys or KYC their own bucket and key.

The object layout, `cache_folders/<key>/<md5 of key>.tgz`, is the one used by `aws_s3_load_cache` and
`aws_s3_save_cache`. Here the scope is part of the key: `scope: lts` with `key: a/b` reads what CircleCI saved as
`lts/a/b`. Unlike this action, `aws_s3_save_cache` replaces an object older than 72 hours.

## Reference

`minio-artifacts`

| Input | Required | Description |
|---|---|---|
| `path` | yes | local directory to publish |
| `name` | yes | `<suite>/<shard>`; letters, digits and `. _ / -` only |
| `title` | no | page heading; defaults to `name` |
| `failed` | no | `"true"` adds a notice and a link to the run summary |

`minio-artifacts-index`

| Input | Required | Description |
|---|---|---|
| `reports` | no | directory of downloaded artifacts, one folder each; empty lists the pages without totals |

Both have the output `url`, which is empty when nothing was published.

`minio-cache`

| Input | Required | Description |
|---|---|---|
| `operation` | yes | `restore`, `save` or `restore-save` |
| `path` | yes | directory to restore into or to archive |
| `key` | yes | cache key, matched exactly |
| `scope` | no | `lts` (default) or `sts` |
| `archive-name` | no | archive filename without `.tgz`; defaults to the md5 of the key |
| `bucket` | no | defaults to `MINIO_BUCKET` |
| `namespace` | no | folder put before the scope |
| `overwrite` | no | `"true"` replaces an existing object |

Outputs: `cache-hit` (`true` when an archive was restored) and `cache-key` (the full key).

Report pages are stored under `<repository>/<run id>-<run attempt>/<name>/`, so repositories can share a bucket. Expiry
is set by the bucket's lifecycle rule, not by these actions.

## Troubleshooting

A report problem only logs a warning; it never fails the job.

| Symptom | Cause |
|---|---|
| `Unable to resolve action` or `repository not found` | Access is not enabled (Setup, step 1), or the ref or path is wrong |
| `MinIO artifacts are not configured` | a variable or secret is missing, not shared with the repository, or not passed through `env` |
| `aws CLI is missing` / `python3 is missing` | install it in the job image |
| `MinIO is not configured` | the same, for `minio-cache`; this one fails the step |
| The cache never hits | the restore and save keys or scopes differ, or the save step did not run |
| A failed test shows only "Failed" | the report holds no text for it, as for the parent of a failed Go subtest |
| Shards appear twice, once gray without JUnit | the artifact name and the page name do not match |

## Development

```sh
python3 -m unittest discover -s github-action/tests -v
```

The tests run the actions against a fake `aws` command, so they need no MinIO. The CircleCI job only runs
`tests/`, so run these by hand before merging.
