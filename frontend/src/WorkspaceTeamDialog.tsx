import { useState } from 'react';
import { Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, FormControl, IconButton, InputLabel,
  MenuItem, Select, Stack, TextField, Typography } from '@mui/material';
import { Trash2 } from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { addWorkspaceMember, errorMessage, getWorkspaceMembers, removeWorkspaceMember, updateWorkspaceMember, WorkspaceRole } from './api';
import { useToast } from './ToastProvider';
import { LoadingState } from './LoadingState';

const roleLabel: Record<WorkspaceRole, string> = { owner: 'Owner', admin: 'Admin', member: 'Member', viewer: 'Viewer' };

export default function WorkspaceTeamDialog({ open, onClose, workspaceId }: { open: boolean; onClose: () => void; workspaceId: string }) {
  const notify = useToast();
  const client = useQueryClient();
  const [email, setEmail] = useState('');
  const team = useQuery({ queryKey: ['workspace-members', workspaceId], queryFn: () => getWorkspaceMembers(workspaceId), enabled: open });
  const refresh = () => client.invalidateQueries({ queryKey: ['workspace-members', workspaceId] });
  const add = useMutation({ mutationFn: () => addWorkspaceMember(workspaceId, email, 'member'),
    onSuccess: () => { setEmail(''); void refresh(); notify('Member added.', 'success'); }, onError: e => notify(errorMessage(e), 'error') });
  const changeRole = useMutation({ mutationFn: ({ userId, role }: { userId: string; role: WorkspaceRole }) => updateWorkspaceMember(workspaceId, userId, role),
    onSuccess: () => { void refresh(); notify('Role updated.', 'success'); }, onError: e => notify(errorMessage(e), 'error') });
  const remove = useMutation({ mutationFn: (userId: string) => removeWorkspaceMember(workspaceId, userId),
    onSuccess: () => { void refresh(); notify('Member removed.', 'success'); }, onError: e => notify(errorMessage(e), 'error') });
  const actorRole = team.data?.current_role;
  return <Dialog open={open} onClose={onClose} fullWidth maxWidth="sm">
    <DialogTitle>Workspace team</DialogTitle>
    <DialogContent>
      <Typography color="text.secondary" variant="body2" sx={{ mb: 2 }}>Manage who can access this workspace. Members need an existing ChiefVoice account.</Typography>
      {team.isError && <Alert severity="error" sx={{ mb: 2 }}>{errorMessage(team.error)}</Alert>}
      {team.isPending ? <LoadingState label="Loading members…" variant="inline" /> : <Stack spacing={1}>
        {team.data?.members.map(member => <div className="team-member-row" key={member.id}>
          <div className="team-member-copy"><strong>{member.display_name}</strong><small>{member.email}</small></div>
          <FormControl size="small" className="team-role-select"><InputLabel>Role</InputLabel>
            <Select label="Role" value={member.role} disabled={member.role === 'owner' || (actorRole === 'admin' && member.role === 'admin') || changeRole.isPending}
              onChange={event => changeRole.mutate({ userId: member.id, role: event.target.value as WorkspaceRole })}>
              {(actorRole === 'owner' ? ['admin', 'member', 'viewer'] : ['member', 'viewer']).map(role =>
                <MenuItem key={role} value={role}>{roleLabel[role as WorkspaceRole]}</MenuItem>)}
              {member.role === 'owner' && <MenuItem value="owner">Owner</MenuItem>}
              {actorRole === 'admin' && member.role === 'admin' && <MenuItem value="admin">Admin</MenuItem>}
            </Select>
          </FormControl>
          {member.role !== 'owner' && !(actorRole === 'admin' && member.role === 'admin') &&
            <IconButton aria-label={`Remove ${member.display_name}`} title="Remove member" disabled={remove.isPending}
              onClick={() => remove.mutate(member.id)}><Trash2 size={17} /></IconButton>}
        </div>)}
      </Stack>}
      {(actorRole === 'owner' || actorRole === 'admin') && <form className="team-add-form" onSubmit={event => { event.preventDefault(); add.mutate(); }}>
        <TextField type="email" size="small" label="Existing account email" value={email} onChange={event => setEmail(event.target.value)} />
        <Button type="submit" variant="contained" disabled={!email || add.isPending}>
          {add.isPending ? <LoadingState label="Adding member…" variant="compact" className="app-loading-button" /> : 'Add member'}
        </Button>
      </form>}
    </DialogContent>
    <DialogActions><Button onClick={onClose}>Done</Button></DialogActions>
  </Dialog>;
}
