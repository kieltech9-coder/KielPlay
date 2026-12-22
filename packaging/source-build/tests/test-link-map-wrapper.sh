#!/usr/bin/env bash
set -Eeuo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
work_dir="$(mktemp -d)"
trap 'rm -rf "$work_dir"' EXIT

cat > "$work_dir/fake-gcc" <<'EOF'
#!/usr/bin/env bash
set -Eeuo pipefail
output=""
map_file=""
while (($#)); do
    case "$1" in
        -o)
            output="$2"
            shift 2
            ;;
        -Wl,-Map,*)
            map_file="${1#-Wl,-Map,}"
            shift
            ;;
        *)
            shift
            ;;
    esac
done
[[ -z "$output" ]] || printf 'fake binary\n' > "$output"
[[ -z "$map_file" ]] || printf 'fake linker map\n' > "$map_file"
EOF
chmod +x "$work_dir/fake-gcc"
ln -s "$repo_root/packaging/source-build/link-map-wrapper.sh" \
    "$work_dir/x86_64-w64-mingw32-gcc"

export KIELPLAY_REAL_GCC="$work_dir/fake-gcc"
export KIELPLAY_LINK_MAP_DIR="$work_dir/maps"
export KIELPLAY_LINK_MAP_KIND=ffmpeg

(
    cd "$work_dir"
    bash ./x86_64-w64-mingw32-gcc -o ffmpeg_g.exe
    test -s maps/ffmpeg.exe.map
    test -s ffmpeg_g.exe
    IFS=$'\t' read -r linked_output_name linked_output_hash \
        < maps/ffmpeg.exe.map.link-output.tsv
    test "$linked_output_name" = ffmpeg_g.exe
    test "$linked_output_hash" = "$(sha256sum ffmpeg_g.exe | awk '{print $1}')"

    bash ./x86_64-w64-mingw32-gcc -c -o ffmpeg_g.o source.c
    test -s ffmpeg_g.o
    test "$(find maps -type f -name '*.map' | wc -l)" -eq 1

    printf 'KIELPLAY_REAL_GCC=%q\nKIELPLAY_LINK_MAP_DIR=%q\nKIELPLAY_LINK_MAP_KIND=%q\n' \
        "$KIELPLAY_REAL_GCC" "$KIELPLAY_LINK_MAP_DIR" "$KIELPLAY_LINK_MAP_KIND" \
        > config
    env -i PATH="$work_dir:$PATH" bash ./x86_64-w64-mingw32-gcc \
        -o ffprobe_g.exe
    test -s maps/ffprobe.exe.map
    test -s ffprobe_g.exe
)
