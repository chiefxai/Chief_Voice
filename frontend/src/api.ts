import axios from 'axios';
import { context, propagation, trace, type Span } from '@opentelemetry/api';
import { customer } from './workspace';
import { componentForRoute, finishSpan, recordHttpRequest, safeApiRoute, startHttpSpan } from './telemetry';
import type { AxiosError, InternalAxiosRequestConfig } from 'axios';
export { customer } from './workspace';

const configuredApiBaseUrl = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '');
export const apiBaseUrl = configuredApiBaseUrl || '/api';
const websocketBaseUrl = (import.meta.env.VITE_WEBSOCKET_BASE_URL || '').replace(/\/$/, '') ||
  (import.meta.env.PROD ? '' : apiBaseUrl);
export const apiUrl = (path: string) => `${apiBaseUrl}${path.startsWith('/') ? path : `/${path}`}`;
export const apiWebSocketUrl = (path: string) => {
  if (!websocketBaseUrl) {
    throw new Error('VITE_WEBSOCKET_BASE_URL must be configured for this deployment.');
  }
  const base = websocketBaseUrl.startsWith('/') ? `${window.location.origin}${websocketBaseUrl}` : websocketBaseUrl;
  const url = new URL(`${base}${path.startsWith('/') ? path : `/${path}`}`);
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
  return url.toString();
};

export const api = axios.create({ baseURL: apiBaseUrl, timeout: 15000, withCredentials: true });

type TracedConfig = InternalAxiosRequestConfig & {
  __chiefvoiceTelemetry?: { span: Span; startedAt: number; route: string; component: ReturnType<typeof componentForRoute>; method: string };
};
api.interceptors.request.use(config => {
  const traced = config as TracedConfig;
  const route = safeApiRoute(config.url || '');
  const method = config.method || 'get';
  const component = componentForRoute(route);
  const span = startHttpSpan(component, method, route);
  const carrier: Record<string, string> = {};
  // The W3C propagator only receives generated trace context. Request bodies,
  // query strings, credentials, customer IDs and response data are excluded.
  propagation.inject(trace.setSpan(context.active(), span), carrier);
  if (carrier.traceparent) config.headers.set('traceparent', carrier.traceparent);
  if (carrier.tracestate) config.headers.set('tracestate', carrier.tracestate);
  traced.__chiefvoiceTelemetry = { span, startedAt: performance.now(), route, component, method };
  return config;
});

api.interceptors.response.use(response => {
  const traced = response.config as TracedConfig;
  const meta = traced.__chiefvoiceTelemetry;
  if (meta) {
    const durationMs = performance.now() - meta.startedAt;
    const failed = response.status >= 400;
    recordHttpRequest(meta.component, meta.method, meta.route, response.status, durationMs);
    finishSpan(meta.span, failed, response.status);
  }
  return response;
}, (error: AxiosError) => {
  const traced = (error.config || {}) as TracedConfig;
  const meta = traced.__chiefvoiceTelemetry;
  if (meta) {
    const durationMs = performance.now() - meta.startedAt;
    const status = error.response?.status || 0;
    recordHttpRequest(meta.component, meta.method, meta.route, status, durationMs);
    finishSpan(meta.span, true, error.response?.status);
  }
  return Promise.reject(error);
});

export const customerPath = `/customers/${encodeURIComponent(customer)}`;
export type WorkspaceRole = 'owner' | 'admin' | 'member' | 'viewer';
export type Workspace = { id: string; label: string; role?: WorkspaceRole; deletable?: boolean };
export type AuthSession = { user: { id: string; email: string; display_name: string; created_at: string };
  workspaces: Workspace[]; workspace_pagination?: PageInfo; expires_at?: string; is_super_admin: boolean };
export const getAuthSession = async () => (await api.get<AuthSession>('/auth/me')).data;
export const login = async (email: string, password: string) => (await api.post<AuthSession>('/auth/login', { email, password })).data;
export const register = async (display_name: string, email: string, password: string, workspace_label: string) =>
  (await api.post<AuthSession>('/auth/register', { display_name, email, password, workspace_label })).data;
export const logout = async () => (await api.post('/auth/logout')).data;
export const getWorkspacesPage = async (limit = 100, offset = 0) => {
  const data = (await api.get<{ workspaces: Workspace[]; pagination: PageInfo }>('/workspaces', {
    params: { limit, offset },
  })).data;
  return { items: data.workspaces, pagination: data.pagination } satisfies PageResult<Workspace>;
};
export const getWorkspaces = async () => (await getWorkspacesPage()).items;
export const deleteWorkspace = async (workspaceId: string) =>
  (await api.delete<{ deleted: boolean; workspace_id: string }>(`/workspaces/${encodeURIComponent(workspaceId)}`)).data;
