# Playwright's image ships Chromium + fonts, which the card renderer needs.
FROM mcr.microsoft.com/playwright/python:v1.63.0-noble
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY cerberus ./cerberus
ENV PYTHONUNBUFFERED=1 DATA_DIR=/var/data
CMD ["python", "-m", "cerberus.main", "bot"]
