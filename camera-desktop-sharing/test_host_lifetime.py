"""A host that is ended from outside leaves nothing running."""
import os
from pathlib import Path
import subprocess
import sys
import textwrap
import time
import unittest

CHILD = '''
import subprocess, sys, threading, time
import host_lifetime
stop = threading.Event()
host_lifetime.bind(stop, print)
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
print(child.pid, flush=True)
while not stop.is_set():
    time.sleep(.05)
child.terminate(); child.wait()
'''


def running(pid):
    if os.name == 'nt':
        out = subprocess.run(['tasklist', '/FI', f'PID eq {pid}', '/NH'], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


class Lifetime(unittest.TestCase):
    def test_forced_end_takes_children_with_it(self):
        host = subprocess.Popen([sys.executable, '-c', textwrap.dedent(CHILD)], stdout=subprocess.PIPE, text=True,
                                cwd=Path(__file__).parent)
        pid = int(host.stdout.readline())
        self.assertTrue(running(pid))
        host.terminate()                # TerminateProcess on Windows, SIGTERM on Linux
        host.wait(10)
        host.stdout.close()
        deadline = time.monotonic() + 5
        while running(pid) and time.monotonic() < deadline:
            time.sleep(.1)
        self.assertFalse(running(pid))


if __name__ == '__main__':
    unittest.main()