export type WorkspaceMember = AuthSession['user'] & { role: WorkspaceRole };
export type WorkspaceMembers = { members: WorkspaceMember[]; current_user_id: string; current_role: WorkspaceRole; pagination: PageInfo };
export const getWorkspaceMembers = async (workspaceId: string, limit = 100, offset = 0) =>
  (await api.get<WorkspaceMembers>(`/workspaces/${encodeURIComponent(workspaceId)}/members`, { params: { limit, offset } })).data;
export const addWorkspaceMember = async (workspaceId: string, email: string, role: WorkspaceRole) =>
  (await api.post<{ member: WorkspaceMember }>(`/workspaces/${encodeURIComponent(workspaceId)}/members`, { email, role })).data.member;
export const updateWorkspaceMember = async (workspaceId: string, userId: string, role: WorkspaceRole) =>
  (await api.put<{ member: WorkspaceMember }>(`/workspaces/${encodeURIComponent(workspaceId)}/members/${encodeURIComponent(userId)}`, { role })).data.member;
export const removeWorkspaceMember = async (workspaceId: string, userId: string) =>
  (await api.delete(`/workspaces/${encodeURIComponent(workspaceId)}/members/${encodeURIComponent(userId)}`)).data;

export type PlatformPricingRate = { category: 'telephony' | 'stt' | 'tts' | 'llm'; provider_id: string;
  provider_label: string; model_id: string | null; metric: string; metric_label: string; provider_cost: string | null;
  first_pulse_seconds: number | null; incremental_pulse_seconds: number | null;
  customer_unit: string | null; customer_unit_options: { value: string; label: string }[];
  customer_units_per_provider_unit: number | null; customer_price: string | null; updated_at: string | null };
export type PlatformPricing = { currency: string; rates: PlatformPricingRate[] };
export const getPlatformPricing = async () => (await api.get<PlatformPricing>('/platform-admin/pricing')).data;
export const savePlatformPricing = async (pricing: PlatformPricing) =>
  (await api.put<PlatformPricing>('/platform-admin/pricing', pricing)).data;

export type CreditBalance = { currency: string; allocated: number; used: number; balance: number };
export type WorkspaceCredits = { currency: string; allocated: number; used: number; balance: number;
  balances: CreditBalance[]; entries: { entry_id: string; entry_type: string; amount: string; currency: string;
    source: string; description: string; external_reference: string | null; created_at: string }[] };
export type PlatformCreditUser = { user_id: string; display_name: string; email: string;
  workspaces: { customer_id: string; label: string }[]; currency: string;
  allocated: number; used: number; balance: number; balances: CreditBalance[] };
export type PlatformCredits = { currency: string; users: PlatformCreditUser[] };
export const getWorkspaceCredits = async () =>
  (await api.get<WorkspaceCredits>(`${customerPath}/credits`)).data;
export const getPlatformCredits = async () =>
  (await api.get<PlatformCredits>('/platform-admin/credits')).data;
export const allocatePlatformCredits = async (grant: { user_id: string; amount: string; description: string }) =>
  (await api.post('/platform-admin/credits/grants', grant)).data;

export type PlatformCallCapacityPlan = { plan_id: string; label: string; concurrent_calls: number; call_starts_per_minute: number;
  is_default: boolean; account_count: number; created_at?: string; updated_at?: string };
export type PlatformCallCapacityAccount = { account_id: string; label: string; email: string | null;
  workspaces: { workspace_id: string; label: string }[]; plan_id: string;
  plan_label: string; concurrent_calls: number; call_starts_per_minute: number; call_starts_this_minute: number;
  assignment_source: 'default' | 'manual' | 'subscription'; open_calls: number; available_calls: number };
export type PlatformCallCapacity = { default_plan_id: string; plans: PlatformCallCapacityPlan[];
  accounts: PlatformCallCapacityAccount[]; service_ceilings: { platform_calls: number; runtime_calls: number } };
export type WorkspaceSubscriptionPlan = { plan_id: string; label: string;
  assignment_source: 'default' | 'manual' | 'subscription'; concurrent_calls: number;
  call_starts_per_minute: number; open_calls: number; available_calls: number; call_starts_this_minute: number };
export const getWorkspaceSubscriptionPlan = async () =>
  (await api.get<WorkspaceSubscriptionPlan>(`${customerPath}/subscription-plan`)).data;
const callCapacityPath = '/platform-admin/call-capacity';
export const getPlatformCallCapacity = async () =>
  (await api.get<PlatformCallCapacity>(callCapacityPath)).data;
