"""Device ratings and minimum mission requirements in the same physical units."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

if TYPE_CHECKING:
    from src.domain.models import UAV, Task

ModelName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)
]
SCALES = {
    "rgb_mp": 48,
    "thermal_width_px": 640,
    "lidar_points_per_s": 300000,
    "multispectral_bands": 6,
    "rtk": 1,
}


class Sensors(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    rgb_mp: float = Field(default=0, ge=0, le=10000)
    thermal_width_px: int = Field(default=0, ge=0, le=100000)
    lidar_points_per_s: int = Field(default=0, ge=0, le=10**10)
    multispectral_bands: int = Field(default=0, ge=0, le=10000)
    rtk: bool = False

    def vector(self) -> list[float]:
        return [min(2.0, getattr(self, k) / scale) for k, scale in SCALES.items()]


class Equipment(BaseModel):
    airframe_model: ModelName | None = None
    sensors: Sensors = Field(default_factory=Sensors)


def mismatches(uav: UAV, task: Task) -> list[str]:
    reasons = []
    if task.allowed_models and uav.airframe_model not in task.allowed_models:
        reasons.append("MODEL_NOT_ALLOWED")
    for key in SCALES:
        if getattr(uav.sensors, key) < getattr(task.required_sensors, key):
            reasons.append("SENSOR_INSUFFICIENT_" + key.upper())
    return reasons


def sensor_margin(uav: UAV, task: Task) -> float:
    """Minimum relative headroom for required continuous ratings, capped at 100%."""
    ratios = [
        getattr(uav.sensors, key) / getattr(task.required_sensors, key) - 1
        for key in SCALES
        if key != "rtk" and getattr(task.required_sensors, key)
    ]
    return min([1.0, *ratios])
