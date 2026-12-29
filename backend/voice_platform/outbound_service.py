"""Admission and dispatch for outbound requests across carrier adapters."""

import asyncio
from datetime import datetime, timezone

from .bridge import log_event
from .capacity import capacity_call
from .call_billing import InsufficientCallBalance, ensure_call_credit
from .outbound import OutboundConflict, OutboundJob, OutboundRequest, OriginationRejected
from .telephony_providers import get_telephony_provider
from .telemetry import count, extract_link, observe, span

EXACT_START_GRACE_SECONDS = 3


class OutboundRateLimited(Exception):
    def __init__(self, retry_after: int):
        super().__init__("Account call-start rate limit reached")
        self.retry_after = retry_after


class OutboundDispatchModeRegistry:
    """Expose only the outbound dispatch modes enabled for this deployment.

    Immediate and capacity-queued dispatch are the current product modes.
    Scheduled dispatch remains available in the implementation behind an
    explicit opt-in, so enabling it later does not change the API contract.
    """

    IMPLEMENTED_MODES = frozenset({"immediate", "queue", "scheduled"})

    def __init__(self, enabled_modes: frozenset[str] | None = None):
        self.enabled_modes = enabled_modes if enabled_modes is not None else frozenset({"immediate", "queue"})
        unknown = self.enabled_modes - self.IMPLEMENTED_MODES
        if unknown:
            raise ValueError(f"Unknown outbound dispatch mode: {sorted(unknown)[0]}")

    @classmethod
    def standard(cls, *, scheduled_enabled: bool = False) -> "OutboundDispatchModeRegistry":
        modes = {"immediate", "queue"}
        if scheduled_enabled:
            modes.add("scheduled")
        return cls(frozenset(modes))

    def require_enabled(self, mode: str) -> None:
        if mode not in self.enabled_modes:
            raise ValueError("Scheduled outbound calls are not currently enabled")