export const createPlatformCallCapacityPlan = async (plan: Pick<PlatformCallCapacityPlan, 'label' | 'concurrent_calls' | 'call_starts_per_minute'>) =>
  (await api.post<PlatformCallCapacity>(`${callCapacityPath}/plans`, plan)).data;
export const updatePlatformCallCapacityPlan = async (planId: string,
  plan: Pick<PlatformCallCapacityPlan, 'label' | 'concurrent_calls' | 'call_starts_per_minute'>) =>
  (await api.put<PlatformCallCapacity>(`${callCapacityPath}/plans/${encodeURIComponent(planId)}`, plan)).data;
export const deletePlatformCallCapacityPlan = async (planId: string) =>
  (await api.delete<PlatformCallCapacity>(`${callCapacityPath}/plans/${encodeURIComponent(planId)}`)).data;
export const setDefaultCallCapacityPlan = async (planId: string) =>
  (await api.put<PlatformCallCapacity>(`${callCapacityPath}/default`, { plan_id: planId })).data;
export const assignAccountCallCapacityPlan = async (accountId: string, planId: string) =>
  (await api.put<PlatformCallCapacity>(`${callCapacityPath}/accounts/${encodeURIComponent(accountId)}`,
    { plan_id: planId })).data;

export type PlatformAnalytics = {
  total_calls: number; workspaces: number; workspaces_with_calls: number; users: number;
  user_usage_pagination?: PageInfo;
  active_calls: number; call_seconds: number; billable_seconds: number;
  daily_calls: { date: string; calls: number }[];
  channel_mix: { label: string; calls: number }[];
  user_usage: { user_id: string; display_name: string; email: string; workspace_count: number;
    call_sessions: number; call_seconds: number; billable_seconds: number; last_activity_at: string | null }[];
};
export const getPlatformAnalytics = async (limit = 100, offset = 0, dateFrom?: string, dateTo?: string) =>
  (await api.get<PlatformAnalytics>('/platform-admin/analytics', {
    params: { limit, offset, date_from: dateFrom, date_to: dateTo },
  })).data;

export type PlatformCatalogModel = { id: string; active: boolean; default: boolean; usage_count: number;
  replacement_model_id?: string | null; migrated_count?: number };
export type PlatformModelLanguage = { code: string; label: string; enabled: boolean };
export type PlatformTTSVoice = AgentTTSVoice & { enabled: boolean };
export type PlatformCredentialField = { id: string; label: string };
export type PlatformCredentialStatus = { configured: boolean; fields: string[]; updated_at: string | null };
export type PlatformStageProvider = { id: string; label: string; models: string[]; default_model: string;
  default_provider: boolean; model_details: PlatformCatalogModel[]; credential_fields?: PlatformCredentialField[];
  model_discovery_supported?: boolean;
  runtime_adapter_available?: boolean;
  credential_status?: PlatformCredentialStatus;
  voice_catalog?: Record<string, PlatformTTSVoice[]>; language_catalog?: Record<string, PlatformModelLanguage[]> };
export type PlatformStage = 'stt' | 'tts' | 'llm';
export const savePlatformProviderCredentials = async (stage: PlatformStage, providerId: string,
  credentials: Record<string, string>) =>
  (await api.put<{ credential_status: PlatformCredentialStatus }>(
    `/platform-admin/catalog/${stage}/${encodeURIComponent(providerId)}/credentials`, { credentials },
  )).data.credential_status;
export const deletePlatformProviderCredentials = async (stage: PlatformStage, providerId: string) =>
  (await api.delete<{ credential_status: PlatformCredentialStatus }>(
    `/platform-admin/catalog/${stage}/${encodeURIComponent(providerId)}/credentials`,
  )).data.credential_status;
export const addPlatformModel = async (stage: PlatformStage, providerId: string, modelId: string) =>
  (await api.post<{ stage_providers: Record<PlatformStage, PlatformStageProvider[]> }>(
    `/platform-admin/catalog/${stage}/${encodeURIComponent(providerId)}/models`, { model_id: modelId },
  )).data;
export const discoverPlatformModels = async (stage: PlatformStage, providerId: string) =>
  (await api.post<{ stage: PlatformStage; provider_id: string; model_ids: string[] }>(
    `/platform-admin/catalog/${stage}/${encodeURIComponent(providerId)}/models/discover`,
  )).data;
export const importPlatformModels = async (stage: PlatformStage, providerId: string, modelIds: string[]) =>
  (await api.post<{ stage_providers: PlatformStageProvider[]; added_model_ids: string[]; existing_model_ids: string[] }>(
    `/platform-admin/catalog/${stage}/${encodeURIComponent(providerId)}/models/import`, { model_ids: modelIds },
  )).data;
