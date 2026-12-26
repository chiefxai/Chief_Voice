import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Activity, AudioLines, Cable, KeyRound, Mic, Phone, Radio, Sparkles } from 'lucide-react';
import { Alert, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Paper, Switch, TextField, Typography } from '@mui/material';
import { addPlatformModel, deletePlatformProviderCredentials, errorMessage, getPlatformCatalog,
  retirePlatformModel, saveLangChainCapabilities, savePlatformProviderCredentials,
  setPlatformModelDefault, type PlatformAgentCapabilities, type PlatformCatalog, type PlatformCatalogAgent,
  type PlatformStage, type PlatformStageProvider, type PlatformTelephonyProvider } from './api';
import { LoadingState } from './LoadingState';
import { stageModelLabel } from './stageModelLabel';
import { useToast } from './ToastProvider';

export type PlatformCatalogCategory = 'Agents' | 'LLM' | 'STT' | 'TTS' | 'Telephony';

const descriptions: Record<PlatformCatalogCategory, string> = {
  Agents: 'Voice runtimes and post-call agent engines registered with the platform.',
  LLM: 'Language model providers and IDs. Set defaults and migrate agents before retiring a model.',
  STT: 'Speech recognition providers and IDs. Set defaults and migrate agents before retiring a model.',
  TTS: 'Speech synthesis providers and IDs. Set defaults and migrate agents before retiring a model.',
  Telephony: 'Carrier integrations and supported calling capabilities.',
};
const icons = { Agents: Sparkles, LLM: Activity, STT: Mic, TTS: AudioLines, Telephony: Phone };

export default function PlatformCatalogPage({ category }: { category: PlatformCatalogCategory }) {
  const client = useQueryClient();
  const notify = useToast();
  const query = useQuery({ queryKey: ['platform-catalog'], queryFn: getPlatformCatalog });
  const updateCapabilities = useMutation({
    mutationFn: saveLangChainCapabilities,
    onSuccess: capabilities => {
      client.setQueryData<PlatformCatalog>(['platform-catalog'], current => current ? {
        ...current,
        agents: current.agents.map(agent => agent.id === 'langchain' ? { ...agent, capabilities } : agent),
      } : current);
      notify('LangChain capabilities updated.', 'success');
    },
    onError: error => notify(errorMessage(error), 'error'),
  });
  const Icon = icons[category];
  const entries = category === 'Agents' ? query.data?.agents : query.data?.[category.toLowerCase() as 'llm' | 'stt' | 'tts' | 'telephony'];

  return <div className="platform-admin-page platform-catalog-page">
    <div className="platform-admin-page-heading">
      <div><span className="eyebrow">Platform catalog</span>
        <Typography component="h1">{category}</Typography>
        <Typography variant="body2" color="text.secondary">{descriptions[category]}</Typography>
      </div>
      <span className="platform-admin-heading-icon"><Icon size={20} /></span>
    </div>
    {query.isError && <Alert severity="error">Could not load the platform catalog. {errorMessage(query.error)}</Alert>}
    {query.isPending ? <LoadingState label={`Loading ${category.toLowerCase()} catalog…`} variant="page" /> : <>
      <div className="platform-catalog-grid">
        {(entries || []).map(entry => category === 'Telephony'
          ? <TelephonyCard key={entry.id} provider={entry as PlatformTelephonyProvider} />
          : <StageCard key={entry.id} provider={entry as PlatformCatalogAgent & PlatformStageProvider} category={category}
              capabilitiesUpdating={updateCapabilities.isPending}
              onCapabilitiesChange={next => updateCapabilities.mutate(next)} />)}
      </div>
      {!entries?.length && <Paper className="platform-admin-panel platform-catalog-empty" elevation={0}>
        <Cable size={22} /><strong>No {category.toLowerCase()} integrations registered</strong>
        <span>Register an integration in the backend provider catalog to make it available here.</span>
      </Paper>}
      <div className="platform-catalog-note"><Radio size={15} /> Provider integrations are registered by the backend. Pricing is configured separately under Pricing.</div>
    </>}
  </div>;
}