class OutboundService:
    def __init__(self, state, public_origin: str, runtime: str, max_call_seconds: int,
                 dispatch_modes: OutboundDispatchModeRegistry | None = None):
        self.state = state
        self.origin = public_origin
        self.runtime = runtime
        self.max_call_seconds = max_call_seconds
        self.dispatch_modes = dispatch_modes or OutboundDispatchModeRegistry.standard()
        self.tasks: set[asyncio.Task] = set()

    def binding(self, customer_id: str, number_id: str):
        binding = self.state.directory.numbers.get(number_id)
        if binding is None or binding.customer.customer_id != customer_id:
            raise LookupError("Unknown customer phone number")
        return binding

    def capable(self, binding) -> bool:
        provider = get_telephony_provider(binding.account.capacity.provider)
        return bool(binding.number and binding.direction in ("outbound", "both") and provider and provider.outbound_factory
                    and (provider.can_originate is None or provider.can_originate(binding.account)))

    async def restore(self, dispatch_lane: str = "api") -> None:
        store = self.state.outbound
        await asyncio.to_thread(store.mark_uncertain, 60, None, dispatch_lane)
        for job in await asyncio.to_thread(store.active_jobs, dispatch_lane):
            binding = self.binding(job.customer_id, job.number_id)
            record = None
            if job.provider_call_id:
                record = await asyncio.to_thread(
                    self.state.store.get_provider_call, binding.account.scope, job.provider_call_id,
                )
            if record is None or record.hangup_observed_at is None:
                await capacity_call(self.state.capacity, "restore",
                    record.session_id if record else job.job_id, binding.route(self.runtime),
                )

    async def submit(self, request: OutboundRequest, idempotency_key: str,
                     created_by_user_id: str | None = None, dispatch_lane: str = "api"):
        with span("voice.outbound.admission", {
            "voice.channel": "telephony", "voice.mode": request.mode,
            "voice.request_count": len(request.destinations),
        }):
            return await self._submit(request, idempotency_key, created_by_user_id, dispatch_lane)

    async def _submit(self, request: OutboundRequest, idempotency_key: str,
                      created_by_user_id: str | None = None, dispatch_lane: str = "api"):
        self.dispatch_modes.require_enabled(request.mode)
        binding = self.binding(request.customer_id, request.number_id)
        if not self.capable(binding):
            raise ValueError("Outbound calling is not configured for this number")
        route = binding.route(self.runtime)
        store = self.state.outbound
        async with self.state.admission_lock:
            previous = await asyncio.to_thread(
                store.existing, request.customer_id, idempotency_key, request, dispatch_lane,
            )
            if previous is not None:
                return previous
            agent = await asyncio.to_thread(self.state.agents.get, request.customer_id, request.agent_id)
            try:
                await ensure_call_credit(
                    self.state, request.customer_id, agent,
                    telephony_provider=(binding.account.capacity.provider
                                        if binding.account.owner_customer_id is None else None),
                    telephony_direction="outbound",
                )
            except InsufficientCallBalance as exc:
                log_event("call_credit_admission_rejected", channel="telephony", direction="outbound",
                          reason="insufficient_credits", currency=exc.currency)
                raise
            if request.scheduled_at and request.scheduled_at <= datetime.now(timezone.utc):
                raise ValueError("Scheduled time must be in the future")
            if request.mode == "immediate":
                rate_budget = await asyncio.to_thread(
                    self.state.platform_call_capacity.call_start_budget, request.customer_id,
                )
                if len(request.destinations) > rate_budget:
                    raise OutboundRateLimited(60)
            batch = await asyncio.to_thread(
                store.submit, request, idempotency_key, created_by_user_id, dispatch_lane,
            )
            if request.mode == "immediate":
                blocked = await capacity_call(
                    self.state.capacity, "reserve_many", tuple(job.job_id for job in batch.jobs), route,
                )
                if blocked:
                    return await asyncio.to_thread(store.reject_batch, batch.batch_id, blocked)
            elif request.mode == "scheduled":
                scopes = (await capacity_call(self.state.capacity, "status", route))["scopes"]
                for name, scope in scopes.items():
                    if isinstance(scope["limit"], int) and len(batch.jobs) > scope["limit"]:
                        return await asyncio.to_thread(store.reject_batch, batch.batch_id, name)
            return batch

    async def run(self) -> None:
        try:
            while True:
                try:
                    batches = await asyncio.to_thread(self.state.outbound.next_due, None, 100, "api")
                    for batch in batches:
                        await self.dispatch(batch.batch_id)
                except Exception:
                    log_event("outbound_dispatch_worker_error")
                    count("voice.worker.errors", attributes={"voice.worker": "outbound_dispatch"})
                await asyncio.sleep(0.25)
        finally:
            for task in self.tasks:
                task.cancel()
            await asyncio.gather(*self.tasks, return_exceptions=True)

    async def dispatch(self, batch_id: str) -> None:
        batch = await asyncio.to_thread(self.state.outbound.get_batch, batch_id)
        if batch is None:
            return
        link = extract_link(batch.traceparent or "", batch.tracestate or "")
        with span("voice.outbound.dispatch", {"voice.job.id": batch_id}, links=[link] if link else None):
            await self._dispatch(batch_id)

    async def _dispatch(self, batch_id: str) -> None:
        store = self.state.outbound
        capacity = self.state.capacity
        async with self.state.admission_lock:
            batch = await asyncio.to_thread(store.get_batch, batch_id)
            if batch is None:
                return
            pending = tuple(job.job_id for job in batch.jobs if job.status == "pending")
            if not pending:
                return
            try:
                binding = self.binding(batch.customer_id, batch.number_id)
            except LookupError:
                await asyncio.to_thread(store.reject_batch, batch_id, "number_unavailable")
                return
            if not self.capable(binding):
                await asyncio.to_thread(store.reject_batch, batch_id, "provider_unavailable")
                for job_id in pending:
                    await capacity_call(capacity, "release", job_id)
                return
            route = binding.route(self.runtime)
            observe("voice.outbound.queue.depth", len(pending), unit="{item}",
                    attributes={"voice.mode": batch.mode, "voice.provider": binding.account.capacity.provider})
            if batch.mode != "queue":
                due = datetime.fromisoformat(batch.scheduled_at or batch.created_at)
                if (batch.dispatch_lane != "programmatic"
                        and (datetime.now(timezone.utc) - due).total_seconds() > EXACT_START_GRACE_SECONDS):
                    await asyncio.to_thread(store.reject_batch, batch_id, "start_time_missed")
                    for job_id in pending:
                        await capacity_call(capacity, "release", job_id)
                    return
                selected = pending
            else:
                available = (await capacity_call(capacity, "status", route))["available"]
                rate_budget = await asyncio.to_thread(
                    self.state.platform_call_capacity.call_start_budget, batch.customer_id,
                )
                selected = pending[:min(available, rate_budget)]
                if not selected:
                    return
            blocked = await capacity_call(capacity, "reserve_many", selected, route)
            if blocked:
                if batch.mode != "queue":
                    await asyncio.to_thread(store.reject_batch, batch_id, blocked)
                    for job_id in pending:
                        await capacity_call(capacity, "release", job_id)
                return
            admitted, _retry_after = await asyncio.to_thread(
                self.state.capacity_entitlements.consume_call_starts, batch.customer_id, len(selected),
            )
            if not admitted:
                for job_id in selected:
                    await capacity_call(capacity, "release", job_id)
                if batch.mode != "queue":
                    await asyncio.to_thread(store.reject_batch, batch_id, "call_start_rate_limit")
                    for job_id in pending:
                        await capacity_call(capacity, "release", job_id)
                return
            try:
                claimed = await asyncio.to_thread(store.claim_jobs, batch_id, selected)
            except OutboundConflict:
                for job_id in selected:
                    await capacity_call(capacity, "release", job_id)
                return
            for job in claimed:
                if job.claimed_at:
                    try:
                        wait_ms = max(0, (datetime.fromisoformat(job.claimed_at) - datetime.fromisoformat(job.created_at)).total_seconds() * 1000)
                    except (TypeError, ValueError):
                        wait_ms = None
                    if wait_ms is not None:
                        observe("voice.outbound.queue.wait", wait_ms,
                                attributes={"voice.mode": batch.mode,
                                            "voice.provider": binding.account.capacity.provider})
                task = asyncio.create_task(self.originate(job, binding))
                self.tasks.add(task)
                task.add_done_callback(self._finished)

    async def dispatch_for_task(self, batch_id: str) -> None:
        """Wait until a task-backed batch has been durably attempted at the carrier."""
        before = set(self.tasks)
        await self.dispatch(batch_id)
        started = tuple(self.tasks.difference(before))
        if started:
            results = await asyncio.gather(*started, return_exceptions=True)
            if any(isinstance(result, BaseException) for result in results):
                raise RuntimeError("Outbound provider attempt did not finish cleanly")

    def _finished(self, task: asyncio.Task) -> None:
        self.tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log_event("outbound_origination_worker_error")
            count("voice.worker.errors", attributes={"voice.worker": "outbound_origination"})

    async def originate(self, job: OutboundJob, binding) -> None:
        started = asyncio.get_running_loop().time()
        provider_name = binding.account.capacity.provider
        with span("voice.outbound.originate", {
            "voice.job.id": job.job_id, "voice.provider": provider_name,
            "voice.channel": "telephony",
        }):
            await self._originate(job, binding)
        observe("voice.outbound.origination.duration", (asyncio.get_running_loop().time() - started) * 1000,
                attributes={"voice.provider": provider_name})

    async def _originate(self, job: OutboundJob, binding) -> None:
        store = self.state.outbound
        provider = get_telephony_provider(binding.account.capacity.provider)
        if provider is None or provider.outbound_factory is None:
            raise ValueError("Outbound provider unavailable")
        agent_id = await asyncio.to_thread(store.agent_id_for_job, job.job_id)
        agent = (await asyncio.to_thread(self.state.agents.get, job.customer_id, agent_id)
                 if agent_id else None)
        try:
            await ensure_call_credit(
                self.state, job.customer_id, agent,
                telephony_provider=(binding.account.capacity.provider
                                    if binding.account.owner_customer_id is None else None),
                telephony_direction="outbound",
            )
        except InsufficientCallBalance as exc:
            try:
                await asyncio.to_thread(store.finish, job.job_id, "failed", error="insufficient_call_credit")
            except OutboundConflict:
                pass
            await capacity_call(self.state.capacity, "release", job.job_id)
            log_event("call_credit_admission_rejected", channel="telephony", direction="outbound",
                      reason="insufficient_credits", currency=exc.currency)
            return
        base = f"{self.origin}/{binding.account.capacity.provider}/outbound/{job.job_id}"
        try:
            adapter = provider.outbound_factory(binding.account, self.max_call_seconds)
            carrier_id = await adapter.originate(
                job, binding.number, answer_url=base + "/answer", hangup_url=base + "/hangup",
                ring_url=base + "/ring",
            )
        except OriginationRejected as exc:
            updated = await asyncio.to_thread(store.finish, job.job_id, "failed", error=str(exc))
            if updated.status == "failed":
                await capacity_call(self.state.capacity, "release", job.job_id)
        except Exception:
            await asyncio.to_thread(store.finish, job.job_id, "uncertain", error="origination_unconfirmed")
        else:
            try:
                await asyncio.to_thread(store.finish, job.job_id, "originated", provider_call_id=carrier_id)
            except OutboundConflict:
                log_event("outbound_carrier_identity_conflict", job_id=job.job_id)
