#!/usr/bin/env bash
# Prepare and verify an independent checkout of an existing frozen campaign.
set -euo pipefail
[[ $# = 2 ]] || { echo "usage: $0 FROZEN_CAMPAIGN NEW_DIRECTORY" >&2; exit 2; }
repo=$(git rev-parse --show-toplevel)
frozen=$(realpath -e -- "$1")
mkdir -m700 -- "$2"
replay=$(realpath -e -- "$2")
source_dir="$replay/source"
seal="$replay/seal"
commit=$(cat "$frozen/source.commit")
GIT_LFS_SKIP_SMUDGE=1 git worktree add --quiet --no-checkout --detach "$source_dir" "$commit"
GIT_LFS_SKIP_SMUDGE=1 git -C "$source_dir" restore --source=HEAD --worktree -- deploy profiles tests/integration/carla tests/integration/someip tools/carla
mkdir -p "$source_dir/build" "$seal/raw"
ln -s "$repo/build/m12-2-host" "$source_dir/build/m12-2-host"
cp "$frozen"/{run,runtime.env,source.commit,host.sha256,nx.sha256} "$seal/"
ln -s "$frozen/m12_remote_wall_plant" "$seal/m12_remote_wall_plant"
ln -s "$frozen/module" "$seal/module"
python3 - "$repo" "$source_dir" "$seal/host.sha256" <<'PY'
import sys
from pathlib import Path
repo, checkout, seal=map(Path,sys.argv[1:])
lines=[]
for line in seal.read_text().splitlines():
    digest,name=line.split('  ',1)
    if Path(name).is_absolute():
        name=str(checkout/Path(name).relative_to(repo))
    lines.append(f'{digest}  {name}')
seal.write_text('\n'.join(lines)+'\n')
PY
(cd "$seal" && sha256sum --quiet -c host.sha256)
ssh -o BatchMode=yes orin 'cd stratadrive/m12-2r-164048f5 && sha256sum --quiet -c -' < "$seal/nx.sha256"
echo "Verified $commit"
echo "Checkout $source_dir"
echo "Launcher $seal/run"
