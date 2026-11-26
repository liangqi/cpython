// Native part of the CPython testbed for OpenHarmony and HarmonyOS.

#include <Python.h>
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <glob.h>
#include <hilog/log.h>
#include <libgen.h>
#include <napi/native_api.h>
#include <pthread.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <sys/xattr.h>
#include <ucontext.h>
#include <unistd.h>

#define TAG "python.testbed"
#define LOG(level, ...) do { \
        char _buf[4000]; \
        snprintf(_buf, sizeof _buf, __VA_ARGS__); \
        OH_LOG_Print(LOG_APP, level, 0x0000, TAG, "%{public}s", _buf); \
    } while (0)

// --- Native stdio redirection ----------------------------------------------
// Python redirects sys.stdout and sys.stderr to HiLog itself, but redirecting
// the C-level streams as well helps to debug startup problems and crashes
// (e.g. faulthandler output).

typedef struct {
    int fd;
    LogLevel level;
    const char *tag;
    int pipe[2];
} StreamInfo;

static StreamInfo STREAMS[] = {
    {STDOUT_FILENO, LOG_INFO, "native.stdout", {-1, -1}},
    {STDERR_FILENO, LOG_WARN, "native.stderr", {-1, -1}},
};

static void *redirection_thread(void *arg) {
    StreamInfo *si = (StreamInfo *)arg;
    char buf[4000];
    ssize_t n;
    while ((n = read(si->pipe[0], buf, sizeof buf - 1)) > 0) {
        if (buf[n - 1] == '\n') {
            n--;
        }
        buf[n] = '\0';
        OH_LOG_Print(LOG_APP, si->level, 0x0000, si->tag, "%{public}s", buf);
    }
    return NULL;
}

static void redirect_stdio(void) {
    static int done = 0;
    if (done) {
        return;
    }
    done = 1;
    setvbuf(stdout, NULL, _IOLBF, 0);
    setvbuf(stderr, NULL, _IONBF, 0);
    for (size_t i = 0; i < sizeof STREAMS / sizeof STREAMS[0]; i++) {
        StreamInfo *si = &STREAMS[i];
        pthread_t thr;
        if (pipe(si->pipe) || dup2(si->pipe[1], si->fd) == -1 ||
            pthread_create(&thr, NULL, redirection_thread, si) ||
            pthread_detach(thr)) {
            LOG(LOG_ERROR, "failed to redirect fd %d: %s", si->fd, strerror(errno));
        }
    }
}

// --- Helpers ----------------------------------------------------------------

// The directory containing this library, which is where the HAP's native
// libraries are extracted.
static void native_lib_dir(char *out, size_t size) {
    Dl_info info;
    out[0] = '\0';
    if (dladdr((void *)native_lib_dir, &info) && info.dli_fname) {
        char tmp[PATH_MAX];
        snprintf(tmp, sizeof tmp, "%s", info.dli_fname);
        snprintf(out, size, "%s", dirname(tmp));
    }
}

static char *get_string(napi_env env, napi_value value) {
    size_t len = 0;
    napi_get_value_string_utf8(env, value, NULL, 0, &len);
    char *s = malloc(len + 1);
    napi_get_value_string_utf8(env, value, s, len + 1, &len);
    return s;
}

static const char *try_dlopen(const char *pattern, char *path, size_t size) {
    glob_t g;
    if (glob(pattern, 0, NULL, &g) != 0 || g.gl_pathc == 0) {
        snprintf(path, size, "%s", pattern);
        return "not found";
    }
    snprintf(path, size, "%s", g.gl_pathv[0]);
    globfree(&g);
    void *h = dlopen(path, RTLD_NOW);
    if (h == NULL) {
        return dlerror();
    }
    dlclose(h);
    return "OK";
}

// --- probe(home: string): string ---------------------------------------------

