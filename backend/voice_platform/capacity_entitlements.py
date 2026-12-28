"""Capacity plan assignment boundary for admin and future billing adapters."""

from .platform_call_capacity import PlatformCallCapacityStore


class CapacityEntitlementService:
    """Apply trusted plan entitlements without coupling call admission to billing."""

    def __init__(self, plans: PlatformCallCapacityStore, account_resolver=None) -> None:
        self.plans = plans
        self.account_resolver = account_resolver

    def account_id_for_workspace(self, workspace_id: str) -> str:
        account_id = self.account_resolver(workspace_id) if self.account_resolver else None
        return account_id or workspace_id

    def plan_limit(self, workspace_id: str) -> int:
        return self.plans.plan_limit(self.account_id_for_workspace(workspace_id))

    def account_plan(self, workspace_id: str) -> dict:
        return self.plans.account_plan(self.account_id_for_workspace(workspace_id))

    def call_starts_in_window(self, workspace_id: str) -> int:
        return self.plans.call_starts_in_window(self.account_id_for_workspace(workspace_id))

    def assign_default(self, workspace_id: str) -> int:
        return self.plans.assign_default(self.account_id_for_workspace(workspace_id))

    def consume_call_starts(self, workspace_id: str, requested: int = 1) -> tuple[bool, int]:
        return self.plans.consume_call_starts(self.account_id_for_workspace(workspace_id), requested)

    def assign_manual(self, workspace_id: str, plan_id: str, actor_id: str) -> None:
        self.plans.assign(self.account_id_for_workspace(workspace_id), plan_id, source="manual", updated_by=actor_id)

    def assign_subscription(self, workspace_id: str, plan_id: str, subscription_reference: str) -> None:
        """Called by a verified, idempotent payment webhook when billing is added."""
        self.plans.assign(self.account_id_for_workspace(workspace_id), plan_id, source="subscription",
                          external_reference=subscription_reference)

    def expire_subscription(self, workspace_id: str, subscription_reference: str) -> bool:
        account_id = self.account_id_for_workspace(workspace_id)
        assignment = self.plans.assignment(account_id)
        if (not assignment or assignment["source"] != "subscription"
                or assignment["external_reference"] != subscription_reference):
            return False
        self.plans.reset_to_default(account_id)
        return True
