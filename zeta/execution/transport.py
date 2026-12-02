"""Zeta pool discovery and execution event fields for the shared live feed."""

from contextlib import aclosing

from core.ingestion.live import FeedError, RPC, stream
from core.ingestion.live import targeted_stream as subscribe
from .versions import MAX_TRANSACTION_VERSION

_EVENT_FIELDS = {
    "_feed_pool_ack": "_zeta_pool_ack",
    "_feed_activation_gap_pools": "_zeta_activation_gap_pools",
    "_feed_pool": "_zeta_pool",
    "_feed_received_at": "_zeta_received_at",
}


async def targeted_stream(
    session, key, watched_pools, metrics=None, activation_notifications=False
):
    from .market import PUMP, PROGRAM, migrations

    def discover_pools(transaction):
        return (migration["pool"] for migration in migrations(transaction))

    events = subscribe(
        session,
        key,
        watched_pools,
        discovery_accounts=(PUMP, PROGRAM),
        discover_pools=discover_pools,
        metrics=metrics,
        activation_notifications=activation_notifications,
    )
    async with aclosing(events):
        async for event in events:
            for field, legacy in _EVENT_FIELDS.items():
                if field in event:
                    event[legacy] = event.pop(field)
            yield event
