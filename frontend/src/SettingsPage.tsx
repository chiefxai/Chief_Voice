import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, IconButton, LinearProgress, Paper, Skeleton, Stack, Switch, TextField, Typography } from '@mui/material';
import { AudioLines, Check, Copy, Gauge, KeyRound, Layers3, Settings2, Trash2 } from 'lucide-react';
import { errorMessage, generateWorkspaceApiKey, getWorkspaceSettings, getWorkspaceSubscriptionPlan, revokeWorkspaceApiKey, setPlatformRecordingDefault, setRecordingNoticeEnabled, setWorkspaceDefaultTestMode, setExternalTelephonyCostVisible, WorkspaceTestMode } from './api';

export default function SettingsPage({ workspaceId, canManage }: { workspaceId: string; canManage: boolean }) {
  const queryClient = useQueryClient();
  const [keyName, setKeyName] = useState('Workspace API key');
  const [newKey, setNewKey] = useState<{ name: string; key: string } | null>(null);
  const [copied, setCopied] = useState(false);
  const queryKey = ['workspace-settings', workspaceId];
  const settings = useQuery({ queryKey, queryFn: () => getWorkspaceSettings(workspaceId) });
  const plan = useQuery({ queryKey: ['workspace-subscription-plan', workspaceId], queryFn: getWorkspaceSubscriptionPlan });
  const saveRecording = useMutation({
    mutationFn: (enabled: boolean) => setPlatformRecordingDefault(enabled, workspaceId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey });
      void queryClient.invalidateQueries({ queryKey: ['recording'] });
    },
  });
  const saveRecordingNotice = useMutation({
    mutationFn: (enabled: boolean) => setRecordingNoticeEnabled(enabled, workspaceId),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey }),
  });
  const saveDefaultTestMode = useMutation({
    mutationFn: (mode: WorkspaceTestMode) => setWorkspaceDefaultTestMode(mode, workspaceId),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey }),
  });
  const saveExternalTelephonyCost = useMutation({
    mutationFn: (enabled: boolean) => setExternalTelephonyCostVisible(enabled, workspaceId),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey }),
  });
  const createKey = useMutation({
    mutationFn: () => generateWorkspaceApiKey(keyName, workspaceId),
    onSuccess: result => {
      setNewKey({ name: result.api_key.name, key: result.key });
      setCopied(false);
      void queryClient.invalidateQueries({ queryKey });
    },
  });
  const revokeKey = useMutation({
    mutationFn: (keyId: string) => revokeWorkspaceApiKey(keyId, workspaceId),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey }),
  });

  return <div className="workspace-settings-page">
    {settings.isPending ? <SettingsSkeleton />
      : settings.isError ? <Typography color="text.secondary">Settings are unavailable. Check the notification and refresh.</Typography>
        : <Stack spacing={1.5} className="settings-layout">
          <Paper className="panel settings-card settings-subscription-card" elevation={0}>
            <div className="settings-card-heading"><div className="settings-card-icon"><Layers3 size={19} /></div>
              <div><Typography variant="h6">Subscription plan</Typography>
                <Typography variant="body2" color="text.secondary">One shared call allowance across all workspaces in this account.</Typography></div>
            </div>
            {plan.isPending ? <div className="settings-plan-loading-skeleton" role="status" aria-label="Loading subscription plan">
              <Skeleton variant="rounded" height={42} /><div><Skeleton variant="rounded" height={74} /><Skeleton variant="rounded" height={74} /></div>
            </div> : plan.isError
              ? <Alert severity="warning">Plan details are temporarily unavailable.</Alert>
              : <>
                <div className="settings-plan-summary"><strong>{plan.data.label}</strong>
                  <span>{plan.data.assignment_source === 'subscription' ? 'Subscription entitlement'
                    : plan.data.assignment_source === 'manual' ? 'Admin assigned' : 'Default account plan'}</span></div>
                <div className="settings-plan-limits">
                  <div><span><Gauge size={15} /> Concurrent calls</span><strong>{plan.data.open_calls} / {plan.data.concurrent_calls}</strong>
                    <LinearProgress variant="determinate" value={plan.data.concurrent_calls > 0
                      ? Math.min(100, plan.data.open_calls / plan.data.concurrent_calls * 100) : 0} /></div>
                  <div><span><Gauge size={15} /> Call starts this minute</span><strong>{plan.data.call_starts_this_minute} / {plan.data.call_starts_per_minute}</strong>
                    <LinearProgress variant="determinate" value={Math.min(100,
                      plan.data.call_starts_this_minute / plan.data.call_starts_per_minute * 100)} /></div>
                </div>
              </>}
          </Paper>
          <Paper className="panel settings-card settings-api-card" elevation={0}>
            <div className="settings-card-heading"><div className="settings-card-icon"><KeyRound size={19} /></div>
              <div><Typography variant="h6">API keys</Typography>
                <Typography variant="body2" color="text.secondary">Create and manage workspace API access.</Typography></div>
            </div>
            <div className="settings-api-key-create-block">
              <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.5} className="settings-api-key-create">
                <TextField size="small" label="Key name" value={keyName} disabled={!canManage || createKey.isPending}
                  onChange={event => setKeyName(event.target.value)} inputProps={{ maxLength: 80 }} />
                <Button variant="contained" startIcon={<KeyRound size={16} />} disabled={!canManage || createKey.isPending || !keyName.trim() || Boolean(newKey)}
                  onClick={() => createKey.mutate()}>{createKey.isPending ? 'Generating…' : 'Generate API key'}</Button>
              </Stack>
            </div>
            <div className="settings-api-key-list-section">
              <div className="settings-api-key-list-heading"><strong>Saved API keys</strong><span>{settings.data.api_keys.length}</span></div>
              {settings.data.api_keys.length > 0 ? <div className="settings-api-key-list-scroll" role="region" aria-label="Saved API keys" tabIndex={0}>
                <div className="settings-api-key-list">
                  {settings.data.api_keys.map(key => <div className="settings-api-key-row" key={key.id}>
                    <div className="settings-api-key-copy"><strong>{key.name}</strong><code>{key.prefix}…</code>
                      <small>{key.last_used_at ? `Last used ${new Date(key.last_used_at).toLocaleString()}` : 'Not used yet'}</small></div>
                    <IconButton aria-label={`Revoke ${key.name}`} title="Revoke API key" size="small"
                      disabled={!canManage || revokeKey.isPending} onClick={() => revokeKey.mutate(key.id)}><Trash2 size={17} /></IconButton>
                  </div>)}
                </div>
              </div> : <div className="settings-api-key-empty">No API keys created yet.</div>}
            </div>
          </Paper>

          <Paper className="panel settings-card settings-defaults-card" elevation={0}>
            <div className="settings-card-heading"><div className="settings-card-icon"><Settings2 size={19} /></div>
              <div><Typography variant="h6">Call defaults</Typography>
                <Typography variant="body2" color="text.secondary">Configure default behavior for new calls and testing.</Typography></div>
            </div>
            <FormControlLabel className="settings-recording-toggle" control={<Switch checked={settings.data.platform_recording_enabled}
              disabled={!canManage || saveRecording.isPending} onChange={event => saveRecording.mutate(event.target.checked)} />}
              label={<span><strong>Platform recording</strong><small>Enabled by default for new calls</small></span>} />
            <div className="settings-test-mode">
              <div className="settings-test-mode-copy"><strong>Default live test</strong><small>Choose how to test calls by default.</small></div>
              <Stack direction="row" spacing={1} className="settings-test-mode-toggle">
                <Button variant={settings.data.default_test_mode === 'web' ? 'contained' : 'outlined'}
                  disabled={!canManage || saveDefaultTestMode.isPending}
                  onClick={() => saveDefaultTestMode.mutate('web')}>Browser</Button>
                <Button variant={settings.data.default_test_mode === 'phone' ? 'contained' : 'outlined'}
                  disabled={!canManage || saveDefaultTestMode.isPending}
                  onClick={() => saveDefaultTestMode.mutate('phone')}>Phone call</Button>
              </Stack>
            </div>
            <div className="settings-notice-row">
              <div className="settings-notice-row-heading"><span className="settings-card-icon"><AudioLines size={18} /></span>
                <span><strong>Recording notice</strong><small>Announce recording to phone callers.</small></span></div>
              <Switch checked={settings.data.recording_notice_enabled} inputProps={{ 'aria-label': 'Play a recording notice' }}
                disabled={!canManage || saveRecordingNotice.isPending}
                onChange={event => saveRecordingNotice.mutate(event.target.checked)} />
            </div>
            <div className="settings-notice-row">
              <div className="settings-notice-row-heading"><span className="settings-card-icon"><Gauge size={18} /></span>
                <span><strong>External telephony provider costs</strong><small>Show provider-reported call costs for your connected providers. These are informational and are not platform charges.</small></span></div>
              <Switch checked={settings.data.show_external_telephony_cost}
                inputProps={{ 'aria-label': 'Show external telephony provider costs' }}
                disabled={!canManage || saveExternalTelephonyCost.isPending}
                onChange={event => saveExternalTelephonyCost.mutate(event.target.checked)} />
            </div>
          </Paper>
          {!canManage && <Alert severity="info">Only workspace owners and admins can change these settings.</Alert>}
        </Stack>}
    <Dialog open={!!newKey} onClose={() => setNewKey(null)} className="settings-api-key-dialog" fullWidth maxWidth="sm"
      aria-labelledby="settings-api-key-dialog-title">
      {newKey && <>
        <DialogTitle id="settings-api-key-dialog-title" className="settings-api-key-dialog-title">
          <span className="settings-api-key-success-icon"><Check size={22} /></span>
          <strong>API key created</strong>
          <small>Copy your key now. For your security, it won’t be shown again.</small>
        </DialogTitle>
        <DialogContent className="settings-api-key-dialog-content">
          <div className="settings-api-key-reveal-label"><span>Key name</span><strong>{newKey.name}</strong></div>
          <div className="settings-api-key-reveal">
            <code>{newKey.key}</code>
            <Button variant="contained" startIcon={copied ? <Check size={16} /> : <Copy size={16} />}
              onClick={async () => { try { await navigator.clipboard.writeText(newKey.key); setCopied(true); } catch { setCopied(false); } }}>
              {copied ? 'Copied' : 'Copy key'}
            </Button>
          </div>
          <div className="settings-api-key-ready"><Check size={16} /> Key is ready to use</div>
        </DialogContent>
        <DialogActions className="settings-api-key-dialog-actions">
          <Button variant="outlined" onClick={() => setNewKey(null)}>Done</Button>
        </DialogActions>
      </>}
    </Dialog>
  </div>;
}

