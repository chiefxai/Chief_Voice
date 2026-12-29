import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Alert, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, Paper, Stack, TextField, Typography } from '@mui/material';
import { Eye, Info, Radio, ShieldCheck, Trash2, Wifi, X } from 'lucide-react';
import { api, customerPath, errorMessage, getProviderProfiles, ProviderProfile } from './api';
import { useToast } from './ToastProvider';
import { usePermissions } from './Permissions';
import { LoadingState } from './LoadingState';
import { ResourceGridSkeleton } from './ResourceGridSkeleton';
import TruncatedCardTitle from './TruncatedCardTitle';
import { useNavigate } from 'react-router-dom';

export default function WebSocketPage({ pageMode = 'list' }: { pageMode?: 'list' | 'create' }) {
  const query = useQuery({ queryKey: ['provider-profiles'], queryFn: getProviderProfiles });
  const client = useQueryClient();
  const notify = useToast();
  const navigate = useNavigate();
  const { canWrite } = usePermissions();
  const [label, setLabel] = useState('');
  const [details, setDetails] = useState<ProviderProfile | null>(null);
  const [allowedDomains, setAllowedDomains] = useState<string[]>([]);
  const [allowedIps, setAllowedIps] = useState<string[]>([]);
  const [removing, setRemoving] = useState<ProviderProfile | null>(null);

  const create = useMutation({
    mutationFn: async () => {
      const option = query.data?.catalog.find(value => value.kind === 'web' && value.available);
      if (!option) throw new Error('The WebSocket provider is unavailable');
      return api.post(customerPath + '/provider-profiles', {
        label: label.trim(), kind: 'web', provider: option.id, account_id: null, account_source: null, setup: null,
        security: { allowed_domains: allowedDomains, allowed_ips: allowedIps },
      });
    },
    onSuccess: () => {
      notify('WebSocket connection added.', 'success');
      void client.invalidateQueries({ queryKey: ['provider-profiles'] });
      navigate('/websocket');
    },
    onError: error => notify(errorMessage(error), 'error'),
  });
  useEffect(() => {
    if (pageMode === 'create') {
      setLabel(''); setAllowedDomains([]); setAllowedIps([]); create.reset();
    }
  }, [pageMode]);
  const remove = useMutation({
    mutationFn: async (profileId: string) => api.delete(customerPath + '/provider-profiles/' + profileId),
    onSuccess: () => {
      setRemoving(null); notify('WebSocket connection removed.', 'success');
      void client.invalidateQueries({ queryKey: ['provider-profiles'] });
    },
    onError: error => notify(errorMessage(error), 'error'),
  });
  const saveSecurity = useMutation({
    mutationFn: async () => {
      if (!details) throw new Error('Select a WebSocket connection first');
      return (await api.patch<{ profile_id: string; security: { allowed_domains: string[]; allowed_ips: string[] } }>(
        `${customerPath}/provider-profiles/${encodeURIComponent(details.id)}/security`, {
          allowed_domains: allowedDomains, allowed_ips: allowedIps,
        })).data;
    },
    onSuccess: result => {
      setDetails(current => current ? { ...current, security: result.security } : current);
      notify('WebSocket security settings saved.', 'success');
      void client.invalidateQueries({ queryKey: ['provider-profiles'] });
    },
    onError: error => notify(errorMessage(error), 'error'),
  });

  function openDetails(profile: ProviderProfile) {
    setDetails(profile);
    setAllowedDomains(profile.security?.allowed_domains || []);
    setAllowedIps(profile.security?.allowed_ips || []);
    saveSecurity.reset();
  }

  if (query.isPending) return <ResourceGridSkeleton className="provider-card-grid" label="Loading WebSocket connections" />;
  if (query.isError) return <Typography color="text.secondary">WebSocket connections are unavailable. Check the notification and refresh.</Typography>;
  const profiles = query.data.profiles.filter(profile => profile.kind === 'web');
  const providerName = (profile: ProviderProfile) => query.data.catalog.find(option =>
    option.kind === 'web' && option.id === profile.provider)?.label || profile.provider;

  if (pageMode === 'create') {
    if (!canWrite) return <Alert severity="warning" action={<Button onClick={() => navigate('/websocket')}>Back to WebSocket</Button>}>
      You don’t have permission to create WebSocket connections in this workspace.
    </Alert>;
    return <>
      <Dialog open fullWidth maxWidth="md" className="form-overlay-dialog websocket-create-dialog"
        onClose={() => navigate('/websocket')}>
      <DialogTitle className="form-overlay-title websocket-create-dialog-title">
        <div><Typography component="h2" variant="subtitle1">Add WebSocket connection</Typography>
          <Typography variant="body2">Create a secure connection for browser and mobile clients.</Typography></div>
        <IconButton aria-label="Close WebSocket form" onClick={() => navigate('/websocket')}><X size={18} /></IconButton>
      </DialogTitle>
      <DialogContent dividers className="websocket-create-dialog-content">
      <div className="websocket-create-page">
      <Paper className="websocket-create-form-card" elevation={0}>
        <section className="websocket-create-details-section">
          <div className="websocket-form-section-heading"><span className="websocket-form-section-icon"><Wifi size={18} /></span>
            <Typography component="h3" variant="subtitle1" fontWeight={700}>Connection details</Typography></div>
          <div className="websocket-create-details-grid">
            <TextField label="Connection name" value={label} onChange={event => setLabel(event.target.value)}
              placeholder="e.g. Customer web app" slotProps={{ htmlInput: { maxLength: 100 } }} autoFocus />
            <div className="websocket-create-summary"><Wifi size={19} /><span><strong>WebSocket</strong><small>Direct client audio</small></span></div>
          </div>
        </section>
        <section className="websocket-create-access-section">
          <div className="websocket-form-section-heading"><span className="websocket-form-section-icon"><ShieldCheck size={18} /></span>
            <div><Typography component="h3" variant="subtitle1" fontWeight={700}>Access rules</Typography>
              <Typography variant="body2" color="text.secondary">Limit which websites and networks can connect. Leave a field empty to allow any.</Typography></div></div>
          <div className="websocket-allowlist-grid">
            <AllowlistChipInput label="Allowed domains" values={allowedDomains} onChange={setAllowedDomains}
              placeholder="Add domain and press Enter" helperText="One hostname per chip. Wildcards apply to subdomains." />
            <AllowlistChipInput label="Allowed IP addresses" values={allowedIps} onChange={setAllowedIps}
              placeholder="Add IP or CIDR and press Enter" helperText="One IPv4 or IPv6 address/CIDR per chip." />
          </div>
        </section>
      </Paper>
      </div>
      </DialogContent>
      <DialogActions className="websocket-create-dialog-actions">
        <div className="websocket-create-rule-note"><Info size={17} />
          <span>Requests must match every rule you configure.</span></div>
        <div className="websocket-create-actions"><Button variant="outlined" onClick={() => navigate('/websocket')}>Cancel</Button>
          <Button variant="contained" disabled={!label.trim() || create.isPending} onClick={() => create.mutate()}>
            {create.isPending ? <LoadingState label="Adding…" variant="compact" className="app-loading-button" /> : 'Create connection'}
          </Button></div>
      </DialogActions>
      </Dialog>
    </>;
  }

  return <div className="resource-page websocket-page">
    <div className="resource-card-grid provider-card-grid">
      {profiles.map(profile => <Paper className="resource-card provider-card websocket-card" key={profile.id} elevation={0}>
        <div className="provider-card-heading"><span className="setting-icon"><Wifi size={20} /></span>
          <span className="websocket-status"><i /> Configured</span></div>
        <div className="provider-card-name"><TruncatedCardTitle>{profile.label}</TruncatedCardTitle><span>{providerName(profile)}</span></div>
        <div className="provider-card-facts">
          <div><small>Connection type</small><strong>Direct WebSocket</strong></div>
          <div><small>Client support</small><strong>Web and mobile</strong></div>
          <div><small>Allowed domains</small><strong>{profile.security?.allowed_domains?.length
            ? `${profile.security.allowed_domains.length} domains` : 'Any domain'}</strong></div>
          <div><small>Allowed IPs</small><strong>{profile.security?.allowed_ips?.length
            ? `${profile.security.allowed_ips.length} ranges` : 'Any IP'}</strong></div>
        </div>
        <div className="websocket-card-actions">
          <Button fullWidth variant="outlined" startIcon={<Eye size={16} />} onClick={() => openDetails(profile)}>Security settings</Button>
          <IconButton aria-label={`Remove ${profile.label}`} title="Remove connection" color="error" disabled={!canWrite}
            onClick={() => setRemoving(profile)}><Trash2 size={17} /></IconButton>
        </div>
      </Paper>)}
      {!profiles.length && <div className="resource-empty provider-empty websocket-empty">
        <span><Radio size={22} /></span><Typography fontWeight={650}>No WebSocket connections</Typography>
        <Typography variant="body2" color="text.secondary">Create a direct connection for your browser or mobile application.</Typography>
      </div>}
    </div>

    <Dialog open={!!details} onClose={() => setDetails(null)} fullWidth maxWidth="sm">
      <DialogTitle>{details?.label}</DialogTitle>
      <DialogContent dividers>
        <div className="websocket-detail-grid">
          <div><small>Provider</small><strong>{details ? providerName(details) : '—'}</strong></div>
          <div><small>Transport</small><strong>WebSocket</strong></div>
          <div><small>Clients</small><strong>Browser and mobile apps</strong></div>
          <div><small>Phone numbers</small><strong>Not required</strong></div>
        </div>
        <Typography className="websocket-detail-copy" variant="body2" color="text.secondary">
          Clients create a direct audio session with ChiefVoice over WebSocket. Session capacity and call accounting are tracked separately from telephony numbers.
        </Typography>
        <div className="websocket-security-heading"><ShieldCheck size={18} /><Typography variant="subtitle1" fontWeight={700}>Connection allowlists</Typography></div>
        <Typography className="websocket-detail-copy" variant="body2" color="text.secondary">
          Leave a list empty to allow any value. When set, requests must match both the domain and IP rules.
        </Typography>
        <Stack spacing={2} sx={{ mt: 2 }}>
          <AllowlistChipInput label="Allowed domains" values={allowedDomains} onChange={setAllowedDomains}
            placeholder="Add domain and press Enter" helperText="One hostname per chip. Wildcards apply to subdomains." disabled={!canWrite} />
          <AllowlistChipInput label="Allowed IP addresses" values={allowedIps} onChange={setAllowedIps}
            placeholder="Add IP or CIDR and press Enter" helperText="One IPv4 or IPv6 address/CIDR per chip." disabled={!canWrite} />
        </Stack>
      </DialogContent>
      <DialogActions><Button onClick={() => setDetails(null)}>Close</Button>
        {canWrite && <Button variant="contained" disabled={saveSecurity.isPending} onClick={() => saveSecurity.mutate()}>
          {saveSecurity.isPending ? <LoadingState label="Saving…" variant="compact" className="app-loading-button" /> : 'Save security settings'}
        </Button>}
      </DialogActions>
    </Dialog>
    {removing && <Dialog open onClose={remove.isPending ? undefined : () => setRemoving(null)} fullWidth maxWidth="xs">
      <DialogTitle>Remove WebSocket connection?</DialogTitle>
      <DialogContent>Remove “{removing.label}” from this workspace?</DialogContent>
      <DialogActions><Button disabled={remove.isPending} onClick={() => setRemoving(null)}>Cancel</Button>
        <Button color="error" disabled={remove.isPending} onClick={() => remove.mutate(removing.id)}>
          {remove.isPending ? <LoadingState label="Removing…" variant="compact" className="app-loading-button" /> : 'Remove'}
        </Button></DialogActions>
    </Dialog>}
  </div>;
}

