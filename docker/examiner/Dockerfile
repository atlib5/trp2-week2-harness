FROM python:3.13-slim

WORKDIR /app

RUN pip install --no-cache-dir fastapi==0.168.0 "uvicorn[standard]==0.57.0"

COPY examiner_app.py /app/examiner_app.py

EXPOSE 8200

CMD ["uvicorn", "examiner_app:app", "--host", "0.0.0.0", "--port", "8200"]
