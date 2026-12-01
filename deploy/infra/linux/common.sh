#!/usr/bin/env bash
set -Eeuo pipefail

EIF_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"

depo_load_env() {
  local env_file="${1:-$EIF_ROOT/.env.local}"
  [[ -f "$env_file" ]] || { echo "Missing DEPO environment file: $env_file" >&2; return 1; }
  local line key value quote rest line_number=0
  declare -A seen_keys=()
  while IFS= read -r line || [[ -n "$line" ]]; do
    line_number=$((line_number + 1))
    line="${line%$'\r'}"
    [[ -z "${line//[[:space:]]/}" || "$line" =~ ^[[:space:]]*# ]] && continue
    [[ "$line" == *=* ]] || { echo "Invalid environment entry in $env_file at line $line_number. Value hidden." >&2; return 1; }
    key="${line%%=*}"
    value="${line#*=}"
    key="${key#"${key%%[![:space:]]*}"}"
    key="${key%"${key##*[![:space:]]}"}"
    [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || { echo "Invalid environment key at line $line_number. Value hidden." >&2; return 1; }
    [[ -z "${seen_keys[$key]:-}" ]] || { echo "Duplicate environment key in $env_file: $key" >&2; return 1; }
    seen_keys[$key]=1
    value="${value#"${value%%[![:space:]]*}"}"
    value="${value%"${value##*[![:space:]]}"}"
    if [[ "${value:0:1}" == '"' || "${value:0:1}" == "'" ]]; then
      quote="${value:0:1}"
      rest="${value:1}"
      [[ "$rest" == *"$quote"* ]] || { echo "Unclosed environment quote at line $line_number. Value hidden." >&2; return 1; }
      value="${rest%"$quote"*}"
      rest="${rest##*"$quote"}"
      [[ "$rest" =~ ^[[:space:]]*(#.*)?$ ]] || { echo "Invalid quoted environment entry at line $line_number. Value hidden." >&2; return 1; }
    else
      value="$(printf '%s' "$value" | sed 's/[[:space:]][[:space:]]*#.*$//;s/[[:space:]]*$//')"
    fi
    export "$key=$value"
  done < "$env_file"
  # Settings were renamed from DEPO_* to EIF_*; accept old names until the file is migrated.
  local legacy
  for legacy in $(compgen -e | grep '^DEPO_' || true); do
    [[ -n "${!legacy}" && -z "$(printenv "EIF_${legacy#DEPO_}" || true)" ]] && export "EIF_${legacy#DEPO_}=${!legacy}"
  done
  [[ -n "${NEO4J_USER:-}" ]] || export NEO4J_USER="${NEO4J_USERNAME:-}"
  [[ -n "${NEO4J_PASS:-}" ]] || export NEO4J_PASS="${NEO4J_PASSWORD:-}"
}

depo_require_command() {
  command -v "$1" >/dev/null 2>&1 || { echo "Required command is unavailable: $1" >&2; return 1; }
}

depo_assert_spark_runtime() {
  local spark_home="${EIF_SPARK_HOME:-}" java_home="${EIF_JAVA_HOME:-}"
  [[ -n "$spark_home" && "$spark_home" = /* ]] || { echo 'EIF_SPARK_HOME must be an absolute Linux path.' >&2; return 1; }
  [[ -n "$java_home" && "$java_home" = /* ]] || { echo 'EIF_JAVA_HOME must be an absolute Linux path.' >&2; return 1; }
  [[ -x "$spark_home/bin/spark-submit" ]] || { echo "Missing executable: $spark_home/bin/spark-submit" >&2; return 1; }
  [[ -f "$spark_home/python/lib/pyspark.zip" ]] || { echo "Missing file: $spark_home/python/lib/pyspark.zip" >&2; return 1; }
  compgen -G "$spark_home/python/lib/py4j-*-src.zip" >/dev/null || { echo 'Spark Py4J archive is missing.' >&2; return 1; }
  [[ -f "$spark_home/RELEASE" ]] || { echo "Missing file: $spark_home/RELEASE" >&2; return 1; }
  grep -Eq 'Spark 4\.1\.2([^0-9]|$)' "$spark_home/RELEASE" || { echo 'DEPO requires the approved Spark 4.1.2 runtime.' >&2; return 1; }
  [[ -x "$java_home/bin/java" ]] || { echo "Missing executable: $java_home/bin/java" >&2; return 1; }
  local java_major
  java_major="$("$java_home/bin/java" -version 2>&1 | sed -n '1s/.*version "\([0-9]*\).*/\1/p')"
  [[ "$java_major" == '21' ]] || { echo "DEPO requires JDK 21; configured Java is ${java_major:-unknown}." >&2; return 1; }
  [[ -n "${EIF_SPARK_OUTPUT_ROOT:-}" && "$EIF_SPARK_OUTPUT_ROOT" = /* ]] || { echo 'EIF_SPARK_OUTPUT_ROOT must be an absolute Linux path.' >&2; return 1; }
  mkdir -p "$EIF_SPARK_OUTPUT_ROOT"
  [[ -w "$EIF_SPARK_OUTPUT_ROOT" ]] || { echo "Spark output directory is not writable: $EIF_SPARK_OUTPUT_ROOT" >&2; return 1; }
}
