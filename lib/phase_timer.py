"""Log how long each phase of a CAM job takes, so slow jobs can be traced."""

import os
import tempfile
import time

TIMING_LOG = os.path.join(tempfile.gettempdir(), "autocam_timing.log")


class PhaseTimer:
    def __init__(self, job, path=TIMING_LOG, clock=time.monotonic):
        self.job, self.path, self.clock = job, path, clock
        self.start = self.last = clock()
        self.phases = []

    def mark(self, phase):
        """Record the time since the previous mark under this phase's name."""
        now = self.clock()
        self.phases.append((phase, now - self.last))
        self.last = now
        self._write(f"{self.job} {phase}: {self.phases[-1][1]:.1f}s")

    def finish(self):
        self._write(f"{self.job} total: {self.clock() - self.start:.1f}s")

    def _write(self, line):
        try:
            with open(self.path, "a", encoding="utf8") as stream:
                stream.write(line + "\n")
        except OSError:
            pass  # timing is diagnostic only; never fail a job over it
