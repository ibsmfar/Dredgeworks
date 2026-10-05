"""Wait for the active preflight, then launch the authorized training once."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import time


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--preflight-pid',required=True,type=int)
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[2]
    output=root/'alpha/generated/multicoin_100_50_50_run_v1'
    output.mkdir(exist_ok=True)
    with (output/'continuation.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        while True:
            try: os.kill(args.preflight_pid,0)
            except ProcessLookupError: break
            time.sleep(10)
        status=json.loads((root/'alpha/generated/multicoin_100_50_50_preflight_v2/status.json').read_text())
        if status['status']!='passed':
            raise RuntimeError('Preflight needs triage; heartbeat will inspect. Training not started.')
        subprocess.run([sys.executable,'-m','alpha.gru.run_multicoin','--execute-training'],cwd=root,check=True)


if __name__=='__main__': main()
