FROM python:3.13-alpine AS build
WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip wheel --no-cache-dir --no-deps --wheel-dir /wheels .

FROM python:3.13-alpine
COPY --from=build /wheels /wheels
RUN pip install --no-cache-dir --no-index /wheels/*.whl \
    && rm -rf /wheels \
    && adduser -D -u 1000 hookreel \
    && install -d -o hookreel -g hookreel /data
ENV HOOKREEL_DB=/data/hookreel.db \
    PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 4040
USER hookreel
# Python handles SIGINT as Ctrl+C; as PID 1 it would ignore the default SIGTERM.
STOPSIGNAL SIGINT
ENTRYPOINT ["hookreel"]
