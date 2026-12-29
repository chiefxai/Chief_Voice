import { ChangeEvent, useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Alert, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, IconButton,
  Paper, Stack, TextField, Typography,
} from '@mui/material';
import { BookOpen, FileText, Globe, Plus, Trash2 } from 'lucide-react';
import { api, customerPath, errorMessage, getKnowledgeBases, KnowledgeBaseDetail } from './api';
import { useToast } from './ToastProvider';
import { usePermissions } from './Permissions';
import { LoadingState } from './LoadingState';
import { ResourceGridSkeleton } from './ResourceGridSkeleton';
import TruncatedCardTitle from './TruncatedCardTitle';
import TruncatedCardDescription from './TruncatedCardDescription';

function encodeFile(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error('Could not read this file.'));
    reader.onload = () => {
      const value = String(reader.result || '');
      const comma = value.indexOf(',');
      resolve(comma >= 0 ? value.slice(comma + 1) : value);
    };
    reader.readAsDataURL(file);
  });
}

function fileSize(bytes: number) {
  if (!bytes) return '—';
  return bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

export default function KnowledgeBasePage({ createRequest, onCreateHandled }: {
  createRequest: number; onCreateHandled: () => void;
}) {
  const notify = useToast();
  const { canWrite } = usePermissions();
  const client = useQueryClient();
  const query = useQuery({ queryKey: ['knowledge-bases'], queryFn: getKnowledgeBases });
  const [editing, setEditing] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [activeId, setActiveId] = useState<string | null>(null);
  const [removeTarget, setRemoveTarget] = useState<{ id: string; name: string } | null>(null);
  const [url, setUrl] = useState('');
  const [urlLabel, setUrlLabel] = useState('');
  const detail = useQuery({ queryKey: ['knowledge-base', activeId],
    queryFn: async () => (await api.get<KnowledgeBaseDetail>(`${customerPath}/knowledge-bases/${activeId}`, {
      params: { limit: 100, offset: 0 },
    })).data,
    enabled: !!activeId });
  const refresh = () => {
    void client.invalidateQueries({ queryKey: ['knowledge-bases'] });
    if (activeId) void client.invalidateQueries({ queryKey: ['knowledge-base', activeId] });
  };
  const save = useMutation({ mutationFn: async () => editingId
    ? (await api.put(`${customerPath}/knowledge-bases/${editingId}`, { name, description })).data
    : (await api.post(`${customerPath}/knowledge-bases`, { name, description })).data,
  onSuccess: () => { setEditing(false); setEditingId(null); refresh(); notify('Knowledge base saved.', 'success'); },
  onError: error => notify(errorMessage(error), 'error') });
  const remove = useMutation({ mutationFn: async (baseId: string) => api.delete(`${customerPath}/knowledge-bases/${baseId}`),
    onSuccess: () => { setRemoveTarget(null); refresh(); notify('Knowledge base deleted.', 'success'); },
    onError: error => notify(errorMessage(error), 'error') });
  const addUrl = useMutation({ mutationFn: async () => api.post(`${customerPath}/knowledge-bases/${activeId}/sources/urls`,
    { label: urlLabel, url }), onSuccess: () => { setUrl(''); setUrlLabel(''); refresh(); notify('URL source saved.', 'success'); },
    onError: error => notify(errorMessage(error), 'error') });
  const addFile = useMutation({ mutationFn: async (file: File) => api.post(`${customerPath}/knowledge-bases/${activeId}/sources/files`, {
    name: file.name, content_type: file.type || 'application/octet-stream', content_base64: await encodeFile(file),
  }), onSuccess: () => { refresh(); notify('File saved.', 'success'); }, onError: error => notify(errorMessage(error), 'error') });
  const removeSource = useMutation({ mutationFn: async (sourceId: string) =>
    api.delete(`${customerPath}/knowledge-bases/${activeId}/sources/${sourceId}`),
  onSuccess: () => { refresh(); notify('Source removed.', 'success'); }, onError: error => notify(errorMessage(error), 'error') });

  function openCreate(base?: { id: string; name: string; description: string }) {
    setEditingId(base?.id || null); setName(base?.name || ''); setDescription(base?.description || ''); setEditing(true);
  }
  useEffect(() => {
    if (createRequest > 0) { openCreate(); onCreateHandled(); }
  }, [createRequest]);

  return <div className="resource-page knowledge-page">
    {query.isPending ? <ResourceGridSkeleton className="knowledge-grid" label="Loading knowledge bases" />
      : query.data?.length ? <div className="resource-card-grid knowledge-grid">{query.data.map(base => <Paper key={base.id} className="resource-card knowledge-card" elevation={0}>
        <div className="knowledge-card-heading">
          <span className="knowledge-card-icon"><BookOpen size={20} /></span>
          <div className="knowledge-card-main"><h2><TruncatedCardTitle>{base.name}</TruncatedCardTitle></h2>
            <TruncatedCardDescription>{base.description || 'Add a description to help your team understand this collection.'}</TruncatedCardDescription></div>
          <div className="knowledge-card-tools">
            <IconButton aria-label={`Edit ${base.name}`} title="Edit" disabled={!canWrite} onClick={() => openCreate(base)}><span className="knowledge-edit-mark">✎</span></IconButton>
            <IconButton aria-label={`Delete ${base.name}`} title="Delete" color="error" disabled={!canWrite || remove.isPending}
              onClick={() => setRemoveTarget({ id: base.id, name: base.name })}><Trash2 size={17} /></IconButton>
          </div>
        </div>
        <div className="knowledge-card-summary">
          <div className="knowledge-card-source-total"><span>Sources</span><strong>{base.source_count}</strong></div>
          <Chip size="small" className={base.source_count ? 'knowledge-ready-chip' : 'knowledge-empty-chip'}
            label={base.source_count ? 'Ready to use' : 'Add sources'} />
        </div>
        <div className="knowledge-card-actions">
          <Button variant="outlined" onClick={() => setActiveId(base.id)} startIcon={<FileText size={15} />}>Manage sources</Button>
          <span className="knowledge-card-source-note">Files and links for your agents</span>
        </div>
      </Paper>)}</div> : <div className="resource-empty knowledge-empty">
        <span className="knowledge-empty-icon"><BookOpen size={25} /></span>
        <Typography variant="h6" fontWeight={650}>No knowledge bases yet</Typography>
        <Typography color="text.secondary">Create a collection, then add files and URLs for your workspace.</Typography>
        {canWrite && <Button variant="contained" startIcon={<Plus size={16} />} onClick={() => openCreate()}>Create knowledge base</Button>}
      </div>}

    <Dialog open={editing} onClose={() => !save.isPending && setEditing(false)} fullWidth maxWidth="sm"
      className="form-overlay-dialog">
      <DialogTitle>{editingId ? 'Edit knowledge base' : 'Create knowledge base'}</DialogTitle>
      <DialogContent dividers><Stack spacing={2} sx={{ pt: 1 }}>
        <TextField autoFocus label="Name" value={name} onChange={event => setName(event.target.value)} inputProps={{ maxLength: 100 }} />
        <TextField label="Description" value={description} onChange={event => setDescription(event.target.value)} multiline minRows={3}
          helperText="Describe what this collection contains." inputProps={{ maxLength: 2000 }} />
      </Stack></DialogContent>
      <DialogActions><Button onClick={() => setEditing(false)} disabled={save.isPending}>Cancel</Button>
        <Button variant="contained" disabled={!name.trim() || save.isPending} onClick={() => save.mutate()}>
          {save.isPending ? <LoadingState label="Saving…" variant="compact" className="app-loading-button" /> : editingId ? 'Save changes' : 'Create'}</Button></DialogActions>
    </Dialog>

    <Dialog open={!!removeTarget} onClose={() => !remove.isPending && setRemoveTarget(null)}>
      <DialogTitle>Delete knowledge base?</DialogTitle>
      <DialogContent><Typography>Delete {removeTarget?.name} and its saved source records?</Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>Remove it from any agents first.</Typography>
      </DialogContent>
      <DialogActions><Button disabled={remove.isPending} onClick={() => setRemoveTarget(null)}>Cancel</Button>
        <Button color="error" disabled={remove.isPending} onClick={() => removeTarget && remove.mutate(removeTarget.id)}>
          {remove.isPending ? <LoadingState label="Deleting…" variant="compact" className="app-loading-button" /> : 'Delete'}
        </Button></DialogActions>
    </Dialog>

    <Dialog open={!!activeId} onClose={() => setActiveId(null)} fullWidth maxWidth="md">
      <DialogTitle>{detail.data?.name || 'Knowledge base sources'}</DialogTitle>
      <DialogContent dividers>
        {detail.isPending ? <LoadingState label="Loading knowledge sources…" variant="section" /> : detail.isError
          ? <Typography color="text.secondary">Knowledge sources are unavailable. Check the notification and refresh.</Typography> : <>
        <Alert severity="info" sx={{ mb: 2 }}>Readable text files and public HTTPS pages are included in post-call evaluations. Binary document extraction is not enabled yet.</Alert>
        <Stack spacing={1.5}>
          <Typography variant="subtitle1" fontWeight={650}>Add a URL</Typography>
          <div className="knowledge-source-form">
            <TextField label="Source name" value={urlLabel} onChange={event => setUrlLabel(event.target.value)} />
            <TextField label="URL" placeholder="https://example.com/help" value={url} onChange={event => setUrl(event.target.value)} />
            <Button variant="outlined" startIcon={<Plus size={15} />} disabled={!canWrite || !urlLabel.trim() || !url.trim() || addUrl.isPending}
              onClick={() => addUrl.mutate()}>Add URL</Button>
          </div>
          <div className="knowledge-upload-row"><div><Typography variant="subtitle1" fontWeight={650}>Add files</Typography>
            <Typography variant="caption" color="text.secondary">Upload files up to 10 MB each.</Typography></div>
            <Button component="label" variant="outlined" startIcon={<Plus size={15} />} disabled={!canWrite || addFile.isPending}>
              {addFile.isPending ? <LoadingState label="Uploading…" variant="compact" className="app-loading-button" /> : 'Choose file'}
              <input hidden type="file" onChange={(event: ChangeEvent<HTMLInputElement>) => {
                const file = event.target.files?.[0]; if (file) addFile.mutate(file); event.target.value = '';
              }} />
            </Button>
          </div>
        </Stack>
        <div className="knowledge-source-list">
          <Typography variant="subtitle1" fontWeight={650}>Sources</Typography>
          {!detail.data?.sources.length ? <Typography color="text.secondary" variant="body2">No sources have been added.</Typography>
            : detail.data.sources.map(source => <div className="knowledge-source" key={source.id}>
              <span className="knowledge-source-type">{source.kind === 'url' ? <Globe size={17} /> : <FileText size={17} />}</span>
              <div className="knowledge-source-copy"><strong>{source.label}</strong>
                <small>{source.kind === 'url' ? source.url : `${source.content_type || 'File'} · ${fileSize(source.size_bytes)}`}</small></div>
              <Chip size="small" label="Saved" />
              <IconButton aria-label={`Remove ${source.label}`} size="small" color="error" disabled={!canWrite || removeSource.isPending}
                onClick={() => removeSource.mutate(source.id)}><Trash2 size={15} /></IconButton>
            </div>)}
        </div>
        </>}
      </DialogContent>
      <DialogActions><Button onClick={() => setActiveId(null)}>Close</Button></DialogActions>
    </Dialog>
  </div>;
}
