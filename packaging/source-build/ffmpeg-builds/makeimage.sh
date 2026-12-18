#!/bin/bash
set -xeo pipefail
cd "$(dirname "$0")"
source util/vars.sh
CT_NG_REVISION="$(cat images/base-win64/ct-ng-revision)"

if [[ -z "$QUICKBUILD" ]]; then
    docker buildx build --load --tag "${BASE_IMAGE}" "images/base"
    docker buildx build \
        --build-arg GH_REPO="${REGISTRY}/${REPO}" \
        --build-arg CT_NG_REVISION="$CT_NG_REVISION" \
        --load --tag "${TARGET_IMAGE}" "images/base-${TARGET}"
fi

./download.sh
./generate.sh "$TARGET" "$VARIANT" "${ADDINS[@]}"

docker buildx build --load --tag "$IMAGE" .
