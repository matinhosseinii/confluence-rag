"""Explicit local provisioning; no credentials accepted on the command line."""
import argparse
import getpass
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from app.api.routes.administration import hash_password
from app.api.schemas import UserCreate, GroupInput
from app.core.security import new_token, token_hash
from app.db.models import User, Role, ServiceAccount
from app.db.session import get_session_factory
from pydantic import SecretStr, ValidationError
from fastapi import HTTPException


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['create-admin', 'create-service', 'revoke-service'])
    parser.add_argument('name')
    args = parser.parse_args()
    try:
        with get_session_factory()() as db:
            if args.action == 'create-admin':
                # Serialize bootstrap attempts; only the first admin is provisioned here.
                db.execute(text('SELECT pg_advisory_xact_lock(42002001)'))
                if db.scalar(select(User.id).where(User.role == Role.admin).limit(1)):
                    raise ValueError('An administrator already exists; use authenticated management')
                password = getpass.getpass('Administrator password: ')
                if password != getpass.getpass('Confirm password: '):
                    raise ValueError('Passwords do not match')
                body = UserCreate(username=args.name, password=SecretStr(password), role=Role.admin)
                db.add(User(username=body.username, password_hash=hash_password(body.password),
                            role=Role.admin, is_active=True))
            elif args.action == 'create-service':
                GroupInput(name=args.name)
                token = new_token()
                db.add(ServiceAccount(name=args.name, token_hash=token_hash(token), is_active=True))
            else:
                account = db.scalar(select(ServiceAccount).where(ServiceAccount.name == args.name))
                if account is None:
                    raise ValueError('Service account not found')
                account.is_active = False
            db.commit()
            if args.action == 'create-service':
                print(token)  # Deliberate one-time credential output, never logged by the app.
            else:
                print('Completed')
    except IntegrityError:
        parser.exit(1, 'Name already exists or related resource conflict\n')
    except SQLAlchemyError:
        parser.exit(1, "Database operation failed\n")
    except (ValidationError, HTTPException):
        parser.exit(1, "Invalid provisioning input; check name and password policy\n")
    except ValueError as exc:
        parser.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()
