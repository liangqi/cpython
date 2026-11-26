#!/usr/bin/env python3
"""Build Python for OpenHarmony and HarmonyOS.

The structure of this script follows Platforms/Android, so the two can be
compared and eventually share code.
"""

import argparse
import base64
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import sysconfig
import tarfile
from datetime import datetime, timezone
from glob import glob
from os.path import basename, relpath
from pathlib import Path
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory


SCRIPT_NAME = Path(__file__).name
if SCRIPT_NAME.startswith("__"):
    SCRIPT_NAME = "Platforms/OpenHarmony"

OHOS_DIR = Path(__file__).resolve().parent
PYTHON_DIR = OHOS_DIR.parent.parent
ENV_SCRIPT = OHOS_DIR / "ohos-env.sh"
CROSS_BUILD_DIR = PYTHON_DIR / "cross-build"

# OHOS_ARCH names (as used by the SDK, hvigor and HAP packages) for each host.
HOSTS = {
    "aarch64-linux-ohos": "arm64-v8a",
    "x86_64-linux-ohos": "x86_64",
}

# Unlike Android, there are no prebuilt binaries of these libraries for
# OpenHarmony, so they're built from source. Each entry is
# (name, version, URL template).
DEPS = [
    ("bzip2", "1.0.8",
     "https://sourceware.org/pub/bzip2/bzip2-{v}.tar.gz"),
    ("libffi", "3.4.4",
     "https://github.com/libffi/libffi/releases/download/v{v}/libffi-{v}.tar.gz"),
    ("mpdecimal", "4.0.1",
     "https://www.bytereef.org/software/mpdecimal/releases/mpdecimal-{v}.tar.gz"),
    ("openssl", "3.5.9",
     "https://github.com/openssl/openssl/releases/download/openssl-{v}/openssl-{v}.tar.gz"),
    ("sqlite", "3.53.4",
     "https://www.sqlite.org/2026/sqlite-autoconf-{sqlite_v}.tar.gz"),
    ("xz", "5.4.6",
     "https://github.com/tukaani-project/xz/releases/download/v{v}/xz-{v}.tar.gz"),
    ("zstd", "1.6.0",
     "https://github.com/facebook/zstd/releases/download/v{v}/zstd-{v}.tar.gz"),
]


def delete_glob(pattern):
    # Path.glob doesn't accept non-relative patterns.
    for path in glob(str(pattern)):
        path = Path(path)
        print(f"Deleting {path} ...")
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()


def subdir(*parts, create=False):
    path = CROSS_BUILD_DIR.joinpath(*parts)
    if not path.exists():
        if not create:
            sys.exit(
                f"{path} does not exist. Create it by running the appropriate "
                f"`configure` subcommand of {SCRIPT_NAME}.")
        else:
            path.mkdir(parents=True)
    return path


def run(command, *, host=None, env=None, log=True, **kwargs):
    kwargs.setdefault("check", True)
    if env is None:
        env = os.environ.copy()
    if host:
        env.update(ohos_env(host))
    if log:
        print(">", join_command(command))
    return subprocess.run(command, env=env, **kwargs)


def join_command(args):
    if isinstance(args, (str, Path)):
        return str(args)
    return shlex.join(map(str, args))


def ohos_env(host):
    prefix = subdir(host, create=True) / "prefix"
    prefix.mkdir(exist_ok=True)
    env_output = subprocess.run(
        f"set -eu; HOST={host}; PREFIX={shlex.quote(str(prefix))}; "
        f". {shlex.quote(str(ENV_SCRIPT))}; export",
        check=True, shell=True, stdout=subprocess.PIPE, encoding="utf-8",
    ).stdout

    env = {}
    for line in env_output.splitlines():
        if match := re.search(
            "^(declare -x |export )?(\\w+)=['\"]?(.*?)['\"]?$", line
        ):
            key, value = match[2], match[3]
            if os.environ.get(key) != value:
                env[key] = value
    if not env:
        raise ValueError(f"Found no variables in {ENV_SCRIPT.name} output:\n"
                         + env_output)
    return env


# ---------------------------------------------------------------------------
# Build Python (runs on the build machine)

