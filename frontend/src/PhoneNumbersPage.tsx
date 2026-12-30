import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Alert, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, Divider, IconButton, Menu as MuiMenu,
  InputAdornment, MenuItem, Paper, Stack, TablePagination, TextField, Typography,
} from '@mui/material';
import { ArrowLeft, Check, Eye, Filter, MoreVertical, Pencil, Phone, Plus, Search, ShieldCheck, Trash2, Workflow } from 'lucide-react';
import {
  AccountSource, api, CallDirection, customerPath, errorMessage, getProviderProfiles, getTelephonyConfig,
  getProviderNumbers, ProviderAccount as Account, ProviderAccountSnapshot, ProviderNumberDetail, ProviderNumbersSnapshot,
  ProviderOption, ProviderProfile, Route, TelephonyNumber as NumberConfig,
} from './api';
import { useToast } from './ToastProvider';
import { usePermissions } from './Permissions';
import { LoadingState } from './LoadingState';
import { ResizableTable } from './ResizableTable';
import { useTableSort } from './tableSorting';
import { TableLoadingSkeleton, TableSkeletonRows } from './TableLoadingSkeleton';
import { DEFAULT_TABLE_PAGE_SIZE } from './pagination';

type Limit = number | string;
type View = 'all' | 'configured' | 'unassigned';
type VobizConnectionResult = { profile: ProviderProfile; fetched_at: string; number_count: number;
  numbers: ProviderNumberDetail[]; account_snapshot: ProviderAccountSnapshot | null;
  account_snapshot_visibility?: 'workspace' | 'platform-managed' };
const providerIssueLabels: Record<string, string> = {
  account_details_unavailable: 'Account profile details are unavailable.',
  concurrency_unavailable: 'Live concurrency is unavailable.',
  balance_unavailable: 'Balance could not be loaded.',
  balance_currency_unavailable: 'The provider did not return a currency for the balance lookup.',
};

function providerAmount(value: number | null | undefined, currency: string | null | undefined) {
  if (value == null) return 'Unavailable';
  if (currency) {
    try { return new Intl.NumberFormat(undefined, { style: 'currency', currency }).format(value); }
    catch { return `${currency} ${value.toLocaleString()}`; }
  }
  return value.toLocaleString();
}

function ProviderMetric({ label, value, note }: { label: string; value: string; note?: string }) {
  return <div className="provider-account-metric">
    <small>{label}</small><strong>{value}</strong>{note && <span>{note}</span>}
  </div>;
}

function limitLabel(value: Limit) {
  return typeof value === 'number' ? String(value) : value[0].toUpperCase() + value.slice(1);
}

function LimitField({ label, value, onChange }: {
  label: string; value: string; onChange: (value: string) => void;
}) {
  return <Stack spacing={1}>
    <TextField select label={label} value={value === 'unlimited' ? 'unlimited' : 'limited'}
      onChange={event => onChange(event.target.value === 'unlimited' ? 'unlimited' : '1')}>
      <MenuItem value="limited">Set a limit</MenuItem>
      <MenuItem value="unlimited">Unlimited</MenuItem>
    </TextField>
    {value !== 'unlimited' && <TextField label={label + ' count'} type="number" value={value}
      onChange={event => onChange(event.target.value)} slotProps={{ htmlInput: { min: 0, step: 1 } }} />}
  </Stack>;
}

function NumberEditor({ item, accounts, initialAccountId, initialNumber, onClose, onSaved }: {
  item: NumberConfig | null; accounts: Account[]; initialAccountId?: string; initialNumber?: string;
  onClose: () => void; onSaved: () => void;
}) {
  const notify = useToast();
  const [account, setAccount] = useState(item?.account_id || initialAccountId || accounts[0]?.id || '');
  const [number, setNumber] = useState(item?.number || initialNumber || '');
  const [direction, setDirection] = useState<CallDirection>(item?.direction || 'both');
  const [limit, setLimit] = useState(String(item?.concurrency ?? '1'));
  const [routeLimit, setRouteLimit] = useState(String(item?.route_concurrency ?? 'unlimited'));
  const validLimit = (value: string) => value === 'unlimited' ||
    (/^\d+$/.test(value) && Number.isSafeInteger(Number(value)));
  const save = useMutation({
    mutationFn: async () => {
      const body = { account_id: account, number: number.trim(), direction,
        concurrency: limit === 'unlimited' ? limit : Number(limit),
        route_concurrency: routeLimit === 'unlimited' ? routeLimit : Number(routeLimit) };
      const path = customerPath + '/telephony-config/numbers';
      return item ? api.put(path + '/' + encodeURIComponent(item.id), body) : api.post(path, body);
    },
    onSuccess: () => { notify(item ? 'Phone number updated.' : 'Phone number added.', 'success'); onSaved(); },
    onError: error => notify(errorMessage(error), 'error'),
  });

  return <Dialog open onClose={save.isPending ? undefined : onClose} fullWidth maxWidth="xs"
    className="form-overlay-dialog">
    <DialogTitle>{item ? 'Edit phone number' : 'Add phone number'}</DialogTitle>
    <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
      <TextField select label="Provider account" value={account} disabled={!!item}
        onChange={event => setAccount(event.target.value)}>
        {accounts.map(value => <MenuItem key={value.id} value={value.id}>{value.provider_label} · {value.id}</MenuItem>)}
      </TextField>
      <TextField label="Phone number" value={number} disabled={!!item?.number}
        onChange={event => setNumber(event.target.value)}
        helperText="Include the country code, for example +14155550100" />
      <TextField select label="Call direction" value={direction}
        onChange={event => setDirection(event.target.value as CallDirection)}>
        <MenuItem value="inbound">Inbound only</MenuItem>
        <MenuItem value="outbound">Outbound only</MenuItem>
        <MenuItem value="both">Inbound and outbound</MenuItem>
      </TextField>
      <LimitField label="Number concurrency" value={limit} onChange={setLimit} />
      <LimitField label="Route concurrency" value={routeLimit} onChange={setRouteLimit} />
      <Typography variant="body2" color="text.secondary">Zero pauses new calls. Existing calls continue.</Typography>
    </Stack></DialogContent>
    <DialogActions><Button onClick={onClose} disabled={save.isPending}>Cancel</Button>
      <Button variant="contained" disabled={save.isPending || !account || !/^\+[1-9]\d{6,14}$/.test(number.trim()) ||
        !validLimit(limit) || !validLimit(routeLimit)} onClick={() => save.mutate()}>
        {save.isPending ? <LoadingState label="Saving…" variant="compact" className="app-loading-button" /> : 'Save number'}
      </Button>
    </DialogActions>
  </Dialog>;
}

