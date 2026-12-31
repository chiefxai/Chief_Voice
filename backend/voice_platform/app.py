"""Inbound Vobiz pilot service."""

import asyncio
import base64
import binascii
import hashlib
import hmac
import json
import logging
import os
import re
import sqlite3
import time
from collections.abc import Awaitable, Callable
from typing import Literal
from contextlib import asynccontextmanager, closing
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlsplit
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2.id_token import fetch_id_token
from pydantic import BaseModel, Field
from jsonschema.exceptions import SchemaError
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from .bridge import Bridge, log_event
from .database import DatabaseSchemaLock, connect as db_connect
from .capacity import CallCapacity, CallRoute, CarrierAccount, capacity_call, parse_plan_limit
from .contracts import MediaAdapter, MediaClosed, ProtocolError
from .direct import DirectMedia
from .directory import Account, Customer, Directory, NumberBinding, phone_number
from .workspaces import WorkspaceStore
from .live_events import LiveEvents, stream_events
from .number_settings import NumberSettings
from .provider_profiles import ProviderProfiles, provider_catalog
from .websocket_security import normalize_websocket_security, websocket_security_rejection
from .providers import PROVIDERS, provider_label, runtime_provider
from .stage_providers import (
    STAGES, default_tts_voice, normalize_language_code, stt_language_options,
)
from .speech_adapters import has_stage_adapter, stt_adapter, wav_to_pcm24k
from .agents import AgentStore
from .knowledge_bases import KnowledgeBaseStore
from .mcp_servers import MCPServerStore
from .usage_pricing import UsagePricingStore
from .usage_meter import UsageMeterStore
from .pricing_units import customer_units_per_provider_unit, is_call_time_unit
from .credits import CreditFundingService, CreditLedgerStore
from .call_billing import InsufficientCallBalance, ensure_call_credit
from .platform_pricing import PlatformPricingStore
from .platform_call_capacity import PlatformCallCapacityStore
from .capacity_entitlements import CapacityEntitlementService
from .telephony_billing import pulse_billable_seconds
from .telephony_providers import ProviderDetailsError, get_telephony_provider
from .platform_capabilities import PlatformAgentCapabilitiesStore
from .platform_models import PlatformModelCatalogStore
from .model_discovery import ModelDiscoveryError, discover_models, supports_model_discovery
from .platform_credentials import PlatformProviderCredentialStore, PROVIDER_CREDENTIAL_FIELDS
from .tts_preview import (
    VoicePreviewError, normalize_preview_language, sample_tts_text, synthesize_voice_preview,
)
from .stage_runtime import StageAwareRuntime
from .managed_runtime import ManagedRealtimeRuntime, _sarvam_completion, _vertex_completion
from .feature_flags import FeatureFlagStore
from .auth import AuthProvider, Role, ROLES, SQLiteWorkspaceAccessStore, WorkspaceAccessStore, create_auth_provider
from .postcall_integrations import normalize_mcp_servers
from .telephony_providers import (
    InboundAdapter, InboundAnswerRequest, InboundEventKind, ProviderCallEvent,
    ProviderDetailsError, TELEPHONY_PROVIDERS, call_control_adapter, get_telephony_provider,
)
from .inbound_routing import (
    InboundRoutingConflict, InboundRoutingError, InboundRoutingService, InboundRoutingStore,
)
from .outbound import MAX_BATCH_SIZE, IdempotencyConflict, OutboundConflict, OutboundRequest, OutboundStore
from .outbound_service import OutboundDispatchModeRegistry, OutboundRateLimited, OutboundService
from .postcall import PostCallConfig, PostCallStore, run_one_job
from .prompt_templates import render_prompt, validate_prompt_values
from .postcall_service import postcall_worker, postcall_webhook_worker, ProviderAwareEvaluator
from .cloud_tasks import CloudTasksDispatcher
from .recording import PlatformRecording, recording_path
from .recording_storage import GCSRecordingStorage
from .redis_capacity import RedisCallCapacity
from .read_cache import RedisReadCache
from .store import CallRecord, CallStore
from .transcripts import TranscriptCapture
from .telemetry import (
    configure as configure_telemetry, configure_safe_logger, count, observe,
    SafeHTTPTracingMiddleware, shutdown as shutdown_telemetry, span,
)

VOBIZ_PROVIDER = "vobiz"
DEFAULT_PAGE_LIMIT = 50
MAX_PAGE_LIMIT = 100
MAX_RATE_PAGE_LIMIT = 500
MAX_PAGE_OFFSET = 1_000_000
CUSTOMER_CALLS_CACHE_TTL_SECONDS = 8
CUSTOMER_CALL_DETAIL_CACHE_TTL_SECONDS = 5
PROVIDER_USAGE_CACHE_TTL_SECONDS = 45
PLATFORM_ANALYTICS_CACHE_TTL_SECONDS = 30
MEDIA_PATH = "/telephony/media"
LEGACY_MEDIA_PATH = "/vobiz/media"


def page_metadata(total: int, limit: int, offset: int) -> dict:
    has_more = offset + limit < total
    return {"limit": limit, "offset": offset, "total": total, "has_more": has_more,
            "next_offset": offset + limit if has_more else None}


def paged_collection(key: str, items: list, total: int, limit: int, offset: int, **extra) -> dict:
    return {key: items, "pagination": page_metadata(total, limit, offset), **extra}


async def cached_read(request: Request, family: str, scope: str, params: dict,
                      ttl_seconds: int, loader: Callable[[], Awaitable[dict]]) -> dict:
    """Cache JSON reads in Redis when configured; bypass cache failures safely."""
    cache: RedisReadCache | None = getattr(request.app.state, "read_cache", None)
    if cache is None:
        return await loader()
    key = cache.key(family, scope, params)
    try:
        value = await asyncio.to_thread(cache.get, key)
        if value is not None:
            count("voice.api.read_cache", attributes={"voice.cache.family": family, "voice.cache.result": "hit"})
            return value
        count("voice.api.read_cache", attributes={"voice.cache.family": family, "voice.cache.result": "miss"})
    except Exception as exc:
        count("voice.api.read_cache", attributes={"voice.cache.family": family, "voice.cache.result": "read_error"})
        logging.getLogger("voice.bridge").warning(
            "read_cache_get_failed family=%s error_type=%s", family, type(exc).__name__,
        )
    value = await loader()
    try:
        await asyncio.to_thread(cache.set, key, value, ttl_seconds)
    except Exception as exc:
        count("voice.api.read_cache", attributes={"voice.cache.family": family, "voice.cache.result": "write_error"})
        logging.getLogger("voice.bridge").warning(
            "read_cache_set_failed family=%s error_type=%s", family, type(exc).__name__,
        )
    return value
ANSWER_PATH = "/vobiz/answer"
HANGUP_PATH = "/vobiz/hangup"
RECORDING_PATH = "/vobiz/recording-ready"
MAX_CALLBACK_BYTES = 16_384
IDENTIFIER = re.compile(r"[A-Za-z0-9_.:-]{1,128}")


@dataclass(frozen=True, slots=True)
class Settings:
    public_origin: str
    media_origin: str
    service_role: str
    cors_origins: tuple[str, ...]
    vobiz_auth_token: str
    media_secret: bytes
    operator_token: str
    runtime_url: str
    runtime_provider: str
    db_path: str
    instructions: str
    max_calls: int
    max_call_seconds: int
    runtime_max_calls: int
    call_route: CallRoute
    recording_mode: str
    recording_directory: Path
    recording_notice: str
    capacity_redis_url: str | None
    recording_gcs_bucket: str | None
    recording_gcs_prefix: str
    capacity_namespace: str
    scheduled_outbound_enabled: bool
    auth_provider: str
    auth_cookie_secure: bool
    auth_cookie_domain: str | None
    super_admin_emails: tuple[str, ...]
    runtime_audience: str | None
    speech_stt_url: str
    speech_tts_url: str

    @classmethod
    def from_environment(cls) -> "Settings":
        origin = os.environ["VOICE_PUBLIC_ORIGIN"].rstrip("/")
        parsed = urlsplit(origin)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or (
            parsed.path or parsed.query or parsed.fragment
        ):
            raise ValueError("VOICE_PUBLIC_ORIGIN must be a bare HTTPS origin")
        service_role = os.getenv("VOICE_SERVICE_ROLE", "all").strip().lower()
        if service_role not in {"all", "api", "media", "programmatic"}:
            raise ValueError("VOICE_SERVICE_ROLE must be all, api, media, or programmatic")
        media_origin = os.getenv("VOICE_MEDIA_ORIGIN", origin).rstrip("/")
        media_parsed = urlsplit(media_origin)
        if media_parsed.scheme != "https" or not media_parsed.hostname or media_parsed.username or media_parsed.password or (
            media_parsed.path or media_parsed.query or media_parsed.fragment
        ):
            raise ValueError("VOICE_MEDIA_ORIGIN must be a bare HTTPS origin")
        media_secret = os.environ["VOICE_MEDIA_SECRET"].encode()
        operator_token = os.environ["VOICE_OPERATOR_TOKEN"]
        auth_token = os.getenv("VOBIZ_AUTH_TOKEN", "")
        if len(media_secret) < 32 or len(operator_token) < 32:
            raise ValueError("Configure long, independent platform secrets")
        runtime_id = os.getenv("VOICE_RUNTIME_PROVIDER", "huggingface")
        runtime_provider(runtime_id)
        runtime_url = os.getenv("VOICE_RUNTIME_URL", "ws://127.0.0.1:8765/v1/realtime")
        runtime = urlsplit(runtime_url)
        if runtime.scheme not in {"ws", "wss"} or not runtime.hostname or runtime.username or runtime.password:
            raise ValueError("VOICE_RUNTIME_URL must be a WebSocket endpoint")
        runtime_audience = os.getenv("VOICE_RUNTIME_AUDIENCE", "").strip() or None
        if runtime_audience:
            audience = urlsplit(runtime_audience)
            if audience.scheme != "https" or not audience.hostname or audience.username or audience.password or (
                audience.path or audience.query or audience.fragment
            ):
                raise ValueError("VOICE_RUNTIME_AUDIENCE must be a bare HTTPS origin")
        speech_stt_url = os.getenv("VOICE_SPEECH_STT_URL", "").strip().rstrip("/")
        speech_tts_url = os.getenv("VOICE_SPEECH_TTS_URL", "").strip().rstrip("/")
        for name, speech_url in (("VOICE_SPEECH_STT_URL", speech_stt_url),
                                 ("VOICE_SPEECH_TTS_URL", speech_tts_url)):
            if speech_url:
                speech = urlsplit(speech_url)
                if speech.scheme != "https" or not speech.hostname or speech.username or speech.password or (
                    speech.path or speech.query or speech.fragment
                ):
                    raise ValueError(f"{name} must be a bare HTTPS origin")
        max_calls = int(os.getenv("VOICE_MAX_CALLS", "1"))
        runtime_max_calls = int(os.getenv("VOICE_RUNTIME_MAX_CALLS", "1"))
        max_seconds = int(os.getenv("VOICE_MAX_CALL_SECONDS", "1800"))
        if max_calls < 0 or runtime_max_calls < 0 or max_seconds < 1:
            raise ValueError("Use nonnegative call limits and a positive session length")
        account_ref = os.getenv("VOICE_CARRIER_ACCOUNT_REF", "default")
        if not IDENTIFIER.fullmatch(account_ref):
            raise ValueError("VOICE_CARRIER_ACCOUNT_REF must be a valid account alias")
        account = CarrierAccount(
            VOBIZ_PROVIDER, account_ref, parse_plan_limit(os.getenv("VOICE_CARRIER_MAX_CALLS", "unknown")),
        )
        route = CallRoute(
            "websocket", account, runtime_id, parse_plan_limit(os.getenv("VOICE_ROUTE_MAX_CALLS", "unlimited")),
        )
        recording_mode = os.getenv("VOICE_RECORDING_MODE", "platform").strip().lower()
        if recording_mode not in {"off", "provider", "vobiz", "platform"}:
            raise ValueError("VOICE_RECORDING_MODE must be off, provider, or platform")
        recording_dir = Path(os.getenv("VOICE_RECORDING_DIR", "data/recordings"))
        notice = os.getenv("VOICE_RECORDING_NOTICE", "This call will be recorded.").strip()
        if not 1 <= len(notice) <= 160:
            raise ValueError("VOICE_RECORDING_NOTICE must contain a short recording announcement")
        scheduled_enabled_raw = os.getenv("VOICE_SCHEDULED_OUTBOUND_ENABLED", "false").strip().lower()
        if scheduled_enabled_raw not in {"true", "false"}:
            raise ValueError("VOICE_SCHEDULED_OUTBOUND_ENABLED must be true or false")
        cookie_secure_raw = os.getenv("VOICE_AUTH_COOKIE_SECURE", "true").strip().lower()
        if cookie_secure_raw not in {"true", "false"}:
            raise ValueError("VOICE_AUTH_COOKIE_SECURE must be true or false")
        return cls(
            origin, media_origin, service_role,
            tuple(sorted({item.strip().rstrip("/") for item in os.getenv(
                "VOICE_CORS_ORIGINS",
                "http://localhost:5173,http://127.0.0.1:5173,https://voice.elvoryx.in",
            ).split(",") if item.strip()})),
            auth_token, media_secret, operator_token, runtime_url, runtime_id,
            os.getenv("VOICE_DATABASE_URL") or os.getenv("VOICE_DB_PATH", "data/calls.sqlite3"),
            os.getenv("VOICE_INSTRUCTIONS", "You are a helpful voice assistant. Answer concisely."),
            max_calls, max_seconds, runtime_max_calls, route,
            "provider" if recording_mode == "vobiz" else recording_mode, recording_dir, notice,
            os.getenv("VOICE_CAPACITY_REDIS_URL"),
            os.getenv("VOICE_RECORDING_GCS_BUCKET"),
            os.getenv("VOICE_RECORDING_GCS_PREFIX", "voice-recordings"),
            os.getenv("VOICE_CAPACITY_NAMESPACE", "voice-platform"),
            scheduled_enabled_raw == "true",
            os.getenv("VOICE_AUTH_PROVIDER", "local").strip().lower(), cookie_secure_raw == "true",
            os.getenv("VOICE_AUTH_COOKIE_DOMAIN") or None,
            tuple(sorted({email.strip().lower() for email in os.getenv("VOICE_SUPER_ADMIN_EMAILS", "").split(",") if email.strip()})),
            runtime_audience, speech_stt_url, speech_tts_url,
        )

    def ticket(self, session_id: str) -> str:
        return hmac.new(self.media_secret, session_id.encode("ascii"), hashlib.sha256).hexdigest()


@asynccontextmanager
async def lifespan(app: FastAPI):
    startup_started = time.monotonic()
    logger = logging.getLogger("voice.bridge")
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    configure_telemetry(app)
    configure_safe_logger(logger)
    log_event("instance_startup_started")
    settings = Settings.from_environment()
    schema_lock = await asyncio.to_thread(DatabaseSchemaLock, settings.db_path)
    store = CallStore(settings.db_path)
    await asyncio.to_thread(store.initialize)
    await asyncio.to_thread(settings.recording_directory.mkdir, mode=0o700, parents=True, exist_ok=True)
    directory = Directory.load(settings.call_route, settings.vobiz_auth_token)
    app.state.deployment_directory = Directory(
        list(directory.customers.values()), list(directory.accounts.values()), list(directory.numbers.values()),
    )
    workspace_store = WorkspaceStore(settings.db_path)
    workspace_access = SQLiteWorkspaceAccessStore(settings.db_path)
    platform_call_capacity = PlatformCallCapacityStore(settings.db_path)
    await asyncio.to_thread(platform_call_capacity.initialize)
    capacity_entitlements = CapacityEntitlementService(
        platform_call_capacity, workspace_access.credit_account_for_workspace,
    )
    auth_provider = create_auth_provider(settings.auth_provider, settings.db_path)
    provider_profiles = ProviderProfiles(settings.db_path)
    inbound_routing_store = InboundRoutingStore(settings.db_path)
    inbound_routing = InboundRoutingService(inbound_routing_store)
    stored_workspaces = await asyncio.to_thread(workspace_store.list)
    await asyncio.to_thread(platform_call_capacity.ensure_workspaces, [workspace["id"] for workspace in stored_workspaces])
    workspace_accounts = {}
    for workspace in stored_workspaces:
        owner_id = await asyncio.to_thread(workspace_access.credit_account_for_workspace, workspace["id"])
        workspace_accounts[workspace["id"]] = owner_id or workspace["id"]
    await asyncio.to_thread(platform_call_capacity.migrate_workspace_assignments, workspace_accounts)
    for workspace in stored_workspaces:
        if workspace["id"] in directory.customers:
            raise ValueError("Console workspace conflicts with a configured workspace")
        account_id = workspace_accounts[workspace["id"]]
        directory.customers[workspace["id"]] = Customer(
            workspace["id"], "unlimited", capacity_account_id=account_id,
            capacity_account_limit=await asyncio.to_thread(platform_call_capacity.plan_limit, account_id),
        )
    for stored_account in await asyncio.to_thread(provider_profiles.customer_vobiz_accounts):
        customer = directory.customers.get(stored_account["customer_id"])
        if customer is None:
            continue
        account = Account(
            CarrierAccount(VOBIZ_PROVIDER, stored_account["account_id"], "unlimited"),
            customer.customer_id, stored_account["auth_token"], stored_account["auth_id"],
        )
        directory.accounts[account.capacity.reference] = account
    number_settings = NumberSettings(settings.db_path)
    await asyncio.to_thread(number_settings.restore, directory)
    postcall = PostCallStore(settings.db_path)
    await asyncio.to_thread(postcall.initialize)
    agents = AgentStore(settings.db_path)
    await asyncio.to_thread(agents.initialize)
    platform_models = PlatformModelCatalogStore(settings.db_path)
    await asyncio.to_thread(platform_models.initialize)
    platform_credentials = PlatformProviderCredentialStore(settings.db_path)
    await asyncio.to_thread(platform_credentials.initialize)
    knowledge_bases = KnowledgeBaseStore(settings.db_path)
    await asyncio.to_thread(knowledge_bases.initialize)
    mcp_servers = MCPServerStore(settings.db_path)
    await asyncio.to_thread(mcp_servers.initialize)
    usage_pricing = UsagePricingStore(settings.db_path)
    await asyncio.to_thread(usage_pricing.initialize)
    platform_pricing = PlatformPricingStore(settings.db_path)
    await asyncio.to_thread(platform_pricing.initialize)
    credit_ledger = CreditLedgerStore(settings.db_path)
    await asyncio.to_thread(credit_ledger.initialize)
    credit_ledger.account_resolver = workspace_access.credit_account_for_workspace
    usage_meter = UsageMeterStore(settings.db_path)
    usage_meter.credit_ledger = credit_ledger
    usage_meter.credit_account_resolver = workspace_access.credit_account_for_workspace
    await asyncio.to_thread(usage_meter.initialize)
    workspace_owner_ids = {
        workspace["id"]: owner_id for workspace in await asyncio.to_thread(workspace_store.list)
        if (owner_id := await asyncio.to_thread(workspace_access.credit_account_for_workspace, workspace["id"]))
    }
    await asyncio.to_thread(credit_ledger.migrate_workspace_accounts, workspace_owner_ids)
    credit_funding = CreditFundingService(credit_ledger)
    platform_agent_capabilities = PlatformAgentCapabilitiesStore(settings.db_path)
    await asyncio.to_thread(platform_agent_capabilities.initialize)
    feature_flags = FeatureFlagStore(settings.db_path)
    await asyncio.to_thread(feature_flags.initialize)
    outbound = OutboundStore(settings.db_path)
    await asyncio.to_thread(outbound.initialize)
    await asyncio.to_thread(schema_lock.close)
    object_storage = (
        GCSRecordingStorage(
            settings.recording_gcs_bucket, settings.recording_gcs_prefix,
        ) if settings.recording_gcs_bucket else None
    )
    app.state.settings = settings
    app.state.store = store
    app.state.directory = directory
    app.state.number_settings = number_settings
    app.state.workspace_store = workspace_store
    app.state.platform_call_capacity = platform_call_capacity
    app.state.capacity_entitlements = capacity_entitlements
    app.state.auth_provider = auth_provider
    app.state.workspace_access = workspace_access
    app.state.provider_profiles = provider_profiles
    app.state.inbound_routing_store = inbound_routing_store
    app.state.inbound_routing = inbound_routing
    app.state.number_settings_lock = asyncio.Lock()
    app.state.inbound_routing_lock = asyncio.Lock()
    app.state.postcall = postcall
    app.state.postcall_tasks = (
        CloudTasksDispatcher.from_environment() if settings.service_role in {"all", "api", "programmatic"} else None
    )
    app.state.programmatic_outbound_tasks = (
        CloudTasksDispatcher.from_environment("VOICE_OUTBOUND_TASKS")
        if settings.service_role == "programmatic" else None
    )
    app.state.agents = agents
    app.state.platform_models = platform_models
    app.state.platform_credentials = platform_credentials
    app.state.knowledge_bases = knowledge_bases
    app.state.mcp_servers = mcp_servers
    app.state.usage_pricing = usage_pricing
    app.state.platform_pricing = platform_pricing
    app.state.credit_ledger = credit_ledger
    app.state.credit_funding = credit_funding
    app.state.usage_meter = usage_meter
    app.state.platform_agent_capabilities = platform_agent_capabilities
    app.state.feature_flags = feature_flags
    app.state.outbound = outbound
    app.state.recording_storage = object_storage
    app.state.live_events = LiveEvents(settings.capacity_redis_url, settings.capacity_namespace)
    await app.state.live_events.start()
    app.state.read_cache = (
        RedisReadCache(settings.capacity_redis_url, settings.capacity_namespace)
        if settings.capacity_redis_url and settings.service_role in {"all", "api"} else None
    )
    app.state.directory_lock = asyncio.Lock()
    app.state.capacity = (
        RedisCallCapacity(settings.capacity_redis_url, settings.max_calls, {settings.runtime_provider: settings.runtime_max_calls},
                          namespace=settings.capacity_namespace)
        if settings.capacity_redis_url else CallCapacity(settings.max_calls, {settings.runtime_provider: settings.runtime_max_calls})
    )
    app.state.admission_lock = asyncio.Lock()
    app.state.provider_cost_tasks = set()
    callback_origin = os.getenv("VOICE_OUTBOUND_CALLBACK_ORIGIN", settings.public_origin).rstrip("/")
    dispatcher = OutboundService(
        app.state, callback_origin, settings.runtime_provider, settings.max_call_seconds,
        OutboundDispatchModeRegistry.standard(scheduled_enabled=settings.scheduled_outbound_enabled),
    )
    app.state.outbound_dispatcher = dispatcher
    if settings.service_role in {"all", "api"}:
        await dispatcher.restore("api")
    elif settings.service_role == "programmatic":
        if app.state.programmatic_outbound_tasks is None:
            raise ValueError("Programmatic service requires outbound Cloud Tasks configuration")
        await dispatcher.restore("programmatic")
    for record in await asyncio.to_thread(store.open_carrier_calls):
        binding = directory.numbers.get(record.number_id)
        if binding is None or binding.account.scope != record.provider:
            raise ValueError("An active carrier call requires its original configured number")
        await capacity_call(app.state.capacity, "restore", record.session_id, binding.route(settings.runtime_provider))
    if settings.service_role in {"all", "api"}:
        for record in await asyncio.to_thread(store.open_direct_calls):
            await asyncio.to_thread(store.close_stream, record.session_id, record.stream_id, "server_restarted")
            await asyncio.to_thread(
                store.observe_hangup, record.provider, record.provider_call_id,
                customer_id=record.customer_id, number_id=None, channel=record.channel, outcome="failed",
            )
            await finish_postcall_session(app.state, record.customer_id, record.session_id, "server_restarted")
            await capacity_call(app.state.capacity, "release", record.session_id)
            log_event("direct_session_recovered_after_restart", session_id=record.session_id)
    reconciled = await reconcile_capacity_sessions(app.state.capacity, store)
    if reconciled:
        log_event("stale_capacity_reservations_reconciled", count=reconciled, phase="startup")
    workers = []
    if settings.service_role in {"all", "api"}:
        workers.extend([
            asyncio.create_task(dispatcher.run()),
            asyncio.create_task(expire_unconnected_direct_sessions(app.state)),
        ])
        if app.state.postcall_tasks:
            workers.extend([
                asyncio.create_task(postcall_task_dispatcher(app.state)),
                asyncio.create_task(postcall_webhook_worker(postcall)),
            ])
        else:
            workers.append(asyncio.create_task(postcall_worker(postcall, usage_meter, platform_pricing)))
    log_event("instance_ready", service_role=settings.service_role,
              startup_duration_ms=max(0, round((time.monotonic() - startup_started) * 1000)))
    try:
        yield
    finally:
        shutdown_started = time.monotonic()
        log_event("instance_shutdown_started", service_role=settings.service_role)
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
        for task in tuple(app.state.provider_cost_tasks):
            task.cancel()
        await asyncio.gather(*app.state.provider_cost_tasks, return_exceptions=True)
        if getattr(app.state.capacity, "blocking", False):
            await asyncio.to_thread(app.state.capacity.close)
        read_cache = getattr(app.state, "read_cache", None)
        if read_cache is not None:
            await asyncio.to_thread(read_cache.close)
        await app.state.live_events.close()
        log_event("instance_shutdown_completed", service_role=settings.service_role,
                  shutdown_duration_ms=max(0, round((time.monotonic() - shutdown_started) * 1000)))
        shutdown_telemetry()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


async def reserve_with_capacity_reconciliation(capacity, store, session_id: str, route: CallRoute,
                                               **options) -> str | None:
    blocked = await capacity_call(capacity, "reserve", session_id, route, **options)
    if blocked is None:
        return None
    released = await reconcile_capacity_sessions(capacity, store)
    if released:
        log_event("stale_capacity_reservations_reconciled", count=released)
        return await capacity_call(capacity, "reserve", session_id, route, **options)
    return blocked


async def reconcile_capacity_sessions(capacity, store) -> int:
    active_ids, stale_ids = await asyncio.gather(
        asyncio.to_thread(store.active_capacity_session_ids),
        asyncio.to_thread(store.stale_capacity_session_ids),
    )
    return await capacity_call(capacity, "reconcile_active", active_ids, stale_ids)


async def refresh_directory(state) -> Directory:
    """Reload tenant provider accounts and phone routes from the shared database."""
    async with state.directory_lock:
        base: Directory = state.deployment_directory
        directory = Directory(
            list(base.customers.values()), list(base.accounts.values()), list(base.numbers.values()),
        )
        workspaces = await asyncio.to_thread(state.workspace_store.list)
        async def load_workspace(workspace):
            account_id = await asyncio.to_thread(
                state.capacity_entitlements.account_id_for_workspace, workspace["id"],
            )
            limit = await asyncio.to_thread(state.platform_call_capacity.plan_limit, account_id)
            return workspace, account_id, limit

        workspace_rows = await asyncio.gather(*(load_workspace(workspace) for workspace in workspaces))
        for workspace, account_id, limit in workspace_rows:
            if workspace["id"] in directory.customers:
                raise ValueError("Console workspace conflicts with a configured workspace")
            directory.customers[workspace["id"]] = Customer(
                workspace["id"], "unlimited", capacity_account_id=account_id,
                capacity_account_limit=limit,
            )
        accounts = await asyncio.to_thread(state.provider_profiles.customer_vobiz_accounts)
        for stored_account in accounts:
            customer = directory.customers.get(stored_account["customer_id"])
            if customer is None:
                continue
            account = Account(
                CarrierAccount(VOBIZ_PROVIDER, stored_account["account_id"], "unlimited"),
                customer.customer_id, stored_account["auth_token"], stored_account["auth_id"],
            )
            directory.accounts[account.capacity.reference] = account
        await asyncio.to_thread(state.number_settings.restore, directory)
        state.directory = directory
        return directory


@app.middleware("http")
async def refresh_shared_provider_directory(request: Request, call_next):
    path = request.url.path
    if (path.startswith("/customers/") or path.startswith("/vobiz/")
            or path.startswith("/programmatic/")
            or path.startswith("/programmatic-callbacks/")
            or path.startswith("/internal/tasks/programmatic-outbound/")):
        refresh_started = time.perf_counter()
        await refresh_directory(request.app.state)
        if path.startswith("/vobiz/") or path.startswith("/programmatic-callbacks/"):
            log_event("provider_directory_refresh_completed", duration_ms=round(
                (time.perf_counter() - refresh_started) * 1000),
            )
    return await call_next(request)