def build_python_path():
    build_dir = subdir("build")
    binary = build_dir / "python"
    if not binary.is_file():
        binary = binary.with_suffix(".exe")
        if not binary.is_file():
            raise FileNotFoundError(
                f"Unable to find `python(.exe)` in {build_dir}")
    return binary


def configure_build_python(context):
    if context.clean:
        clean("build")
    os.chdir(subdir("build", create=True))
    run([relpath(PYTHON_DIR / "configure"), *context.args])


def make_build_python(context):
    os.chdir(subdir("build"))
    run(["make", "-j", str(os.cpu_count())])


# ---------------------------------------------------------------------------
# Dependencies

def download(url, cache_dir):
    out_path = cache_dir / basename(url)
    cache_dir.mkdir(parents=True, exist_ok=True)
    if not out_path.is_file():
        run(["curl", "-Lf", "--retry", "5", "--retry-all-errors",
             "-o", out_path, url])
    else:
        print(f"Using cached version of {basename(url)}")
    return out_path


def sh(script, host, cwd):
    """Run a shell snippet with the OpenHarmony toolchain environment."""
    print(f"> (in {cwd}) {script}")
    run(["sh", "-ec", script], host=host, cwd=cwd, log=False)


def build_dep(name, version, src, host, prefix):
    jobs = f"-j{os.cpu_count()}"
    # Third-party config.sub scripts don't recognize "ohos" yet, so describe
    # the host by its libc instead. The real target is set by $CC.
    musl_host = host.replace("-ohos", "-musl")
    autoconf_host = f"--host={musl_host} --prefix={shlex.quote(str(prefix))}"
    q_prefix = shlex.quote(str(prefix))

    if name == "bzip2":
        sh(f'make {jobs} libbz2.a CC="$CC" AR="$AR" RANLIB="$RANLIB" '
           f'CFLAGS="$CFLAGS -O2 -D_FILE_OFFSET_BITS=64" && '
           f"mkdir -p {q_prefix}/include {q_prefix}/lib && "
           f"cp bzlib.h {q_prefix}/include/ && cp libbz2.a {q_prefix}/lib/",
           host, src)
    elif name == "libffi":
        sh(f"./configure {autoconf_host} --disable-shared --enable-static "
           f"--with-pic --disable-docs --disable-multi-os-directory && "
           f"make {jobs} && make install", host, src)
    elif name == "mpdecimal":
        sh(f"./configure {autoconf_host} --disable-shared --enable-static "
           f"--disable-cxx --disable-doc && "
           f"make {jobs} && make install", host, src)
    elif name == "openssl":
        target = {"aarch64-linux-ohos": "linux-aarch64",
                  "x86_64-linux-ohos": "linux-x86_64"}[host]
        sh(f"./Configure {target} --prefix={q_prefix} --libdir=lib "
           f"no-shared no-tests no-docs no-apps no-module -fPIC && "
           f"make {jobs} build_libs && make install_dev", host, src)
    elif name == "sqlite":
        sh(f"./configure {autoconf_host} --disable-shared --enable-static "
           f"--disable-readline --disable-editline && "
           f"make {jobs} libsqlite3.a && make install-headers install-lib "
           f"install-pc 2>/dev/null || make install", host, src)
    elif name == "xz":
        sh(f"./configure {autoconf_host} --disable-shared --enable-static "
           f"--with-pic --disable-xz --disable-xzdec --disable-lzmadec "
           f"--disable-lzmainfo --disable-scripts --disable-doc "
           f"--disable-nls && make {jobs} && make install", host, src)
    elif name == "zstd":
        # The OpenHarmony C library has no qsort_r, but zstd assumes that every
        # non-Android Linux does.
        sh(f'make {jobs} -C lib libzstd.a-mt CC="$CC" AR="$AR" '
           f'RANLIB="$RANLIB" '
           f'CFLAGS="$CFLAGS -O3 -DZDICT_QSORT=ZDICT_QSORT_C90" && '
           f"make -C lib install-static install-includes install-pc "
           f"PREFIX={q_prefix}", host, src)
    else:
        raise ValueError(name)


