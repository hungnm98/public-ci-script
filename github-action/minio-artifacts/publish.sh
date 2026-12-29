#!/usr/bin/env bash
# Publishing is best effort: a MinIO problem must never fail the test job.
set -uo pipefail

warn() { echo "::warning title=MinIO artifacts::$*"; exit 0; }

endpoint="${MINIO_ENDPOINT_URL:-}"
# A shared, publicly readable bucket kept apart from the cache bucket.
bucket="${MINIO_ARTIFACTS_BUCKET:-}"
[[ -n "${endpoint}" && -n "${bucket}" && -n "${MINIO_ACCESS_KEY_ID:-}" && -n "${MINIO_SECRET_ACCESS_KEY:-}" ]] ||
  warn "MinIO artifacts are not configured (set vars.MINIO_ARTIFACTS_BUCKET); skipping ${INPUT_NAME}"
command -v aws >/dev/null || warn "aws CLI is missing; skipping ${INPUT_NAME}"
command -v python3 >/dev/null || warn "python3 is missing; skipping ${INPUT_NAME}"
[[ -d "${INPUT_PATH}" ]] || warn "${INPUT_PATH} does not exist; nothing to publish for ${INPUT_NAME}"
[[ "${INPUT_NAME}" =~ ^[A-Za-z0-9._/-]+$ && "${INPUT_NAME}" != *..* ]] || warn "Invalid name: ${INPUT_NAME}"

echo "::add-mask::${MINIO_ACCESS_KEY_ID}"
echo "::add-mask::${MINIO_SECRET_ACCESS_KEY}"
export AWS_ACCESS_KEY_ID="${MINIO_ACCESS_KEY_ID}"
export AWS_SECRET_ACCESS_KEY="${MINIO_SECRET_ACCESS_KEY}"
export AWS_RETRY_MODE=standard AWS_MAX_ATTEMPTS=5
export AWS_REQUEST_CHECKSUM_CALCULATION=WHEN_REQUIRED

# One folder per project, so many repositories can share the bucket with their own keys.
prefix="${GITHUB_REPOSITORY#*/}/${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}/${INPUT_NAME%/}"
target="s3://${bucket}/${prefix}/"
aws_args=(--endpoint-url "${endpoint}" --cli-connect-timeout 10 --only-show-errors)
# Text files whose extension the CLI does not map get text/plain, so the browser shows them instead of downloading.
text_globs=(--include '*.log' --include '*.jsonl' --include '*.txt' --include '*.rerun' --include '@rerun.txt')

PYTHONUTF8=1 python3 "${GITHUB_ACTION_PATH}/index.py" "${INPUT_PATH}" "${INPUT_TITLE:-${INPUT_NAME}}" ||
  warn "Could not build index.html for ${INPUT_NAME}"

aws "${aws_args[@]}" s3 cp "${INPUT_PATH}" "${target}" --recursive \
  --exclude '*.log' --exclude '*.jsonl' --exclude '*.txt' --exclude '*.rerun' ||
  warn "Upload of ${INPUT_NAME} failed"
aws "${aws_args[@]}" s3 cp "${INPUT_PATH}" "${target}" --recursive \
  --exclude '*' "${text_globs[@]}" --content-type 'text/plain; charset=utf-8' ||
  warn "Upload of text files for ${INPUT_NAME} failed"

url="${endpoint%/}/${bucket}/${prefix}/index.html"
echo "url=${url}" >> "${GITHUB_OUTPUT}"
echo "Published ${INPUT_NAME}: ${url}"

if [[ "${INPUT_FAILED:-false}" == "true" ]]; then
  # Annotations sit at the top of the run page; the job summary holds the clickable link.
  echo "::notice title=${INPUT_TITLE:-${INPUT_NAME}} failed::Screenshots and logs: ${url}"
  printf '### :x: %s failed\n[Screenshots, logs and reports](%s)\n' "${INPUT_TITLE:-${INPUT_NAME}}" "${url}" >> "${GITHUB_STEP_SUMMARY}"
fi
