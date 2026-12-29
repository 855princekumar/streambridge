"""Start StreamBridge: `python -m streambridge.main` (or app/main.py in the package)."""
import logging
import signal
import sys

from . import config, relay


def main():
    if len(sys.argv) > 1 and sys.argv[1] in ('set-user', 'remove-user'):
        return users(sys.argv[1:])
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
          channel_timeout=120, ident='StreamBridge', **proxy_options(config.TRUSTED_PROXY))


def proxy_options(trusted_proxy):
    """waitress settings for proxy headers: X-Forwarded-Proto (https marks the session cookie Secure) and
    X-Forwarded-For (the sign-in limit counts the real client) are believed only from trusted_proxy, and
    taken off every other request. With no trusted proxy, no proxy header is believed."""
    opts = {'clear_untrusted_proxy_headers': True}
    if trusted_proxy:
        opts.update(trusted_proxy=trusted_proxy, trusted_proxy_count=1,
                    trusted_proxy_headers={'x-forwarded-proto', 'x-forwarded-for'})
    return opts


def users(args):
    """set-user NAME admin|viewer (asks for the password, or SB_PASSWORD), remove-user NAME."""
    import getpass
    import os

    from . import standalone
    config.ensure_data()
    try:
        if args[0] == 'set-user' and len(args) == 3:
            pw = os.environ.get('SB_PASSWORD') or getpass.getpass(f'Password for {args[1]} (12+ characters): ')
            standalone.set_user(args[1], args[2], pw)
            print(f'{args[1]} saved as {args[2]}. Start with SB_STANDALONE=1.')
        elif args[0] == 'remove-user' and len(args) == 2:
            standalone.remove_user(args[1])
            print(f'{args[1]} removed.')
        else:
            print('python run.py set-user NAME admin|viewer   |   python run.py remove-user NAME')
            return 2
    except ValueError as e:
        print(f'Not saved: {e}')
        return 1
    return 0


if __name__ == '__main__':
    main()