def build_deps(context, host=None):
    host = host or context.host
    host_dir = subdir(host, create=True)
    prefix = host_dir / "prefix"
    prefix.mkdir(exist_ok=True)
    cache_dir = (
        Path(context.cache_dir).resolve() if context.cache_dir
        else CROSS_BUILD_DIR / "downloads"
    )
    stamp_dir = host_dir / "deps-stamps"
    stamp_dir.mkdir(exist_ok=True)

    for name, version, url_template in DEPS:
        stamp = stamp_dir / f"{name}-{version}"
        if stamp.exists():
            print(f"{name} {version} already built")
            continue

        major, minor, patch = (version.split(".") + ["0"])[:3]
        url = url_template.format(
            v=version,
            sqlite_v=f"{major}{int(minor):02}{int(patch):02}00")
        archive = download(url, cache_dir)

        src_root = host_dir / "deps-src"
        delete_glob(src_root / f"{name}*")
        src_root.mkdir(exist_ok=True)
        with tarfile.open(archive) as tar:
            top = tar.getnames()[0].split("/")[0]
            tar.extractall(src_root, filter="data")
        build_dep(name, version, src_root / top, host, prefix)
        stamp.touch()


# ---------------------------------------------------------------------------
# Host Python (runs on OpenHarmony)

def configure_host_python(context, host=None):
    host = host or context.host
    if context.clean:
        clean(host)

    host_dir = subdir(host, create=True)
    prefix_dir = host_dir / "prefix"
    build_deps(context, host)

    os.chdir(host_dir)
    command = [
        # Basic cross-compiling configuration
        relpath(PYTHON_DIR / "configure"),
        f"--host={host}",
        f"--build={sysconfig.get_config_var('BUILD_GNU_TYPE')}",
        f"--with-build-python={build_python_path()}",
        "--without-ensurepip",

        # As on Android, apps load libpython as a shared library.
        "--enable-shared",
        "--without-static-libpython",

        # Dependent libraries. The others are found using pkg-config, or the
        # include and library paths set in ohos-env.sh.
        f"--with-openssl={prefix_dir}",
        *context.args,
    ]
    run(command, host=host)


def make_host_python(context, host=None):
    host = host or context.host
    host_dir = subdir(host)
    prefix_dir = host_dir / "prefix"
    # The CFLAGS and LDFLAGS set in ohos-env.sh include the prefix dir, so
    # delete any previous Python installation to prevent it being used during
    # the build.
    for pattern in ("include/python*", "lib/libpython*", "lib/python*"):
        delete_glob(f"{prefix_dir}/{pattern}")

    os.chdir(host_dir)
    run(["make", "-j", str(os.cpu_count())])
    run(["make", "install", f"prefix={prefix_dir}"],
        capture_output=not context.verbose)


def build_targets(context):
    if context.target in {"all", "build"}:
        configure_build_python(context)
        make_build_python(context)

    for host in HOSTS:
        if context.target in {"all", "hosts", host}:
            configure_host_python(context, host)
            make_host_python(context, host)


def clean(name):
    delete_glob(CROSS_BUILD_DIR / name)


def clean_targets(context):
    if context.target in {"all", "build"}:
        clean("build")
    for host in HOSTS:
        if context.target in {"all", "hosts", host}:
            clean(host)


# ---------------------------------------------------------------------------
# Packaging

def package_version(prefix_dir):
    patchlevel_glob = f"{prefix_dir}/include/python*/patchlevel.h"
    patchlevel_paths = glob(patchlevel_glob)
    if len(patchlevel_paths) != 1:
        sys.exit(f"{patchlevel_glob} matched {len(patchlevel_paths)} paths.")

    for line in open(patchlevel_paths[0]):
        if match := re.fullmatch(r'\s*#define\s+PY_VERSION\s+"(.+)"\s*', line):
            version = match[1]
            break
    else:
        sys.exit(f"Failed to find Python version in {patchlevel_paths[0]}.")

    if version.endswith("+"):
        version += datetime.now(timezone.utc).strftime("%Y%m%d.%H%M%S")
    return version