function SettingsSkeleton() {
  return <div className="settings-layout settings-loading-layout" role="status" aria-label="Loading workspace settings">
    <Paper className="panel settings-card settings-subscription-card settings-skeleton-card" elevation={0} aria-hidden="true">
      <div className="settings-card-heading"><Skeleton variant="rounded" width={38} height={38} />
        <div className="settings-skeleton-heading"><Skeleton width={150} height={25} /><Skeleton width={255} height={18} /></div>
      </div>
      <Skeleton className="settings-skeleton-block" variant="rounded" height={42} />
      <div className="settings-skeleton-columns"><Skeleton variant="rounded" height={74} /><Skeleton variant="rounded" height={74} /></div>
    </Paper>
    <div className="settings-skeleton-grid">
      {[0, 1].map(index => <Paper key={index} className="panel settings-card settings-skeleton-card" elevation={0} aria-hidden="true">
        <div className="settings-card-heading"><Skeleton variant="rounded" width={38} height={38} />
          <div className="settings-skeleton-heading"><Skeleton width={115} height={25} /><Skeleton width={220} height={18} /></div>
        </div>
        {index === 0 ? <><div className="settings-skeleton-columns"><Skeleton variant="rounded" height={42} /><Skeleton variant="rounded" height={42} /></div>
          <Skeleton variant="rounded" height={35} /><Skeleton variant="rounded" height={48} /></>
          : <><Skeleton variant="rounded" height={44} /><Skeleton variant="rounded" height={54} /><Skeleton variant="rounded" height={44} /></>}
      </Paper>)}
    </div>
  </div>;
}
