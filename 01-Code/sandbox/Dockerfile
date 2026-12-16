# docker build -t prcrew-sandbox:1.0 sandbox/
FROM python:3.12.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 HOME=/tmp TMPDIR=/tmp
RUN python -m pip install --no-cache-dir --no-deps --disable-pip-version-check \
    pytest==8.4.2 iniconfig==2.1.0 packaging==25.0 pluggy==1.6.0 Pygments==2.19.2
USER 65534:65534
WORKDIR /workspace
CMD ["python", "-I", "-B", "-m", "pytest", "-p", "no:cacheprovider", "-q"]
