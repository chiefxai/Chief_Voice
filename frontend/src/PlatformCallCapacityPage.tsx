import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Alert, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, Skeleton,
  IconButton, MenuItem, Paper, TextField, Tooltip, Typography,
} from '@mui/material';
import { Gauge, Layers3, Pencil, Plus, Trash2, Users } from 'lucide-react';
import {
  assignAccountCallCapacityPlan, createPlatformCallCapacityPlan, deletePlatformCallCapacityPlan,
  errorMessage, getPlatformCallCapacity, setDefaultCallCapacityPlan, updatePlatformCallCapacityPlan,
} from './api';
import type { PlatformCallCapacityAccount, PlatformCallCapacityPlan } from './api';
import { LoadingState } from './LoadingState';
import { ResizableTable } from './ResizableTable';
import { useTableSort } from './tableSorting';
import { TableLoadingSkeleton } from './TableLoadingSkeleton';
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
    onSuccess: () => { refresh(); notify('Default plan updated for new accounts.', 'success'); },
    onError: error => notify(errorMessage(error), 'error'),
  });
  const assignPlan = useMutation({
    mutationFn: ({ accountId, planId }: { accountId: string; planId: string }) =>
      assignAccountCallCapacityPlan(accountId, planId),
    onSuccess: () => { refresh(); notify('Shared account plan updated.', 'success'); },
    onError: error => { refresh(); notify(errorMessage(error), 'error'); },
  });
  const deletePlan = useMutation({
    mutationFn: deletePlatformCallCapacityPlan,
    onSuccess: () => { refresh(); notify('Call capacity plan removed.', 'success'); },
    onError: error => notify(errorMessage(error), 'error'),
  });
  const plans = capacity.data?.plans || [];
  const accounts = capacity.data?.accounts || [];
  const accountSort = useTableSort(accounts, (account, column) => column === 'account'
    ? `${account.label} ${account.email || ''} ${account.workspaces.map(workspace => workspace.label).join(' ')}`
    : column === 'open' ? account.open_calls
      : column === 'starts' ? account.call_starts_this_minute
        : column === 'limit' ? account.concurrent_calls
          : column === 'plan' ? plans.find(plan => plan.plan_id === account.plan_id)?.label || '' : null);
  const ceilings = capacity.data?.service_ceilings;
  const lowestCeiling = ceilings ? Math.min(ceilings.platform_calls, ceilings.runtime_calls) : null;
  const exceedsCeiling = lowestCeiling !== null && plans.some(plan => plan.concurrent_calls > lowestCeiling);
  const openNewPlan = () => { setEditing(null); setPlanName(''); setCallLimit('10'); setStartsLimit('50'); setDialogOpen(true); };
  const openEditPlan = (plan: PlatformCallCapacityPlan) => {
    setEditing(plan); setPlanName(plan.label); setCallLimit(String(plan.concurrent_calls));
    setStartsLimit(String(plan.call_starts_per_minute)); setDialogOpen(true);
  };
  const sourceLabel = (source: PlatformCallCapacityAccount['assignment_source']) =>
    source === 'manual' ? 'Admin assigned' : source === 'subscription' ? 'Subscription' : 'Default';

  return <div className="platform-admin-page platform-call-capacity-page">
    <Paper className="platform-capacity-ceilings" elevation={0}>
      <div className="platform-capacity-ceiling-icon"><Gauge size={19} /></div>
      <div className="platform-capacity-ceiling-copy"><strong>Service safeguards</strong>
        <span>Account plans apply within these platform-wide runtime limits.</span></div>
      <div className="platform-capacity-ceiling-value"><strong>{capacity.isPending ? <Skeleton width={28} height={24} /> : ceilings?.platform_calls ?? '—'}</strong><span>Platform calls</span></div>
      <div className="platform-capacity-ceiling-value"><strong>{capacity.isPending ? <Skeleton width={28} height={24} /> : ceilings?.runtime_calls ?? '—'}</strong><span>Runtime calls</span></div>
    </Paper>
    {exceedsCeiling && <Alert severity="info">Some plans exceed the current service safeguards. Those accounts can still be limited by the lower platform or runtime ceiling; raise service capacity before offering that concurrency.</Alert>}

    <section className="platform-capacity-section">
      <div className="platform-capacity-section-heading"><div><span className="eyebrow">Reusable plans</span>
        <Typography component="h2">Concurrency tiers</Typography>
        <Typography variant="body2" color="text.secondary">Each account has one shared allowance across all its workspaces. New accounts receive the default plan.</Typography></div>
        <Button variant="contained" startIcon={<Plus size={16} />} onClick={openNewPlan} disabled={capacity.isPending}>Create plan</Button></div>
      {capacity.isPending ? <div className="platform-capacity-plan-grid">
        {Array.from({ length: 4 }, (_, i) => <Paper key={i} className="platform-capacity-plan platform-capacity-plan-skeleton" elevation={0} aria-hidden="true">
          <div className="platform-capacity-plan-top"><Skeleton variant="rounded" width={38} height={38} />
            <div className="platform-capacity-plan-name"><Skeleton width={96} height={17} /><Skeleton width={124} height={20} /></div>
            <div className="platform-capacity-plan-actions"><Skeleton variant="circular" width={24} height={24} /><Skeleton variant="circular" width={24} height={24} /></div></div>
          <div className="platform-capacity-plan-metrics"><div className="platform-capacity-plan-limit"><Skeleton width={36} height={28} /><Skeleton width={82} height={12} /></div>
            <div className="platform-capacity-plan-limit"><Skeleton width={36} height={28} /><Skeleton width={112} height={12} /></div></div>
          <div className="platform-capacity-plan-footer"><Skeleton width={80} height={15} /><Skeleton width={94} height={28} /></div>
        </Paper>)}
      </div> : <div className="platform-capacity-plan-grid">
        {plans.map(plan => <Paper className={`platform-capacity-plan${plan.is_default ? ' is-default' : ''}`} elevation={0} key={plan.plan_id}>
          <div className="platform-capacity-plan-top"><span className="platform-capacity-plan-icon"><Layers3 size={18} /></span>
            <div className="platform-capacity-plan-name"><strong>{plan.label}</strong>{plan.is_default && <Chip size="small" label="Default for new accounts" color="primary" />}</div>
            <div className="platform-capacity-plan-actions">
              <Tooltip title="Edit plan"><IconButton size="small" aria-label={`Edit ${plan.label} plan`} onClick={() => openEditPlan(plan)}><Pencil size={15} /></IconButton></Tooltip>
              <Tooltip title={plan.is_default ? 'Choose another default first' : plan.account_count ? 'Move assigned accounts first' : 'Delete plan'}>
                <span><IconButton size="small" aria-label={`Delete ${plan.label} plan`} disabled={plan.is_default || plan.account_count > 0 || deletePlan.isPending}
                  onClick={() => deletePlan.mutate(plan.plan_id)}><Trash2 size={15} /></IconButton></span>
              </Tooltip>
            </div>
          </div>
          <div className="platform-capacity-plan-metrics">
            <div className="platform-capacity-plan-limit"><strong>{plan.concurrent_calls.toLocaleString()}</strong><span>concurrent calls</span></div>
            <div className="platform-capacity-plan-limit"><strong>{plan.call_starts_per_minute.toLocaleString()}</strong><span>call starts per minute</span></div>
          </div>
          <div className="platform-capacity-plan-footer"><span><Users size={14} /> {plan.account_count} accounts</span>
            {!plan.is_default && <Button size="small" variant="text" disabled={setDefault.isPending}
              onClick={() => setDefault.mutate(plan.plan_id)}>Set as default</Button>}
          </div>
        </Paper>)}
      </div>}
    </section>

    <Paper className="platform-call-capacity-workspaces" elevation={0}>
      <div className="platform-capacity-section-heading"><div><span className="eyebrow">Customer mapping</span>
        <Typography component="h2">Account assignments</Typography>
        <Typography variant="body2" color="text.secondary">Assign one shared plan to an account. Every workspace owned by that account uses the same limits.</Typography></div>
        {capacity.isPending ? <Skeleton variant="rounded" width={84} height={24} /> : <Chip size="small" label={`${accounts.length} accounts`} />}</div>
      {capacity.isPending ? <TableLoadingSkeleton columns={4} rows={5} label="Loading account assignments" /> : accounts.length ?
        <ResizableTable id="platform-call-capacity" className="platform-call-capacity-table" minWidth={900} columns={[
          { id: 'account', label: 'Account · workspaces', width: 300, minWidth: 220 },
          { id: 'open', label: 'Calls in use', width: 150, minWidth: 120 },
          { id: 'starts', label: 'Starts this minute', width: 180, minWidth: 150 },
          { id: 'limit', label: 'Plan limits', width: 190, minWidth: 160 },
          { id: 'plan', label: 'Assigned plan', width: 240, minWidth: 200 },
        ]} sort={accountSort.sort} onSort={accountSort.onSort}><tbody>{accountSort.rows.map(account => <tr key={account.account_id}>
          <td><strong>{account.label}</strong>{account.email && <small className="platform-capacity-workspace-id">{account.email}</small>}
            <small className="platform-capacity-workspace-id">{account.workspaces.map(workspace => workspace.label).join(' · ')}</small></td>
          <td><strong>{account.open_calls}</strong><small className="platform-capacity-workspace-id">{account.available_calls} available across account</small></td>
          <td><strong>{account.call_starts_this_minute} / {account.call_starts_per_minute}</strong><small className="platform-capacity-workspace-id">calls started in rolling 60s</small></td>
          <td>{account.concurrent_calls} concurrent · {account.call_starts_per_minute}/min</td>
          <td><div className="platform-capacity-assignment-cell">
            <TextField select size="small" label="Capacity plan" value={account.plan_id}
              disabled={assignPlan.isPending} onChange={event => assignPlan.mutate({ accountId: account.account_id, planId: event.target.value })}>
              {plans.map(plan => <MenuItem key={plan.plan_id} value={plan.plan_id}>{plan.label} · {plan.concurrent_calls} concurrent · {plan.call_starts_per_minute}/min</MenuItem>)}
            </TextField><Chip size="small" variant="outlined" label={sourceLabel(account.assignment_source)} />
          </div></td>
        </tr>)}</tbody></ResizableTable> : <div className="platform-capacity-empty">No customer accounts yet. New accounts will inherit the default plan.</div>}
    </Paper>

    <Dialog open={dialogOpen} onClose={() => { if (!savePlan.isPending) { setDialogOpen(false); setEditing(null); } }} fullWidth maxWidth="xs">
      <DialogTitle>{editing ? 'Edit capacity plan' : 'Create capacity plan'}</DialogTitle>
      <DialogContent className="platform-capacity-dialog-content">
        <Typography variant="body2" color="text.secondary">One account plan is shared by all workspaces owned by that account.</Typography>
        <TextField autoFocus label="Plan name" value={planName} onChange={event => setPlanName(event.target.value)} inputProps={{ maxLength: 60 }} />
        <TextField label="Concurrent calls per account" type="number" value={callLimit}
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
