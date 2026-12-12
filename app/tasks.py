"""Celery worker + beat. Enabled by setting REDIS_URL.

  celery -A app.tasks worker -B --loglevel=info
"""
import os

from celery import Celery

from . import config
from .pipeline import run_scouts

celery = Celery("scouting", broker=os.getenv("REDIS_URL", "redis://localhost:6379/0"),
                backend=os.getenv("REDIS_URL", "redis://localhost:6379/0"))
if config.INTERVAL_MIN > 0:
    celery.conf.beat_schedule = {"scout": {"task": "scouting.run_scouts",
                                           "schedule": config.INTERVAL_MIN * 60.0}}


@celery.task(name="scouting.run_scouts")
def run_scouts_task(only=None, categories=None):
    return run_scouts(only, categories)
