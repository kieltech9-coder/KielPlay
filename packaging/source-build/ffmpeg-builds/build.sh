#!/bin/bash
set -xe
shopt -s globstar
cd "$(dirname "$0")"
source util/vars.sh

source "variants/${TARGET}-${VARIANT}.sh"

for addin in ${ADDINS[*]}; do
    source "addins/${addin}.sh"
done

if docker info -f "{{println .SecurityOptions}}" | grep rootless >/dev/null 2>&1; then
    UIDARGS=()
else
    UIDARGS=( -u "$(id -u):$(id -g)" )
fi

rm -rf ffbuild
mkdir ffbuild
cp "$PWD/../link-map-wrapper.sh" ffbuild/link-map-wrapper.sh

FFMPEG_REPO="${FFMPEG_REPO:-https://github.com/FFmpeg/FFmpeg.git}"
FFMPEG_REPO="${FFMPEG_REPO_OVERRIDE:-$FFMPEG_REPO}"
GIT_BRANCH="${GIT_BRANCH:-master}"
GIT_BRANCH="${GIT_BRANCH_OVERRIDE:-$GIT_BRANCH}"

BUILD_SCRIPT="$(mktemp)"
trap "rm -f -- '$BUILD_SCRIPT'" EXIT

cat <<EOF >"$BUILD_SCRIPT"
    set -xeo pipefail
    cd /ffbuild
    rm -rf ffmpeg prefix

    if [[ "\$FFBUILD_LINK_MAPS" == "1" ]]; then
        mkdir -p /tmp/kielplay-link-map /ffbuild/link-maps
        cp /ffbuild/link-map-wrapper.sh /tmp/kielplay-link-map/wrapper
        chmod +x /tmp/kielplay-link-map/wrapper
        export KIELPLAY_REAL_GCC="\$(command -v x86_64-w64-mingw32-gcc)"
        export KIELPLAY_REAL_GXX="\$(command -v x86_64-w64-mingw32-g++)"
        export KIELPLAY_LINK_MAP_DIR=/ffbuild/link-maps
        export KIELPLAY_LINK_MAP_KIND=ffmpeg
        printf 'KIELPLAY_REAL_GCC=%q\nKIELPLAY_REAL_GXX=%q\nKIELPLAY_LINK_MAP_DIR=%q\nKIELPLAY_LINK_MAP_KIND=%q\n' \
            "\$KIELPLAY_REAL_GCC" "\$KIELPLAY_REAL_GXX" \
            "\$KIELPLAY_LINK_MAP_DIR" "\$KIELPLAY_LINK_MAP_KIND" \
            > /tmp/kielplay-link-map/config
        ln -s /tmp/kielplay-link-map/wrapper /tmp/kielplay-link-map/x86_64-w64-mingw32-gcc
        ln -s /tmp/kielplay-link-map/wrapper /tmp/kielplay-link-map/x86_64-w64-mingw32-g++
        export PATH="/tmp/kielplay-link-map:\$PATH"
        CC=x86_64-w64-mingw32-gcc
        CXX=x86_64-w64-mingw32-g++
    fi

    git clone --filter=blob:none --branch='$GIT_BRANCH' '$FFMPEG_REPO' ffmpeg
    cd ffmpeg
    git checkout --detach '$(cat FFMPEG_REVISION)'
    git archive --format=tar HEAD | gzip -n > /ffbuild/ffmpeg-source.tar.gz

    ./configure --prefix=/ffbuild/prefix --pkg-config-flags="--static" \$FFBUILD_TARGET_FLAGS \$FF_CONFIGURE \
        --extra-cflags="\$FF_CFLAGS" --extra-cxxflags="\$FF_CXXFLAGS" --extra-libs="\$FF_LIBS" \
        --extra-ldflags="\$FF_LDFLAGS" --extra-ldexeflags="\$FF_LDEXEFLAGS" \
        --cc="\$CC" --cxx="\$CXX" --ar="\$AR" --ranlib="\$RANLIB" --nm="\$NM" \
        --extra-version="\$(date +%Y%m%d)" || { cat ffbuild/config.log; exit 1; }
    mkdir -p /ffbuild/ffmpeg-config
    for file in ffbuild/config.log ffbuild/config.mak config.h config_components.h; do
        test -f "\$file"
        cp "\$file" /ffbuild/ffmpeg-config/
    done
    make -j2 V=1
    make install install-doc
EOF

[[ -t 1 ]] && TTY_ARG="-t" || TTY_ARG=""

docker run --rm -i $TTY_ARG "${UIDARGS[@]}" --env FFBUILD_LINK_MAPS -v "$PWD/ffbuild":/ffbuild -v "$BUILD_SCRIPT":/build.sh "$IMAGE" bash /build.sh