function StageCard({ provider, category, capabilitiesUpdating, onCapabilitiesChange }: {
  provider: PlatformCatalogAgent & PlatformStageProvider;
  category: PlatformCatalogCategory;
  capabilitiesUpdating: boolean;
  onCapabilitiesChange?: (capabilities: PlatformAgentCapabilities) => void;
}) {
  const client = useQueryClient();
  const notify = useToast();
  const stage: PlatformStage | null = category === 'STT' || category === 'TTS' || category === 'LLM'
    ? category.toLowerCase() as PlatformStage : null;
  const [newModelId, setNewModelId] = useState('');
  const [retiringModel, setRetiringModel] = useState('');
  const [replacementModelId, setReplacementModelId] = useState('');
  const [credentialsOpen, setCredentialsOpen] = useState(false);
  const [removeCredentialsOpen, setRemoveCredentialsOpen] = useState(false);
  const [credentialValues, setCredentialValues] = useState<Record<string, string>>({});
  const invalidate = () => client.invalidateQueries({ queryKey: ['platform-catalog'] });
  const addModel = useMutation({
    mutationFn: (modelId: string) => addPlatformModel(stage!, provider.id, modelId),
    onSuccess: async () => { setNewModelId(''); await invalidate(); notify('Model registered.', 'success'); },
    onError: error => notify(errorMessage(error), 'error'),
  });
  const setDefault = useMutation({
    mutationFn: (modelId: string) => setPlatformModelDefault(stage!, provider.id, modelId),
    onSuccess: async () => { await invalidate(); notify('Default model updated.', 'success'); },
    onError: error => notify(errorMessage(error), 'error'),
  });
  const retire = useMutation({
    mutationFn: () => retirePlatformModel(stage!, provider.id, retiringModel, replacementModelId),
    onSuccess: async result => {
      setRetiringModel(''); setReplacementModelId(''); await invalidate();
      notify(`Model retired. Updated ${result.migrated_agents} agents and ${result.migrated_queued_evaluations} queued evaluations.`, 'success');
    },
    onError: error => notify(errorMessage(error), 'error'),
  });
  const saveCredentials = useMutation({
    mutationFn: (values: Record<string, string>) => savePlatformProviderCredentials(stage!, provider.id, values),
    onSuccess: async () => {
      setCredentialValues({}); setCredentialsOpen(false); await invalidate();
      notify('Provider credentials saved securely.', 'success');
    },
    onError: error => notify(errorMessage(error), 'error'),
  });
  const removeCredentials = useMutation({
    mutationFn: () => deletePlatformProviderCredentials(stage!, provider.id),
    onSuccess: async () => {
      setRemoveCredentialsOpen(false); await invalidate(); notify('Provider credentials removed.', 'success');
    },
    onError: error => notify(errorMessage(error), 'error'),
  });
  const capabilities = provider.capabilities || { mcp_tools: true, knowledge_base_context: true };
  const isLangChain = category === 'Agents' && provider.id === 'langchain';
  const modelDetails = provider.model_details || [];
  const credentialFields = provider.credential_fields || [];
  const credentialStatus = provider.credential_status;
  const activeReplacementOptions = provider.models.filter(model => model !== retiringModel);
  return <Paper className="platform-catalog-card" elevation={0}>
    <div className="platform-catalog-card-top"><span className="platform-catalog-provider-icon">{category === 'Agents' ? <Sparkles size={18} /> : <Activity size={18} />}</span>
      <Chip size="small" label={provider.kind || category} /></div>
    <Typography component="h2">{provider.label}</Typography>
    <span className="platform-catalog-id">{provider.id}</span>
    {stage && <div className="platform-model-admin">
      {stage === 'stt' && provider.id === 'sherpa' && <Alert severity="info" sx={{ mb: 1.5 }}>
        Private CPU service. Tamil and English are available as separate recognition models; each agent selects one model. No provider credentials are required.
      </Alert>}
      {credentialFields.length > 0 && <section className="platform-provider-credentials">
        <div className="platform-provider-credentials-copy">
          <span className="platform-provider-credentials-icon"><KeyRound size={16} /></span>
          <div><strong>Provider credentials</strong>
            <small>{credentialStatus?.configured
              ? `Configured · ${credentialStatus.fields.length} credential ${credentialStatus.fields.length === 1 ? 'field' : 'fields'}`
              : 'Not configured'}</small>
          </div>
        </div>
        <div className="platform-provider-credentials-actions">
          <Button size="small" onClick={() => setCredentialsOpen(true)}>
            {credentialStatus?.configured ? 'Update' : 'Add credentials'}
          </Button>
          {credentialStatus?.configured && <Button size="small" color="inherit"
            disabled={removeCredentials.isPending} onClick={() => setRemoveCredentialsOpen(true)}>Remove</Button>}
        </div>
      </section>}
      <div className="platform-model-admin-heading"><small>Models</small><span>{provider.models.length} active</span></div>
      <div className="platform-model-admin-list">
        {modelDetails.filter(model => model.active).map(model => <div className="platform-model-row" key={model.id}>
          <div className="platform-model-name"><strong>{stage ? stageModelLabel(provider.id, model.id) : model.id}</strong>
            <span>{stageModelLabel(provider.id, model.id) !== model.id ? `${model.id} · ` : ''}{model.usage_count} agent {model.usage_count === 1 ? 'assignment' : 'assignments'}</span></div>
          <div className="platform-model-actions">
            {model.default ? <Chip size="small" label="Default" /> : <Button size="small" onClick={() => setDefault.mutate(model.id)}
              disabled={setDefault.isPending || retire.isPending}>Make default</Button>}
            <Button size="small" color="inherit" onClick={() => { setRetiringModel(model.id); setReplacementModelId(activeReplacementOptions[0] || ''); }}
              disabled={provider.models.length <= 1 || addModel.isPending || setDefault.isPending || retire.isPending}>Retire</Button>
          </div>
        </div>)}
      </div>
      <div className="platform-model-add-row">
        <TextField size="small" label="New model ID" value={newModelId}
          onChange={event => setNewModelId(event.target.value)} onKeyDown={event => {
            if (event.key === 'Enter' && newModelId.trim()) { event.preventDefault(); addModel.mutate(newModelId.trim()); }
          }} />
        <Button variant="outlined" size="small" onClick={() => addModel.mutate(newModelId.trim())}
          disabled={!newModelId.trim() || addModel.isPending}>Add model</Button>
      </div>
      {modelDetails.some(model => !model.active) && <div className="platform-model-retired-list">
        <small>Retired models</small>{modelDetails.filter(model => !model.active).map(model =>
          <div key={model.id}><span>{model.id}</span><span>Replaced by {model.replacement_model_id || 'another model'} · {model.migrated_count || 0} references moved</span></div>)}
      </div>}
      <div className="platform-model-note">Defaults affect new configurations. Retiring a model first moves saved agents and queued evaluations to an active replacement.</div>
      {category === 'TTS' && <section className="platform-tts-registry">
        <div className="platform-tts-registry-heading"><strong>Voice registry</strong>
          <span>Shared with agent creation</span></div>
        {provider.models.map(model => {
          const voices = provider.voice_catalog?.[model] || [];
          const languages = provider.language_catalog?.[model] || [];
          return <details className="platform-tts-model-registry" key={model}>
            <summary><span>{stageModelLabel(provider.id, model)}</span><span>{voices.length} voices</span></summary>
            <div className="platform-tts-registry-languages">
              <span>Supported languages</span>
              {languages.map(language => <Chip key={language.code} size="small" label={language.label} />)}
            </div>
            {voices.length ? <div className="platform-tts-voice-groups">
              {[...new Set(voices.map(voice => voice.gender || 'unspecified'))].map(gender => <section className="platform-tts-gender-list" key={gender}>
                <strong>{gender.charAt(0).toUpperCase() + gender.slice(1)}</strong>
                <div>{voices.filter(voice => (voice.gender || 'unspecified') === gender).map(voice =>
                  <span key={voice.id} title={voice.id}>
                    <b>{voice.name || voice.label}</b>
                    {voice.persona_language ? <em>{voice.persona_language}</em> : null}
                    {voice.style ? <em>{voice.style}</em> : null}
                    <code>{voice.id}</code>
                  </span>)}</div>
              </section>)}
            </div> : <span className="platform-tts-registry-empty">No voice entries are registered for this model.</span>}
          </details>;
        })}
      </section>}
      {category === 'STT' && <section className="platform-tts-registry">
        <div className="platform-tts-registry-heading"><strong>Speech language registry</strong>
          <span>Shared with agent creation and runtime validation</span></div>
        {provider.models.map(model => {
          const languages = provider.language_catalog?.[model] || [];
          return <details className="platform-tts-model-registry" key={model}>
            <summary><span>{stageModelLabel(provider.id, model)}</span><span>{languages.length} languages</span></summary>
            <div className="platform-tts-registry-languages">
              <span>Supported languages</span>
              {languages.map(language => <Chip key={language.code} size="small" label={language.label} />)}
            </div>
            {!languages.length && <span className="platform-tts-registry-empty">
              No model language capabilities are registered. Managed agents cannot use this model until they are added.
            </span>}
          </details>;
        })}
      </section>}
      {stage && credentialFields.length > 0 && <>
        <Dialog open={credentialsOpen} onClose={() => !saveCredentials.isPending && setCredentialsOpen(false)} fullWidth maxWidth="sm">
          <DialogTitle>{credentialStatus?.configured ? 'Update' : 'Add'} {provider.label} credentials</DialogTitle>
          <DialogContent>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
              Enter a new value to add or rotate a credential. Saved values are encrypted at rest and never shown again.
            </Typography>
            {credentialFields.map(field => <TextField key={field.id} fullWidth sx={{ mb: 2 }}
              label={field.label} value={credentialValues[field.id] || ''}
              type={field.id === 'api_key' ? 'password' : 'text'}
              multiline={field.id === 'service_account_json'} minRows={field.id === 'service_account_json' ? 5 : undefined}
              autoComplete="new-password" placeholder={credentialStatus?.fields.includes(field.id) ? 'Already saved · enter a new value to replace' : ''}
              onChange={event => setCredentialValues(values => ({ ...values, [field.id]: event.target.value }))}
              helperText={field.id === 'service_account_json'
                ? 'Paste the service account JSON document. It is stored only on the backend.'
                : 'Stored only on the backend; it will not be returned to the browser.'} />)}
          </DialogContent>
          <DialogActions>
            <Button onClick={() => setCredentialsOpen(false)} disabled={saveCredentials.isPending}>Cancel</Button>
            <Button variant="contained" onClick={() => saveCredentials.mutate(Object.fromEntries(
              Object.entries(credentialValues).filter(([, value]) => value.trim()),
            ))} disabled={saveCredentials.isPending || !Object.values(credentialValues).some(value => value.trim())}>
              Save credentials
            </Button>
          </DialogActions>
        </Dialog>
        <Dialog open={removeCredentialsOpen} onClose={() => !removeCredentials.isPending && setRemoveCredentialsOpen(false)} fullWidth maxWidth="xs">
          <DialogTitle>Remove provider credentials?</DialogTitle>
          <DialogContent><Typography variant="body2" color="text.secondary">
            This removes the saved {provider.label} credentials for {category}. Provider calls that require them will no longer authenticate.
          </Typography></DialogContent>
          <DialogActions>
            <Button onClick={() => setRemoveCredentialsOpen(false)} disabled={removeCredentials.isPending}>Cancel</Button>
            <Button color="error" onClick={() => removeCredentials.mutate()} disabled={removeCredentials.isPending}>Remove credentials</Button>
          </DialogActions>
        </Dialog>
      </>}
      <Dialog open={Boolean(retiringModel)} onClose={() => !retire.isPending && setRetiringModel('')} fullWidth maxWidth="xs">
        <DialogTitle>Swap and retire model</DialogTitle>
        <DialogContent>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
            Existing agent assignments will move to the replacement before {retiringModel} is hidden from new configurations.
          </Typography>
          <TextField select fullWidth label="Replacement model" value={replacementModelId}
            onChange={event => setReplacementModelId(event.target.value)}>
            {activeReplacementOptions.map(model => <MenuItem key={model} value={model}>{stage ? stageModelLabel(provider.id, model) : model}{model === provider.default_model ? ' · default' : ''}</MenuItem>)}
          </TextField>
          <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 1.5 }}>
            {modelDetails.find(model => model.id === retiringModel)?.usage_count || 0} saved agent assignments will be migrated. Queued post-call evaluations are migrated too.
          </Typography>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setRetiringModel('')} disabled={retire.isPending}>Cancel</Button>
          <Button variant="contained" color="primary" onClick={() => retire.mutate()}
            disabled={!replacementModelId || retire.isPending}>Swap and retire</Button>
        </DialogActions>
      </Dialog>
    </div>}
    {!stage && provider.models?.length > 0 && <div className="platform-catalog-models">
      <small>Models</small><div>{provider.models.map(model => <Chip key={model} size="small" variant="outlined" label={model} />)}</div>
    </div>}
    {isLangChain && onCapabilitiesChange && <div className="platform-agent-capabilities">
      <small>Post-call capabilities</small>
      <div className="platform-agent-capability-row">
        <div><strong>MCP tools</strong><span>Allow LangChain agents to call configured MCP servers.</span></div>
        <Switch size="small" checked={capabilities.mcp_tools} disabled={capabilitiesUpdating}
          onChange={(_, enabled) => onCapabilitiesChange({ ...capabilities, mcp_tools: enabled })}
          inputProps={{ 'aria-label': `${capabilities.mcp_tools ? 'Disable' : 'Enable'} LangChain MCP tools` }} />
      </div>
      <div className="platform-agent-capability-row">
        <div><strong>Knowledge base context</strong><span>Include selected knowledge bases in post-call evaluation.</span></div>
        <Switch size="small" checked={capabilities.knowledge_base_context} disabled={capabilitiesUpdating}
          onChange={(_, enabled) => onCapabilitiesChange({ ...capabilities, knowledge_base_context: enabled })}
          inputProps={{ 'aria-label': `${capabilities.knowledge_base_context ? 'Disable' : 'Enable'} LangChain knowledge base context` }} />
      </div>
    </div>}
  </Paper>;
}

function TelephonyCard({ provider }: { provider: PlatformTelephonyProvider }) {
  const capabilities = [provider.inbound && 'Inbound', provider.outbound && 'Outbound',
    provider.account_details && 'Account details', provider.provider_recording && 'Provider recording']
    .filter((item): item is string => Boolean(item));
  return <Paper className="platform-catalog-card" elevation={0}>
    <div className="platform-catalog-card-top"><span className="platform-catalog-provider-icon"><Phone size={18} /></span>
      <Chip size="small" label={provider.transports.join(', ') || 'Telephony'} /></div>
    <Typography component="h2">{provider.label}</Typography>
    <span className="platform-catalog-id">{provider.id}</span>
    <div className="platform-catalog-models"><small>Capabilities</small><div>{capabilities.map(item => <Chip key={item} size="small" variant="outlined" label={item} />)}</div></div>
  </Paper>;
}
