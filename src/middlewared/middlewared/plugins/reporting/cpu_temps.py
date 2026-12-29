from __future__ import annotations

from truenas_pymetrics.collectors import Options

from middlewared.plugins.metrics.sources import LiveReader

__all__ = ("cpu_temperatures",)


def cpu_temperatures() -> dict[str, float]:
    """Return the temperature of each CPU thread and of the whole CPU. A virtual machine has none."""
    reader = LiveReader("cpu_temperature", Options())
    try:
        samples = reader.read().samples
    finally:
        reader.close()
    return {key: value / 1000 for key, sample in samples.items() if (value := sample.values[0]) is not None}
