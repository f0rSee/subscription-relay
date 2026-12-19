from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import func, select

from ..dependencies import SessionDep, SettingsDep
from ..models import ClientDevice, Node, Profile, RequestLog, Subscription
from ..schemas import DashboardResponse

router = APIRouter(tags=["dashboard"])


@router.get("/dashboard")
async def dashboard(
    session: SessionDep,
    settings: SettingsDep,
) -> DashboardResponse:
    def count(model):
        return select(func.count()).select_from(model).scalar_subquery()

    row = (
        (
            await session.execute(
                select(
                    func.count().label("subscriptions"),
                    func.count()
                    .filter(Subscription.status == "healthy")
                    .label("healthy_subscriptions"),
                    count(Node).label("nodes"),
                    count(Profile).label("profiles"),
                    count(RequestLog).label("request_logs"),
                    count(ClientDevice).label("devices"),
                ).select_from(Subscription)
            )
        )
        .mappings()
        .one()
    )
    return DashboardResponse(**row, persistent_storage=settings.persistent_database)
