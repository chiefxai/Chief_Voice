"""Telephony-specific capabilities and adapter factories."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal, Protocol, TYPE_CHECKING

from .contracts import MediaAdapter
from .outbound import OutboundJob
from .providers import ProviderDefinition, register_provider

if TYPE_CHECKING:
    from .directory import Account


class OriginationAdapter(Protocol):
    async def originate(
        self, job: OutboundJob, source_number: str, *, answer_url: str,
        hangup_url: str, ring_url: str | None = None,
    ) -> str: ...


class CallControlAdapter(Protocol):
    async def hangup(self, call_id: str) -> None: ...


InboundEventKind = Literal["ring", "answer", "hangup", "recording_ready"]
CallOutcome = Literal["busy", "voicemail", "failed", "completed"]


@dataclass(frozen=True, slots=True)
class ProviderCallEvent:
    """Normalized callback data used by the platform call lifecycle."""

    kind: InboundEventKind
    call_id: str
    from_number: str | None = None
    to_number: str | None = None
    outcome: CallOutcome | None = None
    normal_clearing: bool = False
    duration_seconds: int | None = None
    billable_seconds: int | None = None
    recording_id: str | None = None
    recording_url: str | None = None
    recording_duration_ms: int | None = None


@dataclass(frozen=True, slots=True)
class InboundAnswerRequest:
    media_url: str
    recording_notice: str | None = None
    recording_callback: str | None = None
    recording_limit_seconds: int = 1800


@dataclass(frozen=True, slots=True)
class ProviderResponse:
    body: str
    media_type: str


@dataclass(frozen=True, slots=True)
class ProviderMediaConnection:
    """Media session negotiated by a carrier-specific WebSocket adapter."""

    call_id: str
    stream_id: str
    media: MediaAdapter
    encoding: str | None = None
    sample_rate: int | None = None


class InboundAdapter(Protocol):
    """Provider boundary for inbound callbacks, call control, and media setup."""

    def verify_callback(
        self, callback_url: str, headers: Mapping[str, str], form: Mapping[str, str],
    ) -> bool: ...

    def parse_callback(self, form: Mapping[str, str], kind: InboundEventKind) -> ProviderCallEvent: ...

    def render_answer(self, request: InboundAnswerRequest) -> ProviderResponse: ...

    def render_reject(self) -> ProviderResponse: ...

    def recording_callback_path(self) -> str: ...

    async def connect_media(
        self, socket: Any, *, on_event: Callable[..., None] | None = None,
    ) -> ProviderMediaConnection: ...

    def recording_url_allowed(self, url: str) -> bool: ...


class InboundRoutingAdapter(Protocol):
    """Provider operations for wiring an inbound-capable number to callbacks.

    Adapters own provider-specific application and number-assignment APIs.
    Agent-to-number routing remains platform-owned and is resolved from the
    called number when the callback arrives.
    """

    def create_application(self, name: str, answer_url: str, hangup_url: str) -> str: ...

    def current_application_id(self, number: str) -> str | None: ...

    def assign_number(self, number: str, application_id: str) -> None: ...

    def detach_number(self, number: str) -> None: ...

    def restore_number(self, number: str, application_id: str | None) -> None: ...

    def delete_application(self, application_id: str) -> None: ...


@dataclass(frozen=True, slots=True)
class ProviderNumber:
    """Provider-owned number details in a provider-neutral shape."""

    id: str
    number: str
    status: str
    currency: str | None = None
    setup_cost: float | None = None
    monthly_cost: float | None = None
    capabilities: tuple[str, ...] = ()
    purchased_at: str | None = None
    next_billing_at: str | None = None
    application_id: str | None = None
    application_name: str | None = None


@dataclass(frozen=True, slots=True)
class ProviderConcurrencySnapshot:
    """Provider-wide live concurrency and configured calling limits."""

    active_calls: int | None = None
    max_calls: int | None = None
    utilization_pct: float | None = None
    calls_per_second: int | None = None
    base_calls_per_second: int | None = None
    purchased_calls_per_second: int | None = None
    base_max_calls: int | None = None
    purchased_max_calls: int | None = None


@dataclass(frozen=True, slots=True)
class ProviderBalanceSnapshot:
    """Balance data normalized across telephony providers."""

    currency: str
    balance: float | None = None
    available_balance: float | None = None
    reserved_amount: float | None = None
    promotional_balance: float | None = None
    promotional_reserved_amount: float | None = None
    credit_limit: float | None = None
    credit_limit_type: str | None = None
    low_balance_threshold: float | None = None
    is_postpaid: bool | None = None
    status: str | None = None


@dataclass(frozen=True, slots=True)
class ProviderAccountSnapshot:
    """Safe, provider-neutral account metadata for the connection details UI.

    The snapshot intentionally excludes provider credentials and personal contact
    details. Providers can return partial data when an optional account endpoint
    is unavailable; `issues` contains stable capability identifiers only.
    """

    account_type: str | None = None
    country: str | None = None
    status: str | None = None
    is_active: bool | None = None
    is_verified: bool | None = None
    is_trial: bool | None = None
    currency: str | None = None
    concurrency: ProviderConcurrencySnapshot | None = None
    balance: ProviderBalanceSnapshot | None = None
    issues: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ProviderUsageRecord:
    """One provider-reported call record, including its actual cost when supplied."""

    id: str
    direction: str
    from_number: str | None
    to_number: str | None
    started_at: str | None
    duration_seconds: int | None
    billable_seconds: int | None
    cost: float | None
    currency: str | None


class ProviderDetailsAdapter(Protocol):
    async def fetch_numbers(self) -> list[ProviderNumber]: ...

    async def fetch_account_snapshot(self, currency_hint: str | None = None) -> ProviderAccountSnapshot: ...

    async def fetch_usage(self, start_date: str, end_date: str) -> list[ProviderUsageRecord]: ...

    async def fetch_call_cost(self, provider_call_id: str, start_date: str, end_date: str) -> ProviderUsageRecord | None: ...


class ProviderDetailsError(RuntimeError):
    """Safe provider read failure that does not expose credentials or payloads."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