static napi_value Probe(napi_env env, napi_callback_info cbinfo) {
    size_t argc = 1;
    napi_value argv[1];
    napi_get_cb_info(env, cbinfo, &argc, argv, NULL, NULL);
    char *home = get_string(env, argv[0]);

    char libdir[PATH_MAX], pattern[PATH_MAX], path[PATH_MAX], result[4 * PATH_MAX];
    native_lib_dir(libdir, sizeof libdir);

    snprintf(pattern, sizeof pattern,
             "%s/lib/python3.*/lib-dynload/_json.*.so", home);
    const char *home_result = try_dlopen(pattern, path, sizeof path);
    char home_path[PATH_MAX];
    snprintf(home_path, sizeof home_path, "%s", path);

    snprintf(pattern, sizeof pattern, "%s/_json.*.so", libdir);
    const char *lib_result = try_dlopen(pattern, path, sizeof path);

    snprintf(result, sizeof result,
             "native lib dir=%s; dlopen from files dir (%s): %s; "
             "dlopen from native lib dir (%s): %s",
             libdir, home_path, home_result, path, lib_result);
    free(home);

    napi_value ret;
    napi_create_string_utf8(env, result, NAPI_AUTO_LENGTH, &ret);
    return ret;
}

// --- Signal routing -----------------------------------------------------------
// Python runs on its own thread, but many tests send a signal to their own
// process and expect it to be handled by that thread, either before os.kill()
// returns or by interrupting a blocking system call (e.g. test_io's
// test_signals). The kernel may deliver a process-directed signal to any
// thread which doesn't block it, so block the signals the tests use in all of
// the app's other threads.
//
// A thread's signal mask can only be changed by the thread itself, so this is
// done by a handler for a signal the app doesn't otherwise use, which edits
// the mask that is restored when it returns. Threads created later by those
// threads inherit their mask.

#define MASK_SIGNAL SIGURG
static const int TEST_SIGNALS[] = {
    SIGINT, SIGALRM, SIGUSR1, SIGUSR2, SIGVTALRM, SIGPROF,
};
static volatile sig_atomic_t masked_count;

static void add_test_signals(sigset_t *set) {
    for (size_t i = 0; i < sizeof TEST_SIGNALS / sizeof TEST_SIGNALS[0]; i++) {
        sigaddset(set, TEST_SIGNALS[i]);
    }
}

static void mask_handler(int sig, siginfo_t *info, void *context) {
    add_test_signals(&((ucontext_t *)context)->uc_sigmask);
    masked_count++;
}

static void direct_signals_to_this_thread(void) {
    sigset_t set;
    sigemptyset(&set);
    add_test_signals(&set);
    pthread_sigmask(SIG_UNBLOCK, &set, NULL);

    struct sigaction sa = {0}, old_sa;
    sa.sa_sigaction = mask_handler;
    sa.sa_flags = SA_SIGINFO | SA_RESTART;
    sigemptyset(&sa.sa_mask);
    if (sigaction(MASK_SIGNAL, &sa, &old_sa)) {
        LOG(LOG_ERROR, "sigaction: %s", strerror(errno));
        return;
    }

    pid_t pid = getpid(), self = gettid();
    int sent = 0;
    DIR *dir = opendir("/proc/self/task");
    if (dir == NULL) {
        LOG(LOG_ERROR, "opendir(/proc/self/task): %s", strerror(errno));
    } else {
        struct dirent *entry;
        while ((entry = readdir(dir)) != NULL) {
            pid_t tid = atoi(entry->d_name);
            if (tid > 0 && tid != self && syscall(SYS_tgkill, pid, tid, MASK_SIGNAL) == 0) {
                sent++;
            }
        }
        closedir(dir);
    }

    // Wait for the handlers to run. Threads which block MASK_SIGNAL won't run
    // it, so don't wait forever.
    for (int i = 0; i < 100 && masked_count < sent; i++) {
        usleep(10000);
    }
    sigaction(MASK_SIGNAL, &old_sa, NULL);
    LOG(LOG_INFO, "blocked test signals in %d of %d other threads",
        (int)masked_count, sent);
}

// --- run(home: string, args: string[]): number ------------------------------

typedef struct {
    char *home;
    int argc;
    char **argv;
} RunArgs;

