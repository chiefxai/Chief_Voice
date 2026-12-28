"""Capacity plan assignment boundary for admin and future billing adapters."""

from .platform_call_capacity import PlatformCallCapacityStore


class CapacityEntitlementService:
    """Apply trusted plan entitlements without coupling call admission to billing."""

    def __init__(self, plans: PlatformCallCapacityStore) -> None:
        self.plans = plans

    def assign_default(self, workspace_id: str) -> int:
        return self.plans.assign_default(workspace_id)

    def consume_call_starts(self, workspace_id: str, requested: int = 1) -> tuple[bool, int]:
        return self.plans.consume_call_starts(workspace_id, requested)

    def assign_manual(self, workspace_id: str, plan_id: str, actor_id: str) -> None:
        self.plans.assign(workspace_id, plan_id, source="manual", updated_by=actor_id)

    def assign_subscription(self, workspace_id: str, plan_id: str, subscription_reference: str) -> None:
        """Called by a verified, idempotent payment webhook when billing is added."""
        self.plans.assign(workspace_id, plan_id, source="subscription",
                          external_reference=subscription_reference)

    def expire_subscription(self, workspace_id: str, subscription_reference: str) -> bool:
        assignment = self.plans.assignment(workspace_id)
        if (not assignment or assignment["source"] != "subscription"
                or assignment["external_reference"] != subscription_reference):
            return False
        self.plans.reset_to_default(workspace_id)
        return True
