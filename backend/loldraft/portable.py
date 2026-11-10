"""Data-only model format for the player app. Never deserialize a pickle here."""
from __future__ import annotations

from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated, Literal

import numpy as np
from pydantic import BaseModel, Field, FiniteFloat, PositiveInt, model_validator

from .config import REGIONS, WINDOW_DAYS, now_ts
from .features import HASHER, SCHEMA_VERSION


class CalibrationBin(BaseModel):
    lower: FiniteFloat
    upper: FiniteFloat
    count: PositiveInt
    predicted: FiniteFloat
    observed: FiniteFloat
    interval: tuple[FiniteFloat, FiniteFloat]


class Metrics(BaseModel):
    brier: FiniteFloat
    log_loss: FiniteFloat
    ece: FiniteFloat
    matches: PositiveInt
    calibration: list[CalibrationBin] = Field(max_length=10)


class Comparison(BaseModel):
    model: Metrics
    baseline: Metrics


class Split(BaseModel):
    training: PositiveInt
    calibration: PositiveInt
    test: PositiveInt


class Report(BaseModel):
    groups: dict[Literal["0", "2", "4", "6", "8", "10"], Comparison]
    split: Split
    baseline_blue_win_rate: FiniteFloat
    validation_warning: bool


class Metadata(BaseModel):
    version: str = Field(pattern=r"^[0-9a-f]{12}$")
    feature_schema: int = Field(alias="schema")
    trained_at: PositiveInt
    oldest: PositiveInt
    newest: PositiveInt
    expires_at: PositiveInt
    matches: PositiveInt
    region: str
    queue: Literal[420, 440]
    patches: dict[str, PositiveInt]
    patch_weights: dict[str, Annotated[FiniteFloat, Field(gt=0)]]
    synthetic: Literal[False]
    report: Report

    @model_validator(mode="after")
    def check_inference_scope(self):
        if self.feature_schema != SCHEMA_VERSION or self.region not in REGIONS:
            raise ValueError("Unsupported model feature schema or region")
        if set(self.report.groups) != {"0", "2", "4", "6", "8", "10"}:
            raise ValueError("Missing evaluation groups")
        if not self.patches or self.patches.keys() != self.patch_weights.keys():
            raise ValueError("Missing patch coverage")
        if not self.oldest <= self.newest <= self.trained_at or self.expires_at != self.oldest + WINDOW_DAYS * 86400:
            raise ValueError("Invalid model dates")
        return self


class PortableModel(BaseModel):
    format: Literal["league-draft-lab-model-v1"]
    metadata: Metadata
    coefficients: list[FiniteFloat] = Field(min_length=HASHER.n_features, max_length=HASHER.n_features)
    intercept: FiniteFloat
    calibration_scale: FiniteFloat
    calibration_intercept: FiniteFloat
    supported: set[str]
    champion_support: dict[int, PositiveInt]
    pairs: dict[str, tuple[int, PositiveInt]]
    baseline: FiniteFloat
    patch_baselines: dict[str, FiniteFloat]


def read_portable_model(path: Path):
    with path.open("rb") as stream:
        content = stream.read(32 * 1024 * 1024 + 1)
    if len(content) > 32 * 1024 * 1024:
        raise ValueError("Model file is too large")
    return PortableModel.model_validate_json(content)


def load_portable_model(path: Path):
    model = read_portable_model(path)
    artifact = model.model_dump(by_alias=True, exclude={"format", "coefficients", "intercept", "calibration_scale",
                                         "calibration_intercept"})
    artifact["weights"] = (np.asarray(model.coefficients), model.intercept,
                           model.calibration_scale, model.calibration_intercept)
    return artifact


def export_portable_model(artifact, path: Path):
    if artifact["metadata"]["expires_at"] <= now_ts():
        raise ValueError("Retrain before exporting an expired model")
    estimator, calibrator = artifact["estimator"], artifact["calibrator"]
    model = PortableModel.model_validate({
        "format": "league-draft-lab-model-v1",
        "metadata": artifact["metadata"],
        "coefficients": estimator.coef_[0].tolist(),
        "intercept": estimator.intercept_[0],
        "calibration_scale": calibrator.coef_[0, 0],
        "calibration_intercept": calibrator.intercept_[0],
        "supported": artifact["supported"],
        "champion_support": artifact["champion_support"],
        "pairs": {key: pair for key, pair in artifact["pairs"].items() if pair[1] >= 100},
        "baseline": artifact["baseline"],
        "patch_baselines": artifact["patch_baselines"],
    })
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(model.model_dump_json(by_alias=True))
            stream.close()
            temporary.replace(path)
        finally:
            stream.close()
            temporary.unlink(missing_ok=True)
    return model.metadata.version
