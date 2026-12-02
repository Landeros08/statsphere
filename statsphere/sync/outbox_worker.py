import argparse
import sys
import time

from statsphere.replay import finalizer
from statsphere.services import accounts, predictions, social
from statsphere.sync import outbox

HANDLER_MODULES = [finalizer, accounts, predictions, social]


def main() -> int:
    parser = argparse.ArgumentParser(description="Retry the cross-database writes waiting in sync_outbox.")
    parser.add_argument("--once", action="store_true", help="process the queue one time and exit")
    parser.add_argument("--interval", type=int, default=30, help="seconds between runs")
    args = parser.parse_args()
    while True:
        result = outbox.process_pending()
        print(f"sync_outbox: {result['done']} done, {result['failed']} failed", flush=True)
        if args.once:
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    sys.exit(main())