export const savePlatformModelLanguages = async (stage: 'stt' | 'tts', providerId: string, modelId: string,
  languages: PlatformModelLanguage[]) =>
  (await api.put<{ languages: PlatformModelLanguage[] }>(
    `/platform-admin/catalog/${stage}/${encodeURIComponent(providerId)}/models/${encodeURIComponent(modelId)}/languages`,
    { languages: languages.map(({ code, enabled }) => ({ code, enabled })) },
  )).data.languages;
export const savePlatformTTSVoices = async (providerId: string, modelId: string, voices: PlatformTTSVoice[]) =>
  (await api.put<{ voices: PlatformTTSVoice[] }>(
    `/platform-admin/catalog/tts/${encodeURIComponent(providerId)}/models/${encodeURIComponent(modelId)}/voices`,
    { voices: voices.map(({ id, label, gender, languages, enabled }) => ({ id, label, gender, languages, enabled })) },
  )).data.voices;
export const setPlatformModelDefault = async (stage: PlatformStage, providerId: string, modelId: string) =>
  (await api.put<{ stage_providers: Record<PlatformStage, PlatformStageProvider[]> }>(
    `/platform-admin/catalog/${stage}/${encodeURIComponent(providerId)}/models/default`, { model_id: modelId },
  )).data;
export const setPlatformProviderDefault = async (stage: PlatformStage | 'telephony', providerId: string) =>
  (await api.put<{ stage: string; provider_id: string }>(
    `/platform-admin/catalog/${stage}/providers/default`, { provider_id: providerId },
  )).data;
export const retirePlatformModel = async (stage: PlatformStage, providerId: string, modelId: string, replacementModelId: string) =>
  (await api.post<{ catalog: Record<PlatformStage, PlatformStageProvider[]>; migrated_agents: number;
    migrated_queued_evaluations: number }>(
    `/platform-admin/catalog/${stage}/${encodeURIComponent(providerId)}/models/retire`,
    { model_id: modelId, replacement_model_id: replacementModelId },
  )).data;
export type PlatformAgentCapabilities = { mcp_tools: boolean; knowledge_base_context: boolean };
export type PlatformCatalogAgent = PlatformStageProvider & { kind: string; capabilities?: PlatformAgentCapabilities };
export type PlatformTelephonyProvider = { id: string; label: string; default_provider: boolean; transports: string[]; inbound: boolean;
  outbound: boolean; account_details: boolean; provider_recording: boolean };
export type PlatformCatalog = { agents: PlatformCatalogAgent[];
  llm: PlatformStageProvider[]; stt: PlatformStageProvider[]; tts: PlatformStageProvider[];
  telephony: PlatformTelephonyProvider[] };
export const getPlatformCatalog = async () =>
  (await api.get<PlatformCatalog>('/platform-admin/catalog')).data;
export type PlatformPlaygroundRequest = { stage: PlatformStage; provider_id: string; model_id: string;
  text?: string; system_instruction?: string; language_code?: string; voice_id?: string; audio_base64?: string; region?: string };
export type PlatformPlaygroundResult = { stage: PlatformStage; provider_id: string; model_id: string;
  text: string; audio_base64: string | null; audio_content_type: string | null; duration_ms: number;
  usage: Record<string, number>;
  estimate: { currency: string; provider_cost: number | null; customer_price: number | null;
    provider_priced: boolean; customer_priced: boolean } };
export const runPlatformPlayground = async (body: PlatformPlaygroundRequest) =>
  (await api.post<PlatformPlaygroundResult>('/platform-admin/playground/run', body, { timeout: 90000 })).data;
export const saveLangChainCapabilities = async (capabilities: PlatformAgentCapabilities) =>
  (await api.put<{ capabilities: PlatformAgentCapabilities }>(
    '/platform-admin/catalog/agents/langchain/capabilities', capabilities,
  )).data.capabilities;

export type FeatureFlag = { id: string; label: string; description: string; enabled: boolean; updated_at: string | null };
export type FeatureFlags = { flags: FeatureFlag[] };
export const getFeatureFlags = async () => (await api.get<FeatureFlags>('/feature-flags')).data;
export const saveFeatureFlags = async (flags: FeatureFlag[]) =>
  (await api.put<FeatureFlags>('/platform-admin/feature-flags', { flags: flags.map(({ id, enabled }) => ({ id, enabled })) })).data;

export type RecordingMode = 'off' | 'provider' | 'platform';
export type WorkspaceApiKey = { id: string; name: string; prefix: string; created_at: string;
  last_used_at: string | null };
export type WorkspaceTestMode = 'web' | 'phone';
export type WorkspaceSettings = { platform_recording_enabled: boolean; recording_notice_enabled: boolean;
  default_test_mode: WorkspaceTestMode; show_external_telephony_cost: boolean; api_keys: WorkspaceApiKey[] };
