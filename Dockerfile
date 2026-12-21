FROM python:3.12-slim
WORKDIR /opt/beast
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY setup.py README.md LICENSE ./
COPY hellhound ./hellhound
RUN python -m pip install --no-cache-dir --no-deps . \
    && useradd --create-home --uid 10001 beast \
    && install -d -m 0700 -o beast -g beast /home/beast/.beast-community
USER beast
WORKDIR /home/beast
ENTRYPOINT ["beast"]