class DeploymentRoleMiddleware:
    """Expose HTTP routes on the API service and media sockets on the media service."""

    def __init__(self, app):
        self.app = app
        self.role = os.getenv("VOICE_SERVICE_ROLE", "all").strip().lower()

    async def __call__(self, scope, receive, send):
        scope_type = scope.get("type")
        path = scope.get("path", "")
        if self.role == "api" and scope_type == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if self.role == "api" and scope_type == "http" and (
            path.startswith("/programmatic/")
            or path.startswith("/programmatic-callbacks/")
            or path.startswith("/internal/tasks/programmatic-outbound/")
        ):
            body = b"Not found"
            await send({"type": "http.response.start", "status": 404,
                        "headers": [(b"content-type", b"text/plain; charset=utf-8"),
                                    (b"content-length", str(len(body)).encode())]})
            await send({"type": "http.response.body", "body": body})
            return
        if self.role == "programmatic" and scope_type == "http" and path not in {"/health", "/readyz"} and not (
            path.startswith("/programmatic/customers/")
            or path.startswith("/programmatic-callbacks/vobiz/outbound/")
            or path.startswith("/internal/tasks/programmatic-outbound/")
            or path in {ANSWER_PATH, HANGUP_PATH, RECORDING_PATH}
            or re.fullmatch(r"/vobiz/accounts/[^/]+/(answer|hangup|recording-ready)", path)
        ):
            body = b"Not found"
            await send({"type": "http.response.start", "status": 404,
                        "headers": [(b"content-type", b"text/plain; charset=utf-8"),
                                    (b"content-length", str(len(body)).encode())]})
            await send({"type": "http.response.body", "body": body})
            return
        if self.role == "programmatic" and scope_type == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if self.role == "media":
            inbound_callback = (
                path in {ANSWER_PATH, HANGUP_PATH, RECORDING_PATH}
                or re.fullmatch(r"/vobiz/accounts/[^/]+/(answer|hangup|recording-ready)", path)
            )
            allowed_http = (
                path in {"/health", "/readyz"}
                or (scope.get("method") == "POST" and inbound_callback)
            )
            if scope_type == "http" and not allowed_http:
                body = b"Not found"
                await send({"type": "http.response.start", "status": 404,
                            "headers": [(b"content-type", b"text/plain; charset=utf-8"),
                                        (b"content-length", str(len(body)).encode())]})
                await send({"type": "http.response.body", "body": body})
                return
            if scope_type == "websocket" and not (
                path.startswith(MEDIA_PATH + "/")
                or path.startswith(LEGACY_MEDIA_PATH + "/")
                or path.startswith("/media/direct/")
                or re.fullmatch(r"/customers/[^/]+/events", path)
            ):
                await send({"type": "websocket.close", "code": 1008})
                return
        await self.app(scope, receive, send)


app.add_middleware(DeploymentRoleMiddleware)
configure_telemetry(app)
app.add_middleware(SafeHTTPTracingMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        item.strip().rstrip("/") for item in os.getenv(
            "VOICE_CORS_ORIGINS",
            "http://localhost:5173,http://127.0.0.1:5173,https://voice.elvoryx.in",
        ).split(",") if item.strip()
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


async def expire_unconnected_direct_sessions(state) -> None:
    """Seal unused web/mobile tickets so they do not look like live sessions."""
    while True:
        cutoff = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat(timespec="milliseconds")
        try:
            records = await asyncio.to_thread(state.store.unconnected_direct_calls, cutoff)
            for record in records:
                expired = await asyncio.to_thread(state.store.expire_direct_call, record.session_id)
                if expired is None:
                    continue
                await finish_postcall_session(
                    state, expired.customer_id, expired.session_id, "media_never_connected",
                )
                await capacity_call(state.capacity, "release", expired.session_id)
                log_event("direct_session_expired", session_id=expired.session_id)
        except Exception:
            log_event("direct_session_expiry_worker_error")
            count("voice.worker.errors", attributes={"voice.worker": "direct_session_expiry"})
        await asyncio.sleep(5)


async def charge_telephony_call(state, call: CallRecord) -> None:
    if call.channel != "telephony":
        return
    binding = state.directory.numbers.get(call.number_id) if call.number_id else None
    # Customer-owned carrier accounts bill their workspace directly. ChiefVoice
    # only meters carrier credits for numbers on platform-owned accounts.
    if binding is None or binding.account.owner_customer_id is not None:
        return
    direction = "outbound" if call.outbound_job_id else "inbound"
    metric = f"{direction}_minute"
    try:
        pricing = await asyncio.to_thread(state.platform_pricing.get)
        provider_id = call.provider.split("@", 1)[0]
        rate = next((item for item in pricing["rates"]
                     if item["category"] == "telephony" and item["provider_id"] == provider_id
                     and item["metric"] == metric), None)
        duration = call.duration_seconds if call.duration_seconds is not None else call.bill_duration_seconds
        billable_seconds = pulse_billable_seconds(
            duration,
            rate.get("first_pulse_seconds") if rate else None,
            rate.get("incremental_pulse_seconds") if rate else None,
        )
        if rate and rate.get("customer_price") is not None and billable_seconds:
            credit_account_id = await asyncio.to_thread(state.workspace_access.credit_account_for_workspace, call.customer_id)
            await asyncio.to_thread(state.credit_ledger.charge_usage, credit_account_id or call.customer_id, [{
                "event_id": f"call:{call.session_id}:telephony",
                "category": "telephony", "provider_id": call.provider,
                "model_id": call.provider, "metric": metric,
                "quantity": billable_seconds / 60,
                "customer_rate": rate["customer_price"], "currency": pricing["currency"],
            }])
    except Exception as exc:
        log_event("telephony_credit_charge_failed", session_id=call.session_id,
                  error_type=type(exc).__name__)


async def finish_postcall_session(
    state, customer_id: str, session_id: str, capture_error: str | None = None,
) -> None:
    """Persist a completed transcript, then hand any evaluation job to Cloud Tasks."""
    # Billable carrier duration is available independently of media runtime
    # usage. Snapshot the configured provider-specific customer rate once per
    # call; the ledger idempotency key makes webhook/recovery retries safe.
    call = await asyncio.to_thread(state.store.get, session_id)
    if call:
        await charge_telephony_call(state, call)
    job_id = await asyncio.to_thread(state.postcall.finish_session, customer_id, session_id, capture_error)
    dispatcher: CloudTasksDispatcher | None = getattr(state, "postcall_tasks", None)
    if not job_id or dispatcher is None:
        return
    try:
        await asyncio.to_thread(dispatcher.enqueue_evaluation, job_id)
        await asyncio.to_thread(state.postcall.mark_task_enqueued, job_id)
    except Exception as exc:
        # The durable queued job remains unmarked and the dispatcher loop will retry it.
        log_event("postcall_task_enqueue_failed", job_id=job_id, error_type=type(exc).__name__)
        count("voice.worker.errors", attributes={"voice.worker": "postcall_task_dispatch"})


async def postcall_task_dispatcher(state) -> None:
    """Recover enqueue failures and jobs created while the API was restarting."""
    dispatcher: CloudTasksDispatcher = state.postcall_tasks
    while True:
        try:
            job_ids = await asyncio.to_thread(state.postcall.pending_task_ids)
            enqueued = 0
            for job_id in job_ids:
                try:
                    await asyncio.to_thread(dispatcher.enqueue_evaluation, job_id)
                    await asyncio.to_thread(state.postcall.mark_task_enqueued, job_id)
                    enqueued += 1
                except Exception as exc:
                    log_event("postcall_task_enqueue_failed", job_id=job_id, error_type=type(exc).__name__)
                    count("voice.worker.errors", attributes={"voice.worker": "postcall_task_dispatch"})
                    break
        except Exception:
            enqueued = 0
            log_event("postcall_task_dispatcher_error")
            count("voice.worker.errors", attributes={"voice.worker": "postcall_task_dispatch"})
        await asyncio.sleep(0.1 if enqueued else 1)


@app.post("/internal/tasks/postcall/{job_id}")
async def run_postcall_task(job_id: str, request: Request) -> dict[str, str]:
    """Cloud Tasks callback; only a verified Cloud Tasks OIDC token may invoke it."""
    dispatcher: CloudTasksDispatcher | None = getattr(request.app.state, "postcall_tasks", None)
    if dispatcher is None:
        raise HTTPException(404)
    authorization = request.headers.get("authorization")
    verified = await asyncio.to_thread(dispatcher.verify_token, authorization)
    if not verified:
        raise HTTPException(401, "A valid Cloud Tasks identity token is required")
    engine = os.getenv("VOICE_POSTCALL_ENGINE", "langchain").strip().lower()
    if engine not in {"langchain", "openai_compat"}:
        raise HTTPException(503, "Post-call evaluation is not configured")
    has_endpoint = bool(os.getenv("VOICE_POSTCALL_URL")) or any(
        os.getenv(f"VOICE_POSTCALL_{provider}_URL") for provider in ("SARVAM", "GCP")
    )
    if not has_endpoint:
        raise HTTPException(503, "Post-call evaluation is not configured")
    try:
        worked = await asyncio.to_thread(
            run_one_job, request.app.state.postcall, ProviderAwareEvaluator(engine), 120, job_id,
            request.app.state.usage_meter, request.app.state.platform_pricing,
        )
    except Exception:
        log_event("postcall_task_execution_error", job_id=job_id)
        count("voice.worker.errors", attributes={"voice.worker": "postcall_task"})
        raise HTTPException(500, "Post-call task failed")
    job = await asyncio.to_thread(request.app.state.postcall.get_job_by_id, job_id)
    if job is None:
        return {"status": "missing"}
    return {"status": job.status if worked else "already_claimed_or_complete"}


async def provider_form(request: Request, path: str, account: Account) -> dict[str, str]:
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != (
        "application/x-www-form-urlencoded"
    ):
        raise HTTPException(415)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_CALLBACK_BYTES:
            raise HTTPException(413)
        body.extend(chunk)
    try:
        pairs = parse_qsl(body.decode("utf-8"), keep_blank_values=True, max_num_fields=128, errors="strict")
    except (ValueError, UnicodeError) as exc:
        raise HTTPException(400) from exc
    form = dict(pairs)
    settings: Settings = request.app.state.settings
    adapter = inbound_adapter(account)
    with span("voice.telephony.callback.verify", {"voice.provider": account.capacity.provider}):
        verified = len(form) == len(pairs) and adapter.verify_callback(
            settings.public_origin + path, request.headers, form,
        )
    if not verified:
        log_event("telephony.webhook.rejected", callback=path, provider=account.capacity.provider)
        count("voice.telephony.callbacks", attributes={
            "voice.provider": account.capacity.provider, "voice.outcome": "rejected",
        })
        raise HTTPException(403)
    count("voice.telephony.callbacks", attributes={
        "voice.provider": account.capacity.provider, "voice.outcome": "verified",
    })
    return form


def inbound_adapter(account: Account) -> InboundAdapter:
    provider = get_telephony_provider(account.capacity.provider)
    if provider is None or provider.inbound_factory is None:
        raise HTTPException(501, "This telephony provider does not support inbound calls")
    try:
        return provider.inbound_factory(account)
    except ValueError as exc:
        raise HTTPException(422, "Provider account credentials are not configured") from exc


def parse_provider_callback(
    account: Account, form: dict[str, str], kind: InboundEventKind,
) -> ProviderCallEvent:
    try:
        with span("voice.telephony.callback.normalize", {
            "voice.provider": account.capacity.provider, "voice.telephony.event": kind,
        }):
            return inbound_adapter(account).parse_callback(form, kind)
    except ProtocolError as exc:
        raise HTTPException(422, "Invalid provider callback") from exc


async def verified_provider_callback(
    request: Request, account: Account, kind: InboundEventKind,
) -> ProviderCallEvent:
    form = await provider_form(request, request.url.path, account)
    event = parse_provider_callback(account, form, kind)
    count("voice.telephony.callbacks", attributes={
        "voice.provider": account.capacity.provider, "voice.telephony.event": kind,
        "voice.outcome": "normalized",
    })
    return event


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/readyz")
async def readiness(request: Request) -> JSONResponse:
    """Report whether the service can reach its configured durable dependencies."""
    settings: Settings = request.app.state.settings
    checks = {"database": "ok", "capacity": "ok"}
    try:
        def check_database() -> None:
            with closing(db_connect(settings.db_path, timeout=2)) as db:
                db.execute("SELECT 1").fetchone()
        await asyncio.to_thread(check_database)
    except Exception:
        checks["database"] = "unavailable"
    capacity = request.app.state.capacity
    if getattr(capacity, "blocking", False):
        try:
            await asyncio.to_thread(capacity.redis.ping)
        except Exception:
            checks["capacity"] = "unavailable"
    status = "ready" if all(value == "ok" for value in checks.values()) else "not_ready"
    return JSONResponse({"status": status, "checks": checks}, status_code=200 if status == "ready" else 503)


def carrier_account(
    request: Request, account_ref: str | None = None, provider_id: str = VOBIZ_PROVIDER,
) -> Account:
    directory: Directory = request.app.state.directory
    account = (
        directory.accounts.get(account_ref) if account_ref is not None
        else next((item for item in directory.accounts.values() if item.legacy), None)
    )
    provider = get_telephony_provider(account.capacity.provider) if account else None
    if (account is None or account.capacity.provider != provider_id
            or provider is None or provider.inbound_factory is None):
        raise HTTPException(404, "Carrier account unavailable")
    return account


def callback_binding(request: Request, account: Account, event: ProviderCallEvent) -> NumberBinding:
    directory: Directory = request.app.state.directory
    binding = directory.inbound(account, event.to_number or "")
    if binding is None:
        raise HTTPException(404, "Number unavailable")
    return binding


async def answer_call(
    request: Request, account: Account, binding: NumberBinding, event: ProviderCallEvent,
    job_id=None, recording_override: str | None = None,
) -> Response:
    with span("voice.call.answer_callback", {
        "voice.provider": account.capacity.provider,
        "voice.channel": "telephony",
        "voice.direction": "outbound" if job_id else "inbound",
    }):
        return await _answer_call(request, account, binding, event, job_id, recording_override)


async def _answer_call(
    request: Request, account: Account, binding: NumberBinding, event: ProviderCallEvent,
    job_id=None, recording_override: str | None = None,
) -> Response:
    settings: Settings = request.app.state.settings
    adapter = inbound_adapter(account)
    store: CallStore = request.app.state.store
    capacity: CallCapacity = request.app.state.capacity
    postcall: PostCallStore = request.app.state.postcall
    if job_id is None and not request.app.state.feature_flags.is_enabled("inbound"):
        # Reject newly arriving calls when inbound service is disabled, while
        # allowing a provider retry for a call that was already admitted.
        existing = await asyncio.to_thread(store.get_provider_call, account.scope, event.call_id)
        if existing is None:
            rejected = adapter.render_reject()
            return Response(rejected.body, media_type=rejected.media_type)
    if job_id is not None and recording_override is None:
        recording_override = await asyncio.to_thread(
            request.app.state.outbound.recording_mode_for_job, job_id,
        )
    async with request.app.state.admission_lock:
        if job_id is None:
            existing_inbound = await asyncio.to_thread(store.get_provider_call, account.scope, event.call_id)
            if existing_inbound is None:
                assigned_agent = await asyncio.to_thread(
                    request.app.state.agents.get_inbound_for_number,
                    binding.customer.customer_id, binding.number_id,
                )
                try:
                    await ensure_call_credit(
                        request.app.state, binding.customer.customer_id, assigned_agent,
                        telephony_provider=(account.capacity.provider
                                            if account.owner_customer_id is None else None),
                        telephony_direction="inbound",
                    )
                except InsufficientCallBalance as exc:
                    log_event("call_credit_admission_rejected", channel="telephony", direction="inbound",
                              reason="insufficient_credits", currency=exc.currency)
                    rejected = adapter.render_reject()
                    return Response(rejected.body, media_type=rejected.media_type)
                admitted, _retry_after = await asyncio.to_thread(
                    request.app.state.capacity_entitlements.consume_call_starts, binding.customer.customer_id, 1,
                )
                if not admitted:
                    rejected = adapter.render_reject()
                    return Response(rejected.body, media_type=rejected.media_type)
        record = await asyncio.to_thread(
            store.observe_answer, account.scope, event.call_id,
            customer_id=binding.customer.customer_id, number_id=binding.number_id, outbound_job_id=job_id,
            created_by_user_id=await asyncio.to_thread(request.app.state.outbound.creator_for_job, job_id) if job_id else None,
        )
        if record.customer_id != binding.customer.customer_id or record.number_id != binding.number_id or record.outbound_job_id != job_id:
            raise HTTPException(409, "Call route mismatch")
        log_event("answer_callback_received", session_id=record.session_id)
        if record.state in {"ended", "media_closed", "rejected"}:
            rejected = adapter.render_reject()
            return Response(rejected.body, media_type=rejected.media_type)
        recording_notice_enabled = True
        if record.state == "answered":
            if not ticket_valid(record.answered_observed_at):
                rejected = adapter.render_reject()
                return Response(rejected.body, media_type=rejected.media_type)
            route = binding.route(settings.runtime_provider)
            customer_mode = await asyncio.to_thread(store.get_customer_recording_mode, record.customer_id)
            recording_mode = recording_override or customer_mode or binding.customer.recording_mode or settings.recording_mode
            recording_notice_enabled = await asyncio.to_thread(
                store.get_customer_recording_notice_enabled, record.customer_id,
            )
            if job_id:
                bound = await capacity_call(capacity, "bind", job_id, record.session_id, route)
                blocked_by = None if bound else "outbound_reservation"
            else:
                blocked_by = await reserve_with_capacity_reconciliation(
                    capacity, store, record.session_id, route,
                    reservation_seconds=45 if recording_mode != "off" else None,
                )
            if blocked_by is not None:
                await asyncio.to_thread(store.reject_admission, record.session_id, blocked_by)
                log_event("call_capacity_rejected", session_id=record.session_id, scope=blocked_by)
                request.app.state.live_events.publish(record.customer_id, "call.rejected", record.session_id)
                rejected = adapter.render_reject()
                return Response(rejected.body, media_type=rejected.media_type)
            recording = await asyncio.to_thread(store.configure_recording, record.session_id, recording_mode)
            assigned_agent = None
            if job_id:
                agent_id = await asyncio.to_thread(request.app.state.outbound.agent_id_for_job, job_id)
                if agent_id:
                    assigned_agent = await asyncio.to_thread(request.app.state.agents.get, record.customer_id, agent_id)
                    if assigned_agent:
                        assigned_agent = dict(assigned_agent)
                        assigned_agent["prompt_variables"] = await asyncio.to_thread(
                            request.app.state.outbound.prompt_variables_for_job, job_id,
                        )
            else:
                assigned_agent = await asyncio.to_thread(
                    request.app.state.agents.get_inbound_for_number, record.customer_id, binding.number_id,
                )
            agent_config = await agent_post_call_config(request.app.state, record.customer_id, assigned_agent)
            if assigned_agent:
                assigned_agent = materialize_live_prompt(assigned_agent)
            await asyncio.to_thread(
                postcall.start_session, record.customer_id, record.session_id,
                assigned_agent["id"] if assigned_agent else None, agent_config, assigned_agent,
            )
            request.app.state.live_events.publish(
                record.customer_id, "call.answered" if job_id else "call.incoming", record.session_id,
            )
        else:
            recording = await asyncio.to_thread(store.get_recording, record.session_id)
    origin = settings.media_origin.removeprefix("https://")
    url = f"wss://{origin}{MEDIA_PATH}/{account.capacity.provider}/{record.session_id}/{settings.ticket(record.session_id)}"
    response = adapter.render_answer(InboundAnswerRequest(
        media_url=url,
        recording_notice=(settings.recording_notice if record.state == "answered" and recording.mode != "off"
                          and recording_notice_enabled else None),
        recording_callback=(
            settings.public_origin + adapter.recording_callback_path()
            if record.state == "answered" and recording.mode == "provider" else None
        ),
        recording_limit_seconds=settings.max_call_seconds + 15,
    ))
    return Response(response.body, media_type=response.media_type)


@app.post(ANSWER_PATH)
@app.post("/vobiz/accounts/{account_ref}/answer")
async def answer(request: Request, account_ref: str | None = None) -> Response:
    account = carrier_account(request, account_ref)
    event = await verified_provider_callback(request, account, "answer")
    return await answer_call(request, account, callback_binding(request, account, event), event)


def call_outcome(event: ProviderCallEvent, record: CallRecord | None) -> str | None:
    if event.outcome in {"busy", "voicemail", "failed"}:
        return event.outcome
    if record and record.admission_rejected_reason:
        return "failed"
    if event.outcome == "completed" or (record and record.answered_observed_at and event.normal_clearing):
        return "completed"
    return None


async def hangup_call(request: Request, account: Account, binding: NumberBinding, event: ProviderCallEvent, job_id=None) -> Response:
    with span("voice.call.hangup_callback", {
        "voice.provider": account.capacity.provider,
        "voice.channel": "telephony",
        "voice.direction": "outbound" if job_id else "inbound",
    }):
        return await _hangup_call(request, account, binding, event, job_id)


async def _hangup_call(request: Request, account: Account, binding: NumberBinding, event: ProviderCallEvent, job_id=None) -> Response:
    store: CallStore = request.app.state.store
    postcall: PostCallStore = request.app.state.postcall
    carrier_id = event.call_id
    async with request.app.state.admission_lock:
        existing = await asyncio.to_thread(store.get_provider_call, account.scope, carrier_id)
        if existing and (existing.customer_id != binding.customer.customer_id or existing.number_id != binding.number_id):
            raise HTTPException(409, "Call route mismatch")
        record = await asyncio.to_thread(
            store.observe_hangup, account.scope, carrier_id,
            event.duration_seconds, event.billable_seconds,
            customer_id=binding.customer.customer_id, number_id=binding.number_id, outbound_job_id=job_id,
            outcome=call_outcome(event, existing),
            created_by_user_id=await asyncio.to_thread(request.app.state.outbound.creator_for_job, job_id) if job_id else None,
        )
        await charge_telephony_call(request.app.state, record)
        capacity: CallCapacity = request.app.state.capacity
        if job_id:
            await capacity_call(capacity, "release", job_id)
        await capacity_call(capacity, "release", record.session_id, pending_only=True)
        if not record.stream_id:
            await asyncio.to_thread(postcall.start_session, record.customer_id, record.session_id)
            await finish_postcall_session(request.app.state, record.customer_id, record.session_id)
        request.app.state.live_events.publish(record.customer_id, "call.ended", record.session_id)
    schedule_provider_cost_lookup(request.app.state, account, record)
    log_event(
        "hangup_callback_received",
        session_id=record.session_id,
        duration_seconds=record.duration_seconds,
        bill_duration_seconds=record.bill_duration_seconds,
    )
    call_attributes = {
        "voice.provider": account.capacity.provider,
        "voice.direction": "outbound" if job_id else "inbound",
        "voice.outcome": record.outcome if record.outcome in {"completed", "busy", "voicemail", "failed"} else "unknown",
    }
    if record.duration_seconds is not None:
        observe("voice.call.reported.duration", record.duration_seconds, unit="s", attributes=call_attributes)
    if record.bill_duration_seconds is not None:
        observe("voice.call.billable.duration", record.bill_duration_seconds, unit="s", attributes=call_attributes)
    count("voice.call.ended", attributes=call_attributes)
    return Response(status_code=204)


def schedule_provider_cost_lookup(state, account: Account, record) -> None:
    """Queue best-effort provider CDR reconciliation without delaying hangup ACK."""
    provider = get_telephony_provider(account.capacity.provider)
    if not provider or not provider.details_factory:
        return
    task = asyncio.create_task(fetch_provider_call_cost(state, account, record))
    tasks = getattr(state, "provider_cost_tasks", None)
    if tasks is not None:
        tasks.add(task)
        task.add_done_callback(tasks.discard)


async def fetch_provider_call_cost(state, account: Account, record) -> None:
    provider = get_telephony_provider(account.capacity.provider)
    if not provider or not provider.details_factory:
        return
    start = datetime.fromisoformat(record.answered_observed_at or record.hangup_observed_at or datetime.now(timezone.utc).isoformat())
    start_date = (start - timedelta(days=1)).date().isoformat()
    end_date = (start + timedelta(days=1)).date().isoformat()
    await asyncio.to_thread(state.store.update_provider_cost, record.provider, record.provider_call_id,
                            cost=None, currency=None, status="pending")
    try:
        adapter = provider.details_factory(account)
    except Exception:
        await asyncio.to_thread(state.store.update_provider_cost, record.provider, record.provider_call_id,
                                cost=None, currency=None, status="failed")
        return
    for delay in (0, 3, 10, 25):
        if delay:
            await asyncio.sleep(delay)
        try:
            usage = await adapter.fetch_call_cost(record.provider_call_id, start_date, end_date)
            if usage and usage.cost is not None:
                await asyncio.to_thread(state.store.update_provider_cost, record.provider, record.provider_call_id,
                                        cost=usage.cost, currency=usage.currency, status="available")
                return
        except (ProviderDetailsError, ValueError, OSError):
            pass
    await asyncio.to_thread(state.store.update_provider_cost, record.provider, record.provider_call_id,
                            cost=None, currency=None, status="unavailable")


@app.post(HANGUP_PATH)
@app.post("/vobiz/accounts/{account_ref}/hangup")
async def hangup(request: Request, account_ref: str | None = None) -> Response:
    account = carrier_account(request, account_ref)
    event = await verified_provider_callback(request, account, "hangup")
    existing = await asyncio.to_thread(request.app.state.store.get_provider_call, account.scope, event.call_id)
    if existing:
        binding = request.app.state.directory.numbers.get(existing.number_id)
        if not binding or binding.account.scope != account.scope:
            raise HTTPException(404, "Number unavailable")
        if existing.outbound_job_id:
            try:
                await asyncio.to_thread(request.app.state.outbound.mark_callback, existing.outbound_job_id,
                                        "ended", event.call_id)
            except OutboundConflict as exc:
                raise HTTPException(409, "Carrier call identity mismatch") from exc
            return await hangup_call(request, account, binding, event, existing.outbound_job_id)
    else:
        binding = callback_binding(request, account, event)
    return await hangup_call(request, account, binding, event)


@app.post("/vobiz/outbound/{job_id}/{event}")
@app.post("/programmatic-callbacks/vobiz/outbound/{job_id}/{event}")
async def outbound_callback(request: Request, job_id: UUID, event: str) -> Response:
    if event not in {"ring", "answer", "hangup"}:
        raise HTTPException(404)
    store: OutboundStore = request.app.state.outbound
    job = await asyncio.to_thread(store.get_job, str(job_id))
    if job is None:
        raise HTTPException(404, "Outbound request unavailable")
    try:
        binding = request.app.state.outbound_dispatcher.binding(job.customer_id, job.number_id)
    except LookupError as exc:
        raise HTTPException(404) from exc
    event_kind: InboundEventKind = {"ring": "ring", "answer": "answer", "hangup": "hangup"}[event]
    provider_event = await verified_provider_callback(request, binding.account, event_kind)
    try:
        updated = await asyncio.to_thread(
            store.mark_callback, job.job_id, {"ring": "ringing", "answer": "answered", "hangup": "ended"}[event],
            provider_event.call_id,
        )
    except OutboundConflict as exc:
        raise HTTPException(409, "Carrier call identity mismatch") from exc
    if event == "ring":
        return Response(status_code=204)
    if updated is None or (event == "answer" and updated.status == "ended"):
        rejected = inbound_adapter(binding.account).render_reject()
        return Response(rejected.body, media_type=rejected.media_type)
    if event == "answer":
        return await answer_call(request, binding.account, binding, provider_event, job.job_id)
    return await hangup_call(request, binding.account, binding, provider_event, job.job_id)


def require_operator(request: Request) -> None:
    with span("voice.authz.operator"):
        settings: Settings = request.app.state.settings
        authorized = f"Bearer {settings.operator_token}".encode()
        if not hmac.compare_digest(request.headers.get("authorization", "").encode(), authorized):
            count("voice.authz.decisions", attributes={"voice.outcome": "denied", "http.status_code": 401})
            raise HTTPException(401)
        count("voice.authz.decisions", attributes={"voice.outcome": "allowed", "voice.role": "operator"})


@app.post(RECORDING_PATH)
@app.post("/vobiz/accounts/{account_ref}/recording-ready")
async def recording_ready(request: Request, account_ref: str | None = None) -> Response:
    account = carrier_account(request, account_ref)
    with span("voice.recording.provider_callback", {"voice.provider": account.capacity.provider}):
        return await _recording_ready(request, account)


async def _recording_ready(request: Request, account: Account) -> Response:
    event = await verified_provider_callback(request, account, "recording_ready")
    if not event.recording_id or not event.recording_url:
        raise HTTPException(422, "Missing or invalid recording reference")
    store: CallStore = request.app.state.store
    session_id = await asyncio.to_thread(
        store.complete_provider_recording, account.scope, event.call_id, event.recording_id,
        event.recording_url, event.recording_duration_ms,
    )
    if session_id is not None:
        log_event("recording_ready", session_id=session_id, source=account.capacity.provider,
                  duration_ms=event.recording_duration_ms)
    return Response(status_code=204)


@app.get("/capacity")
async def get_capacity(request: Request) -> dict:
    require_operator(request)
    capacity: CallCapacity = request.app.state.capacity
    directory: Directory = request.app.state.directory
    if directory.numbers:
        route = next(iter(directory.numbers.values())).route(request.app.state.settings.runtime_provider)
    else:
        route = directory.direct_route(next(iter(directory.customers)), "web", request.app.state.settings.runtime_provider)
    return await capacity_call(capacity, "status", route)


@app.get("/calls/{session_id}")
async def get_call(session_id: UUID, request: Request) -> dict:
    require_operator(request)
    return await call_detail(session_id, request)


async def call_detail(session_id: UUID, request: Request, customer_id: str | None = None) -> dict:
    store: CallStore = request.app.state.store
    record = await asyncio.to_thread(store.get, str(session_id))
    if record is None or (customer_id is not None and record.customer_id != customer_id):
        raise HTTPException(404)
    show_provider_cost = await asyncio.to_thread(
        request.app.state.store.get_show_external_telephony_cost, record.customer_id,
    )
    media_span_ms = None
    if record.media_connected_at and record.media_closed_at:
        span = datetime.fromisoformat(record.media_closed_at) - datetime.fromisoformat(record.media_connected_at)
        media_span_ms = max(0, round(span.total_seconds() * 1000))
    recording, postcall, ai_usage = await asyncio.gather(
        asyncio.to_thread(store.get_recording, str(session_id)),
        asyncio.to_thread(request.app.state.postcall.get_job, record.customer_id, str(session_id)),
        asyncio.to_thread(request.app.state.usage_meter.get_session, record.customer_id, str(session_id)),
    )
    provider_name = record.provider.split("@", 1)[0] if record.channel == "telephony" else None
    return {
        **asdict(record), "state": record.state, "observed_media_span_ms": media_span_ms,
        "provider_cost": record.provider_cost if show_provider_cost else None,
        "provider_cost_currency": record.provider_cost_currency if show_provider_cost else None,
        "provider_cost_status": record.provider_cost_status if show_provider_cost else "hidden",
        "direction": ("outbound" if record.outbound_job_id else "inbound") if record.channel == "telephony" else "direct",
        "provider": provider_name,
        "carrier_account": record.provider.split("@", 1)[1] if "@" in record.provider else None,
        "postcall_status": postcall.status if postcall else None,
        "ai_usage": ai_usage,
        "ai_stage_cost": ai_usage["provider_cost"],
        "ai_customer_price": ai_usage["customer_price"],
        "recording": {
            "mode": recording.mode,
            "status": recording.status, "duration_ms": recording.duration_ms,
            "failure_reason": recording.failure_reason,
            "download_path": (
                f"/customers/{customer_id}/calls/{session_id}/recording" if customer_id else f"/calls/{session_id}/recording"
            ) if recording.status == "ready" else None,
        },
    }


def call_list_item(record: CallRecord) -> dict:
    """Build the table/dashboard representation without cross-store lookups."""
    media_span_ms = None
    if record.media_connected_at and record.media_closed_at:
        span = datetime.fromisoformat(record.media_closed_at) - datetime.fromisoformat(record.media_connected_at)
        media_span_ms = max(0, round(span.total_seconds() * 1000))
    return {
        **asdict(record), "state": record.state, "observed_media_span_ms": media_span_ms,
        "direction": ("outbound" if record.outbound_job_id else "inbound") if record.channel == "telephony" else "direct",
        "provider": record.provider.split("@", 1)[0] if record.channel == "telephony" else None,
        "carrier_account": record.provider.split("@", 1)[1] if "@" in record.provider else None,
        "postcall_status": None, "recording": {
            "mode": "unknown", "status": "unloaded", "duration_ms": None,
            "failure_reason": None, "download_path": None,
        },
    }


@app.get("/calls/{session_id}/recording")
async def download_recording(session_id: UUID, request: Request) -> Response:
    require_operator(request)
    return await retrieve_recording(session_id, request)


async def retrieve_recording(session_id: UUID, request: Request, customer_id: str | None = None) -> Response:
    with span("voice.recording.download", {"voice.session.id": str(session_id)}):
        return await _retrieve_recording(session_id, request, customer_id)


async def _retrieve_recording(session_id: UUID, request: Request, customer_id: str | None = None) -> Response:
    store: CallStore = request.app.state.store
    call_record = await asyncio.to_thread(store.get, str(session_id))
    if customer_id is not None:
        if call_record is None or call_record.customer_id != customer_id:
            raise HTTPException(404, "Recording unavailable")
    recording = await asyncio.to_thread(store.get_recording, str(session_id))
    if recording.status != "ready":
        raise HTTPException(404, "Recording unavailable")
    headers = {"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"}
    binding = request.app.state.directory.numbers.get(call_record.number_id) if call_record else None
    provider_url_allowed = bool(
        binding and recording.provider_url
        and inbound_adapter(binding.account).recording_url_allowed(recording.provider_url)
    )
    if recording.mode == "provider" and provider_url_allowed:
        log_event("recording_accessed", session_id=str(session_id), source="provider")
        return RedirectResponse(recording.provider_url, status_code=303, headers=headers)
    if recording.mode == "platform":
        if recording.storage_key:
            storage = request.app.state.recording_storage
            if storage is None:
                raise HTTPException(503, "Recording storage is unavailable")
            try:
                response = await asyncio.to_thread(storage.open_download, recording.storage_key)
            except Exception as exc:
                log_event("recording_download_failed", session_id=str(session_id), error_type=type(exc).__name__)
                raise HTTPException(503, "Recording storage is unavailable") from exc
            log_event("recording_accessed", session_id=str(session_id), source="gcs")
            return StreamingResponse(
                storage.download_chunks(response),
                media_type="audio/wav",
                headers=headers,
            )
        settings: Settings = request.app.state.settings
        path = recording_path(settings.recording_directory, str(session_id))
        if await asyncio.to_thread(path.is_file):
            log_event("recording_accessed", session_id=str(session_id), source="platform")
            return FileResponse(path, media_type="audio/wav", filename=path.name,
                                content_disposition_type="inline", headers=headers)
    raise HTTPException(404, "Recording unavailable")


def ticket_valid(answered_at: str | None, max_age_seconds: int = 120) -> bool:
    if answered_at is None:
        return False
    age = datetime.now(timezone.utc) - datetime.fromisoformat(answered_at)
    return age.total_seconds() <= max_age_seconds


def require_customer(customer_id: str, request: Request | WebSocket) -> None:
    method = "websocket" if isinstance(request, WebSocket) else request.method.upper()
    with span("voice.authz.workspace", {"voice.auth.action": method}):
        try:
            _require_customer(customer_id, request)
        except HTTPException as exc:
            count("voice.authz.decisions", attributes={"voice.outcome": "denied", "http.status_code": exc.status_code})
            raise
        count("voice.authz.decisions", attributes={
            "voice.outcome": "allowed", "voice.role": getattr(request.state, "workspace_role", "owner"),
        })


def _require_customer(customer_id: str, request: Request | WebSocket) -> None:
    directory: Directory = request.app.state.directory
    customer = directory.customers.get(customer_id)
    if customer is None:
        raise HTTPException(404, "Customer unavailable")
    session_token = request.cookies.get("chiefvoice_session", "")
    if session_token:
        session = request.app.state.auth_provider.resolve_session(session_token)
        if session is None:
            raise HTTPException(401, "Sign in to continue")
        role = request.app.state.workspace_access.role_for(session["user"]["id"], customer_id)
        if role is None:
            raise HTTPException(403, "You do not have access to this workspace")
        request.state.auth_user = session["user"]
        request.state.workspace_role = role
        method = "GET" if isinstance(request, WebSocket) else request.method.upper()
        if method not in {"GET", "HEAD", "OPTIONS"} and role == "viewer":
            raise HTTPException(403, "Viewer role is read-only")
        return
    settings: Settings = request.app.state.settings
    supplied = request.headers.get("authorization", "").encode()
    credentials = [settings.operator_token]
    if customer.token:
        credentials.append(customer.token)
    if any(hmac.compare_digest(supplied, f"Bearer {token}".encode()) for token in credentials):
        # Legacy deployment credentials are privileged service credentials, not browser sessions.
        request.state.workspace_role = "owner"
        return
    authorization = request.headers.get("authorization", "")
    scheme, _, bearer = authorization.partition(" ")
    if scheme.lower() == "bearer" and request.app.state.workspace_access.api_key_valid(customer_id, bearer.strip()):
        request.state.workspace_role = "admin"
        return
    raise HTTPException(401)


AUTH_COOKIE = "chiefvoice_session"
AUTH_MAX_AGE = 7 * 24 * 60 * 60


def set_auth_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(AUTH_COOKIE, token, max_age=AUTH_MAX_AGE, httponly=True,
                        secure=request.app.state.settings.auth_cookie_secure, samesite="lax", path="/",
                        domain=request.app.state.settings.auth_cookie_domain)


def clear_auth_cookie(response: Response, request: Request) -> None:
    response.delete_cookie(AUTH_COOKIE, httponly=True, secure=request.app.state.settings.auth_cookie_secure,
                           samesite="lax", path="/",
                           domain=request.app.state.settings.auth_cookie_domain)


class RegisterBody(BaseModel):
    display_name: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=12, max_length=128)
    workspace_label: str = Field(min_length=1, max_length=80)


