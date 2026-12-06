import faulthandler
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from foxharness import worker

from foxharness import agent
from foxharness.providers import ProviderResponse


class Scripted:
    def __init__(self):
        self.calls = 0

    def generate(self, history, tools, system_prompt):
        self.calls += 1
        print("noise from agent code")
        os.write(1, b"raw noise on file descriptor 1\n")
        if os.environ.get("SCRIPT_SHOWS_HISTORY"):
            return ProviderResponse(text=f"saw {len(history)} turns, last: {history[-1].text}", tool_calls=[])
        return ProviderResponse(text=f"reply {self.calls}: {history[-1].text}", tool_calls=[])


model = Scripted()
agent.get_provider = lambda key: model

if __name__ == "__main__":
    faulthandler.dump_traceback_later(25)
    sys.exit(worker.main())
