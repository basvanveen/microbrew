import time

# Difference between Unix epoch (1970-01-01) and MicroPython epoch (2000-01-01)
UNIX_EPOCH_OFFSET = 946684800


def uses_epoch_2000():
    """Return True when this runtime uses 2000-01-01 as epoch."""
    return time.gmtime(0)[0] == 2000


def unix_time():
    """Return current timestamp in Unix epoch seconds."""
    t = time.time()
    if uses_epoch_2000():
        return t + UNIX_EPOCH_OFFSET
    return t
