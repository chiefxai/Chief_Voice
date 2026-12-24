import { context, propagation, Span, SpanKind, SpanStatusCode, trace } from '@opentelemetry/api';
import { W3CTraceContextPropagator } from '@opentelemetry/core';
import { OTLPMetricExporter } from '@opentelemetry/exporter-metrics-otlp-http';
import { OTLPTraceExporter } from '@opentelemetry/exporter-trace-otlp-http';
import { resourceFromAttributes } from '@opentelemetry/resources';
import { MeterProvider, PeriodicExportingMetricReader } from '@opentelemetry/sdk-metrics';
import { BatchSpanProcessor, TraceIdRatioBasedSampler } from '@opentelemetry/sdk-trace-web';
import { StackContextManager, WebTracerProvider } from '@opentelemetry/sdk-trace-web';

const env = import.meta.env;
const endpoint = (env.VITE_OTEL_EXPORTER_OTLP_ENDPOINT || '').replace(/\/$/, '');
const explicitlyEnabled = env.VITE_OTEL_ENABLED === 'true';
const exporting = explicitlyEnabled && endpoint.length > 0;
const sampleRatio = Math.min(1, Math.max(0, Number(env.VITE_OTEL_TRACE_SAMPLE_RATIO ?? '1') || 0));
const withEndpointPath = (signal: 'traces' | 'metrics') => endpoint.endsWith(`/v1/${signal}`)
  ? endpoint : `${endpoint}/v1/${signal}`;

const spanProcessors = exporting
  ? [new BatchSpanProcessor(new OTLPTraceExporter({ url: withEndpointPath('traces') }))]
  : [];
const tracerProvider = new WebTracerProvider({
  resource: resourceFromAttributes({ 'service.name': env.VITE_OTEL_SERVICE_NAME || 'chiefvoice-web' }),
  sampler: new TraceIdRatioBasedSampler(sampleRatio),
  spanProcessors,
});
tracerProvider.register({ contextManager: new StackContextManager(), propagator: new W3CTraceContextPropagator() });

const metricReader = exporting
  ? new PeriodicExportingMetricReader({ exporter: new OTLPMetricExporter({ url: withEndpointPath('metrics') }), exportIntervalMillis: 15000 })
  : undefined;
const meterProvider = new MeterProvider({
  resource: resourceFromAttributes({ 'service.name': env.VITE_OTEL_SERVICE_NAME || 'chiefvoice-web' }),
  readers: metricReader ? [metricReader] : [],
});
const tracer = tracerProvider.getTracer('chiefvoice.frontend', '0.1.0');
const meter = meterProvider.getMeter('chiefvoice.frontend', '0.1.0');
const httpRequests = meter.createCounter('chiefvoice.http.client.requests', { unit: '{request}', description: 'Frontend API request count' });
const httpDuration = meter.createHistogram('chiefvoice.http.client.duration', { unit: 'ms', description: 'Frontend API request duration' });
const uiActions = meter.createCounter('chiefvoice.ui.actions', { unit: '{action}', description: 'Safe frontend interaction count' });
const websocketConnections = meter.createCounter('chiefvoice.websocket.connections', { unit: '{connection}', description: 'Frontend websocket connection outcomes' });
const websocketDuration = meter.createHistogram('chiefvoice.websocket.connection.duration', { unit: 'ms', description: 'Frontend websocket connection lifetime' });

export const telemetryConfig = {
  serviceName: env.VITE_OTEL_SERVICE_NAME || 'chiefvoice-web',
  enabled: exporting,
};

export type SafeComponent = 'app' | 'auth' | 'calls' | 'providers' | 'agents' | 'knowledge_base' | 'mcp' | 'usage' | 'websocket' | 'phone_numbers' | 'platform_admin' | 'unknown';

export function componentForRoute(path: string): SafeComponent {
  if (/\/auth(?:\/|$)/.test(path) || /\/workspaces(?:\/|$)/.test(path)) return 'auth';
  if (/\/direct-sessions|\/calls|\/capacity/.test(path)) return 'calls';
  if (/\/provider-profiles|\/telephony-config|\/recording-config|\/usage-pricing/.test(path)) return 'providers';
  if (/\/agents/.test(path)) return 'agents';
  if (/\/knowledge-bases/.test(path)) return 'knowledge_base';
  if (/\/mcp-servers/.test(path)) return 'mcp';
  if (/\/usage/.test(path)) return 'usage';
  if (/\/websocket/.test(path)) return 'websocket';
  if (/\/phone-numbers/.test(path)) return 'phone_numbers';
  if (/\/platform-admin/.test(path)) return 'platform_admin';
  return 'unknown';
}

