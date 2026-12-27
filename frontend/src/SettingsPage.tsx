import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Alert, Button, FormControlLabel, IconButton, Paper, Stack, Switch, TextField, Typography } from '@mui/material';
import { Check, Copy, KeyRound, Trash2 } from 'lucide-react';
import { errorMessage, generateWorkspaceApiKey, getWorkspaceSettings, revokeWorkspaceApiKey, setPlatformRecordingDefault, setRecordingNoticeEnabled, setWorkspaceDefaultTestMode, WorkspaceTestMode } from './api';
import { LoadingState } from './LoadingState';

export default function SettingsPage({ workspaceId, canManage }: { workspaceId: string; canManage: boolean }) {
  const queryClient = useQueryClient();
  const [keyName, setKeyName] = useState('Workspace API key');
  const [newKey, setNewKey] = useState<{ name: string; key: string } | null>(null);
  const [copied, setCopied] = useState(false);
  const queryKey = ['workspace-settings', workspaceId];
  const settings = useQuery({ queryKey, queryFn: () => getWorkspaceSettings(workspaceId) });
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
        : <Stack spacing={2.5}>
          <Paper className="panel settings-card" elevation={0}>
            <div className="settings-card-heading"><div className="settings-card-icon"><KeyRound size={19} /></div>
              <div><Typography variant="h6">API keys</Typography>
                <Typography variant="body2" color="text.secondary">Use a key as a bearer token when calling the workspace API. The secret is shown only once.</Typography></div>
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
            <Typography variant="body2" color="text.secondary" sx={{ mt: .5 }}>
              Choose whether new calls are recorded by ChiefVoice. This does not change recording settings on existing calls.
            </Typography>
            <FormControlLabel className="settings-recording-toggle" control={<Switch checked={settings.data.platform_recording_enabled}
              disabled={!canManage || saveRecording.isPending} onChange={event => saveRecording.mutate(event.target.checked)} />}
              label={<span><strong>Platform recording enabled by default</strong><small>Store call audio in the workspace recording bucket.</small></span>} />
            {saveRecording.isError && <Alert severity="error" sx={{ mt: 1 }}>{errorMessage(saveRecording.error)}</Alert>}
            <div className="settings-test-mode">
              <Typography variant="h6">Default live test</Typography>
              <Typography variant="body2" color="text.secondary" sx={{ mt: .5 }}>
                Choose which test mode opens when you play an agent.
              </Typography>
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
            <Typography variant="body2" color="text.secondary" sx={{ mt: .5 }}>
              Choose whether the platform announces recording to the caller when a recorded phone call connects.
            </Typography>
            <FormControlLabel className="settings-recording-toggle" control={<Switch checked={settings.data.recording_notice_enabled}
              disabled={!canManage || saveRecordingNotice.isPending}
              onChange={event => saveRecordingNotice.mutate(event.target.checked)} />}
              label={<span><strong>Announce recording to the caller</strong><small>When off, the platform does not play a recording notice.</small></span>} />
            {saveRecordingNotice.isError && <Alert severity="error" sx={{ mt: 1 }}>{errorMessage(saveRecordingNotice.error)}</Alert>}
          </Paper>
          {!canManage && <Alert severity="info">Only workspace owners and admins can change these settings.</Alert>}
        </Stack>}
  </div>;
}
