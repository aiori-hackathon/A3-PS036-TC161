#!/usr/bin/env python3
"""Submit a scoped SSM command and require successful execution, not just successful delivery."""
import argparse
import json
import subprocess
import time


def execute(instance: str, document: str, revision: str | None = None, timeout: int = 1800) -> dict:
    args = ["aws", "ssm", "send-command", "--instance-ids", instance, "--document-name", document]
    if revision:
        args += ["--parameters", json.dumps({"Revision": [revision]})]
    response = json.loads(subprocess.check_output([*args, "--output", "json"], text=True))
    command_id = response["Command"]["CommandId"]
    print(f"SSM command: {command_id}", flush=True)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        cp = subprocess.run(
            ["aws", "ssm", "get-command-invocation", "--command-id", command_id,
             "--instance-id", instance, "--output", "json"], capture_output=True, text=True,
        )
        if cp.returncode:
            if "InvocationDoesNotExist" not in cp.stderr:
                raise RuntimeError(cp.stderr)
        else:
            invocation = json.loads(cp.stdout)
            status = invocation["Status"]
            if status not in ("Pending", "InProgress", "Delayed", "Cancelling"):
                print(invocation.get("StandardOutputContent", ""))
                print(invocation.get("StandardErrorContent", ""))
                if status != "Success" or invocation["ResponseCode"] != 0:
                    raise RuntimeError(f"Node command {command_id} failed: {status}")
                return invocation
        time.sleep(5)
    raise TimeoutError(f"SSM command {command_id} did not complete in {timeout}s; inspect it before retrying")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--instance", required=True)
    parser.add_argument("--document", required=True)
    parser.add_argument("--revision")
    args = parser.parse_args()
    execute(args.instance, args.document, args.revision)
