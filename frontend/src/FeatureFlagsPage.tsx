import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Alert, Paper, Skeleton, Switch, Typography } from '@mui/material';
import { errorMessage, FeatureFlag, getFeatureFlags, saveFeatureFlags } from './api';
import { useToast } from './ToastProvider';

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

  return <div className="platform-admin-page feature-flags-page">
    {query.isError && <Alert severity="error">Could not load feature flags. {errorMessage(query.error)}</Alert>}
    <Paper className="feature-flags-panel" elevation={0}>
      <div className="feature-flags-panel-heading">
        <div><span className="eyebrow">Platform availability</span><Typography component="h2">Features</Typography></div>
        <span>{query.isPending ? <Skeleton width={54} height={16} /> : `${query.data?.flags.filter(flag => flag.enabled).length ?? '—'} enabled`}</span>
      </div>
      {query.isPending ? <div className="feature-flags-list-skeleton" role="status" aria-label="Loading feature flags">
        {Array.from({ length: 11 }, (_, index) => <div className="feature-flag-row" key={index} aria-hidden="true">
          <div><Skeleton width={`${index % 3 === 0 ? 136 : 102}px`} height={15} />
            <Skeleton width={`${index % 2 === 0 ? 226 : 178}px`} height={12} /></div>
          <Skeleton variant="rounded" width={38} height={22} />
        </div>)}
      </div> :
        <div className="feature-flags-list">{query.data?.flags.map(flag => <div className="feature-flag-row" key={flag.id}>
          <div><strong>{flag.label}</strong><small>{flag.description}</small></div>
          <Switch size="small" checked={flag.enabled} disabled={update.isPending}
            onChange={(_, checked) => setEnabled(flag, checked)} inputProps={{ 'aria-label': `${flag.enabled ? 'Disable' : 'Enable'} ${flag.label}` }} />
        </div>)}</div>}
      <div className="feature-flags-note">Changes apply to navigation and page access for signed-in users. Super-admin controls remain available.</div>
    </Paper>
  </div>;
}
