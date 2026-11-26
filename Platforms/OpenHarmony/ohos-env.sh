# This script must be sourced with the following variables already set:
: "${HOST:?}"  # GNU target triplet, e.g. aarch64-linux-ohos

# You may also override the following:
: "${OHOS_API_LEVEL:=12}"  # Minimum OpenHarmony API level the build will run on
: "${PREFIX:-}"  # Path in which to find required libraries

# OHOS_SDK_HOME is the "openharmony" directory of an OpenHarmony or HarmonyOS
# SDK: the one containing "native", "ets", "js" and "toolchains". If it isn't
# set, look for the SDK bundled with DevEco Studio, then the command-line tools.
if [ -z "${OHOS_SDK_HOME:-}" ]; then
    for candidate in \
        "/Applications/DevEco-Studio.app/Contents/sdk/default/openharmony" \
        "$HOME/command-line-tools/sdk/default/openharmony"
    do
        if [ -e "$candidate/native/oh-uni-package.json" ]; then
            OHOS_SDK_HOME=$candidate
            break
        fi
    done
fi
export OHOS_SDK_HOME

# Print all messages on stderr so they're visible when stdout is captured.
log() {
    echo "$1" >&2
}

fail() {
    log "$1"
    exit 1
}

native="${OHOS_SDK_HOME:?OHOS_SDK_HOME is not set and no SDK was found}/native"
if ! [ -e "$native/oh-uni-package.json" ]; then
    fail "$native does not contain an OpenHarmony native SDK"
fi

case "$HOST" in
    aarch64-linux-ohos|x86_64-linux-ohos) ;;
    *) fail "Unsupported HOST: $HOST" ;;
esac

# These variables are based on $native/build/cmake/ohos.toolchain.cmake, and the
# $native/llvm/bin/*-unknown-linux-ohos-clang wrapper scripts.
toolchain="$native/llvm/bin"
sysroot="$native/sysroot"
export AR="$toolchain/llvm-ar"
export AS="$toolchain/llvm-as"
export CC="$toolchain/clang --target=$HOST --sysroot=$sysroot"
export CXX="$toolchain/clang++ --target=$HOST --sysroot=$sysroot"
export CPP="$CC -E"
export LD="$toolchain/ld.lld"
export NM="$toolchain/llvm-nm"
export OBJCOPY="$toolchain/llvm-objcopy"
export RANLIB="$toolchain/llvm-ranlib"
export READELF="$toolchain/llvm-readelf"
export STRIP="$toolchain/llvm-strip"

for path in "$AR" "$AS" "$toolchain/clang" "$LD" "$NM" "$RANLIB" "$READELF" "$STRIP"; do
    if ! [ -e "$path" ]; then
        fail "$path does not exist"
    fi
done

# Tools for programs that must run on the build machine while cross-compiling
# dependencies (e.g. SQLite's autosetup).
export CC_FOR_BUILD=cc
export BUILD_CC=cc

# The SDK's clang wrappers and CMake toolchain always define __MUSL__.
export CFLAGS="-D__MUSL__ -fPIC -fstack-protector-strong -funwind-tables"
export LDFLAGS="-fuse-ld=lld --rtlib=compiler-rt -Wl,--build-id=sha1"

# As on Android, the dynamic linker does not use a dlopened library to resolve
# relocations in subsequently-loaded libraries, so any library that fails to
# build with this flag would also fail to load at runtime.
LDFLAGS="$LDFLAGS -Wl,--no-undefined"

if [ -n "${PREFIX:-}" ]; then
    abs_prefix="$(realpath "$PREFIX")"
    CFLAGS="$CFLAGS -I$abs_prefix/include"
    LDFLAGS="$LDFLAGS -L$abs_prefix/lib"

    export PKG_CONFIG="pkg-config --define-prefix"
    export PKG_CONFIG_LIBDIR="$abs_prefix/lib/pkgconfig"
fi

# When compiling C++, some build systems will combine CFLAGS and CXXFLAGS, and
# some will use CXXFLAGS alone.
export CXXFLAGS="$CFLAGS"
export OHOS_API_LEVEL

if [ "$(uname)" = "Darwin" ]; then
    CPU_COUNT="$(sysctl -n hw.ncpu)"
else
    CPU_COUNT="$(nproc)"
fi
export CPU_COUNT
