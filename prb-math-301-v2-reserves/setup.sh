#!/usr/bin/env sh
# Fetch the source trees required for this example into an isolated project.
set -eu
cd "$(dirname "$0")"
stage=$(mktemp -d "./.setup.XXXXXXXX")
trap 'rm -rf "$stage"' EXIT
trap 'exit 1' HUP INT TERM
install_snapshot() {
    repo=$1
    rev=$2
    dest=$3
    shift 3
    if [ -f "$dest/.revision" ] && [ "$(cat "$dest/.revision")" = "$rev" ]; then
        printf 'Already installed %s @ %s\n' "$repo" "$rev"
        return
    fi
    if [ -e "$dest" ] || [ -L "$dest" ]; then
        echo "Refusing to overwrite $dest. Start in a clean copy of this example." >&2
        exit 1
    fi
    printf 'Fetching %s @ %s\n' "$repo" "$rev"
    git init -q "$stage/$rev"
    git -C "$stage/$rev" fetch -q --depth=1 "https://github.com/$repo.git" "$rev"
    test "$(git -C "$stage/$rev" rev-parse FETCH_HEAD)" = "$rev"
    git -C "$stage/$rev" archive --format=tar "$rev" -- "$@" > "$stage/src.tar"
    mkdir -p "$stage/tree" "$(dirname "$dest")"
    tar -xf "$stage/src.tar" -C "$stage/tree"
    printf '%s\n' "$rev" > "$stage/tree/.revision"
    mv "$stage/tree" "$dest"
}
install_snapshot PaulRBerg/prb-math 75fa41767823deb1076d8fca18644e357c2d0193 node_modules/@prb/math src test/utils LICENSE.md
install_snapshot foundry-rs/forge-std bf647bd6046f2f7da30d0c2bf435e5c76a780c1b node_modules/forge-std src LICENSE-APACHE LICENSE-MIT
