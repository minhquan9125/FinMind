# Match the documented runtime; archive link checks use Path.is_junction (3.12).
FROM python:3.12-slim

ENV TZ=Asia/Ho_Chi_Minh
WORKDIR /app

# Build deps for pypdf/sentence-transformers native wheels are not needed on
# most platforms. Keep curl for the healthcheck and DejaVu for Vietnamese PDF exports.
RUN apt-get update && apt-get install -y --no-install-recommends curl fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src ./src
COPY scripts ./scripts

EXPOSE 8000

CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000"]
