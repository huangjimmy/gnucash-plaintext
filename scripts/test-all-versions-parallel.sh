#!/bin/bash
#
# Test against all supported OS/Python versions IN PARALLEL
#
# Strategy: Copy workspace to temp directories, mount each to separate container
# This avoids mount conflicts and enables parallel execution
#
# Usage:
#   ./scripts/test-all-versions-parallel.sh
#

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

cd "$PROJECT_ROOT"

# Supported versions
VERSIONS=("latest" "debian12" "debian11" "debian10" "ubuntu26" "ubuntu24" "ubuntu22" "ubuntu20" "fedora41" "arch" "opensuse")

echo "Testing against all supported versions IN PARALLEL..."
echo "This is ~4x faster than sequential testing"
echo ""

# Create temp directory for workspace copies
TEMP_BASE=$(mktemp -d -t gnucash-test-XXXXXX)
echo "Temp workspace: $TEMP_BASE"
# This run's pid, so `scripts/clean-up.sh` can tell a folder whose run is still going from one an
# earlier run left behind.
echo "$$" > "$TEMP_BASE/.runner-pid"

# With GNC_COVERAGE set, every container writes its coverage data into one
# shared directory, under a name of its own, so eleven of them can write side by
# side and `coverage combine` adds them up afterwards. The union is the only
# figure worth gating on: version-specific paths run on the distributions that
# have those versions and nowhere else.
if [ -n "$GNC_COVERAGE" ]; then
    : "${GNC_COVERAGE_DIR:=$TEMP_BASE/cov}"
    mkdir -p "$GNC_COVERAGE_DIR"
    echo "Coverage data: $GNC_COVERAGE_DIR"
fi
echo ""

