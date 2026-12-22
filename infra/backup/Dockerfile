FROM postgres:15
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 restic ca-certificates \
 && rm -rf /var/lib/apt/lists/*
COPY yfw_backup.py yfw_restore.py /opt/yfw/
ENV RESTIC_CACHE_DIR=/state/cache
ENTRYPOINT ["python3", "/opt/yfw/yfw_backup.py"]
CMD ["schedule"]