static void *python_thread(void *arg) {
    RunArgs *ra = (RunArgs *)arg;
    PyStatus status;
    PyConfig config;

    // Extension modules are imported from the native library directory, where
    // the HAP's code-signed libraries are. This is put first on sys.path,
    // ahead of the copies in lib-dynload.
    char libdir[PATH_MAX];
    native_lib_dir(libdir, sizeof libdir);
    setenv("PYTHONPATH", libdir, 1);
    setenv("HOME", ra->home, 1);
    setenv("TMPDIR", ra->home, 1);
    if (chdir(ra->home)) {
        LOG(LOG_ERROR, "chdir(%s): %s", ra->home, strerror(errno));
    }

    // App data directories have a default POSIX ACL, which makes new files
    // and directories ignore the umask. Many tests assume the umask is
    // honored, so remove it from the directory where the tests create files.
    if (removexattr(ra->home, "system.posix_acl_default") && errno != ENODATA) {
        LOG(LOG_ERROR, "removexattr(%s): %s", ra->home, strerror(errno));
    }

    // The app framework installs its own SIGINT handler, and Python only
    // installs signal.default_int_handler if SIGINT has the default action.
    // Restore that, so tests of KeyboardInterrupt work as on other platforms.
    signal(SIGINT, SIG_DFL);
    direct_signals_to_this_thread();

    PyConfig_InitPythonConfig(&config);
    status = PyConfig_SetBytesArgv(&config, ra->argc, ra->argv);
    if (PyStatus_Exception(status)) {
        goto error;
    }
    status = PyConfig_SetBytesString(&config, &config.home, ra->home);
    if (PyStatus_Exception(status)) {
        goto error;
    }
    status = Py_InitializeFromConfig(&config);
    if (PyStatus_Exception(status)) {
        goto error;
    }
    PyConfig_Clear(&config);

    // Log the interpreter's view of its environment, to help debug startup.
    PyObject *main_dict = PyModule_GetDict(PyImport_AddModule("__main__"));
    PyObject *state = PyRun_String(
        "repr(dict(argv=__import__('sys').argv,"
        " executable=__import__('sys').executable,"
        " stdout=__import__('sys').stdout,"
        " cwd=__import__('os').getcwd(),"
        " path=__import__('sys').path))",
        Py_eval_input, main_dict, main_dict);
    if (state) {
        LOG(LOG_INFO, "state: %s", PyUnicode_AsUTF8(state));
        Py_DECREF(state);
    } else {
        PyErr_Print();
    }
    LOG(LOG_INFO, "exit code %d", Py_RunMain());
    return NULL;

error:
    LOG(LOG_ERROR, "initialization failed in %s: %s",
        status.func ? status.func : "?", status.err_msg ? status.err_msg : "?");
    PyConfig_Clear(&config);
    LOG(LOG_INFO, "exit code %d", status.exitcode ? status.exitcode : 1);
    return NULL;
}

static napi_value Run(napi_env env, napi_callback_info cbinfo) {
    size_t argc = 2;
    napi_value argv[2];
    napi_get_cb_info(env, cbinfo, &argc, argv, NULL, NULL);

    RunArgs *ra = calloc(1, sizeof *ra);
    ra->home = get_string(env, argv[0]);

    uint32_t n = 0;
    napi_get_array_length(env, argv[1], &n);
    ra->argc = (int)n + 1;
    ra->argv = calloc(ra->argc + 1, sizeof(char *));
    ra->argv[0] = strdup("python");
    for (uint32_t i = 0; i < n; i++) {
        napi_value item;
        napi_get_element(env, argv[1], i, &item);
        ra->argv[i + 1] = get_string(env, item);
    }

    redirect_stdio();

    // Run Python on its own thread with a large stack, so the UI thread is
    // not blocked (which would get the app killed by the freeze detector).
    pthread_attr_t attr;
    pthread_attr_init(&attr);
    pthread_attr_setstacksize(&attr, 16 * 1024 * 1024);
    pthread_t thread;
    int rc = pthread_create(&thread, &attr, python_thread, ra);
    pthread_attr_destroy(&attr);
    if (rc == 0) {
        pthread_detach(thread);
    }

    napi_value ret;
    napi_create_int32(env, rc, &ret);
    return ret;
}

// --- Module registration ----------------------------------------------------

static napi_value Init(napi_env env, napi_value exports) {
    napi_property_descriptor desc[] = {
        {"probe", NULL, Probe, NULL, NULL, NULL, napi_default, NULL},
        {"run", NULL, Run, NULL, NULL, NULL, napi_default, NULL},
    };
    napi_define_properties(env, exports, sizeof desc / sizeof desc[0], desc);
    return exports;
}

static napi_module testbed_module = {
    .nm_version = 1,
    .nm_flags = 0,
    .nm_filename = NULL,
    .nm_register_func = Init,
    .nm_modname = "testbed",
    .nm_priv = NULL,
    .reserved = {0},
};

__attribute__((constructor)) static void RegisterTestbedModule(void) {
    napi_module_register(&testbed_module);
}
