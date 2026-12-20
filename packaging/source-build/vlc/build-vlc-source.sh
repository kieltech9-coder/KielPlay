#!/usr/bin/env bash
set -Eeuo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
recipe_dir="$repo_root/packaging/source-build/vlc"
revision="$(tr -d '\r\n' < "$recipe_dir/VLC_REVISION")"
build_image="$(tr -d '\r\n' < "$recipe_dir/BUILD_IMAGE")"
work_dir="${RUNNER_TEMP:-${TMPDIR:-/tmp}}/kielplay-vlc-source"
output_dir="${VLC_BUILD_OUTPUT_DIR:-$repo_root/artifacts/vlc-build-output}"
source_dir="$work_dir/vlc"

if [[ -e "$work_dir" ]]; then
    printf 'Refusing to reuse existing work directory: %s\n' "$work_dir" >&2
    exit 1
fi

mkdir -p "$work_dir" "$output_dir"
exec > >(tee -a "$output_dir/vlc-build.log") 2>&1

git clone --depth=1 --branch 3.0.17.4 \
    https://code.videolan.org/videolan/vlc.git "$source_dir"
actual_revision="$(git -C "$source_dir" rev-parse HEAD)"
if [[ "$actual_revision" != "$revision" ]]; then
    printf 'Expected VLC revision %s, got %s\n' "$revision" "$actual_revision" >&2
    exit 1
fi
git -C "$source_dir" submodule status --recursive > "$output_dir/VLC-SUBMODULES.txt"
git -C "$source_dir" archive --format=tar "$revision" | gzip -n \
    > "$output_dir/vlc-source-$revision.tar.gz"
git -C "$source_dir" show -s --format=fuller "$revision" \
    > "$output_dir/VLC-SOURCE-COMMIT.txt"

docker pull "$build_image"
image_id="$(docker image inspect --format '{{.Id}}' "$build_image")"
image_digests="$(docker image inspect --format '{{json .RepoDigests}}' "$build_image")"
{
    printf 'VLC revision: %s\n' "$revision"
    printf 'Build image: %s\n' "$build_image"
    printf 'Build image ID: %s\n' "$image_id"
    printf 'Build image repo digests: %s\n' "$image_digests"
    printf 'Build commands: RELEASE=yes ./extras/package/win32/build.sh -l -a x86_64 -o /work/vlc/win64/_win32; make -C win64 package-win-common\n'
    printf 'Build jobs: 2\n'
    printf 'Breakpad crash reporting: disabled\n'
    printf 'NPAPI/ActiveX browser plugins: excluded from the app runtime\n'
    printf 'Host collection permissions: a+rX on contrib/contrib-win64 and win64\n'
} > "$output_dir/VLC-BUILD-PROVENANCE.txt"

docker run --rm \
    --user 0:0 \
    --volume "$source_dir:/work/vlc" \
    --volume "$output_dir:/out" \
    --env JOBS=2 \
    --env V=1 \
    --workdir /work/vlc \
    "$image_id" \
    bash -Eeuo pipefail -c '
        {
            cat /etc/os-release
            gcc --version
            g++ --version
            x86_64-w64-mingw32-gcc --version
            x86_64-w64-mingw32-g++ --version
            x86_64-w64-mingw32-ld --version
            make --version
            autoconf --version
            automake --version
        } > /out/VLC-TOOLCHAIN.txt
        x86_64-w64-mingw32-gcc -dumpmachine \
            > /out/VLC-COMPILER-TARGET.txt
        dpkg-query -W | sort > /out/VLC-TOOLCHAIN-PACKAGES.tsv

        RELEASE=yes ./extras/package/win32/build.sh \
            -l -a x86_64 -o /work/vlc/win64/_win32
        make -C win64 package-win-common \
            > /out/VLC-PACKAGING.txt
        make -C contrib/contrib-win64 list \
            > /out/VLC-CONTRIB-PACKAGE-LIST.txt

        runtime_dir="$(find win64 -maxdepth 1 -type d -name "vlc-*" -print -quit)"
        test -n "$runtime_dir"
        test -s "$runtime_dir/libvlc.dll"
        test -s "$runtime_dir/libvlccore.dll"
        test -s "$runtime_dir/COPYING.txt"
        test -d "$runtime_dir/plugins"
        test ! -e "$runtime_dir/axvlc.dll"
        test ! -e "$runtime_dir/npvlc.dll"
        mkdir -p /out/vlc-runtime
        cp -a "$runtime_dir/." /out/vlc-runtime/
        rm -rf /out/vlc-runtime/sdk
        chmod -R a+rX /work/vlc/contrib/contrib-win64 /work/vlc/win64
    '

tarball_dir="$source_dir/contrib/tarballs"
first_input=""
if [[ -d "$tarball_dir" ]]; then
    first_input="$(find -L "$tarball_dir" -type f -print -quit)"
fi
if [[ -z "$first_input" ]]; then
    printf 'VLC contrib source archive cache is missing or empty: %s\n' "$tarball_dir" >&2
    exit 1
fi

config_count="$(
    find "$source_dir/contrib/contrib-win64" "$source_dir/win64" \
        -type f \( -name Makefile -o -name config.log -o -name config.status \) |
        wc -l
)"
if [[ "$config_count" -eq 0 ]]; then
    printf 'No generated VLC build configuration files were retained.\n' >&2
    exit 1
fi
(
    cd "$source_dir"
    find contrib/contrib-win64 win64 \
        -type f \( -name Makefile -o -name config.log -o -name config.status \) \
        -print0 |
        tar --null --sort=name -czf "$output_dir/vlc-generated-build-config.tar.gz" \
            --files-from=-
)

tar --dereference --sort=name --mtime='@0' --owner=0 --group=0 \
    --numeric-owner -czf "$output_dir/vlc-contrib-source-inputs.tar.gz" \
    -C "$source_dir" contrib/tarballs
python3 "$recipe_dir/../../collect_source_notice_candidates.py" \
    --archives-dir "$tarball_dir" \
    --output-dir "$output_dir/vlc-source-notices" \
    --component vlc \
    --additional-archive "$output_dir/vlc-source-$revision.tar.gz"
(
    cd "$source_dir"
    find -L contrib/tarballs -type f -print0 |
        sort -z |
        xargs -0 sha256sum
) > "$output_dir/VLC-CONTRIB-INPUT-SHA256SUMS"

plugin_count="$(find "$output_dir/vlc-runtime/plugins" -type f -iname '*.dll' | wc -l)"
if [[ "$plugin_count" -eq 0 ]]; then
    printf 'No VLC plugin DLLs were found in the built runtime.\n' >&2
    exit 1
fi
printf 'Built VLC plugin DLL count: %s\n' "$plugin_count" \
    >> "$output_dir/VLC-BUILD-PROVENANCE.txt"

(
    cd "$output_dir"
    find . -type f ! -name SHA256SUMS -print0 |
        sort -z |
        xargs -0 sha256sum > SHA256SUMS
)
