import json
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pandas as pd


@dataclass
class StepTiming:
    step: str
    start_ms: float
    duration_ms: float
    metadata: dict


@dataclass
class RequestPerfCollector:
    request_id: str
    request_wall: str
    _t0: float
    shape_type: str
    var: str
    n_timestamps: int
    steps: list = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    @classmethod
    def create(
        cls, shape_type: str = "", var: str = "", n_timestamps: int = 0
    ) -> "RequestPerfCollector":
        return cls(
            request_id=uuid4().hex,
            request_wall=datetime.now(UTC).isoformat(),
            _t0=time.perf_counter(),
            shape_type=shape_type,
            var=var,
            n_timestamps=n_timestamps,
        )

    def elapsed_ms(self) -> float:
        return (time.perf_counter() - self._t0) * 1000.0

    def add_step(self, step: StepTiming) -> None:
        with self._lock:
            self.steps.append(step)


@contextmanager
def timed_step(collector: RequestPerfCollector | None, step_name: str, **metadata):
    if collector is None:
        yield
        return
    start_ms = collector.elapsed_ms()
    t_start = time.perf_counter()
    try:
        yield
    finally:
        duration_ms = (time.perf_counter() - t_start) * 1000.0
        collector.add_step(
            StepTiming(
                step=step_name,
                start_ms=start_ms,
                duration_ms=duration_ms,
                metadata=metadata,
            )
        )


@asynccontextmanager
async def async_timed_step(collector: RequestPerfCollector | None, step_name: str, **metadata):
    if collector is None:
        yield
        return
    start_ms = collector.elapsed_ms()
    t_start = time.perf_counter()
    try:
        yield
    finally:
        duration_ms = (time.perf_counter() - t_start) * 1000.0
        collector.add_step(
            StepTiming(
                step=step_name,
                start_ms=start_ms,
                duration_ms=duration_ms,
                metadata=metadata,
            )
        )


def flush_to_jsonl(collector: RequestPerfCollector, path: Path) -> None:
    total_ms = collector.elapsed_ms()
    record = {
        "request_id": collector.request_id,
        "request_wall": collector.request_wall,
        "total_ms": round(total_ms, 3),
        "shape_type": collector.shape_type,
        "var": collector.var,
        "n_timestamps": collector.n_timestamps,
        "steps": [
            {
                "step": s.step,
                "start_ms": round(s.start_ms, 3),
                "duration_ms": round(s.duration_ms, 3),
                "metadata": s.metadata,
            }
            for s in collector.steps
        ],
    }
    path = Path(path)
    with open(path, "a") as f:
        f.write(json.dumps(record) + "\n")


def load_perf_log(path: Path):
    path = Path(path)
    records = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            req = json.loads(line)
            for step in req.get("steps", []):
                row = {
                    "request_id": req["request_id"],
                    "request_wall": req["request_wall"],
                    "total_ms": req["total_ms"],
                    "shape_type": req["shape_type"],
                    "var": req["var"],
                    "n_timestamps": req["n_timestamps"],
                    "step": step["step"],
                    "start_ms": step["start_ms"],
                    "duration_ms": step["duration_ms"],
                }
                row.update(step.get("metadata", {}))
                records.append(row)
    return pd.DataFrame(records)