export const getWorkspaceSettings = async (workspaceId = customer) =>
  (await api.get<WorkspaceSettings>(`/customers/${encodeURIComponent(workspaceId)}/settings`)).data;
export const setPlatformRecordingDefault = async (enabled: boolean, workspaceId = customer) =>
  (await api.put<{ platform_recording_enabled: boolean; mode: RecordingMode }>(
    `/customers/${encodeURIComponent(workspaceId)}/settings/recording`, { platform_recording_enabled: enabled },
  )).data;
export const setRecordingNoticeEnabled = async (enabled: boolean, workspaceId = customer) =>
  (await api.put<{ recording_notice_enabled: boolean }>(
    `/customers/${encodeURIComponent(workspaceId)}/settings/recording-notice`, { recording_notice_enabled: enabled },
  )).data;
export const setWorkspaceDefaultTestMode = async (defaultTestMode: WorkspaceTestMode, workspaceId = customer) =>
  (await api.put<{ default_test_mode: WorkspaceTestMode }>(
    `/customers/${encodeURIComponent(workspaceId)}/settings/test-mode`, { default_test_mode: defaultTestMode },
  )).data;
export const setExternalTelephonyCostVisible = async (enabled: boolean, workspaceId = customer) =>
  (await api.put<{ show_external_telephony_cost: boolean }>(
    `/customers/${encodeURIComponent(workspaceId)}/settings/external-telephony-cost`,
    { show_external_telephony_cost: enabled },
  )).data;
export const generateWorkspaceApiKey = async (name: string, workspaceId = customer) =>
  (await api.post<{ api_key: WorkspaceApiKey; key: string }>(
    `/customers/${encodeURIComponent(workspaceId)}/api-keys`, { name },
  )).data;
export const revokeWorkspaceApiKey = async (keyId: string, workspaceId = customer) =>
  (await api.delete(`/customers/${encodeURIComponent(workspaceId)}/api-keys/${encodeURIComponent(keyId)}`)).data;
export type AiUsage = {
  stt: { audio_seconds: number; provider_cost: number | null; customer_price: number | null; provider_priced?: boolean; customer_priced?: boolean };
  tts: { characters: number; provider_cost: number | null; customer_price: number | null; provider_priced?: boolean; customer_priced?: boolean };
  llm: { input_tokens: number | null; output_tokens: number | null; provider_cost: number | null; customer_price: number | null; provider_priced?: boolean; customer_priced?: boolean };
  provider_cost: number | null; customer_price: number | null; currency: string;
  provider_cost_complete: boolean; customer_price_complete: boolean; usage_missing?: boolean;
  breakdown: { category: 'stt' | 'tts' | 'llm'; provider_id: string; model_id: string; metric: string;
    quantity: number; customer_quantity?: number | null; currency?: string; provider_cost: number | null; customer_unit?: string | null;
    customer_price: number | null }[];
};
export type Call = {
  session_id: string; channel: string; provider: string | null; number_id: string | null;
  direction: 'inbound' | 'outbound' | 'direct';
  state: string; outcome: string | null; answered_observed_at: string | null;
  duration_seconds: number | null; bill_duration_seconds: number | null;
  carrier_chargeable?: boolean; platform_billable_seconds?: number | null;
  observed_media_span_ms: number | null; postcall_status: string | null;
  ai_usage?: AiUsage; ai_stage_cost?: number | null; ai_customer_price?: number | null;
  provider_cost?: number | null; provider_cost_currency?: string | null; provider_cost_status?: string;
  media_close_reason: string | null; recording: {
    mode: string; status: string; duration_ms: number | null; download_path: string | null;
    failure_reason: string | null;
  };
};
export type PageInfo = { limit: number; offset: number; total: number; has_more: boolean; next_offset: number | null };
export type PageResult<T> = { items: T[]; pagination: PageInfo };
export type Route = { channel: string; number_id: string | null; number?: string | null; available: number;
  direction?: CallDirection | null; customer: { used: number; limit: number | string } };