def package(context):
    """Create a tarball laid out like an OpenHarmony native module: headers
    in include/, and libraries in libs/<OHOS_ARCH>/, which is where hvigor
    picks up prebuilt .so files."""
    host_dir = subdir(context.host)
    prefix_dir = host_dir / "prefix"
    version = package_version(prefix_dir)
    arch = HOSTS[context.host]

    staging = host_dir / "package"
    delete_glob(staging)
    (staging / "libs" / arch).mkdir(parents=True)
    shutil.copytree(prefix_dir / "include", staging / "include",
                    ignore=shutil.ignore_patterns(
                        "bzlib.h", "ffi*.h", "lzma*", "mpdecimal.h",
                        "openssl", "sqlite3*.h", "zdict.h", "zstd*.h"))
    for lib in prefix_dir.glob("lib/libpython*.so"):
        shutil.copy2(lib, staging / "libs" / arch)
    stdlib = next(prefix_dir.glob("lib/python3.*"))
    shutil.copytree(stdlib, staging / "lib" / stdlib.name,
                    ignore=shutil.ignore_patterns(
                        "__pycache__", "test", "idlelib", "tkinter",
                        "turtledemo"))

    if not context.debug:
        strip = ohos_env(context.host)["STRIP"]
        for so in staging.rglob("*.so"):
            run([strip, "--strip-unneeded", so], log=False)

    dist_dir = subdir(context.host, "dist", create=True)
    out = shutil.make_archive(
        str(dist_dir / f"python-{version}-{context.host}"), "gztar", staging)
    print(f"Wrote {out}")


# ---------------------------------------------------------------------------
# Testbed

TESTBED_DIR = OHOS_DIR / "testbed"
BUNDLE_NAME = "org.python.testbed"


def deveco_tool(*parts):
    """Find a tool bundled with DevEco Studio, or on the PATH."""
    candidates = []
    if sdk := os.environ.get("OHOS_SDK_HOME"):
        candidates.append(Path(sdk, "toolchains", parts[-1]))
    deveco = Path(os.environ.get(
        "DEVECO_HOME", "/Applications/DevEco-Studio.app/Contents"))
    candidates += [
        deveco.joinpath(*parts),
        deveco / "sdk/default/openharmony/toolchains" / parts[-1],
    ]
    for path in candidates:
        if path.exists():
            return path
    if found := shutil.which(parts[-1]):
        return Path(found)
    sys.exit(f"Can't find {parts[-1]}: set DEVECO_HOME or OHOS_SDK_HOME")


def prepare_testbed(context):
    """Copy the host build of Python into the testbed project."""
    prefix_dir = subdir(context.host) / "prefix"
    arch = HOSTS[context.host]
    entry = TESTBED_DIR / "entry"

    # Native libraries, including the extension modules, go in libs/ARCH,
    # where hvigor packages and code-signs them.
    libs = entry / "libs" / arch
    delete_glob(entry / "libs")
    libs.mkdir(parents=True)
    for so in [*prefix_dir.glob("lib/libpython3*.so"),
               *prefix_dir.glob("lib/python3.*/lib-dynload/*.so")]:
        shutil.copy2(so, libs)

    include = entry / "src/main/cpp/include"
    delete_glob(include)
    shutil.copytree(next(prefix_dir.glob("include/python3.*")),
                    include / next(prefix_dir.glob("include/python3.*")).name)

    # The standard library and test suite are extracted from a zip resource
    # into the app's files directory on startup.
    rawfile = entry / "src/main/resources/rawfile"
    rawfile.mkdir(parents=True, exist_ok=True)
    # The headers and the config directory are included, as on Android,
    # because sysconfig and the test suite expect them.
    stdlib = next(prefix_dir.glob("lib/python3.*"))
    headers = next(prefix_dir.glob("include/python3.*"))
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir, "root")
        shutil.copytree(stdlib, root / "lib" / stdlib.name,
                        ignore=shutil.ignore_patterns(
                            "__pycache__", "idlelib", "tkinter",
                            "turtledemo"))
        shutil.copytree(headers, root / "include" / headers.name)
        archive = shutil.make_archive(
            str(Path(temp_dir, "python")), "zip", root)
        shutil.copy2(archive, rawfile / "python.zip")


