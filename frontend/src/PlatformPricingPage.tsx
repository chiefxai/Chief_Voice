import { useEffect, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Alert, Button, IconButton, MenuItem, Paper, Skeleton, TablePagination, TextField, Typography } from '@mui/material';
import { ArrowLeft, ChevronRight, RefreshCw, Save } from 'lucide-react';
import { getPlatformPricing, PlatformPricingRate, savePlatformPricing, errorMessage } from './api';
import { useToast } from './ToastProvider';
import { LoadingState } from './LoadingState';
import { ResizableTable } from './ResizableTable';
import { useTableSort } from './tableSorting';
import { TableLoadingSkeleton } from './TableLoadingSkeleton';
import { DEFAULT_TABLE_PAGE_SIZE } from './pagination';

const currencies = ['USD', 'INR', 'EUR', 'GBP', 'CAD', 'AUD', 'SGD', 'JPY'];
type Draft = { provider_cost: string; customer_unit: string; customer_price: string;
  first_pulse_seconds: string; incremental_pulse_seconds: string };

export default function PlatformPricingPage() {
  const notify = useToast();
  const client = useQueryClient();
  const pricing = useQuery({ queryKey: ['platform-pricing'], queryFn: getPlatformPricing });
  const [currency, setCurrency] = useState('USD');
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [page, setPage] = useState(0);
  const [limit, setLimit] = useState(DEFAULT_TABLE_PAGE_SIZE);
  const [selectedCategory, setSelectedCategory] = useState<PlatformPricingRate['category'] | null>(null);
  const [selectedProvider, setSelectedProvider] = useState<string | null>(null);
  const [selectedModel, setSelectedModel] = useState<string | null>(null);
  const [headerTarget, setHeaderTarget] = useState<HTMLElement | null>(null);
  const [breadcrumbTarget, setBreadcrumbTarget] = useState<HTMLElement | null>(null);
  useEffect(() => { setHeaderTarget(document.getElementById('platform-admin-header-actions')); }, []);
  useEffect(() => { setBreadcrumbTarget(document.getElementById('platform-pricing-header-breadcrumbs')); }, []);
  useEffect(() => {
    if (!pricing.data) return;
    setCurrency(pricing.data.currency);
    setDrafts(Object.fromEntries(pricing.data.rates.map(rate => [rateKey(rate), {
      provider_cost: rate.provider_cost || '', customer_unit: rate.customer_unit || '',
      customer_price: rate.customer_price || '',
      first_pulse_seconds: String(rate.first_pulse_seconds ?? 60),
      incremental_pulse_seconds: String(rate.incremental_pulse_seconds ?? 60),
    }])));
  }, [pricing.data]);

  const allRows = pricing.data?.rates || [];
  const categoryRows = selectedCategory ? allRows.filter(rate => rate.category === selectedCategory) : [];
  const providers = [...new Map(categoryRows.map(rate => [rate.provider_id, rate])).values()];
  const providerRows = selectedProvider ? categoryRows.filter(rate => rate.provider_id === selectedProvider) : [];
  const models = [...new Set(providerRows.flatMap(rate => rate.model_id ? [rate.model_id] : []))];
  const rows = selectedCategory === 'telephony' || selectedModel
    ? providerRows.filter(rate => selectedCategory === 'telephony' || rate.model_id === selectedModel) : [];
  const rateSort = useTableSort(rows, (rate, column) => column === 'service' ? serviceName(rate.category)
    : column === 'provider' ? rate.provider_label
      : column === 'provider-usage-unit' ? rate.metric_label
        : column === 'provider-cost' ? rate.provider_cost == null ? null : Number(rate.provider_cost)
          : column === 'customer-usage-unit' ? rate.customer_unit
            : column === 'customer-price' ? rate.customer_price == null ? null : Number(rate.customer_price)
              : column === 'price-difference' && rate.customer_price != null && rate.provider_cost != null && rate.customer_units_per_provider_unit != null
                ? Number(rate.customer_price) * rate.customer_units_per_provider_unit - Number(rate.provider_cost) : null);
  const pages = Math.max(0, Math.ceil(rows.length / limit) - 1);
  const visiblePage = Math.min(page, pages);
  const visibleRows = rateSort.rows.slice(visiblePage * limit, visiblePage * limit + limit);
  const hasUnsavedChanges = useMemo(() => currency !== (pricing.data?.currency || 'USD') || allRows.some(rate => {
    const draft = drafts[rateKey(rate)];
    return draft && (draft.provider_cost !== (rate.provider_cost || '') || draft.customer_price !== (rate.customer_price || '')
      || draft.customer_unit !== (rate.customer_unit || '')
      || draft.first_pulse_seconds !== String(rate.first_pulse_seconds ?? 60)
      || draft.incremental_pulse_seconds !== String(rate.incremental_pulse_seconds ?? 60));
  }), [allRows, drafts, currency, pricing.data?.currency]);
  const save = useMutation({ mutationFn: async () => savePlatformPricing({ currency,
    rates: allRows.map(rate => {
      const draft = drafts[rateKey(rate)];
      return { ...rate, provider_cost: draft.provider_cost, customer_price: draft.customer_price,
        customer_unit: rate.category === 'telephony' ? null : draft.customer_unit,
        first_pulse_seconds: rate.category === 'telephony' ? Number(draft.first_pulse_seconds) : null,
        incremental_pulse_seconds: rate.category === 'telephony' ? Number(draft.incremental_pulse_seconds) : null };
    }) }),
    onSuccess: result => { void client.setQueryData(['platform-pricing'], result); notify('Platform prices saved.', 'success'); },
    onError: error => notify(errorMessage(error), 'error'),
  });
  function update(rate: PlatformPricingRate, field: keyof Draft, value: string) {
    const key = rateKey(rate);
    setDrafts(current => {
      const draft = current[key] || { provider_cost: '', customer_unit: rate.customer_unit || '', customer_price: '',
        first_pulse_seconds: '60', incremental_pulse_seconds: '60' };
      return { ...current, [key]: { ...draft, [field]: value } };
    });
  }

  function goBack() {
    if (selectedModel) setSelectedModel(null);
    else if (selectedProvider) setSelectedProvider(null);
    else { setSelectedCategory(null); setSelectedProvider(null); setSelectedModel(null); }
    setPage(0);
  }

  const headerBreadcrumb = <div className="platform-pricing-header-breadcrumbs">
    {selectedCategory && <>
      <IconButton className="platform-pricing-header-back" aria-label="Back in pricing" title="Back in pricing" onClick={goBack}>
        <ArrowLeft size={16} />
      </IconButton>
      <ChevronRight size={14} aria-hidden="true" />
      {selectedProvider ? <button type="button" onClick={() => { setSelectedProvider(null); setSelectedModel(null); setPage(0); }}>{serviceName(selectedCategory)}</button>
        : <strong>{serviceName(selectedCategory)}</strong>}
      {selectedProvider && <><ChevronRight size={14} aria-hidden="true" />
        {selectedModel ? <button type="button" onClick={() => { setSelectedModel(null); setPage(0); }}>{providerRows[0]?.provider_label || selectedProvider}</button>
          : <strong>{providerRows[0]?.provider_label || selectedProvider}</strong>}</>}
      {selectedModel && <><ChevronRight size={14} aria-hidden="true" /><strong>{selectedModel}</strong></>}
    </>}
    <IconButton className="platform-pricing-refresh" aria-label="Refresh prices" title="Refresh prices" disabled={pricing.isFetching || hasUnsavedChanges}
      onClick={() => { void client.invalidateQueries({ queryKey: ['platform-pricing'] }); }}><RefreshCw size={16} /></IconButton>
  </div>;

  const headerActions = <div className="platform-admin-header-actions">
        <TextField className="platform-pricing-currency" select size="small" label="Currency" value={currency} disabled={pricing.isPending || pricing.isError}
          onChange={event => setCurrency(event.target.value)}>
          {currencies.map(code => <MenuItem value={code} key={code}>{code}</MenuItem>)}
        </TextField>
        <Button variant="contained" startIcon={<Save size={16} />} disabled={!hasUnsavedChanges || pricing.isPending || pricing.isError || save.isPending}
          onClick={() => save.mutate()}>{save.isPending ? <LoadingState label="Saving…" variant="compact" className="app-loading-button" /> : 'Save changes'}</Button>
      </div>;
  return <>
    {headerTarget && createPortal(headerActions, headerTarget)}
    {breadcrumbTarget && createPortal(headerBreadcrumb, breadcrumbTarget)}
    <div className="platform-admin-page platform-pricing-page">
    {!selectedCategory && pricing.isPending && <>
      <section className="platform-pricing-categories platform-pricing-categories-skeleton" role="status" aria-label="Loading pricing categories">
        {Array.from({ length: 4 }, (_, index) => <div className="platform-pricing-category" key={index} aria-hidden="true">
          <Skeleton variant="rounded" width={38} height={38} />
          <span className="platform-pricing-category-copy"><Skeleton width={index % 2 ? 132 : 100} height={16} /><Skeleton width={174} height={12} /></span>
          <Skeleton className="platform-pricing-skeleton-arrow" width={15} height={20} />
        </div>)}
      </section>
      <Paper className="platform-pricing-panel platform-pricing-help-skeleton" elevation={0} aria-hidden="true">
        <Skeleton width={188} height={20} /><Skeleton width="92%" height={14} /><Skeleton width="76%" height={14} />
      </Paper>
    </>}
    {!selectedCategory && !pricing.isPending && <section className="platform-pricing-categories" aria-label="Pricing categories">
      {(['telephony', 'stt', 'tts', 'llm'] as const).map(category => {
        const categoryRates = allRows.filter(rate => rate.category === category);
        const configured = categoryRates.filter(rate => rate.provider_cost || rate.customer_price).length;
        return <button className="platform-pricing-category" key={category} onClick={() => { setSelectedCategory(category); setSelectedProvider(null); setSelectedModel(null); setPage(0); }}>
          <span className="platform-pricing-category-icon">{category === 'telephony' ? '☎' : category.toUpperCase()}</span>
          <span className="platform-pricing-category-copy"><strong>{serviceName(category)}</strong><small>{categoryRates.length} provider rates · {configured} configured</small></span>
          <span className="platform-pricing-category-arrow" aria-hidden="true">→</span>
        </button>;
      })}
    </section>}
    {!selectedCategory && !pricing.isPending && <Paper className="platform-pricing-panel" elevation={0}>
      <Typography component="h2">Customer pricing by model</Typography>
      <Typography variant="body2" color="text.secondary">
        Set a customer rate for each model and usage unit. STT is priced per audio minute, TTS per 1,000 characters,
        and LLM input and output per 1 million tokens by default. Customer rates can instead use active call seconds or minutes;
        provider costs continue to use provider-metered usage. Telephony stays separate.
      </Typography>
    </Paper>}
    {selectedCategory && <Paper className="platform-pricing-panel" elevation={0}>
      {!selectedProvider && <section className="platform-pricing-categories" aria-label="Providers">{providers.map(provider => <button className="platform-pricing-category" key={provider.provider_id} onClick={() => { setSelectedProvider(provider.provider_id); setSelectedModel(null); }}><span className="platform-pricing-category-copy"><strong>{provider.provider_label}</strong><small>{categoryRows.filter(rate => rate.provider_id === provider.provider_id && (rate.provider_cost || rate.customer_price)).length} configured rates</small></span><span className="platform-pricing-category-arrow">→</span></button>)}</section>}
      {selectedProvider && selectedCategory !== 'telephony' && !selectedModel && <><section className="platform-pricing-categories" aria-label="Models">{models.map(model => <button className="platform-pricing-category" key={model} onClick={() => setSelectedModel(model)}><span className="platform-pricing-category-copy"><strong>{model}</strong><small>{providerRows.filter(rate => rate.model_id === model && (rate.provider_cost || rate.customer_price)).length} configured rates</small></span><span className="platform-pricing-category-arrow">→</span></button>)}</section><Button size="small" onClick={() => { window.location.href = `/platform/${selectedCategory}`; }}>Manage {serviceName(selectedCategory).toLowerCase()} models</Button></>}
      {selectedProvider && (selectedCategory === 'telephony' || selectedModel) && <>
      {pricing.isPending ? <TableLoadingSkeleton columns={7} rows={7} label="Loading provider rates" /> : <>
        <div className="platform-pricing-table-wrap">
          <ResizableTable id="platform-pricing" className="platform-pricing-table" minWidth={1120} columns={[
            { id: 'service', label: 'Service', width: 130, minWidth: 95 },
            { id: 'provider', label: 'Provider', width: 130, minWidth: 100 },
            { id: 'provider-usage-unit', label: 'Provider usage unit', width: 160, minWidth: 125 },
            { id: 'provider-cost', label: `Provider cost (${currency})`, width: 170, minWidth: 135 },
            { id: 'customer-usage-unit', label: 'Customer usage unit', width: 170, minWidth: 135 },
            { id: 'customer-price', label: `Customer usage cost (${currency})`, width: 210, minWidth: 165 },
            { id: 'price-difference', label: `Margin per provider unit (${currency})`, width: 220, minWidth: 175 },
          ]} sort={rateSort.sort} onSort={rateSort.onSort}><tbody>{visibleRows.map(rate => {
              const draft = drafts[rateKey(rate)] || { provider_cost: '', customer_unit: rate.customer_unit || '',
                customer_price: '', first_pulse_seconds: '60', incremental_pulse_seconds: '60' };
              const cost = Number(draft.provider_cost); const price = Number(draft.customer_price);
              const customerPricePerProviderUnit = rate.customer_units_per_provider_unit == null
                ? null : price * rate.customer_units_per_provider_unit;
              const spread = customerPricePerProviderUnit == null ? 'Different usage basis' :
                draft.provider_cost !== '' && draft.customer_price !== '' && Number.isFinite(cost) && Number.isFinite(price)
                  ? `${(customerPricePerProviderUnit - cost >= 0 ? '+' : '')}${(customerPricePerProviderUnit - cost).toFixed(6)} ${currency}` : '—';
              const selectedCustomerUnit = rate.customer_unit_options.find(unit => unit.value === draft.customer_unit);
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
                <td>{rate.category === 'telephony' ? <span>Same as provider unit</span> :
                  <TextField className="platform-price-input" select size="small" label="Customer usage unit"
                    value={draft.customer_unit || rate.customer_unit || ''}
                    onChange={event => update(rate, 'customer_unit', event.target.value)}>
                    {rate.customer_unit_options.map(unit => <MenuItem key={unit.value} value={unit.value}>{unit.label}</MenuItem>)}
                  </TextField>}</td>
                <td><TextField className="platform-price-input" size="small" type="number" inputProps={{ min: 0, step: 'any', 'aria-label': `${rate.provider_label} customer price per ${selectedCustomerUnit?.label || rate.metric_label}` }}
                  value={draft.customer_price} onChange={event => update(rate, 'customer_price', event.target.value)} placeholder="Not set" />
                  {rate.category !== 'telephony' && <div className="platform-customer-unit-caption">per {selectedCustomerUnit?.label.toLowerCase() || rate.customer_unit}</div>}</td>
                <td>{spread}</td>
              </tr>;
            })}</tbody></ResizableTable>
        </div>
        <TablePagination className="table-pagination" component="div" count={rows.length} page={visiblePage}
          rowsPerPage={limit} rowsPerPageOptions={[10, 25, 50]} labelRowsPerPage="Limit:"
          onPageChange={(_, nextPage) => setPage(nextPage)}
          onRowsPerPageChange={event => { setLimit(Number(event.target.value)); setPage(0); }} />
      </>}
      {selectedCategory === 'telephony' && <div className="platform-pricing-note">Set the first and next pulse in seconds (for example 60 / 60 or 60 / 6). Customer-owned carrier accounts are never charged carrier credits.</div>}
      </>}
    </Paper>}
    </div>
  </>;
}

function rateKey(rate: Pick<PlatformPricingRate, 'category' | 'provider_id' | 'model_id' | 'metric'>) {
  return `${rate.category}:${rate.provider_id}:${rate.model_id || ''}:${rate.metric}`;
}

function serviceName(category: PlatformPricingRate['category']) {
  return ({ telephony: 'Telephony', stt: 'Speech to text', tts: 'Text to speech', llm: 'Language model' })[category];
}
