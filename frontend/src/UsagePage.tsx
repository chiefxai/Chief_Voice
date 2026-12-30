import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, Divider, IconButton, InputAdornment, Menu as MuiMenu,
  MenuItem, Paper, Skeleton, Stack, TablePagination, TextField, Typography,
} from '@mui/material';
import { Check, Clock3, Filter, MoreVertical, Search, Settings2 } from 'lucide-react';
import { api, Call, customerPath, errorMessage, getProviderProfiles, getProviderUsage, PageInfo,
  getTelephonyConfig, getUsagePricing, TelephonyUsageRate, getWorkspaceCredits } from './api';
import { useToast } from './ToastProvider';
import { usePermissions } from './Permissions';
import { LoadingState } from './LoadingState';
import { ResizableTable } from './ResizableTable';
import { useTableSort } from './tableSorting';
import { TableLoadingSkeleton, TableSkeletonRows } from './TableLoadingSkeleton';
import { DEFAULT_TABLE_PAGE_SIZE } from './pagination';

function duration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return '—';
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const remainder = seconds % 60;
  if (hours) return `${hours}h ${minutes}m`;
  if (minutes) return `${minutes}m ${remainder}s`;
  return `${remainder}s`;
}

function startedAt(value: string | null) {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString();
}

function dateInputValue(value: Date) {
  const year = value.getFullYear();
  const month = String(value.getMonth() + 1).padStart(2, '0');
  const day = String(value.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

export default function UsagePage({ calls, onSelect, loading = false, pagination, offset = 0, limit = DEFAULT_TABLE_PAGE_SIZE,
  onPageChange, onLimitChange }: {
  calls: Call[]; onSelect: (call: Call) => void; loading?: boolean; pagination?: PageInfo; offset?: number; limit?: number;
  onPageChange?: (offset: number) => void; onLimitChange?: (limit: number) => void;
}) {
  const notify = useToast();
  const { canWrite } = usePermissions();
  const client = useQueryClient();
  const pricing = useQuery({ queryKey: ['usage-pricing'], queryFn: getUsagePricing });
  const credits = useQuery({ queryKey: ['workspace-credits'], queryFn: getWorkspaceCredits,
    staleTime: 2 * 60_000 });
  const telephony = useQuery({ queryKey: ['telephony-config'], queryFn: getTelephonyConfig });
  const providerProfiles = useQuery({ queryKey: ['provider-profiles'], queryFn: getProviderProfiles });
  const [ratesOpen, setRatesOpen] = useState(false);
  const [currency, setCurrency] = useState('USD');
  const [rateDrafts, setRateDrafts] = useState<Record<string, { inbound: string; outbound: string }>>({});
  const [providerPage, setProviderPage] = useState(0);
  const [providerLimit, setProviderLimit] = useState(DEFAULT_TABLE_PAGE_SIZE);
  const [providerProfileId, setProviderProfileId] = useState('');
  const [providerSearch, setProviderSearch] = useState('');
  const [providerFilterAnchor, setProviderFilterAnchor] = useState<HTMLElement | null>(null);
  const [providerActionsAnchor, setProviderActionsAnchor] = useState<HTMLElement | null>(null);
  const [providerStartDate, setProviderStartDate] = useState(() => {
    const value = new Date(); value.setDate(value.getDate() - 30); return dateInputValue(value);
  });
  const [providerEndDate, setProviderEndDate] = useState(() => dateInputValue(new Date()));
  const providerUsageRequest = useMutation({
    mutationFn: (range: { profileId: string; startDate: string; endDate: string }) =>
      getProviderUsage(range.profileId, range.startDate, range.endDate),
  });
  function fetchProviderUsage(profileId = providerProfileId || defaultProviderProfileId,
    startDate = providerStartDate, endDate = providerEndDate) {
    setProviderPage(0);
    providerUsageRequest.reset();
    if (!profileId || !startDate || !endDate || startDate > endDate) return;
    providerUsageRequest.mutate({ profileId, startDate, endDate });
  }
  const savePricing = useMutation({ mutationFn: async () => {
    const rates = Object.entries(rateDrafts).filter(([, value]) => value.inbound.trim() || value.outbound.trim()).map(([number_id, value]) => ({
      number_id, inbound_per_minute: value.inbound.trim() || null, outbound_per_minute: value.outbound.trim() || null,
    }));
    return (await api.put(customerPath + '/usage-pricing', { currency, rates })).data;
  }, onSuccess: () => { setRatesOpen(false); void client.invalidateQueries({ queryKey: ['usage-pricing'] });
    notify('Usage rates saved.', 'success'); }, onError: error => notify(errorMessage(error), 'error') });
  const rateByNumber = new Map((pricing.data?.rates || []).map(rate => [rate.number_id, rate]));
  function costFor(call: Call): number | null {
    if (call.channel !== 'telephony' || call.carrier_chargeable === false || !call.number_id) return null;
    const billedSeconds = call.platform_billable_seconds ?? call.bill_duration_seconds;
    if (billedSeconds == null) return null;
    const rate = rateByNumber.get(call.number_id);
    const amount = call.direction === 'outbound' ? rate?.outbound_per_minute : rate?.inbound_per_minute;
    if (amount == null) return null;
    const parsed = Number(amount);
    return Number.isFinite(parsed) ? parsed * billedSeconds / 60 : null;
  }
  const callEstimates = calls.map(call => ({ call, cost: costFor(call) }));
  const callSort = useTableSort(callEstimates, ({ call, cost }, column) => column === 'session' ? call.session_id
    : column === 'channel' ? `${call.provider || call.channel} ${call.direction}`
      : column === 'started' ? call.answered_observed_at ? Date.parse(call.answered_observed_at) : null
        : column === 'call-duration' ? call.duration_seconds ?? (call.observed_media_span_ms == null ? null : Math.round(call.observed_media_span_ms / 1000))
          : column === 'billable-duration' ? call.platform_billable_seconds ?? call.bill_duration_seconds ?? null
            : column === 'telephony-cost' ? cost : column === 'ai-cost' ? call.ai_stage_cost
              : column === 'ai-customer-price' ? call.ai_customer_price
                : column === 'recording' ? `${call.recording.mode} ${call.recording.status}` : null);
  const visibleTablePage = Math.floor(offset / limit);
  const currencyCode = pricing.data?.currency || 'USD';
  function money(value: number | null) {
    if (value === null) return '—';
    try { return new Intl.NumberFormat(undefined, { style: 'currency', currency: currencyCode }).format(value); }
    catch { return `${currencyCode} ${value.toFixed(2)}`; }
  }
  function moneyIn(value: number | null | undefined, code?: string | null) {
    if (value == null) return '—';
    const selectedCurrency = code || currencyCode;
    try { return new Intl.NumberFormat(undefined, { style: 'currency', currency: selectedCurrency }).format(value); }
    catch { return `${selectedCurrency} ${value.toFixed(2)}`; }
  }
  function usageHint(usage: Call['ai_usage'] | null | undefined) {
    if (!usage?.breakdown.length) return 'No AI stage usage was recorded for this call.';
    const counts = `STT ${duration(usage.stt.audio_seconds)} audio · TTS ${usage.tts.characters.toLocaleString()} characters · ` +
      `LLM ${usage.llm.input_tokens?.toLocaleString() ?? 'unavailable'} input + ${usage.llm.output_tokens?.toLocaleString() ?? 'unavailable'} output tokens`;
    return usage.usage_missing ? `${counts} · Some provider token usage was unavailable.` : counts;
  }

  function openRates() {
    const saved = new Map((pricing.data?.rates || []).map(rate => [rate.number_id, rate]));
    const next: Record<string, { inbound: string; outbound: string }> = {};
    for (const number of telephony.data?.numbers || []) {
      const rate = saved.get(number.id);
      next[number.id] = { inbound: rate?.inbound_per_minute || '', outbound: rate?.outbound_per_minute || '' };
    }
    setRateDrafts(next); setCurrency(currencyCode); setRatesOpen(true);
  }

  function costLabel(value: number | null) { return value === null ? '—' : money(value); }
  const connectedTelephonyProfiles = (providerProfiles.data?.profiles || []).filter(profile =>
    profile.kind === 'telephony' && Boolean(profile.account_id));
  const defaultProviderProfileId = connectedTelephonyProfiles[0]?.id || '';
  useEffect(() => {
    if (!providerProfileId && defaultProviderProfileId) setProviderProfileId(defaultProviderProfileId);
  }, [defaultProviderProfileId, providerProfileId]);
  const providerUsageCosts = providerUsageRequest.data?.summary.costs || {};
  const providerCostLabel = Object.entries(providerUsageCosts).map(([code, amount]) => {
    try { return new Intl.NumberFormat(undefined, { style: 'currency', currency: code }).format(amount); }
    catch { return `${code} ${amount.toFixed(2)}`; }
  }).join(' · ') || '—';
  const providerSummary = providerUsageRequest.data?.summary;
  function aiSummaryMoney(value: number | null | undefined, emptyLabel: string) {
    if (value == null && (providerSummary?.ai_calls_metered || 0) > 0) {
      return providerSummary?.ai_usage_missing ? 'Usage missing' : emptyLabel;
    }
    return moneyIn(value, providerSummary?.ai_currency);
  }
  const providerUsageRecords = (providerUsageRequest.data?.records || []).filter(record => {
    const needle = providerSearch.trim().toLowerCase();
    if (!needle) return true;
    return [record.id, record.direction, record.from_number, record.to_number, record.started_at]
      .some(value => String(value || '').toLowerCase().includes(needle));
  });
  const providerSort = useTableSort(providerUsageRecords, (record, column) => column === 'provider-call' ? record.id
    : column === 'direction' ? record.direction
      : column === 'started' ? record.started_at ? Date.parse(record.started_at) : null
        : column === 'duration' ? record.duration_seconds : column === 'billable' ? record.billable_seconds
          : column === 'estimated-cost' ? record.estimated_telephony_cost
            : column === 'ai-cost' ? record.ai_stage_cost : column === 'actual-cost' ? record.cost : null);
  const visibleProviderPage = Math.min(providerPage, Math.max(0, Math.ceil(providerUsageRecords.length / providerLimit) - 1));
  const providerPageStart = visibleProviderPage * providerLimit;
  const visibleProviderRecords = providerSort.rows.slice(providerPageStart, providerPageStart + providerLimit);
  const otherCreditBalances = (credits.data?.balances || []).filter(item => item.currency !== credits.data?.currency);

  return <div className="usage-page">
    <Paper className="usage-credits-summary" elevation={0} aria-label="Workspace credits and usage">
      <div className="usage-credit-item"><span>Available credits</span><strong>{credits.isPending ? <Skeleton width={90} /> : moneyIn(credits.data?.balance, credits.data?.currency)}</strong>
        <small>Current balance</small></div>
      <div className="usage-credit-item"><span>Credits allocated</span><strong>{credits.isPending ? <Skeleton width={90} /> : moneyIn(credits.data?.allocated, credits.data?.currency)}</strong>
        <small>Manual and funding grants</small></div>
      <div className="usage-credit-item"><span>Amount used</span><strong>{credits.isPending ? <Skeleton width={90} /> : moneyIn(credits.data?.used, credits.data?.currency)}</strong>
        <small>Metered AI and carrier usage</small></div>
      {otherCreditBalances.length > 0 && <div className="usage-credit-currency-note">Other currency balances: {otherCreditBalances.map(item =>
        moneyIn(item.balance, item.currency)).join(' · ')}</div>}
    </Paper>

    <Paper className="usage-table-panel table-panel" elevation={0}>
      <div className="table-frame table-frame-data usage-data-frame">
        <div className="usage-table-scroll">
          <ResizableTable id="usage" className="usage-table" minWidth={1360} columns={[
            { id: 'session', label: 'Session', width: 115, minWidth: 85 },
            { id: 'channel', label: 'Channel', width: 130, minWidth: 90 },
            { id: 'started', label: 'Started', width: 160, minWidth: 125 },
            { id: 'call-duration', label: 'Call duration', width: 120, minWidth: 85 },
            { id: 'billable-duration', label: 'Telephony billable duration', width: 190, minWidth: 150 },
            { id: 'telephony-cost', label: 'Est. telephony cost', width: 145, minWidth: 110 },
            { id: 'external-provider-cost', label: 'External provider cost', width: 155, minWidth: 120, sortable: false },
            { id: 'ai-cost', label: 'AI stage cost', width: 110, minWidth: 90 },
            { id: 'ai-customer-price', label: 'AI customer price', width: 135, minWidth: 105 },
            { id: 'recording', label: 'Recording', width: 160, minWidth: 110 },
          ]} sort={callSort.sort} onSort={callSort.onSort}><tbody>{loading ? <TableSkeletonRows columns={10} rows={8} /> : callSort.rows.map(({ call, cost }) => <tr key={call.session_id}>
            <td><button type="button" className="usage-session-link" onClick={() => onSelect(call)}>
              {call.session_id.slice(0, 8)}
            </button></td>
            <td><span className="usage-channel">{call.channel === 'telephony' ? call.provider || 'Telephony' : call.channel}</span>
              <small className="usage-subline">{call.direction}</small></td>
            <td>{startedAt(call.answered_observed_at)}</td>
            <td>{duration(call.duration_seconds ?? (call.observed_media_span_ms == null
              ? null : Math.round(call.observed_media_span_ms / 1000)))}</td>
            <td>{duration(call.channel === 'telephony' && call.carrier_chargeable !== false
              ? (call.platform_billable_seconds ?? call.bill_duration_seconds) : null)}</td>
            <td>{call.channel === 'telephony' && call.carrier_chargeable === false
              ? <span title="This carrier account is customer-owned. ChiefVoice credits only cover agent usage.">Not charged</span>
              : costLabel(cost)}</td>
            <td>{call.provider_cost != null
              ? moneyIn(call.provider_cost, call.provider_cost_currency)
              : call.provider_cost_status === 'pending' ? <span className="usage-not-metered">Pending</span> : '—'}</td>
            <td title={usageHint(call.ai_usage)}>{call.ai_stage_cost != null
              ? moneyIn(call.ai_stage_cost, call.ai_usage?.currency)
              : call.ai_usage?.usage_missing ? <span className="usage-not-metered">Usage missing</span>
                : call.ai_usage?.breakdown.length ? <span className="usage-not-metered">Set model rates</span>
                : <span className="usage-not-metered">Not metered</span>}</td>
            <td>{call.ai_customer_price != null ? moneyIn(call.ai_customer_price, call.ai_usage?.currency) : '—'}</td>
            <td><span className="usage-recording">{call.recording.mode} · {call.recording.status}</span></td>
          </tr>)}</tbody></ResizableTable>
        {calls.length === 0 && !loading && <div className="usage-empty"><Clock3 size={22} />
          <Typography fontWeight={650}>No usage records yet</Typography>
          <Typography variant="body2" color="text.secondary">Completed calls will appear here with their reported and billable durations.</Typography>
        </div>}
        </div>
        <TablePagination className="table-pagination" component="div" count={pagination?.total ?? callEstimates.length} page={visibleTablePage}
          rowsPerPage={limit} rowsPerPageOptions={[10, 25, 50, 100]} labelRowsPerPage="Limit:"
          onPageChange={(_, nextPage) => onPageChange?.(nextPage * limit)}
          onRowsPerPageChange={event => onLimitChange?.(Number(event.target.value))} />
      </div>
    </Paper>

    <Paper className="provider-usage-panel" elevation={0}>
      <div className="provider-usage-controls">
        <div className="provider-usage-controls-title"><span className="eyebrow">Carrier data</span>
          <Typography component="h2">Provider usage</Typography>
          {providerUsageRequest.isPending && <LoadingState className="provider-usage-loading" label="Fetching usage…" variant="compact" />}
          {providerProfiles.isPending && <LoadingState className="provider-usage-loading" label="Loading connections…" variant="compact" />}
        </div>
        <TextField className="provider-usage-search" size="small" placeholder="Search calls, numbers, or direction"
          value={providerSearch} onChange={event => { setProviderSearch(event.target.value); setProviderPage(0); }}
          slotProps={{ input: { startAdornment: <InputAdornment position="start"><Search size={17} /></InputAdornment> } }} />
        <IconButton className={'provider-usage-filter ' + (providerFilterAnchor ? 'active' : '')}
          aria-label="Filter provider usage" title="Filter provider usage"
          onClick={event => setProviderFilterAnchor(event.currentTarget)}><Filter size={18} /></IconButton>
        <div id="provider-usage-column-picker" className="provider-usage-columns" />
        <IconButton className="provider-usage-more" aria-label="Provider usage options" title="Provider usage options"
          onClick={event => setProviderActionsAnchor(event.currentTarget)}><MoreVertical size={19} /></IconButton>
        <MuiMenu className="provider-usage-filter-menu" anchorEl={providerFilterAnchor} open={Boolean(providerFilterAnchor)}
          onClose={() => setProviderFilterAnchor(null)}>
          <MenuItem disabled><Typography variant="caption">Connection</Typography></MenuItem>
          {connectedTelephonyProfiles.map(profile => <MenuItem key={profile.id} selected={(providerProfileId || defaultProviderProfileId) === profile.id}
            onClick={() => { setProviderProfileId(profile.id); fetchProviderUsage(profile.id); }}>
            {profile.label} {(providerProfileId || defaultProviderProfileId) === profile.id && <Check className="phone-filter-check" size={15} />}
          </MenuItem>)}
          {!connectedTelephonyProfiles.length && <MenuItem disabled>No telephony connections</MenuItem>}
          <Divider />
          <MenuItem disabled><Typography variant="caption">Date range</Typography></MenuItem>
          <div className="provider-usage-date-filters">
            <TextField size="small" type="date" label="From" value={providerStartDate}
              onChange={event => { const nextDate = event.target.value; setProviderStartDate(nextDate);
                fetchProviderUsage(providerProfileId || defaultProviderProfileId, nextDate, providerEndDate); }}
              slotProps={{ inputLabel: { shrink: true } }} />
            <TextField size="small" type="date" label="To" value={providerEndDate}
              onChange={event => { const nextDate = event.target.value; setProviderEndDate(nextDate);
                fetchProviderUsage(providerProfileId || defaultProviderProfileId, providerStartDate, nextDate); }}
              slotProps={{ inputLabel: { shrink: true } }} />
          </div>
          <MenuItem onClick={() => setProviderFilterAnchor(null)}>Close filters</MenuItem>
        </MuiMenu>
        <MuiMenu anchorEl={providerActionsAnchor} open={Boolean(providerActionsAnchor)} onClose={() => setProviderActionsAnchor(null)}>
          {canWrite && <MenuItem disabled={telephony.isPending || pricing.isPending} onClick={() => {
            setProviderActionsAnchor(null); openRates();
          }}><Settings2 size={16} /> Manage usage rates</MenuItem>}
        </MuiMenu>
      </div>
      {!providerProfiles.isPending && connectedTelephonyProfiles.length === 0 && <Typography variant="body2" color="text.secondary">
        Connect a telephony provider to fetch its reported usage and call costs.
      </Typography>}
      {providerUsageRequest.isPending && <TableLoadingSkeleton columns={8} rows={6} label="Fetching provider usage" className="provider-usage-loading-table" />}
      {providerUsageRequest.data && <>
        <div className="provider-usage-summary">
          <div><small>Calls</small><strong>{providerUsageRequest.data.summary.calls}</strong></div>
          <div><small>Call duration</small><strong>{duration(providerUsageRequest.data.summary.duration_seconds)}</strong></div>
          <div><small>Billable duration</small><strong>{duration(providerUsageRequest.data.summary.billable_seconds)}</strong></div>
          <div><small>Est. telephony cost</small><strong>{moneyIn(providerSummary?.estimated_telephony_cost, providerSummary?.estimated_telephony_currency)}</strong></div>
          <div><small>AI stage cost</small><strong>{aiSummaryMoney(providerSummary?.ai_stage_cost, 'Set provider rates')}</strong></div>
          <div><small>AI cost / min</small><strong>{aiSummaryMoney(providerSummary?.ai_cost_per_minute, 'Set provider rates')}</strong></div>
          <div><small>Effective AI price / min</small><strong>{aiSummaryMoney(providerSummary?.ai_customer_price_per_minute, 'Set model customer rates')}</strong></div>
          <div><small>Provider reported cost</small><strong>{providerCostLabel}</strong></div>
        </div>
        <div className="provider-usage-table-scroll">
          <ResizableTable id="provider-usage" className="provider-usage-table" minWidth={1060} columnPickerTargetId="provider-usage-column-picker" columns={[
            { id: 'provider-call', label: 'Provider call', width: 145, minWidth: 100 },
            { id: 'direction', label: 'Direction', width: 95, minWidth: 70 },
            { id: 'started', label: 'Started', width: 135, minWidth: 110 },
            { id: 'duration', label: 'Call duration', width: 110, minWidth: 85 },
            { id: 'billable', label: 'Billable duration', width: 125, minWidth: 100 },
            { id: 'estimated-cost', label: 'Est. telephony cost', width: 145, minWidth: 110 },
            { id: 'ai-cost', label: 'AI stage cost', width: 120, minWidth: 95 },
            { id: 'actual-cost', label: 'Provider reported cost', width: 150, minWidth: 120 },
          ]} sort={providerSort.sort} onSort={providerSort.onSort}><tbody>{visibleProviderRecords.map(record => <tr key={record.id}>
              <td><code>{record.id.slice(0, 12)}</code></td><td>{record.direction}</td><td>{startedAt(record.started_at)}</td>
              <td>{duration(record.duration_seconds)}</td><td>{duration(record.billable_seconds)}</td>
              <td>{moneyIn(record.estimated_telephony_cost, record.estimated_telephony_currency)}</td>
              <td title={usageHint(record.ai_usage)}>{record.ai_stage_cost != null
                ? moneyIn(record.ai_stage_cost, record.ai_usage?.currency)
                : record.ai_usage?.usage_missing ? 'Usage missing'
                  : record.ai_usage?.breakdown.length ? 'Set model rates' : '—'}</td>
              <td>{moneyIn(record.cost, record.currency)}</td>
            </tr>)}</tbody></ResizableTable>
          {!providerUsageRecords.length && <Typography className="provider-usage-empty" variant="body2" color="text.secondary">
            {providerUsageRequest.data.records.length ? 'No provider usage records match this search.' : 'No provider usage records for this period.'}
          </Typography>}
        </div>
        <TablePagination className="table-pagination" component="div" count={providerUsageRecords.length}
          page={visibleProviderPage} rowsPerPage={providerLimit} rowsPerPageOptions={[10, 25, 50, 100]} labelRowsPerPage="Limit:"
          onPageChange={(_, page) => setProviderPage(page)}
          onRowsPerPageChange={event => { setProviderLimit(Number(event.target.value)); setProviderPage(0); }} />
      </>}
    </Paper>

    <Dialog open={ratesOpen} onClose={() => !savePricing.isPending && setRatesOpen(false)} fullWidth maxWidth="md">
      <DialogTitle>Telephony usage rates</DialogTitle>
      <DialogContent dividers>
        <Stack spacing={2}>
          <Typography variant="body2" color="text.secondary">
            Estimates use the carrier’s billable duration and the rate for the call direction. Use your Vobiz plan rates; provider invoices remain the source of actual charges.
          </Typography>
          <TextField select label="Currency" value={currency} onChange={event => setCurrency(event.target.value)}>
            {['USD', 'INR', 'EUR', 'GBP', 'CAD', 'AUD', 'SGD', 'JPY'].map(value =>
              <MenuItem key={value} value={value}>{value}</MenuItem>)}
          </TextField>
          {!telephony.data?.numbers.length ? <Alert severity="info">Add a telephony phone number before setting rates.</Alert>
            : telephony.data.numbers.map(number => <div className="usage-rate-row" key={number.id}>
              <div className="usage-rate-number"><strong>{number.number || number.id}</strong>
                <small>{number.provider_label} · {number.direction}</small></div>
              {number.direction !== 'outbound' && <TextField label={`Inbound · ${currency}/min`} type="number" size="small"
                value={rateDrafts[number.id]?.inbound || ''} onChange={event => setRateDrafts(current => ({
                  ...current, [number.id]: { inbound: event.target.value, outbound: current[number.id]?.outbound || '' },
                }))} slotProps={{ htmlInput: { min: 0, step: '0.0001' } }} />}
              {number.direction !== 'inbound' && <TextField label={`Outbound · ${currency}/min`} type="number" size="small"
                value={rateDrafts[number.id]?.outbound || ''} onChange={event => setRateDrafts(current => ({
                  ...current, [number.id]: { inbound: current[number.id]?.inbound || '', outbound: event.target.value },
                }))} slotProps={{ htmlInput: { min: 0, step: '0.0001' } }} />}
            </div>)}
        </Stack>
      </DialogContent>
      <DialogActions><Button disabled={savePricing.isPending} onClick={() => setRatesOpen(false)}>Cancel</Button>
        <Button variant="contained" disabled={!canWrite || savePricing.isPending || !telephony.data?.numbers.length} onClick={() => savePricing.mutate()}>
          {savePricing.isPending ? <LoadingState label="Saving…" variant="compact" className="app-loading-button" /> : 'Save rates'}
        </Button></DialogActions>
    </Dialog>
  </div>;
}
