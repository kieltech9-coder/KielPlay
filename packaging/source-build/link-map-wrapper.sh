#!/usr/bin/env bash
set -Eeuo pipefail

wrapper_dir="$(cd "$(dirname "$0")" && pwd)"
if [[ -f "$wrapper_dir/config" ]]; then
    source "$wrapper_dir/config"
fi

compiler_name="$(basename "$0")"
case "$compiler_name" in
    *-gcc|gcc)
        compiler="${KIELPLAY_REAL_GCC:?}"
        ;;
    *-g++|g++)
        compiler="${KIELPLAY_REAL_GXX:?}"
        ;;
    *)
        printf 'Unsupported link-map compiler wrapper name: %s\n' "$compiler_name" >&2
        exit 2
        ;;
esac

output=""
expect_output=0
for argument in "$@"; do
    if [[ "$expect_output" == 1 ]]; then
        output="$argument"
        expect_output=0
        continue
    fi
    case "$argument" in
        -o)
            expect_output=1
            ;;
        -o*)
            output="${argument#-o}"
            ;;
    esac
done

target_name="$(basename "$output")"
capture=0
case "${KIELPLAY_LINK_MAP_KIND:?}" in
    ffmpeg)
        case "$target_name" in
            ffmpeg_g.exe)
                target_name=ffmpeg.exe
                capture=1
                ;;
            ffprobe_g.exe)
                target_name=ffprobe.exe
                capture=1
                ;;
            ffplay_g.exe)
                target_name=ffplay.exe
                capture=1
                ;;
            ffmpeg.exe|ffprobe.exe|ffplay.exe|*.dll)
                capture=1
                ;;
        esac
        ;;
    vlc)
        case "$target_name" in
            lib*_plugin.dll|libvlc.dll|libvlccore.dll)
                capture=1
                ;;
        esac
        ;;
    *)
        printf 'Unsupported link-map kind: %s\n' "$KIELPLAY_LINK_MAP_KIND" >&2
        exit 2
        ;;
esac

if [[ "$capture" == 1 ]]; then
    mkdir -p "${KIELPLAY_LINK_MAP_DIR:?}"
    map_file="${KIELPLAY_LINK_MAP_DIR}/${target_name}.map"
    "$compiler" "$@" "-Wl,-Map,${map_file}" || exit $?
    output_hash="$(sha256sum "$output" | cut -d' ' -f1)"
    printf '%s\t%s\n' "$(basename "$output")" "$output_hash" \
        > "${map_file}.link-output.tsv"
    exit 0
fi

exec "$compiler" "$@"
