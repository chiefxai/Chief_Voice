import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Alert, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, IconButton,
  MenuItem, Paper, Stack, TextField, Typography,
} from '@mui/material';
import { Plus, Trash2 } from 'lucide-react';
import { api, customerPath, errorMessage, getMCPServers, MCPServer } from './api';
import MCPMark from './MCPMark';
import { useToast } from './ToastProvider';
import { usePermissions } from './Permissions';
import { LoadingState } from './LoadingState';
import { ResourceGridSkeleton } from './ResourceGridSkeleton';
import TruncatedCardTitle from './TruncatedCardTitle';

type Draft = { name: string; transport: 'http' | 'sse'; url: string; token_env: string };
const emptyDraft = (): Draft => ({ name: '', transport: 'http', url: '', token_env: '' });

export default function MCPServersPage({ createRequest, onCreateHandled }: {
  createRequest: number; onCreateHandled: () => void;
}) {
  const notify = useToast();
  const { canWrite } = usePermissions();
  const client = useQueryClient();
  const query = useQuery({ queryKey: ['mcp-servers'], queryFn: getMCPServers });
  const [editing, setEditing] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft>(emptyDraft());
  const [removeTarget, setRemoveTarget] = useState<MCPServer | null>(null);
  const refresh = () => { void client.invalidateQueries({ queryKey: ['mcp-servers'] }); };
  const save = useMutation({ mutationFn: async () => editingId
    ? api.put(`${customerPath}/mcp-servers/${editingId}`, draft)
    : api.post(`${customerPath}/mcp-servers`, draft),
  onSuccess: () => { setEditing(false); setEditingId(null); refresh(); notify('MCP server saved.', 'success'); },
  onError: error => notify(errorMessage(error), 'error') });
  const remove = useMutation({ mutationFn: async (id: string) => api.delete(`${customerPath}/mcp-servers/${id}`),
    onSuccess: () => { setRemoveTarget(null); refresh(); notify('MCP server deleted.', 'success'); },
    onError: error => notify(errorMessage(error), 'error') });
  function openEditor(server?: MCPServer) {
    setEditingId(server?.id || null);
    setDraft(server ? { name: server.name, transport: server.transport, url: server.url, token_env: server.token_env || '' } : emptyDraft());
    setEditing(true);
  }
  useEffect(() => {
    if (createRequest > 0) { openEditor(); onCreateHandled(); }
  }, [createRequest]);

  return <div className="resource-page mcp-page">
    {query.isPending ? <ResourceGridSkeleton className="mcp-server-grid" label="Loading MCP servers" />
      : query.data?.length ? <div className="resource-card-grid mcp-server-grid">{query.data.map(server => <Paper className="resource-card mcp-server-card" key={server.id} elevation={0}>
          <div className="mcp-server-heading">
            <span className="mcp-server-icon"><MCPMark size={25} /></span>
            <div className="mcp-server-title"><h2><TruncatedCardTitle>{server.name}</TruncatedCardTitle></h2><span>Model Context Protocol server</span></div>
            <Chip size="small" label={server.transport === 'http' ? 'Streamable HTTP' : 'SSE'} />
          </div>
          <div className="mcp-server-endpoint"><span>Endpoint</span><strong title={server.url}>{server.url}</strong></div>
          <div className="mcp-server-auth"><span>Authentication</span><strong className={server.token_env ? 'is-configured' : ''}>
            {server.token_env ? 'Credential configured' : 'No credential configured'}</strong></div>
          <div className="mcp-server-actions">{canWrite && <Button variant="outlined" onClick={() => openEditor(server)}>Edit server</Button>}
            {canWrite && <IconButton aria-label={`Delete ${server.name}`} title="Delete" color="error" disabled={remove.isPending}
              onClick={() => setRemoveTarget(server)}><Trash2 size={17} /></IconButton>}</div>
        </Paper>)}</div> : <div className="resource-empty mcp-empty">
          <span className="mcp-empty-icon"><MCPMark size={28} /></span>
          <Typography variant="h6" fontWeight={650}>No MCP servers configured</Typography>
          <Typography color="text.secondary">Add a reusable MCP connection and attach it to a post-call agent.</Typography>
          {canWrite && <Button variant="contained" startIcon={<Plus size={16} />} onClick={() => openEditor()}>Add MCP server</Button>}
        </div>}

    <Dialog open={editing} onClose={() => !save.isPending && setEditing(false)} fullWidth maxWidth="sm"
      className="form-overlay-dialog">
      <DialogTitle>{editingId ? 'Edit MCP server' : 'Add MCP server'}</DialogTitle>
      <DialogContent dividers><Stack spacing={2} sx={{ pt: 1 }}>
        <TextField autoFocus label="Server name" placeholder="crm-tools" value={draft.name}
          onChange={event => setDraft({ ...draft, name: event.target.value })}
          helperText="Use letters, numbers, hyphens, or underscores. Names must be unique in this workspace." />
        <TextField select label="Transport" value={draft.transport}
          onChange={event => setDraft({ ...draft, transport: event.target.value as 'http' | 'sse' })}>
          <MenuItem value="http">Streamable HTTP</MenuItem><MenuItem value="sse">SSE</MenuItem>
        </TextField>
        <TextField label="MCP server URL" placeholder="https://mcp.example.com/mcp" value={draft.url}
          onChange={event => setDraft({ ...draft, url: event.target.value })}
          helperText="Remote servers must use HTTPS. HTTP is allowed for localhost development." />
        <TextField label="Bearer token environment variable" placeholder="CRM_MCP_TOKEN" value={draft.token_env}
          onChange={event => setDraft({ ...draft, token_env: event.target.value.toUpperCase() })}
          helperText="Optional. Put the secret in the backend environment; save only its uppercase variable name here." />
      </Stack></DialogContent>
      <DialogActions><Button disabled={save.isPending} onClick={() => setEditing(false)}>Cancel</Button>
        <Button variant="contained" disabled={!draft.name.trim() || !draft.url.trim() || save.isPending} onClick={() => save.mutate()}>
          {save.isPending ? <LoadingState label="Saving…" variant="compact" className="app-loading-button" /> : editingId ? 'Save changes' : 'Add server'}
        </Button></DialogActions>
    </Dialog>

    <Dialog open={!!removeTarget} onClose={() => !remove.isPending && setRemoveTarget(null)}>
      <DialogTitle>Delete MCP server?</DialogTitle>
      <DialogContent><Typography>Delete {removeTarget?.name} from this workspace?</Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>Remove it from all agents first.</Typography>
      </DialogContent>
      <DialogActions><Button disabled={remove.isPending} onClick={() => setRemoveTarget(null)}>Cancel</Button>
        <Button color="error" disabled={remove.isPending} onClick={() => removeTarget && remove.mutate(removeTarget.id)}>
          {remove.isPending ? <LoadingState label="Deleting…" variant="compact" className="app-loading-button" /> : 'Delete'}
        </Button></DialogActions>
    </Dialog>
  </div>;
}
