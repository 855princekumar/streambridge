"""Start StreamBridge: `python -m streambridge.main` (or app/main.py in the package)."""
import logging
import signal
import sys

from . import config, relay


def main():
    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format='%(levelname)s %(name)s: %(message)s')       # the journal adds the time
    log = logging.getLogger('streambridge')
    config.ensure_data()
    token = config.token()
    from waitress import serve

    from .web import create_app
    relays = relay.Relays()
    app = create_app(token, relays)

    def _stop(*_):
        relays.stop_all()
        sys.exit(0)
    signal.signal(signal.SIGTERM, _stop)
    log.info('StreamBridge %s on %s:%s, decoder %s, data in %s', config.VERSION, config.HOST, config.PORT,
             relay.decoder()[0], config.DATA)
    # one thread per open stream: room for every camera's viewers plus the page
    serve(app, host=config.HOST, port=config.PORT, threads=max(8, min(64, config.MAX_CAMERAS * 2 + 4)),
          channel_timeout=120, ident='StreamBridge')


if __name__ == '__main__':
    main()
