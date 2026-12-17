# Shared by the S01 and M13 profile builders after creating a private tree.
before=5ca8e63deea73e9bebba7ad6e1799c7c2344befc
reviewed=4d3e80d2680efea940ae9d76917154022559a3b4

merge_reviewed_control() {
    local repo=$1 dest=$2 scratch=$3 file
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
}

# Even the older builders' file copies must come from the reviewed commit.
prepare_frozen_profile() {
    local repo=$1 dest=$2 scratch=$3 builder=$4
    shift 4
    mkdir "$scratch/base"
    git -C "$repo" archive "$reviewed" -- central interfaces zone simulation tests deploy tools physical_ai \
        docs/test-plan/evidence/m10_readback_v1/build | tar -xf - -C "$scratch/base"
    GIT_DIR=$(git -C "$repo" rev-parse --absolute-git-dir) GIT_WORK_TREE="$scratch/base" \
        bash "$scratch/base/deploy/m12_2r/profiles/$builder" "$dest" "$@" >/dev/null
}

apply_reviewed_bearing() {
    local repo=$1 dest=$2 scratch=$3 bearing=b2f54343bb43290f12dc80ad12d2dac4ddd503e1
    git -C "$repo" diff "$bearing^" "$bearing" -- central/world_model/metric_world_model.{cpp,hpp} \
        central/planning/classical_planner.cpp tests/integration/carla/m7_1f/classical_planner_test.cpp \
        >"$scratch/bearing.patch"
    (cd "$dest" && git apply --no-index "$scratch/bearing.patch")
}
