"""The hub's side of the nightly backup (M5 S4): an alert when the last good one is over two
days old. The backup itself runs beside the hub (backup/backup.sh) and records each snapshot it
stored in `core.backups`.
"""

from datetime import UTC, datetime, timedelta

from procrastinate import Blueprint
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from hubnisio.core import push
from hubnisio.core.db import get_sessionmaker
from hubnisio.core.models import AlertKind, Backup, HouseholdMember, HouseholdRole
from hubnisio.core.settings import get_settings

STALE_AFTER = timedelta(hours=48)

blueprint = Blueprint()


async def backup_alerts(session: AsyncSession, now: datetime) -> list[push.Alert]:
    """One alert per owner while backups are expected and overdue. Its key names the last good
    backup, so each gap alerts once."""
    if not get_settings().backups_expected:
        return []
    last = await session.scalar(select(func.max(Backup.finished_at)))
    if last is not None and now - last <= STALE_AFTER:
        return []
    owners = await session.scalars(
        select(HouseholdMember.user_id)
        .where(HouseholdMember.role == HouseholdRole.OWNER)
        .distinct()
    )
    since = "never" if last is None else last.astimezone(UTC).isoformat()
    body = (
        "No backup has been made yet."
        if last is None
        else f"The last good backup was on {last.day} {last:%B}."
    )
    return [
        push.Alert(
            user_id=owner,
            kind=AlertKind.BACKUP_STALE,
            key=f"backup_stale:{since}",
            title="Backup overdue",
            body=body,
            url="/settings/notifications",
        )
        for owner in owners
    ]


@blueprint.periodic(cron="*/30 * * * *")
@blueprint.task(name="send_alerts")
async def send_alerts(timestamp: int) -> None:
    async with get_sessionmaker()() as session:
        now = datetime.now(UTC)
        await push.deliver(session, await backup_alerts(session, now), now)
