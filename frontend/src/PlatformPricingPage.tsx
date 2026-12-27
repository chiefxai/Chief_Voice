import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Alert, Button, MenuItem, Paper, TablePagination, TextField, Typography } from '@mui/material';
import { RefreshCw, Save } from 'lucide-react';
import { getPlatformPricing, PlatformPricingRate, savePlatformPricing, errorMessage } from './api';
import { useToast } from './ToastProvider';
import { LoadingState } from './LoadingState';
import { ResizableTable } from './ResizableTable';
import { TableLoadingSkeleton } from './TableLoadingSkeleton';
import { DEFAULT_TABLE_PAGE_SIZE } from './pagination';
import PlatformAdminPageHeader from './PlatformAdminPageHeader';

const currencies = ['USD', 'INR', 'EUR', 'GBP', 'CAD', 'AUD', 'SGD', 'JPY'];
type Draft = { provider_cost: string; customer_price: string; first_pulse_seconds: string; incremental_pulse_seconds: string };

export default function PlatformPricingPage() {
  const notify = useToast();
  const client = useQueryClient();
  const pricing = useQuery({ queryKey: ['platform-pricing'], queryFn: getPlatformPricing });
  const [currency, setCurrency] = useState('USD');
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [page, setPage] = useState(0);
  const [limit, setLimit] = useState(DEFAULT_TABLE_PAGE_SIZE);
  useEffect(() => {
    if (!pricing.data) return;
    setCurrency(pricing.data.currency);
    setDrafts(Object.fromEntries(pricing.data.rates.map(rate => [rateKey(rate), {
      provider_cost: rate.provider_cost || '', customer_price: rate.customer_price || '',
      first_pulse_seconds: String(rate.first_pulse_seconds ?? 60),
      incremental_pulse_seconds: String(rate.incremental_pulse_seconds ?? 60),
    }])));
  }, [pricing.data]);

  const rows = pricing.data?.rates || [];
  const pages = Math.max(0, Math.ceil(rows.length / limit) - 1);
  const visiblePage = Math.min(page, pages);
  const visibleRows = rows.slice(visiblePage * limit, visiblePage * limit + limit);
  const configuredCount = useMemo(() => Object.values(drafts).filter(row => row.provider_cost || row.customer_price).length, [drafts]);
  const hasUnsavedChanges = useMemo(() => currency !== (pricing.data?.currency || 'USD') || rows.some(rate => {
    const draft = drafts[rateKey(rate)];
    return draft && (draft.provider_cost !== (rate.provider_cost || '') || draft.customer_price !== (rate.customer_price || '')
      || draft.first_pulse_seconds !== String(rate.first_pulse_seconds ?? 60)
      || draft.incremental_pulse_seconds !== String(rate.incremental_pulse_seconds ?? 60));
  }), [rows, drafts, currency, pricing.data?.currency]);
  const save = useMutation({ mutationFn: async () => savePlatformPricing({ currency,
    rates: rows.map(rate => {
      const draft = drafts[rateKey(rate)];
      return { ...rate, provider_cost: draft.provider_cost, customer_price: draft.customer_price,
        first_pulse_seconds: rate.category === 'telephony' ? Number(draft.first_pulse_seconds) : null,
        incremental_pulse_seconds: rate.category === 'telephony' ? Number(draft.incremental_pulse_seconds) : null };
    }) }),
    onSuccess: result => { void client.setQueryData(['platform-pricing'], result); notify('Platform prices saved.', 'success'); },
    onError: error => notify(errorMessage(error), 'error'),
  });
  function update(rate: PlatformPricingRate, field: keyof Draft, value: string) {
    const key = rateKey(rate);
    setDrafts(current => {
      const draft = current[key] || { provider_cost: '', customer_price: '', first_pulse_seconds: '60', incremental_pulse_seconds: '60' };
      return { ...current, [key]: { ...draft, [field]: value } };
    });
  }

  return <div className="platform-admin-page platform-pricing-page">
    <PlatformAdminPageHeader eyebrow="Platform administration" title="Pricing"
      description="Set provider costs and customer prices for platform usage."
      actions={<>
        <TextField className="platform-pricing-currency" select size="small" label="Currency" value={currency}
          onChange={event => setCurrency(event.target.value)}>
          {currencies.map(code => <MenuItem value={code} key={code}>{code}</MenuItem>)}
        </TextField>
        <Button variant="contained" startIcon={<Save size={16} />} disabled={!hasUnsavedChanges || pricing.isPending || pricing.isError || save.isPending}
          onClick={() => save.mutate()}>{save.isPending ? <LoadingState label="Saving…" variant="compact" className="app-loading-button" /> : 'Save changes'}</Button>
        <Button className="platform-admin-refresh" variant="outlined" startIcon={<RefreshCw size={16} />} disabled={pricing.isFetching || hasUnsavedChanges}
          onClick={() => { void client.invalidateQueries({ queryKey: ['platform-pricing'] }); }}>Refresh</Button>
      </>} />
    {pricing.isError && <Alert severity="error">Could not load platform pricing. {errorMessage(pricing.error)}</Alert>}
    <Paper className="platform-pricing-panel" elevation={0}>
      <div className="platform-pricing-panel-heading">
        <div><Typography component="h2">Provider rates</Typography>
          <Typography variant="body2" color="text.secondary">Platform-wide rates by provider and usage unit. Carrier pulse rounding applies only to ChiefVoice-managed numbers.</Typography></div>
        <span>{configuredCount} / {rows.length} configured</span>
      </div>
      {pricing.isPending ? <TableLoadingSkeleton columns={6} rows={7} label="Loading provider rates" /> : <>
        <div className="platform-pricing-table-wrap">
          <ResizableTable id="platform-pricing" className="platform-pricing-table" minWidth={900} columns={[
            { id: 'service', label: 'Service', width: 130, minWidth: 95 },
            { id: 'provider', label: 'Provider', width: 130, minWidth: 100 },
            { id: 'usage-unit', label: 'Usage unit', width: 130, minWidth: 100 },
            { id: 'provider-cost', label: `Provider cost (${currency})`, width: 170, minWidth: 120 },
            { id: 'customer-price', label: `Customer price (${currency})`, width: 190, minWidth: 130 },
            { id: 'price-difference', label: 'Price difference', width: 150, minWidth: 110 },
          ]}><tbody>{visibleRows.map(rate => {
              const draft = drafts[rateKey(rate)] || { provider_cost: '', customer_price: '', first_pulse_seconds: '60', incremental_pulse_seconds: '60' };
              const cost = Number(draft.provider_cost); const price = Number(draft.customer_price);
              const spread = draft.provider_cost !== '' && draft.customer_price !== '' && Number.isFinite(cost) && Number.isFinite(price)
                ? `${(price - cost >= 0 ? '+' : '')}${(price - cost).toFixed(4)} ${currency}` : '—';
              return <tr key={rateKey(rate)}>
                <td><span className="platform-service-label">{serviceName(rate.category)}</span></td>
                <td><strong>{rate.provider_label}</strong></td>
                <td><span>{rate.metric_label}</span>{rate.category === 'telephony' && <div className="platform-pulse-controls">
                  <TextField className="platform-pulse-input" label="First pulse (s)" size="small" type="number"
                    inputProps={{ min: 1, max: 3600, step: 1 }} value={draft.first_pulse_seconds}
                    onChange={event => update(rate, 'first_pulse_seconds', event.target.value)} />
                  <TextField className="platform-pulse-input" label="Next pulse (s)" size="small" type="number"
                    inputProps={{ min: 1, max: 3600, step: 1 }} value={draft.incremental_pulse_seconds}
                    onChange={event => update(rate, 'incremental_pulse_seconds', event.target.value)} />
                </div>}</td>
                <td><TextField className="platform-price-input" size="small" type="number" inputProps={{ min: 0, step: 'any', 'aria-label': `${rate.provider_label} provider cost per ${rate.metric_label}` }}
                  value={draft.provider_cost} onChange={event => update(rate, 'provider_cost', event.target.value)} placeholder="Not set" /></td>
                <td><TextField className="platform-price-input" size="small" type="number" inputProps={{ min: 0, step: 'any', 'aria-label': `${rate.provider_label} customer price per ${rate.metric_label}` }}
                  value={draft.customer_price} onChange={event => update(rate, 'customer_price', event.target.value)} placeholder="Not set" /></td>
                <td>{spread}</td>
              </tr>;
            })}</tbody></ResizableTable>
        </div>
        <TablePagination className="table-pagination" component="div" count={rows.length} page={visiblePage}
          rowsPerPage={limit} rowsPerPageOptions={[10, 25, 50]} labelRowsPerPage="Limit:"
          onPageChange={(_, nextPage) => setPage(nextPage)}
          onRowsPerPageChange={event => { setLimit(Number(event.target.value)); setPage(0); }} />
      </>}
      <div className="platform-pricing-note">Set the first and next pulse in seconds (for example 60 / 60 or 60 / 6). Customer-owned carrier accounts are never charged carrier credits.</div>
    </Paper>
  </div>;
}

function rateKey(rate: Pick<PlatformPricingRate, 'category' | 'provider_id' | 'metric'>) {
  return `${rate.category}:${rate.provider_id}:${rate.metric}`;
}

function serviceName(category: PlatformPricingRate['category']) {
  return ({ telephony: 'Telephony', stt: 'Speech to text', tts: 'Text to speech', llm: 'Language model' })[category];
}
