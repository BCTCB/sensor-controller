"""Independent simulator process; the API creates and controls its scoped run."""

import argparse
import json
import signal
from threading import Event
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.db import get_engine
from backend.simulation import tick_run


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', required=True, type=UUID)
    parser.add_argument('--once', action='store_true', help='attempt one due batch and exit; paused/not-due runs write nothing')
    parser.add_argument('--max-batches', type=int, help='exit after this many committed batches')
    args = parser.parse_args(argv)
    if args.max_batches is not None and args.max_batches < 1:
        parser.error('--max-batches must be positive')
    stop = Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: stop.set())
    engine, batches = get_engine(), 0
    try:
        while not stop.is_set():
            try:
                with Session(engine) as db:
                    result = tick_run(db, str(args.run_id))
                    db.commit()
                if result['written'] or args.once:
                    print(json.dumps(dict(result, is_simulated=True)), flush=True)
                if result['written']:
                    batches += 1
                if args.once or (args.max_batches is not None and batches >= args.max_batches):
                    return 0
                stop.wait(0.25)
            except SQLAlchemyError:
                print(json.dumps({'status': 'failed', 'code': 'database_unavailable'}), flush=True)
                if args.once:
                    return 1
                stop.wait(5)
            except ValueError:
                print(json.dumps({'status': 'failed', 'code': 'simulation_configuration_error'}), flush=True)
                return 1
        return 0
    finally:
        engine.dispose()


if __name__ == '__main__':
    raise SystemExit(main())