export type Capacity = { customer_id: string; routes: Route[]; live_runtime?: {
  enabled: boolean; provider: string; max_calls: number; endpoint_configured: boolean;
}; pagination?: PageInfo };
export type ProviderAccount = {
  id: string; provider: string; provider_label: string; limit: number | string;
  provider_recording: boolean; outbound: boolean;
};
export type TelephonyNumber = {
  id: string; account_id: string; provider: string; provider_label: string; number: string | null;
  concurrency: number | string; route_concurrency: number | string;
  direction?: CallDirection;
};
export type TelephonyConfig = {
  supported_providers: { id: string; label: string; transports: string[]; provider_recording: boolean; outbound: boolean }[];
  accounts: ProviderAccount[]; numbers: TelephonyNumber[]; customer_limit: number | string;
  pagination?: PageInfo; accounts_pagination?: PageInfo;
};
export type ProviderKind = 'telephony' | 'web';
export type AccountSource = 'platform' | 'customer';
export type CallDirection = 'inbound' | 'outbound' | 'both';
export type ProviderSetup = { numbers: { number: string; direction: CallDirection; channels: number | 'unlimited' }[] };
export type ProviderOption = { id: string; label: string; kind: ProviderKind; available: boolean; default?: boolean };
export type WebSocketSecurity = { allowed_domains: string[]; allowed_ips: string[] };
export type ProviderProfile = { id: string; label: string; kind: ProviderKind; provider: string; account_id: string | null;
  account_source: AccountSource | null; setup?: ProviderSetup | null; security?: WebSocketSecurity | null };
export type ProviderProfiles = { catalog: ProviderOption[]; profiles: ProviderProfile[];
  accounts: { id: string; provider: string; source: AccountSource; limit: number | string;
    numbers: { number: string; direction: CallDirection; channels: number | string; route_limit: number | string }[] }[];
  pagination?: PageInfo; accounts_pagination?: PageInfo };
export type ProviderNumberDetail = { id: string; number: string; status: string; currency: string | null;
  setup_cost: number | null; monthly_cost: number | null; capabilities: string[];
  purchased_at: string | null; next_billing_at: string | null; application_id?: string | null;
  application_name?: string | null };
export type InboundRoutingPreview = { number_id: string; has_existing_application: boolean; application_id: string | null };
export type ProviderConcurrencySnapshot = { active_calls: number | null; max_calls: number | null;
  utilization_pct: number | null; calls_per_second: number | null; base_calls_per_second: number | null;
  purchased_calls_per_second: number | null; base_max_calls: number | null; purchased_max_calls: number | null };
export type ProviderBalanceSnapshot = { currency: string; balance: number | null; available_balance: number | null;
  reserved_amount: number | null; promotional_balance: number | null; promotional_reserved_amount: number | null;
  credit_limit: number | null; credit_limit_type: string | null; low_balance_threshold: number | null;
  is_postpaid: boolean | null; status: string | null };
export type ProviderAccountSnapshot = { account_type: string | null; country: string | null; status: string | null;
  is_active: boolean | null; is_verified: boolean | null; is_trial: boolean | null; currency: string | null;
  concurrency: ProviderConcurrencySnapshot | null; balance: ProviderBalanceSnapshot | null; issues: string[] };
export type ProviderNumbersSnapshot = { profile_id: string; provider: string; account_id: string; fetched_at: string; pagination?: PageInfo;
  numbers: ProviderNumberDetail[]; account_snapshot: ProviderAccountSnapshot | null;
  account_snapshot_visibility?: 'workspace' | 'platform-managed' };
export type ProviderUsageRecord = { id: string; direction: string; from_number: string | null; to_number: string | null;
  started_at: string | null; duration_seconds: number | null; billable_seconds: number | null;
  cost: number | null; currency: string | null; session_id?: string | null;
  estimated_telephony_cost?: number | null; estimated_telephony_currency?: string;
  ai_stage_cost?: number | null; ai_customer_price?: number | null; ai_usage?: AiUsage | null };
export type ProviderUsageSnapshot = { profile_id: string; provider: string; account_id: string; pagination?: PageInfo;
  start_date: string; end_date: string; fetched_at: string;
  summary: { calls: number; duration_seconds: number; billable_seconds: number; costs: Record<string, number>;
    estimated_telephony_cost: number | null; estimated_telephony_currency: string;
    ai_stage_cost: number | null; ai_customer_price: number | null;
    ai_cost_per_minute: number | null; ai_customer_price_per_minute: number | null; ai_currency: string;
    ai_calls_metered?: number; ai_usage_missing?: boolean };
  records: ProviderUsageRecord[] };
export type Transcript = { entries: { speaker: string; text: string; sequence: number; text_basis: string }[]; pagination?: PageInfo;
  capture_error: string | null; finished_at: string | null };
export type PostConfig = { enabled: boolean; prompt: string; criteria: string[];
  output_schema: Record<string, unknown>; version?: number;
  post_call_webhook_url?: string | null; post_call_webhook_token_env?: string | null; post_call_mcp_servers?: MCPServerProfile[] };
