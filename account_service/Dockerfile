FROM python:3.12-slim

WORKDIR /service

# Install dependencies first so code changes don't bust this layer.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

EXPOSE 8001

# --no-access-log: our JSON middleware emits the access log lines.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8001", "--no-access-log"]
