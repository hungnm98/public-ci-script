#!/usr/bin/env bash
# Publishing is best effort: a MinIO problem must never fail the report job.
set -uo pipefail

warn() { echo "::warning title=MinIO artifacts index::$*"; exit 0; }

endpoint="${MINIO_ENDPOINT_URL:-}"
bucket="${MINIO_ARTIFACTS_BUCKET:-}"
[[ -n "${endpoint}" && -n "${bucket}" && -n "${MINIO_ACCESS_KEY_ID:-}" && -n "${MINIO_SECRET_ACCESS_KEY:-}" ]] ||
  warn "MinIO artifacts are not configured (set vars.MINIO_ARTIFACTS_BUCKET); skipping the index"
command -v aws >/dev/null || warn "aws CLI is missing; skipping the index"
command -v python3 >/dev/null || warn "python3 is missing; skipping the index"

echo "::add-mask::${MINIO_ACCESS_KEY_ID}"
echo "::add-mask::${MINIO_SECRET_ACCESS_KEY}"
export AWS_ACCESS_KEY_ID="${MINIO_ACCESS_KEY_ID}"
export AWS_SECRET_ACCESS_KEY="${MINIO_SECRET_ACCESS_KEY}"
export AWS_RETRY_MODE=standard AWS_MAX_ATTEMPTS=5
export AWS_REQUEST_CHECKSUM_CALCULATION=WHEN_REQUIRED

# The same run folder as minio-artifacts/publish.sh.
prefix="${GITHUB_REPOSITORY#*/}/${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"
aws_args=(--endpoint-url "${endpoint}" --cli-connect-timeout 10)
keys="${RUNNER_TEMP}/artifact-keys.txt"
page="${RUNNER_TEMP}/artifact-index.html"

# "date time size key" lines become keys relative to the run folder.
aws "${aws_args[@]}" s3 ls "s3://${bucket}/${prefix}/" --recursive |
  awk -v p="${prefix}/" '{ sub(/^[^ ]+ +[^ ]+ +[^ ]+ +/, ""); print substr($0, length(p) + 1) }' > "${keys}" ||
  warn "Nothing is published below ${prefix}, or it could not be listed"

args=("${page}")
[[ -z "${INPUT_REPORTS:-}" ]] || args+=("${INPUT_REPORTS}")
PYTHONUTF8=1 python3 "${GITHUB_ACTION_PATH}/run_index.py" "${args[@]}" < "${keys}" ||
  warn "Could not build the index"
aws "${aws_args[@]}" s3 cp "${page}" "s3://${bucket}/${prefix}/index.html" \
  --only-show-errors --content-type 'text/html; charset=utf-8' ||
  warn "Upload of the index failed"

url="${endpoint%/}/${bucket}/${prefix}/index.html"
echo "url=${url}" >> "${GITHUB_OUTPUT}"
printf '### CI artifacts\nScreenshots, logs and HTML reports of every shard: [%s](%s)\n' "${url}" "${url}" >> "${GITHUB_STEP_SUMMARY}"
echo "::notice title=CI artifacts::Screenshots, logs and HTML reports of every shard: ${url}"
