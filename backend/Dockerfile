# 1. Immagine base con Python
FROM python:3.12-slim

# 2. Imposta la directory di lavoro
WORKDIR /app

# 3. Copia i file di requirements e installa le dipendenze
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 4. Copia il resto del codice dell'applicazione
COPY app/ ./app/

# 5. Espone la porta su cui l'applicazione ascolterà\
EXPOSE 8000

# 6. Comando per avviare l'applicazione
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