def build_testbed(context):
    hvigorw = deveco_tool("tools", "hvigor", "bin", "hvigorw")
    env = os.environ.copy()
    deveco = hvigorw.parents[3]
    env.setdefault("DEVECO_SDK_HOME", str(deveco / "sdk"))
    env["PATH"] = os.pathsep.join(
        [str(deveco / "tools/node/bin"), str(deveco / "tools/ohpm/bin"),
         env["PATH"]])
    os.chdir(TESTBED_DIR)
    sign_testbed(env)
    run([deveco / "tools/ohpm/bin/ohpm", "install", "--all"], env=env)
    run([hvigorw, "--mode", "module", "-p", "module=entry@default",
         "-p", "product=default", "-p", "buildMode=debug",
         "assembleHap", "--no-daemon"], env=env)

    outputs = TESTBED_DIR / "entry/build/default/outputs/default"
    signed = outputs / "entry-default-signed.hap"
    if not signed.exists():
        sys.exit(f"The testbed was built, but not signed: see {outputs}.")
    return signed


def sign_testbed(env):
    """HarmonyOS only runs signed apps. If the testbed has no signing
    configuration yet, generate a debug one with `devecocli`, which requires
    `devecocli auth login` first. This writes the paths of the signing
    materials (stored under ~/.ohos/config) into build-profile.json5, so that
    change should not be committed."""
    profile = (TESTBED_DIR / "build-profile.json5").read_text()
    if not re.search(r"[\"']?signingConfigs[\"']?\s*:\s*\[\s*\]", profile):
        return
    devecocli = shutil.which("devecocli")
    if not devecocli:
        sys.exit(
            "The testbed must be signed. Install DevEco CLI (`devecocli`), "
            "run `devecocli auth login`, and run this command again; or sign "
            f"{TESTBED_DIR} in DevEco Studio.")
    run([devecocli, "signature", "generate"], env=env)


def run_testbed(context):
    prepare_testbed(context)
    if context.prepare_only:
        return
    hap = build_testbed(context)

    hdc = [deveco_tool("sdk", "default", "openharmony", "toolchains", "hdc")]
    if context.connected:
        hdc += ["-t", context.connected]

    run([*hdc, "uninstall", BUNDLE_NAME], check=False)
    run([*hdc, "install", hap])
    run([*hdc, "shell", "hilog", "-r"], check=False)

    args = context.args or ["-m", "test", "-W", "-uall"]
    # hdc passes the command through the device's shell, so encode the
    # arguments in a shell-safe form.
    encoded = base64.b64encode(json.dumps(args).encode()).decode()
    run([*hdc, "shell", "aa", "start", "-b", BUNDLE_NAME, "-a", "EntryAbility",
         "--ps", "args", encoded])

    # Stream the log until Python reports its exit code.
    tags = ("python.stdout", "python.stderr", "python.testbed",
            "native.stdout", "native.stderr")
    log = subprocess.Popen(
        [*hdc, "shell", "hilog", "-T", ",".join(tags)],
        stdout=subprocess.PIPE, encoding="utf-8", errors="backslashreplace")
    # If the app dies (e.g. it's killed by the OS), Python never reports an
    # exit code, so watch for that too.
    import threading
    app_died = threading.Event()

    def watch_app():
        import time
        # hdc commands occasionally fail transiently, so only conclude the app
        # has died after several consecutive checks fail to find it.
        misses = 0
        while log.poll() is None:
            time.sleep(10)
            pid = subprocess.run(
                [*hdc, "shell", "pidof", BUNDLE_NAME], capture_output=True,
                encoding="utf-8").stdout.strip()
            misses = 0 if pid.isdigit() else misses + 1
            if misses >= 3:
                app_died.set()
                log.terminate()
                return

    threading.Thread(target=watch_app, daemon=True).start()
    exit_code = None
    try:
        for line in log.stdout:
            print(line, end="")
            if match := re.search(r"python\.testbed.*exit code (-?\d+)", line) or \
                    re.search(r"^exit code (-?\d+)$", line.strip()):
                exit_code = int(match[1])
                break
    finally:
        log.terminate()
    if exit_code is None and app_died.is_set():
        sys.exit("The testbed app died without reporting an exit code. "
                 "See the device's fault logs.")
    sys.exit(exit_code if exit_code is not None else 1)