ProviderDetailsFactory = Callable[["Account"], ProviderDetailsAdapter]
InboundFactory = Callable[["Account"], InboundAdapter]
CallControlFactory = Callable[["Account"], CallControlAdapter]
InboundRoutingFactory = Callable[["Account"], InboundRoutingAdapter]


@dataclass(frozen=True, slots=True)
class TelephonyProvider:
    id: str
    label: str
    transports: tuple[str, ...]
    provider_recording: bool
    outbound_factory: Callable[["Account", int], OriginationAdapter] | None = None
    can_originate: Callable[["Account"], bool] | None = None
    details_factory: ProviderDetailsFactory | None = None
    inbound_factory: InboundFactory | None = None
    inbound_routing_factory: InboundRoutingFactory | None = None
    call_control_factory: CallControlFactory | None = None


TELEPHONY_PROVIDERS: dict[str, TelephonyProvider] = {}


def register_telephony_provider(provider: TelephonyProvider) -> None:
    existing = TELEPHONY_PROVIDERS.get(provider.id)
    if existing is not None and existing != provider:
        raise ValueError(f"Telephony provider already registered: {provider.id}")
    register_provider(ProviderDefinition(provider.id, provider.label, "telephony"))
    TELEPHONY_PROVIDERS[provider.id] = provider


def get_telephony_provider(provider_id: str) -> TelephonyProvider | None:
    return TELEPHONY_PROVIDERS.get(provider_id)


def call_control_adapter(account: "Account") -> CallControlAdapter:
    provider = get_telephony_provider(account.capacity.provider)
    if provider is None or provider.call_control_factory is None:
        raise ProviderDetailsError("call_control_unavailable")
    return provider.call_control_factory(account)


def _vobiz_outbound(account: "Account", max_call_seconds: int) -> OriginationAdapter:
    from .outbound_vobiz import VobizOrigination

    return VobizOrigination(account.auth_id, account.auth_token, max_call_seconds=max_call_seconds)


def _vobiz_details(account: "Account") -> ProviderDetailsAdapter:
    from .vobiz_details import VobizDetails

    return VobizDetails(account.auth_id, account.auth_token)


def _vobiz_inbound(account: "Account") -> InboundAdapter:
    from .vobiz import VobizInbound

    callback_path = (
        "/vobiz/recording-ready" if account.legacy
        else f"/vobiz/accounts/{account.capacity.reference}/recording-ready"
    )
    return VobizInbound(account.auth_token, callback_path)


def _vobiz_call_control(account: "Account") -> CallControlAdapter:
    from .outbound_vobiz import VobizOrigination

    return VobizOrigination(account.auth_id, account.auth_token)


def _vobiz_inbound_routing(account: "Account") -> InboundRoutingAdapter:
    from .inbound_routing import VobizInboundRouting

    return VobizInboundRouting(account.auth_id, account.auth_token)


register_telephony_provider(TelephonyProvider(
    id="vobiz", label="Vobiz", transports=("websocket",), provider_recording=True,
    outbound_factory=_vobiz_outbound, can_originate=lambda account: bool(account.auth_id),
    details_factory=_vobiz_details, inbound_factory=_vobiz_inbound,
    call_control_factory=_vobiz_call_control, inbound_routing_factory=_vobiz_inbound_routing,
))
