"""Run only via python -m app.seed; no implicit credentials or startup work."""
import argparse
import os
from app.core.config import get_settings
from app.db.session import get_session_factory
from app.services.attachments import storage
from app.seed.runner import apply, reset, SeedError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    seed = sub.add_parser('apply')
    seed.add_argument('--font', default='/seed-font/Persian.ttf')
    seed.add_argument('--font-license-confirmed', action='store_true',
                      help='Confirm the font is openly licensed and permits PDF embedding')
    retire = sub.add_parser('reset')
    retire.add_argument('--confirm', required=True)
    args = parser.parse_args()
    try:
        if args.command == 'reset':
            result = reset(get_session_factory(), args.confirm)
        else:
            if not args.font_license_confirmed:
                raise SeedError('Confirm the supplied font license permits redistribution/embedding')
            # Only this explicit apply path reads SEED_PASSWORD.
            password = os.environ.get('SEED_PASSWORD', '')
            with storage() as client:
                result = apply(get_session_factory(), client, get_settings(), password, args.font)
        print(result)
    except SeedError as exc:
        parser.exit(1, f'{exc}\n')
    except Exception:
        parser.exit(1, 'Seed tool failed; check configuration and privately inspect state before retrying\n')


if __name__ == '__main__':
    main()
