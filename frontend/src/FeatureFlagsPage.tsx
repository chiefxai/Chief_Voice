import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Alert, Paper, Switch, Typography } from '@mui/material';
import { SlidersHorizontal } from 'lucide-react';
import { errorMessage, FeatureFlag, getFeatureFlags, saveFeatureFlags } from './api';
import { useToast } from './ToastProvider';
import { LoadingState } from './LoadingState';

export default function FeatureFlagsPage() {
  const notify = useToast();
  const client = useQueryClient();
  const query = useQuery({ queryKey: ['feature-flags'], queryFn: getFeatureFlags });
  const update = useMutation({
    mutationFn: saveFeatureFlags,
    onSuccess: result => {
      client.setQueryData(['feature-flags'], result);
      notify('Feature availability updated.', 'success');
    },
    onError: error => notify(errorMessage(error), 'error'),
  });

  function setEnabled(flag: FeatureFlag, enabled: boolean) {
    const flags = query.data?.flags;
    if (!flags) return;
    update.mutate(flags.map(item => item.id === flag.id ? { ...item, enabled } : item));
  }

  return <div className="feature-flags-page">
    <div className="feature-flags-heading">
      <span className="feature-flags-icon"><SlidersHorizontal size={20} /></span>
      <div><Typography component="h1">Feature flags</Typography>
        <Typography variant="body2" color="text.secondary">Control which ChiefVoice features are available across workspaces.</Typography></div>
    </div>
    {query.isError && <Alert severity="error">Could not load feature flags. {errorMessage(query.error)}</Alert>}
    <Paper className="feature-flags-panel" elevation={0}>
      <div className="feature-flags-panel-heading">
        <div><span className="eyebrow">Platform availability</span><Typography component="h2">Features</Typography></div>
        <span>{query.data?.flags.filter(flag => flag.enabled).length ?? '—'} enabled</span>
      </div>
      {query.isPending ? <LoadingState label="Loading feature flags…" variant="section" /> :
        <div className="feature-flags-list">{query.data?.flags.map(flag => <div className="feature-flag-row" key={flag.id}>
          <div><strong>{flag.label}</strong><small>{flag.description}</small></div>
          <Switch size="small" checked={flag.enabled} disabled={update.isPending}
            onChange={(_, checked) => setEnabled(flag, checked)} inputProps={{ 'aria-label': `${flag.enabled ? 'Disable' : 'Enable'} ${flag.label}` }} />
        </div>)}</div>}
      <div className="feature-flags-note">Changes apply to navigation and page access for signed-in users. Super-admin controls remain available.</div>
    </Paper>
  </div>;
}
