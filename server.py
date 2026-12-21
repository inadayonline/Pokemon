"""KaartKluis starten:  .venv/bin/python server.py   en open http://localhost:4330"""

import logging

from kaartkluis import ai, catalog, config
from kaartkluis.app import create_app
from kaartkluis.db import connect

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
app = create_app()

if __name__ == "__main__":
    log = logging.getLogger("kaartkluis")
    conn = connect()
    stats = catalog.stats(conn)
    conn.close()
    mollie = ("test" if config.MOLLIE_API_KEY.startswith("test_") else "LIVE") if config.MOLLIE_API_KEY else None
    log.info("Catalogus: %s sets, %s kaarten (%s met prijs)", stats["sets"], stats["cards"], stats["priced"])
    if not stats["cards"]:
        log.warning("De catalogus is leeg. Draai eerst: .venv/bin/python scripts/import_cards.py")
    log.info("Betalen: %s", f"Mollie ({mollie})" if mollie else
             ("nagebootst (lokaal testen)" if config.FAKE_PAYMENTS else "niet ingesteld"))
    log.info("AI-scan: %s (%s)", "aan" if ai.available() else "uit", config.AI_MODEL)
    log.info("Open %s", config.PUBLIC_BASE_URL)
    app.run(host="127.0.0.1", port=config.PORT, debug=False, threaded=True)
