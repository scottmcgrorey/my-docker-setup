FROM netboxcommunity/netbox:latest

USER root

# 1. Install pip to the SYSTEM python
RUN apt-get update &&     apt-get install -y --no-install-recommends python3-pip &&     rm -rf /var/lib/apt/lists/*

COPY local_requirements.txt /opt/netbox/local_requirements.txt

# 2. Use the EXPLICIT system path to bypass the venv's missing pip
# We target the venv directory so NetBox can actually see the plugins
RUN /usr/bin/python3 -m pip install --no-cache-dir --break-system-packages     --target /opt/netbox/venv/lib/python3.12/site-packages     -r /opt/netbox/local_requirements.txt

USER netbox
