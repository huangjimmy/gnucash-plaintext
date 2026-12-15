#!/bin/bash
# Delete what testing gnucash-plaintext leaves on this machine, and Docker's build cache.
#
# Usage:
#   ./scripts/clean-up.sh                      # the test runs' folders, and Docker's build cache
#   ./scripts/clean-up.sh --keep-docker-cache  # the test runs' folders only
#
# A person runs this, not an agent. It clears Docker's build cache with `docker builder prune`,
# and the `PreToolUse` guard refuses an agent every prune (CLAUDE.md, Common Mistakes 8).
#
# 1. The test runs' folders. `scripts/test-all-versions-parallel.sh`, which the pre-commit hook
#    runs for every commit, copies the project into a `gnucash-test-*` folder in the temporary
#    directory, once for each of the eleven builds, about 420 MB in all. The runner deletes it
#    when it ends, except the logs of a run where a version failed. A run stopped with `kill -9`
#    deletes nothing. On 2026-12-14, 31 such folders held 12 GB, and the disk filled part way through a
#    commit. This deletes every one whose run is not still going: the runner writes its pid into
#    `.runner-pid`, and a folder from a runner older than that, which wrote none, is left alone
#    while any of its files changed in the last two hours.
#
# 2. Docker's build cache, which every image `scripts/build.sh` builds adds to: 58.7 GB on the
#    same machine. Only the cache. No image and no container is touched, so the tests run as
#    before, and the next image build downloads again what the cache held. The cache is Docker's,
#    shared by every project on the machine that builds images, so theirs is cleared as well.

set -u

KEEP_DOCKER_CACHE=
case "${1:-}" in
    '') ;;
    --keep-docker-cache) KEEP_DOCKER_CACHE=1 ;;
    *)
        echo "Usage: $0 [--keep-docker-cache]" >&2
        exit 2
        ;;
esac

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TEMP_ROOT="${TMPDIR:-/tmp}"
TEMP_ROOT="${TEMP_ROOT%/}"

DELETED=0
KEPT=0
for folder in "$TEMP_ROOT"/gnucash-test-*; do
    [ -d "$folder" ] || continue
    if [ -f "$folder/.runner-pid" ]; then
        pid="$(cat "$folder/.runner-pid")"
        if kill -0 "$pid" 2> /dev/null; then
            echo "kept    $folder: its run is still going, pid $pid"
            KEPT=$((KEPT + 1))
            continue
        fi
    elif [ -n "$(find "$folder" -maxdepth 1 -mmin -120 -print -quit 2> /dev/null)" ]; then
        echo "kept    $folder: written to in the last two hours by a runner that records no pid"
        KEPT=$((KEPT + 1))
        continue
    fi
    size="$(du -sh "$folder" 2> /dev/null | cut -f1)"
    if "$SCRIPT_DIR/delete-folder.sh" "$folder"; then
        echo "deleted $folder, $size"
        DELETED=$((DELETED + 1))
    fi
done
echo "Test runs' folders: $DELETED deleted, $KEPT kept."

if [ -n "$KEEP_DOCKER_CACHE" ]; then
    echo "Docker's build cache: kept, as --keep-docker-cache asks."
elif ! command -v docker > /dev/null 2>&1; then
    echo "Docker's build cache: there is no docker command here."
else
    echo "Docker's build cache: $(docker system df --format '{{.Type}} {{.Size}}' | sed -n 's/^Build Cache //p') before clearing it."
    docker builder prune --all --force | tail -1
fi
