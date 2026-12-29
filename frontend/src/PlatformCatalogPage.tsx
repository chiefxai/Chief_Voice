import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Activity, Cable, ChevronRight, KeyRound, Phone, Radio, Sparkles, X } from 'lucide-react';
import { Alert, Button, Checkbox, Chip, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, IconButton, MenuItem, Paper, Skeleton, Switch, TextField, Typography } from '@mui/material';
import { addPlatformModel, deletePlatformProviderCredentials, errorMessage, getPlatformCatalog,
  retirePlatformModel, saveLangChainCapabilities, savePlatformProviderCredentials,
  savePlatformModelLanguages, savePlatformTTSVoices, setPlatformModelDefault,
  setPlatformProviderDefault,
  type PlatformAgentCapabilities, type PlatformCatalog, type PlatformCatalogAgent,
  type PlatformModelLanguage, type PlatformStage, type PlatformStageProvider,
  type PlatformTelephonyProvider, type PlatformTTSVoice } from './api';
import { stageModelLabel } from './stageModelLabel';
import { useToast } from './ToastProvider';

export type PlatformCatalogCategory = 'Agents' | 'LLM' | 'STT' | 'TTS' | 'Telephony';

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
  const updateProviderDefault = useMutation({
    mutationFn: ({ stage, providerId }: { stage: PlatformStage | 'telephony'; providerId: string }) =>
      setPlatformProviderDefault(stage, providerId),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ['platform-catalog'] });
      await client.invalidateQueries({ queryKey: ['agents'] });
      await client.invalidateQueries({ queryKey: ['provider-profiles'] });
      notify('Default provider updated.', 'success');
    },
    onError: error => notify(errorMessage(error), 'error'),
  });
  const entries = category === 'Agents' ? query.data?.agents : query.data?.[category.toLowerCase() as 'llm' | 'stt' | 'tts' | 'telephony'];

  return <div className="platform-admin-page platform-catalog-page">
    {query.isError && <Alert severity="error">Could not load the platform catalog. {errorMessage(query.error)}</Alert>}
    {query.isPending ? <div className="platform-catalog-grid platform-catalog-grid-skeleton" role="status" aria-label={`Loading ${category.toLowerCase()} catalog`}>
      {Array.from({ length: category === 'Telephony' ? 2 : 3 }, (_, index) => <Paper key={index} className="platform-catalog-card platform-catalog-card-skeleton" elevation={0} aria-hidden="true">
        <div className="platform-catalog-card-top"><Skeleton variant="rounded" width={30} height={30} /><Skeleton variant="rounded" width={72} height={21} /></div>
        <Skeleton width={index % 2 === 0 ? 154 : 118} height={18} />
        <Skeleton width={74} height={12} />
        <div className="platform-catalog-skeleton-chips"><Skeleton variant="rounded" width={92} height={22} /><Skeleton variant="rounded" width={118} height={22} /></div>
        <div className="platform-catalog-skeleton-footer"><Skeleton width={110} height={14} /><Skeleton width={15} height={15} /></div>
      </Paper>)}
      <div className="platform-catalog-note-skeleton" aria-hidden="true"><Skeleton variant="circular" width={15} height={15} /><Skeleton width={390} height={13} /></div>
    </div> : <>
      <div className="platform-catalog-grid">
        {(entries || []).map(entry => category === 'Telephony'
          ? <TelephonyCard key={entry.id} provider={entry as PlatformTelephonyProvider}
              disabled={updateProviderDefault.isPending}
              onMakeDefault={() => updateProviderDefault.mutate({ stage: 'telephony', providerId: entry.id })} />
          : <StageCard key={entry.id} provider={entry as PlatformCatalogAgent & PlatformStageProvider} category={category}
              capabilitiesUpdating={updateCapabilities.isPending}
              providerDefaultUpdating={updateProviderDefault.isPending}
              onMakeDefault={() => updateProviderDefault.mutate({
                stage: category.toLowerCase() as PlatformStage, providerId: entry.id,
              })}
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

function StageCard({ provider, category, capabilitiesUpdating, providerDefaultUpdating, onMakeDefault, onCapabilitiesChange }: {
  provider: PlatformCatalogAgent & PlatformStageProvider;
  category: PlatformCatalogCategory;
  capabilitiesUpdating: boolean;
  providerDefaultUpdating?: boolean;
  onMakeDefault?: () => void;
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
  const [detailsOpen, setDetailsOpen] = useState(false);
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
  return <>
    <button type="button" className="platform-provider-summary-card" onClick={() => setDetailsOpen(true)}
      aria-label={`Configure ${provider.label} ${category} provider`}>
      <div className="platform-provider-summary-top">
        <span className="platform-catalog-provider-icon">{category === 'Agents' ? <Sparkles size={18} /> : <Activity size={18} />}</span>
        <Chip size="small" label={provider.kind || category} />
      </div>
      <div className="platform-provider-summary-title"><div><strong>{provider.label}</strong><small>{provider.id}</small></div><ChevronRight size={18} /></div>
      <div className="platform-provider-summary-meta">
        {stage && <span>{provider.models.length} active {provider.models.length === 1 ? 'model' : 'models'}</span>}
        {stage && provider.default_provider && <Chip size="small" label="Default provider" />}
        {stage && <span className="platform-provider-summary-default-model">Default model: {stageModelLabel(provider.id, provider.default_model)}</span>}
        {credentialFields.length > 0 && <span className={credentialStatus?.configured ? 'is-configured' : ''}>
          {credentialStatus?.configured ? 'Credentials configured' : 'Credentials needed'}
        </span>}
        {!stage && provider.models?.length > 0 && <span>{provider.models.length} models</span>}
      </div>
      <span className="platform-provider-summary-action">Configure provider <ChevronRight size={15} /></span>
    </button>
    <Dialog open={detailsOpen} onClose={() => setDetailsOpen(false)} fullWidth maxWidth="lg" scroll="paper"
      className="platform-provider-details-dialog">
      <DialogTitle className="platform-provider-details-title"><div className="platform-provider-dialog-title-copy">
        <span className="platform-catalog-provider-icon">{category === 'Agents' ? <Sparkles size={19} /> : <Activity size={19} />}</span>
        <div><Typography component="span" variant="overline">{category} provider</Typography>
          <Typography component="h2" variant="h5">{provider.label}</Typography><Typography variant="body2" color="text.secondary">{provider.id}</Typography></div>
      </div>
        <IconButton aria-label="Close provider details" onClick={() => setDetailsOpen(false)}><X size={18} /></IconButton>
      </DialogTitle>
      <DialogContent dividers>
      <Paper className="platform-catalog-card platform-catalog-detail-card" elevation={0}>
    {stage && <div className="platform-provider-settings-grid">
      <section className="platform-provider-settings-panel">
        <div className="platform-provider-settings-heading"><div><strong>Defaults</strong>
          <small>Choose what new agents use first.</small></div>
          {provider.default_provider && <Chip size="small" label="Default provider" />}
        </div>
        <div className="platform-provider-default-row"><div><strong>Provider default</strong>
          <small>{provider.default_provider ? 'This provider is selected for new agents.' : 'Set this provider for new agents.'}</small></div>
          {!provider.default_provider && <Button size="small" disabled={providerDefaultUpdating} onClick={onMakeDefault}>Set as default</Button>}
        </div>
        <TextField select size="small" label="Default model for this provider" value={provider.default_model || ''}
          onChange={event => setDefault.mutate(event.target.value)} disabled={!provider.models.length || setDefault.isPending}>
          {provider.models.map(model => <MenuItem key={model} value={model}>{stageModelLabel(provider.id, model)}</MenuItem>)}
        </TextField>
      </section>
      <section className="platform-provider-settings-panel platform-provider-credentials-panel">
        <div className="platform-provider-settings-heading"><div><strong>Credentials</strong>
          <small>Provider access used by this service.</small></div>
          <span className={`platform-provider-status-dot${credentialStatus?.configured ? ' is-configured' : ''}`} />
        </div>
        {credentialFields.length > 0 ? <div className="platform-provider-credentials">
          <div className="platform-provider-credentials-copy">
            <span className="platform-provider-credentials-icon"><KeyRound size={16} /></span>
            <div><strong>{credentialStatus?.configured ? 'Configured' : 'Not configured'}</strong>
              <small>{credentialStatus?.configured
                ? `${credentialStatus.fields.length} credential ${credentialStatus.fields.length === 1 ? 'field' : 'fields'} saved`
                : 'Add credentials to enable provider calls.'}</small>
            </div>
          </div>
          <div className="platform-provider-credentials-actions">
            <Button size="small" onClick={() => setCredentialsOpen(true)}>
              {credentialStatus?.configured ? 'Manage credentials' : 'Add credentials'}
            </Button>
            {credentialStatus?.configured && <Button size="small" color="inherit"
              disabled={removeCredentials.isPending} onClick={() => setRemoveCredentialsOpen(true)}>Remove</Button>}
          </div>
        </div> : <div className="platform-provider-no-credentials"><KeyRound size={16} />Credentials are not required for this provider.</div>}
      </section>
    </div>}
    {stage && <div className="platform-model-admin">
      {stage === 'stt' && provider.id === 'sherpa' && <Alert severity="info" sx={{ mb: 1.5 }}>
        Sherpa runs on a private CPU service. Tamil and English are separate recognition models; choose one for each agent.
      </Alert>}
      <section className="platform-model-catalog-panel">
      <div className="platform-model-admin-heading"><div><strong>Model catalog</strong><small>Models available for this provider.</small></div>
        <Chip size="small" label={`${provider.models.length} active`} /></div>
      <div className="platform-model-admin-list">
        {modelDetails.filter(model => model.active).map(model => <div className="platform-model-row" key={model.id}>
          <div className="platform-model-name"><strong>{stage ? stageModelLabel(provider.id, model.id) : model.id}</strong>
            <span>{stageModelLabel(provider.id, model.id) !== model.id ? `${model.id} · ` : ''}{model.usage_count} agent {model.usage_count === 1 ? 'assignment' : 'assignments'}</span></div>
          <div className="platform-model-actions">
            {model.default ? <Chip size="small" label="Default model" /> : <span className="platform-model-not-default">—</span>}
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
      </section>
      {category === 'TTS' && <section className="platform-tts-registry">
        <div className="platform-tts-registry-heading"><strong>Client voice catalog</strong>
          <span>Controls the languages and voices offered during agent setup</span></div>
        {provider.models.map(model => {
          const voices = provider.voice_catalog?.[model] || [];
          const languages = provider.language_catalog?.[model] || [];
          return <TTSModelEditor key={model} providerId={provider.id} modelId={model}
            languages={languages} voices={voices} />;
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
            {activeReplacementOptions.map(model => <MenuItem key={model} value={model}>{stage ? stageModelLabel(provider.id, model) : model}{model === provider.default_model ? ' · default model' : ''}</MenuItem>)}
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
      </Paper>
      </DialogContent>
    </Dialog>
  </>;
}

function TTSModelEditor({ providerId, modelId, languages: savedLanguages, voices: savedVoices }: {
  providerId: string; modelId: string; languages: PlatformModelLanguage[]; voices: PlatformTTSVoice[];
}) {
  const client = useQueryClient();
  const notify = useToast();
  const [languages, setLanguages] = useState(savedLanguages);
  const [voices, setVoices] = useState(savedVoices);
  const [languageCode, setLanguageCode] = useState('');
  const [newVoiceId, setNewVoiceId] = useState('');
  const [newVoiceLabel, setNewVoiceLabel] = useState('');
  useEffect(() => setLanguages(savedLanguages), [savedLanguages]);
  useEffect(() => setVoices(savedVoices), [savedVoices]);
  const refresh = () => client.invalidateQueries({ queryKey: ['platform-catalog'] });
  const saveLanguages = useMutation({
    mutationFn: () => savePlatformModelLanguages('tts', providerId, modelId, languages),
    onSuccess: async result => {
      setLanguages(result); await refresh(); notify('TTS language availability saved.', 'success');
    }, onError: error => notify(errorMessage(error), 'error'),
  });
  const saveVoices = useMutation({
    mutationFn: () => savePlatformTTSVoices(providerId, modelId, voices),
    onSuccess: async result => {
      setVoices(result); await refresh(); notify('TTS voice availability saved.', 'success');
    }, onError: error => notify(errorMessage(error), 'error'),
  });
  const addLanguage = () => {
    const code = languageCode.trim();
    if (!code || languages.some(language => language.code.toLowerCase() === code.toLowerCase())) return;
    setLanguages(current => [...current, { code, label: code, enabled: true }]);
    setLanguageCode('');
  };
  const addVoice = () => {
    const id = newVoiceId.trim();
    const label = newVoiceLabel.trim();
    const enabledLanguageCodes = languages.filter(language => language.enabled).map(language => language.code);
    if (!id || !label || !enabledLanguageCodes.length || voices.some(voice => voice.id === id)) return;
    setVoices(current => [...current, { id, label, name: label, gender: 'unspecified',
      languages: enabledLanguageCodes, enabled: true }]);
    setNewVoiceId(''); setNewVoiceLabel('');
  };
  const enabledLanguageCodes = new Set(languages.filter(language => language.enabled).map(language => language.code));
  return <details className="platform-tts-model-registry">
    <summary><span>{stageModelLabel(providerId, modelId)}</span>
      <span>{languages.filter(language => language.enabled).length} languages · {voices.filter(voice => voice.enabled).length} voices shown to clients</span></summary>
    <div className="platform-tts-capability-section">
      <div className="platform-tts-capability-heading"><strong>Languages</strong>
        <Button size="small" onClick={() => saveLanguages.mutate()} disabled={saveLanguages.isPending}>Save languages</Button></div>
      {languages.map(language => <div className="platform-tts-capability-row" key={language.code}>
        <div><strong>{language.label}</strong><code>{language.code}</code></div>
        <Switch size="small" checked={language.enabled} onChange={(_, enabled) => setLanguages(current =>
          current.map(item => item.code === language.code ? { ...item, enabled } : item))}
          inputProps={{ 'aria-label': `${language.enabled ? 'Hide' : 'Show'} ${language.label} in client setup` }} />
      </div>)}
      {!languages.length && <span className="platform-tts-registry-empty">No language capabilities are configured for this model yet.</span>}
      <div className="platform-tts-capability-add">
        <TextField size="small" label="Add language code" placeholder="ta-IN" value={languageCode}
          onChange={event => setLanguageCode(event.target.value)} onKeyDown={event => {
            if (event.key === 'Enter') { event.preventDefault(); addLanguage(); }
          }} />
        <Button variant="outlined" size="small" onClick={addLanguage} disabled={!languageCode.trim()}>Add language</Button>
      </div>
    </div>
    <div className="platform-tts-capability-section">
      <div className="platform-tts-capability-heading"><strong>Voices</strong>
        <Button size="small" onClick={() => saveVoices.mutate()} disabled={saveVoices.isPending}>Save voices</Button></div>
      {voices.map(voice => <div className="platform-tts-voice-row" key={voice.id}>
        <div className="platform-tts-voice-summary"><div><strong>{voice.label}</strong><code>{voice.id}</code></div>
          <Switch size="small" checked={voice.enabled} onChange={(_, enabled) => setVoices(current =>
            current.map(item => item.id === voice.id ? { ...item, enabled } : item))}
            inputProps={{ 'aria-label': `${voice.enabled ? 'Hide' : 'Show'} ${voice.label} in client setup` }} />
        </div>
        <div className="platform-tts-voice-languages"><span>Languages offered for this voice</span>
          {languages.map(language => <FormControlLabel key={language.code} control={<Checkbox size="small"
            checked={voice.languages.includes(language.code)} disabled={!enabledLanguageCodes.has(language.code)}
            onChange={(_, checked) => setVoices(current => current.map(item => item.id === voice.id ? {
              ...item, languages: checked ? [...item.languages, language.code]
                : item.languages.filter(code => code !== language.code),
            } : item))} />}
            label={language.label} />)}
        </div>
      </div>)}
      {!voices.length && <span className="platform-tts-registry-empty">Add at least one voice and link it to enabled languages.</span>}
      <div className="platform-tts-capability-add platform-tts-voice-add">
        <TextField size="small" label="Voice ID" placeholder="female" value={newVoiceId}
          onChange={event => setNewVoiceId(event.target.value)} />
        <TextField size="small" label="Client display name" placeholder="Female voice" value={newVoiceLabel}
          onChange={event => setNewVoiceLabel(event.target.value)} />
        <Button variant="outlined" size="small" onClick={addVoice}
          disabled={!newVoiceId.trim() || !newVoiceLabel.trim() || !enabledLanguageCodes.size}>Add voice</Button>
      </div>
      <span className="platform-tts-registry-empty">Only enabled voices and their enabled languages appear in client agent setup and voice preview.</span>
    </div>
  </details>;
}

function TelephonyCard({ provider, disabled, onMakeDefault }: {
  provider: PlatformTelephonyProvider; disabled: boolean; onMakeDefault: () => void;
}) {
  const [detailsOpen, setDetailsOpen] = useState(false);
  const capabilities = [provider.inbound && 'Inbound', provider.outbound && 'Outbound',
    provider.account_details && 'Account details', provider.provider_recording && 'Provider recording']
    .filter((item): item is string => Boolean(item));
  return <>
    <button type="button" className="platform-provider-summary-card" onClick={() => setDetailsOpen(true)}
      aria-label={`Configure ${provider.label} telephony provider`}>
      <div className="platform-provider-summary-top"><span className="platform-catalog-provider-icon"><Phone size={18} /></span>
        <Chip size="small" label={provider.transports.join(', ') || 'Telephony'} /></div>
      <div className="platform-provider-summary-title"><div><strong>{provider.label}</strong><small>{provider.id}</small></div><ChevronRight size={18} /></div>
      <div className="platform-provider-summary-meta"><span>{capabilities.length} capabilities</span>
        {provider.default_provider && <Chip size="small" label="Default provider" />}</div>
      <span className="platform-provider-summary-action">Configure provider <ChevronRight size={15} /></span>
    </button>
    <Dialog open={detailsOpen} onClose={() => setDetailsOpen(false)} fullWidth maxWidth="md" scroll="paper"
      className="platform-provider-details-dialog">
      <DialogTitle className="platform-provider-details-title"><div className="platform-provider-dialog-title-copy">
        <span className="platform-catalog-provider-icon"><Phone size={19} /></span>
        <div><Typography component="span" variant="overline">Telephony provider</Typography>
          <Typography component="h2" variant="h5">{provider.label}</Typography><Typography variant="body2" color="text.secondary">{provider.id}</Typography></div>
      </div>
        <IconButton aria-label="Close provider details" onClick={() => setDetailsOpen(false)}><X size={18} /></IconButton>
      </DialogTitle>
      <DialogContent dividers>
        <Paper className="platform-catalog-card platform-catalog-detail-card" elevation={0}>
          <div className="platform-telephony-detail-grid">
            <section className="platform-provider-settings-panel">
              <div className="platform-provider-settings-heading"><div><strong>New connection default</strong>
                <small>Choose which provider is preselected for new phone connections.</small></div>
                {provider.default_provider && <Chip size="small" label="Default provider" />}</div>
              <div className="platform-provider-default-row"><div><strong>Provider default</strong>
                <small>{provider.default_provider ? 'This provider is preselected for new connections.' : 'Set this provider as the starting choice.'}</small></div>
                {!provider.default_provider && <Button size="small" disabled={disabled} onClick={onMakeDefault}>Set as default</Button>}
              </div>
            </section>
            <section className="platform-provider-settings-panel">
              <div className="platform-provider-settings-heading"><div><strong>Supported capabilities</strong>
                <small>Available options for this provider.</small></div></div>
              <div className="platform-telephony-capability-list">{capabilities.map(item => <Chip key={item} size="small" variant="outlined" label={item} />)}</div>
            </section>
          </div>
        </Paper>
      </DialogContent>
    </Dialog>
  </>;
}
