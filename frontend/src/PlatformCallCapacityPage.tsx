import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Alert, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle,
  IconButton, MenuItem, Paper, TextField, Tooltip, Typography,
} from '@mui/material';
import { Gauge, Layers3, Pencil, Plus, RefreshCw, Trash2, Users } from 'lucide-react';
import {
  assignWorkspaceCallCapacityPlan, createPlatformCallCapacityPlan, deletePlatformCallCapacityPlan,
  errorMessage, getPlatformCallCapacity, setDefaultCallCapacityPlan, updatePlatformCallCapacityPlan,
} from './api';
import type { PlatformCallCapacityPlan, PlatformCallCapacityWorkspace } from './api';
import { LoadingState } from './LoadingState';
import { ResizableTable } from './ResizableTable';
import { TableLoadingSkeleton } from './TableLoadingSkeleton';
import PlatformAdminPageHeader from './PlatformAdminPageHeader';
import { useToast } from './ToastProvider';

const queryKey = ['platform-call-capacity'];

export default function PlatformCallCapacityPage() {
  const notify = useToast();
  const client = useQueryClient();
  const capacity = useQuery({ queryKey, queryFn: getPlatformCallCapacity });
  const [editing, setEditing] = useState<PlatformCallCapacityPlan | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [planName, setPlanName] = useState('');
  const [callLimit, setCallLimit] = useState('10');
  const [startsLimit, setStartsLimit] = useState('50');
  const refresh = () => { void client.invalidateQueries({ queryKey }); };
  const savePlan = useMutation({
    mutationFn: () => {
      const payload = { label: planName.trim(), concurrent_calls: Number(callLimit),
        call_starts_per_minute: Number(startsLimit) };
      return editing ? updatePlatformCallCapacityPlan(editing.plan_id, payload) : createPlatformCallCapacityPlan(payload);
    },
    onSuccess: () => { setDialogOpen(false); setEditing(null); refresh(); notify('Call capacity plan saved.', 'success'); },
    onError: error => notify(errorMessage(error), 'error'),
  });
  const setDefault = useMutation({
    mutationFn: setDefaultCallCapacityPlan,
    onSuccess: () => { refresh(); notify('Default plan updated for new workspaces.', 'success'); },
    onError: error => notify(errorMessage(error), 'error'),
  });
  const assignPlan = useMutation({
    mutationFn: ({ workspaceId, planId }: { workspaceId: string; planId: string }) =>
      assignWorkspaceCallCapacityPlan(workspaceId, planId),
    onSuccess: () => { refresh(); notify('Workspace plan updated.', 'success'); },
    onError: error => { refresh(); notify(errorMessage(error), 'error'); },
  });
  const deletePlan = useMutation({
    mutationFn: deletePlatformCallCapacityPlan,
    onSuccess: () => { refresh(); notify('Call capacity plan removed.', 'success'); },
    onError: error => notify(errorMessage(error), 'error'),
  });
  const plans = capacity.data?.plans || [];
  const workspaces = capacity.data?.workspaces || [];
  const ceilings = capacity.data?.service_ceilings;
  const lowestCeiling = ceilings ? Math.min(ceilings.platform_calls, ceilings.runtime_calls) : null;
  const exceedsCeiling = lowestCeiling !== null && plans.some(plan => plan.concurrent_calls > lowestCeiling);
  const openNewPlan = () => { setEditing(null); setPlanName(''); setCallLimit('10'); setStartsLimit('50'); setDialogOpen(true); };
  const openEditPlan = (plan: PlatformCallCapacityPlan) => {
    setEditing(plan); setPlanName(plan.label); setCallLimit(String(plan.concurrent_calls));
    setStartsLimit(String(plan.call_starts_per_minute)); setDialogOpen(true);
  };
  const sourceLabel = (source: PlatformCallCapacityWorkspace['assignment_source']) =>
    source === 'manual' ? 'Admin assigned' : source === 'subscription' ? 'Subscription' : 'Default';

  return <div className="platform-admin-page platform-call-capacity-page">
    <PlatformAdminPageHeader eyebrow="Platform administration" title="Call capacity"
      description="Create reusable concurrency plans, set the default for new workspaces, and assign higher tiers when customers need them."
      actions={<IconButton className="platform-admin-refresh" aria-label="Refresh call capacity" title="Refresh call capacity"
        disabled={capacity.isFetching} onClick={refresh}><RefreshCw size={17} /></IconButton>} />
    {capacity.isError && <Alert severity="error">Could not load call capacity. {errorMessage(capacity.error)}</Alert>}
    <Paper className="platform-capacity-ceilings" elevation={0}>
      <div className="platform-capacity-ceiling-icon"><Gauge size={19} /></div>
      <div className="platform-capacity-ceiling-copy"><strong>Service safeguards</strong>
        <span>Workspace plans apply within these platform-wide runtime limits.</span></div>
      <div className="platform-capacity-ceiling-value"><strong>{ceilings?.platform_calls ?? '—'}</strong><span>Platform calls</span></div>
      <div className="platform-capacity-ceiling-value"><strong>{ceilings?.runtime_calls ?? '—'}</strong><span>Runtime calls</span></div>
    </Paper>
    {exceedsCeiling && <Alert severity="info">Some plans exceed the current service safeguards. Those workspaces can still be limited by the lower platform or runtime ceiling; raise service capacity before offering that concurrency.</Alert>}

    <section className="platform-capacity-section">
      <div className="platform-capacity-section-heading"><div><span className="eyebrow">Reusable plans</span>
        <Typography component="h2">Concurrency tiers</Typography>
        <Typography variant="body2" color="text.secondary">New workspaces receive the default plan. Existing assignments stay attached until an admin changes them.</Typography></div>
        <Button variant="contained" startIcon={<Plus size={16} />} onClick={openNewPlan}>Create plan</Button></div>
      {capacity.isPending ? <div className="platform-capacity-plan-grid">
        {Array.from({ length: 3 }, (_, i) => <Paper key={i} className="platform-capacity-plan-skeleton" elevation={0}><LoadingState label="Loading plans…" variant="compact" /></Paper>)}
      </div> : <div className="platform-capacity-plan-grid">
        {plans.map(plan => <Paper className={`platform-capacity-plan${plan.is_default ? ' is-default' : ''}`} elevation={0} key={plan.plan_id}>
          <div className="platform-capacity-plan-top"><span className="platform-capacity-plan-icon"><Layers3 size={18} /></span>
            <div className="platform-capacity-plan-name"><strong>{plan.label}</strong>{plan.is_default && <Chip size="small" label="Default for new workspaces" color="primary" />}</div>
            <div className="platform-capacity-plan-actions">
              <Tooltip title="Edit plan"><IconButton size="small" aria-label={`Edit ${plan.label} plan`} onClick={() => openEditPlan(plan)}><Pencil size={15} /></IconButton></Tooltip>
              <Tooltip title={plan.is_default ? 'Choose another default first' : plan.workspace_count ? 'Move assigned workspaces first' : 'Delete plan'}>
                <span><IconButton size="small" aria-label={`Delete ${plan.label} plan`} disabled={plan.is_default || plan.workspace_count > 0 || deletePlan.isPending}
                  onClick={() => deletePlan.mutate(plan.plan_id)}><Trash2 size={15} /></IconButton></span>
              </Tooltip>
            </div>
          </div>
          <div className="platform-capacity-plan-metrics">
            <div className="platform-capacity-plan-limit"><strong>{plan.concurrent_calls.toLocaleString()}</strong><span>concurrent calls</span></div>
            <div className="platform-capacity-plan-limit"><strong>{plan.call_starts_per_minute.toLocaleString()}</strong><span>call starts per minute</span></div>
          </div>
          <div className="platform-capacity-plan-footer"><span><Users size={14} /> {plan.workspace_count} workspaces</span>
            {!plan.is_default && <Button size="small" variant="text" disabled={setDefault.isPending}
              onClick={() => setDefault.mutate(plan.plan_id)}>Set as default</Button>}
          </div>
        </Paper>)}
      </div>}
    </section>

    <Paper className="platform-call-capacity-workspaces" elevation={0}>
      <div className="platform-capacity-section-heading"><div><span className="eyebrow">Customer mapping</span>
        <Typography component="h2">Workspace assignments</Typography>
        <Typography variant="body2" color="text.secondary">Assign a higher plan to a workspace when its customer needs more concurrent calls.</Typography></div>
        <Chip size="small" label={`${workspaces.length} workspaces`} /></div>
      {capacity.isPending ? <TableLoadingSkeleton columns={4} rows={5} label="Loading workspace assignments" /> : workspaces.length ?
        <ResizableTable id="platform-call-capacity" className="platform-call-capacity-table" minWidth={900} columns={[
          { id: 'workspace', label: 'Workspace', width: 300, minWidth: 220 },
          { id: 'open', label: 'Calls in use', width: 150, minWidth: 120 },
          { id: 'starts', label: 'Starts this minute', width: 180, minWidth: 150 },
          { id: 'limit', label: 'Plan limits', width: 190, minWidth: 160 },
          { id: 'plan', label: 'Assigned plan', width: 240, minWidth: 200 },
        ]}><tbody>{workspaces.map(workspace => <tr key={workspace.workspace_id}>
          <td><strong>{workspace.label}</strong><small className="platform-capacity-workspace-id">{workspace.workspace_id}</small></td>
          <td><strong>{workspace.open_calls}</strong><small className="platform-capacity-workspace-id">{workspace.available_calls} available</small></td>
          <td><strong>{workspace.call_starts_this_minute} / {workspace.call_starts_per_minute}</strong><small className="platform-capacity-workspace-id">calls started in rolling 60s</small></td>
          <td>{workspace.concurrent_calls} concurrent · {workspace.call_starts_per_minute}/min</td>
          <td><div className="platform-capacity-assignment-cell">
            <TextField select size="small" label="Capacity plan" value={workspace.plan_id}
              disabled={assignPlan.isPending} onChange={event => assignPlan.mutate({ workspaceId: workspace.workspace_id, planId: event.target.value })}>
              {plans.map(plan => <MenuItem key={plan.plan_id} value={plan.plan_id}>{plan.label} · {plan.concurrent_calls} concurrent · {plan.call_starts_per_minute}/min</MenuItem>)}
            </TextField><Chip size="small" variant="outlined" label={sourceLabel(workspace.assignment_source)} />
          </div></td>
        </tr>)}</tbody></ResizableTable> : <div className="platform-capacity-empty">No customer workspaces yet. New workspaces will inherit the default plan.</div>}
    </Paper>

    <Dialog open={dialogOpen} onClose={() => { if (!savePlan.isPending) { setDialogOpen(false); setEditing(null); } }} fullWidth maxWidth="xs">
      <DialogTitle>{editing ? 'Edit capacity plan' : 'Create capacity plan'}</DialogTitle>
      <DialogContent className="platform-capacity-dialog-content">
        <Typography variant="body2" color="text.secondary">Plans can be assigned to multiple workspaces and changed without altering the call routing setup.</Typography>
        <TextField autoFocus label="Plan name" value={planName} onChange={event => setPlanName(event.target.value)} inputProps={{ maxLength: 60 }} />
        <TextField label="Concurrent calls per workspace" type="number" value={callLimit}
          onChange={event => setCallLimit(event.target.value)} inputProps={{ min: 0, max: 10000, step: 1 }} />
        <TextField label="Call starts per minute" type="number" value={startsLimit}
          onChange={event => setStartsLimit(event.target.value)} inputProps={{ min: 1, max: 10000, step: 1 }} />
        <Typography variant="caption" color="text.secondary">This rolling limit counts each new call attempt, including each destination in a batch. Existing calls can finish normally when either limit is reached.</Typography>
      </DialogContent>
      <DialogActions><Button disabled={savePlan.isPending} onClick={() => { setDialogOpen(false); setEditing(null); }}>Cancel</Button>
        <Button variant="contained" disabled={savePlan.isPending || !planName.trim() || !callLimit.trim() || !startsLimit.trim() || !Number.isInteger(Number(callLimit)) || Number(callLimit) < 0 || Number(callLimit) > 10000 || !Number.isInteger(Number(startsLimit)) || Number(startsLimit) < 1 || Number(startsLimit) > 10000}
          onClick={() => savePlan.mutate()}>{savePlan.isPending ? <LoadingState label="Saving…" variant="compact" className="app-loading-button" /> : 'Save plan'}</Button></DialogActions>
    </Dialog>
  </div>;
}
