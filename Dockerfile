# The public demo: dashboard + worker + headless Chromium + the built-in fake shop site.
#   docker build -t lead-scout . && docker run -p 7860:7860 lead-scout   then open http://localhost:7860
FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends chromium chromium-driver fonts-dejavu-core \
 && rm -rf /var/lib/apt/lists/*

ENV CHROME_BIN=/usr/bin/chromium \
    CHROMEDRIVER=/usr/bin/chromedriver \
    LEADSCOUT_CONFIG=/app/config.demo.yaml \
    PYTHONUNBUFFERED=1

RUN useradd -m -u 1000 user
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --chown=user . .
USER user

EXPOSE 7860
CMD ["python", "-m", "leadscout.server"]
