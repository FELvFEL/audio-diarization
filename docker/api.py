from pathlib import Path
from importlib.resources import files
import shutil
import subprocess
import tempfile
from threading import Lock
from typing import Annotated

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator

from diarize import diarize
from participation import calculate


app = FastAPI(title="Диаризация и участие в дискуссии", version="1.0", docs_url=None, redoc_url=None)
app.mount("/swagger-assets", StaticFiles(directory=str(files("swagger_ui") / "static")), name="swagger-assets")
model_lock = Lock()

Minimum = Annotated[float, Query(ge=0, allow_inf_nan=False, description="Минимальная длина сегмента для подсчёта выступлений, мс. 0 отключает фильтр.")]
Gap = Annotated[float, Query(ge=0, allow_inf_nan=False, description="Максимальная пауза для объединения сегментов в выступление, с.")]
SpeakerCount = Annotated[int | None, Query(ge=1, description="Известное число участников. По умолчанию определяется автоматически.")]
Audio = Annotated[UploadFile, File(description="Аудиозапись, например WAV, MP3, M4A или FLAC.")]


class Segment(BaseModel):
    start: FiniteFloat
    end: FiniteFloat
    speaker: str = Field(min_length=1)

    @model_validator(mode="after")
    def check_interval(self):
        if self.end < self.start:
            raise ValueError("end должно быть больше или равно start")
        return self


class Diarization(BaseModel):
    model_config = ConfigDict(json_schema_extra={"example": {
        "audio_file": "meeting.wav", "duration_seconds": 5.0,
        "segments": [{"start": 0.2, "end": 1.5, "speaker": "SPEAKER_00"}],
    }})
    audio_file: str
    segments: list[Segment]
    duration_seconds: Annotated[FiniteFloat, Field(gt=0, description="Полная длительность аудио в секундах, включая паузы.")]


@app.get("/docs", include_in_schema=False)
def swagger():
    return get_swagger_ui_html(
        openapi_url="/openapi.json", title="Диаризация — Swagger UI",
        swagger_js_url="/swagger-assets/swagger-ui-bundle.js",
        swagger_css_url="/swagger-assets/swagger-ui.css",
        swagger_favicon_url="/swagger-assets/favicon-32x32.png",
    )


def process_upload(audio, num_speakers):
    name = Path((audio.filename or "audio").replace("\\", "/")).name
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "upload"
        with path.open("wb") as stream:
            shutil.copyfileobj(audio.file, stream)
        try:
            with model_lock:
                segments, duration = diarize(path, num_speakers, uploaded=True)
        except (subprocess.CalledProcessError, ValueError) as exc:
            raise HTTPException(422, "Не удалось обработать аудиодорожку.") from exc
    return {"audio_file": name, "segments": segments, "duration_seconds": duration}


@app.post("/diarize", response_model=Diarization, summary="Диаризация аудиозаписи")
def diarization(audio: Audio, num_speakers: SpeakerCount = None):
    return process_upload(audio, num_speakers)


@app.post("/postprocess", summary="Показатели участия по готовой диаризации")
def postprocess(data: Diarization, min_segment_ms: Minimum = 175, turn_gap_seconds: Gap = 1.25):
    try:
        return calculate(data.model_dump(), data.duration_seconds, turn_gap_seconds, min_segment_ms=min_segment_ms)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/analyze", summary="Диаризация аудиозаписи и расчёт показателей участия")
def analyze(audio: Audio, min_segment_ms: Minimum = 175, turn_gap_seconds: Gap = 1.25,
            num_speakers: SpeakerCount = None):
    data = process_upload(audio, num_speakers)
    report = calculate(data, data["duration_seconds"], turn_gap_seconds, min_segment_ms=min_segment_ms)
    return {"diarization": data, "participation": report}
