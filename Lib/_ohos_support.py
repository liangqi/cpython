"""Support for running Python embedded in an OpenHarmony / HarmonyOS app.

When Python is embedded in an app, the C-level stdout and stderr are not
connected to anything the developer can see. So, as on Android, sys.stdout and
sys.stderr are redirected to the system log (HiLog), where they can be read
with `hdc hilog` or in DevEco Studio's Log window.
"""

import io
import sys

# threading is imported lazily, so that it is only imported at startup when
# Python is actually embedded in an app.

# HiLog truncates a single message at 4096 bytes, including its formatting
# overhead, so leave some headroom.
MAX_BYTES_PER_WRITE = 4000

# UTF-8 uses a maximum of 4 bytes per character, so limiting text writes to
# this size ensures that we never exceed MAX_BYTES_PER_WRITE.
MAX_CHARS_PER_WRITE = MAX_BYTES_PER_WRITE // 4


def init_streams(ohos_log_write, stdout_level, stderr_level):
    if sys.executable:
        return  # Not embedded in an app.

    global RLock
    from threading import RLock

    sys.stdout = TextLogStream(
        ohos_log_write, stdout_level, "python.stdout", sys.stdout)
    sys.stderr = TextLogStream(
        ohos_log_write, stderr_level, "python.stderr", sys.stderr)


class TextLogStream(io.TextIOWrapper):
    def __init__(self, log_write, level, tag, original=None, **kwargs):
        # Respect the -u option.
        if original:
            kwargs.setdefault("write_through", original.write_through)
            fileno = original.fileno()
        else:
            fileno = None

        # In the context of a system log, readability is more important than
        # reversibility.
        kwargs.setdefault("encoding", "UTF-8")
        kwargs.setdefault("errors", "backslashreplace")

        super().__init__(
            BinaryLogStream(log_write, level, tag, fileno), **kwargs)
        self._lock = RLock()
        self._pending = ""

    def __repr__(self):
        return f"<TextLogStream {self.buffer.tag!r}>"

    def write(self, s):
        if not isinstance(s, str):
            raise TypeError(
                f"write() argument must be str, not {type(s).__name__}")

        # In case `s` is a str subclass that writes itself to stdout or stderr
        # when we call its methods, convert it to an actual str.
        s = str.__str__(s)

        # Emit one log message per line. An incomplete line is held back until
        # it is completed or flushed, because print() writes its arguments,
        # separators and line ending separately.
        with self._lock:
            lines = (self._pending + s).splitlines(keepends=True)
            self._pending = ""
            if lines and not lines[-1].endswith(("\n", "\r")):
                self._pending = lines.pop()
                if len(self._pending) >= MAX_CHARS_PER_WRITE:
                    lines.append(self._pending)
                    self._pending = ""
            for line in lines:
                self._write_line(line)
            if self.write_through or self.line_buffering:
                self.flush()
        return len(s)

    def _write_line(self, line):
        while line:
            chunk = line[:MAX_CHARS_PER_WRITE]
            line = line[MAX_CHARS_PER_WRITE:]
            self.buffer.write(chunk.encode(self.encoding, self.errors))

    # TextIOWrapper's own buffer would combine lines, so it is bypassed, and
    # flushing only needs to emit any incomplete line.
    def flush(self):
        with self._lock:
            pending, self._pending = self._pending, ""
            self._write_line(pending)


class BinaryLogStream(io.RawIOBase):
    def __init__(self, log_write, level, tag, fileno=None):
        self.log_write = log_write
        self.level = level
        self.tag = tag
        self._fileno = fileno
        self._lock = RLock()

    def __repr__(self):
        return f"<BinaryLogStream {self.tag!r}>"

    def writable(self):
        return True

    def write(self, b):
        if type(b) is not bytes:
            try:
                b = bytes(memoryview(b))
            except TypeError:
                raise TypeError(
                    f"write() argument must be bytes-like, not {type(b).__name__}"
                ) from None

        # Writing an empty string to the stream should have no effect.
        if b:
            # Null bytes would truncate the message, so encode them using
            # "modified UTF-8".
            message = b.replace(b"\x00", b"\xc0\x80").removesuffix(b"\n")
            with self._lock:
                for start in range(0, max(len(message), 1), MAX_BYTES_PER_WRITE):
                    self.log_write(
                        self.level, self.tag,
                        message[start:start + MAX_BYTES_PER_WRITE])
        return len(b)

    # This is needed by the test suite --timeout option, which uses faulthandler.
    def fileno(self):
        if self._fileno is None:
            raise io.UnsupportedOperation("fileno")
        return self._fileno
