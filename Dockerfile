FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends libreoffice poppler-utils libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*
WORKDIR /opt/xuzhi
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY rag_yupei ./rag_yupei
RUN pip install --no-cache-dir ./rag_yupei
COPY xu-zhi-upload ./xu-zhi-upload
COPY start.py ./
ENV HOME=/opt/xuzhi UPLOAD_HOST=0.0.0.0
CMD ["python","start.py"]