class LoginBody(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class AddWorkspaceMemberBody(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    role: str = "member"


class UpdateWorkspaceMemberBody(BaseModel):
    role: str


def current_session(request: Request, workspace_limit: int = MAX_PAGE_LIMIT, workspace_offset: int = 0) -> dict:
    token = request.cookies.get(AUTH_COOKIE, "")
    session = request.app.state.auth_provider.resolve_session(token)
    if session is None:
        raise HTTPException(401, "Sign in to continue")
    email = session["user"]["email"].strip().lower()
    workspaces, workspace_total = request.app.state.workspace_access.memberships_page(
        session["user"]["id"], workspace_limit, workspace_offset,
    )
    return {**session, "workspaces": workspaces,
            "workspace_pagination": page_metadata(workspace_total, workspace_limit, workspace_offset),
            "is_super_admin": email in request.app.state.settings.super_admin_emails}


def require_super_admin(request: Request) -> dict:
    session = current_session(request)
    if not session["is_super_admin"]:
        raise HTTPException(403, "Super-admin access is required")
    return session


def require_feature(request: Request, feature_id: str) -> None:
    if not request.app.state.feature_flags.is_enabled(feature_id):
        raise HTTPException(404, "Feature unavailable")


def require_any_feature(request: Request, *feature_ids: str) -> None:
    if not any(request.app.state.feature_flags.is_enabled(feature_id) for feature_id in feature_ids):
        raise HTTPException(404, "Feature unavailable")


@app.post("/auth/register")
async def register_account(body: RegisterBody, request: Request) -> JSONResponse:
    auth: AuthProvider = request.app.state.auth_provider
    access: WorkspaceAccessStore = request.app.state.workspace_access
    first_account = access.is_empty()
    try:
        user = auth.register(body.display_name, body.email, body.password)
        workspace = access.create_workspace(user["id"], body.workspace_label)
        capacity_limit = await asyncio.to_thread(request.app.state.capacity_entitlements.assign_default, workspace["id"])
        request.app.state.directory.customers[workspace["id"]] = Customer(
            workspace["id"], "unlimited", capacity_account_id=user["id"],
            capacity_account_limit=capacity_limit,
        )
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "An account with this email already exists") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if first_account:
        for workspace_id in filter(None, (value.strip() for value in os.getenv("VOICE_AUTH_BOOTSTRAP_WORKSPACE_IDS", "").split(","))):
            if workspace_id == workspace["id"] or workspace_id not in request.app.state.directory.customers:
                continue
            access.add_workspace(workspace_id, user["id"], "owner")
            capacity_limit = await asyncio.to_thread(
                request.app.state.capacity_entitlements.assign_default, workspace_id,
            )
            customer = request.app.state.directory.customers[workspace_id]
            request.app.state.directory.customers[workspace_id] = Customer(
                customer.customer_id, customer.limit, customer.token, customer.recording_mode,
                user["id"], capacity_limit,
            )
    workspaces, workspace_total = access.memberships_page(user["id"], MAX_PAGE_LIMIT, 0)
    token, expires_at = auth.create_session(user["id"])
    response = JSONResponse({"user": user, "workspaces": workspaces, "expires_at": expires_at,
                             "workspace_pagination": page_metadata(workspace_total, MAX_PAGE_LIMIT, 0),
                             "is_super_admin": user["email"].strip().lower() in request.app.state.settings.super_admin_emails})
    set_auth_cookie(response, request, token)
    return response


@app.post("/auth/login")
async def login_account(body: LoginBody, request: Request) -> JSONResponse:
    auth: AuthProvider = request.app.state.auth_provider
    user = auth.authenticate(body.email, body.password)
    if user is None:
        raise HTTPException(401, "Email or password is incorrect")
    workspaces, workspace_total = request.app.state.workspace_access.memberships_page(user["id"], MAX_PAGE_LIMIT, 0)
    token, expires_at = auth.create_session(user["id"])
    response = JSONResponse({"user": user, "workspaces": workspaces, "expires_at": expires_at,
                             "workspace_pagination": page_metadata(workspace_total, MAX_PAGE_LIMIT, 0),
                             "is_super_admin": user["email"].strip().lower() in request.app.state.settings.super_admin_emails})
    set_auth_cookie(response, request, token)
    return response


@app.get("/auth/me")
async def auth_me(request: Request,
                  limit: int = Query(MAX_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
                  offset: int = Query(0, ge=0, le=MAX_PAGE_OFFSET)) -> dict:
    session = current_session(request, limit, offset)
    return session


@app.post("/auth/logout")
async def logout_account(request: Request) -> JSONResponse:
    request.app.state.auth_provider.revoke_session(request.cookies.get(AUTH_COOKIE, ""))
    response = JSONResponse({"logged_out": True})
    clear_auth_cookie(response, request)
    return response


@app.get("/workspaces/{customer_id}/members")
async def list_workspace_members(customer_id: str, request: Request,
                                 limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
                                 offset: int = Query(0, ge=0, le=MAX_PAGE_OFFSET)) -> dict:
    require_customer(customer_id, request)
    if request.state.workspace_role not in {"owner", "admin"}:
        raise HTTPException(403, "Only workspace owners and admins can view the member list")
    session = current_session(request)
    access: WorkspaceAccessStore = request.app.state.workspace_access
    memberships, total = await asyncio.to_thread(access.members_page, customer_id, limit, offset)
    identity: AuthProvider = request.app.state.auth_provider
    members = [{**user, "role": membership["role"]} for membership in memberships
               if (user := identity.user_by_id(membership["user_id"])) is not None]
    return paged_collection("members", members, total, limit, offset,
                            current_user_id=session["user"]["id"], current_role=request.state.workspace_role)


@app.post("/workspaces/{customer_id}/members")
async def add_workspace_member(customer_id: str, body: AddWorkspaceMemberBody, request: Request) -> dict:
    require_customer(customer_id, request)
    session = current_session(request)
    actor_role: Role = request.state.workspace_role
    target_role = body.role
    if actor_role not in {"owner", "admin"}:
        raise HTTPException(403, "Only workspace owners and admins can manage members")
    if target_role not in ROLES[1:]:
        raise HTTPException(422, "Choose admin, member, or viewer")
    if actor_role == "admin" and target_role != "member" and target_role != "viewer":
        raise HTTPException(403, "Admins can add members or viewers only")
    user = request.app.state.auth_provider.user_by_email(body.email)
    if user is None:
        raise HTTPException(404, "No account exists for that email yet")
    try:
        request.app.state.workspace_access.add_member(customer_id, user["id"], target_role)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "That user is already a workspace member") from exc
    return {"member": {**user, "role": target_role}}


@app.put("/workspaces/{customer_id}/members/{user_id}")
async def update_workspace_member(customer_id: str, user_id: str, body: UpdateWorkspaceMemberBody, request: Request) -> dict:
    require_customer(customer_id, request)
    actor_role: Role = request.state.workspace_role
    if actor_role not in {"owner", "admin"}:
        raise HTTPException(403, "Only workspace owners and admins can manage members")
    if body.role not in ROLES[1:]:
        raise HTTPException(422, "Choose admin, member, or viewer")
    existing_user = request.app.state.auth_provider.user_by_id(user_id)
    existing_role = request.app.state.workspace_access.role_for(user_id, customer_id)
    if existing_user is None or existing_role is None:
        raise HTTPException(404, "Workspace member unavailable")
    if existing_role == "owner":
        raise HTTPException(403, "The workspace owner role cannot be changed")
    if actor_role == "admin" and (existing_role == "admin" or body.role == "admin"):
        raise HTTPException(403, "Only the owner can manage admin roles")
    member = request.app.state.workspace_access.update_role(customer_id, user_id, body.role)
    updated_user = request.app.state.auth_provider.user_by_id(user_id)
    return {"member": {**updated_user, "role": member["role"]} if updated_user and member else None}


@app.delete("/workspaces/{customer_id}/members/{user_id}")
async def remove_workspace_member(customer_id: str, user_id: str, request: Request) -> dict:
    require_customer(customer_id, request)
    actor_role: Role = request.state.workspace_role
    if actor_role not in {"owner", "admin"}:
        raise HTTPException(403, "Only workspace owners and admins can manage members")
    existing_user = request.app.state.auth_provider.user_by_id(user_id)
    existing_role = request.app.state.workspace_access.role_for(user_id, customer_id)
    if existing_user is None or existing_role is None:
        raise HTTPException(404, "Workspace member unavailable")
    if existing_role == "owner" or (actor_role == "admin" and existing_role == "admin"):
        raise HTTPException(403, "You cannot remove this workspace member")
    request.app.state.workspace_access.remove_member(customer_id, user_id)
    return {"removed": True}


@app.get("/workspaces")
async def list_workspaces(request: Request, limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
                          offset: int = Query(0, ge=0, le=MAX_PAGE_OFFSET)) -> dict:
    session_token = request.cookies.get(AUTH_COOKIE, "")
    if session_token:
        session = current_session(request)
        items, total = await asyncio.to_thread(
            request.app.state.workspace_access.memberships_page, session["user"]["id"], limit, offset,
        )
        items = [{**item, "deletable": bool(item.get("deletable"))} for item in items]
        return paged_collection("workspaces", items, total, limit, offset)
    stored = await asyncio.to_thread(request.app.state.workspace_store.list)
    labels = {w["id"]: w["label"] for w in stored}
    all_workspaces = []
    for customer_id in request.app.state.directory.customers:
        try:
            require_customer(customer_id, request)
        except HTTPException:
            continue
        all_workspaces.append({"id": customer_id, "label": labels.get(customer_id, customer_id)})
    items = all_workspaces[offset:offset + limit]
    return paged_collection("workspaces", items, len(all_workspaces), limit, offset)


class WorkspaceBody(BaseModel):
    label: str = Field(min_length=1, max_length=80)


@app.post("/workspaces")
async def create_workspace(body: WorkspaceBody, request: Request) -> dict:
    label = body.label.strip()
    if not label:
        raise HTTPException(422, "Enter a workspace name")
    token = request.cookies.get(AUTH_COOKIE, "")
    if token:
        session = current_session(request)
        try:
            workspace = request.app.state.workspace_access.create_workspace(session["user"]["id"], label)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    else:
        require_operator(request)
        workspace = await asyncio.to_thread(request.app.state.workspace_store.create, label)
    capacity_limit = await asyncio.to_thread(request.app.state.capacity_entitlements.assign_default, workspace["id"])
    account_id = await asyncio.to_thread(
        request.app.state.capacity_entitlements.account_id_for_workspace, workspace["id"],
    )
    request.app.state.directory.customers[workspace["id"]] = Customer(
        workspace["id"], "unlimited", capacity_account_id=account_id,
        capacity_account_limit=capacity_limit,
    )
    return workspace


@app.delete("/workspaces/{customer_id}")
async def delete_workspace(customer_id: str, request: Request) -> dict:
    session = current_session(request)
    access: WorkspaceAccessStore = request.app.state.workspace_access
    role = await asyncio.to_thread(access.role_for, session["user"]["id"], customer_id)
    if role != "owner":
        raise HTTPException(403, "Only the workspace owner can delete this workspace")
    memberships = await asyncio.to_thread(access.memberships, session["user"]["id"])
    if len(memberships) <= 1:
        raise HTTPException(409, "Create or join another workspace before deleting your last workspace")
    deleted = await asyncio.to_thread(access.delete_workspace, customer_id)
    if not deleted:
        raise HTTPException(404, "Workspace unavailable")
    state = request.app.state
    await asyncio.to_thread(state.platform_call_capacity.delete_workspace, customer_id)
    async with state.directory_lock:
        if customer_id not in state.deployment_directory.customers:
            state.directory.customers.pop(customer_id, None)
            state.directory.accounts = {key: account for key, account in state.directory.accounts.items()
                                        if account.owner_customer_id != customer_id}
            state.directory.numbers = {key: binding for key, binding in state.directory.numbers.items()
                                       if binding.customer.customer_id != customer_id}
    return {"deleted": True, "workspace_id": customer_id}


@app.websocket("/customers/{customer_id}/events")
async def customer_events(socket: WebSocket, customer_id: str) -> None:
    """Push call lifecycle changes to a connected customer console."""
    await refresh_directory(socket.app.state)
    try:
        require_customer(customer_id, socket)
    except HTTPException:
        await socket.close(code=1008)
        return
    await stream_events(socket, socket.app.state.live_events, customer_id)


class DirectSessionRequest(BaseModel):
    channel: str
    recording: str = "platform"
    agent_id: str | None = None
    websocket_connection_id: str | None = None
    test_mode: bool = False
    prompt_variables: dict[str, str] = Field(default_factory=dict)


@app.post("/customers/{customer_id}/direct-sessions")
async def create_direct_session(customer_id: str, body: DirectSessionRequest, request: Request) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "websocket")
    if body.channel not in {"web", "mobile"} or body.recording not in {"off", "platform"}:
        raise HTTPException(422, "Select web or mobile and off or platform recording")
    state = request.app.state
    profile = None
    websocket_profile = None
    if body.agent_id:
        profile = await asyncio.to_thread(state.agents.get, customer_id, body.agent_id)
        if profile is None:
            raise HTTPException(404, "Agent not found")
        if profile.get("connection_type", "websocket") != "websocket" and not body.test_mode:
            raise HTTPException(422, "This agent is configured for telephony and cannot start a direct WebSocket session")
        if body.websocket_connection_id and body.websocket_connection_id != profile.get("websocket_connection_id"):
            raise HTTPException(422, "Choose the WebSocket connection configured for this agent")
    if profile:
        try:
            profile = dict(profile)
            profile["prompt_variables"] = validate_prompt_values(
                profile.get("live_prompt", ""),
                profile.get("post_call_prompt", "") if profile.get("post_call_enabled") else "",
                body.prompt_variables,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    elif body.prompt_variables:
        raise HTTPException(422, "Prompt variables require an agent")
    websocket_profile_id = (profile.get("websocket_connection_id") if profile else body.websocket_connection_id) or None
    if websocket_profile_id:
        websocket_profile = await asyncio.to_thread(state.provider_profiles.get, customer_id, websocket_profile_id)
        if not websocket_profile or websocket_profile["kind"] != "web":
            raise HTTPException(422, "Choose a WebSocket connection from this workspace")
        rejection = websocket_security_rejection(websocket_profile, request)
        if rejection:
            log_event("websocket_security_rejected", profile_id=websocket_profile_id, reason=rejection)
            count("voice.websocket.security.rejections", attributes={"voice.reason": rejection})
            raise HTTPException(403, "This request is not allowed by the WebSocket connection security policy")
    chosen_provider = state.settings.runtime_provider
    route = state.directory.direct_route(customer_id, body.channel, chosen_provider)
    async with state.admission_lock:
        try:
            await ensure_call_credit(state, customer_id, profile)
        except InsufficientCallBalance as exc:
            log_event("call_credit_admission_rejected", channel=body.channel, direction="direct",
                      reason="insufficient_credits", currency=exc.currency)
            raise HTTPException(
                402,
                {"reason": "insufficient_credits", "message": "Add credits before starting a call",
                 "balance": str(exc.balance), "required_balance": str(exc.required_balance),
                 "currency": exc.currency},
            ) from exc
        admitted, retry_after = await asyncio.to_thread(
            state.capacity_entitlements.consume_call_starts, customer_id, 1,
        )
        if not admitted:
            raise HTTPException(429, "Account call-start rate limit reached",
                                headers={"Retry-After": str(retry_after)})
        record = await asyncio.to_thread(
            state.store.observe_answer, "direct", str(uuid4()),
            customer_id=customer_id, number_id=None, channel=body.channel,
            websocket_profile_id=websocket_profile_id,
            created_by_user_id=getattr(request.state, "auth_user", {}).get("id"),
        )
        blocked = await reserve_with_capacity_reconciliation(
            state.capacity, state.store, record.session_id, route, reservation_seconds=45,
        )
        if blocked:
            await asyncio.to_thread(state.store.reject_admission, record.session_id, blocked)
            raise HTTPException(409, {"reason": "capacity_unavailable", "scope": blocked})
        await asyncio.to_thread(state.store.configure_recording, record.session_id, body.recording)
        config = await agent_post_call_config(state, customer_id, profile)
        session_profile = materialize_live_prompt(profile) if profile else None
        await asyncio.to_thread(state.postcall.start_session, customer_id, record.session_id,
                                profile["id"] if profile else None, config, session_profile)
    settings: Settings = state.settings
    origin = settings.media_origin.replace("https://", "wss://", 1)
    return {
        "session_id": record.session_id,
        "websocket_url": f"{origin}/media/direct/{record.session_id}/{settings.ticket(record.session_id)}",
        "expires_in_seconds": 45, "encoding": "pcm_s16le", "sample_rate": 24000, "channels": 1,
        "runtime_ready_signal": True,
    }


@app.get("/customers/{customer_id}/capacity")
async def customer_capacity(customer_id: str, request: Request,
                            limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
                            offset: int = Query(0, ge=0, le=MAX_PAGE_OFFSET)) -> dict:
    require_customer(customer_id, request)
    require_any_feature(request, "overview", "phone_numbers", "agents", "websocket", "inbound", "outbound")
    state = request.app.state
    all_routes = [state.directory.direct_route(customer_id, "web", state.settings.runtime_provider)]
    all_routes.extend(binding.route(state.settings.runtime_provider) for binding in sorted(
        state.directory.numbers.values(), key=lambda item: item.number_id
    ) if binding.customer.customer_id == customer_id)
    route_total = len(all_routes)
    routes = all_routes[offset:offset + limit]
    result = []
    for route in routes:
        status = await capacity_call(state.capacity, "status", route)
        result.append({
            "channel": route.channel, "number_id": route.number_id,
            "number": state.directory.numbers[route.number_id].number if route.number_id else None,
            "direction": state.directory.numbers[route.number_id].direction if route.number_id else None,
            "customer": status["scopes"].get("account", status["scopes"]["customer"]),
            "available": status["available"],
        })
    runtime_host = (urlsplit(state.settings.runtime_url).hostname or "").lower()
    managed_runtime = state.settings.runtime_provider == "chiefvoice-managed"
    runtime_endpoint_configured = managed_runtime or runtime_host not in {"localhost", "127.0.0.1", "::1"}
    runtime_stages_configured = managed_runtime and bool(
        state.settings.speech_stt_url and state.settings.speech_tts_url
    )
    return {
        "customer_id": customer_id,
        "routes": result,
        "pagination": page_metadata(route_total, limit, offset),
        "live_runtime": {
            "enabled": (runtime_stages_configured if managed_runtime else runtime_endpoint_configured)
            and state.settings.runtime_max_calls > 0,
            "provider": state.settings.runtime_provider,
            "max_calls": state.settings.runtime_max_calls,
            "endpoint_configured": runtime_stages_configured if managed_runtime else runtime_endpoint_configured,
        },
    }


class NumberSettingsBody(BaseModel):
    account_id: str
    number: str
    concurrency: int | str
    route_concurrency: int | str = "unlimited"
    direction: str | None = None


class ProviderNumberSetup(BaseModel):
    number: str
    direction: str = "both"
    channels: int | str


class TelephonySetup(BaseModel):
    numbers: list[ProviderNumberSetup] = Field(min_length=1, max_length=100)


class WebSocketSecurityBody(BaseModel):
    allowed_domains: list[str] = Field(default_factory=list, max_length=100)
    allowed_ips: list[str] = Field(default_factory=list, max_length=100)


class ProviderProfileBody(BaseModel):
    label: str = Field(min_length=1, max_length=100)
    kind: str
    provider: str
    account_id: str | None = None
    account_source: str | None = None
    setup: TelephonySetup | None = None
    security: WebSocketSecurityBody | None = None


class VobizConnectionBody(BaseModel):
    label: str = Field(default="Vobiz workspace connection", min_length=1, max_length=100)
    auth_id: str = Field(min_length=1, max_length=256)
    auth_token: str = Field(min_length=1, max_length=512)


def validate_provider_profile(customer_id: str, body: ProviderProfileBody, request: Request) -> str:
    label = body.label.strip()
    if not label:
        raise HTTPException(422, "Enter a provider name")
    entry = next((p for p in provider_catalog() if p["kind"] == body.kind and p["id"] == body.provider), None)
    if not entry:
        raise HTTPException(422, "Unknown provider type")
    if body.kind == "telephony" and body.account_source not in ("platform", "customer"):
        raise HTTPException(422, "Choose a platform or customer account source")
    if body.kind == "web" and body.account_source is not None:
        raise HTTPException(422, "Web profiles do not use telephony accounts")
    if body.kind == "web" and body.setup is not None:
        raise HTTPException(422, "Web profiles do not use phone numbers")
    if body.kind == "web" and body.security is not None:
        try:
            normalize_websocket_security(body.security.allowed_domains, body.security.allowed_ips)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    if body.kind == "telephony" and body.security is not None:
        raise HTTPException(422, "Security allowlists are only available for WebSocket profiles")
    if body.account_source == "platform" and body.setup is not None:
        raise HTTPException(422, "Platform phone numbers are managed separately")
    if body.setup:
        seen = set()
        for number in body.setup.numbers:
            try:
                normalized = phone_number(number.number)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            if normalized in seen:
                raise HTTPException(422, "Phone numbers must be unique")
            seen.add(normalized)
            if number.direction not in ("inbound", "outbound", "both"):
                raise HTTPException(422, "Choose a call direction")
            if not (type(number.channels) is int and number.channels > 0) and not (
                number.channels == "unlimited"
            ):
                raise HTTPException(422, "Enter a positive channel count or unlimited")
    if body.account_id:
        account = request.app.state.directory.accounts.get(body.account_id)
        if (body.kind != "telephony" or not entry["available"] or not account
                or account.owner_customer_id not in (None, customer_id)
                or account.capacity.provider != body.provider):
            raise HTTPException(422, "The selected provider account is unavailable")
        source = "platform" if account.owner_customer_id is None else "customer"
        if source != body.account_source:
            raise HTTPException(422, "The selected account does not match the account source")
    return label


async def apply_provider_numbers(customer_id: str, body: ProviderProfileBody, request: Request) -> None:
    if not body.account_id or not body.setup:
        return
    directory = request.app.state.directory
    for number in body.setup.numbers:
        normalized = phone_number(number.number)
        existing = next((b for b in directory.numbers.values()
                         if b.account.capacity.reference == body.account_id and b.number == normalized), None)
        if existing and existing.customer.customer_id != customer_id:
            raise HTTPException(422, "Phone number belongs to another workspace")
        await save_telephony_number(customer_id, NumberSettingsBody(
            account_id=body.account_id, number=normalized, concurrency=number.channels,
            route_concurrency=existing.route_limit if existing else "unlimited", direction=number.direction,
        ), request, existing.number_id if existing else None)


@app.get("/customers/{customer_id}/provider-profiles")
async def get_provider_profiles(customer_id: str, request: Request,
                                limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
                                offset: int = Query(0, ge=0, le=MAX_PAGE_OFFSET),
                                number_offset: int = Query(0, ge=0, le=MAX_PAGE_OFFSET)) -> dict:
    require_customer(customer_id, request)
    require_any_feature(request, "phone_numbers", "websocket", "agents")
    profiles, profile_total = await asyncio.to_thread(
        request.app.state.provider_profiles.list_page, customer_id, limit, offset,
    )
    all_accounts = []
    for account in request.app.state.directory.accounts.values():
        if account.owner_customer_id not in (None, customer_id):
            continue
        number_items = [{"number": binding.number, "direction": binding.direction, "channels": binding.limit,
                         "route_limit": binding.route_limit}
                        for binding in request.app.state.directory.numbers.values()
                        if binding.account == account and binding.customer.customer_id == customer_id and binding.number]
        all_accounts.append({"id": account.capacity.reference, "provider": account.capacity.provider,
                             "source": "platform" if account.owner_customer_id is None else "customer",
                             "limit": account.capacity.limit, "number_count": len(number_items),
                             "numbers": number_items[number_offset:number_offset + limit],
                             "numbers_pagination": page_metadata(len(number_items), limit, number_offset)})
    all_accounts.sort(key=lambda item: (item["provider"], item["id"]))
    account_total = len(all_accounts)
    accounts = all_accounts[offset:offset + limit]
    for profile in profiles:
        if profile["kind"] == "telephony" and profile["account_source"] is None:
            account = request.app.state.directory.accounts.get(profile["account_id"])
            profile["account_source"] = "customer" if account and account.owner_customer_id else "platform"
    default_telephony_provider = await asyncio.to_thread(
        request.app.state.platform_models.default_provider, "telephony",
    )
    catalog = provider_catalog()
    for option in catalog:
        option["default"] = option["kind"] == "telephony" and option["id"] == default_telephony_provider
    return paged_collection("profiles", profiles, profile_total, limit, offset,
                            catalog=catalog, accounts=accounts,
                            accounts_pagination=page_metadata(account_total, limit, offset))


@app.post("/customers/{customer_id}/provider-profiles/connect-vobiz")
async def connect_vobiz_provider(customer_id: str, body: VobizConnectionBody, request: Request) -> dict:
    """Verify a workspace Vobiz account, fetch its number inventory, and store credentials."""
    require_customer(customer_id, request)
    require_feature(request, "phone_numbers")
    auth_id, auth_token, label = body.auth_id.strip(), body.auth_token.strip(), body.label.strip()
    if not auth_id or not auth_token or not label:
        raise HTTPException(422, "Enter the Vobiz Auth ID, Auth Token, and a connection name")
    if any(ord(char) < 32 or ord(char) == 127 for char in auth_id + auth_token):
        raise HTTPException(422, "Vobiz credentials cannot contain control characters")
    store: ProviderProfiles = request.app.state.provider_profiles
    if not store.credential_key:
        raise HTTPException(503, "Provider credential encryption is not configured on this backend")
    existing = await asyncio.to_thread(store.find_vobiz_connection, customer_id, auth_id, auth_token)
    if existing:
        raise HTTPException(409, f"This Vobiz account is already connected as ‘{existing['label']}’.")
    provider = get_telephony_provider(VOBIZ_PROVIDER)
    if not provider or not provider.details_factory:
        raise HTTPException(501, "Vobiz account details are unavailable")
    account_id = f"vobiz-{uuid4().hex}"
    account = Account(CarrierAccount(VOBIZ_PROVIDER, account_id, "unlimited"), customer_id, auth_token, auth_id)
    try:
        details = provider.details_factory(account)
        numbers = await details.fetch_numbers()
        try:
            account_snapshot = await details.fetch_account_snapshot(
                next((number.currency for number in numbers if number.currency), None)
            )
        except ProviderDetailsError:
            account_snapshot = None
    except ValueError as exc:
        raise HTTPException(422, "Check the Vobiz Auth ID and Auth Token") from exc
    except ProviderDetailsError as exc:
        if exc.code in {"vobiz_http_401", "vobiz_http_403"}:
            raise HTTPException(422, "Check the Vobiz Auth ID and Auth Token") from exc
        raise HTTPException(502, "Vobiz credentials could not be verified or its number inventory could not be fetched") from exc
    profile = await asyncio.to_thread(
        store.add_vobiz_connection, customer_id, label, account_id, auth_id, auth_token,
    )
    request.app.state.directory.accounts[account_id] = account
    return {
        "profile": profile,
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "number_count": len(numbers),
        "numbers": [asdict(number) for number in numbers[:MAX_PAGE_LIMIT]],
        "pagination": page_metadata(len(numbers), MAX_PAGE_LIMIT, 0),
        "account_snapshot": asdict(account_snapshot) if account_snapshot else None,
        "account_snapshot_visibility": "workspace",
    }


@app.post("/customers/{customer_id}/provider-profiles")
async def add_provider_profile(customer_id: str, body: ProviderProfileBody, request: Request) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "phone_numbers" if body.kind == "telephony" else "websocket")
    label = validate_provider_profile(customer_id, body, request)
    await apply_provider_numbers(customer_id, body, request)
    return await asyncio.to_thread(request.app.state.provider_profiles.add, customer_id, label,
                                   body.kind, body.provider, body.account_id, body.account_source,
                                   body.setup.model_dump() if body.setup else None,
                                   normalize_websocket_security(body.security.allowed_domains, body.security.allowed_ips)
                                   if body.kind == "web" and body.security else None)


