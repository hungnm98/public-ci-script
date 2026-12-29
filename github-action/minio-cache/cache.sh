#!/usr/bin/env bash
set -euo pipefail

case "${INPUT_OPERATION}" in
  restore|save|restore-save) ;;
  *) echo "Unsupported cache operation: ${INPUT_OPERATION}" >&2; exit 2 ;;
esac

case "${INPUT_SCOPE}" in
  lts|sts) ;;
  *) echo "Unsupported cache scope: ${INPUT_SCOPE}" >&2; exit 2 ;;
esac

endpoint="${MINIO_ENDPOINT_URL:-}"
bucket="${INPUT_BUCKET:-${MINIO_BUCKET:-}}"

if [[ -z "${endpoint}" || -z "${bucket}" || -z "${MINIO_ACCESS_KEY_ID:-}" || -z "${MINIO_SECRET_ACCESS_KEY:-}" ]]; then
  echo "MinIO is not configured: set secrets MINIO_ENDPOINT_URL, MINIO_ACCESS_KEY_ID and MINIO_SECRET_ACCESS_KEY" >&2
  exit 2
fi

command -v aws >/dev/null || { echo "aws CLI is required" >&2; exit 2; }
command -v tar >/dev/null || { echo "tar is required" >&2; exit 2; }

echo "::add-mask::${MINIO_ACCESS_KEY_ID}"
echo "::add-mask::${MINIO_SECRET_ACCESS_KEY}"
export AWS_ACCESS_KEY_ID="${MINIO_ACCESS_KEY_ID}"
export AWS_SECRET_ACCESS_KEY="${MINIO_SECRET_ACCESS_KEY}"

if [[ -n "${INPUT_NAMESPACE#/}" ]]; then
  qualified_key="${INPUT_NAMESPACE#/}/${INPUT_SCOPE}/${INPUT_KEY#/}"
else
  qualified_key="${INPUT_SCOPE}/${INPUT_KEY#/}"
fi
qualified_key="${qualified_key%/}"

if [[ -n "${INPUT_ARCHIVE_NAME}" ]]; then
  archive_name="${INPUT_ARCHIVE_NAME}.tgz"
else
  if command -v md5sum >/dev/null; then
    archive_name="$(printf '%s' "${qualified_key}" | md5sum | awk '{print $1}').tgz"
  else
    archive_name="$(printf '%s' "${qualified_key}" | md5 -q).tgz"
  fi
fi

object_key="cache_folders/${qualified_key}/${archive_name}"
# Fail fast when MinIO is unreachable: the CLI default of 60s per connect attempt made a dead
# endpoint cost ~11 minutes per call. Throttling (503 SlowDown) is still retried with backoff.
aws_args=(--endpoint-url "${endpoint}" --cli-connect-timeout 10)
export AWS_RETRY_MODE="${AWS_RETRY_MODE:-standard}"
export AWS_MAX_ATTEMPTS="${AWS_MAX_ATTEMPTS:-5}"
# MinIO rejects the optional upload checksums sent by newer AWS CLI versions.
export AWS_REQUEST_CHECKSUM_CALCULATION="${AWS_REQUEST_CHECKSUM_CALCULATION:-WHEN_REQUIRED}"

retry() {
  local attempts=$1 i status delay
  shift
  for i in $(seq 1 "${attempts}"); do
    "$@" && return 0
    status=$?
    if [[ "${i}" -eq "${attempts}" ]]; then
      echo "Giving up after ${attempts} attempts: $*" >&2
      return "${status}"
    fi
    delay=$(( 10 * 2 ** (i - 1) + RANDOM % 10 ))
    echo "Attempt ${i}/${attempts} failed (exit ${status}): $*. Retrying in ${delay}s..." >&2
    sleep "${delay}"
  done
}
tmp_root="${RUNNER_TEMP:-/tmp}/minio-cache-${GITHUB_RUN_ID:-local}-${GITHUB_RUN_ATTEMPT:-0}-${RANDOM}"
archive_path="${tmp_root}/${archive_name}"
mkdir -p "${tmp_root}"
trap 'rm -rf "${tmp_root}"' EXIT

cache_hit=false
store_available=true

warn() {
  echo "::warning title=MinIO cache::$*"
}

# Prints present, absent or error; a cache is an optimisation, so MinIO errors never fail the job.
object_state() {
  local output
  if output=$(aws "${aws_args[@]}" s3api head-object --bucket "${bucket}" --key "${object_key}" 2>&1 >/dev/null); then
    echo present
  elif grep -qE "\(404\)|Not Found" <<< "${output}"; then
    echo absent
  else
    echo "${output}" >&2
    echo error
  fi
}

restore_cache() {
  case "$(object_state)" in
    absent) echo "MinIO cache miss: ${qualified_key}"; return ;;
    error) store_available=false; warn "cannot reach s3://${bucket} at the MinIO endpoint; treating ${qualified_key} as a miss"; return ;;
  esac

  echo "Restoring MinIO cache: ${qualified_key}"
  if ! retry 3 aws "${aws_args[@]}" s3 cp "s3://${bucket}/${object_key}" "${archive_path}" --only-show-errors; then
    warn "download of ${qualified_key} failed; treating it as a miss"
    return
  fi
  mkdir -p "${INPUT_PATH}"
  tar -xzf "${archive_path}" -C "${INPUT_PATH}"
  cache_hit=true
}

save_cache() {
  if [[ ! -d "${INPUT_PATH}" ]]; then
    echo "Cache source directory does not exist: ${INPUT_PATH}" >&2
    exit 1
  fi

  if [[ "${store_available}" != "true" ]]; then
    warn "skipping save of ${qualified_key}: MinIO was unreachable"
    return
  fi

  if [[ "${INPUT_OVERWRITE}" != "true" ]]; then
    case "$(object_state)" in
      present) echo "MinIO cache already exists, leaving it immutable: ${qualified_key}"; return ;;
      error) warn "cannot reach s3://${bucket}; skipping save of ${qualified_key}"; return ;;
    esac
  fi

  echo "Saving MinIO cache: ${qualified_key}"
  tar -czf "${archive_path}" -C "${INPUT_PATH}" .
  if ! aws "${aws_args[@]}" s3 cp "${archive_path}" "s3://${bucket}/${object_key}" --only-show-errors; then
    warn "upload of ${qualified_key} failed; the next run will rebuild it"
  fi
}

case "${INPUT_OPERATION}" in
  restore) restore_cache ;;
  save) save_cache ;;
  restore-save) restore_cache; save_cache ;;
esac

if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  echo "cache-hit=${cache_hit}" >> "${GITHUB_OUTPUT}"
  echo "cache-key=${qualified_key}" >> "${GITHUB_OUTPUT}"
fi
