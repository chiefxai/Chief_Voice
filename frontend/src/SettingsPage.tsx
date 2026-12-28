import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Alert, Button, FormControlLabel, IconButton, LinearProgress, Paper, Stack, Switch, TextField, Typography } from '@mui/material';
import { Check, Copy, Gauge, KeyRound, Layers3, Trash2 } from 'lucide-react';
import { errorMessage, generateWorkspaceApiKey, getWorkspaceSettings, getWorkspaceSubscriptionPlan, revokeWorkspaceApiKey, setPlatformRecordingDefault, setRecordingNoticeEnabled, setWorkspaceDefaultTestMode, WorkspaceTestMode } from './api';
import { LoadingState } from './LoadingState';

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
    {settings.isPending ? <LoadingState label="Loading workspace settings…" variant="section" />
      : settings.isError ? <Alert severity="error">Could not load settings. {errorMessage(settings.error)}</Alert>
        : <Stack spacing={1.5}>
          <Paper className="panel settings-card settings-subscription-card" elevation={0}>
            <div className="settings-card-heading"><div className="settings-card-icon"><Layers3 size={19} /></div>
              <div><Typography variant="h6">Subscription plan</Typography>
                <Typography variant="body2" color="text.secondary">Your workspace call allowance.</Typography></div>
            </div>
            {plan.isPending ? <LoadingState label="Loading plan…" variant="inline" /> : plan.isError
              ? <Alert severity="warning">Plan details are temporarily unavailable.</Alert>
              : <>
                <div className="settings-plan-summary"><strong>{plan.data.label}</strong>
                  <span>{plan.data.assignment_source === 'subscription' ? 'Subscription entitlement'
                    : plan.data.assignment_source === 'manual' ? 'Admin assigned' : 'Default workspace plan'}</span></div>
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
          <Paper className="panel settings-card" elevation={0}>
            <div className="settings-card-heading"><div className="settings-card-icon"><KeyRound size={19} /></div>
              <div><Typography variant="h6">API keys</Typography>
                <Typography variant="body2" color="text.secondary">Create and manage workspace API access.</Typography></div>
            </div>
            <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.5} className="settings-api-key-create">
              <TextField size="small" label="Key name" value={keyName} disabled={!canManage || createKey.isPending}
                onChange={event => setKeyName(event.target.value)} inputProps={{ maxLength: 80 }} />
              <Button variant="contained" startIcon={<KeyRound size={16} />} disabled={!canManage || createKey.isPending || !keyName.trim() || Boolean(newKey)}
                onClick={() => createKey.mutate()}>{createKey.isPending ? 'Generating…' : 'Generate API key'}</Button>
            </Stack>
            {createKey.isError && <Alert severity="error" sx={{ mt: 1.5 }}>{errorMessage(createKey.error)}</Alert>}
            {newKey && <Alert severity="success" sx={{ mt: 1.5 }} action={<Stack direction="row" alignItems="center">
              <Button size="small" startIcon={copied ? <Check size={15} /> : <Copy size={15} />}
                onClick={async () => { try { await navigator.clipboard.writeText(newKey.key); setCopied(true); } catch { setCopied(false); } }}>
                {copied ? 'Copied' : 'Copy'}
              </Button>
              <Button size="small" onClick={() => setNewKey(null)}>Done</Button>
            </Stack>}>
              <strong>{newKey.name}</strong> was created. Copy this key now; it cannot be shown again.
              <code className="settings-api-key-value">{newKey.key}</code>
            </Alert>}
            {settings.data.api_keys.length > 0 && <div className="settings-api-key-list">
              {settings.data.api_keys.map(key => <div className="settings-api-key-row" key={key.id}>
                <div className="settings-api-key-copy"><strong>{key.name}</strong><code>{key.prefix}…</code>
                  <small>{key.revoked_at ? 'Revoked' : key.last_used_at ? `Last used ${new Date(key.last_used_at).toLocaleString()}` : 'Not used yet'}</small></div>
                {!key.revoked_at && <IconButton aria-label={`Revoke ${key.name}`} title="Revoke API key" size="small"
                  disabled={!canManage || revokeKey.isPending} onClick={() => revokeKey.mutate(key.id)}><Trash2 size={17} /></IconButton>}
              </div>)}
            </div>}
            {revokeKey.isError && <Alert severity="error" sx={{ mt: 1.5 }}>{errorMessage(revokeKey.error)}</Alert>}
          </Paper>

          <Paper className="panel settings-card" elevation={0}>
            <Typography variant="h6">Default call recording</Typography>
            <FormControlLabel className="settings-recording-toggle" control={<Switch checked={settings.data.platform_recording_enabled}
              disabled={!canManage || saveRecording.isPending} onChange={event => saveRecording.mutate(event.target.checked)} />}
              label={<span><strong>Platform recording</strong><small>Enabled by default for new calls</small></span>} />
            {saveRecording.isError && <Alert severity="error" sx={{ mt: 1 }}>{errorMessage(saveRecording.error)}</Alert>}
            <div className="settings-test-mode">
              <Typography variant="h6">Default live test</Typography>
              <Stack direction="row" spacing={1} className="settings-test-mode-toggle">
                <Button variant={settings.data.default_test_mode === 'web' ? 'contained' : 'outlined'}
                  disabled={!canManage || saveDefaultTestMode.isPending}
                  onClick={() => saveDefaultTestMode.mutate('web')}>Browser</Button>
                <Button variant={settings.data.default_test_mode === 'phone' ? 'contained' : 'outlined'}
                  disabled={!canManage || saveDefaultTestMode.isPending}
                  onClick={() => saveDefaultTestMode.mutate('phone')}>Phone call</Button>
              </Stack>
              {saveDefaultTestMode.isError && <Alert severity="error" sx={{ mt: 1 }}>{errorMessage(saveDefaultTestMode.error)}</Alert>}
            </div>
          </Paper>

          <Paper className="panel settings-card" elevation={0}>
            <Typography variant="h6">Recording notice</Typography>
            <FormControlLabel className="settings-recording-toggle" control={<Switch checked={settings.data.recording_notice_enabled}
              disabled={!canManage || saveRecordingNotice.isPending}
              onChange={event => saveRecordingNotice.mutate(event.target.checked)} />}
              label={<span><strong>Recording notice</strong><small>Announce recording to phone callers</small></span>} />
            {saveRecordingNotice.isError && <Alert severity="error" sx={{ mt: 1 }}>{errorMessage(saveRecordingNotice.error)}</Alert>}
          </Paper>
          {!canManage && <Alert severity="info">Only workspace owners and admins can change these settings.</Alert>}
        </Stack>}
  </div>;
}