def print_env(context):
    for key, value in sorted(ohos_env(context.host).items()):
        print(f"export {key}={shlex.quote(value)}")


# ---------------------------------------------------------------------------

def parse_args():
    parser = argparse.ArgumentParser(prog=SCRIPT_NAME)
    parser.add_argument(
        "--cross-build-dir", type=Path,
        help="Path to the cross-build directory (default: %(default)s)",
        default=CROSS_BUILD_DIR)
    subcommands = parser.add_subparsers(dest="subcommand", required=True)

    build = subcommands.add_parser(
        "build", help="Run configure-build, make-build, configure-host and "
        "make-host")
    configure_build = subcommands.add_parser(
        "configure-build", help="Run `configure` for the build Python")
    subcommands.add_parser(
        "make-build", help="Run `make` for the build Python")
    deps = subcommands.add_parser(
        "build-deps", help="Build third-party libraries for HOST")
    configure_host = subcommands.add_parser(
        "configure-host", help="Run `configure` for OpenHarmony")
    make_host = subcommands.add_parser(
        "make-host", help="Run `make` for OpenHarmony")
    clean = subcommands.add_parser(
        "clean", help="Delete cross-build directories")
    package = subcommands.add_parser(
        "package", help="Make a release package")
    env = subcommands.add_parser(
        "env", help="Print environment variables for building for HOST")
    test = subcommands.add_parser(
        "test", help="Build the testbed app, install it on a device, and run "
        "Python in it")

    for subcommand in [build, configure_build, configure_host]:
        subcommand.add_argument(
            "--clean", action="store_true", default=False,
            help="Delete the relevant build directories first")

    for subcommand in [clean, build]:
        subcommand.add_argument(
            "target", nargs="?", default="all",
            choices=["all", "build", "hosts", *HOSTS],
            help="A host triplet, 'build' for the build platform only, "
            "'hosts' for all hosts, or 'all' (the default)")

    for subcommand in [deps, configure_host, make_host, package, env, test]:
        subcommand.add_argument(
            "host", metavar="HOST", choices=list(HOSTS),
            help="Host triplet: choices=[%(choices)s]")

    for subcommand in [build, deps, configure_host]:
        subcommand.add_argument(
            "--cache-dir", help="Directory to cache downloaded sources")

    for subcommand in [build, configure_build, configure_host]:
        subcommand.add_argument(
            "args", nargs="*", help="Extra arguments to pass to `configure`")

    for subcommand in [build, make_host]:
        subcommand.add_argument(
            "-v", "--verbose", action="store_true",
            help="Show the output of `make install`")

    test.add_argument(
        "--connected", metavar="SERIAL",
        help="Device to use, from `hdc list targets` (default: the only one)")
    test.add_argument(
        "--prepare-only", action="store_true",
        help="Only copy Python into the testbed project, e.g. to open it in "
        "DevEco Studio")
    test.add_argument(
        "args", nargs="*", help="Python command-line arguments. Separate "
        "them from this script's own arguments with `--`. The default is "
        "`-m test -W -uall`.")

    package.add_argument(
        "-g", action="store_true", default=False, dest="debug",
        help="Include debug information in package")

    return parser.parse_args()


def main():
    for stream in [sys.stdout, sys.stderr]:
        stream.reconfigure(line_buffering=True)

    context = parse_args()
    global CROSS_BUILD_DIR
    CROSS_BUILD_DIR = context.cross_build_dir.resolve()

    dispatch = {
        "configure-build": configure_build_python,
        "make-build": make_build_python,
        "build-deps": build_deps,
        "configure-host": configure_host_python,
        "make-host": make_host_python,
        "build": build_targets,
        "clean": clean_targets,
        "package": package,
        "env": print_env,
        "test": run_testbed,
    }
    try:
        dispatch[context.subcommand](context)
    except CalledProcessError as e:
        sys.exit(f"Command failed with exit status {e.returncode}: "
                 f"{join_command(e.cmd)}")


if __name__ == "__main__":
    main()
