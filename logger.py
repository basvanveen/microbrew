class LogBuffer:
    def __init__(self, max_size=2048):
        self.buffer = ''
        self.max_size = max_size

    def write(self, s):
        if not s:
            return

        # Never try to append chunks larger than the full buffer.
        if len(s) > self.max_size:
            s = s[-self.max_size:]

        try:
            new_len = len(self.buffer) + len(s)
            if new_len > self.max_size:
                overflow = new_len - self.max_size
                self.buffer = self.buffer[overflow:]
            self.buffer += s
        except MemoryError:
            # Fail-safe: keep only a small tail and never crash caller.
            keep = self.max_size // 2
            self.buffer = s[-keep:]

    def get_logs(self):
        return self.buffer

log_buffer = LogBuffer()

# Patch print to also write to log_buffer
import builtins
original_print = print
def log_print(*args, **kwargs):
    s = ' '.join(str(a) for a in args)
    try:
        log_buffer.write(s + '\n')
    except MemoryError:
        # Never let logging break application flow.
        pass
    original_print(*args, **kwargs)
builtins.print = log_print