type PhoneNumberRow = NumberConfig & {
  isConfigured: boolean;
  providerStatus?: string;
  profileId?: string;
};

export default function PhoneNumbersPage({ routes, createRequest, onCreateHandled }: {
  routes: Route[]; createRequest: number; onCreateHandled: () => void;
}) {
  const query = useQuery({ queryKey: ['telephony-config'], queryFn: getTelephonyConfig });
  const providerQuery = useQuery({ queryKey: ['provider-profiles'], queryFn: getProviderProfiles });
  const client = useQueryClient();
  const notify = useToast();
  const { canWrite } = usePermissions();
  const [editor, setEditor] = useState<NumberConfig | 'new' | null>(null);
  const [newNumberDefaults, setNewNumberDefaults] = useState<{ accountId: string; number: string } | null>(null);
  const [connectionOpen, setConnectionOpen] = useState(false);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [actionsAnchor, setActionsAnchor] = useState<HTMLElement | null>(null);
  const [filterAnchor, setFilterAnchor] = useState<HTMLElement | null>(null);
  const [deleteConfirmOpen, setDeleteConfirmOpen] = useState(false);
  const [connectionStep, setConnectionStep] = useState<'choice' | 'provider'>('choice');
  const [connectionSource, setConnectionSource] = useState<AccountSource>('platform');
  const [connectionProvider, setConnectionProvider] = useState('');
  const [connectionAccount, setConnectionAccount] = useState('');
  const [connectionName, setConnectionName] = useState('Vobiz workspace connection');
  const [vobizAuthId, setVobizAuthId] = useState('');
  const [vobizAuthToken, setVobizAuthToken] = useState('');
  const [providerSearch, setProviderSearch] = useState('');
  const [connectionFilter, setConnectionFilter] = useState('all');
  const [view, setView] = useState<View>('all');
  const [search, setSearch] = useState('');
  const [tablePage, setTablePage] = useState(0);
  const [tableLimit, setTableLimit] = useState(DEFAULT_TABLE_PAGE_SIZE);

  const saved = () => {
    setEditor(null);
    setNewNumberDefaults(null);
    void client.invalidateQueries({ queryKey: ['telephony-config'] });
    void client.invalidateQueries({ queryKey: ['capacity'] });
    void client.invalidateQueries({ queryKey: ['provider-profiles'] });
  };
  const numbers = query.data?.numbers || [];
  const profilesData = providerQuery.data;
  const telephonyProfiles = profilesData?.profiles.filter(profile => profile.kind === 'telephony') || [];
  const selectedProfile = telephonyProfiles.find(profile => profile.id === connectionFilter);
  const selectedAccountSummary = profilesData?.accounts.find(account => account.id === selectedProfile?.account_id);
  const providerNumberQueries = useQueries({ queries: telephonyProfiles.map(profile => ({
    queryKey: ['provider-numbers', profile.id],
    queryFn: () => getProviderNumbers(profile.id),
    enabled: Boolean(profile.account_id),
    staleTime: 2 * 60_000,
    retry: false,
    refetchOnWindowFocus: false,
  })) });
  const providerNumbers = selectedProfile
    ? providerNumberQueries[telephonyProfiles.findIndex(profile => profile.id === selectedProfile.id)]
    : undefined;
  const numberRows = useMemo<PhoneNumberRow[]>(() => {
    const rows: PhoneNumberRow[] = numbers.map(number => ({ ...number, isConfigured: Boolean(number.number) }));
    const configuredKeys = new Set(rows.filter(number => number.number)
      .map(number => `${number.account_id}\u0000${number.number}`));
    telephonyProfiles.forEach((profile, index) => {
      const snapshot = providerNumberQueries[index]?.data;
      if (!profile.account_id || !snapshot) return;
      const accountId = profile.account_id;
      const providerLabel = profilesData?.catalog.find(option => option.id === profile.provider)?.label || profile.provider;
      snapshot.numbers.forEach(providerNumber => {
        const key = `${accountId}\u0000${providerNumber.number}`;
        if (configuredKeys.has(key)) return;
        configuredKeys.add(key);
        rows.push({
          id: `provider:${profile.id}:${providerNumber.id}`,
          account_id: accountId,
          provider: profile.provider,
          provider_label: providerLabel,
          number: providerNumber.number,
          concurrency: '—',
          route_concurrency: '—',
          isConfigured: false,
          providerStatus: providerNumber.status,
          profileId: profile.id,
        });
      });
    });
    return rows;
  }, [numbers, profilesData?.catalog, providerNumberQueries, telephonyProfiles]);
  const connectionNumbers = selectedProfile?.account_id
    ? numberRows.filter(number => number.account_id === selectedProfile.account_id) : numberRows;
  const filtered = useMemo(() => numberRows.filter(number => {
    const matchesView = view === 'all' || (view === 'configured' && number.isConfigured) ||
      (view === 'unassigned' && !number.isConfigured);
    const searchText = `${number.number || ''} ${number.provider_label} ${number.account_id}`.toLowerCase();
    const matchesConnection = !selectedProfile || number.account_id === selectedProfile.account_id;
    return matchesView && matchesConnection && searchText.includes(search.trim().toLowerCase());
  }), [numberRows, search, selectedProfile, view]);
  const numberSort = useTableSort(filtered, (number, column) => {
    const route = routes.find(value => value.number_id === number.id);
    return column === 'number' ? number.number || ''
      : column === 'provider-account' ? `${number.provider_label} ${number.account_id}`
        : column === 'status' ? number.isConfigured ? 'Configured' : number.number ? 'Needs setup' : 'Unassigned'
          : column === 'direction' ? number.direction
            : column === 'channels' ? `${number.concurrency} ${number.route_concurrency}`
              : column === 'available' ? route?.available ?? null : null;
  });
  const lastTablePage = Math.max(0, Math.ceil(filtered.length / tableLimit) - 1);
  const visibleTablePage = Math.min(tablePage, lastTablePage);
  const visibleNumbers = numberSort.rows.slice(visibleTablePage * tableLimit, visibleTablePage * tableLimit + tableLimit);
  const providerInventoryLoading = telephonyProfiles.some((profile, index) =>
    Boolean(profile.account_id && providerNumberQueries[index]?.isFetching));
  useEffect(() => {
    setTablePage(0);
  }, [search, view, selectedProfile?.id]);
  useEffect(() => {
    if (createRequest <= 0 || !query.data) return;
    setConnectionStep('choice');
    setConnectionOpen(true);
    onCreateHandled();
  }, [createRequest, notify, onCreateHandled, query.data]);

  const accounts = query.data?.accounts || [];
  const providerOptions = (providerQuery.data?.catalog || []).filter(option => option.kind === 'telephony')
    .filter(option => option.label.toLowerCase().includes(providerSearch.trim().toLowerCase()))
    .sort((left, right) => Number(Boolean(right.default)) - Number(Boolean(left.default)));
  const selectedProvider = providerQuery.data?.catalog.find(option => option.kind === 'telephony' && option.id === connectionProvider);
  const connectionAccounts = (providerQuery.data?.accounts || []).filter(account =>
    account.provider === connectionProvider && account.source === connectionSource);
  const existingConnection = connectionSource === 'customer' && connectionProvider === 'vobiz' ? undefined
    : providerQuery.data?.profiles.find(profile => profile.kind === 'telephony' &&
      profile.provider === connectionProvider && profile.account_id === connectionAccount &&
      (profile.account_source || 'platform') === connectionSource);
  const connect = useMutation({
    mutationFn: async (): Promise<ProviderProfile | VobizConnectionResult> => {
      if (!selectedProvider) throw new Error('Choose a provider');
      if (connectionSource === 'customer' && selectedProvider.id === 'vobiz') {
        const response = await api.post<VobizConnectionResult>(customerPath + '/provider-profiles/connect-vobiz', {
          label: connectionName.trim(), auth_id: vobizAuthId.trim(), auth_token: vobizAuthToken.trim(),
        });
        return response.data;
      }
      if (!connectionAccount) throw new Error('Choose a configured provider account');
      const label = `${selectedProvider.label} ${connectionSource === 'platform' ? 'platform' : 'workspace'} connection`;
      const response = await api.post<ProviderProfile>(customerPath + '/provider-profiles', {
        label, kind: 'telephony', provider: selectedProvider.id, account_id: connectionAccount,
        account_source: connectionSource, setup: null,
      });
      return response.data;
    },
    onSuccess: result => {
      setConnectionOpen(false);
      setConnectionFilter('all');
      setVobizAuthId(''); setVobizAuthToken('');
      if ('number_count' in result) {
        const snapshot: ProviderNumbersSnapshot = {
          profile_id: result.profile.id, provider: result.profile.provider,
          account_id: result.profile.account_id || '', fetched_at: result.fetched_at,
          numbers: result.numbers, account_snapshot: result.account_snapshot,
          account_snapshot_visibility: result.account_snapshot_visibility || 'workspace',
        };
        client.setQueryData(['provider-numbers', result.profile.id], snapshot);
        setConnectionFilter(result.profile.id);
        setDetailsOpen(true);
        notify(`Vobiz connected. Fetched ${result.number_count} provider number${result.number_count === 1 ? '' : 's'}.`, 'success');
      } else {
        setConnectionFilter(result.id);
        setDetailsOpen(true);
        notify('Telephony connection added.', 'success');
      }
      void client.invalidateQueries({ queryKey: ['provider-profiles'] });
      void client.invalidateQueries({ queryKey: ['telephony-config'] });
      void client.invalidateQueries({ queryKey: ['capacity'] });
    },
    onError: error => notify(errorMessage(error), 'error'),
  });
  const deleteConnection = useMutation({
    mutationFn: async (profileId: string) => api.delete(
      `${customerPath}/provider-profiles/${encodeURIComponent(profileId)}`),
    onSuccess: (_, profileId) => {
      client.removeQueries({ queryKey: ['provider-numbers', profileId] });
      setDeleteConfirmOpen(false);
      setDetailsOpen(false);
      setConnectionFilter('all');
      notify('Connection deleted.', 'success');
      void client.invalidateQueries({ queryKey: ['provider-profiles'] });
      void client.invalidateQueries({ queryKey: ['telephony-config'] });
      void client.invalidateQueries({ queryKey: ['capacity'] });
      void client.invalidateQueries({ queryKey: ['usage-pricing'] });
      void client.invalidateQueries({ queryKey: ['agents'] });
    },
    onError: error => notify(errorMessage(error), 'error'),
  });

  if (query.isPending) return <div className="phone-numbers-page"><Paper className="phone-number-table-panel table-panel" elevation={0}>
    <TableLoadingSkeleton columns={7} rows={7} label="Loading phone numbers" />
  </Paper></div>;
  if (query.isError || !query.data) return <div className="phone-numbers-page">
    <Typography color="text.secondary">Phone number settings are unavailable. Check the notification and refresh.</Typography>
  </div>;

  const directionLabel = (direction?: CallDirection) => !direction ? 'Not configured'
    : direction === 'inbound' ? 'Inbound only'
    : direction === 'outbound' ? 'Outbound only' : 'Inbound and outbound';

  function startConnection(source: AccountSource) {
    const preferred = profilesData?.catalog.find(option => option.kind === 'telephony' && option.default);
    const defaultProvider = preferred || profilesData?.catalog.find(option => option.kind === 'telephony' && option.available);
    const defaultAccount = defaultProvider && profilesData?.accounts.find(value =>
      value.provider === defaultProvider.id && value.source === source);
    setConnectionSource(source); setConnectionStep('provider'); setConnectionProvider(defaultProvider?.id || '');
    setConnectionAccount(defaultAccount?.id || '');
    setConnectionName(`${defaultProvider?.label || 'Vobiz'} ${source === 'platform' ? 'platform' : 'workspace'} connection`);
    setVobizAuthId(''); setVobizAuthToken(''); setProviderSearch(''); connect.reset();
  }
  function chooseProvider(option: ProviderOption) {
    if (!option.available) return;
    setConnectionProvider(option.id);
    if (connectionSource === 'customer' && option.id === 'vobiz') {
      setConnectionAccount('');
      return;
    }
    const account = (profilesData?.accounts || []).find(value => value.provider === option.id && value.source === connectionSource);
    setConnectionAccount(account?.id || '');
  }
  function addNumber() {
    if (accounts.length) { setNewNumberDefaults(null); setEditor('new'); }
    else { setConnectionStep('choice'); setConnectionOpen(true); }
  }
  function closeConnection() {
    setConnectionOpen(false);
    setVobizAuthId(''); setVobizAuthToken('');
    connect.reset();
  }

  return <div className="phone-numbers-page">
    <Paper className="phone-number-table-panel table-panel" elevation={0}>
      <div className="phone-number-controls">
        <div className="phone-number-controls-title"><span className="eyebrow">Phone number connection</span>
          <Typography component="h2">{selectedProfile?.label || 'All connections'}</Typography></div>
        <TextField className="phone-number-search" size="small" placeholder="Search by number or provider"
          value={search} onChange={event => setSearch(event.target.value)}
          slotProps={{ input: { startAdornment: <InputAdornment position="start"><Search size={17} /></InputAdornment> } }} />
        <IconButton className={'phone-number-filter ' + (view !== 'all' || connectionFilter !== 'all' ? 'active' : '')}
          aria-label="Filter phone numbers" title="Filter phone numbers" onClick={event => setFilterAnchor(event.currentTarget)}>
          <Filter size={18} />
        </IconButton>
        <div id="phone-number-column-picker" className="phone-number-columns" />
        <IconButton className="phone-number-more" aria-label="Phone number options" title="Phone number options"
          onClick={event => setActionsAnchor(event.currentTarget)}><MoreVertical size={19} /></IconButton>
        <MuiMenu className="phone-number-filter-menu" anchorEl={filterAnchor} open={Boolean(filterAnchor)} onClose={() => setFilterAnchor(null)}>
          <MenuItem disabled><Typography variant="caption">Connection</Typography></MenuItem>
          <MenuItem selected={connectionFilter === 'all'} onClick={() => { setConnectionFilter('all'); setFilterAnchor(null); }}>
            All connections {connectionFilter === 'all' && <Check className="phone-filter-check" size={15} />}
          </MenuItem>
          {telephonyProfiles.map(profile => <MenuItem key={profile.id} selected={connectionFilter === profile.id}
            onClick={() => { setConnectionFilter(profile.id); setFilterAnchor(null); }}>
            {profile.label} {connectionFilter === profile.id && <Check className="phone-filter-check" size={15} />}
          </MenuItem>)}
          <Divider />
          <MenuItem disabled><Typography variant="caption">Number status</Typography></MenuItem>
          {([['all', 'All numbers'], ['configured', 'Configured'], ['unassigned', 'Unassigned']] as const).map(([value, label]) =>
            <MenuItem key={value} selected={view === value} onClick={() => { setView(value); setFilterAnchor(null); }}>
              {label} {view === value && <Check className="phone-filter-check" size={15} />}
            </MenuItem>)}
        </MuiMenu>
        <MuiMenu anchorEl={actionsAnchor} open={Boolean(actionsAnchor)} onClose={() => setActionsAnchor(null)}>
          <MenuItem disabled={!telephonyProfiles.length} onClick={() => { setActionsAnchor(null); setDetailsOpen(true); }}>
            {selectedProfile ? 'View connection details' : 'View connections'}
          </MenuItem>
          <MenuItem disabled={!canWrite} onClick={() => { setActionsAnchor(null); addNumber(); }}>Add phone number</MenuItem>
        </MuiMenu>
      </div>
      {query.data.accounts.length === 0 && <Alert severity="info" sx={{ mb: 1.5 }}>
        Connect a telephony provider before adding phone numbers.
      </Alert>}
      <div className="table-frame table-frame-data phone-number-table-frame">
        <div className="phone-number-table-scroll" aria-busy={providerInventoryLoading}>
          <ResizableTable id="phone-numbers" className="phone-number-table" minWidth={880} columnPickerTargetId="phone-number-column-picker" columns={[
            { id: 'number', label: 'Number', width: 140, minWidth: 110 },
            { id: 'provider-account', label: 'Provider account', width: 150, minWidth: 120 },
            { id: 'status', label: 'Status', width: 110, minWidth: 80 },
            { id: 'direction', label: 'Call direction', width: 145, minWidth: 110 },
            { id: 'channels', label: 'Channels', width: 180, minWidth: 120 },
            { id: 'available', label: 'Available', width: 90, minWidth: 70 },
            { id: 'actions', label: <span className="sr-only">Actions</span>, width: 65, minWidth: 48, sortable: false },
          ]} sort={numberSort.sort} onSort={numberSort.onSort}><tbody>{visibleNumbers.map(number => {
            const route = routes.find(value => value.number_id === number.id);
            const configured = number.isConfigured;
            return <tr key={number.id}>
              <td><strong className="phone-number-value">{number.number || 'Unassigned number'}</strong></td>
              <td><span>{number.provider_label}</span><small className="phone-number-account">{number.account_id}</small></td>
              <td><Chip size="small" className={configured ? 'phone-number-status configured' : 'phone-number-status unassigned'}
                label={configured ? 'Configured' : number.number ? 'Needs setup' : 'Unassigned'} />
                {!configured && number.providerStatus && <small className="phone-number-account">Provider: {number.providerStatus}</small>}
              </td>
              <td>{directionLabel(number.direction)}</td>
              <td>{number.profileId ? '—' : `${limitLabel(number.concurrency)} number · ${limitLabel(number.route_concurrency)} route`}</td>
              <td>{route ? route.available : '—'}</td>
              <td>{configured || !number.profileId ? <IconButton size="small" disabled={!canWrite} aria-label={`Edit ${number.number || 'unassigned number'}`}
                title="Edit phone number" onClick={() => setEditor(number)}><Pencil size={16} /></IconButton>
                : number.number && <Button size="small" disabled={!canWrite} onClick={() => {
                  setNewNumberDefaults({ accountId: number.account_id, number: number.number! });
                  setEditor('new');
                }}>Configure</Button>}</td>
            </tr>;
          })}{providerInventoryLoading && <TableSkeletonRows columns={7} rows={visibleNumbers.length ? 2 : 4} />}</tbody></ResizableTable>
        {filtered.length === 0 && !providerInventoryLoading && <div className="phone-number-empty">
          <span className="phone-number-empty-icon"><Phone size={20} /></span>
          <Typography fontWeight={650}>{connectionNumbers.length ? 'No matching phone numbers' :
            providerNumberQueries.some(result => result.isError) ? 'Provider numbers could not be loaded' : 'No phone numbers yet'}</Typography>
          <Typography variant="body2" color="text.secondary">{connectionNumbers.length
            ? 'Change the filter or search text to see other numbers.'
            : providerNumberQueries.some(result => result.isError) ? 'Retry the connection to load purchased numbers.'
              : accounts.length ? 'Add a number to configure its direction and concurrency.' : 'Add a telephony provider first.'}</Typography>
          {canWrite && connectionNumbers.length === 0 && accounts.length > 0 && <Button startIcon={<Plus size={16} />} onClick={() => setEditor('new')}>Add number</Button>}
        </div>}
        </div>
        <TablePagination className="table-pagination" component="div" count={filtered.length} page={visibleTablePage}
          rowsPerPage={tableLimit} rowsPerPageOptions={[10, 25, 50, 100]} labelRowsPerPage="Limit:"
          onPageChange={(_, nextPage) => setTablePage(nextPage)}
          onRowsPerPageChange={event => { setTableLimit(Number(event.target.value)); setTablePage(0); }} />
      </div>
    </Paper>
    <Dialog open={connectionOpen} onClose={() => !connect.isPending && closeConnection()} fullWidth maxWidth="lg"
      className="form-overlay-dialog phone-connection-dialog">
      <DialogTitle className="phone-connect-dialog-title">
        <div><span className="phone-connect-eyebrow">PHONE NUMBERS</span>
          <strong>{connectionStep === 'choice' ? 'Add a connection' : 'Connect a provider'}</strong></div>
        <IconButton aria-label="Close connection dialog" onClick={closeConnection} disabled={connect.isPending}><span aria-hidden="true">×</span></IconButton>
      </DialogTitle>
      <DialogContent>
        <Typography className="phone-connection-subtitle" variant="body1">
          {connectionStep === 'choice' ? 'Choose how you want to connect phone numbers to ChiefVoice.'
            : connectionSource === 'customer' && connectionProvider === 'vobiz'
              ? 'Enter your Vobiz credentials to verify the account and fetch its phone number inventory.'
              : 'Select a telephony provider and an account available in this workspace.'}
        </Typography>
        {connectionStep === 'choice' ? <div className="phone-connect-options">
          <button type="button" className="phone-connect-option" disabled aria-disabled="true">
            <span className="phone-connect-icon managed"><ShieldCheck size={24} /></span>
            <strong>Use a platform account</strong>
            <span>Connect a provider account managed by ChiefVoice. The account’s available numbers and concurrency plan will be shown after connection.</span>
            <small className="phone-connect-coming-soon">Coming soon</small>
          </button>
          <button type="button" className="phone-connect-option" onClick={() => startConnection('customer')}>
            <span className="phone-connect-icon custom"><Workflow size={24} /></span>
            <strong>Bring your own telephony</strong>
            <span>Connect your existing provider account and keep its phone numbers and plan.</span>
            <small><Check size={15} /> Choose from supported providers</small>
          </button>
        </div> : <div className="phone-connect-provider-step">
          <Button className="phone-connect-back" size="small" startIcon={<ArrowLeft size={15} />}
            onClick={() => { setConnectionStep('choice'); setVobizAuthId(''); setVobizAuthToken(''); connect.reset(); }}>Back to connection type</Button>
          <div className="phone-connect-stepper" aria-label="Connection setup progress">
            <div className="is-done"><span>✓</span><strong>Connection type</strong></div><i />
            <div className="is-active"><span>2</span><strong>Provider & account</strong></div><i />
            <div><span>3</span><strong>Verify & connect</strong></div>
          </div>
          <div className="phone-connect-setup-grid">
            <section className="phone-connect-section phone-connect-directory">
              <div className="phone-connect-section-heading"><div><Typography variant="subtitle1" fontWeight={700}>Choose a provider</Typography>
                <Typography variant="body2" color="text.secondary">Provider choices come from your platform catalog.</Typography></div>
                <Chip size="small" label={`${providerQuery.data?.catalog.filter(option => option.kind === 'telephony').length || 0} in catalog`} /></div>
              <TextField fullWidth size="small" label="Search providers" placeholder="Search by provider name"
                value={providerSearch} onChange={event => setProviderSearch(event.target.value)}
                slotProps={{ input: { startAdornment: <InputAdornment position="start"><Search size={17} /></InputAdornment> } }} />
              {providerQuery.isPending ? <LoadingState label="Loading providers…" variant="inline" />
                : providerQuery.isError ? <Typography variant="body2" color="text.secondary">Provider choices are unavailable. Check the notification and refresh.</Typography>
                  : <div className="phone-connect-provider-list">
                    {providerOptions.map(option => <button type="button" key={option.id}
                      className={'phone-connect-provider ' + (connectionProvider === option.id ? 'selected' : '')}
                      disabled={!option.available} onClick={() => chooseProvider(option)}>
                      <span className="phone-provider-mark"><Phone size={18} /></span>
                      <span><strong>{option.label}{option.default && <Chip size="small" label="Default" />}</strong>
                        <small>{option.available ? 'Available for this workspace' : 'Coming soon'}</small></span>
                      {connectionProvider === option.id && <Check size={18} />}
                    </button>)}
                    {providerOptions.length === 0 && <Typography variant="body2" color="text.secondary">No matching providers.</Typography>}
                  </div>}
            </section>
            <section className="phone-connect-section phone-connect-account">
              <div className="phone-connect-section-heading"><div><Typography variant="subtitle1" fontWeight={700}>Connection details</Typography>
                <Typography variant="body2" color="text.secondary">Choose an existing account or enter provider credentials.</Typography></div></div>
              {!selectedProvider ? <div className="phone-connect-account-empty"><span className="phone-connect-icon"><Phone size={20} /></span>
                <Typography variant="body2" color="text.secondary">Select a provider to continue.</Typography></div>
                : connectionSource === 'customer' && selectedProvider.id === 'vobiz' ? <>
                  {existingConnection ? <Alert severity="success">This provider account is already connected as “{existingConnection.label}”.</Alert> : <>
                    <TextField fullWidth size="small" label="Connection name" value={connectionName}
                      onChange={event => setConnectionName(event.target.value)} />
                    <TextField fullWidth size="small" label="Account ID" autoComplete="off" value={vobizAuthId}
                      onChange={event => setVobizAuthId(event.target.value)} />
                    <TextField fullWidth size="small" label="Auth token" type="password" autoComplete="new-password"
                      value={vobizAuthToken} onChange={event => setVobizAuthToken(event.target.value)} />
                    <div className="phone-connect-security"><ShieldCheck size={17} /><span>Credentials are encrypted at rest and used only to connect this provider account.</span></div>
                  </>}
                </> : <>
                  {connectionAccounts.length ? <TextField select fullWidth label="Select an account" value={connectionAccount}
                    onChange={event => setConnectionAccount(event.target.value)}>
                    {connectionAccounts.map(account => <MenuItem key={account.id} value={account.id}>
                      {account.id} · {account.limit} concurrent calls
                    </MenuItem>)}
                  </TextField> : <Alert severity="info">
                    No {connectionSource === 'platform' ? 'platform-managed' : 'customer'} {selectedProvider.label} account is configured for this workspace.
                  </Alert>}
                </>}
              {existingConnection && !(connectionSource === 'customer' && selectedProvider?.id === 'vobiz') &&
                <Alert severity="success">This account is already connected as “{existingConnection.label}”.</Alert>}
            </section>
          </div>
        </div>}
      </DialogContent>
      {connectionStep === 'provider' && <DialogActions>
        <Button onClick={closeConnection} disabled={connect.isPending}>Cancel</Button>
        {existingConnection ? <Button variant="contained" onClick={closeConnection}>Done</Button>
          : <Button variant="contained" disabled={!selectedProvider?.available ||
              (connectionSource === 'customer' && selectedProvider?.id === 'vobiz'
                ? !connectionName.trim() || !vobizAuthId.trim() || !vobizAuthToken.trim()
                : !connectionAccount) || connect.isPending}
              onClick={() => connect.mutate()}>{connect.isPending ? <LoadingState label="Connecting…" variant="compact" className="app-loading-button" /> : 'Connect'}</Button>}
      </DialogActions>}
    </Dialog>
    <Dialog open={detailsOpen} onClose={() => setDetailsOpen(false)} fullWidth maxWidth="sm">
      <DialogTitle>{selectedProfile ? 'Connection details' : 'Telephony connections'}</DialogTitle>
      <DialogContent>
        {!selectedProfile && <Stack spacing={1.5} sx={{ pt: 0.5 }}>
          <Typography variant="body2" color="text.secondary">Choose a saved connection to view its provider details and phone inventory.</Typography>
          {telephonyProfiles.map((profile, index) => {
            const account = profilesData?.accounts.find(value => value.id === profile.account_id);
            const inventory = providerNumberQueries[index];
            const providerLabel = profilesData?.catalog.find(option => option.id === profile.provider)?.label || profile.provider;
            return <Paper key={profile.id} variant="outlined" sx={{ p: 1.75, borderColor: 'divider' }}>
              <Stack direction="row" spacing={2} alignItems="center" justifyContent="space-between">
                <div>
                  <Typography fontWeight={650}>{profile.label}</Typography>
                  <Typography variant="body2" color="text.secondary">
                    {providerLabel} · {profile.account_id || 'No provider account'}
                  </Typography>
                  <Typography variant="caption" color="text.secondary">
                    {inventory?.data ? `${inventory.data.numbers.length} provider numbers`
                      : inventory?.isError ? 'Phone inventory unavailable' : <LoadingState label="Loading phone inventory…" variant="compact" />}
                    {account ? ` · ${account.limit} concurrent calls` : ''}
                  </Typography>
                </div>
                <Button size="small" startIcon={<Eye size={14} />} onClick={() => setConnectionFilter(profile.id)}>
                  View
                </Button>
              </Stack>
            </Paper>;
          })}
        </Stack>}
        {selectedProfile && <div className="phone-connection-details">
          <div><small>Provider</small><strong>{profilesData?.catalog.find(option => option.id === selectedProfile.provider)?.label || selectedProfile.provider}</strong></div>
          <div><small>Connection type</small><strong>{(selectedProfile.account_source || 'platform') === 'platform' ? 'Platform account' : 'Your account'}</strong></div>
          <div><small>Provider account</small><strong>{selectedAccountSummary?.id || 'Not linked'}</strong></div>
          <div><small>Concurrency plan</small><strong>{selectedAccountSummary?.limit ?? 'Unavailable'}</strong></div>
          <div><small>Phone numbers</small><strong>{selectedAccountSummary?.numbers.length ?? 0}</strong></div>
        </div>}
        {selectedProfile && providerNumbers && <section className="provider-number-inventory">
          <div className="provider-number-inventory-heading">
            <Typography fontWeight={650}>Provider number inventory</Typography>
            <Button size="small" variant="outlined" disabled={providerNumbers.isFetching}
              onClick={() => void providerNumbers.refetch()}>
              {providerNumbers.isFetching ? <LoadingState label="Fetching…" variant="compact" className="app-loading-button" /> : providerNumbers.data ? 'Refresh' : 'Fetch numbers'}
            </Button>
          </div>
          {providerNumbers.data && <>
            {providerNumbers.data.account_snapshot_visibility !== 'platform-managed' && <section className="provider-account-snapshot">
              <div className="provider-number-inventory-heading">
                <Typography fontWeight={650}>Account usage and balance</Typography>
                <Typography variant="caption" color="text.secondary">
                  {providerNumbers.data.account_snapshot?.status || 'Provider details'}
                </Typography>
              </div>
              {providerNumbers.data.account_snapshot ? <>
                <div className="provider-account-metrics">
                  <ProviderMetric label="Live concurrency"
                    value={providerNumbers.data.account_snapshot.concurrency?.active_calls == null
                      || providerNumbers.data.account_snapshot.concurrency.max_calls == null
                      ? 'Unavailable'
                      : `${providerNumbers.data.account_snapshot.concurrency.active_calls} / ${providerNumbers.data.account_snapshot.concurrency.max_calls}`}
                    note={providerNumbers.data.account_snapshot.concurrency?.utilization_pct == null ? 'Current / maximum calls'
                      : `${providerNumbers.data.account_snapshot.concurrency.utilization_pct}% in use`} />
                  <ProviderMetric label="CPS limit"
                    value={providerNumbers.data.account_snapshot.concurrency?.calls_per_second == null
                      ? 'Unavailable' : `${providerNumbers.data.account_snapshot.concurrency.calls_per_second} calls/s`}
                    note="Calls per second" />
                  <ProviderMetric label="Account balance"
                    value={providerAmount(providerNumbers.data.account_snapshot.balance?.balance,
                      providerNumbers.data.account_snapshot.balance?.currency || providerNumbers.data.account_snapshot.currency)}
                    note={providerNumbers.data.account_snapshot.balance?.low_balance_threshold == null
                      ? providerNumbers.data.account_snapshot.balance?.status || 'Provider reported'
                      : `Low balance alert ${providerAmount(
                        providerNumbers.data.account_snapshot.balance.low_balance_threshold,
                        providerNumbers.data.account_snapshot.balance.currency)}`} />
                  <ProviderMetric label="Available balance"
                    value={providerAmount(providerNumbers.data.account_snapshot.balance?.available_balance,
                      providerNumbers.data.account_snapshot.balance?.currency || providerNumbers.data.account_snapshot.currency)}
                    note={providerNumbers.data.account_snapshot.balance?.reserved_amount == null ? undefined
                      : `Reserved ${providerAmount(providerNumbers.data.account_snapshot.balance.reserved_amount,
                        providerNumbers.data.account_snapshot.balance.currency)}`} />
                  <ProviderMetric label="Credit limit"
                    value={providerAmount(providerNumbers.data.account_snapshot.balance?.credit_limit,
                      providerNumbers.data.account_snapshot.balance?.currency || providerNumbers.data.account_snapshot.currency)}
                    note={providerNumbers.data.account_snapshot.balance?.credit_limit_type || undefined} />
                  <ProviderMetric label="Promotional balance"
                    value={providerAmount(providerNumbers.data.account_snapshot.balance?.promotional_balance,
                      providerNumbers.data.account_snapshot.balance?.currency || providerNumbers.data.account_snapshot.currency)}
                    note={providerNumbers.data.account_snapshot.balance?.promotional_reserved_amount == null ? undefined
                      : `Reserved ${providerAmount(providerNumbers.data.account_snapshot.balance.promotional_reserved_amount,
                        providerNumbers.data.account_snapshot.balance.currency)}`} />
                </div>
                {(providerNumbers.data.account_snapshot.account_type || providerNumbers.data.account_snapshot.country
                  || providerNumbers.data.account_snapshot.balance?.is_postpaid != null) && <div className="provider-account-meta">
                  {providerNumbers.data.account_snapshot.account_type && <span>Account type: {providerNumbers.data.account_snapshot.account_type}</span>}
                  {providerNumbers.data.account_snapshot.country && <span>Country: {providerNumbers.data.account_snapshot.country}</span>}
                  {providerNumbers.data.account_snapshot.balance?.is_postpaid != null &&
                    <span>{providerNumbers.data.account_snapshot.balance.is_postpaid ? 'Postpaid' : 'Prepaid'}</span>}
                  {providerNumbers.data.account_snapshot.is_trial && <span>Trial account</span>}
                </div>}
                {providerNumbers.data.account_snapshot.issues.length > 0 && <Alert severity="info">
                  {providerNumbers.data.account_snapshot.issues.map(issue =>
                    providerIssueLabels[issue] || 'Some provider account details are unavailable.').join(' ')}
                </Alert>}
              </> : <Typography variant="body2" color="text.secondary">
                Account balance and concurrency are not available for this provider connection.
              </Typography>}
            </section>}
            {!providerNumbers.data.numbers.length ? <Typography variant="body2" color="text.secondary">
              No provider numbers are available for this connection.
            </Typography> : <div className="provider-number-inventory-list">
              {providerNumbers.data.numbers.map(number => <div key={number.id} className="provider-number-inventory-item">
                <div><strong>{number.number}</strong><small>{number.status}{number.capabilities.length ? ` · ${number.capabilities.join(', ')}` : ''}</small></div>
                <div className="provider-number-fees">
                  {number.setup_cost !== null && <small>Setup: {number.currency || ''} {number.setup_cost}</small>}
                  {number.monthly_cost !== null && <small>Monthly: {number.currency || ''} {number.monthly_cost}</small>}
                </div>
                {canWrite && number.status === 'active' && selectedProfile?.account_id &&
                  !numbers.some(configured => configured.account_id === selectedProfile.account_id && configured.number === number.number) &&
                  <Button size="small" startIcon={<Plus size={14} />} onClick={() => {
                    setNewNumberDefaults({ accountId: selectedProfile.account_id!, number: number.number });
                    setDetailsOpen(false); setEditor('new');
                  }}>Configure</Button>}
              </div>)}
            </div>}
            <Typography className="provider-number-fetched-at" variant="caption">
              Updated {new Date(providerNumbers.data.fetched_at).toLocaleString()}
            </Typography>
          </>}
        </section>}
      </DialogContent>
      <DialogActions>
        {selectedProfile && canWrite && <Button color="error" startIcon={<Trash2 size={16} />}
          disabled={deleteConnection.isPending} onClick={() => setDeleteConfirmOpen(true)}>Delete connection</Button>}
        <Button onClick={() => setDetailsOpen(false)}>Close</Button>
      </DialogActions>
    </Dialog>
    <Dialog open={deleteConfirmOpen} onClose={() => !deleteConnection.isPending && setDeleteConfirmOpen(false)}
      fullWidth maxWidth="xs">
      <DialogTitle>Delete connection?</DialogTitle>
      <DialogContent>
        <Typography variant="body2" color="text.secondary">
          Delete “{selectedProfile?.label}” and remove its saved credentials? Workspace phone number settings and usage rates for this account will also be removed. Historical call records remain available.
        </Typography>
      </DialogContent>
      <DialogActions>
        <Button disabled={deleteConnection.isPending} onClick={() => setDeleteConfirmOpen(false)}>Cancel</Button>
        <Button color="error" variant="contained" disabled={!selectedProfile || deleteConnection.isPending}
          onClick={() => selectedProfile && deleteConnection.mutate(selectedProfile.id)}>
          {deleteConnection.isPending ? <LoadingState label="Deleting…" variant="compact" className="app-loading-button" /> : 'Delete connection'}
        </Button>
      </DialogActions>
    </Dialog>
    {editor && <NumberEditor key={editor === 'new' ? `new:${newNumberDefaults?.accountId || ''}:${newNumberDefaults?.number || ''}` : editor.id}
      item={editor === 'new' ? null : editor} accounts={accounts} initialAccountId={newNumberDefaults?.accountId}
      initialNumber={newNumberDefaults?.number} onClose={() => { setEditor(null); setNewNumberDefaults(null); }} onSaved={saved} />}
  </div>;
}