/** Normalize API paths to route templates. Query strings and resource IDs are never recorded. */
export function safeApiRoute(rawUrl = ''): string {
  let path = rawUrl.split('?')[0] || '/';
  try { path = new URL(path, typeof location === 'undefined' ? 'http://localhost' : location.origin).pathname; } catch { /* keep relative path */ }
  const normalized = path
    .replace(/\/customers\/[^/]+/g, '/customers/:customer')
    .replace(/\/workspaces\/[^/]+/g, '/workspaces/:workspace')
    .replace(/\/calls\/[^/]+/g, '/calls/:session')
    .replace(/\/outbound\/[^/]+/g, '/outbound/:batch')
    .replace(/\/(knowledge-bases|mcp-servers|agents|provider-profiles|phone-numbers|recordings)\/[^/]+/g, '/$1/:resource')
    .replace(/\/sources\/[^/]+/g, '/sources/:source')
    .replace(/\/members\/[^/]+/g, '/members/:member')
    .replace(/\/recording\/(?:[^/]+)(?=\/|$)/g, '/recording/:resource')
    .replace(/\/transcript\/(?:[^/]+)(?=\/|$)/g, '/transcript/:resource')
    .replace(/\/postcall\/(?:[^/]+)(?=\/|$)/g, '/postcall/:resource');
  const known = /^\/auth\/(?:me|login|register|logout)$/.test(normalized)
    || /^\/workspaces(?:\/:workspace\/members(?:\/:member)?)?$/.test(normalized)
    || normalized === '/platform-admin/pricing'
    || /^\/customers\/:customer\/(?:telephony-config|provider-profiles(?:\/:resource(?:\/(?:numbers|usage|security))?)?|calls(?:\/:session(?:\/(?:transcript|recording|postcall))?)?|capacity|recording-config|postcall-config|direct-sessions|agents(?:\/:resource)?|knowledge-bases(?:\/:resource(?:\/sources(?:\/:source)?)?)?|mcp-servers(?:\/:resource)?|usage-pricing|outbound(?:\/:batch)?)$/.test(normalized);
  return known ? normalized : '/unclassified';
}

export function startUiOperation(component: SafeComponent, action: string) {
  const actionName = action.replace(/[^a-zA-Z0-9_.-]/g, '_').slice(0, 48);
  const attributes = { 'chiefvoice.component': component, 'chiefvoice.action': actionName };
  const span = tracer.startSpan(`${component}.${actionName}`, { attributes });
  uiActions.add(1, { 'chiefvoice.component': component, 'chiefvoice.action': actionName });
  return span;
}

export function startHttpSpan(component: SafeComponent, method: string, route: string) {
  return tracer.startSpan(`HTTP ${method.toUpperCase()}`, {
    kind: SpanKind.CLIENT,
    attributes: {
      'chiefvoice.component': component,
      'http.request.method': method.toUpperCase(),
      'http.route': route,
      'url.scheme': typeof location === 'undefined' ? 'unknown' : location.protocol.replace(':', ''),
    },
  });
}

export function recordUiAction(component: SafeComponent, action: string) {
  const span = startUiOperation(component, action);
  span.addEvent('ui.action.completed');
  span.end();
}

export function makeTraceContext(span: Span): { traceparent?: string; tracestate?: string } {
  const carrier: Record<string, string> = {};
  propagation.inject(trace.setSpan(context.active(), span), carrier);
  return { traceparent: carrier.traceparent, tracestate: carrier.tracestate };
}

export function recordHttpRequest(component: SafeComponent, method: string, route: string, status: number, durationMs: number) {
  const attributes = {
    'chiefvoice.component': component,
    'http.request.method': method.toUpperCase(),
    'http.route': route,
    'http.response.status_code': status,
  };
  httpRequests.add(1, attributes);
  httpDuration.record(durationMs, attributes);
}

export function recordWebSocketConnection(component: SafeComponent, outcome: 'ready' | 'closed' | 'failed', durationMs: number) {
  const attributes = { 'chiefvoice.component': component, 'websocket.outcome': outcome };
  websocketConnections.add(1, attributes);
  websocketDuration.record(Math.max(0, durationMs), attributes);
}

export function finishSpan(span: Span | undefined, failed = false, statusCode?: number) {
  if (!span) return;
  if (statusCode !== undefined) span.setAttribute('http.response.status_code', statusCode);
  if (failed) {
    span.setStatus({ code: SpanStatusCode.ERROR });
    span.addEvent('request.failed');
  } else {
    span.addEvent('request.completed');
  }
  span.end();
}
