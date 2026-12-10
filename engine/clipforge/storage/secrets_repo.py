from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..security.vault import Vault
from .models import Secret, utcnow


def put_secret(db: Session, vault: Vault, owner: str, kind: str, value: str) -> None:
    blob = vault.seal(value, f"{owner}:{kind}")
    row = db.scalar(select(Secret).where(Secret.owner == owner, Secret.kind == kind))
    if row is None:
        db.add(Secret(owner=owner, kind=kind, blob=blob))
    else:
        row.blob, row.updated_at = blob, utcnow()


def get_secret(db: Session, vault: Vault, owner: str, kind: str) -> str | None:
    row = db.scalar(select(Secret).where(Secret.owner == owner, Secret.kind == kind))
    return None if row is None else vault.open(row.blob, f"{owner}:{kind}")


def delete_secrets(db: Session, owner: str) -> int:
    rows = db.scalars(select(Secret).where(Secret.owner == owner)).all()
    for row in rows:
        db.delete(row)
    return len(rows)
