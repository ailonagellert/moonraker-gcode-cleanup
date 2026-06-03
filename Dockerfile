FROM python:3.13-slim

LABEL org.opencontainers.image.title="Moonraker G-code Cleanup"
LABEL org.opencontainers.image.description="Deduplicate and archive stale gcode files from Klipper/Moonraker printers"
LABEL org.opencontainers.image.url="https://github.com/ailonagellert/moonraker-gcode-cleanup"

WORKDIR /app

COPY cleanup.py .

# No extra deps needed — stdlib only
RUN mkdir -p /archive && chmod +x cleanup.py

VOLUME ["/archive"]

ENTRYPOINT ["python3", "/app/cleanup.py"]
CMD []
