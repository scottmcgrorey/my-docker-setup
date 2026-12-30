FROM python:3-alpine
RUN pip install --no-cache-dir paho-mqtt prometheus-client
WORKDIR /app
COPY bridge.py /app/bridge.py
EXPOSE 9105
CMD ["python3", "-u", "/app/bridge.py"]