function AllowlistChipInput({ label, values, onChange, placeholder, helperText, disabled = false }: {
  label: string;
  values: string[];
  onChange: (values: string[]) => void;
  placeholder: string;
  helperText: string;
  disabled?: boolean;
}) {
  const [draft, setDraft] = useState('');
  const addValue = () => {
    const next = draft.trim();
    if (!next) return;
    if (!values.some(value => value.toLowerCase() === next.toLowerCase())) onChange([...values, next]);
    setDraft('');
  };
  return <div className="websocket-allowlist-field">
    <Typography component="h4" variant="subtitle2" fontWeight={700}>{label}</Typography>
    <div className="websocket-chip-entry">
      <div className="websocket-chip-list">
        {values.map(value => <Chip key={value} size="small" label={value} disabled={disabled}
          deleteIcon={<X size={14} />} onDelete={() => onChange(values.filter(item => item !== value))} />)}
      </div>
      <input aria-label={label} value={draft} disabled={disabled} placeholder={placeholder}
        onChange={event => setDraft(event.target.value)} onKeyDown={event => {
          if (event.key === 'Enter') { event.preventDefault(); addValue(); }
          if (event.key === 'Backspace' && !draft && values.length) onChange(values.slice(0, -1));
        }} />
    </div>
    <Typography variant="caption" color="text.secondary">{helperText}</Typography>
  </div>;
}
