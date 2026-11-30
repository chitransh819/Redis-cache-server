FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY pyscale ./pyscale
RUN pip install --no-cache-dir '.[management]'
RUN mkdir -p /data && useradd --system --uid 10001 pyscale && chown -R pyscale:pyscale /app /data
USER pyscale
ENV PYTHONUNBUFFERED=1 PYSCALE_PASSWORD=
EXPOSE 6380 8000
CMD ["python", "-m", "pyscale.management", "--host", "0.0.0.0", "--tcp-host", "0.0.0.0", "--aof-path", "/data/pyscale.aof"]