if [[ -n "$FFBUILD_OUTPUT_DIR" ]]; then
    mkdir -p "$FFBUILD_OUTPUT_DIR"
    mkdir -p "$FFBUILD_OUTPUT_DIR/build-materials"
    docker run --rm "$TARGET_IMAGE" \
        dpkg-query -W -f='${binary:Package}=${Version}\n' \
        > "$FFBUILD_OUTPUT_DIR/build-materials/build-environment-packages.txt"
    docker run --rm "$TARGET_IMAGE" bash -c '
        set -e
        printf "meson: "; meson --version
        printf "rustc: "; rustc --version
        printf "cargo: "; cargo --version
        printf "node: "; node --version
        printf "mingw-gcc: "; x86_64-w64-mingw32-gcc --version | head -n 1
    ' > "$FFBUILD_OUTPUT_DIR/build-materials/build-environment-versions.txt"
    docker run --rm "$TARGET_IMAGE" cat /opt/ct-ng-source.tar.gz \
        > "$FFBUILD_OUTPUT_DIR/build-materials/crosstool-ng-source.tar.gz"
    docker run --rm "$TARGET_IMAGE" cat /opt/ct-ng-inputs.tar.gz \
        > "$FFBUILD_OUTPUT_DIR/build-materials/crosstool-ng-inputs.tar.gz"
    cp ffbuild/ffmpeg-source.tar.gz "$FFBUILD_OUTPUT_DIR/build-materials/"
    cp -a ffbuild/ffmpeg-config "$FFBUILD_OUTPUT_DIR/build-materials/"
    package_variant ffbuild/prefix "$FFBUILD_OUTPUT_DIR"
    if [[ "${FFBUILD_LINK_MAPS:-0}" == "1" ]]; then
        map_dir="$FFBUILD_OUTPUT_DIR/build-materials/ffmpeg-link-maps"
        mkdir -p "$map_dir"
        cp -a ffbuild/link-maps/. "$map_dir/"
        index="$FFBUILD_OUTPUT_DIR/build-materials/FFMPEG-LINK-MAP-INDEX.csv"
        printf '"map_file","map_sha256","linked_output","linked_output_sha256","binary_path","binary_sha256"\n' > "$index"
        for map_file in "$map_dir"/*.map; do
            [[ -f "$map_file" ]] || continue
            binary_name="$(basename "$map_file" .map)"
            binary="$FFBUILD_OUTPUT_DIR/bin/$binary_name"
            output_metadata="${map_file}.link-output.tsv"
            if [[ ! -s "$output_metadata" ]]; then
                printf 'Missing link-output hash for FFmpeg map %s\n' "$map_file" >&2
                exit 1
            fi
            IFS=$'\t' read -r linked_output_name linked_output_sha256 < "$output_metadata"
            if [[ ! -f "$binary" ]]; then
                printf 'No packaged FFmpeg binary matches link map %s\n' "$map_file" >&2
                exit 1
            fi
            printf '"%s","%s","%s","%s","%s","%s"\n' \
                "$(basename "$map_file")" \
                "$(sha256sum "$map_file" | cut -d' ' -f1)" \
                "$linked_output_name" \
                "$linked_output_sha256" \
                "bin/$binary_name" \
                "$(sha256sum "$binary" | cut -d' ' -f1)" >> "$index"
        done
        map_count="$(find "$map_dir" -maxdepth 1 -type f -name '*.map' | wc -l)"
        if [[ "$map_count" -eq 0 ]]; then
            printf 'No FFmpeg linker maps were captured.\n' >&2
            exit 1
        fi
        for required_binary in ffmpeg.exe ffprobe.exe; do
            if ! grep -Fq "\"bin/$required_binary\"" "$index"; then
                printf 'No linker map is indexed for %s.\n' "$required_binary" >&2
                exit 1
            fi
        done
    fi
    [[ -n "$LICENSE_FILE" ]] && cp "ffbuild/ffmpeg/$LICENSE_FILE" "$FFBUILD_OUTPUT_DIR/LICENSE.txt"
    rm -rf ffbuild
    exit 0
fi

mkdir -p artifacts
ARTIFACTS_PATH="$PWD/artifacts"
BUILD_NAME="ffmpeg-$(./ffbuild/ffmpeg/ffbuild/version.sh ffbuild/ffmpeg)-${TARGET}-${VARIANT}${ADDINS_STR:+-}${ADDINS_STR}"

mkdir -p "ffbuild/pkgroot/$BUILD_NAME"
package_variant ffbuild/prefix "ffbuild/pkgroot/$BUILD_NAME"

[[ -n "$LICENSE_FILE" ]] && cp "ffbuild/ffmpeg/$LICENSE_FILE" "ffbuild/pkgroot/$BUILD_NAME/LICENSE.txt"

cd ffbuild/pkgroot
if [[ "${TARGET}" == win* ]]; then
    OUTPUT_FNAME="${BUILD_NAME}.zip"
    docker run --rm -i $TTY_ARG "${UIDARGS[@]}" -v "${ARTIFACTS_PATH}":/out -v "${PWD}/${BUILD_NAME}":"/${BUILD_NAME}" -w / "$IMAGE" zip -9 -r "/out/${OUTPUT_FNAME}" "$BUILD_NAME"
else
    OUTPUT_FNAME="${BUILD_NAME}.tar.xz"
    docker run --rm -i $TTY_ARG "${UIDARGS[@]}" -v "${ARTIFACTS_PATH}":/out -v "${PWD}/${BUILD_NAME}":"/${BUILD_NAME}" -w / "$IMAGE" tar -I "xz -T0" -cf "/out/${OUTPUT_FNAME}" "$BUILD_NAME"
fi
cd -

rm -rf ffbuild

if [[ -n "$GITHUB_ACTIONS" ]]; then
    echo "build_name=${BUILD_NAME}" >> "$GITHUB_OUTPUT"
    echo "${OUTPUT_FNAME}" > "${ARTIFACTS_PATH}/${TARGET}-${VARIANT}${ADDINS_STR:+-}${ADDINS_STR}.txt"
fi
