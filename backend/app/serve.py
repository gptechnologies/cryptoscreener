"""Single-process production entrypoint with bounded local logs."""
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path

import uvicorn

if __name__ == '__main__':
    log_dir = Path(__file__).resolve().parents[1] / 'logs'
    log_dir.mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s %(levelname)s %(name)s %(message)s',
        handlers=[RotatingFileHandler(log_dir / 'scanner.log', maxBytes=5_000_000, backupCount=3)],
    )
    uvicorn.run('app.main:app', host='127.0.0.1', port=int(os.getenv('PORT', '8000')),
                workers=1, access_log=False, log_config=None, timeout_graceful_shutdown=5)