export type MCPServerProfile = { name: string; transport: 'http' | 'sse'; url: string; token_env?: string | null };
export type MCPServer = MCPServerProfile & { id: string; created_at: string; updated_at: string };
export type AgentProfile = { id: string; name: string; core_engine: string; stt_provider: string; tts_provider: string;
  llm_provider: string; stt_model: string; tts_model: string; tts_voice: string; llm_model: string;
  language: string; languages: string[]; live_prompt: string;
  connection_type: 'telephony' | 'websocket'; call_direction: CallDirection;
  inbound_number_id: string | null; outbound_number_id: string | null; websocket_connection_id: string | null;
  post_call_enabled: boolean; post_call_prompt: string; post_call_provider: string; post_call_model?: string | null;
  criteria: string[]; output_schema: Record<string, unknown>;
  knowledge_base_ids: string[]; post_call_knowledge_base_ids: string[];
  post_call_webhook_url?: string | null; post_call_webhook_token_env?: string | null; post_call_mcp_servers?: MCPServerProfile[];
  post_call_mcp_server_ids: string[];
  created_at?: string; updated_at?: string; active_version_number?: number | null };
export type AgentVersion = { version: number; created_at: string; updated_at: string; is_current: boolean;
  snapshot: Partial<AgentProfile> };
export type AgentVersions = { agent_id: string; current_version: number; versions: AgentVersion[] };
export type KnowledgeBase = { id: string; name: string; description: string; source_count: number; created_at: string; updated_at: string };
export type KnowledgeSource = { id: string; kind: 'file' | 'url'; label: string; url: string | null;
  content_type: string | null; size_bytes: number; created_at: string };
export type KnowledgeBaseDetail = KnowledgeBase & { sources: KnowledgeSource[]; pagination?: PageInfo };
export type TelephonyUsageRate = { number_id: string; inbound_per_minute: string | null; outbound_per_minute: string | null; updated_at: string };
export type UsagePricing = { currency: string; rates: TelephonyUsageRate[]; pagination?: PageInfo };
export type AgentProvider = { id: string; label: string; models?: string[]; default_model?: string;
  default_provider?: boolean; runtime_adapter_available?: boolean; };
export type AgentTTSVoice = { id: string; label: string; name?: string; gender?: 'male' | 'female' | 'neutral' | 'unspecified';
  languages: string[]; recommended_languages?: string[]; persona_language?: string; purpose?: string; style?: string };
export type AgentTTSLanguage = { code: string; label: string };
export type AgentStageProviders = { stt: AgentProvider[]; tts: AgentProvider[]; llm: AgentProvider[] };
export type AgentsResponse = { core_engine: AgentProvider; stage_providers: AgentStageProviders;
  post_call_models_by_provider: Record<string, string[]>;
  tts_voices_by_model: Record<string, Record<string, AgentTTSVoice[]>>;
  tts_languages_by_model: Record<string, Record<string, AgentTTSLanguage[]>>;
  stt_languages_by_model: Record<string, Record<string, AgentTTSLanguage[]>>;
  agents: AgentProfile[]; pagination?: PageInfo };
export type Outbound = { batch_id: string; status: string; jobs: {
  job_id: string; destination: string; status: string; session_id?: string | null;
  provider_call_id?: string | null; error?: string | null;
}[]; pagination?: PageInfo };
const TERMINAL_OUTBOUND_STATUSES = new Set(['ended', 'failed', 'rejected']);
export const isOutboundComplete = (batch: Outbound | undefined) => !batch || batch.status === 'rejected'
  || batch.jobs.length === 0 || batch.jobs.every(job => TERMINAL_OUTBOUND_STATUSES.has(job.status));

export const getTelephonyConfigPage = async (limit = 100, offset = 0) =>
  (await api.get<TelephonyConfig>(`${customerPath}/telephony-config`, { params: { limit, offset } })).data;
export const getTelephonyConfig = () => getTelephonyConfigPage();
export const getProviderProfilesPage = async (limit = 100, offset = 0) =>
  (await api.get<ProviderProfiles>(`${customerPath}/provider-profiles`, { params: { limit, offset } })).data;
export const getProviderProfiles = () => getProviderProfilesPage();
export const getProviderNumbers = async (profileId: string, limit = 100, offset = 0) => (await api.get<ProviderNumbersSnapshot>(
  `${customerPath}/provider-profiles/${encodeURIComponent(profileId)}/numbers`, { params: { limit, offset } })).data;
export const getInboundRoutingPreview = async (numberId: string) => (await api.get<InboundRoutingPreview>(
  `${customerPath}/phone-numbers/${encodeURIComponent(numberId)}/inbound-routing`)).data;
export const getProviderUsage = async (profileId: string, startDate: string, endDate: string, limit = 100, offset = 0) =>
  (await api.get<ProviderUsageSnapshot>(`${customerPath}/provider-profiles/${encodeURIComponent(profileId)}/usage`, {
    params: { start_date: startDate, end_date: endDate, limit, offset },
  })).data;