@app.put("/customers/{customer_id}/provider-profiles/{profile_id}")
async def update_provider_profile(customer_id: str, profile_id: str, body: ProviderProfileBody, request: Request) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "phone_numbers" if body.kind == "telephony" else "websocket")
    label = validate_provider_profile(customer_id, body, request)
    store = request.app.state.provider_profiles
    profiles = await asyncio.to_thread(store.list, customer_id)
    existing = next((p for p in profiles if p["id"] == profile_id), None)
    if not existing:
        raise HTTPException(404, "Provider profile unavailable")
    if (existing["kind"], existing["provider"]) != (body.kind, body.provider):
        raise HTTPException(422, "Provider type cannot be changed")
    await apply_provider_numbers(customer_id, body, request)
    setup = body.setup.model_dump() if body.setup else None
    if not await asyncio.to_thread(store.update, customer_id, profile_id, label, body.account_id, body.account_source, setup):
        raise HTTPException(404, "Provider profile unavailable")
    return {**existing, "label": label, "account_id": body.account_id, "account_source": body.account_source, "setup": setup}


@app.patch("/customers/{customer_id}/provider-profiles/{profile_id}/security")
async def update_websocket_security(
    customer_id: str, profile_id: str, body: WebSocketSecurityBody, request: Request,
) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "websocket")
    store: ProviderProfiles = request.app.state.provider_profiles
    profile = await asyncio.to_thread(store.get, customer_id, profile_id)
    if not profile or profile["kind"] != "web":
        raise HTTPException(404, "WebSocket connection unavailable")
    try:
        security = normalize_websocket_security(body.allowed_domains, body.allowed_ips)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    await asyncio.to_thread(store.update_security, customer_id, profile_id, security)
    return {"profile_id": profile_id, "security": security}


@app.delete("/customers/{customer_id}/provider-profiles/{profile_id}")
async def delete_provider_profile(customer_id: str, profile_id: str, request: Request) -> dict:
    require_customer(customer_id, request)
    state = request.app.state
    store: ProviderProfiles = state.provider_profiles
    profiles = await asyncio.to_thread(store.list, customer_id)
    profile = next((entry for entry in profiles if entry["id"] == profile_id), None)
    if not profile:
        raise HTTPException(404, "Provider profile unavailable")
    require_feature(request, "phone_numbers" if profile["kind"] == "telephony" else "websocket")
    account_id = profile.get("account_id")
    account = state.directory.accounts.get(account_id or "")
    shared_account = any(entry["id"] != profile_id and entry.get("account_id") == account_id
                         for entry in profiles) if account_id else False
    remove_workspace_account = bool(account and account.owner_customer_id == customer_id and not shared_account)
    number_ids: list[str] = []
    if remove_workspace_account:
        number_ids = [binding.number_id for binding in state.directory.numbers.values()
                      if binding.account == account and binding.customer.customer_id == customer_id]
        if number_ids:
            agents = await asyncio.to_thread(state.agents.list, customer_id)
            if any(agent.get("inbound_number_id") in number_ids or agent.get("outbound_number_id") in number_ids
                   for agent in agents):
                raise HTTPException(409, "Reassign this connection’s phone numbers from agents before deleting it")
    if not await asyncio.to_thread(store.delete, customer_id, profile_id):
        raise HTTPException(404, "Provider profile unavailable")
    if remove_workspace_account and account_id:
        async with state.number_settings_lock:
            number_ids = await asyncio.to_thread(state.number_settings.delete_account, customer_id, account_id)
            for number_id in number_ids:
                state.directory.numbers.pop(number_id, None)
            await asyncio.to_thread(state.usage_pricing.delete_numbers, customer_id, number_ids)
            state.directory.accounts.pop(account_id, None)
    return {"deleted": True}


async def provider_details_context(customer_id: str, profile_id: str, request: Request):
    """Resolve a connected, workspace-visible provider account for read-only sync."""
    profiles = await asyncio.to_thread(request.app.state.provider_profiles.list, customer_id)
    profile = next((entry for entry in profiles if entry["id"] == profile_id), None)
    if not profile or profile["kind"] != "telephony":
        raise HTTPException(404, "Telephony connection not found")
    if not profile.get("account_id"):
        raise HTTPException(422, "Choose a configured provider account first")
    account = request.app.state.directory.accounts.get(profile["account_id"])
    if (not account or account.capacity.provider != profile["provider"]
            or account.owner_customer_id not in (None, customer_id)):
        raise HTTPException(404, "Telephony connection is unavailable")
    provider = get_telephony_provider(profile["provider"])
    if not provider or not provider.details_factory:
        raise HTTPException(501, "This provider does not support account details yet")
    try:
        adapter = provider.details_factory(account)
    except ValueError as exc:
        raise HTTPException(422, "Provider account credentials are not configured") from exc
    return profile, account, adapter


def workspace_provider_numbers(customer_id: str, account: Account, request: Request) -> set[str]:
    return {binding.number for binding in request.app.state.directory.numbers.values()
            if binding.account == account and binding.customer.customer_id == customer_id and binding.number}


@app.get("/customers/{customer_id}/provider-profiles/{profile_id}/numbers")
async def fetch_provider_numbers(customer_id: str, profile_id: UUID, request: Request,
                                 limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
                                 offset: int = Query(0, ge=0, le=MAX_PAGE_OFFSET)) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "phone_numbers")
    profile, account, adapter = await provider_details_context(customer_id, str(profile_id), request)
    try:
        numbers = await adapter.fetch_numbers()
    except ProviderDetailsError as exc:
        raise HTTPException(502, "Provider phone number lookup failed") from exc
    # A platform-managed parent account may own numbers for several workspaces.
    # Only expose numbers already assigned to this workspace in that case.
    visible_numbers = None if account.owner_customer_id == customer_id else workspace_provider_numbers(
        customer_id, account, request,
    )
    if visible_numbers is not None:
        numbers = [number for number in numbers if number.number in visible_numbers]
    elif account.owner_customer_id == customer_id:
        await reconcile_provider_number_inventory(customer_id, account, numbers, request)
    account_snapshot = None
    if account.owner_customer_id == customer_id:
        try:
            account_snapshot = await adapter.fetch_account_snapshot(
                next((number.currency for number in numbers if number.currency), None)
            )
        except ProviderDetailsError:
            # Number inventory remains useful when an optional account endpoint
            # is temporarily unavailable. The provider adapter normally returns
            # a partial snapshot with safe issue identifiers instead.
            account_snapshot = None
    total = len(numbers)
    numbers = numbers[offset:offset + limit]
    return {
        "profile_id": profile["id"], "provider": profile["provider"], "account_id": account.capacity.reference,
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "numbers": [asdict(number) for number in numbers], "pagination": page_metadata(total, limit, offset),
        "account_snapshot": asdict(account_snapshot) if account_snapshot else None,
        "account_snapshot_visibility": "workspace" if account.owner_customer_id == customer_id else "platform-managed",
    }


async def reconcile_provider_number_inventory(customer_id: str, account: Account,
                                              provider_numbers: list, request: Request) -> None:
    """Reconcile carrier inventory and retry routes left pending after an API failure."""
    state = request.app.state
    provider_values = {number.number for number in provider_numbers}
    removed = [binding for binding in state.directory.numbers.values()
               if binding.account == account and binding.customer.customer_id == customer_id
               and binding.number and binding.number not in provider_values]
    removed_ids = [binding.number_id for binding in removed]
    affected_agents: list[str] = []
    async with state.number_settings_lock:
        async with state.inbound_routing_lock:
            removed_ids = await asyncio.to_thread(state.number_settings.delete_numbers, customer_id, removed_ids)
            affected_agents = await asyncio.to_thread(state.agents.revoke_number_ids, customer_id, removed_ids)
            if removed_ids:
                await asyncio.to_thread(state.usage_pricing.delete_numbers, customer_id, removed_ids)
                await asyncio.to_thread(
                    state.inbound_routing_store.delete_number_assignments,
                    account.capacity.reference, removed_ids,
                )
            for number_id in removed_ids:
                state.directory.numbers.pop(number_id, None)
            provider = get_telephony_provider(account.capacity.provider)
            if provider and provider.inbound_routing_factory:
                adapter = provider.inbound_routing_factory(account)
                agents = await asyncio.to_thread(state.agents.list, customer_id)
                active_number_ids = {
                    agent.get("inbound_number_id") for agent in agents
                    if agent.get("connection_type") == "telephony"
                    and agent.get("call_direction") in {"inbound", "both"}
                }
                for assignment in await asyncio.to_thread(
                    state.inbound_routing_store.number_assignments, account.capacity.reference,
                ):
                    number_id = assignment["number_id"]
                    binding = state.directory.numbers.get(number_id)
                    if number_id in active_number_ids or not binding or not binding.number:
                        continue
                    if binding.number not in provider_values:
                        continue
                    try:
                        await asyncio.to_thread(
                            state.inbound_routing.release, provider.id, adapter,
                            account.capacity.reference, number_id, binding.number,
                        )
                    except InboundRoutingError as exc:
                        log_event("inbound_route_reconcile_failed", provider=provider.id,
                                  account_ref=account.capacity.reference, error_code=exc.code)
                await asyncio.to_thread(
                    state.inbound_routing.cleanup_unused_application,
                    provider.id, adapter, account.capacity.reference,
                )
    if removed_ids:
        log_event("provider_number_revoked", provider=account.capacity.provider,
                  account_ref=account.capacity.reference, number_count=len(removed_ids),
                  agent_count=len(affected_agents))


@app.get("/customers/{customer_id}/phone-numbers/{number_id}/inbound-routing")
async def inbound_routing_preview(customer_id: str, number_id: str, request: Request) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "phone_numbers")
    binding, provider, adapter = _inbound_route_context(customer_id, number_id, request)
    try:
        current = await asyncio.to_thread(adapter.current_application_id, binding.number)
    except InboundRoutingError as exc:
        log_event("inbound_route_preflight_failed", provider=provider.id,
                  account_ref=binding.account.capacity.reference, error_code=exc.code)
        raise HTTPException(502, "Could not verify the number’s current provider routing") from exc
    managed = await asyncio.to_thread(
        request.app.state.inbound_routing_store.application_id,
        binding.account.capacity.reference,
    )
    return {"number_id": number_id, "has_existing_application": bool(current and current != managed),
            "application_id": current if current and current != managed else None}


async def load_provider_usage(customer_id: str, profile_id: UUID, request: Request,
                              start_date: date, end_date: date,
                              limit: int, offset: int) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "phone_numbers")
    if end_date < start_date or (end_date - start_date).days > 90:
        raise HTTPException(422, "Choose a date range of up to 90 days")
    profile, account, adapter = await provider_details_context(customer_id, str(profile_id), request)
    try:
        records = await adapter.fetch_usage(start_date.isoformat(), end_date.isoformat())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except ProviderDetailsError as exc:
        raise HTTPException(502, "Provider usage lookup failed") from exc
    visible_numbers = None if account.owner_customer_id == customer_id else workspace_provider_numbers(
        customer_id, account, request,
    )
    if visible_numbers is not None:
        records = [record for record in records
                   if record.from_number in visible_numbers or record.to_number in visible_numbers]
    store: CallStore = request.app.state.store
    usage_meter: UsageMeterStore = request.app.state.usage_meter
    usage_pricing = await asyncio.to_thread(request.app.state.usage_pricing.get, customer_id)
    show_provider_cost = await asyncio.to_thread(store.get_show_external_telephony_cost, customer_id)
    telephony_rates = {rate["number_id"]: rate for rate in usage_pricing["rates"]}
    enriched_records = []
    estimated_costs: list[float] = []
    telephony_estimate_complete = bool(records)
    ai_costs: list[float] = []
    ai_customer_prices: list[float] = []
    ai_durations: list[int] = []
    ai_customer_durations: list[int] = []
    ai_currencies: set[str] = set()
    ai_metered_calls = 0
    ai_pricing_complete = True
    ai_customer_pricing_complete = True
    for provider_record in records:
        call = await asyncio.to_thread(store.get_provider_call, account.scope, provider_record.id)
        ai_usage = (await asyncio.to_thread(usage_meter.get_session, customer_id, call.session_id)
                    if call and call.customer_id == customer_id else None)
        direction = ("outbound" if call.outbound_job_id else "inbound") if call else (
            "outbound" if "out" in provider_record.direction.lower() else "inbound"
        )
        rate = telephony_rates.get(call.number_id) if call and call.number_id else None
        per_minute = (rate or {}).get("outbound_per_minute" if direction == "outbound" else "inbound_per_minute")
        estimated_cost = (float(per_minute) * provider_record.billable_seconds / 60
                          if per_minute is not None and provider_record.billable_seconds is not None else None)
        ai_cost = ai_usage["provider_cost"] if ai_usage else None
        if estimated_cost is not None:
            estimated_costs.append(estimated_cost)
        else:
            telephony_estimate_complete = False
        if ai_usage and ai_usage["breakdown"]:
            ai_metered_calls += 1
            ai_currencies.add(ai_usage["currency"])
            ai_duration = provider_record.duration_seconds or provider_record.billable_seconds
            if ai_cost is None:
                ai_pricing_complete = False
            else:
                ai_costs.append(ai_cost)
                if ai_duration:
                    ai_durations.append(ai_duration)
            if ai_usage["customer_price"] is None:
                ai_customer_pricing_complete = False
            else:
                ai_customer_prices.append(ai_usage["customer_price"])
                if ai_duration:
                    ai_customer_durations.append(ai_duration)
        elif call and call.customer_id == customer_id:
            ai_pricing_complete = False
            ai_customer_pricing_complete = False
        enriched_records.append({
            **asdict(provider_record),
            "cost": provider_record.cost if show_provider_cost else None,
            "session_id": call.session_id if call and call.customer_id == customer_id else None,
            "estimated_telephony_cost": estimated_cost,
            "estimated_telephony_currency": usage_pricing["currency"],
            "ai_stage_cost": ai_cost,
            "ai_customer_price": ai_usage["customer_price"] if ai_usage else None,
            "ai_usage": ai_usage,
        })
    duration_seconds = sum(record.duration_seconds or 0 for record in records)
    billable_seconds = sum(record.billable_seconds or 0 for record in records)
    costs: dict[str, float] = {}
    for record in (records if show_provider_cost else []):
        if record.cost is not None:
            currency = (record.currency or "UNKNOWN").upper()
            costs[currency] = costs.get(currency, 0) + record.cost
    total_records = len(enriched_records)
    page_records = enriched_records[offset:offset + limit]
    return {
        "profile_id": profile["id"], "provider": profile["provider"], "account_id": account.capacity.reference,
        "start_date": start_date.isoformat(), "end_date": end_date.isoformat(),
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "summary": {"calls": len(records), "duration_seconds": duration_seconds,
                    "billable_seconds": billable_seconds, "costs": costs,
                    "estimated_telephony_cost": sum(estimated_costs) if estimated_costs and telephony_estimate_complete else None,
                    "estimated_telephony_currency": usage_pricing["currency"],
                    "ai_currency": next(iter(ai_currencies), "USD"),
                    "ai_calls_metered": ai_metered_calls,
                    "ai_usage_missing": any(record["ai_usage"] and record["ai_usage"]["usage_missing"]
                                             for record in enriched_records),
                    "ai_stage_cost": sum(ai_costs) if ai_costs and ai_pricing_complete and len(ai_currencies) == 1 else None,
                    "ai_customer_price": sum(ai_customer_prices)
                    if ai_customer_prices and ai_customer_pricing_complete and len(ai_currencies) == 1 else None,
                    "ai_cost_per_minute": (sum(ai_costs) / (sum(ai_durations) / 60)
                                           if ai_costs and ai_durations and ai_pricing_complete and len(ai_currencies) == 1 else None),
                    "ai_customer_price_per_minute": (sum(ai_customer_prices) / (sum(ai_customer_durations) / 60)
                                                     if ai_customer_prices and ai_customer_durations and ai_customer_pricing_complete
                                                     and len(ai_currencies) == 1 else None)},
        "records": page_records, "pagination": page_metadata(total_records, limit, offset),
    }


@app.get("/customers/{customer_id}/provider-profiles/{profile_id}/usage")
async def fetch_provider_usage(customer_id: str, profile_id: UUID, request: Request,
                               start_date: date, end_date: date,
                               limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
                               offset: int = Query(0, ge=0, le=MAX_PAGE_OFFSET)) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "phone_numbers")
    if end_date < start_date or (end_date - start_date).days > 90:
        raise HTTPException(422, "Choose a date range of up to 90 days")
    return await cached_read(
        request, "provider-usage", customer_id,
        {"profile_id": str(profile_id), "start_date": start_date.isoformat(),
         "end_date": end_date.isoformat(), "limit": limit, "offset": offset},
        PROVIDER_USAGE_CACHE_TTL_SECONDS,
        lambda: load_provider_usage(customer_id, profile_id, request, start_date, end_date, limit, offset),
    )


def number_settings_view(binding: NumberBinding) -> dict:
    return {
        "id": binding.number_id, "account_id": binding.account.capacity.reference,
        "provider": binding.account.capacity.provider,
        "provider_label": provider_label(binding.account.capacity.provider), "number": binding.number,
        "concurrency": binding.limit, "route_concurrency": binding.route_limit,
        "direction": binding.direction,
    }


@app.get("/customers/{customer_id}/telephony-config")
async def get_telephony_config(customer_id: str, request: Request,
                               limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
                               offset: int = Query(0, ge=0, le=MAX_PAGE_OFFSET)) -> dict:
    require_customer(customer_id, request)
    require_any_feature(request, "phone_numbers", "agents")
    directory = request.app.state.directory
    all_accounts = [{"id": a.capacity.reference, "provider": a.capacity.provider,
                     "provider_label": provider_label(a.capacity.provider), "limit": a.capacity.limit,
                     "provider_recording": TELEPHONY_PROVIDERS[a.capacity.provider].provider_recording,
                     "outbound": TELEPHONY_PROVIDERS[a.capacity.provider].outbound_factory is not None}
                    for a in directory.accounts.values() if a.owner_customer_id in (None, customer_id)
                    and get_telephony_provider(a.capacity.provider) is not None]
    all_accounts.sort(key=lambda item: (item["provider_label"].casefold(), item["id"]))
    account_total = len(all_accounts)
    accounts = all_accounts[offset:offset + limit]
    all_numbers = [number_settings_view(b) for b in directory.numbers.values()
                   if b.customer.customer_id == customer_id]
    all_numbers.sort(key=lambda item: (item["provider"], item["account_id"], item["number"] or "", item["id"]))
    total_numbers = len(all_numbers)
    numbers = all_numbers[offset:offset + limit]
    providers = [{"id": p.id, "label": p.label, "transports": p.transports,
                  "provider_recording": p.provider_recording, "outbound": p.outbound_factory is not None}
                 for p in TELEPHONY_PROVIDERS.values()]
    return {"supported_providers": providers, "accounts": accounts, "numbers": numbers,
            "pagination": page_metadata(total_numbers, limit, offset),
            "accounts_pagination": page_metadata(account_total, limit, offset),
            "customer_limit": directory.customers[customer_id].limit}


