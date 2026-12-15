#!/bin/bash
# Delete a folder the tests wrote, with any file a container left in it owned by root.
#
# Usage:
#   ./scripts/delete-folder.sh <folder>
#
# A file a container wrote as root cannot be deleted by the user who ran the tests. So whatever
# `rm` leaves is deleted from inside a container of one of the project's own images, which runs as
# root, and the folder itself after it.
#
# `scripts/test-all-versions-parallel.sh` calls it when a run ends, and `scripts/clean-up.sh` for
# the folders earlier runs left. It exits 0 once the folder is gone, and 1, saying so, if it is not.

FOLDER="${1:-}"
if [ -z "$FOLDER" ]; then
    echo "Usage: $0 <folder>" >&2
    exit 2
fi
[ -e "$FOLDER" ] || exit 0
# Docker mounts a path from the root, so the folder is passed to it that way.
FOLDER="$(cd "$FOLDER" && pwd)"

rm -rf "$FOLDER" 2>/dev/null
if [ -e "$FOLDER" ] && command -v docker > /dev/null 2>&1; then
    IMAGE="$(docker image ls --format '{{.Repository}}:{{.Tag}}' gnucash-dev 2>/dev/null | head -1)"
    if [ -n "$IMAGE" ]; then
        docker run --rm -v "$FOLDER:/folder" --entrypoint sh "$IMAGE" \
            -c 'rm -rf /folder/* /folder/.[!.]* /folder/..?*' > /dev/null 2>&1
        rm -rf "$FOLDER" 2>/dev/null
    fi
fi
if [ -e "$FOLDER" ]; then
    echo "Could not delete $FOLDER" >&2
    exit 1
fi
