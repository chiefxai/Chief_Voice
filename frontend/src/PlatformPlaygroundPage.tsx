import { useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { AudioLines, Clock3, Mic, Play, Sparkles, UploadCloud, Volume2 } from 'lucide-react';
import { Alert, Button, Checkbox, Chip, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle,
  FormControlLabel, MenuItem, Paper, Skeleton, TextField, Typography } from '@mui/material';
import { discoverPlatformModels, errorMessage, getPlatformCatalog, getPlatformPricing, importPlatformModels, runPlatformPlayground,
  type PlatformCatalog, type PlatformModelLanguage, type PlatformPlaygroundResult,
  type PlatformPricingRate, type PlatformStage, type PlatformStageProvider } from './api';
import { stageModelLabel } from './stageModelLabel';

const DEFAULT_TEXT = 'வணக்கம்! ChiefVoice பற்றி மேலும் தெரிந்துகொள்ள விரும்புகிறேன்.';
const DEFAULT_PROMPT = 'A customer asks how to get started with ChiefVoice. Reply in Tamil and English in two short sentences.';
const GCP_REGIONS = {
  llm: [
    { value: 'global', label: 'Global' }, { value: 'asia-south1', label: 'Mumbai · asia-south1' },
    { value: 'asia-south2', label: 'Delhi · asia-south2' }, { value: 'asia-southeast1', label: 'Singapore · asia-southeast1' },
    { value: 'us-central1', label: 'Iowa · us-central1' }, { value: 'us-east1', label: 'South Carolina · us-east1' },
    { value: 'europe-west4', label: 'Netherlands · europe-west4' },
  ],
  stt: [
    { value: 'global', label: 'Global' }, { value: 'asia-south1', label: 'Mumbai · asia-south1' },
    { value: 'asia-south2', label: 'Delhi · asia-south2' }, { value: 'asia-southeast1', label: 'Singapore · asia-southeast1' },
    { value: 'us', label: 'United States · us' }, { value: 'eu', label: 'Europe · eu' },
  ],
  sttV1: [
    { value: 'global', label: 'Global' }, { value: 'us', label: 'United States · us' },
    { value: 'eu', label: 'Europe · eu' },
  ],
  tts: [
    { value: 'global', label: 'Global' }, { value: 'us', label: 'United States · us' },
    { value: 'eu', label: 'Europe · eu' }, { value: 'asia-south1', label: 'Mumbai · asia-south1' },
    { value: 'asia-south2', label: 'Delhi · asia-south2' }, { value: 'asia-southeast1', label: 'Singapore · asia-southeast1' },
    { value: 'europe-west4', label: 'Netherlands · europe-west4' }, { value: 'us-central1', label: 'Iowa · us-central1' },
  ],
} as const;

function defaultGcpRegion(stage: PlatformStage, modelId: string) {
  return stage === 'tts' || (stage === 'stt' && modelId !== 'chirp_3') ? 'global' : 'asia-south1';
}

function gcpRegionOptions(stage: PlatformStage, modelId: string) {
  if (stage === 'tts' && modelId.includes('-Chirp3-HD-')) {
    return [
      { value: 'global', label: 'Global' }, { value: 'us', label: 'United States · us' },
      { value: 'eu', label: 'Europe · eu' }, { value: 'asia-southeast1', label: 'Singapore · asia-southeast1' },
    ];
  }
  return stage === 'stt' && modelId !== 'chirp_3' ? GCP_REGIONS.sttV1 : GCP_REGIONS[stage];
}

function currency(value: number | null | undefined, code: string) {
  if (value == null || !Number.isFinite(value)) return 'Set rate';
  return new Intl.NumberFormat(undefined, { style: 'currency', currency: code, maximumFractionDigits: 8 }).format(value);
}

function estimate(stage: PlatformStage, rates: PlatformPricingRate[], provider: string, model: string,
  sample: { inputTokens: number; outputTokens: number; audioSeconds: number; characters: number }) {
  if (stage === 'stt' && sample.audioSeconds <= 0) return { provider: null, customer: null };
  const metrics = stage === 'llm'
    ? [['input_tokens_1m', sample.inputTokens / 1_000_000], ['output_tokens_1m', sample.outputTokens / 1_000_000]] as const
    : stage === 'stt'
      ? [['audio_minute', sample.audioSeconds / 60]] as const
      : [['characters_1000', sample.characters / 1000]] as const;
  let providerTotal = 0;
  let customerTotal = 0;
  let providerComplete = true;
  let customerComplete = true;
  for (const [metric, quantity] of metrics) {
    const rate = rates.find(item => item.category === stage && item.provider_id === provider &&
      item.model_id === model && item.metric === metric);
    if (rate?.provider_cost == null) providerComplete = false;
    else providerTotal += quantity * Number(rate.provider_cost);
    if (rate?.customer_price == null || rate.customer_units_per_provider_unit == null) customerComplete = false;
    else customerTotal += quantity * Number(rate.customer_price) * rate.customer_units_per_provider_unit;
  }
  return { provider: providerComplete ? providerTotal : null, customer: customerComplete ? customerTotal : null };
}

function readWavFile(file: File): Promise<{ base64: string; duration: number }> {
  return file.arrayBuffer().then(buffer => {
    if (file.size > 8_000_000) throw new Error('Choose a WAV file under 8 MB.');
    const view = new DataView(buffer);
    const ascii = (start: number, length: number) => new TextDecoder().decode(new Uint8Array(buffer, start, length));
    if (buffer.byteLength < 44 || ascii(0, 4) !== 'RIFF' || ascii(8, 4) !== 'WAVE') {
      throw new Error('Choose a PCM WAV file.');
    }
    let offset = 12;
    let validFormat = false;
    let dataBytes = 0;
    while (offset + 8 <= buffer.byteLength) {
      const id = ascii(offset, 4);
      const size = view.getUint32(offset + 4, true);
      const start = offset + 8;
      if (id === 'fmt ' && size >= 16 && start + size <= buffer.byteLength) {
        validFormat = view.getUint16(start, true) === 1 && view.getUint16(start + 2, true) === 1 &&
          view.getUint32(start + 4, true) === 24_000 && view.getUint16(start + 14, true) === 16;
      }
      if (id === 'data') dataBytes = size;
      offset = start + size + (size % 2);
    }
    if (!validFormat || !dataBytes) throw new Error('Use mono, 16-bit PCM WAV audio sampled at 24 kHz.');
    const bytes = new Uint8Array(buffer);
    let binary = '';
    for (let index = 0; index < bytes.length; index += 0x8000) {
      binary += String.fromCharCode(...bytes.subarray(index, index + 0x8000));
    }
    return { base64: btoa(binary), duration: dataBytes / (24_000 * 2) };
  });
}

function StageWorkbench({ stage, catalog, rates, currencyCode }: {
  stage: PlatformStage;
  catalog: PlatformCatalog;
  rates: PlatformPricingRate[];
  currencyCode: string;
}) {
  const client = useQueryClient();
  const providers = catalog[stage];
  const [providerId, setProviderId] = useState(() => providers.find(item => item.default_provider)?.id || providers[0]?.id || '');
  const provider = providers.find(item => item.id === providerId) || providers[0];
  const [modelId, setModelId] = useState(provider?.default_model || provider?.models[0] || '');
  const [systemInstruction, setSystemInstruction] = useState('');
  const [text, setText] = useState(stage === 'llm' ? DEFAULT_PROMPT : DEFAULT_TEXT);
  const [region, setRegion] = useState(() => defaultGcpRegion(stage, provider?.default_model || provider?.models[0] || ''));
  const [languageCode, setLanguageCode] = useState('ta-IN');
  const [voiceId, setVoiceId] = useState('');
  const [expectedOutput, setExpectedOutput] = useState(128);
  const [audioBase64, setAudioBase64] = useState('');
  const [audioDuration, setAudioDuration] = useState(0);
  const [audioName, setAudioName] = useState('');
  const [result, setResult] = useState<PlatformPlaygroundResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [discoveryOpen, setDiscoveryOpen] = useState(false);
  const [discoveryBusy, setDiscoveryBusy] = useState(false);
  const [discoverySaving, setDiscoverySaving] = useState(false);
  const [discoveryError, setDiscoveryError] = useState('');
  const [discoveredModelIds, setDiscoveredModelIds] = useState<string[]>([]);
  const [selectedDiscoveredModelIds, setSelectedDiscoveredModelIds] = useState<string[]>([]);
  const models = provider?.models || [];
  const selectedVoiceOptions = provider?.voice_catalog?.[modelId] || [];
  const languageOptions: PlatformModelLanguage[] = provider?.language_catalog?.[modelId] || [];
  const selectedLanguage = languageOptions.some(option => option.code === languageCode)
    ? languageCode : languageOptions[0]?.code || 'ta-IN';
  const supportedVoices = selectedVoiceOptions.filter(voice => voice.languages.includes(selectedLanguage));
  const sample = {
    inputTokens: Math.max(1, Math.ceil((text.length + systemInstruction.length) / 4)),
    outputTokens: result?.usage.output_tokens ?? expectedOutput,
    audioSeconds: audioDuration,
    characters: text.length,
  };
  const comparisons = useMemo(() => providers.flatMap(item => item.models.map(model => ({
    provider: item, model,
    rate: rates.find(rate => rate.category === stage && rate.provider_id === item.id && rate.model_id === model),
    cost: estimate(stage, rates, item.id, model, sample),
  }))), [providers, rates, stage, sample.inputTokens, sample.outputTokens, sample.audioSeconds, sample.characters]);
  const selectedCost = estimate(stage, rates, providerId, modelId, sample);

  function selectProvider(nextProvider: string) {
    const next = providers.find(item => item.id === nextProvider);
    setProviderId(nextProvider);
    const nextModel = next?.default_model || next?.models[0] || '';
    setModelId(nextModel);
    if (nextProvider === 'gcp') setRegion(defaultGcpRegion(stage, nextModel));
    setVoiceId('');
    setResult(null);
  }

  async function fetchProviderModels() {
    setDiscoveryOpen(true);
    setDiscoveryBusy(true);
    setDiscoveryError('');
    setDiscoveredModelIds([]);
    setSelectedDiscoveredModelIds([]);
    try {
      const response = await discoverPlatformModels(stage, providerId);
      setDiscoveredModelIds(response.model_ids);
      setSelectedDiscoveredModelIds(response.model_ids.filter(model => !provider?.models.includes(model)));
    } catch (requestError) {
      setDiscoveryError(errorMessage(requestError));
    } finally {
      setDiscoveryBusy(false);
    }
  }

  async function saveProviderModels() {
    if (!selectedDiscoveredModelIds.length) return;
    setDiscoverySaving(true);
    setDiscoveryError('');
    try {
      const response = await importPlatformModels(stage, providerId, selectedDiscoveredModelIds);
      await Promise.all([
        client.invalidateQueries({ queryKey: ['platform-catalog'] }),
        client.invalidateQueries({ queryKey: ['platform-pricing'] }),
      ]);
      const firstAdded = response.added_model_ids[0];
      if (firstAdded) { setModelId(firstAdded); setResult(null); }
      setDiscoveryOpen(false);
    } catch (requestError) {
      setDiscoveryError(errorMessage(requestError));
    } finally {
      setDiscoverySaving(false);
    }
  }

  async function run() {
    if (!provider || !modelId) return;
    setBusy(true); setError(''); setResult(null);
    try {
      const next = await runPlatformPlayground({
        stage, provider_id: provider.id, model_id: modelId,
        region: provider.id === 'gcp' ? region : undefined,
        text: stage === 'stt' ? '' : text,
        system_instruction: stage === 'llm' ? systemInstruction : '',
        language_code: selectedLanguage,
        voice_id: stage === 'tts' ? (voiceId || supportedVoices[0]?.id || '') : '',
        audio_base64: stage === 'stt' ? audioBase64 : '',
      });
      setResult(next);
    } catch (requestError) {
      setError(errorMessage(requestError));
    } finally {
      setBusy(false);
    }
  }

  async function selectAudio(file?: File) {
    setAudioBase64(''); setAudioDuration(0); setAudioName(''); setError(''); setResult(null);
    if (!file) return;
    try {
      const parsed = await readWavFile(file);
      setAudioBase64(parsed.base64); setAudioDuration(parsed.duration); setAudioName(file.name);
    } catch (fileError) {
      setError(fileError instanceof Error ? fileError.message : 'Could not read this audio file.');
    }
  }

  const inputHelp = stage === 'llm' ? 'Estimated token count is based on text length until a model test returns actual usage.'
    : stage === 'stt' ? 'WAV only · mono, PCM 16-bit, 24 kHz · Sarvam accepts clips up to 30 seconds.'
      : 'Estimates use the character count in your sample text.';

  const stageTitle = stage === 'llm' ? 'LLM · Text generation' : stage === 'stt' ? 'STT · Speech to text' : 'TTS · Text to speech';
  const providerEstimate = result
    ? result.estimate.provider_priced ? currency(result.estimate.provider_cost, result.estimate.currency) : 'Set rate'
    : currency(selectedCost.provider, currencyCode);
  const clientEstimate = result
    ? result.estimate.customer_priced ? currency(result.estimate.customer_price, result.estimate.currency) : '—'
    : currency(selectedCost.customer, currencyCode);
  const runLabel = stage === 'stt' ? 'Transcribing…' : stage === 'tts' ? 'Synthesizing…' : 'Running…';

  return <div className="playground-workbench">
    <div className="playground-workbench-grid">
      <Paper className={`playground-stage playground-stage-${stage}`} elevation={0}>
        <div className="playground-stage-heading">
          <span className="playground-stage-icon">{stage === 'llm' ? <Sparkles size={17} /> : stage === 'stt' ? <Mic size={17} /> : <AudioLines size={17} />}</span>
          <div><Typography component="h2">Test input</Typography><small>{stageTitle}</small></div>
        </div>

        <div className="playground-input-grid">
          <TextField select size="small" label="Provider" value={providerId} onChange={event => selectProvider(event.target.value)}>
            {providers.map(item => <MenuItem key={item.id} value={item.id}>{item.label}</MenuItem>)}
          </TextField>
          <TextField select size="small" label="Model" value={modelId} onChange={event => {
            const nextModel = event.target.value;
            setModelId(nextModel); setVoiceId(''); setResult(null);
            if (providerId === 'gcp' && !gcpRegionOptions(stage, nextModel).some(item => item.value === region)) {
              setRegion(defaultGcpRegion(stage, nextModel));
            }
          }}>
            {models.map(model => <MenuItem key={model} value={model}>{stageModelLabel(providerId, model)}</MenuItem>)}
          </TextField>
        </div>
        {providerId === 'gcp' && <div className="playground-region-row">
          <TextField select size="small" label="GCP region · this test only" value={region}
            onChange={event => { setRegion(event.target.value); setResult(null); }}>
            {gcpRegionOptions(stage, modelId).map(option => <MenuItem key={option.value} value={option.value}>{option.label}</MenuItem>)}
          </TextField>
          <small>Applies only to this Playground request.</small>
        </div>}
        <div className="playground-model-discovery">
          {provider?.model_discovery_supported ? <Button size="small" variant="text" startIcon={<UploadCloud size={14} />}
            disabled={discoveryBusy} onClick={() => void fetchProviderModels()}>
            {discoveryBusy ? 'Fetching models…' : 'Fetch models from provider'}
          </Button> : <span>Model discovery is not available for this provider.</span>}
        </div>

        {stage === 'llm' && <>
          <TextField multiline minRows={2} maxRows={3} size="small" label="System instruction (optional)"
            value={systemInstruction} onChange={event => setSystemInstruction(event.target.value)} />
          <TextField multiline minRows={2} maxRows={3} size="small" label="Prompt" required value={text}
            onChange={event => { setText(event.target.value); setResult(null); }} />
          <div className="playground-run-row">
            <TextField size="small" type="number" label="Expected output tokens" value={expectedOutput}
              onChange={event => setExpectedOutput(Math.max(1, Math.min(4096, Number(event.target.value) || 1)))} inputProps={{ min: 1, max: 4096 }} />
            <Button variant="contained" startIcon={busy ? <CircularProgress size={16} color="inherit" /> : <Play size={16} />}
              disabled={busy || !text.trim()} onClick={() => void run()}>{busy ? runLabel : 'Run model'}</Button>
          </div>
        </>}

        {stage === 'stt' && <>
          <div className="playground-input-grid playground-input-grid-audio">
            <label className="playground-file-input"><UploadCloud size={19} /><span>{audioName || 'Choose a WAV file'}</span>
              <small>{audioDuration ? `${audioDuration.toFixed(1)} seconds · ${(audioDuration / 60).toFixed(3)} audio minutes` : inputHelp}</small>
              <input type="file" accept="audio/wav,.wav" onChange={event => void selectAudio(event.target.files?.[0])} />
            </label>
            <TextField select size="small" label="Language" value={selectedLanguage} onChange={event => setLanguageCode(event.target.value)}>
              {languageOptions.map(language => <MenuItem key={language.code} value={language.code}>{language.label}</MenuItem>)}
              {!languageOptions.length && <MenuItem value="ta-IN">Tamil</MenuItem>}
            </TextField>
          </div>
          <div className="playground-run-row"><span className="playground-helper">{inputHelp}</span>
            <Button variant="contained" startIcon={busy ? <CircularProgress size={16} color="inherit" /> : <Mic size={16} />}
              disabled={busy || !audioBase64} onClick={() => void run()}>{busy ? runLabel : 'Run model'}</Button></div>
        </>}

        {stage === 'tts' && <>
          <div className="playground-input-grid">
            <TextField select size="small" label="Language" value={selectedLanguage} onChange={event => {
              setLanguageCode(event.target.value); setVoiceId(''); setResult(null);
            }}>
              {languageOptions.map(language => <MenuItem key={language.code} value={language.code}>{language.label}</MenuItem>)}
              {!languageOptions.length && <MenuItem value="ta-IN">Tamil</MenuItem>}
            </TextField>
            <TextField select size="small" label="Voice" value={voiceId || supportedVoices[0]?.id || ''}
              onChange={event => { setVoiceId(event.target.value); setResult(null); }} disabled={!supportedVoices.length}>
              {supportedVoices.map(voice => <MenuItem key={voice.id} value={voice.id}>{voice.label}</MenuItem>)}
            </TextField>
          </div>
          <TextField multiline minRows={2} maxRows={4} size="small" label="Text" value={text}
            onChange={event => { setText(event.target.value); setResult(null); }} />
          <div className="playground-run-row"><span className="playground-helper">{text.length} characters · {inputHelp}</span>
            <Button variant="contained" startIcon={busy ? <CircularProgress size={16} color="inherit" /> : <Volume2 size={16} />}
              disabled={busy || !text.trim() || !supportedVoices.length} onClick={() => void run()}>{busy ? runLabel : 'Run model'}</Button></div>
        </>}

        {error && <Alert severity="error" className="playground-error">{error}</Alert>}
      </Paper>

      <Paper className="playground-output-stage" elevation={0}>
        <div className="playground-output-heading"><Typography component="h2">Output</Typography>
          <Chip size="small" color={result ? 'success' : 'default'} label={result ? 'Completed' : 'Ready to test'} />
        </div>
        <div className={'playground-output-content ' + (result ? '' : 'is-empty')}>
          {stage === 'tts' && result?.audio_base64
            ? <audio controls src={`data:${result.audio_content_type || 'audio/wav'};base64,${result.audio_base64}`} />
            : result?.text || 'Run the selected model to see its response here.'}
        </div>
        <div className="playground-output-metrics">
          <div><Clock3 size={16} /><span><small>Latency</small><strong>{result ? `${result.duration_ms} ms` : '—'}</strong></span></div>
          {stage === 'llm' && <>
            <div><Sparkles size={16} /><span><small>Input tokens</small><strong>{result?.usage.input_tokens ?? sample.inputTokens}</strong></span></div>
            <div><Sparkles size={16} /><span><small>Output tokens</small><strong>{result?.usage.output_tokens ?? expectedOutput}</strong></span></div>
          </>}
          {stage === 'stt' && <div><Mic size={16} /><span><small>Audio length</small><strong>{audioDuration ? `${audioDuration.toFixed(1)} sec` : '—'}</strong></span></div>}
          {stage === 'tts' && <div><Volume2 size={16} /><span><small>Characters</small><strong>{result?.usage.characters ?? text.length}</strong></span></div>}
        </div>
        <div className="playground-output-costs">
          <div><small>Provider estimate</small><strong>{providerEstimate}</strong></div>
          <div><small>Client estimate</small><strong>{clientEstimate}</strong></div>
        </div>
      </Paper>
    </div>

    <div className="playground-comparison">
      <div className="playground-comparison-heading"><div><strong>{stage === 'llm' ? 'LLM comparison' : stage === 'stt' ? 'STT comparison' : 'TTS comparison'}</strong>
        <small>{stage === 'llm' ? `Approx. ${sample.inputTokens} input + ${sample.outputTokens} output tokens` :
          stage === 'stt' ? `${audioDuration ? `${audioDuration.toFixed(1)} sec sample` : 'Upload audio to estimate'}` : `${sample.characters} characters`}</small></div>
        <Button component="a" href="/platform/pricing" size="small" variant="text">Edit rates</Button></div>
      <div className="playground-comparison-scroll"><table><thead><tr>
        <th>Provider / model</th>{stage === 'llm' && <><th>Input</th><th>Output</th></>}
        {stage === 'stt' && <th>Language coverage</th>}{stage === 'tts' && <th>Voice</th>}
        <th>Provider estimate</th><th>Client estimate</th>
      </tr></thead><tbody>{comparisons.map(row => {
        const selected = row.provider.id === providerId && row.model === modelId;
        const languages = row.provider.language_catalog?.[row.model] || [];
        const voice = row.provider.voice_catalog?.[row.model]?.find(item => item.languages.includes(selectedLanguage));
        const modelRates = rates.filter(rate => rate.category === stage && rate.provider_id === row.provider.id && rate.model_id === row.model);
        const unitPrice = modelRates.length && modelRates.every(rate => rate.provider_cost != null)
          ? `${modelRates.map(rate => `${currency(Number(rate.provider_cost), currencyCode)} / ${rate.metric_label}`).join(' + ')}` : 'Set rate';
        return <tr key={`${row.provider.id}-${row.model}`} className={selected ? 'is-selected' : ''}
          onClick={() => { selectProvider(row.provider.id); setModelId(row.model); }}>
          <td><strong>{stageModelLabel(row.provider.id, row.model)}</strong><small>{row.provider.label}{selected && result ? ` · tested in ${result.duration_ms} ms` : ''}</small></td>
          {stage === 'llm' && <><td>{sample.inputTokens.toLocaleString()}</td><td>{sample.outputTokens.toLocaleString()}</td></>}
          {stage === 'stt' && <td>{languages.length ? languages.map(item => item.label).slice(0, 3).join(', ') + (languages.length > 3 ? ` +${languages.length - 3}` : '') : '—'}</td>}
          {stage === 'tts' && <td>{voice?.label || 'Choose language'}</td>}
          <td>{row.cost.provider == null ? unitPrice : currency(row.cost.provider, currencyCode)}</td>
          <td>{row.cost.customer == null
            ? row.rate?.customer_price == null ? '—' : `${currency(Number(row.rate.customer_price), currencyCode)} / configured unit`
            : currency(row.cost.customer, currencyCode)}</td>
        </tr>;
      })}</tbody></table></div>
      <div className="playground-comparison-note">Estimates use saved rates from Pricing. They are for comparison and may differ from provider invoices.</div>
    </div>
    <Dialog open={discoveryOpen} onClose={() => !discoverySaving && setDiscoveryOpen(false)} fullWidth maxWidth="sm"
      className="playground-model-discovery-dialog">
      <DialogTitle>Fetch {provider?.label || 'provider'} models</DialogTitle>
      <DialogContent>
        {discoveryBusy ? <div className="playground-discovery-loading"><CircularProgress size={20} /> Fetching the provider model list…</div> : <>
          {discoveryError && <Alert severity="error" sx={{ mb: 1.5 }}>{discoveryError}</Alert>}
          {!discoveryError && <>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5 }}>
              Select models to add to the platform catalog. Existing models are marked and won’t be duplicated.
            </Typography>
            <div className="playground-discovered-models">
              {discoveredModelIds.map(model => {
                const exists = provider?.models.includes(model) || false;
                return <FormControlLabel key={model} disabled={exists} control={<Checkbox size="small" checked={exists || selectedDiscoveredModelIds.includes(model)}
                  onChange={(_, checked) => setSelectedDiscoveredModelIds(current => checked
                    ? [...current, model] : current.filter(item => item !== model))} />}
                  label={<span><strong>{stageModelLabel(providerId, model)}</strong><small>{model}{exists ? ' · Already in catalog' : ''}</small></span>} />;
              })}
              {!discoveredModelIds.length && <span className="playground-discovery-empty">No models found.</span>}
            </div>
          </>}
        </>}
      </DialogContent>
      <DialogActions>
        <Button onClick={() => setDiscoveryOpen(false)} disabled={discoverySaving}>Cancel</Button>
        <Button variant="contained" onClick={() => void saveProviderModels()}
          disabled={discoveryBusy || discoverySaving || !selectedDiscoveredModelIds.length}>
          {discoverySaving ? 'Saving…' : `Save ${selectedDiscoveredModelIds.length || ''} model${selectedDiscoveredModelIds.length === 1 ? '' : 's'}`}
        </Button>
      </DialogActions>
    </Dialog>
  </div>;
}