async def save_telephony_number(customer_id: str, body: NumberSettingsBody, request: Request,
                                number_id: str | None = None) -> dict:
    require_customer(customer_id, request)
    require_any_feature(request, "phone_numbers", "agents")
    state = request.app.state
    async with state.number_settings_lock:
        account = state.directory.accounts.get(body.account_id)
        provider = get_telephony_provider(account.capacity.provider) if account else None
        if provider and not provider.provider_recording:
            mode = await asyncio.to_thread(state.store.get_customer_recording_mode, customer_id)
            mode = mode or state.directory.customers[customer_id].recording_mode or state.settings.recording_mode
            if mode == "provider":
                raise HTTPException(422, "Choose platform recording or off before adding this provider")
        try:
            binding = await asyncio.to_thread(
                state.number_settings.save, state.directory, customer_id, body.account_id,
                body.number, body.concurrency, body.route_concurrency, number_id, body.direction,
            )
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except (ValueError, sqlite3.IntegrityError) as exc:
            raise HTTPException(422, str(exc)) from exc
        state.directory.numbers[binding.number_id] = binding
    return number_settings_view(binding)


@app.post("/customers/{customer_id}/telephony-config/numbers")
async def add_telephony_number(customer_id: str, body: NumberSettingsBody, request: Request) -> dict:
    return await save_telephony_number(customer_id, body, request)


@app.put("/customers/{customer_id}/telephony-config/numbers/{number_id}")
async def update_telephony_number(customer_id: str, number_id: str, body: NumberSettingsBody, request: Request) -> dict:
    return await save_telephony_number(customer_id, body, request, number_id)


class RecordingConfigBody(BaseModel):
    mode: str


class WorkspaceRecordingSettingBody(BaseModel):
    platform_recording_enabled: bool


class RecordingNoticeSettingBody(BaseModel):
    recording_notice_enabled: bool


class WorkspaceTestModeBody(BaseModel):
    default_test_mode: str


class ExternalTelephonyCostSettingBody(BaseModel):
    show_external_telephony_cost: bool


class WorkspaceApiKeyBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)


def require_workspace_manager(customer_id: str, request: Request) -> dict:
    require_customer(customer_id, request)
    session = current_session(request)
    role = request.app.state.workspace_access.role_for(session["user"]["id"], customer_id)
    if role not in {"owner", "admin"}:
        raise HTTPException(403, "Only workspace owners and admins can manage settings")
    return session


@app.get("/customers/{customer_id}/settings")
async def get_workspace_settings(customer_id: str, request: Request) -> dict:
    require_customer(customer_id, request)
    state = request.app.state
    mode = await asyncio.to_thread(state.store.get_customer_recording_mode, customer_id)
    if mode is None:
        mode = state.directory.customers[customer_id].recording_mode or state.settings.recording_mode
    recording_notice_enabled = await asyncio.to_thread(
        state.store.get_customer_recording_notice_enabled, customer_id,
    )
    default_test_mode = await asyncio.to_thread(state.store.get_customer_default_test_mode, customer_id)
    show_external_telephony_cost = await asyncio.to_thread(state.store.get_show_external_telephony_cost, customer_id)
    api_keys = await asyncio.to_thread(state.workspace_access.list_api_keys, customer_id)
    return {"platform_recording_enabled": mode == "platform",
            "recording_notice_enabled": recording_notice_enabled,
            "default_test_mode": default_test_mode, "show_external_telephony_cost": show_external_telephony_cost,
            "api_keys": api_keys}


@app.get("/customers/{customer_id}/subscription-plan")
async def get_workspace_subscription_plan(customer_id: str, request: Request) -> dict:
    require_customer(customer_id, request)
    state = request.app.state
    account_id = await asyncio.to_thread(state.capacity_entitlements.account_id_for_workspace, customer_id)
    plan = await asyncio.to_thread(state.platform_call_capacity.account_plan, account_id)
    route = state.directory.direct_route(customer_id, "web", state.settings.runtime_provider)
    snapshot = await capacity_call(state.capacity, "status", route)
    account_scope = snapshot["scopes"].get("account", snapshot["scopes"]["customer"])
    return {"plan_id": plan["plan_id"], "label": plan["label"],
            "assignment_source": plan["assignment_source"],
            "concurrent_calls": plan["concurrent_calls"],
            "call_starts_per_minute": plan["call_starts_per_minute"],
            "open_calls": account_scope["used"],
            "available_calls": max(0, account_scope["limit"] - account_scope["used"]),
            "call_starts_this_minute": await asyncio.to_thread(
                state.platform_call_capacity.call_starts_in_window, account_id)}


@app.put("/customers/{customer_id}/settings/recording")
async def update_workspace_recording_setting(customer_id: str, body: WorkspaceRecordingSettingBody,
                                             request: Request) -> dict:
    require_workspace_manager(customer_id, request)
    mode = "platform" if body.platform_recording_enabled else "off"
    await asyncio.to_thread(request.app.state.store.set_customer_recording_mode, customer_id, mode)
    return {"platform_recording_enabled": body.platform_recording_enabled, "mode": mode}


@app.put("/customers/{customer_id}/settings/recording-notice")
async def update_recording_notice_setting(customer_id: str, body: RecordingNoticeSettingBody,
                                          request: Request) -> dict:
    require_workspace_manager(customer_id, request)
    state = request.app.state
    mode = await asyncio.to_thread(state.store.get_customer_recording_mode, customer_id)
    mode = mode or state.directory.customers[customer_id].recording_mode or state.settings.recording_mode
    enabled = await asyncio.to_thread(
        state.store.set_customer_recording_notice_enabled,
        customer_id, body.recording_notice_enabled, mode,
    )
    return {"recording_notice_enabled": enabled}


@app.put("/customers/{customer_id}/settings/test-mode")
async def update_workspace_test_mode(customer_id: str, body: WorkspaceTestModeBody,
                                     request: Request) -> dict:
    require_workspace_manager(customer_id, request)
    state = request.app.state
    mode = await asyncio.to_thread(state.store.get_customer_recording_mode, customer_id)
    recording_mode = mode or state.directory.customers[customer_id].recording_mode or state.settings.recording_mode
    try:
        default_test_mode = await asyncio.to_thread(
            state.store.set_customer_default_test_mode,
            customer_id, body.default_test_mode, recording_mode,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"default_test_mode": default_test_mode}


@app.put("/customers/{customer_id}/settings/external-telephony-cost")
async def update_external_telephony_cost_setting(customer_id: str, body: ExternalTelephonyCostSettingBody,
                                                 request: Request) -> dict:
    require_workspace_manager(customer_id, request)
    state = request.app.state
    mode = await asyncio.to_thread(state.store.get_customer_recording_mode, customer_id)
    mode = mode or state.directory.customers[customer_id].recording_mode or state.settings.recording_mode
    enabled = await asyncio.to_thread(state.store.set_show_external_telephony_cost,
                                      customer_id, body.show_external_telephony_cost, mode)
    return {"show_external_telephony_cost": enabled}


@app.post("/customers/{customer_id}/api-keys", status_code=201)
async def create_workspace_api_key(customer_id: str, body: WorkspaceApiKeyBody, request: Request) -> dict:
    require_workspace_manager(customer_id, request)
    try:
        key = await asyncio.to_thread(request.app.state.workspace_access.create_api_key, customer_id, body.name)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"api_key": {k: v for k, v in key.items() if k != "key"}, "key": key["key"]}


@app.delete("/customers/{customer_id}/api-keys/{key_id}")
async def revoke_workspace_api_key(customer_id: str, key_id: str, request: Request) -> dict:
    require_workspace_manager(customer_id, request)
    revoked = await asyncio.to_thread(request.app.state.workspace_access.revoke_api_key, customer_id, key_id)
    if not revoked:
        raise HTTPException(404, "API key unavailable")
    return {"revoked": True, "id": key_id}


@app.put("/customers/{customer_id}/recording-config")
async def set_recording_config(customer_id: str, body: RecordingConfigBody, request: Request) -> dict:
    require_customer(customer_id, request)
    require_any_feature(request, "phone_numbers", "agents")
    if body.mode == "provider":
        bindings = [b for b in request.app.state.directory.numbers.values()
                    if b.customer.customer_id == customer_id]
        if any(not (p := get_telephony_provider(b.account.capacity.provider)) or not p.provider_recording
               for b in bindings):
            raise HTTPException(422, "A configured provider does not support provider recording")
    try:
        mode = await asyncio.to_thread(
            request.app.state.store.set_customer_recording_mode, customer_id, body.mode,
        )
    except ValueError as exc:
        raise HTTPException(422, "Recording mode must be off, provider, or platform") from exc
    return {"customer_id": customer_id, "mode": mode}


@app.get("/customers/{customer_id}/recording-config")
async def get_recording_config(customer_id: str, request: Request) -> dict:
    require_customer(customer_id, request)
    require_any_feature(request, "phone_numbers", "agents")
    state = request.app.state
    mode = await asyncio.to_thread(state.store.get_customer_recording_mode, customer_id)
    if mode is not None:
        source = "customer"
    else:
        mode = state.directory.customers[customer_id].recording_mode or state.settings.recording_mode
        source = "customer_file" if state.directory.customers[customer_id].recording_mode else "deployment"
    return {"customer_id": customer_id, "mode": mode, "source": source}


class OutboundBody(BaseModel):
    number_id: str
    agent_id: str = Field(min_length=1, max_length=100)
    destinations: list[str] = Field(min_length=1, max_length=MAX_BATCH_SIZE)
    mode: str
    scheduled_at: datetime | None = None
    recording_mode: str | None = None
    prompt_variables: dict[str, str] = Field(default_factory=dict)


class ProgrammaticOutboundBody(BaseModel):
    number_id: str
    agent_id: str = Field(min_length=1, max_length=100)
    destinations: list[str] = Field(min_length=1, max_length=MAX_BATCH_SIZE)
    recording_mode: str | None = None


def require_programmatic_api_key(customer_id: str, request: Request) -> None:
    """The experimental function accepts only workspace API keys, never browser or operator auth."""
    if customer_id not in request.app.state.directory.customers:
        raise HTTPException(404, "Workspace unavailable")
    scheme, _, bearer = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not bearer.strip():
        raise HTTPException(401, "Use a workspace API key")
    if not request.app.state.workspace_access.api_key_valid(customer_id, bearer.strip()):
        raise HTTPException(401, "Invalid workspace API key")
    request.state.workspace_role = "admin"


@app.post("/customers/{customer_id}/outbound")
async def create_outbound(customer_id: str, body: OutboundBody, request: Request) -> Response:
    require_customer(customer_id, request)
    require_feature(request, "outbound")
    try:
        if body.recording_mode == "provider":
            binding = request.app.state.outbound_dispatcher.binding(customer_id, body.number_id)
            provider = get_telephony_provider(binding.account.capacity.provider)
            if not provider or not provider.provider_recording:
                raise ValueError("This provider does not support provider recording")
        agent = await asyncio.to_thread(request.app.state.agents.get, customer_id, body.agent_id)
        if (not agent or agent.get("connection_type") != "telephony"
                or agent.get("outbound_number_id") != body.number_id):
            raise ValueError("Choose an agent configured for outbound calls from this phone number")
        prompt_values = validate_prompt_values(
            agent.get("live_prompt", ""),
            agent.get("post_call_prompt", "") if agent.get("post_call_enabled") else "",
            body.prompt_variables,
        )
        intent = OutboundRequest(
            customer_id, body.number_id, tuple(body.destinations), body.mode,
            body.scheduled_at, body.recording_mode, body.agent_id, prompt_values,
        )
        batch = await request.app.state.outbound_dispatcher.submit(
            intent, request.headers.get("Idempotency-Key", ""),
            getattr(request.state, "auth_user", {}).get("id"),
        )
    except IdempotencyConflict as exc:
        raise HTTPException(409, "Idempotency key already used for different request") from exc
    except OutboundRateLimited as exc:
        raise HTTPException(429, str(exc), headers={"Retry-After": str(exc.retry_after)}) from exc
    except InsufficientCallBalance as exc:
        raise HTTPException(402, {
            "reason": "insufficient_credits", "message": "Add credits before starting a call",
            "balance": str(exc.balance), "required_balance": str(exc.required_balance),
            "currency": exc.currency,
        }) from exc
    except LookupError as exc:
        raise HTTPException(404, "Customer number unavailable") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    batch_data = asdict(batch)
    batch_data.pop("traceparent", None)
    batch_data.pop("tracestate", None)
    batch_data["jobs"] = [asdict(job) for job in batch.jobs[:MAX_PAGE_LIMIT]]
    return JSONResponse(
        {**batch_data, "status": batch.status, "recording_mode": body.recording_mode,
         "pagination": page_metadata(len(batch.jobs), MAX_PAGE_LIMIT, 0)},
        status_code=409 if batch.status == "rejected" else 202,
    )


@app.get("/customers/{customer_id}/outbound/{batch_id}")
async def get_outbound(customer_id: str, batch_id: UUID, request: Request,
                       limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
                       offset: int = Query(0, ge=0, le=MAX_PAGE_OFFSET)) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "outbound")
    batch = await asyncio.to_thread(request.app.state.outbound.get_batch, str(batch_id))
    if batch is None or batch.customer_id != customer_id:
        raise HTTPException(404)
    binding = request.app.state.outbound_dispatcher.binding(customer_id, batch.number_id)
    jobs = []
    for job in batch.jobs[offset:offset + limit]:
        call = await asyncio.to_thread(request.app.state.store.get_provider_call, binding.account.scope,
                                       job.provider_call_id) if job.provider_call_id else None
        jobs.append({**asdict(job), "session_id": call.session_id if call else None})
    recording_mode = await asyncio.to_thread(request.app.state.outbound.recording_mode_for_job, batch.jobs[0].job_id)
    batch_data = asdict(batch)
    batch_data.pop("traceparent", None)
    batch_data.pop("tracestate", None)
    return {**batch_data, "status": batch.status, "recording_mode": recording_mode, "jobs": jobs,
            "pagination": page_metadata(len(batch.jobs), limit, offset)}


@app.post("/programmatic/customers/{customer_id}/outbound", status_code=202)
async def create_programmatic_outbound(
    customer_id: str, body: ProgrammaticOutboundBody, request: Request,
) -> Response:
    """Experimental programmatic-only call trigger; the durable task places the call asynchronously."""
    require_programmatic_api_key(customer_id, request)
    require_feature(request, "outbound")
    idempotency_key = request.headers.get("Idempotency-Key", "").strip()
    if not idempotency_key:
        raise HTTPException(400, "Idempotency-Key header is required")
    try:
        if body.recording_mode == "provider":
            binding = request.app.state.outbound_dispatcher.binding(customer_id, body.number_id)
            provider = get_telephony_provider(binding.account.capacity.provider)
            if not provider or not provider.provider_recording:
                raise ValueError("This provider does not support provider recording")
        agent = await asyncio.to_thread(request.app.state.agents.get, customer_id, body.agent_id)
        if (not agent or agent.get("connection_type") != "telephony"
                or agent.get("outbound_number_id") != body.number_id):
            raise ValueError("Choose an agent configured for outbound calls from this phone number")
        intent = OutboundRequest(
            customer_id, body.number_id, tuple(body.destinations), "immediate", None,
            body.recording_mode, body.agent_id,
        )
        batch = await request.app.state.outbound_dispatcher.submit(
            intent, idempotency_key, None, "programmatic",
        )
    except IdempotencyConflict as exc:
        raise HTTPException(409, "Idempotency key already used for a different request") from exc
    except OutboundRateLimited as exc:
        raise HTTPException(429, str(exc), headers={"Retry-After": str(exc.retry_after)}) from exc
    except InsufficientCallBalance as exc:
        raise HTTPException(402, {
            "reason": "insufficient_credits", "message": "Add credits before starting a call",
            "balance": str(exc.balance), "required_balance": str(exc.required_balance),
            "currency": exc.currency,
        }) from exc
    except LookupError as exc:
        raise HTTPException(404, "Workspace phone number unavailable") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if batch.status != "rejected":
        try:
            await asyncio.to_thread(request.app.state.programmatic_outbound_tasks.enqueue_outbound, batch.batch_id)
        except Exception as exc:
            # The batch is durable. Repeating the request with the same key safely re-enqueues its deterministic task.
            log_event("programmatic_outbound_enqueue_failed")
            raise HTTPException(503, "Call request was saved but could not be queued; retry with the same Idempotency-Key") from exc
    data = asdict(batch)
    data.pop("traceparent", None)
    data.pop("tracestate", None)
    data["jobs"] = [asdict(job) for job in batch.jobs[:MAX_PAGE_LIMIT]]
    data["status"] = "queued" if batch.status != "rejected" else batch.status
    data["dispatch"] = "programmatic"
    return JSONResponse({**data, "pagination": page_metadata(len(batch.jobs), MAX_PAGE_LIMIT, 0)},
                        status_code=409 if batch.status == "rejected" else 202)


@app.get("/programmatic/customers/{customer_id}/outbound/{batch_id}")
async def get_programmatic_outbound(customer_id: str, batch_id: UUID, request: Request) -> dict:
    require_programmatic_api_key(customer_id, request)
    require_feature(request, "outbound")
    batch = await asyncio.to_thread(request.app.state.outbound.get_batch, str(batch_id))
    if batch is None or batch.customer_id != customer_id or batch.dispatch_lane != "programmatic":
        raise HTTPException(404)
    return {"batch_id": batch.batch_id, "workspace_id": customer_id,
            "status": batch.status, "jobs": [asdict(job) for job in batch.jobs]}


@app.post("/internal/tasks/programmatic-outbound/{batch_id}")
async def dispatch_programmatic_outbound_task(batch_id: UUID, request: Request) -> dict:
    tasks: CloudTasksDispatcher | None = getattr(request.app.state, "programmatic_outbound_tasks", None)
    if tasks is None or not tasks.verify_token(request.headers.get("authorization")):
        raise HTTPException(401, "Task authentication required")
    batch = await asyncio.to_thread(request.app.state.outbound.get_batch, str(batch_id))
    if batch is None or batch.dispatch_lane != "programmatic":
        # A deleted/stale task must not be retried forever.
        return {"status": "missing"}
    await request.app.state.outbound_dispatcher.dispatch_for_task(str(batch_id))
    return {"batch_id": str(batch_id), "status": "dispatched"}


@app.post("/customers/{customer_id}/outbound/jobs/{job_id}/hangup")
async def hangup_customer_outbound_job(customer_id: str, job_id: UUID, request: Request) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "outbound")
    job = await asyncio.to_thread(request.app.state.outbound.get_job, str(job_id))
    if job is None or job.customer_id != customer_id:
        raise HTTPException(404)
    if job.status == "ended":
        return {"job_id": job.job_id, "status": "ended"}
    if job.status in {"failed", "rejected"}:
        raise HTTPException(409, "Outbound call is no longer active")
    if not job.provider_call_id:
        raise HTTPException(409, "Outbound call has not reached the carrier yet")
    try:
        binding = request.app.state.outbound_dispatcher.binding(customer_id, job.number_id)
        await call_control_adapter(binding.account).hangup(job.provider_call_id)
    except LookupError as exc:
        raise HTTPException(404, "Outbound phone number is unavailable") from exc
    except ProviderDetailsError as exc:
        raise HTTPException(503, "Call ending is unavailable for this provider") from exc
    except Exception as exc:
        log_event("outbound_call_hangup_failed", job_id=job.job_id)
        raise HTTPException(502, "Telephony provider could not end the call") from exc
    return {"job_id": job.job_id, "status": "ending"}


class PostCallBody(BaseModel):
    enabled: bool = True
    prompt: str = Field(max_length=20000)
    output_schema: dict
    criteria: list[str] = Field(max_length=100)
    post_call_webhook_url: str | None = Field(default=None, max_length=2048)
    post_call_webhook_token_env: str | None = Field(default=None, max_length=128)
    post_call_mcp_servers: list[dict] = Field(default_factory=list, max_length=10)


class AgentBody(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    connection_type: str = Field(default="websocket", max_length=20)
    call_direction: str = Field(default="both", max_length=20)
    inbound_number_id: str | None = Field(default=None, max_length=100)
    allow_inbound_routing_override: bool = False
    outbound_number_id: str | None = Field(default=None, max_length=100)
    websocket_connection_id: str | None = Field(default=None, max_length=100)
    stt_provider: str = Field(min_length=1, max_length=80)
    tts_provider: str = Field(min_length=1, max_length=80)
    llm_provider: str = Field(min_length=1, max_length=80)
    stt_model: str = Field(default="", max_length=120)
    tts_model: str = Field(default="", max_length=120)
    tts_voice: str = Field(default="", max_length=160)
    llm_model: str = Field(default="", max_length=120)
    languages: list[str] = Field(default_factory=list, max_length=30)
    language: str | None = Field(default=None, max_length=80)
    live_prompt: str = Field(min_length=1, max_length=20000)
    post_call_enabled: bool = True
    post_call_prompt: str = Field(max_length=20000)
    post_call_provider: str = Field(default="sarvam", max_length=80)
    post_call_model: str | None = Field(default=None, max_length=120)
    post_call_webhook_url: str | None = Field(default=None, max_length=2048)
    post_call_webhook_token_env: str | None = Field(default=None, max_length=128)
    post_call_mcp_servers: list[dict] = Field(default_factory=list, max_length=10)
    post_call_mcp_server_ids: list[str] = Field(default_factory=list, max_length=10)
    knowledge_base_ids: list[str] = Field(default_factory=list, max_length=50)
    post_call_knowledge_base_ids: list[str] = Field(default_factory=list, max_length=50)
    criteria: list[str] = Field(max_length=100)
    output_schema: dict


class TTSPreviewBody(BaseModel):
    provider_id: str = Field(min_length=1, max_length=80)
    model_id: str = Field(min_length=1, max_length=120)
    voice_id: str = Field(min_length=1, max_length=160)
    gender: str | None = Field(default=None, max_length=20)
    languages: list[str] = Field(default_factory=list, max_length=30)
    language_code: str | None = Field(default=None, max_length=20)
    text: str | None = Field(default=None, max_length=2500)


class KnowledgeBaseBody(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=2000)


class KnowledgeUrlBody(BaseModel):
    label: str = Field(min_length=1, max_length=200)
    url: str = Field(min_length=8, max_length=2048)


class KnowledgeFileBody(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    content_type: str = Field(default="application/octet-stream", max_length=150)
    content_base64: str = Field(min_length=4, max_length=14_000_000)


class MCPServerBody(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    transport: str = Field(default="http", max_length=20)
    url: str = Field(min_length=8, max_length=2048)
    token_env: str | None = Field(default=None, max_length=128)


class TelephonyUsageRateBody(BaseModel):
    number_id: str = Field(min_length=1, max_length=100)
    inbound_per_minute: str | None = Field(default=None, max_length=50)
    outbound_per_minute: str | None = Field(default=None, max_length=50)


class UsagePricingBody(BaseModel):
    currency: str = Field(min_length=3, max_length=3)
    rates: list[TelephonyUsageRateBody] = Field(default_factory=list, max_length=500)


class PlatformProviderRateBody(BaseModel):
    category: str = Field(min_length=1, max_length=32)
    provider_id: str = Field(min_length=1, max_length=80)
    model_id: str | None = Field(default=None, max_length=120)
    metric: str = Field(min_length=1, max_length=80)
    provider_cost: str | None = Field(default=None, max_length=50)
    customer_unit: str | None = Field(default=None, max_length=32)
    customer_price: str | None = Field(default=None, max_length=50)
    first_pulse_seconds: int | None = Field(default=None, ge=1, le=3600)
    incremental_pulse_seconds: int | None = Field(default=None, ge=1, le=3600)


class PlatformPricingBody(BaseModel):
    currency: str = Field(min_length=3, max_length=3)
    rates: list[PlatformProviderRateBody] = Field(default_factory=list, max_length=200)


class PlatformPlaygroundRunBody(BaseModel):
    stage: Literal["llm", "stt", "tts"]
    provider_id: str = Field(min_length=1, max_length=80)
    model_id: str = Field(min_length=1, max_length=120)
    text: str = Field(default="", max_length=12000)
    system_instruction: str = Field(default="", max_length=8000)
    language_code: str = Field(default="ta-IN", max_length=20)
    voice_id: str = Field(default="", max_length=160)
    audio_base64: str = Field(default="", max_length=12_000_000)
    region: str | None = Field(default=None, max_length=40)


class CreditGrantBody(BaseModel):
    user_id: str = Field(min_length=1, max_length=200)
    amount: str = Field(min_length=1, max_length=40)
    description: str = Field(default="Manual credit allocation", max_length=240)
    idempotency_key: str | None = Field(default=None, max_length=200)


class CallCapacityPlanBody(BaseModel):
    label: str = Field(min_length=1, max_length=60)
    concurrent_calls: int = Field(ge=0, le=10_000)
    call_starts_per_minute: int = Field(ge=1, le=10_000)


class CallCapacityPlanSelectionBody(BaseModel):
    plan_id: str = Field(min_length=1, max_length=80)


class PlatformModelBody(BaseModel):
    model_id: str = Field(min_length=1, max_length=120)


class PlatformModelsImportBody(BaseModel):
    model_ids: list[str] = Field(min_length=1, max_length=100)


class PlatformProviderDefaultBody(BaseModel):
    provider_id: str = Field(min_length=1, max_length=120)


class PlatformModelRetireBody(BaseModel):
    model_id: str = Field(min_length=1, max_length=120)
    replacement_model_id: str = Field(min_length=1, max_length=120)


class PlatformSpeechLanguageBody(BaseModel):
    code: str = Field(min_length=2, max_length=6)
    enabled: bool = True


class PlatformSpeechLanguagesBody(BaseModel):
    languages: list[PlatformSpeechLanguageBody] = Field(default_factory=list, max_length=100)


class PlatformTTSVoiceBody(BaseModel):
    id: str = Field(min_length=1, max_length=120)
    label: str = Field(min_length=1, max_length=120)
    gender: str = Field(default="unspecified", max_length=20)
    languages: list[str] = Field(min_length=1, max_length=100)
    enabled: bool = True


class PlatformTTSVoicesBody(BaseModel):
    voices: list[PlatformTTSVoiceBody] = Field(default_factory=list, max_length=500)


class PlatformProviderCredentialsBody(BaseModel):
    credentials: dict[str, str] = Field(min_length=1, max_length=4)


class LangChainCapabilitiesBody(BaseModel):
    mcp_tools: bool
    knowledge_base_context: bool


class FeatureFlagUpdate(BaseModel):
    id: str = Field(min_length=1, max_length=80)
    enabled: bool


class FeatureFlagsBody(BaseModel):
    flags: list[FeatureFlagUpdate] = Field(default_factory=list, max_length=100)


@app.get("/customers/{customer_id}/knowledge-bases")
async def list_knowledge_bases(customer_id: str, request: Request,
                               limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
                               offset: int = Query(0, ge=0, le=MAX_PAGE_OFFSET)) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "knowledge_base")
    items, total = await asyncio.to_thread(request.app.state.knowledge_bases.list_page, customer_id, limit, offset)
    return paged_collection("knowledge_bases", items, total, limit, offset)


@app.post("/customers/{customer_id}/knowledge-bases")
async def create_knowledge_base(customer_id: str, body: KnowledgeBaseBody, request: Request) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "knowledge_base")
    try:
        return await asyncio.to_thread(request.app.state.knowledge_bases.save,
                                       customer_id, body.name, body.description)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/customers/{customer_id}/knowledge-bases/{base_id}")
async def get_knowledge_base(customer_id: str, base_id: UUID, request: Request,
                             limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
                             offset: int = Query(0, ge=0, le=MAX_PAGE_OFFSET)) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "knowledge_base")
    item = await asyncio.to_thread(request.app.state.knowledge_bases.get, customer_id, str(base_id), limit, offset)
    if item is None:
        raise HTTPException(404, "Knowledge base not found")
    item["pagination"] = item.pop("sources_pagination")
    return item


@app.put("/customers/{customer_id}/knowledge-bases/{base_id}")
async def update_knowledge_base(customer_id: str, base_id: UUID, body: KnowledgeBaseBody, request: Request) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "knowledge_base")
    try:
        return await asyncio.to_thread(request.app.state.knowledge_bases.save,
                                       customer_id, body.name, body.description, str(base_id))
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.delete("/customers/{customer_id}/knowledge-bases/{base_id}")
async def delete_knowledge_base(customer_id: str, base_id: UUID, request: Request) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "knowledge_base")
    identifier = str(base_id)
    linked = await asyncio.to_thread(request.app.state.agents.list, customer_id)
    if any(identifier in agent.get("knowledge_base_ids", [])
           or identifier in agent.get("post_call_knowledge_base_ids", []) for agent in linked):
        raise HTTPException(409, "Remove this knowledge base from agents before deleting it")
    deleted = await asyncio.to_thread(request.app.state.knowledge_bases.delete, customer_id, identifier)
    if not deleted:
        raise HTTPException(404, "Knowledge base not found")
    return {"deleted": True}


