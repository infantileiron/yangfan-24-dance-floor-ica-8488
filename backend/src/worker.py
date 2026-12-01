import logging
import time
from pathlib import Path

from redis.exceptions import RedisError

from src.config.settings import redis
from src.services.executor import claim, execute
from src.services.runs import WAKE_KEY
from src.services.scene_executor import claim as claim_scene
from src.services.scene_executor import execute as execute_scene
from src.services.scenes import WAKE_KEY as SCENE_WAKE_KEY

HEARTBEAT = Path("/tmp/worker-heartbeat")


def work():
    logging.basicConfig(level=logging.INFO)
    while True:
        try:
            # 两类任务各自带租约与重试上限；任一队列都可在中断后按单续跑。
            scene_job = claim_scene()
            if scene_job is not None:
                HEARTBEAT.touch()
                execute_scene(scene_job)
                continue
            job = claim()
            HEARTBEAT.touch()
            if job:
                execute(job)
            else:
                try:
                    redis.brpop([WAKE_KEY, SCENE_WAKE_KEY], timeout=1)
                except RedisError:
                    time.sleep(1)
        except Exception:
            logging.exception("Worker loop error")
            time.sleep(2)


if __name__ == "__main__":
    work()
