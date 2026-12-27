import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, Paper, TextField, Typography } from '@mui/material';
import { Plus, RefreshCw, WalletCards } from 'lucide-react';
import { allocatePlatformCredits, errorMessage, getPlatformCredits } from './api';
import type { PlatformCreditUser } from './api';
import { LoadingState } from './LoadingState';
import { ResizableTable } from './ResizableTable';
import { TableLoadingSkeleton } from './TableLoadingSkeleton';
import PlatformAdminPageHeader from './PlatformAdminPageHeader';
import { useToast } from './ToastProvider';

export default function PlatformCreditsPage() {
  const notify = useToast();
  const client = useQueryClient();
  const credits = useQuery({ queryKey: ['platform-credits'], queryFn: getPlatformCredits });
  const [selected, setSelected] = useState<PlatformCreditUser | null>(null);
  const [amount, setAmount] = useState('');
  const [description, setDescription] = useState('Manual credit allocation');
  const allocate = useMutation({
    mutationFn: () => selected ? allocatePlatformCredits({ user_id: selected.user_id, amount, description }) : Promise.reject(new Error('Select a user')),
    onSuccess: () => {
      setSelected(null); setAmount(''); setDescription('Manual credit allocation');
      void client.invalidateQueries({ queryKey: ['platform-credits'] });
      notify('Credits allocated.', 'success');
    },
    onError: error => notify(errorMessage(error), 'error'),
  });
  const currency = credits.data?.currency || 'USD';
  const money = (value: number) => {
    try { return new Intl.NumberFormat(undefined, { style: 'currency', currency }).format(value); }
    catch { return `${currency} ${value.toFixed(2)}`; }
  };
  const openGrant = (user: PlatformCreditUser) => { setSelected(user); setAmount(''); setDescription('Manual credit allocation'); };

  return <div className="platform-admin-page platform-credits-page">
    <PlatformAdminPageHeader eyebrow="Platform administration" title="Credits"
      description="Allocate a shared balance to each account owner. Their workspaces draw from the same credits."
      actions={<IconButton className="platform-admin-refresh" aria-label="Refresh credits" title="Refresh credits"
        disabled={credits.isFetching} onClick={() => { void client.invalidateQueries({ queryKey: ['platform-credits'] }); }}><RefreshCw size={17} /></IconButton>} />
    {credits.isError && <Alert severity="error">Could not load user credits. {errorMessage(credits.error)}</Alert>}
    <Paper className="platform-credits-panel" elevation={0}>
      <div className="platform-credits-heading"><div><span className="platform-credits-icon"><WalletCards size={19} /></span>
        <div><Typography component="h2">User balances</Typography>
          <Typography variant="body2" color="text.secondary">One shared balance per owner, available to every workspace they own.</Typography></div>
      </div><Typography variant="caption">{credits.data?.users.length ?? 0} users · {currency}</Typography></div>
      {credits.isPending ? <TableLoadingSkeleton columns={5} rows={6} label="Loading user credit balances" /> :
        <ResizableTable id="platform-credits" className="platform-credits-table" minWidth={760} columns={[
          { id: 'user', label: 'User and workspaces', width: 310, minWidth: 220 },
          { id: 'allocated', label: `Allocated (${currency})`, width: 150, minWidth: 120 },
          { id: 'used', label: `Used (${currency})`, width: 140, minWidth: 110 },
          { id: 'balance', label: `Available (${currency})`, width: 150, minWidth: 120 },
          { id: 'action', label: '', width: 120, minWidth: 100 },
        ]}><tbody>{(credits.data?.users || []).map(user => <tr key={user.user_id}>
          <td><strong>{user.display_name || user.email}</strong><small className="platform-credits-id">{user.email}</small>
            <small className="platform-credits-workspaces">{user.workspaces.map(workspace => workspace.label).join(' · ') || 'No owned workspaces'}</small></td>
          <td>{money(user.allocated)}</td><td>{money(user.used)}</td>
          <td className={user.balance < 0 ? 'platform-credit-negative' : ''}>{money(user.balance)}</td>
          <td><Button size="small" variant="outlined" startIcon={<Plus size={15} />} onClick={() => openGrant(user)}>Allocate</Button></td>
        </tr>)}</tbody></ResizableTable>}
      {!credits.isPending && credits.data && credits.data.users.length === 0 &&
        <div className="platform-credits-empty">No workspace owners are available for credit allocation.</div>}
    </Paper>
    <Dialog open={!!selected} onClose={() => !allocate.isPending && setSelected(null)} fullWidth maxWidth="xs">
      <DialogTitle>Allocate user credits</DialogTitle>
      <DialogContent className="platform-credit-dialog-content">
        <Typography variant="body2" color="text.secondary">{selected?.display_name} · shared across {selected?.workspaces.length ?? 0} owned workspaces · {currency}.</Typography>
        <TextField autoFocus label={`Amount (${currency})`} type="number" value={amount} onChange={event => setAmount(event.target.value)}
          inputProps={{ min: '0.01', step: '0.01' }} />
        <TextField label="Reason" value={description} onChange={event => setDescription(event.target.value)} inputProps={{ maxLength: 240 }} />
      </DialogContent>
      <DialogActions><Button disabled={allocate.isPending} onClick={() => setSelected(null)}>Cancel</Button>
        <Button variant="contained" disabled={allocate.isPending || !amount || Number(amount) <= 0 || !selected}
          onClick={() => allocate.mutate()}>{allocate.isPending ? <LoadingState label="Allocating…" variant="compact" className="app-loading-button" /> : 'Allocate credits'}</Button></DialogActions>
    </Dialog>
  </div>;
}