@app.post("/customers/{customer_id}/knowledge-bases/{base_id}/sources/urls")
async def add_knowledge_url(customer_id: str, base_id: UUID, body: KnowledgeUrlBody, request: Request) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "knowledge_base")
    try:
        return await asyncio.to_thread(request.app.state.knowledge_bases.add_url,
                                       customer_id, str(base_id), body.label, body.url)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/customers/{customer_id}/knowledge-bases/{base_id}/sources/files")
async def add_knowledge_file(customer_id: str, base_id: UUID, body: KnowledgeFileBody, request: Request) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "knowledge_base")
    try:
        content = base64.b64decode(body.content_base64, validate=True)
        return await asyncio.to_thread(request.app.state.knowledge_bases.add_file,
                                       customer_id, str(base_id), body.name, body.content_type, content)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(422, str(exc) or "Invalid base64 file content") from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.delete("/customers/{customer_id}/knowledge-bases/{base_id}/sources/{source_id}")
async def delete_knowledge_source(customer_id: str, base_id: UUID, source_id: UUID, request: Request) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "knowledge_base")
    deleted = await asyncio.to_thread(request.app.state.knowledge_bases.delete_source,
                                      customer_id, str(base_id), str(source_id))
    if not deleted:
        raise HTTPException(404, "Knowledge source not found")
    return {"deleted": True}


@app.get("/customers/{customer_id}/mcp-servers")
async def list_mcp_servers(customer_id: str, request: Request,
                           limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
                           offset: int = Query(0, ge=0, le=MAX_PAGE_OFFSET)) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "mcp_servers")
    items, total = await asyncio.to_thread(request.app.state.mcp_servers.list_page, customer_id, limit, offset)
    return paged_collection("servers", items, total, limit, offset)


@app.post("/customers/{customer_id}/mcp-servers")
async def create_mcp_server(customer_id: str, body: MCPServerBody, request: Request) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "mcp_servers")
    try:
        return await asyncio.to_thread(request.app.state.mcp_servers.save, customer_id,
                                       body.name, body.transport, body.url, body.token_env)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.put("/customers/{customer_id}/mcp-servers/{server_id}")
async def update_mcp_server(customer_id: str, server_id: UUID, body: MCPServerBody, request: Request) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "mcp_servers")
    try:
        identifier = str(server_id)
        agents = await asyncio.to_thread(request.app.state.agents.list, customer_id)
        updated_server = {"name": body.name, "transport": body.transport,
                          "url": body.url, "token_env": body.token_env}
        for agent in agents:
            if identifier in agent.get("post_call_mcp_server_ids", []):
                normalize_mcp_servers([updated_server, *agent.get("post_call_mcp_servers", [])])
        return await asyncio.to_thread(request.app.state.mcp_servers.save, customer_id,
                                       body.name, body.transport, body.url, body.token_env, identifier)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.delete("/customers/{customer_id}/mcp-servers/{server_id}")
async def delete_mcp_server(customer_id: str, server_id: UUID, request: Request) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "mcp_servers")
    identifier = str(server_id)
    agents = await asyncio.to_thread(request.app.state.agents.list, customer_id)
    if any(identifier in agent.get("post_call_mcp_server_ids", []) for agent in agents):
        raise HTTPException(409, "Remove this MCP server from agents before deleting it")
    deleted = await asyncio.to_thread(request.app.state.mcp_servers.delete, customer_id, identifier)
    if not deleted:
        raise HTTPException(404, "MCP server not found")
    return {"deleted": True}


@app.get("/customers/{customer_id}/usage-pricing")
async def get_usage_pricing(customer_id: str, request: Request,
                            limit: int = Query(100, ge=1, le=MAX_RATE_PAGE_LIMIT),
                            offset: int = Query(0, ge=0, le=MAX_PAGE_OFFSET)) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "usage")
    result, total = await asyncio.to_thread(request.app.state.usage_pricing.get_page, customer_id, limit, offset)
    result["pagination"] = page_metadata(total, limit, offset)
    return result


@app.put("/customers/{customer_id}/usage-pricing")
async def set_usage_pricing(customer_id: str, body: UsagePricingBody, request: Request) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "usage")
    directory: Directory = request.app.state.directory
    number_ids = {binding.number_id for binding in directory.numbers.values()
                  if binding.customer.customer_id == customer_id}
    if any(rate.number_id not in number_ids for rate in body.rates):
        raise HTTPException(422, "Rates can only be configured for phone numbers in this workspace")
    try:
        return await asyncio.to_thread(
            request.app.state.usage_pricing.save, customer_id, body.currency,
            [rate.model_dump() for rate in body.rates],
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/customers/{customer_id}/credits")
async def get_workspace_credits(customer_id: str, request: Request) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "usage")
    summary = await asyncio.to_thread(request.app.state.credit_ledger.summary, customer_id)
    currency = (await asyncio.to_thread(request.app.state.platform_pricing.get))["currency"]
    current = next((item for item in summary["balances"] if item["currency"] == currency), None)
    return {**summary, "currency": currency,
            "allocated": current["allocated"] if current else 0,
            "used": current["used"] if current else 0,
            "balance": current["balance"] if current else 0}


@app.get("/platform-admin/pricing")
async def get_platform_pricing(request: Request) -> dict:
    require_super_admin(request)
    require_feature(request, "platform_pricing")
    return await asyncio.to_thread(request.app.state.platform_pricing.get)


@app.get("/platform-admin/credits")
async def get_platform_credits(request: Request) -> dict:
    require_super_admin(request)
    owners = await asyncio.to_thread(request.app.state.workspace_access.credit_owners)
    pricing = await asyncio.to_thread(request.app.state.platform_pricing.get)
    currency = pricing["currency"]
    users = []
    for owner in owners:
        summary = await asyncio.to_thread(request.app.state.credit_ledger.summary, owner["user_id"])
        balances = summary.get("balances", [])
        current = next((item for item in balances if item["currency"] == currency), None)
        users.append({**owner,
                           "currency": currency, "allocated": current["allocated"] if current else 0,
                           "used": current["used"] if current else 0,
                           "balance": current["balance"] if current else 0, "balances": balances})
    return {"currency": currency, "users": users}


@app.post("/platform-admin/credits/grants")
async def grant_platform_credits(body: CreditGrantBody, request: Request) -> dict:
    session = require_super_admin(request)
    if await asyncio.to_thread(request.app.state.auth_provider.user_by_id, body.user_id) is None:
        raise HTTPException(404, "User not found")
    currency = (await asyncio.to_thread(request.app.state.platform_pricing.get))["currency"]
    try:
        entry = await asyncio.to_thread(
            request.app.state.credit_funding.issue, body.user_id, body.amount, currency,
            body.description, source="manual_admin", actor_id=session["user"]["id"],
            idempotency_key=body.idempotency_key,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    summary = await asyncio.to_thread(request.app.state.credit_ledger.summary, body.user_id)
    current = next((item for item in summary["balances"] if item["currency"] == currency), None)
    return {"entry": entry, "balance": current["balance"] if current else 0,
            "allocated": current["allocated"] if current else 0, "used": current["used"] if current else 0,
            "currency": currency}


@app.get("/platform-admin/analytics")
async def get_platform_analytics(request: Request,
                                 limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
                                 offset: int = Query(0, ge=0, le=MAX_PAGE_OFFSET),
                                 date_from: date | None = Query(default=None),
                                 date_to: date | None = Query(default=None)) -> dict:
    require_super_admin(request)
    if (date_from is None) != (date_to is None):
        raise HTTPException(422, "Both date_from and date_to are required together")
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, "date_from must be on or before date_to")
    if date_from and date_to and (date_to - date_from).days > 365:
        raise HTTPException(422, "Date range cannot exceed 366 days")
    return await cached_read(
        request, "platform-analytics", "platform", {"limit": limit, "offset": offset,
            "date_from": date_from.isoformat() if date_from else None,
            "date_to": date_to.isoformat() if date_to else None},
        PLATFORM_ANALYTICS_CACHE_TTL_SECONDS,
        lambda: asyncio.to_thread(request.app.state.store.platform_analytics, limit, offset,
            date_from.isoformat() if date_from else None, date_to.isoformat() if date_to else None),
    )


@app.get("/platform-admin/call-capacity")
async def get_platform_call_capacity(request: Request) -> dict:
    require_super_admin(request)
    state = request.app.state
    workspaces = await asyncio.to_thread(state.workspace_store.list)
    workspace_by_id = {item["id"]: item for item in workspaces}
    owners = await asyncio.to_thread(state.workspace_access.credit_owners)
    accounts = []
    owned_workspace_ids: set[str] = set()
    for owner in owners:
        owner_workspaces = [item for item in owner["workspaces"] if item["customer_id"] in workspace_by_id]
        if not owner_workspaces:
            continue
        owned_workspace_ids.update(item["customer_id"] for item in owner_workspaces)
        accounts.append({"account_id": owner["user_id"],
                         "label": owner["display_name"] or owner["email"],
                         "email": owner["email"],
                         "workspaces": [{"workspace_id": item["customer_id"], "label": item["label"]}
                                        for item in owner_workspaces]})
    # Legacy operator-managed workspaces without an owner retain an independent
    # account scope until they are linked to an account.
    for workspace in workspaces:
        if workspace["id"] not in owned_workspace_ids:
            accounts.append({"account_id": workspace["id"], "label": workspace["label"], "email": None,
                             "workspaces": [{"workspace_id": workspace["id"], "label": workspace["label"]}]})
    account_ids = [item["account_id"] for item in accounts]
    plan_data = await asyncio.to_thread(state.platform_call_capacity.list, account_ids)
    assignments = plan_data["assignments"]
    result = []
    plans_by_id = {item["plan_id"]: item for item in plan_data["plans"]}
    for account in accounts:
        route = state.directory.direct_route(account["workspaces"][0]["workspace_id"], "web",
                                             state.settings.runtime_provider)
        snapshot = await capacity_call(state.capacity, "status", route)
        account_scope = snapshot["scopes"].get("account", snapshot["scopes"]["customer"])
        assignment = assignments[account["account_id"]]
        plan = plans_by_id[assignment["plan_id"]]
        result.append({**account,
                       "plan_id": plan["plan_id"], "plan_label": plan["label"],
                       "concurrent_calls": plan["concurrent_calls"], "assignment_source": assignment["source"],
                       "call_starts_per_minute": plan["call_starts_per_minute"],
                       "call_starts_this_minute": await asyncio.to_thread(
                           state.platform_call_capacity.call_starts_in_window, account["account_id"]),
                       "open_calls": account_scope["used"],
                       "available_calls": max(0, account_scope["limit"] - account_scope["used"])})
    return {**plan_data, "accounts": result,
            "service_ceilings": {"platform_calls": state.settings.max_calls,
                                 "runtime_calls": state.settings.runtime_max_calls}}


@app.post("/platform-admin/call-capacity/plans")
async def create_call_capacity_plan(body: CallCapacityPlanBody, request: Request) -> dict:
    require_super_admin(request)
    try:
        await asyncio.to_thread(request.app.state.platform_call_capacity.create, body.label, body.concurrent_calls,
                                body.call_starts_per_minute)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    state = request.app.state
    return await get_platform_call_capacity(request)


@app.put("/platform-admin/call-capacity/plans/{plan_id}")
async def update_call_capacity_plan(plan_id: str, body: CallCapacityPlanBody, request: Request) -> dict:
    require_super_admin(request)
    try:
        await asyncio.to_thread(request.app.state.platform_call_capacity.update,
                                plan_id, body.label, body.concurrent_calls, body.call_starts_per_minute)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    state = request.app.state
    await refresh_directory(state)
    return await get_platform_call_capacity(request)


@app.delete("/platform-admin/call-capacity/plans/{plan_id}")
async def delete_call_capacity_plan(plan_id: str, request: Request) -> dict:
    require_super_admin(request)
    try:
        await asyncio.to_thread(request.app.state.platform_call_capacity.delete, plan_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return await get_platform_call_capacity(request)


@app.put("/platform-admin/call-capacity/default")
async def set_default_call_capacity_plan(body: CallCapacityPlanSelectionBody, request: Request) -> dict:
    require_super_admin(request)
    try:
        await asyncio.to_thread(request.app.state.platform_call_capacity.set_default, body.plan_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    return await get_platform_call_capacity(request)


@app.put("/platform-admin/call-capacity/accounts/{account_id}")
async def assign_account_call_capacity_plan(account_id: str,
                                              body: CallCapacityPlanSelectionBody,
                                              request: Request) -> dict:
    session = require_super_admin(request)
    state = request.app.state
    workspace_ids = {item["id"] for item in await asyncio.to_thread(state.workspace_store.list)}
    owners = await asyncio.to_thread(state.workspace_access.credit_owners)
    account_ids = {owner["user_id"] for owner in owners}
    for workspace_id in workspace_ids:
        owner_id = await asyncio.to_thread(state.workspace_access.credit_account_for_workspace, workspace_id)
        if owner_id is None:
            account_ids.add(workspace_id)
    if account_id not in account_ids:
        raise HTTPException(404, "Account unavailable")
    try:
        await asyncio.to_thread(state.platform_call_capacity.assign, account_id, body.plan_id,
                                source="manual", updated_by=session["user"]["id"])
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    await refresh_directory(state)
    return await get_platform_call_capacity(request)


@app.get("/platform-admin/catalog")
async def get_platform_catalog(request: Request) -> dict:
    require_super_admin(request)
    stages = await asyncio.to_thread(request.app.state.platform_models.catalog)
    for stage in STAGES:
        for provider in stages[stage]:
            provider["runtime_adapter_available"] = stage == "llm" or has_stage_adapter(stage, provider["id"])
            provider["model_discovery_supported"] = supports_model_discovery(stage, provider["id"])
            fields = PROVIDER_CREDENTIAL_FIELDS.get(provider["id"], {})
            provider["credential_fields"] = [{"id": field, "label": label} for field, label in fields.items()]
            provider["credential_status"] = await asyncio.to_thread(
                request.app.state.platform_credentials.status, stage, provider["id"],
            )
    default_telephony_provider = await asyncio.to_thread(
        request.app.state.platform_models.default_provider, "telephony",
    )
    for provider in stages["tts"]:
        provider["voice_catalog"] = {
            model_id: await asyncio.to_thread(request.app.state.platform_models.tts_voices,
                                              provider["id"], model_id)
            for model_id in provider["models"]
        }
        provider["language_catalog"] = {
            model_id: await asyncio.to_thread(request.app.state.platform_models.language_catalog,
                                              "tts", provider["id"], model_id)
            for model_id in provider["models"]
        }
    for provider in stages["stt"]:
        provider["language_catalog"] = {
            model_id: stt_language_options(provider["id"], model_id) for model_id in provider["models"]
        }
    langchain_capabilities = await asyncio.to_thread(request.app.state.platform_agent_capabilities.get)
    return {
        "agents": [
            *[{"id": provider.id, "label": provider.label, "kind": "Voice runtime", "models": []}
              for provider in PROVIDERS.values() if provider.kind == "core_engine"],
            {"id": "langchain", "label": "LangChain", "kind": "Post-call agent orchestration", "models": [],
             "capabilities": langchain_capabilities},
        ],
        "llm": stages["llm"],
        "stt": stages["stt"],
        "tts": stages["tts"],
        "telephony": [{"id": provider.id, "label": provider.label,
                       "default_provider": provider.id == default_telephony_provider,
                       "transports": list(provider.transports),
                       "inbound": provider.inbound_factory is not None,
                       "outbound": provider.outbound_factory is not None,
                       "account_details": provider.details_factory is not None,
                       "provider_recording": provider.provider_recording}
                      for provider in TELEPHONY_PROVIDERS.values()],
    }


@app.put("/platform-admin/catalog/{stage}/providers/default")
async def set_platform_provider_default(stage: str, body: PlatformProviderDefaultBody, request: Request) -> dict:
    require_super_admin(request)
    try:
        provider_id = await asyncio.to_thread(
            request.app.state.platform_models.set_default_provider, stage, body.provider_id,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"stage": stage, "provider_id": provider_id}


@app.put("/platform-admin/catalog/{stage}/{provider_id}/credentials")
async def set_platform_provider_credentials(stage: str, provider_id: str,
                                            body: PlatformProviderCredentialsBody, request: Request) -> dict:
    require_super_admin(request)
    try:
        status = await asyncio.to_thread(
            request.app.state.platform_credentials.save, stage, provider_id, body.credentials,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, "Platform provider credential encryption is not configured") from exc
    return {"credential_status": status}


@app.delete("/platform-admin/catalog/{stage}/{provider_id}/credentials")
async def delete_platform_provider_credentials(stage: str, provider_id: str, request: Request) -> dict:
    require_super_admin(request)
    try:
        status = await asyncio.to_thread(request.app.state.platform_credentials.delete, stage, provider_id)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"credential_status": status}


@app.post("/platform-admin/catalog/{stage}/{provider_id}/models")
async def add_platform_model(stage: str, provider_id: str, body: PlatformModelBody, request: Request) -> dict:
    require_super_admin(request)
    try:
        stages = await asyncio.to_thread(request.app.state.platform_models.add, stage, provider_id, body.model_id)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"stage_providers": stages}


@app.post("/platform-admin/catalog/{stage}/{provider_id}/models/discover")
async def discover_platform_models(stage: str, provider_id: str, request: Request) -> dict:
    require_super_admin(request)
    if not supports_model_discovery(stage, provider_id):
        raise HTTPException(422, "This provider does not expose a model-list endpoint. Manage its models in the platform catalog.")
    try:
        model_ids = await asyncio.to_thread(discover_models, stage, provider_id)
    except ModelDiscoveryError as exc:
        raise HTTPException(502 if not supports_model_discovery(stage, provider_id) else 503, str(exc)) from exc
    return {"stage": stage, "provider_id": provider_id, "model_ids": model_ids}


@app.post("/platform-admin/catalog/{stage}/{provider_id}/models/import")
async def import_platform_models(stage: str, provider_id: str, body: PlatformModelsImportBody,
                                 request: Request) -> dict:
    require_super_admin(request)
    try:
        return await asyncio.to_thread(request.app.state.platform_models.import_discovered,
                                        stage, provider_id, body.model_ids)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.put("/platform-admin/catalog/{stage}/{provider_id}/models/{model_id}/languages")
async def save_platform_model_languages(stage: str, provider_id: str, model_id: str,
                                        body: PlatformSpeechLanguagesBody, request: Request) -> dict:
    require_super_admin(request)
    try:
        languages = await asyncio.to_thread(
            request.app.state.platform_models.save_model_languages, stage, provider_id, model_id,
            [item.model_dump() for item in body.languages],
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"languages": languages}


@app.put("/platform-admin/catalog/tts/{provider_id}/models/{model_id}/voices")
async def save_platform_tts_voices(provider_id: str, model_id: str,
                                   body: PlatformTTSVoicesBody, request: Request) -> dict:
    require_super_admin(request)
    try:
        voices = await asyncio.to_thread(
            request.app.state.platform_models.save_tts_voices, provider_id, model_id,
            [item.model_dump() for item in body.voices],
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"voices": voices}


@app.put("/platform-admin/catalog/{stage}/{provider_id}/models/default")
async def set_platform_model_default(stage: str, provider_id: str, body: PlatformModelBody, request: Request) -> dict:
    require_super_admin(request)
    try:
        stages = await asyncio.to_thread(request.app.state.platform_models.set_default, stage, provider_id, body.model_id)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"stage_providers": stages}


@app.post("/platform-admin/catalog/{stage}/{provider_id}/models/retire")
async def retire_platform_model(stage: str, provider_id: str, body: PlatformModelRetireBody, request: Request) -> dict:
    require_super_admin(request)
    try:
        return await asyncio.to_thread(
            request.app.state.platform_models.retire, stage, provider_id,
            body.model_id, body.replacement_model_id,
        )
    except ValueError as exc:
        status_code = 409 if "currently using" in str(exc) else 422
        raise HTTPException(status_code, str(exc)) from exc


@app.put("/platform-admin/catalog/agents/langchain/capabilities")
async def set_langchain_capabilities(body: LangChainCapabilitiesBody, request: Request) -> dict:
    require_super_admin(request)
    capabilities = await asyncio.to_thread(
        request.app.state.platform_agent_capabilities.save, body.model_dump(),
    )
    return {"capabilities": capabilities}


@app.put("/platform-admin/pricing")
async def set_platform_pricing(body: PlatformPricingBody, request: Request) -> dict:
    require_super_admin(request)
    require_feature(request, "platform_pricing")
    try:
        return await asyncio.to_thread(
            request.app.state.platform_pricing.save,
            body.currency,
            [entry.model_dump() for entry in body.rates],
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/feature-flags")
async def get_feature_flags(request: Request) -> dict:
    current_session(request)
    return await asyncio.to_thread(request.app.state.feature_flags.get)


@app.put("/platform-admin/feature-flags")
async def set_feature_flags(body: FeatureFlagsBody, request: Request) -> dict:
    require_super_admin(request)
    try:
        return await asyncio.to_thread(
            request.app.state.feature_flags.save,
            [item.model_dump() for item in body.flags],
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/customers/{customer_id}/agents")
async def list_agents(customer_id: str, request: Request,
                      limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
                      offset: int = Query(0, ge=0, le=MAX_PAGE_OFFSET)) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "agents")
    state = request.app.state
    agents, total = await asyncio.to_thread(state.agents.list_page, customer_id, limit, offset)
    runtime = runtime_provider(state.settings.runtime_provider)
    for agent in agents:
        agent["core_engine"] = runtime.id
    stage_providers = await asyncio.to_thread(request.app.state.platform_models.catalog)
    for stage in STAGES:
        for provider in stage_providers[stage]:
            provider["runtime_adapter_available"] = stage == "llm" or has_stage_adapter(stage, provider["id"])
    post_call_models_by_provider = {provider["id"]: provider["models"] for provider in stage_providers["llm"]}
    tts_voices_by_model = {
        provider["id"]: {model_id: await asyncio.to_thread(
            request.app.state.platform_models.tts_voices, provider["id"], model_id, enabled_only=True,
        ) for model_id in provider["models"]}
        for provider in stage_providers["tts"]
    }
    tts_languages_by_model = {
        provider["id"]: {model_id: await asyncio.to_thread(
            lambda p=provider["id"], m=model_id: [language for language in
                request.app.state.platform_models.language_catalog("tts", p, m) if language["enabled"]],
        ) for model_id in provider["models"]}
        for provider in stage_providers["tts"]
    }
    stt_languages_by_model = {
        provider["id"]: {model_id: stt_language_options(provider["id"], model_id) for model_id in provider["models"]}
        for provider in stage_providers["stt"]
    }
    return paged_collection("agents", agents, total, limit, offset,
                            core_engine={"id": runtime.id, "label": runtime.label},
                            stage_providers=stage_providers,
                            post_call_models_by_provider=post_call_models_by_provider,
                            tts_voices_by_model=tts_voices_by_model,
                            tts_languages_by_model=tts_languages_by_model,
                            stt_languages_by_model=stt_languages_by_model)


@app.get("/customers/{customer_id}/agents/{agent_id}/versions")
async def list_agent_versions(customer_id: str, agent_id: UUID, request: Request) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "agents")
    versions = await asyncio.to_thread(request.app.state.agents.list_versions, customer_id, str(agent_id))
    if not versions:
        agent = await asyncio.to_thread(request.app.state.agents.get, customer_id, str(agent_id))
        if agent is None:
            raise HTTPException(404, "Agent not found")
    return {"agent_id": str(agent_id), "current_version": versions[0]["version"] if versions else 0,
            "versions": versions}


@app.post("/customers/{customer_id}/agents/{agent_id}/versions")
async def create_agent_version(customer_id: str, agent_id: UUID, body: AgentBody, request: Request) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "agents")
    store = request.app.state.agents
    agent_id = str(agent_id)
    existing = await asyncio.to_thread(store.get, customer_id, agent_id)
    if existing is None:
        raise HTTPException(404, "Agent not found")
    try:
        body = await validate_agent_stages(body, request)
        await validate_agent_connection(customer_id, body, request)
        await validate_agent_knowledge(customer_id, body, request)
        await validate_agent_mcp(customer_id, body, request)
        saved = await save_agent_with_inbound_routing(customer_id, body, request, agent_id,
                                                       version_action="new")
    except LookupError as exc:
        raise HTTPException(404, "Agent not found") from exc
    except (ValueError, SchemaError, sqlite3.IntegrityError) as exc:
        raise HTTPException(422, str(exc)) from exc
    versions = await asyncio.to_thread(store.list_versions, customer_id, agent_id)
    return {"agent": saved, "current_version": versions[0]["version"] if versions else 1}


@app.put("/customers/{customer_id}/agents/{agent_id}/versions/{version_number}")
async def update_agent_version(customer_id: str, agent_id: UUID, version_number: int,
                               body: AgentBody, request: Request) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "agents")
    if version_number < 1:
        raise HTTPException(404, "Agent version not found")
    store = request.app.state.agents
    agent_id = str(agent_id)
    existing = await asyncio.to_thread(store.get, customer_id, agent_id)
    if existing is None:
        raise HTTPException(404, "Agent not found")
    version = await asyncio.to_thread(store.get_version, customer_id, agent_id, version_number)
    if version is None:
        raise HTTPException(404, "Agent version not found")
    versions = await asyncio.to_thread(store.list_versions, customer_id, agent_id)
    current_version = versions[0]["version"] if versions else 0
    try:
        body = await validate_agent_stages(body, request)
        await validate_agent_connection(customer_id, body, request)
        await validate_agent_knowledge(customer_id, body, request)
        await validate_agent_mcp(customer_id, body, request)
        if version_number == current_version:
            saved = await save_agent_with_inbound_routing(customer_id, body, request, agent_id,
                                                           version_action="update_current")
        else:
            updated = await asyncio.to_thread(
                store.update_version_snapshot, customer_id, agent_id, version_number,
                body.model_dump(),
            )
            if not updated:
                raise HTTPException(404, "Agent version not found")
            saved = existing
    except LookupError as exc:
        raise HTTPException(404, "Agent not found") from exc
    except (ValueError, SchemaError, sqlite3.IntegrityError) as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"agent": saved, "saved_version": version_number, "current_version": current_version}


@app.post("/customers/{customer_id}/agents/{agent_id}/versions/{version_number}/activate")
async def activate_agent_version(customer_id: str, agent_id: UUID, version_number: int,
                                 request: Request) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "agents")
    store = request.app.state.agents
    agent_id = str(agent_id)
    existing = await asyncio.to_thread(store.get, customer_id, agent_id)
    if existing is None:
        raise HTTPException(404, "Agent not found")
    version = await asyncio.to_thread(store.get_version, customer_id, agent_id, version_number)
    if version is None:
        raise HTTPException(404, "Agent version not found")
    try:
        body = AgentBody.model_validate({**existing, **version["snapshot"]})
        body = await validate_agent_stages(body, request)
        await validate_agent_connection(customer_id, body, request)
        await validate_agent_knowledge(customer_id, body, request)
        await validate_agent_mcp(customer_id, body, request)
        saved = await save_agent_with_inbound_routing(customer_id, body, request, agent_id,
                                                       version_action="none")
    except LookupError as exc:
        raise HTTPException(404, "Agent not found") from exc
    except (ValueError, SchemaError, sqlite3.IntegrityError) as exc:
        raise HTTPException(422, str(exc)) from exc
    activated = await asyncio.to_thread(store.set_active_version, customer_id, agent_id, version_number)
    if not activated:
        raise HTTPException(404, "Agent version not found")
    saved["active_version_number"] = version_number
    return {"agent": saved, "active_version": version_number}


async def _synthesize_customer_voice_preview(
    request: Request, provider_id: str, model_id: str, voice_id: str,
    language_code: str | None, text: str | None, languages: list[str], gender: str | None = None,
    *, enabled_only: bool = True, region: str = "global",
):
    catalog = await asyncio.to_thread(request.app.state.platform_models.catalog)
    provider = next((item for item in catalog["tts"] if item["id"] == provider_id), None)
    if provider is None or model_id not in provider["models"]:
        raise VoicePreviewError(409, "This TTS provider or model is no longer active.")
    options = await asyncio.to_thread(
        request.app.state.platform_models.tts_voices, provider_id, model_id, enabled_only=enabled_only,
    )
    voice_id = voice_id or default_tts_voice(provider_id, model_id)
    voice = next((item for item in options if item["id"] == voice_id), None)
    if voice is None:
        raise VoicePreviewError(422, "Choose a voice supported by the selected TTS model.")
    selected_gender = (gender or "").strip().lower()
    voice_gender = str(voice.get("gender") or "unspecified").lower()
    if selected_gender not in {"", "all", "any"} and voice_gender not in {"unspecified", selected_gender}:
        raise VoicePreviewError(422, "Choose a voice that matches the selected gender.")
    if text is None or not text.strip():
        text, sample_language = sample_tts_text(provider_id, model_id, languages)
        language_code = language_code or sample_language
    try:
        language_code = normalize_preview_language(language_code or "English")
    except VoicePreviewError:
        raise
    if language_code not in voice["languages"]:
        raise VoicePreviewError(422, "Choose a language supported by the selected voice.")

    credentials: dict[str, str] = {}
    if provider_id in {"sarvam", "gcp"}:
        credentials = await asyncio.to_thread(
            request.app.state.platform_credentials.get_secret_values, "tts", provider_id,
        )
    with span("voice.agent.voice_preview", {
        "voice.tts.provider": provider_id, "voice.tts.model": model_id,
        "voice.tts.voice": voice_id, "voice.tts.gender": voice_gender,
    }):
        return await asyncio.to_thread(
            synthesize_voice_preview, provider_id, model_id, voice_id, text, language_code,
            request.app.state.settings.speech_tts_url, credentials, region,
        )