export default function PlatformPlaygroundPage() {
  const [activeStage, setActiveStage] = useState<PlatformStage>('llm');
  const catalog = useQuery({ queryKey: ['platform-catalog'], queryFn: getPlatformCatalog });
  const pricing = useQuery({ queryKey: ['platform-pricing'], queryFn: getPlatformPricing });
  if (catalog.isPending || pricing.isPending) return <div className="platform-admin-page playground-page">
    <div className="playground-skeleton" role="status" aria-label="Loading model catalog and provider rates">
      <div className="playground-stage-toggle">
        {[0, 1, 2].map(item => <div className="playground-skeleton-tab" key={item}><Skeleton variant="circular" width={19} height={19} /><Skeleton variant="text" width={36} /></div>)}
      </div>
      <div className="playground-workbench-grid">
        <Paper className="playground-stage playground-stage-llm" elevation={0}>
          <div className="playground-stage-heading"><Skeleton variant="rounded" width={34} height={34} />
            <div><Skeleton variant="text" width={100} height={25} /><Skeleton variant="text" width={140} /></div>
          </div>
          <div className="playground-input-grid"><Skeleton variant="rounded" height={42} /><Skeleton variant="rounded" height={42} /></div>
          <Skeleton variant="rounded" height={64} /><Skeleton variant="rounded" height={64} />
          <div className="playground-run-row"><Skeleton variant="rounded" width={150} height={42} /><Skeleton variant="rounded" width={128} height={42} /></div>
        </Paper>
        <Paper className="playground-stage playground-output-stage" elevation={0}>
          <div className="playground-stage-heading"><div><Skeleton variant="text" width={82} height={25} /><Skeleton variant="text" width={110} /></div></div>
          <Skeleton variant="rounded" height={136} />
          <div className="playground-skeleton-metrics">{[0, 1, 2].map(item => <Skeleton key={item} variant="rounded" height={38} />)}</div>
          <div className="playground-skeleton-metrics">{[0, 1].map(item => <Skeleton key={item} variant="rounded" height={48} />)}</div>
        </Paper>
      </div>
      <div className="playground-skeleton-comparison">
        <Skeleton variant="text" width={140} height={25} />
        {[0, 1, 2, 3].map(item => <Skeleton key={item} variant="rounded" height={36} />)}
      </div>
    </div>
  </div>;
  if (catalog.isError || pricing.isError || !catalog.data || !pricing.data) return <div className="platform-admin-page playground-page">
    <Alert severity="error">Could not load the provider catalog or pricing: {errorMessage(catalog.error || pricing.error)}</Alert>
  </div>;
  return <div className="platform-admin-page playground-page">
    <div className="playground-stage-toggle" role="tablist" aria-label="Choose a model type">
      {([{ stage: 'llm', label: 'LLM', icon: <Sparkles size={19} /> },
        { stage: 'stt', label: 'STT', icon: <Mic size={19} /> },
        { stage: 'tts', label: 'TTS', icon: <Volume2 size={19} /> }] as const).map(option =>
        <button key={option.stage} type="button" role="tab" aria-selected={activeStage === option.stage}
          className={activeStage === option.stage ? 'is-active' : ''} onClick={() => setActiveStage(option.stage)}>
          {option.icon}<span>{option.label}</span>
        </button>)}
    </div>
    <div className="playground-active-stage" role="tabpanel" aria-label={`${activeStage.toUpperCase()} model test`}>
      <StageWorkbench key={activeStage} stage={activeStage} catalog={catalog.data!}
        rates={pricing.data!.rates} currencyCode={pricing.data!.currency} />
    </div>
  </div>;
}
