/** Report whether extension modules can be loaded from `home` and from the
 * HAP's native library directory. */
export const probe: (home: string) => string;

/** Start Python on a background thread with the given home directory and
 * command-line arguments. Returns 0 if the thread was started. Python's exit
 * status is written to HiLog as "python.testbed: exit code N". */
export const run: (home: string, args: string[]) => number;