def _voice_preview_response(audio) -> Response:
    return Response(audio.content, media_type=audio.media_type, headers={
        "Cache-Control": "private, no-store", "Content-Disposition": 'inline; filename="voice-preview.wav"',
    })


@app.post("/customers/{customer_id}/tts/preview")
async def preview_tts(customer_id: str, body: TTSPreviewBody, request: Request) -> Response:
    require_customer(customer_id, request)
    require_feature(request, "agents")
    try:
        audio = await _synthesize_customer_voice_preview(
            request, body.provider_id, body.model_id, body.voice_id,
            body.language_code, body.text, body.languages, body.gender,
        )
    except VoicePreviewError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc
    return _voice_preview_response(audio)


@app.post("/customers/{customer_id}/agents/{agent_id}/voice-preview")
async def preview_agent_voice(customer_id: str, agent_id: str, request: Request) -> Response:
    require_customer(customer_id, request)
    require_feature(request, "agents")
    agent = await asyncio.to_thread(request.app.state.agents.get, customer_id, agent_id)
    if agent is None:
        raise HTTPException(404, "Agent not found")

    try:
        audio = await _synthesize_customer_voice_preview(
            request, str(agent.get("tts_provider") or ""), str(agent.get("tts_model") or ""),
            str(agent.get("tts_voice") or ""), None, None,
            list(agent.get("languages") or [agent.get("language") or "English"]),
        )
    except VoicePreviewError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc
    return _voice_preview_response(audio)


def _playground_cost(state, stage: str, provider_id: str, model_id: str,
                     quantities: dict[str, float]) -> dict:
    pricing = state.platform_pricing.get()
    rates = {(item["category"], item["provider_id"], item.get("model_id"), item["metric"]): item
             for item in pricing["rates"]}
    metrics = {
        "stt": {"audio_minute": quantities.get("audio_seconds", 0) / 60},
        "tts": {"characters_1000": quantities.get("characters", 0) / 1000},
        "llm": {
            "input_tokens_1m": quantities.get("input_tokens", 0) / 1_000_000,
            "output_tokens_1m": quantities.get("output_tokens", 0) / 1_000_000,
        },
    }[stage]
    provider_total = 0.0
    customer_total = 0.0
    provider_complete = True
    customer_complete = True
    for metric, quantity in metrics.items():
        row = rates.get((stage, provider_id, model_id, metric))
        provider_rate = row.get("provider_cost") if row else None
        customer_rate = row.get("customer_price") if row else None
        if provider_rate is None:
            provider_complete = False
        else:
            provider_total += quantity * float(provider_rate)
        scale = None
        if customer_rate is not None and row:
            try:
                scale = customer_units_per_provider_unit(metric, row.get("customer_unit"))
            except ValueError:
                scale = None
        if scale is None:
            customer_complete = False
        else:
            customer_total += quantity * float(customer_rate) * float(scale)
    return {
        "currency": pricing["currency"],
        "provider_cost": round(provider_total, 8) if provider_complete else None,
        "customer_price": round(customer_total, 8) if customer_complete else None,
        "provider_priced": provider_complete,
        "customer_priced": customer_complete,
    }


@app.post("/platform-admin/playground/run")
async def run_platform_playground(body: PlatformPlaygroundRunBody, request: Request) -> dict:
    """Run one explicit provider/model sample without storing its input or output."""
    require_super_admin(request)
    state = request.app.state
    catalog = await asyncio.to_thread(state.platform_models.catalog)
    provider = next((item for item in catalog[body.stage] if item["id"] == body.provider_id), None)
    if provider is None or body.model_id not in provider["models"]:
        raise HTTPException(409, "This provider or model is not active in the platform catalog.")
    region = body.region or ("global" if body.stage == "tts" or (body.stage == "stt" and body.model_id != "chirp_3")
                             else "asia-south1")
    if body.provider_id == "gcp":
        region_options = {
            "llm": {"global", "asia-south1", "asia-south2", "asia-southeast1", "us-central1", "us-east1", "europe-west4"},
            "stt": ({"global", "asia-south1", "asia-south2", "asia-southeast1", "us", "eu"}
                    if body.model_id == "chirp_3" else {"global", "us", "eu"}),
            "tts": ({"global", "us", "eu", "asia-southeast1"}
                    if "-Chirp3-HD-" in body.model_id else
                    {"global", "us", "eu", "asia-south1", "asia-south2", "asia-southeast1", "europe-west4", "us-central1"}),
        }[body.stage]
        if region not in region_options:
            if body.stage == "tts" and "-Chirp3-HD-" in body.model_id:
                raise HTTPException(
                    422,
                    "Google Chirp 3 HD supports Global, United States, Europe, and Singapore. "
                    "Choose one of those regions.",
                )
            raise HTTPException(422, "Choose a region supported for this Google Cloud model and stage.")
    credentials = await asyncio.to_thread(
        state.platform_credentials.get_secret_values, body.stage, body.provider_id,
    )
    started = time.perf_counter()
    result: dict = {"stage": body.stage, "provider_id": body.provider_id,
                    "model_id": body.model_id, "text": "", "audio_base64": None,
                    "audio_content_type": None, "region": region if body.provider_id == "gcp" else None}
    quantities: dict[str, float]
    try:
        if body.stage == "llm":
            prompt = body.text.strip()
            if not prompt:
                raise HTTPException(422, "Enter a prompt to test the language model.")
            if body.provider_id == "gcp":
                complete = _vertex_completion
            elif body.provider_id == "sarvam":
                complete = _sarvam_completion
            else:
                raise HTTPException(501, "This LLM provider does not have a playground adapter yet.")
            messages = ([{"role": "system", "content": body.system_instruction.strip()}]
                        if body.system_instruction.strip() else [])
            messages.append({"role": "user", "content": prompt})
            completion_kwargs = {"allow_end_call": False}
            if body.provider_id == "gcp":
                completion_kwargs["region"] = region
            completion = await asyncio.to_thread(
                complete, body.model_id, messages, credentials, **completion_kwargs,
            )
            result["text"] = completion.text
            quantities = {"input_tokens": completion.input_tokens,
                          "output_tokens": completion.output_tokens}
            result["usage"] = {"input_tokens": completion.input_tokens,
                               "output_tokens": completion.output_tokens}
        elif body.stage == "stt":
            if not body.audio_base64:
                raise HTTPException(422, "Upload a WAV file before running the STT test.")
            try:
                audio = base64.b64decode(body.audio_base64, validate=True)
                pcm = wav_to_pcm24k(audio)
            except (binascii.Error, ProtocolError) as exc:
                raise HTTPException(422, "Use a mono, 16-bit PCM WAV file sampled at 24 kHz.") from exc
            audio_seconds = len(pcm) / (24_000 * 2)
            if body.provider_id == "sarvam" and audio_seconds > 30:
                raise HTTPException(422, "Sarvam REST transcription supports clips up to 30 seconds.")
            if not has_stage_adapter("stt", body.provider_id):
                raise HTTPException(501, "This STT provider does not have a test adapter yet.")
            adapter = stt_adapter(body.provider_id)
            transcribe_kwargs = {"pcm": pcm, "model": body.model_id,
                                 "service_url": state.settings.speech_stt_url, "credentials": credentials,
                                 "language": body.language_code}
            if body.provider_id == "gcp":
                transcribe_kwargs["region"] = region
            transcript = await asyncio.to_thread(adapter.transcribe, **transcribe_kwargs)
            result["text"] = transcript
            quantities = {"audio_seconds": audio_seconds}
            result["usage"] = {"audio_seconds": round(audio_seconds, 3)}
        else:
            text = body.text.strip()
            if not text:
                raise HTTPException(422, "Enter text to test text-to-speech.")
            audio = await _synthesize_customer_voice_preview(
                request, body.provider_id, body.model_id, body.voice_id,
                body.language_code, text, [body.language_code], enabled_only=False,
                region=region,
            )
            result["audio_base64"] = base64.b64encode(audio.content).decode("ascii")
            result["audio_content_type"] = audio.media_type
            quantities = {"characters": len(text)}
            result["usage"] = {"characters": len(text)}
        result["estimate"] = await asyncio.to_thread(
            _playground_cost, state, body.stage, body.provider_id, body.model_id, quantities,
        )
        result["duration_ms"] = round((time.perf_counter() - started) * 1000)
        return result
    except HTTPException:
        raise
    except VoicePreviewError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc
    except ProtocolError as exc:
        code = str(exc)
        status = 503 if "credentials" in code or "service_url" in code else 502
        raise HTTPException(status, "The selected provider could not complete this test. Check its credentials, model access, and service availability.") from exc


@app.post("/customers/{customer_id}/agents/{agent_id}/pipeline-readiness")
async def check_agent_pipeline_readiness(customer_id: str, agent_id: str, request: Request) -> dict:
    """Verify the managed speech path before a test phone call is dispatched."""
    require_customer(customer_id, request)
    require_feature(request, "agents")
    require_feature(request, "outbound")
    state = request.app.state
    agent = await asyncio.to_thread(state.agents.get, customer_id, agent_id)
    if agent is None:
        raise HTTPException(404, "Agent not found")
    if agent.get("connection_type") != "telephony" or not agent.get("outbound_number_id"):
        raise HTTPException(422, "Assign an outbound phone number to this telephony agent before testing")
    if state.settings.runtime_provider != "chiefvoice-managed":
        raise HTTPException(503, "Pipeline preflight is unavailable for the configured runtime")

    llm_provider = str(agent.get("llm_provider") or "gcp")
    stt_provider = str(agent.get("stt_provider") or "sherpa")
    tts_provider = str(agent.get("tts_provider") or "chiefvoice")
    llm_credentials = await asyncio.to_thread(
        state.platform_credentials.get_secret_values, "llm", llm_provider,
    )
    stt_credentials = await asyncio.to_thread(
        state.platform_credentials.get_secret_values, "stt", stt_provider,
    )
    tts_credentials = (
        await asyncio.to_thread(state.platform_credentials.get_secret_values, "tts", tts_provider)
        if tts_provider in {"gcp", "sarvam"} else {}
    )
    def report_preflight(event: str, **fields: object) -> None:
        log_event(event, source="agent_pipeline_preflight", **fields)

    runtime = ManagedRealtimeRuntime(
        profile=agent, llm_credentials=llm_credentials,
        stt_credentials=stt_credentials, tts_credentials=tts_credentials,
        stt_url=state.settings.speech_stt_url, tts_url=state.settings.speech_tts_url,
        stt_model_languages=await asyncio.to_thread(
            state.platform_models.model_languages, "stt", str(agent.get("stt_provider") or "sherpa"),
            str(agent.get("stt_model") or "indicconformer-ta-ctc-int8"),
        ),
        tts_model_languages=await asyncio.to_thread(
            state.platform_models.model_languages, "tts", str(agent.get("tts_provider") or "chiefvoice"),
            str(agent.get("tts_model") or "chiefvoice-indic-onnx-v1"),
        ),
        on_event=report_preflight,
    )
    try:
        with span("voice.agent.pipeline_preflight", {"voice.agent.id": agent_id}):
            async with asyncio.timeout(runtime.configure_timeout_seconds):
                await runtime.configure(agent.get("live_prompt") or state.settings.instructions)
    except TimeoutError as exc:
        raise HTTPException(503, "Speech pipeline did not become ready before the preflight timed out") from exc
    except ProtocolError as exc:
        raise HTTPException(503, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(503, "Speech pipeline preflight failed") from exc
    finally:
        await runtime.aclose()
    return {"status": "ready", "stages": ["stt", "llm", "tts"]}


async def validate_agent_stages(body: AgentBody, request: Request) -> AgentBody:
    catalog = await asyncio.to_thread(request.app.state.platform_models.catalog)
    updates: dict[str, str] = {}
    for stage in STAGES:
        provider_id = getattr(body, f"{stage}_provider")
        provider = next((item for item in catalog[stage] if item["id"] == provider_id), None)
        if provider is None:
            raise HTTPException(422, f"Choose a supported {stage.upper()} provider")
        if (stage in {"stt", "tts"}
                and request.app.state.settings.runtime_provider == "chiefvoice-managed"
                and not has_stage_adapter(stage, provider_id)):
            raise HTTPException(
                422,
                f"No {stage.upper()} runtime adapter is registered for {provider_id}. "
                "Register the provider adapter before assigning this provider to a managed agent.",
            )
        model_field = f"{stage}_model"
        model_id = getattr(body, model_field) or provider["default_model"]
        if not model_id or model_id not in provider["models"]:
            raise HTTPException(422, f"Choose an active registered {stage.upper()} model")
        if (stage in {"stt", "tts"}
                and request.app.state.settings.runtime_provider == "chiefvoice-managed"
                and not await asyncio.to_thread(
                    request.app.state.platform_models.model_languages, stage, provider_id, model_id,
                )):
            raise HTTPException(
                422,
                f"Language capabilities are not registered for {provider_id} model {model_id}. "
                "Register the model's supported languages before assigning it to a managed agent.",
            )
        updates[model_field] = model_id

    selected_languages = body.languages or ([body.language] if body.language else [])
    if not selected_languages:
        raise HTTPException(422, "Choose at least one language for the agent")
    for stage in ("stt", "tts"):
        supported_locales = await asyncio.to_thread(
            request.app.state.platform_models.model_languages,
            stage, getattr(body, f"{stage}_provider"), updates[f"{stage}_model"],
        )
        supported_codes = {normalize_language_code(code) for code in supported_locales}
        unsupported = [language for language in selected_languages
                       if normalize_language_code(language) not in supported_codes]
        if unsupported:
            raise HTTPException(
                422,
                f"The selected {stage.upper()} model does not support: {', '.join(unsupported)}. "
                "Choose compatible languages or another model.",
            )

    selected_tts_voice = body.tts_voice.strip() or default_tts_voice(body.tts_provider, updates["tts_model"])
    active_voices = await asyncio.to_thread(
        request.app.state.platform_models.tts_voices, body.tts_provider, updates["tts_model"], enabled_only=True,
    )
    selected_voice = next((voice for voice in active_voices if voice["id"] == selected_tts_voice), None)
    if selected_voice is None:
        raise HTTPException(422, "Choose an enabled voice supported by the selected TTS model")
    voice_language_codes = {normalize_language_code(code) for code in selected_voice["languages"]}
    unsupported_voice_languages = [language for language in selected_languages
                                   if normalize_language_code(language) not in voice_language_codes]
    if unsupported_voice_languages:
        raise HTTPException(
            422,
            f"The selected TTS voice does not support: {', '.join(unsupported_voice_languages)}. "
            "Choose another voice or model.",
        )
    updates["tts_voice"] = selected_tts_voice

    post_call_provider = next((item for item in catalog["llm"] if item["id"] == body.post_call_provider), None)
    if post_call_provider is None:
        raise HTTPException(422, "Choose a supported post-call provider")
    post_call_model = body.post_call_model or post_call_provider["default_model"]
    if post_call_model and post_call_model not in post_call_provider["models"]:
        raise HTTPException(422, "Choose an active registered post-call model")
    updates["post_call_model"] = post_call_model
    return body.model_copy(update=updates)


async def validate_agent_knowledge(customer_id: str, body: AgentBody, request: Request) -> None:
    if body.post_call_knowledge_base_ids:
        capabilities = await asyncio.to_thread(request.app.state.platform_agent_capabilities.get)
        if not capabilities["knowledge_base_context"]:
            raise HTTPException(409, "Post-call knowledge base context is disabled by the platform administrator")
    if body.knowledge_base_ids or body.post_call_knowledge_base_ids:
        require_feature(request, "knowledge_base")
    store = request.app.state.knowledge_bases
    live_valid, post_call_valid = await asyncio.gather(
        asyncio.to_thread(store.has_ids, customer_id, body.knowledge_base_ids),
        asyncio.to_thread(store.has_ids, customer_id, body.post_call_knowledge_base_ids),
    )
    if not live_valid or not post_call_valid:
        raise HTTPException(422, "Choose knowledge bases from this workspace")


async def validate_agent_mcp(customer_id: str, body: AgentBody, request: Request) -> None:
    if body.post_call_mcp_server_ids or body.post_call_mcp_servers:
        capabilities = await asyncio.to_thread(request.app.state.platform_agent_capabilities.get)
        if not capabilities["mcp_tools"]:
            raise HTTPException(409, "Post-call MCP tools are disabled by the platform administrator")
    if body.post_call_mcp_server_ids or body.post_call_mcp_servers:
        require_feature(request, "mcp_servers")
    try:
        registered = await asyncio.to_thread(request.app.state.mcp_servers.resolve,
                                             customer_id, body.post_call_mcp_server_ids)
        normalize_mcp_servers(registered + body.post_call_mcp_servers)
    except LookupError as exc:
        raise HTTPException(422, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


async def validate_agent_connection(customer_id: str, body: AgentBody, request: Request) -> None:
    if body.connection_type not in {"telephony", "websocket"}:
        raise HTTPException(422, "Choose telephony or WebSocket as the agent connection")
    if body.connection_type == "websocket":
        require_feature(request, "websocket")
        if body.inbound_number_id or body.outbound_number_id:
            raise HTTPException(422, "WebSocket agents do not use phone numbers")
        if body.websocket_connection_id:
            profiles = await asyncio.to_thread(request.app.state.provider_profiles.list, customer_id)
            if not any(profile["id"] == body.websocket_connection_id and profile["kind"] == "web" for profile in profiles):
                raise HTTPException(422, "Choose a WebSocket connection from this workspace")
        return
    require_feature(request, "phone_numbers")
    if body.call_direction not in {"inbound", "outbound", "both"}:
        raise HTTPException(422, "Choose inbound, outbound, or both call directions")
    if body.call_direction in {"inbound", "both"}:
        require_feature(request, "inbound")
    if body.call_direction in {"outbound", "both"}:
        require_feature(request, "outbound")
    if body.websocket_connection_id:
        raise HTTPException(422, "Telephony agents do not use a WebSocket connection")
    directory: Directory = request.app.state.directory
    needs_inbound = body.call_direction in {"inbound", "both"}
    needs_outbound = body.call_direction in {"outbound", "both"}
    if needs_inbound and not body.inbound_number_id:
        raise HTTPException(422, "Select a phone number for inbound calls")
    if needs_outbound and not body.outbound_number_id:
        raise HTTPException(422, "Select a phone number for outbound calls")
    if not needs_inbound and body.inbound_number_id:
        raise HTTPException(422, "An inbound number is only valid when inbound calls are enabled")
    if not needs_outbound and body.outbound_number_id:
        raise HTTPException(422, "An outbound number is only valid when outbound calls are enabled")
    if needs_inbound:
        binding = directory.numbers.get(body.inbound_number_id or "")
        if not binding or binding.customer.customer_id != customer_id or binding.direction not in {"inbound", "both"}:
            raise HTTPException(422, "Choose an inbound-capable phone number from this workspace")
    if needs_outbound:
        binding = directory.numbers.get(body.outbound_number_id or "")
        provider = get_telephony_provider(binding.account.capacity.provider) if binding else None
        if (not binding or binding.customer.customer_id != customer_id
                or binding.direction not in {"outbound", "both"}
                or not provider or provider.outbound_factory is None):
            raise HTTPException(422, "Choose an outbound-capable phone number from this workspace")


def _inbound_route_context(customer_id: str, number_id: str, request: Request):
    state = request.app.state
    binding = state.directory.numbers.get(number_id)
    if not binding or not binding.number or binding.customer.customer_id != customer_id:
        raise HTTPException(422, "Choose an inbound-capable phone number from this workspace")
    provider = get_telephony_provider(binding.account.capacity.provider)
    if not provider or not provider.inbound_routing_factory:
        raise HTTPException(501, "Automatic inbound setup is not available for this phone provider yet")
    try:
        adapter = provider.inbound_routing_factory(binding.account)
    except ValueError as exc:
        raise HTTPException(503, "Phone provider credentials are unavailable for inbound setup") from exc
    return binding, provider, adapter


def _assign_inbound_route(customer_id: str, number_id: str, allow_override: bool, request: Request) -> bool:
    binding, provider, adapter = _inbound_route_context(customer_id, number_id, request)
    ref = quote(binding.account.capacity.reference, safe="")
    origin = request.app.state.settings.public_origin.rstrip("/")
    try:
        return request.app.state.inbound_routing.assign(
            provider.id, adapter, binding.account.capacity.reference, number_id, binding.number,
            f"{origin}/vobiz/accounts/{ref}/answer",
            f"{origin}/vobiz/accounts/{ref}/hangup",
            allow_override,
        )
    except InboundRoutingConflict as exc:
        raise HTTPException(409, {
            "reason": exc.code,
            "message": "This phone number is already connected to another provider application. Confirm the change to replace it.",
            "application_id": exc.application_id,
        }) from exc
    except InboundRoutingError as exc:
        log_event("inbound_route_setup_failed", provider=provider.id,
                  account_ref=binding.account.capacity.reference, error_code=exc.code)
        raise HTTPException(502, "The phone provider could not configure inbound routing") from exc


def _release_inbound_route(customer_id: str, number_id: str, request: Request) -> None:
    binding = request.app.state.directory.numbers.get(number_id)
    if not binding or not binding.number or binding.customer.customer_id != customer_id:
        return
    provider = get_telephony_provider(binding.account.capacity.provider)
    if not provider or not provider.inbound_routing_factory:
        return
    try:
        adapter = provider.inbound_routing_factory(binding.account)
        request.app.state.inbound_routing.release(
            provider.id, adapter, binding.account.capacity.reference, number_id, binding.number,
        )
    except InboundRoutingError as exc:
        log_event("inbound_route_release_failed", provider=provider.id,
                  account_ref=binding.account.capacity.reference, error_code=exc.code)
        raise HTTPException(502, "The phone provider could not remove the inbound route") from exc


async def save_agent_with_inbound_routing(
    customer_id: str, body: AgentBody, request: Request, agent_id: str | None = None,
    *, version_action: str = "update_current",
) -> dict:
    async with request.app.state.inbound_routing_lock:
        return await _save_agent_with_inbound_routing_locked(
            customer_id, body, request, agent_id, version_action=version_action,
        )


async def _save_agent_with_inbound_routing_locked(
    customer_id: str, body: AgentBody, request: Request, agent_id: str | None = None,
    *, version_action: str = "update_current",
) -> dict:
    store = request.app.state.agents
    previous_agent = await asyncio.to_thread(store.get, customer_id, agent_id) if agent_id else None
    previous_number_id = previous_agent.get("inbound_number_id") if previous_agent and (
        previous_agent.get("connection_type") == "telephony"
        and previous_agent.get("call_direction") in {"inbound", "both"}
    ) else None
    next_number_id = body.inbound_number_id if body.connection_type == "telephony" and (
        body.call_direction in {"inbound", "both"}
    ) else None
    newly_assigned = False
    if next_number_id:
        owner = await asyncio.to_thread(store.inbound_owner, customer_id, next_number_id, agent_id)
        if owner:
            raise HTTPException(422, f"That number already routes inbound calls to {owner['name']}")
        newly_assigned = await asyncio.to_thread(
            _assign_inbound_route, customer_id, next_number_id,
            body.allow_inbound_routing_override, request,
        )
    try:
        saved = await asyncio.to_thread(
            store.save, customer_id, body.model_dump(), agent_id, version_action=version_action,
        )
    except Exception:
        if newly_assigned:
            binding, provider, adapter = _inbound_route_context(customer_id, next_number_id, request)
            try:
                await asyncio.to_thread(
                    request.app.state.inbound_routing.rollback, adapter,
                    binding.account.capacity.reference, next_number_id, binding.number,
                )
            except InboundRoutingError as rollback_error:
                log_event("inbound_route_rollback_failed", provider=provider.id,
                          account_ref=binding.account.capacity.reference,
                          error_code=rollback_error.code)
        raise
    if previous_number_id and previous_number_id != next_number_id:
        try:
            _release_inbound_route(customer_id, previous_number_id, request)
        except HTTPException:
            # Keep the previous inbound assignment in the profile when the
            # provider did not confirm cleanup. Otherwise a retry sees an
            # already-outbound profile and loses the number it must detach.
            if previous_agent is not None:
                try:
                    await asyncio.to_thread(store.save, customer_id, previous_agent, agent_id, version_action="none")
                except Exception as rollback_error:
                    log_event("agent_inbound_release_profile_rollback_failed",
                              customer_id=customer_id, agent_id=agent_id,
                              error_type=type(rollback_error).__name__)
            raise
    return saved


async def agent_post_call_config(state, customer_id: str, profile: dict | None) -> PostCallConfig | None:
    if profile is None:
        return None
    capabilities = await asyncio.to_thread(state.platform_agent_capabilities.get)
    mcp_server_ids = profile.get("post_call_mcp_server_ids", []) if capabilities["mcp_tools"] else []
    registered = await asyncio.to_thread(state.mcp_servers.resolve, customer_id,
                                         mcp_server_ids)
    configured = normalize_mcp_servers(registered + (
        profile.get("post_call_mcp_servers", []) if capabilities["mcp_tools"] else []
    ))
    knowledge_base_ids = (
        profile.get("post_call_knowledge_base_ids", [])
        if profile["post_call_enabled"] and capabilities["knowledge_base_context"] else []
    )
    post_call_model = profile.get("post_call_model") or await asyncio.to_thread(
        state.platform_models.default_model, "llm", profile.get("post_call_provider") or "sarvam",
    )
    with span("voice.knowledge.postcall_snapshot", {
        "voice.knowledge.base_count": len(knowledge_base_ids),
    }):
        knowledge_context = await asyncio.to_thread(
            state.knowledge_bases.post_call_context, customer_id, knowledge_base_ids,
        )
    return PostCallConfig(
        customer_id, 1, profile["post_call_enabled"], render_prompt(
            profile["post_call_prompt"], profile.get("prompt_variables"),
        ),
        profile["output_schema"], profile["criteria"], profile["updated_at"],
        profile.get("post_call_webhook_url"), profile.get("post_call_webhook_token_env"), configured,
        post_call_knowledge_base_ids=knowledge_base_ids, knowledge_context=knowledge_context,
        model=post_call_model or None, provider=profile.get("post_call_provider") or None,
    )


@app.post("/customers/{customer_id}/agents")
async def create_agent(customer_id: str, body: AgentBody, request: Request) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "agents")
    try:
        body = await validate_agent_stages(body, request)
        await validate_agent_connection(customer_id, body, request)
        await validate_agent_knowledge(customer_id, body, request)
        await validate_agent_mcp(customer_id, body, request)
        return await save_agent_with_inbound_routing(customer_id, body, request)
    except (ValueError, SchemaError, sqlite3.IntegrityError) as exc:
        raise HTTPException(422, str(exc)) from exc


@app.put("/customers/{customer_id}/agents/{agent_id}")
async def update_agent(customer_id: str, agent_id: UUID, body: AgentBody, request: Request) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "agents")
    try:
        body = await validate_agent_stages(body, request)
        await validate_agent_connection(customer_id, body, request)
        await validate_agent_knowledge(customer_id, body, request)
        await validate_agent_mcp(customer_id, body, request)
        return await save_agent_with_inbound_routing(customer_id, body, request, str(agent_id))
    except LookupError as exc:
        raise HTTPException(404, "Agent not found") from exc
    except (ValueError, SchemaError, sqlite3.IntegrityError) as exc:
        raise HTTPException(422, str(exc)) from exc


@app.delete("/customers/{customer_id}/agents/{agent_id}")
async def delete_agent(customer_id: str, agent_id: UUID, request: Request) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "agents")
    async with request.app.state.inbound_routing_lock:
        agent = await asyncio.to_thread(request.app.state.agents.get, customer_id, str(agent_id))
        if agent is None:
            raise HTTPException(404, "Agent not found")
        inbound_number_id = agent.get("inbound_number_id") if agent.get("connection_type") == "telephony" and (
            agent.get("call_direction") in {"inbound", "both"}
        ) else None
        if inbound_number_id:
            await asyncio.to_thread(_release_inbound_route, customer_id, inbound_number_id, request)
        deleted = await asyncio.to_thread(request.app.state.agents.delete, customer_id, str(agent_id))
    if not deleted:
        raise HTTPException(404, "Agent not found")
    return {"deleted": True}


