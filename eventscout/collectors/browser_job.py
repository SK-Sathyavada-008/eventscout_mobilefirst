"""Keep a stalled browser from blocking later sources in the scheduled run."""
import json
import os
import signal
import subprocess
import sys


def bounded_collect(source, max_pages, timeout=65):
    fields = ("name", "url", "event_list_url", "base_url", "configuration")
    payload = json.dumps([{k: source.get(k) for k in fields}, max_pages], default=str)
    process = subprocess.Popen(
        [sys.executable, "-m", "eventscout.collectors.browser_job"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf8",
        start_new_session=os.name == "posix",
    )
    try:
        output, _ = process.communicate(payload, timeout=timeout)
    except subprocess.TimeoutExpired:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
        process.communicate()
        raise TimeoutError("Browser collector exceeded its time budget")
    if process.returncode:
        raise RuntimeError("Browser collection failed")
    return json.loads(output)


if __name__ == "__main__":
    from eventscout.collectors.playwright_collector import PlaywrightCollector
    config, pages = json.load(sys.stdin)
    print(json.dumps(PlaywrightCollector(config).collect(max_pages=pages)))
