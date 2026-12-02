# Image uji saja (bukan untuk menjalankan aplikasi): odoo:17 + Chrome + websocket-client agar test tour browser
# (tests/test_ui_qa.py) ikut berjalan. Tanpa image ini test tersebut dilewati (skipped).
# Build: docker build -t ub-odoo-chrome:17 -f scripts/odoo-chrome.Dockerfile scripts
FROM odoo:17
USER root
RUN apt-get update && apt-get install -y --no-install-recommends wget ca-certificates \
 && wget -q -O /tmp/chrome.deb https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb \
 && apt-get install -y --no-install-recommends /tmp/chrome.deb fonts-liberation \
 && pip3 install --no-cache-dir websocket-client \
 && rm -rf /var/lib/apt/lists/* /tmp/chrome.deb
USER odoo
