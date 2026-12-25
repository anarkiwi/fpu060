FROM python:3.12-slim AS wheels
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip wheel --wheel-dir=/wheels -r requirements.txt

FROM python:3.12-slim AS runtime
WORKDIR /app
RUN --mount=type=bind,from=wheels,source=/wheels,target=/wheels pip install --no-cache-dir --no-index /wheels/*.whl
ENV PYTHONDONTWRITEBYTECODE=1

FROM debian:trixie-slim AS m68k
RUN apt-get update && apt-get install -y --no-install-recommends gcc-m68k-linux-gnu libc6-dev-m68k-cross python3-mpmath && rm -rf /var/lib/apt/lists/*
COPY softieee /src
RUN /src/build.sh /elf

FROM runtime AS hunks
COPY softieee/hunk.py .
COPY --from=m68k /elf /elf
RUN mkdir /dist && cp /elf/FastFPU*.elf /dist && for name in softieee.library:softieee driver:driver FastFPU:FastFPU FastFPU-rounding:FastFPU-rounding; do python hunk.py /elf/${name#*:}.elf /dist/${name%:*} || exit; done

FROM scratch AS dist
COPY --from=hunks /dist /

FROM runtime AS test
COPY requirements-test.txt .
RUN pip install --no-cache-dir -r requirements-test.txt
COPY . .
COPY --from=dist / /dist
ENV FPU060_BUILD=/dist
CMD ["sh", "-ec", "clang-format --dry-run --Werror softieee/*.c && black --check . && pylint softieee tests && pysayme check --behaviour && python -m pytest -n auto --dist=worksteal --cov=. --cov-fail-under=86"]