export const getCallsPage = async (limit = 100, offset = 0, direction?: Call['direction'], includeDetails = false,
  dateFrom?: string, dateTo?: string) => {
  const data = (await api.get<{ calls: Call[]; pagination: PageInfo }>(`${customerPath}/calls`, {
    params: { limit, offset, direction, include_details: includeDetails, date_from: dateFrom, date_to: dateTo },
  })).data;
  return { items: data.calls, pagination: data.pagination } satisfies PageResult<Call>;
};
export const getCalls = async (limit = 100, offset = 0, direction?: Call['direction'], includeDetails = false,
  dateFrom?: string, dateTo?: string) =>
  (await getCallsPage(limit, offset, direction, includeDetails, dateFrom, dateTo)).items;
export const getCall = async (sessionId: string) => (await api.get<Call>(
  `${customerPath}/calls/${encodeURIComponent(sessionId)}`)).data;
export const getCapacityPage = async (limit = 100, offset = 0) =>
  (await api.get<Capacity>(`${customerPath}/capacity`, { params: { limit, offset } })).data;
export const getCapacity = () => getCapacityPage();
export const getRecording = async () => (await api.get<{ mode: RecordingMode; source: string }>(`${customerPath}/recording-config`)).data;
export const getPostConfig = async () => (await api.get<PostConfig>(`${customerPath}/postcall-config`)).data;
export const getAgentsPage = async (limit = 100, offset = 0) =>
  (await api.get<AgentsResponse>(`${customerPath}/agents`, { params: { limit, offset } })).data;
export const getAgents = () => getAgentsPage();
export const getAgentVersions = async (agentId: string) =>
  (await api.get<AgentVersions>(`${customerPath}/agents/${encodeURIComponent(agentId)}/versions`)).data;
export const createAgentVersion = async (agentId: string, body: object) =>
  (await api.post<{ agent: AgentProfile; current_version: number }>(
    `${customerPath}/agents/${encodeURIComponent(agentId)}/versions`, body)).data;
export const updateAgentVersion = async (agentId: string, version: number, body: object) =>
  (await api.put<{ agent: AgentProfile; saved_version: number; current_version: number }>(
    `${customerPath}/agents/${encodeURIComponent(agentId)}/versions/${version}`, body)).data;
export const activateAgentVersion = async (agentId: string, version: number) =>
  (await api.post<{ agent: AgentProfile; active_version: number }>(
    `${customerPath}/agents/${encodeURIComponent(agentId)}/versions/${version}/activate`)).data;
export const getKnowledgeBasesPage = async (limit = 100, offset = 0) => {
  const data = (await api.get<{ knowledge_bases: KnowledgeBase[]; pagination: PageInfo }>(`${customerPath}/knowledge-bases`, {
    params: { limit, offset },
  })).data;
  return { items: data.knowledge_bases, pagination: data.pagination } satisfies PageResult<KnowledgeBase>;
};
export const getKnowledgeBases = async () => (await getKnowledgeBasesPage()).items;
export const getMCPServersPage = async (limit = 100, offset = 0) => {
  const data = (await api.get<{ servers: MCPServer[]; pagination: PageInfo }>(`${customerPath}/mcp-servers`, {
    params: { limit, offset },
  })).data;
  return { items: data.servers, pagination: data.pagination } satisfies PageResult<MCPServer>;
};
export const getMCPServers = async () => (await getMCPServersPage()).items;
export const getUsagePricingPage = async (limit = 500, offset = 0) =>
  (await api.get<UsagePricing>(`${customerPath}/usage-pricing`, { params: { limit, offset } })).data;
export const getUsagePricing = () => getUsagePricingPage();
export function errorMessage(error: unknown): string {
  if (axios.isAxiosError(error)) {
    const detail = error.response?.data?.detail;
    if (typeof detail === 'string') return detail;
    if (detail && typeof detail === 'object') {
      const reason = (detail as { reason?: unknown }).reason;
      const scope = (detail as { scope?: unknown }).scope;
      if (reason === 'insufficient_credits') {
        return 'Insufficient balance. Add credits in Usage before starting a call.';
      }
      if (reason === 'capacity_unavailable') {
        const scopes = Array.isArray(scope) ? scope : typeof scope === 'string' ? [scope] : [];
        if (scopes.includes('runtime')) {
          return 'No live voice call slots are available right now. End another call or try again in a moment.';
        }
        return `No call capacity is available${scopes.length ? ` (${scopes.join(', ')})` : ''}. Check the call capacity settings and try again.`;
      }
    }
    return error.response ? `Request failed (${error.response.status})` : 'Cannot reach the voice backend.';
  }
  return error instanceof Error ? error.message : 'Something went wrong.';
}