# What a run leaves is a copy of the project for each version and each version's log, about
# 420 MB in all. Nothing deleted it, and by 2026-12-14 31 runs had left 12 GB in /tmp and the
# disk filled part way through a commit. So the copies are deleted when the run ends, whether it
# finished or was stopped with `kill`, and the folder with them, except in two cases:
#
# - a version failed: the logs whose paths are printed below are kept for reading;
# - the coverage data was written inside the folder, which happens when GNC_COVERAGE is set and
#   GNC_COVERAGE_DIR is not: it is kept for combining.
#
# A run stopped with `kill -9` runs no trap and deletes nothing, measured with bash waiting on a
# job as this script does: `kill` ran the EXIT trap, and `kill -9` did not.
# `scripts/clean-up.sh` deletes what is kept, and what such a run leaves.
cleanup() {
    for version in "${VERSIONS[@]}"; do
        "$PROJECT_ROOT/scripts/delete-folder.sh" "$TEMP_BASE/$version" || true
    done
    case "${GNC_COVERAGE_DIR:-}" in
        "$TEMP_BASE"/*) KEEP_THE_FOLDER=1 ;;
    esac
    if [ -n "${KEEP_THE_FOLDER:-}" ]; then
        echo ""
        echo "Kept in $TEMP_BASE until ./scripts/clean-up.sh deletes it: the logs, and any coverage data."
    else
        "$PROJECT_ROOT/scripts/delete-folder.sh" "$TEMP_BASE" || true
    fi
}
trap cleanup EXIT

# Copy workspace for each version
echo "Preparing workspaces..."
for version in "${VERSIONS[@]}"; do
    WORKSPACE="$TEMP_BASE/$version"
    echo "  Copying to $WORKSPACE..."

    # Copy entire workspace, excluding large/unnecessary files.
    #
    # Nothing under `.claude` comes along: it is an agent's own state and has
    # no business in a test container. `.claude/settings.json` is tracked, and
    # is what wires the `PreToolUse` guards, but those run on the machine an
    # agent is working on rather than inside a container, and nothing in the
    # suite reads them.
    rsync -a --exclude='.claude' \
             --exclude='.git' \
             --exclude='__pycache__' \
             --exclude='*.pyc' \
             --exclude='.pytest_cache' \
             --exclude='.ruff_cache' \
             --exclude='htmlcov' \
             --exclude='.coverage' \
             --exclude='*.egg-info' \
             --exclude='test_outputs' \
             "$PROJECT_ROOT/" "$WORKSPACE/"
done
echo ""

# Build images if needed (sequential - Docker build has internal locking)
#
# By tag, which `build.sh` takes. A local table turning the tag into a base
# image lived here too, with no arm for an unknown one — so a typo in VERSIONS
# above produced an empty argument, `build.sh` read that as no argument at
# all, and the sweep quietly rebuilt debian:13 over `gnucash-dev:latest`
# before failing later on the tag that does not exist.
echo "Building Docker images..."
for version in "${VERSIONS[@]}"; do
    if ! docker image inspect gnucash-dev:$version > /dev/null 2>&1; then
        echo "  Building gnucash-dev:$version..."
        "$PROJECT_ROOT/scripts/build.sh" "$version"
    fi
done
echo ""

# Function to run tests for one version
run_test() {
    local version=$1
    local workspace="$TEMP_BASE/$version"
    local log_file="$TEMP_BASE/$version.log"

    echo "[$version] Starting tests..." > "$log_file"

    # Through `scripts/test.sh`, which is the one place that decides how the
    # suite is run — the user, the mount, HOME, the coverage file. Spelled out
    # here it was a third copy of that recipe beside `test-in-docker.sh` and
    # CI's own, agreeing only while someone kept them in step: CI's copy had no `--user` and so ran as
    # root, where a test that takes write permission off a directory cannot
    # fail, and the gate reported green on every version while CI reported red
    # on every version.
    #
    # `HOST_PROJECT_PATH` is what `test.sh` mounts, which is how the per-version
    # copy of the workspace this function makes reaches the container.
    if HOST_PROJECT_PATH="$workspace" GNC_COVERAGE="$GNC_COVERAGE" \
        GNC_COVERAGE_DIR="$GNC_COVERAGE_DIR" \
        "$PROJECT_ROOT/scripts/test.sh" "$version" \
        >> "$log_file" 2>&1; then
        echo "[$version] ✓ PASSED" >> "$log_file"
        return 0
    else
        echo "[$version] ✗ FAILED" >> "$log_file"
        return 1
    fi
}

# Export function for parallel execution
export -f run_test
export TEMP_BASE GNC_COVERAGE GNC_COVERAGE_DIR PROJECT_ROOT

# Run tests in parallel using background jobs
echo "Running tests in parallel..."
FAILED_VERSIONS=()
PASSED_VERSIONS=()
PIDS=()
# How many containers may run at once. Unset means all eleven, which is what
# this script has always done and what a machine with the memory for it wants.
#
# Eleven suites at once is eleven Python processes each holding a GnuCash book,
# and on a machine without room for that the kernel kills one of them: the run
# then reports a test failure, in whichever container the kernel picked rather
# than in whichever one is at fault. Measured here — fedora41 alone passed all
# 3477 tests while the same suite under the ten-way run of the day was killed
# part way through.
#
# So it is a number rather than a flag, and the default is unchanged.
MAX_PARALLEL="${GNC_MAX_PARALLEL:-0}"
# Read before it is compared. `set -e` is on and `[ x -gt 0 ]` exits 2 on
# anything that is not a number, which would end the sweep before a single
# container started, with the shell's own message and nothing about this
# variable in it.
case "$MAX_PARALLEL" in
    ''|*[!0-9]*)
        echo "GNC_MAX_PARALLEL must be a whole number, not '$MAX_PARALLEL'." >&2
        echo "Leave it unset to run every version at once." >&2
        exit 1
        ;;
esac
if [ "$MAX_PARALLEL" -gt 0 ]; then
    echo "  (at most $MAX_PARALLEL at a time)"
fi
for version in "${VERSIONS[@]}"; do
    if [ "$MAX_PARALLEL" -gt 0 ]; then
        # `jobs -rp` lists only what is still running, so a finished container
        # drops out of the count. Nothing is reaped here — the per-version
        # `wait` below still collects every exit code.
        while [ "$(jobs -rp | wc -l)" -ge "$MAX_PARALLEL" ]; do
            sleep 2
        done
    fi
    echo "  Starting $version..."
    run_test "$version" &
    PIDS+=($!)
done
echo ""
echo "All test jobs started. Waiting for completion..."
echo ""

# Wait for all background jobs and collect exit codes
for i in "${!VERSIONS[@]}"; do
    version="${VERSIONS[$i]}"
    pid="${PIDS[$i]}"

    if wait "$pid"; then
        PASSED_VERSIONS+=("$version")
        echo "✓ $version completed successfully"
    else
        FAILED_VERSIONS+=("$version")
        echo "✗ $version failed"
    fi
done

echo ""
echo "========================================="
echo "Summary"
echo "========================================="
echo "Passed (${#PASSED_VERSIONS[@]}): ${PASSED_VERSIONS[*]}"
echo "Failed (${#FAILED_VERSIONS[@]}): ${FAILED_VERSIONS[*]}"
echo ""

# Show logs for failed versions
if [ ${#FAILED_VERSIONS[@]} -gt 0 ]; then
    echo "Failed version logs (last 50 lines):"
    echo "========================================="
    for version in "${FAILED_VERSIONS[@]}"; do
        LOG_PATH="$TEMP_BASE/$version.log"
        echo ""
        echo "--- $version ---"
        echo "Full log: $LOG_PATH"
        echo ""
        tail -50 "$LOG_PATH"
        echo ""
    done
    echo "========================================="
    echo "❌ Some tests failed"
    echo ""
    echo "To view full logs:"
    for version in "${FAILED_VERSIONS[@]}"; do
        echo "  cat $TEMP_BASE/$version.log"
    done
    KEEP_THE_FOLDER=1
    exit 1
else
    echo "✅ All versions passed!"
    exit 0
fi
