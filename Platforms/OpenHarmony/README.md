# Python for OpenHarmony and HarmonyOS

This directory contains tools for cross-compiling CPython for
[OpenHarmony](https://www.openharmony.cn/), and for HarmonyOS 5 and later
("HarmonyOS NEXT"), which uses the same native ABI. Both are referred to as
"OpenHarmony" or "OHOS" below. In Python, they are identified by
`sys.platform == "ohos"`.

This work is experimental. See `PEP-OHOS.rst` in the root of this branch for
the proposal to make OpenHarmony a supported platform.

## Prerequisites

* An OpenHarmony or HarmonyOS SDK containing the `native` component. The SDK
  bundled with DevEco Studio is found automatically on macOS. Otherwise, set
  `OHOS_SDK_HOME` to the SDK's `openharmony` directory (the one containing
  `native/oh-uni-package.json`).
* `curl`, `make`, `pkg-config`, and the usual tools needed to build Python for
  your development machine.

## Building

Python can be built for OpenHarmony on macOS or Linux. As on Android, a "build"
Python is first made for your development machine, then used to cross-compile
the "host" Python for OpenHarmony.

```sh
python3 Platforms/OpenHarmony build build
python3 Platforms/OpenHarmony build aarch64-linux-ohos
```

or, in discrete steps:

```sh
python3 Platforms/OpenHarmony configure-build
python3 Platforms/OpenHarmony make-build
python3 Platforms/OpenHarmony build-deps aarch64-linux-ohos
python3 Platforms/OpenHarmony configure-host aarch64-linux-ohos
python3 Platforms/OpenHarmony make-host aarch64-linux-ohos
```

Supported `HOST` values are `aarch64-linux-ohos` (phones, tablets, PCs and
devices; OHOS_ARCH `arm64-v8a`) and `x86_64-linux-ohos` (emulators; OHOS_ARCH
`x86_64`).

Unlike Android, no prebuilt third-party libraries are published for
OpenHarmony, so `build-deps` downloads and compiles bzip2, libffi, mpdecimal,
OpenSSL, SQLite, xz and zstd as static libraries. zlib is taken from the SDK's
sysroot.

The minimum API level defaults to 12 (HarmonyOS 5.0 / OpenHarmony 5.0). To
change it, set `OHOS_API_LEVEL` in the environment.

The result is in `cross-build/HOST/prefix`. Extra `configure` arguments can be
passed after `--`, e.g.:

```sh
python3 Platforms/OpenHarmony build aarch64-linux-ohos -- -C --with-pydebug
```

## Packaging

```sh
python3 Platforms/OpenHarmony package aarch64-linux-ohos
```

This writes `cross-build/HOST/dist/python-VERSION-HOST.tar.gz`, laid out for
use in a HAP module: headers in `include/`, `libpython` in `libs/OHOS_ARCH/`
(where hvigor picks up prebuilt native libraries), and the standard library in
`lib/`.

## Testing

HarmonyOS only runs code that is signed and installed as part of an app, so
Python cannot be run from `hdc shell` on a retail device. Instead, the
`testbed` directory contains a minimal app which runs Python on a background
thread, with its output in HiLog. To build it, install it on a connected
device, and run the test suite:

```sh
python3 Platforms/OpenHarmony test aarch64-linux-ohos
```

Python command-line arguments can be given after `--`, e.g.
`... test aarch64-linux-ohos -- -m test -W test_ssl`. Use `--connected SERIAL`
to choose a device from `hdc list targets`.

The app must be signed. If `testbed/build-profile.json5` has no signing
configuration, the script runs `devecocli signature generate`, which needs
[DevEco CLI](https://developer.huawei.com/consumer/en/deveco-cli) and
`devecocli auth login`. This writes the paths of your signing materials into
`build-profile.json5`; don't commit that change.

Extension modules are packaged in the app's signed `libs/arm64-v8a`
directory, which the testbed puts first on `sys.path`, because HarmonyOS
refuses to `dlopen` libraries from the app's data directory.

## Using in your own app

1. Copy `libs/OHOS_ARCH/*.so` and the extension modules from
   `lib/python3.X/lib-dynload` into your module's `libs/OHOS_ARCH` directory,
   so they are signed with the app, and add `include/` to your native module's
   include path. Set `"compressNativeLibs": true` in `module.json5`, so they
   are extracted to the file system when the app is installed.
2. Ship the pure-Python standard library (`lib/python3.X`) in the app, for
   example as a raw file resource extracted on first launch into the app's
   files directory.
3. Initialize Python from your NAPI module using the
   [PyConfig](https://docs.python.org/3/c-api/init_config.html) API, setting
   `home` to the extracted directory, and put the native library directory
   (the directory containing your NAPI module) on `sys.path`. See
   `testbed/entry/src/main/cpp/testbed.c`.

When Python is embedded in an app, `sys.stdout` and `sys.stderr` are redirected
to HiLog with the tags `python.stdout` and `python.stderr`.

## Known limitations

* `subprocess` and `os.fork` are generally unavailable to third-party apps on
  HarmonyOS, as on iOS.
* Apps run under a seccomp filter which kills the app, rather than returning
  an error, for system calls it doesn't allow. Functions which would make such
  calls, such as `os.chroot`, `os.setuid` and `time.clock_settime`, are
  therefore not available.
* The app sandbox denies symbolic links and pseudo-terminals (`os.openpty` and
  `os.forkpty` are not available).
* App data directories have a default POSIX ACL, so files and directories
  created in them get the ACL's permissions and ignore the umask.
* The app framework installs its own `SIGINT` handler, so Python won't install
  `signal.default_int_handler` unless the embedding app restores the default
  action first, as the testbed does.
* `arm-linux-ohos` (armeabi-v7a) is not yet supported by this script.
