import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, Paper, Stack, TextField, Typography } from '@mui/material';
import { ArrowLeft, Eye, Radio, ShieldCheck, Trash2, Wifi } from 'lucide-react';
import { api, customerPath, errorMessage, getProviderProfiles, ProviderProfile } from './api';
import { useToast } from './ToastProvider';
import { usePermissions } from './Permissions';
import { LoadingState } from './LoadingState';
import { useNavigate } from 'react-router-dom';

export default function WebSocketPage({ pageMode = 'list' }: { pageMode?: 'list' | 'create' }) {
  const query = useQuery({ queryKey: ['provider-profiles'], queryFn: getProviderProfiles });
  const client = useQueryClient();
  const notify = useToast();
  const navigate = useNavigate();
  const { canWrite } = usePermissions();
  const [label, setLabel] = useState('');
  const [details, setDetails] = useState<ProviderProfile | null>(null);
  const [allowedDomains, setAllowedDomains] = useState('');
  const [allowedIps, setAllowedIps] = useState('');
  const [removing, setRemoving] = useState<ProviderProfile | null>(null);

  const create = useMutation({
    mutationFn: async () => {
      const option = query.data?.catalog.find(value => value.kind === 'web' && value.available);
      if (!option) throw new Error('The WebSocket provider is unavailable');
      const lines = (value: string) => value.split('\n').map(item => item.trim()).filter(Boolean);
      return api.post(customerPath + '/provider-profiles', {
        label: label.trim(), kind: 'web', provider: option.id, account_id: null, account_source: null, setup: null,
        security: { allowed_domains: lines(allowedDomains), allowed_ips: lines(allowedIps) },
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
      setLabel(''); setAllowedDomains(''); setAllowedIps(''); create.reset();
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
      const lines = (value: string) => value.split('\n').map(item => item.trim()).filter(Boolean);
      return (await api.patch<{ profile_id: string; security: { allowed_domains: string[]; allowed_ips: string[] } }>(
        `${customerPath}/provider-profiles/${encodeURIComponent(details.id)}/security`, {
          allowed_domains: lines(allowedDomains), allowed_ips: lines(allowedIps),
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
    setAllowedDomains((profile.security?.allowed_domains || []).join('\n'));
    setAllowedIps((profile.security?.allowed_ips || []).join('\n'));
    saveSecurity.reset();
  }

  if (query.isPending) return <LoadingState label="Loading WebSocket connections…" variant="page" />;
  if (query.isError) return <Alert severity="error">{errorMessage(query.error)}</Alert>;
  const profiles = query.data.profiles.filter(profile => profile.kind === 'web');
  const providerName = (profile: ProviderProfile) => query.data.catalog.find(option =>
    option.kind === 'web' && option.id === profile.provider)?.label || profile.provider;

  if (pageMode === 'create') {
    if (!canWrite) return <Alert severity="warning" action={<Button onClick={() => navigate('/websocket')}>Back to WebSocket</Button>}>
      You don’t have permission to create WebSocket connections in this workspace.
    </Alert>;
    return <Paper className="panel form-panel websocket-create-page" elevation={0}>
      <div className="websocket-create-page-heading">
        <Button className="agent-back-link" startIcon={<ArrowLeft size={16} />} onClick={() => navigate('/websocket')}>
          Back to WebSocket
        </Button>
        <div className="eyebrow">Connection setup</div>
        <Typography component="h2" variant="h4">Add WebSocket connection</Typography>
        <Typography variant="body2" color="text.secondary">
          Configure a reusable direct connection for browser and mobile clients. No phone number is required.
        </Typography>
      </div>
      <Stack className="websocket-create-form" spacing={2.2}>
        <TextField label="Connection name" value={label} onChange={event => setLabel(event.target.value)}
          placeholder="e.g. Customer web app" slotProps={{ htmlInput: { maxLength: 100 } }} autoFocus />
        <div className="websocket-create-summary"><Wifi size={19} /><span><strong>WebSocket</strong><small>Direct client audio transport</small></span></div>
        <div className="websocket-security-heading"><ShieldCheck size={18} /><Typography variant="subtitle1" fontWeight={700}>Connection allowlists</Typography></div>
        <Typography className="websocket-detail-copy" variant="body2" color="text.secondary">
          Leave a list empty to allow any value. When set, requests must match both the domain and IP rules.
        </Typography>
        <TextField label="Allowed domains" value={allowedDomains} onChange={event => setAllowedDomains(event.target.value)}
          placeholder={'app.example.com\n*.preview.example.com'} multiline minRows={3} maxRows={6}
          helperText="One hostname per line. Wildcards are supported for subdomains, for example *.example.com." />
        <TextField label="Allowed IP addresses or ranges" value={allowedIps} onChange={event => setAllowedIps(event.target.value)}
          placeholder={'203.0.113.10\n198.51.100.0/24'} multiline minRows={3} maxRows={6}
          helperText="One IPv4 or IPv6 address/CIDR range per line." />
        {create.isError && <Alert severity="error">{errorMessage(create.error)}</Alert>}
      </Stack>
      <div className="websocket-create-page-actions">
        <Button disabled={create.isPending} onClick={() => navigate('/websocket')}>Cancel</Button>
        <Button variant="contained" disabled={!label.trim() || create.isPending} onClick={() => create.mutate()}>
          {create.isPending ? <LoadingState label="Adding…" variant="compact" className="app-loading-button" /> : 'Add connection'}
        </Button>
      </div>
    </Paper>;
  }

  return <div className="resource-page websocket-page">
    <div className="resource-card-grid provider-card-grid">
      {profiles.map(profile => <Paper className="resource-card provider-card websocket-card" key={profile.id} elevation={0}>
        <div className="provider-card-heading"><span className="setting-icon"><Wifi size={20} /></span>
          <span className="websocket-status"><i /> Configured</span></div>
        <div className="provider-card-name"><strong>{profile.label}</strong><span>{providerName(profile)}</span></div>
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
          <TextField label="Allowed domains" value={allowedDomains} onChange={event => setAllowedDomains(event.target.value)}
            placeholder={'app.example.com\n*.preview.example.com'} multiline minRows={3} maxRows={6}
            helperText="One hostname per line. Wildcards are supported for subdomains, for example *.example.com." disabled={!canWrite} />
          <TextField label="Allowed IP addresses or ranges" value={allowedIps} onChange={event => setAllowedIps(event.target.value)}
            placeholder={'203.0.113.10\n198.51.100.0/24'} multiline minRows={3} maxRows={6}
            helperText="One IPv4 or IPv6 address/CIDR range per line." disabled={!canWrite} />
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