@app.put("/customers/{customer_id}/postcall-config")
async def configure_postcall(customer_id: str, body: PostCallBody, request: Request) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "agents")
    try:
        config = await asyncio.to_thread(
            request.app.state.postcall.configure_customer, customer_id, body.prompt,
            body.output_schema, body.criteria, body.enabled, body.post_call_webhook_url,
            body.post_call_webhook_token_env, body.post_call_mcp_servers,
        )
    except (ValueError, SchemaError) as exc:
        raise HTTPException(422, str(exc)) from exc
    return asdict(config)


@app.get("/customers/{customer_id}/postcall-config")
async def get_postcall_config(customer_id: str, request: Request) -> dict:
    require_customer(customer_id, request)
    require_feature(request, "agents")
    config = await asyncio.to_thread(request.app.state.postcall.get_config, customer_id)
    return asdict(config) if config else {"customer_id": customer_id, "enabled": False}


@app.get("/customers/{customer_id}/calls/{session_id}")
async def customer_call(customer_id: str, session_id: UUID, request: Request) -> dict:
    require_customer(customer_id, request)
    require_any_feature(request, "overview", "call_history", "usage", "inbound", "outbound")
    return await cached_read(
        request, "customer-call-detail", customer_id, {"session_id": str(session_id)},
        CUSTOMER_CALL_DETAIL_CACHE_TTL_SECONDS,
        lambda: call_detail(session_id, request, customer_id),
    )


@app.get("/customers/{customer_id}/calls")
async def customer_calls(customer_id: str, request: Request,
                         limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
                         offset: int = Query(0, ge=0, le=MAX_PAGE_OFFSET), direction: str | None = Query(default=None),
                         include_details: bool = Query(default=False), date_from: date | None = Query(default=None),
                         date_to: date | None = Query(default=None)) -> dict:
    require_customer(customer_id, request)
    require_any_feature(request, "overview", "call_history", "usage", "inbound", "outbound")
    if direction not in {None, "inbound", "outbound", "direct"}:
        raise HTTPException(422, "Direction must be inbound, outbound, or direct")
    if (date_from is None) != (date_to is None):
        raise HTTPException(422, "Both date_from and date_to are required together")
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, "date_from must be on or before date_to")
    if date_from and date_to and (date_to - date_from).days > 365:
        raise HTTPException(422, "Date range cannot exceed 366 days")

    async def load_calls() -> dict:
        records, total = await asyncio.to_thread(
            request.app.state.store.list_customer_calls_page, customer_id, limit, offset, direction,
            date_from.isoformat() if date_from else None, date_to.isoformat() if date_to else None,
        )
        if include_details:
            detail_slots = asyncio.Semaphore(8)

            async def load_detail(record: CallRecord) -> dict:
                async with detail_slots:
                    return await call_detail(UUID(record.session_id), request, customer_id)

            items = await asyncio.gather(*(load_detail(record) for record in records))
        else:
            items = [call_list_item(record) for record in records]
        pricing = await asyncio.to_thread(request.app.state.platform_pricing.get)
        rate_by_provider_metric = {
            (rate["provider_id"], rate["metric"]): rate
            for rate in pricing["rates"] if rate["category"] == "telephony"
        }
        for record, item in zip(records, items):
            binding = request.app.state.directory.numbers.get(record.number_id) if record.number_id else None
            platform_managed = bool(
                record.channel == "telephony" and binding and binding.account.owner_customer_id is None
            )
            direction_name = "outbound" if record.outbound_job_id else "inbound"
            pulse_rate = rate_by_provider_metric.get((record.provider.split("@", 1)[0], f"{direction_name}_minute"))
            duration = record.duration_seconds if record.duration_seconds is not None else record.bill_duration_seconds
            item["carrier_chargeable"] = platform_managed
            item["platform_billable_seconds"] = pulse_billable_seconds(
                duration,
                pulse_rate.get("first_pulse_seconds") if pulse_rate else None,
                pulse_rate.get("incremental_pulse_seconds") if pulse_rate else None,
            ) if platform_managed else None
        return paged_collection("calls", items, total, limit, offset)

    return await cached_read(
        request, "customer-calls", customer_id,
        {"limit": limit, "offset": offset, "direction": direction, "include_details": include_details,
         "date_from": date_from.isoformat() if date_from else None,
         "date_to": date_to.isoformat() if date_to else None},
        CUSTOMER_CALLS_CACHE_TTL_SECONDS, load_calls,
    )


@app.get("/customers/{customer_id}/calls/{session_id}/recording")
async def customer_recording(customer_id: str, session_id: UUID, request: Request) -> Response:
    require_customer(customer_id, request)
    require_any_feature(request, "overview", "call_history", "usage", "inbound", "outbound")
    return await retrieve_recording(session_id, request, customer_id)


@app.get("/customers/{customer_id}/calls/{session_id}/transcript")
async def customer_transcript(customer_id: str, session_id: UUID, request: Request,
                              limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
                              offset: int = Query(0, ge=0, le=MAX_PAGE_OFFSET)) -> dict:
    require_customer(customer_id, request)
    require_any_feature(request, "call_history", "agents")
    store: PostCallStore = request.app.state.postcall
    session = await asyncio.to_thread(store.get_session, customer_id, str(session_id))
    if session is None:
        raise HTTPException(404)
    entries = await asyncio.to_thread(store.get_transcript, customer_id, str(session_id), limit, offset)
    total = await asyncio.to_thread(store.count_transcript, customer_id, str(session_id))
    return paged_collection("entries", [asdict(entry) for entry in entries], total, limit, offset,
                            finished_at=session.finished_at, capture_error=session.capture_error)


@app.get("/customers/{customer_id}/calls/{session_id}/postcall")
async def customer_postcall(customer_id: str, session_id: UUID, request: Request) -> dict:
    require_customer(customer_id, request)
    require_any_feature(request, "call_history", "agents")
    store: PostCallStore = request.app.state.postcall
    session = await asyncio.to_thread(store.get_session, customer_id, str(session_id))
    if session is None:
        raise HTTPException(404)
    job = await asyncio.to_thread(store.get_job, customer_id, str(session_id))
    if job is None:
        if not session.config.post_call_webhook_url:
            webhook_status = "not_configured"
        elif not session.config.enabled:
            webhook_status = "not_sent_analysis_disabled"
        elif session.capture_error:
            webhook_status = "not_sent_capture_error"
        else:
            webhook_status = "waiting_for_evaluation"
        return {
            "status": "disabled" if not session.config.enabled else "unavailable" if session.capture_error else "waiting",
            "webhook": {"status": webhook_status, "attempts": 0, "error_code": None, "delivered_at": None},
        }
    webhook = await asyncio.to_thread(store.get_webhook_status, customer_id, str(session_id))
    return {
        "job_id": job.job_id, "status": job.status, "result": job.result,
        "error_code": job.error_code, "config_version": job.config.version,
        "webhook": webhook,
    }


async def media_record(socket: WebSocket, session_id: UUID, ticket: str, channel: str) -> CallRecord | None:
    state = socket.app.state
    sid = str(session_id)
    if not hmac.compare_digest(ticket.encode(), state.settings.ticket(sid).encode()):
        await socket.close(code=1008)
        return None
    record = await asyncio.to_thread(state.store.get, sid)
    max_ticket_age = 45 if record is not None and record.channel in {"web", "mobile"} else 120
    if (record is None or record.state != "answered"
            or not ticket_valid(record.answered_observed_at, max_ticket_age)
            or (record.channel == "telephony") != (channel == "telephony")):
        await socket.close(code=1008)
        return None
    return record


@app.websocket(MEDIA_PATH + "/{provider_id}/{session_id}/{ticket}")
@app.websocket(LEGACY_MEDIA_PATH + "/{session_id}/{ticket}")
async def call_media(
    socket: WebSocket, session_id: UUID, ticket: str, provider_id: str = VOBIZ_PROVIDER,
) -> None:
    await refresh_directory(socket.app.state)
    record = await media_record(socket, session_id, ticket, "telephony")
    if record is None:
        return
    state = socket.app.state
    binding = state.directory.numbers.get(record.number_id)
    provider = get_telephony_provider(provider_id)
    if (binding is None or binding.customer.customer_id != record.customer_id
            or binding.account.scope != record.provider or binding.account.capacity.provider != provider_id
            or provider is None or provider.inbound_factory is None):
        await socket.close(code=1008)
        return
    adapter = inbound_adapter(binding.account)
    transcript_session = await asyncio.to_thread(
        state.postcall.get_session, record.customer_id, str(session_id),
    )
    profile = transcript_session.agent_snapshot if transcript_session else None

    async def attach() -> tuple[str, MediaAdapter]:
        def report(event: str, **fields: object) -> None:
            log_event(event, session_id=record.session_id, **fields)

        with span("voice.telephony.media.negotiate", {"voice.provider": provider_id}):
            connection = await adapter.connect_media(socket, on_event=report)
        if not await asyncio.to_thread(
            state.store.attach_stream, record.session_id, record.provider, connection.call_id, connection.stream_id,
        ):
            raise ProtocolError("carrier_stream_attachment_rejected")
        log_event(
            "carrier_media_connected", session_id=record.session_id,
            codec=connection.encoding or "unknown", sample_rate=connection.sample_rate or 0,
            provider=provider_id,
        )
        return connection.stream_id, connection.media

    async def end_call() -> None:
        await call_control_adapter(binding.account).hangup(record.provider_call_id)

    await run_media(socket, record, binding.route(state.settings.runtime_provider), attach,
                    agent_profile=profile, end_call=end_call)


@app.websocket("/media/direct/{session_id}/{ticket}")
async def direct_media(socket: WebSocket, session_id: UUID, ticket: str) -> None:
    await refresh_directory(socket.app.state)
    record = await media_record(socket, session_id, ticket, "direct")
    if record is None:
        return
    state = socket.app.state
    if record.websocket_profile_id:
        websocket_profile = await asyncio.to_thread(
            state.provider_profiles.get, record.customer_id, record.websocket_profile_id,
        )
        rejection = websocket_security_rejection(websocket_profile, socket) if websocket_profile else "profile_unavailable"
        if rejection:
            log_event("websocket_security_rejected", profile_id=record.websocket_profile_id, reason=rejection)
            count("voice.websocket.security.rejections", attributes={"voice.reason": rejection})
            await socket.close(code=1008, reason="WebSocket security policy denied this connection")
            return
    if record.customer_id not in state.directory.customers:
        await socket.close(code=1008)
        return
    transcript_session = await asyncio.to_thread(state.postcall.get_session, record.customer_id, str(session_id))
    profile = transcript_session.agent_snapshot if transcript_session else None
    route = state.directory.direct_route(record.customer_id, record.channel, state.settings.runtime_provider)

    async def attach() -> tuple[str, MediaAdapter]:
        stream_id = str(uuid4())
        if not await asyncio.to_thread(state.store.attach_stream, record.session_id, record.provider,
                                       record.provider_call_id, stream_id):
            raise ProtocolError("direct_stream_attachment_rejected")
        log_event("direct_media_connected", session_id=record.session_id, channel=record.channel)
        return stream_id, DirectMedia(socket)

    await run_media(socket, record, route, attach, agent_profile=profile)


def _agent_live_instructions(profile: dict | None) -> str | None:
    if not profile or not profile.get("live_prompt"):
        return None
    prompt = render_prompt(profile["live_prompt"], profile.get("prompt_variables"))
    languages = profile.get("languages") or [profile.get("language")]
    languages = [language for language in languages if language]
    if not languages:
        return prompt
    language_instruction = (
        f"Respond in {languages[0]} unless the caller requests another language."
        if len(languages) == 1 else
        f"Support these languages: {', '.join(languages)}. Match the caller's language when possible."
    )
    return f"{language_instruction}\n\n{prompt}"


def materialize_live_prompt(profile: dict) -> dict:
    """Keep only live prompt substitutions in the session snapshot."""
    snapshot = dict(profile)
    snapshot["live_prompt"] = render_prompt(snapshot.get("live_prompt"), snapshot.get("prompt_variables"))
    snapshot.pop("prompt_variables", None)
    return snapshot


async def run_media(socket: WebSocket, record: CallRecord, route: CallRoute, attach,
                    instructions: str | None = None, agent_profile: dict | None = None,
                    end_call: Callable[[], Awaitable[None]] | None = None) -> None:
    started = time.monotonic()
    provider = route.account.provider if route.account else "direct"
    attributes = {
        "voice.session.id": record.session_id,
        "voice.channel": record.channel,
        "voice.provider": provider,
        "voice.runtime": route.runtime,
    }
    try:
        with span("voice.media.session", attributes):
            await _run_media(socket, record, route, attach, instructions, agent_profile, end_call)
    except BaseException as exc:
        outcome = "cancelled" if isinstance(exc, asyncio.CancelledError) else "failed"
        count("voice.media.sessions", attributes={"voice.channel": record.channel,
                                                    "voice.provider": provider, "voice.outcome": outcome})
        observe("voice.media.duration", max(0, (time.monotonic() - started) * 1000),
                attributes={"voice.channel": record.channel, "voice.provider": provider,
                            "voice.outcome": outcome})
        raise
    else:
        count("voice.media.sessions", attributes={"voice.channel": record.channel,
                                                    "voice.provider": provider, "voice.outcome": "ended"})
        observe("voice.media.duration", max(0, (time.monotonic() - started) * 1000),
                attributes={"voice.channel": record.channel, "voice.provider": provider,
                            "voice.outcome": "ended"})


async def _run_media(socket: WebSocket, record: CallRecord, route: CallRoute, attach,
                     instructions: str | None = None, agent_profile: dict | None = None,
                     end_call: Callable[[], Awaitable[None]] | None = None) -> None:
    media_session_started = time.monotonic()
    state = socket.app.state
    settings: Settings = state.settings
    store: CallStore = state.store
    postcall: PostCallStore = state.postcall
    sid = record.session_id
    recording = await asyncio.to_thread(store.get_recording, sid)
    platform_pricing_snapshot = await asyncio.to_thread(state.platform_pricing.get)
    platform_rates = {
        (entry["category"], entry["provider_id"], entry.get("model_id"), entry["metric"]): entry
        for entry in platform_pricing_snapshot["rates"]
    }
    capacity: CallCapacity = state.capacity
    if not await capacity_call(capacity, "activate", sid, route):
        log_event("media_reservation_unavailable", session_id=sid)
        await socket.close(code=1013)
        return
    log_event("media_session_started", session_id=sid, channel=record.channel,
              provider=route.account.provider if route.account else "direct")

    accepted = False
    stream_id = None
    reason = "bridge_failed"
    recorder: PlatformRecording | None = None
    transcript: TranscriptCapture | None = None
    meter_rows: list[dict] = []
    meter_event_index = 0
    customer_time_rates: dict[tuple[str, str, str, str], dict] = {}
    media_active_started_at: float | None = None
    normal_close = "carrier_media_closed" if record.channel == "telephony" else "client_media_closed"
    try:
        await socket.accept()
        accepted = True
        stream_id, media = await attach()
        media_active_started_at = time.monotonic()
        if isinstance(media, DirectMedia):
            # Browser/mobile can provide an optional W3C trace context in the
            # first control frame. It is used as a span link only.
            await media.prepare_trace_context()
        await asyncio.to_thread(postcall.start_session, record.customer_id, sid)

        def report(event: str, **fields: object) -> None:
            nonlocal meter_event_index
            log_event(event, session_id=sid, **fields)
            if event in {"runtime_usage", "runtime_usage_unavailable"}:
                category = fields.get("category")
                provider_id = fields.get("provider")
                model_id = fields.get("model")
                metric = fields.get("metric")
                quantity = fields.get("quantity")
                if event == "runtime_usage_unavailable" and isinstance(metric, str):
                    metric = metric + "_unavailable"
                    quantity = 0
                base_metric = metric.removesuffix("_unavailable") if isinstance(metric, str) else metric
                if (category in {"stt", "tts", "llm"} and isinstance(provider_id, str)
                        and isinstance(model_id, str) and isinstance(metric, str)
                        and isinstance(quantity, (int, float)) and not isinstance(quantity, bool)
                        and quantity >= 0 and (quantity > 0 or event == "runtime_usage_unavailable")):
                    price = platform_rates.get((category, provider_id, model_id, base_metric), {})
                    customer_unit = price.get("customer_unit")
                    if is_call_time_unit(customer_unit):
                        customer_time_rates[(category, provider_id, model_id, base_metric)] = price
                    meter_event_index += 1
                    meter_rows.append({
                        "event_id": f"runtime:{sid}:{meter_event_index}",
                        "category": category, "provider_id": provider_id, "model_id": model_id,
                        "metric": metric, "quantity": quantity,
                        "customer_quantity": 0 if is_call_time_unit(customer_unit) else None,
                        "provider_rate": price.get("provider_cost"),
                        "customer_unit": customer_unit,
                        "customer_rate": price.get("customer_price"),
                        "currency": platform_pricing_snapshot["currency"],
                    })
            stage = (
                "stt" if "transcription" in event or event == "input_audio_buffer.speech_stopped"
                else "tts" if "output_audio" in event
                else "session"
            )
            explicit_stage = fields.get("stage")
            if isinstance(explicit_stage, str):
                stage = explicit_stage.split(".", 1)[0]
            count("voice.runtime.stage.events", attributes={
                "voice.stage": stage, "voice.runtime": route.runtime,
                "voice.provider": fields.get("provider", route.account.provider if route.account else "direct"),
            })

        with span("voice.runtime.connection", {
            "voice.session.id": sid, "voice.runtime": route.runtime,
            "voice.provider": route.account.provider if route.account else "direct",
        }):
            async def serve_runtime(runtime) -> None:
                nonlocal reason, recorder, transcript
                configure_started = time.monotonic()
                try:
                    with span("voice.runtime.configure", {"voice.session.id": sid, "voice.runtime": route.runtime}):
                        async with asyncio.timeout(getattr(runtime, "configure_timeout_seconds", 4)):
                            await runtime.configure(
                                instructions or _agent_live_instructions(agent_profile) or settings.instructions,
                            )
                    observe("voice.runtime.configure.duration", max(0, (time.monotonic() - configure_started) * 1000),
                            attributes={"voice.runtime": route.runtime})
                    if isinstance(media, DirectMedia):
                        await media.send_ready()
                    log_event("agent_ready", session_id=sid)
                    state.live_events.publish(record.customer_id, "call.media_connected", sid)
                    transcript = TranscriptCapture(postcall, record.customer_id, sid)
                    if recording.mode == "platform":
                        await asyncio.to_thread(store.platform_recording_status, sid, "recording")
                        recorder = PlatformRecording(recording_path(settings.recording_directory, sid), settings.max_call_seconds)
                    try:
                        async with asyncio.timeout(settings.max_call_seconds):
                            bridge = Bridge(
                                sid, media, runtime, capture=recorder.capture if recorder else None,
                                transcript=transcript.capture,
                                trace_links=[media.trace_link] if isinstance(media, DirectMedia) and media.trace_link else None,
                                channel=record.channel,
                                provider=route.account.provider if route.account else "direct",
                            )
                            reason = await bridge.run()
                            if bridge.end_call_requested:
                                if record.channel == "telephony":
                                    if end_call is None:
                                        reason = "agent_end_call_control_unavailable"
                                        log_event("call_control_hangup_failed", session_id=sid,
                                                  error_type="CallControlUnavailable", reason=reason)
                                    else:
                                        try:
                                            await end_call()
                                        except Exception as exc:
                                            reason = "agent_end_call_failed"
                                            log_event("call_control_hangup_failed", session_id=sid,
                                                      error_type=type(exc).__name__, reason=reason)
                                        else:
                                            log_event("provider_call_ended_by_agent", session_id=sid,
                                                      provider=route.account.provider if route.account else "unknown")
                                            reason = normal_close
                                else:
                                    reason = normal_close
                            if reason == "media_closed":
                                reason = normal_close
                    except TimeoutError:
                        reason = "session_time_limit"
                finally:
                    close_runtime = getattr(runtime, "aclose", None)
                    if close_runtime is not None:
                        await close_runtime()

            if route.runtime == "chiefvoice-managed":
                profile = agent_profile or {}
                llm_provider = str(profile.get("llm_provider") or "gcp")
                stt_provider = str(profile.get("stt_provider") or "sherpa")
                tts_provider = str(profile.get("tts_provider") or "chiefvoice")
                llm_credentials = await asyncio.to_thread(
                    state.platform_credentials.get_secret_values, "llm", llm_provider,
                )
                stt_credentials = await asyncio.to_thread(
                    state.platform_credentials.get_secret_values, "stt", stt_provider,
                )
                tts_credentials = (
                    await asyncio.to_thread(
                        state.platform_credentials.get_secret_values, "tts", tts_provider,
                    ) if tts_provider in {"gcp", "sarvam"} else {}
                )
                runtime = ManagedRealtimeRuntime(
                    profile=profile,
                    llm_credentials=llm_credentials,
                    stt_credentials=stt_credentials,
                    tts_credentials=tts_credentials,
                    stt_url=settings.speech_stt_url,
                    tts_url=settings.speech_tts_url,
                    stt_model_languages=await asyncio.to_thread(
                        state.platform_models.model_languages, "stt", stt_provider,
                        str(profile.get("stt_model") or "indicconformer-ta-ctc-int8"),
                    ),
                    tts_model_languages=await asyncio.to_thread(
                        state.platform_models.model_languages, "tts", tts_provider,
                        str(profile.get("tts_model") or "chiefvoice-indic-onnx-v1"),
                    ),
                    on_event=report,
                )
                await serve_runtime(runtime)
            else:
                runtime_headers = None
                if settings.runtime_audience:
                    token = await asyncio.to_thread(
                        fetch_id_token, GoogleAuthRequest(), settings.runtime_audience,
                    )
                    runtime_headers = {"Authorization": f"Bearer {token}"}
                async with connect(
                    settings.runtime_url, open_timeout=4, close_timeout=1, max_size=512_000,
                    max_queue=8, ping_interval=15, ping_timeout=10, compression=None, proxy=None,
                    additional_headers=runtime_headers,
                ) as upstream:
                    use_sherpa = bool(agent_profile and agent_profile.get("stt_provider") == "sherpa")
                    use_chiefvoice_tts = bool(agent_profile and agent_profile.get("tts_provider") == "chiefvoice")
                    if use_sherpa or use_chiefvoice_tts:
                        selected_tts_provider = (agent_profile or {}).get("tts_provider") or "chiefvoice"
                        selected_tts_model = (agent_profile or {}).get("tts_model") or "chiefvoice-indic-onnx-v1"
                        runtime = StageAwareRuntime(
                            upstream,
                            stt_url=settings.speech_stt_url,
                            tts_url=settings.speech_tts_url,
                            stt_model=(agent_profile or {}).get("stt_model") or "indicconformer-ta-ctc-int8",
                            tts_model=(agent_profile or {}).get("tts_model") or "chiefvoice-indic-onnx-v1",
                            llm_provider=(agent_profile or {}).get("llm_provider") or "gcp",
                            llm_model=(agent_profile or {}).get("llm_model") or "",
                            tts_provider=selected_tts_provider,
                            tts_voice=(agent_profile or {}).get("tts_voice") or "female",
                            language=(agent_profile or {}).get("languages")
                            or (agent_profile or {}).get("language") or "en",
                            use_sherpa=use_sherpa,
                            use_chiefvoice_tts=use_chiefvoice_tts,
                            tts_model_languages=await asyncio.to_thread(
                                state.platform_models.model_languages, "tts", selected_tts_provider,
                                selected_tts_model,
                            ),
                            on_event=report,
                        )
                    else:
                        factory = runtime_provider(route.runtime).runtime_factory
                        if factory is None:
                            raise ProtocolError("runtime_provider_unavailable")
                        runtime = factory(upstream, on_event=report)
                    await serve_runtime(runtime)
    except (WebSocketDisconnect, MediaClosed):
        reason = normal_close
    except ProtocolError as exc:
        reason = str(exc)
    except (TimeoutError, OSError, WebSocketException):
        reason = "connection_or_setup_failed"
    except asyncio.CancelledError:
        reason = "server_shutdown"
        raise
    finally:
        try:
            if media_active_started_at is not None and customer_time_rates:
                active_call_seconds = max(0, time.monotonic() - media_active_started_at)
                for index, (key, price) in enumerate(sorted(customer_time_rates.items()), start=1):
                    category, provider_id, model_id, metric = key
                    meter_rows.append({
                        "event_id": f"customer-time:{sid}:{index}",
                        "category": category, "provider_id": provider_id, "model_id": model_id,
                        "metric": metric, "quantity": 0, "customer_quantity": active_call_seconds,
                        "provider_rate": price.get("provider_cost"),
                        "customer_unit": price.get("customer_unit"),
                        "customer_rate": price.get("customer_price"),
                        "currency": platform_pricing_snapshot["currency"],
                    })
            if meter_rows:
                try:
                    await asyncio.to_thread(
                        state.usage_meter.record_many, record.customer_id, sid, meter_rows,
                    )
                except Exception as exc:
                    log_event("runtime_usage_persist_failed", session_id=sid, error_type=type(exc).__name__)
            log_event(
                "media_session_ended", session_id=sid, reason=reason,
                duration_ms=max(0, round((time.monotonic() - media_session_started) * 1000)),
                channel=record.channel,
                provider=route.account.provider if route.account else "direct",
            )
            if stream_id:
                await asyncio.to_thread(store.close_stream, sid, stream_id, reason)
                state.live_events.publish(record.customer_id, "call.media_closed", sid)
            if record.channel != "telephony":
                await asyncio.to_thread(
                    store.observe_hangup, record.provider, record.provider_call_id, customer_id=record.customer_id,
                    number_id=None, channel=record.channel,
                    outcome="completed" if reason == normal_close else "failed",
                )
        finally:
            try:
                if accepted:
                    try:
                        async with asyncio.timeout(1):
                            await socket.close(code=1000 if reason == normal_close else 1011)
                    except (RuntimeError, WebSocketDisconnect, TimeoutError, OSError):
                        pass
            finally:
                if record.channel == "telephony" and (stream_id or record.outbound_job_id):
                    async with state.admission_lock:
                        latest = await asyncio.to_thread(store.get, sid)
                        if latest and not latest.hangup_observed_at:
                            await capacity_call(capacity, "media_closed", sid)
                        else:
                            await capacity_call(capacity, "release", sid)
                else:
                    await capacity_call(capacity, "release", sid)
                transcript_failure = await transcript.finish() if transcript else "runtime_unavailable"
                if stream_id or record.channel != "telephony":
                    await finish_postcall_session(state, record.customer_id, sid, transcript_failure)
                    if transcript_failure:
                        log_event("transcript_capture_failed", session_id=sid, reason=transcript_failure)
                if recording.mode == "platform":
                    with span("voice.recording.finalize", {"voice.session.id": sid, "voice.recording.mode": "platform"}):
                        recording_started = time.monotonic()
                        duration_ms, failure = await recorder.finish() if recorder else (None, "media_unavailable")
                        if failure:
                            log_event("recording_capture_failed", session_id=sid, failure=failure)
                        storage_key = None
                        if failure is None and state.recording_storage is not None:
                            path = recording_path(settings.recording_directory, sid)
                            try:
                                with span("voice.recording.upload", {"voice.session.id": sid, "voice.storage": "gcs"}):
                                    storage_key = await asyncio.to_thread(state.recording_storage.publish, sid, path)
                            except Exception as exc:
                                failure = "object_storage_error"
                                log_event("platform_recording_upload_failed", session_id=sid,
                                          error_type=type(exc).__name__)
                        observe("voice.recording.finalize.duration", max(0, (time.monotonic() - recording_started) * 1000),
                                attributes={"voice.recording.mode": "platform", "voice.outcome": "failed" if failure else "ready"})
                    status = "failed" if failure else "ready"
                    await asyncio.to_thread(
                        store.platform_recording_status, sid, status, duration_ms, failure, storage_key,
                    )
                    if storage_key is not None:
                        try:
                            await asyncio.to_thread(recording_path(settings.recording_directory, sid).unlink,
                                                    missing_ok=True)
                        except OSError as exc:
                            log_event("platform_recording_local_cleanup_failed", session_id=sid,
                                      error_type=type(exc).__name__)
                    log_event("platform_recording_finished", session_id=sid, status=status, failure=failure)
