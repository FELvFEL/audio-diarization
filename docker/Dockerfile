FROM python:3.11-slim-bookworm
ENV PYTHONUNBUFFERED=1 HF_HOME=/models PYANNOTE_METRICS_ENABLED=0
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libsndfile1 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.8.0 torchaudio==2.8.0
RUN pip install --no-cache-dir pyannote.audio==4.0.4 torchcodec==0.7.0 soundfile==0.13.1
WORKDIR /app
ENV HF_HUB_OFFLINE=1
COPY community-1 ./community-1
COPY api-requirements.txt .
RUN pip install --no-cache-dir -r api-requirements.txt
COPY diarize.py participation.py api.py .
EXPOSE 8000
ENTRYPOINT ["python", "/app/diarize.py"]
