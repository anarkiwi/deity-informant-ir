ARG PYTHON_VERSION=3.12
FROM rust:1-trixie AS rust
WORKDIR /ir
RUN rustup component add clippy rustfmt
COPY Cargo.toml Cargo.lock ./
RUN mkdir src && touch src/lib.rs && cargo fetch --locked
COPY src src
COPY examples examples
COPY tests tests
COPY docs docs
COPY README.md NOTICE LICENSE ./
RUN cargo fmt --all --check && cargo clippy --all-targets --locked -- -D warnings \
    && cargo test --locked && cargo build --locked --example roundtrip

FROM python:${PYTHON_VERSION}-slim-trixie AS base
FROM base AS build
WORKDIR /src
COPY pyproject.toml .
RUN python -m venv /venv \
    && python -c "import tomllib; p = tomllib.load(open('pyproject.toml', 'rb')); \
print(*p['build-system']['requires'], *p['project']['dependencies'], *p['project']['optional-dependencies']['dev'], sep='\\n')" > /requirements.txt \
    && /venv/bin/pip install --no-cache-dir -r /requirements.txt
COPY README.md LICENSE NOTICE MANIFEST.in ./
COPY docs docs
COPY deity_informant_ir deity_informant_ir
COPY tests tests
RUN /venv/bin/python -m build --no-isolation --outdir /dist \
    && /venv/bin/pip install --no-deps --force-reinstall /dist/*.whl

FROM base AS test
COPY --from=rust /ir/target/debug/examples/roundtrip /usr/local/bin/ir-roundtrip
ENV DI_IR_ROUNDTRIP=/usr/local/bin/ir-roundtrip
ENV PATH="/venv/bin:${PATH}" OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
COPY --from=build /venv /venv
COPY --from=build /dist /dist
WORKDIR /src
COPY pyproject.toml .
COPY deity_informant_ir deity_informant_ir
COPY tests tests
WORKDIR /checks
COPY pyproject.toml .
COPY tests tests
CMD ["pytest", "tests/", "-n", "auto", "--dist=worksteal", "--cov=deity_informant_ir", "--cov-fail-under=86"]
