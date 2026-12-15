FROM python:3.12.11-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HF_HOME=/cache/huggingface TOKENIZERS_PARALLELISM=false
COPY requirements-release.txt ./
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.7.1 \
 && pip install --no-cache-dir -r requirements-release.txt
COPY . .
CMD ["python","-m","tools.runtime","agent","8000"]
