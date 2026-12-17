#!/usr/bin/env bash
# Layer the reviewed control fixes onto the frozen S01 wall scenario.
# Keep the legacy profiles reproducible, including the old width predictor.
set -euo pipefail
if [[ $# -lt 1 || $# -gt 2 || ! ${2:-steady} =~ ^(steady|pair|field)$ ]]; then
    echo "Usage: prepare_s01_control.sh NEW_SOURCE_DIRECTORY [steady|pair|field]" >&2
    exit 2
fi
here=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(git -C "$here" rev-parse --show-toplevel)
dest=$(realpath -m -- "$1")
bash "$here/prepare_s01_wall.sh" "$dest" braking-scale >/dev/null
before=5ca8e63deea73e9bebba7ad6e1799c7c2344befc
reviewed=4d3e80d2680efea940ae9d76917154022559a3b4
scratch=$(mktemp -d)
trap 'rm -r -- "$scratch"' EXIT

# Only the async owner has scenario-specific control changes. Preserve its
# BMS cadence and original authority checks on both sides of the merge.
for file in interfaces/bms/bms_receiver.{cpp,hpp} simulation/runtime/{multirate_runtime.cpp,async_leaf_owner.cpp,async_leaf_owner.hpp} tests/unit/bms_test.cpp; do
    git -C "$repo" show "$before:$file" >"$scratch/before"
    git -C "$repo" show "$reviewed:$file" >"$scratch/reviewed"
    git merge-file -p "$dest/$file" "$scratch/before" "$scratch/reviewed" >"$scratch/result"
    cat "$scratch/result" >"$dest/$file"
done

# The profile and the review both add tests immediately after the fixture.
# Verify the two profile-only additions and insert them as complete cases.
file=tests/unit/remote_leaf_test.cpp
git -C "$repo" show "$before:$file" >"$scratch/before"
git -C "$repo" show "$reviewed:$file" >"$scratch/reviewed"
python3 - "$dest/$file" "$scratch" <<'PY'
from pathlib import Path
import sys

target, scratch = map(Path, sys.argv[1:])
original = target.read_text()
reviewed = (scratch / "reviewed").read_text()
for name in ("FasterBmsReleaseKeepsFirstSlotAndHeldSensorTime",
             "SharedZoneTokenKeepsEachAcceptedOriginalInResultOrder"):
    start = original.index("TEST_F(RemoteLeafTest, " + name + ")")
    end = original.index("TEST_F(", start + 1)
    anchor = original[end:original.index("\n", end)]
    if reviewed.count(anchor) != 1 or name in reviewed:
        raise ValueError("unexpected remote leaf test layout")
    reviewed = reviewed.replace(anchor, original[start:end] + anchor)
    original = original[:start] + original[end:]
if original != (scratch / "before").read_text():
    raise ValueError("unaccounted profile modifications")
target.write_text(reviewed)
PY
(cd "$dest" && git apply --no-index --check "$here/s01-steady.patch" &&
    git apply --no-index "$here/s01-steady.patch")
if [[ ${2:-steady} != steady ]]; then
    (cd "$dest" && git apply --no-index --check "$here/s01-pair.patch" &&
        git apply --no-index "$here/s01-pair.patch")
fi
if [[ ${2:-steady} = field ]]; then
    (cd "$dest" && git apply --no-index --check "$here/s01-field.patch" &&
        git apply --no-index "$here/s01-field.patch")
fi
printf '%s\n' "$dest"
