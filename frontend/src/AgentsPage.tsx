import { CSSProperties, useEffect, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Alert, Autocomplete, Button, Chip, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle,
  FormControlLabel, IconButton, Menu, MenuItem, Paper, Stack, Switch, TextField, Tooltip, Typography,
} from '@mui/material';
import { ArrowLeft, AudioLines, BookOpen, Check, ChevronDown, ChevronRight, CircleDot, Mic, MicOff, Pencil, Play, Plus, RefreshCw, Square, Trash2, Wifi, Phone, Volume2, X } from 'lucide-react';
import { AgentProfile, AgentTTSVoice, AgentVersion, activateAgentVersion, api, createAgentVersion, customerPath, errorMessage, getAgents, getAgentVersions, getInboundRoutingPreview, getKnowledgeBases, getMCPServers, getProviderProfiles, getRecording, getTelephonyConfig, getWorkspaceSettings, isOutboundComplete, KnowledgeBase, MCPServer, MCPServerProfile, Outbound, RecordingMode, updateAgentVersion } from './api';
import { VoiceSession, type VoiceWaveSpeaker } from './voiceSession';
import { useToast } from './ToastProvider';
import { usePermissions } from './Permissions';
import { LoadingState } from './LoadingState';
import { ResourceGridSkeleton } from './ResourceGridSkeleton';
import { PromptVariableFields, promptVariableNames, usePromptVariableValues } from './PromptVariables';
import { stageModelLabel } from './stageModelLabel';
import { useNavigate } from 'react-router-dom';
import { createPortal } from 'react-dom';
import TruncatedCardTitle from './TruncatedCardTitle';

type AgentDraft = Omit<AgentProfile, 'id' | 'created_at' | 'updated_at' | 'core_engine' | 'post_call_webhook_url' | 'post_call_webhook_token_env' | 'post_call_mcp_servers'> & {
  post_call_webhook_url: string; post_call_webhook_token_env: string; post_call_mcp_servers: MCPServerProfile[];
  allow_inbound_routing_override: boolean;
};
const COMMON_LANGUAGES = ['English', 'Hindi', 'Tamil', 'Telugu', 'Kannada', 'Malayalam', 'Bengali', 'Marathi', 'Gujarati',
  'Punjabi', 'Odia', 'Urdu', 'Arabic', 'Spanish', 'French', 'German', 'Portuguese', 'Japanese', 'Korean', 'Chinese'];
function normalizeTestPhoneNumber(value: string): string {
  const compact = value.trim().replace(/[\s().-]/g, '');
  if (/^\+[1-9]\d{9,14}$/.test(compact)) return compact;
  const digits = compact.replace(/\D/g, '');
  const e164 = /^\d{10}$/.test(digits) ? `+91${digits}`
    : /^0\d{10}$/.test(digits) ? `+91${digits.slice(1)}`
      : /^91\d{10}$/.test(digits) ? `+${digits}` : '';
  return /^\+[1-9]\d{9,14}$/.test(e164) ? e164 : '';
}
const TTS_PREVIEW_SAMPLES: Record<string, string> = {
  'en-IN': 'Hello! I’m ready to help. How can I assist you today?',
  'hi-IN': 'नमस्ते! मैं आपकी सहायता के लिए तैयार हूँ।',
  'bn-IN': 'নমস্কার! আমি আপনাকে সাহায্য করতে প্রস্তুত।',
  'ta-IN': 'வணக்கம்! இன்று நான் உங்களுக்கு எப்படி உதவலாம்?',
  'te-IN': 'నమస్కారం! మీకు సహాయం చేయడానికి నేను సిద్ధంగా ఉన్నాను.',
  'kn-IN': 'ನಮಸ್ಕಾರ! ನಿಮಗೆ ಸಹಾಯ ಮಾಡಲು ನಾನು ಸಿದ್ಧವಾಗಿದ್ದೇನೆ.',
  'ml-IN': 'നമസ്കാരം! നിങ്ങളെ സഹായിക്കാൻ ഞാൻ തയ്യാറാണ്.',
  'mr-IN': 'नमस्कार! मी तुमची मदत करण्यासाठी तयार आहे.',
  'gu-IN': 'નમસ્તે! હું તમને મદદ કરવા તૈયાર છું.',
  'pa-IN': 'ਸਤ ਸ੍ਰੀ ਅਕਾਲ! ਮੈਂ ਤੁਹਾਡੀ ਮਦਦ ਲਈ ਤਿਆਰ ਹਾਂ।',
  'od-IN': 'ନମସ୍କାର! ମୁଁ ଆପଣଙ୍କୁ ସାହାଯ୍ୟ କରିବାକୁ ପ୍ରସ୍ତୁତ।',
  'as-IN': 'নমস্কাৰ! মই আপোনাক সহায় কৰিবলৈ সাজু।',
};
const ENGLISH_TTS_SAMPLE = TTS_PREVIEW_SAMPLES['en-IN'];
const TAMIL_TTS_SAMPLE = TTS_PREVIEW_SAMPLES['ta-IN'];
const ANY_TTS_PURPOSE = '__any_purpose__';
type StudioContact = { name: string; phone: string };
const languagesOf = (agent: AgentProfile) => agent.languages?.length ? agent.languages : [agent.language].filter(Boolean);
const providerName = (provider: string) => provider === 'gcp' ? 'Google Cloud' : provider === 'sarvam' ? 'Sarvam' : provider;
const defaultModels = {
  stt: { sarvam: 'saaras:v4', gcp: 'chirp_3', sherpa: 'indicconformer-ta-ctc-int8' },
  tts: { sarvam: 'bulbul:v4-flash', gcp: 'en-US-Chirp3-HD-Charon', chiefvoice: 'chiefvoice-indic-onnx-v1' },
  llm: { sarvam: 'sarvam-105b-conversations', gcp: 'gemini-3.5-flash-lite' },
} as const;
const blankAgent = (): AgentDraft => ({ name: '', connection_type: 'websocket', call_direction: 'both', inbound_number_id: null,
  outbound_number_id: null, websocket_connection_id: null, stt_provider: 'sherpa', tts_provider: 'chiefvoice', llm_provider: 'gcp',
  stt_model: defaultModels.stt.sherpa, tts_model: defaultModels.tts.chiefvoice,
  tts_voice: '',
  llm_model: defaultModels.llm.gcp, language: 'Tamil', languages: ['Tamil'],
  knowledge_base_ids: [], post_call_knowledge_base_ids: [],
  live_prompt: 'You are a helpful voice assistant. Answer clearly and concisely.',
  post_call_enabled: false, post_call_prompt: 'Summarize the conversation and next steps.',
  post_call_provider: 'sarvam', post_call_model: defaultModels.llm.sarvam,
  post_call_webhook_url: '', post_call_webhook_token_env: '', post_call_mcp_servers: [],
  post_call_mcp_server_ids: [],
  allow_inbound_routing_override: false,
  criteria: ['Resolution', 'Customer sentiment'],
  output_schema: { type: 'object', properties: { summary: { type: 'string' } }, required: ['summary'] } });

function VoiceStudio({ agent, readOnly = false, onSessionActivityChange }: {
  agent: AgentProfile; readOnly?: boolean; onSessionActivityChange?: (mode: 'idle' | 'web' | 'phone') => void;
}) {
  const notify = useToast();
  const telephony = useQuery({ queryKey: ['telephony-config'], queryFn: getTelephonyConfig });
  const recordingSettings = useQuery({ queryKey: ['recording'], queryFn: getRecording });
  const workspaceSettings = useQuery({ queryKey: ['workspace-settings'], queryFn: () => getWorkspaceSettings() });
  const [phase, setPhase] = useState<'idle' | 'connecting' | 'live'>('idle');
  const [waveSpeaker, setWaveSpeaker] = useState<VoiceWaveSpeaker>('you');
  const [waveforms, setWaveforms] = useState<{ you: number[]; agent: number[] }>(() => ({
    you: Array.from({ length: 24 }, () => 0.035), agent: Array.from({ length: 24 }, () => 0.035),
  }));
  const [message, setMessage] = useState('');
  const { values: promptValues, setValue: setPromptValue, saveValues, hasUnsavedChanges, hasSavedValues } = usePromptVariableValues(agent.id);
  const variableNames = promptVariableNames(agent.live_prompt, agent.post_call_enabled ? agent.post_call_prompt : '');
  const variablesReady = variableNames.every(name => promptValues[name]?.trim());
  const [mode, setMode] = useState<'web' | 'phone'>('web');
  const [destination, setDestination] = useState('');
  const [contactName, setContactName] = useState('');
  const [savingContact, setSavingContact] = useState(false);
  const [savedContacts, setSavedContacts] = useState<StudioContact[]>(() => {
    try {
      const saved = localStorage.getItem(`chiefvoice.test-contacts.${agent.id}`);
      const contacts = saved ? JSON.parse(saved) as unknown : [];
      return Array.isArray(contacts) ? contacts.filter((item): item is StudioContact =>
        Boolean(item) && typeof item.name === 'string' && typeof item.phone === 'string') : [];
    } catch { return []; }
  });
  const [recordingChoice, setRecordingChoice] = useState<'default' | 'off' | 'platform'>('default');
  const [recordingMenuAnchor, setRecordingMenuAnchor] = useState<HTMLElement | null>(null);
  const recording: RecordingMode = recordingChoice === 'default' ? recordingSettings.data?.mode || 'off' : recordingChoice;
  const [recordingStartedAt, setRecordingStartedAt] = useState<number | null>(null);
  const [recordingElapsed, setRecordingElapsed] = useState(0);
  const [phoneBatch, setPhoneBatch] = useState<Outbound | null>(null);
  const [muted, setMuted] = useState(false);
  const [endingCall, setEndingCall] = useState(false);

  useEffect(() => {
    onSessionActivityChange?.(phase === 'idle' ? 'idle' : mode);
  }, [mode, onSessionActivityChange, phase]);
  useEffect(() => {
    if (workspaceSettings.data?.default_test_mode) setMode(workspaceSettings.data.default_test_mode);
  }, [workspaceSettings.data?.default_test_mode]);
  const startGeneration = useRef(0);
  const liveSession = useRef<VoiceSession | null>(null);
  const phoneBatchRef = useRef<Outbound | null>(null);
  const phoneStatus = useQuery({
    queryKey: ['phone-test-status', phoneBatch?.batch_id],
    queryFn: async ({ signal }) => (await api.get<Outbound>(customerPath + '/outbound/' + encodeURIComponent(phoneBatch!.batch_id), { signal })).data,
    enabled: mode === 'phone' && phase === 'live' && Boolean(phoneBatch?.batch_id),
    refetchInterval: query => isOutboundComplete(query.state.data) ? false : 1500,
    refetchIntervalInBackground: false,
    staleTime: 2 * 60_000,
  });
  const outboundNumber = telephony.data?.numbers.find(number => number.id === agent.outbound_number_id);
  const validDestination = normalizeTestPhoneNumber(destination);
  const selectedContact = savedContacts.find(contact => contact.phone === validDestination) || null;
  const showSaveContact = !!validDestination && !selectedContact;
  const activeLevels = waveSpeaker === 'agent' ? waveforms.agent : waveforms.you;
  const voicePeak = Math.max(0, ...activeLevels);
  const voiceAverage = activeLevels.reduce((sum, level) => sum + level, 0) / Math.max(1, activeLevels.length);
  const orbScaleX = Math.min(1.2, 0.84 + voiceAverage * 1.8 + voicePeak * 0.1);
  const orbScaleY = Math.min(1.18, 0.9 + voicePeak * 0.35);

  useEffect(() => {
    try { localStorage.setItem(`chiefvoice.test-contacts.${agent.id}`, JSON.stringify(savedContacts)); } catch { /* Local contact shortcuts are optional. */ }
  }, [agent.id, savedContacts]);

  useEffect(() => {
    if (phase !== 'live' || mode !== 'web' || recording !== 'platform' || recordingStartedAt === null) {
      setRecordingElapsed(0);
      return;
    }
    const update = () => setRecordingElapsed(Math.floor((Date.now() - recordingStartedAt) / 1000));
    update();
    const timer = window.setInterval(update, 1000);
    return () => window.clearInterval(timer);
  }, [phase, mode, recording, recordingStartedAt]);

  function updatePhoneBatch(batch: Outbound | null) {
    phoneBatchRef.current = batch;
    setPhoneBatch(batch);
  }

  async function endPhoneJob(batchId: string, jobId: string) {
    try {
      const response = await api.get<Outbound>(customerPath + '/outbound/' + encodeURIComponent(batchId));
      const job = response.data.jobs.find(item => item.job_id === jobId);
      if (job?.provider_call_id && !['ended', 'failed', 'rejected'].includes(job.status)) {
        await api.post(customerPath + '/outbound/jobs/' + encodeURIComponent(jobId) + '/hangup');
      }
    } catch { /* Best-effort one-shot cleanup when leaving an active test call. */ }
  }

  useEffect(() => () => {
    startGeneration.current++;
    liveSession.current?.stop();
    const batch = phoneBatchRef.current;
    const job = batch?.jobs[0];
    if (batch && job && !['ended', 'failed', 'rejected'].includes(job.status)) {
      void endPhoneJob(batch.batch_id, job.job_id);
    }
  }, []);

  useEffect(() => {
    const batch = phoneStatus.data;
    if (!batch) return;
    updatePhoneBatch(batch);
    const job = batch.jobs[0];
    if (!job) {
      setPhase('idle'); setEndingCall(false); setMessage('Call status is unavailable.');
    } else if (job.status === 'ended') {
      setPhase('idle'); setEndingCall(false); setMessage('Call ended.');
    } else if (job.status === 'failed' || job.status === 'rejected') {
      setPhase('idle'); setEndingCall(false); setMessage('The call could not connect.');
    } else if (endingCall) setMessage('Ending call…');
    else if (job.status === 'answered') setMessage('Call connected.');
    else if (job.status === 'ringing') setMessage('Your phone is ringing…');
    else setMessage('Calling your phone…');
  }, [phoneStatus.data, endingCall]);

  async function refreshPhoneStatus() { await phoneStatus.refetch(); }

  async function start() {
    if (mode === 'phone') {
      if (!validDestination || !agent.outbound_number_id) return;
      const generation = ++startGeneration.current;
      setPhase('connecting'); setMessage('Checking STT, LLM, and TTS before placing the call…'); setPhoneBatch(null);
      phoneBatchRef.current = null;
      try {
        await api.post(`${customerPath}/agents/${encodeURIComponent(agent.id)}/pipeline-readiness`);
        if (generation !== startGeneration.current) return;
        setMessage('Pipeline ready. Placing your test call…');
        const result = await api.post<Outbound>(customerPath + '/outbound', {
          number_id: agent.outbound_number_id, agent_id: agent.id, destinations: [validDestination],
          mode: 'immediate', recording_mode: recording, prompt_variables: promptValues,
        }, { headers: { 'Idempotency-Key': crypto.randomUUID() } });
        if (generation !== startGeneration.current) {
          const job = result.data.jobs[0];
          if (job) void endPhoneJob(result.data.batch_id, job.job_id);
          return;
        }
        updatePhoneBatch(result.data);
        setMessage('Calling your phone…'); setPhase('live');
        notify('Test call started.', 'success');
      } catch (error) {
        if (generation !== startGeneration.current) return;
        setPhase('idle'); setMessage(errorMessage(error)); notify(errorMessage(error), 'error');
      }
      return;
    }
    const generation = ++startGeneration.current;
    setPhase('connecting'); setMessage('');
    setWaveSpeaker('you'); setWaveforms({ you: Array.from({ length: 24 }, () => 0.035), agent: Array.from({ length: 24 }, () => 0.035) });
    try {
      const response = await api.post<{ session_id: string; websocket_url: string; runtime_ready_signal?: boolean }>(customerPath + '/direct-sessions', {
        channel: 'web', agent_id: agent.id, websocket_connection_id: agent.websocket_connection_id, recording,
        test_mode: agent.connection_type === 'telephony', prompt_variables: promptValues,
      });
      if (generation !== startGeneration.current) return;
      const url = new URL(response.data.websocket_url);
      if (import.meta.env.DEV) { url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'; url.host = location.host; }
      const session = new VoiceSession(
        reason => {
          setPhase('idle'); setMuted(false); setRecordingStartedAt(null); setMessage('');
          notify(reason || 'Session ended.', 'info');
        },
        (speaker, levels) => { setWaveSpeaker(speaker); setWaveforms(previous => ({ ...previous, [speaker]: levels })); },
      );
      liveSession.current = session;
      const connected = await session.start(url.toString(), response.data.runtime_ready_signal === true);
      if (generation !== startGeneration.current || !connected) return;
      setRecordingStartedAt(recording === 'platform' ? Date.now() : null);
      setPhase('live'); notify('Voice session started.', 'success');
    } catch (error) {
      if (generation !== startGeneration.current) return;
      setPhase('idle'); setMessage(errorMessage(error)); notify(errorMessage(error), 'error');
    }
  }
  async function stop() {
    if (mode === 'phone') {
      const batch = phoneBatchRef.current;
      const job = batch?.jobs[0];
      if (!batch || !job) {
        startGeneration.current++;
        setPhase('idle'); setMessage('Call setup cancelled.');
        return;
      }
      if (!job.provider_call_id) {
        setMessage('The carrier is still starting the call.');
        return;
      }
      setEndingCall(true); setMessage('Ending call…');
      try {
        await api.post(`${customerPath}/outbound/jobs/${encodeURIComponent(job.job_id)}/hangup`);
        notify('Ending the test call.', 'info');
      } catch (error) {
        setEndingCall(false); setMessage(errorMessage(error)); notify(errorMessage(error), 'error');
      }
      return;
    }
    startGeneration.current++;
    liveSession.current?.stop(); liveSession.current = null;
    setPhase('idle'); setMuted(false); setRecordingStartedAt(null); setMessage('');
    setWaveSpeaker('you'); setWaveforms({ you: Array.from({ length: 24 }, () => 0.035), agent: Array.from({ length: 24 }, () => 0.035) });
    notify('Session ended.', 'info');
  }
  const canPhoneTest = agent.connection_type === 'telephony' && !!agent.outbound_number_id;
  const phoneJob = phoneBatch?.jobs[0];
  const phoneConnected = mode === 'phone' && phase === 'live' && phoneJob?.status === 'answered';
  const showWaveform = mode !== 'phone' || phoneConnected;
  const recordingLabel = recordingChoice === 'default'
    ? `Recording ${recordingSettings.data?.mode === 'platform' ? 'on' : recordingSettings.isPending ? 'loading' : 'off'}, using workspace default`
    : recordingChoice === 'platform' ? 'Platform recording on' : 'Recording off';
  const recordingControl = <>
    <Tooltip title={recordingLabel}>
      <span><IconButton className={`studio-recording-icon ${recording === 'platform' ? 'is-recording' : ''}`}
        aria-label={recordingLabel} onClick={event => setRecordingMenuAnchor(event.currentTarget)}
        disabled={phase !== 'idle'} size="small"><CircleDot size={19} /></IconButton></span>
    </Tooltip>
    <Menu anchorEl={recordingMenuAnchor} open={Boolean(recordingMenuAnchor)} onClose={() => setRecordingMenuAnchor(null)}>
      <MenuItem selected={recordingChoice === 'default'} onClick={() => { setRecordingChoice('default'); setRecordingMenuAnchor(null); }}>
        Default · workspace setting ({recordingSettings.data?.mode === 'platform' ? 'on' : recordingSettings.isPending ? 'loading' : 'off'})
      </MenuItem>
      <MenuItem selected={recordingChoice === 'off'} onClick={() => { setRecordingChoice('off'); setRecordingMenuAnchor(null); }}>Off</MenuItem>
      <MenuItem selected={recordingChoice === 'platform'} onClick={() => { setRecordingChoice('platform'); setRecordingMenuAnchor(null); }}>Platform recording</MenuItem>
    </Menu>
  </>;
  const statusLabel = phase === 'connecting' ? mode === 'phone' ? 'Connecting phone call' : 'Connecting to agent'
      : phase === 'live' && mode === 'phone' ? endingCall ? 'Ending call'
        : phoneJob?.status === 'answered' ? 'Call connected' : 'Calling your phone'
        : phase === 'live' ? waveSpeaker === 'agent' ? 'Agent speaking' : muted ? 'Microphone muted' : 'Listening to you'
          : mode === 'phone' ? 'Phone call test' : 'Browser test';
  return <Stack className="studio">
    <div className={`studio-wave-panel ${phase === 'live' && (mode !== 'phone' || phoneConnected) ? 'is-live' : phase === 'connecting' ? 'is-connecting' : 'is-idle'} ${mode === 'phone' && !phoneConnected ? 'is-phone-pending' : ''}`}>
      <div className="studio-wave-status"><span className={phase === 'live' && (mode !== 'phone' || phoneConnected) ? 'is-live' : ''} />{statusLabel}</div>
      {showWaveform && <div className={`studio-waveform chatgpt-waveform ${phase === 'connecting' ? 'is-connecting' : ''} ${waveSpeaker === 'agent' ? 'is-agent-speaking' : 'is-caller-speaking'}`} role="img" aria-label={phase === 'connecting' ? 'Connecting to agent' : phase === 'live'
        ? mode === 'phone' ? 'Phone call activity waveform' : `${waveSpeaker === 'agent' ? 'Agent' : muted ? 'Muted microphone' : 'Microphone'} audio waveform`
        : 'Voice activity orb'} style={{ transform: `scale(${orbScaleX.toFixed(3)}, ${orbScaleY.toFixed(3)})` } as CSSProperties} />}
      <Typography className="studio-wave-caption" variant="caption">
        {phase === 'live' && mode === 'phone' && phoneConnected ? 'Your phone is connected to the agent.'
            : phase === 'live' && mode === 'phone' ? 'Waiting for your phone to connect.'
            : mode === 'phone' ? 'Enter the phone number you want the agent to call.'
              : phase === 'live' ? 'Speak naturally. Mute your microphone whenever you need.'
                : 'Your microphone and agent audio appear here.'}
      </Typography>
    </div>
    <>
      <div className="studio-selected-mode">
        <div className="studio-mode-switch" role="group" aria-label="Test method">
          <Button size="small" variant={mode === 'web' ? 'contained' : 'text'} disabled={phase !== 'idle'}
            startIcon={<Wifi size={14} />} onClick={() => { setMode('web'); setMessage(''); updatePhoneBatch(null); }}>Browser</Button>
          <Button size="small" variant={mode === 'phone' ? 'contained' : 'text'} disabled={phase !== 'idle'}
            startIcon={<Phone size={14} />} onClick={() => { setMode('phone'); setMessage(''); }}>Phone call</Button>
        </div>
        {mode === 'web' && phase === 'live' && recording === 'platform' && <div className="studio-recording-live" role="status" aria-label="Recording time">
          <CircleDot size={15} /><span>{String(Math.floor(recordingElapsed / 60)).padStart(2, '0')}:{String(recordingElapsed % 60).padStart(2, '0')}</span>
        </div>}
      </div>
      <PromptVariableFields key={agent.id} storageKey={agent.id} names={variableNames} values={promptValues}
        onSave={saveValues} hasUnsavedChanges={hasUnsavedChanges} hasSavedValues={hasSavedValues}
        onChange={setPromptValue} disabled={phase !== 'idle'} />
      {mode === 'phone' ? <>
        <div className="studio-phone-form">
          <Autocomplete<StudioContact, false, false, true>
            freeSolo openOnFocus options={savedContacts} value={selectedContact} inputValue={destination}
            getOptionLabel={option => typeof option === 'string' ? option : option.phone}
            isOptionEqualToValue={(option, value) => typeof value !== 'string' && option.phone === value.phone}
            filterOptions={(options, state) => selectedContact ? options : options.filter(contact =>
              `${contact.name} ${contact.phone}`.toLowerCase().includes(state.inputValue.toLowerCase()))}
            onInputChange={(_, value) => setDestination(value.replace(/\s+/g, ''))}
            onChange={(_, value) => setDestination(typeof value === 'string' ? value : value?.phone || '')}
            disabled={phase !== 'idle'}
            renderOption={(props, contact) => <li {...props} key={`${contact.name}:${contact.phone}`}>
              <span className="studio-contact-option"><strong>{contact.name}</strong><small>{contact.phone}</small></span>
              <IconButton size="small" type="button" aria-label={`Remove ${contact.name}`} onClick={event => {
                event.preventDefault(); event.stopPropagation();
                setSavedContacts(current => current.filter(item => item !== contact));
              }}><X size={14} /></IconButton>
            </li>}
            renderInput={params => <TextField {...params} label="Number to call" type="tel" placeholder="Type or choose a number"
              error={!!destination && !validDestination}
              onBlur={() => { if (validDestination) setDestination(validDestination); }}
              helperText={outboundNumber ? `Using agent caller ID ${outboundNumber.number || outboundNumber.id}` : 'Assign an outbound number to this agent first'}
              InputProps={{ ...params.InputProps, endAdornment: <>
                {showSaveContact && <IconButton type="button" size="small" aria-label="Save this number" title="Save number"
                  onClick={() => { setContactName(''); setSavingContact(true); }}><Plus size={18} /></IconButton>}
                {params.InputProps.endAdornment}
              </> }} />}
          />
          {savingContact && <div className="studio-contact-save-row">
            <TextField label="Contact name" placeholder="Name" size="small" value={contactName}
              onChange={event => setContactName(event.target.value)} disabled={phase !== 'idle'} inputProps={{ maxLength: 64 }} autoFocus />
            <IconButton type="button" aria-label="Save contact" color="primary" disabled={!contactName.trim()}
              onClick={() => {
                const next = { name: contactName.trim(), phone: validDestination };
                setSavedContacts(current => [...current.filter(contact => contact.phone !== next.phone), next].slice(-12));
                setContactName(''); setSavingContact(false);
              }}><Check size={18} /></IconButton>
            <IconButton type="button" aria-label="Cancel saving contact" onClick={() => { setContactName(''); setSavingContact(false); }}><X size={17} /></IconButton>
          </div>}
          {phase === 'connecting' ? <>
            <Typography className="studio-progress-note" variant="body2">{message || 'Preparing your call…'}</Typography>
            <Button variant="outlined" onClick={() => { startGeneration.current++; setPhase('idle'); setMessage('Call setup cancelled.'); }}>Cancel setup</Button>
          </> : phase === 'live' ? <Button variant="contained" color="error" startIcon={<Square size={16} />}
            disabled={endingCall || !phoneJob?.provider_call_id} onClick={() => void stop()}>
            {endingCall ? 'Ending call…' : 'End call'}
          </Button> : <div className="studio-start-row"><div className="studio-recording-control">{recordingControl}</div>
            <Button variant="contained" startIcon={<Phone size={17} />} onClick={() => void start()}
              disabled={readOnly || workspaceSettings.isPending || recordingSettings.isPending && recordingChoice === 'default'
                || !canPhoneTest || !validDestination || !variablesReady}>Start call</Button>
          </div>}
          {phoneBatch && <div className="studio-progress-note"><Typography variant="body2">{message}</Typography>
            {phase === 'live' && <Button size="small" startIcon={<RefreshCw size={14} />}
              disabled={phoneStatus.isFetching} onClick={() => void refreshPhoneStatus()}>Refresh status</Button>}
          </div>}
        </div>
      </> : <>
        {phase === 'connecting' && <Typography className="studio-progress-note" variant="body2">
          Connecting to the agent…
        </Typography>}
        {phase === 'live' ? <div className="studio-live-actions">
          <Button variant="outlined" startIcon={muted ? <Mic size={16} /> : <MicOff size={16} />}
            onClick={() => { const next = !muted; liveSession.current?.setMuted(next); setMuted(next); }}>
            {muted ? 'Unmute' : 'Mute'}
          </Button>
          <Button variant="contained" color="error" startIcon={<Square size={16} />} onClick={() => void stop()}>
            End session
          </Button>
        </div> : phase === 'connecting' ? <Button variant="outlined" onClick={() => void stop()}>Cancel</Button>
          : <div className="studio-start-row"><div className="studio-recording-control">{recordingControl}</div>
            <Button variant="contained" startIcon={<Mic size={17} />} onClick={() => void start()}
              disabled={readOnly || workspaceSettings.isPending || recordingSettings.isPending && recordingChoice === 'default' || !variablesReady}>Start</Button>
          </div>}
      </>}
    </>
  </Stack>;
}

export default function AgentsPage({ agentId, pageMode = 'list' }: {
  agentId?: string; pageMode?: 'list' | 'detail' | 'create' | 'edit';
}) {
  const notify = useToast();
  const navigate = useNavigate();
  const { canWrite } = usePermissions();
  const client = useQueryClient();
  const query = useQuery({ queryKey: ['agents'], queryFn: getAgents });
  const versionsQuery = useQuery({ queryKey: ['agent-versions', agentId], queryFn: () => getAgentVersions(agentId!),
    enabled: (pageMode === 'edit' || pageMode === 'detail') && Boolean(agentId) });
  const knowledgeBases = useQuery({ queryKey: ['knowledge-bases'], queryFn: getKnowledgeBases });
  const mcpServers = useQuery({ queryKey: ['mcp-servers'], queryFn: getMCPServers });
  const telephony = useQuery({ queryKey: ['telephony-config'], queryFn: getTelephonyConfig });
  const providerProfiles = useQuery({ queryKey: ['provider-profiles'], queryFn: getProviderProfiles });
  const [editing, setEditing] = useState<AgentProfile | null | false>(false);
  const [editorStep, setEditorStep] = useState(0);
  const [showAllTtsVoices, setShowAllTtsVoices] = useState(false);
  const [agentHeaderSlot, setAgentHeaderSlot] = useState<HTMLElement | null>(null);
  const [agentBreadcrumbSlot, setAgentBreadcrumbSlot] = useState<HTMLElement | null>(null);
  const [selectedVersionNumber, setSelectedVersionNumber] = useState<number | null>(null);
  const [versionMenuAnchor, setVersionMenuAnchor] = useState<HTMLElement | null>(null);
  const versionAgentId = useRef<string | null>(null);
  const [form, setForm] = useState<AgentDraft>(blankAgent());
  const inboundRoutingPreview = useQuery({
    queryKey: ['inbound-routing-preview', form.inbound_number_id],
    queryFn: () => getInboundRoutingPreview(form.inbound_number_id!),
    enabled: (pageMode === 'create' || pageMode === 'edit') && form.connection_type === 'telephony'
      && form.call_direction !== 'outbound' && !!form.inbound_number_id,
    staleTime: 0,
  });
  const [criteriaText, setCriteriaText] = useState('');
  const [schemaText, setSchemaText] = useState('');
  const [activeStudio, setActiveStudio] = useState<AgentProfile | null>(null);
  const [studioSessionMode, setStudioSessionMode] = useState<'idle' | 'web' | 'phone'>('idle');
  const [livePromptExpanded, setLivePromptExpanded] = useState(false);
  const [previewingAgentId, setPreviewingAgentId] = useState<string | null>(null);
  const [ttsPreviewText, setTtsPreviewText] = useState(ENGLISH_TTS_SAMPLE);
  const [ttsPreviewLanguage, setTtsPreviewLanguage] = useState('');
  const [ttsPreviewPurpose, setTtsPreviewPurpose] = useState('');
  const [ttsPreviewOpen, setTtsPreviewOpen] = useState(false);
  const [ttsPreviewAutoPlay, setTtsPreviewAutoPlay] = useState(false);
  const [previewedTtsVoiceKey, setPreviewedTtsVoiceKey] = useState('');
  const previewAudio = useRef<HTMLAudioElement | null>(null);
  const previewObjectUrl = useRef<string | null>(null);
  const previewGeneration = useRef(0);
  const previewRequest = useRef<AbortController | null>(null);
  const [remove, setRemove] = useState<AgentProfile | null>(null);
  const [schemaError, setSchemaError] = useState('');

  useEffect(() => { setLivePromptExpanded(false); }, [agentId]);

  function stopVoicePreview() {
    previewGeneration.current++;
    previewRequest.current?.abort();
    previewRequest.current = null;
    if (previewAudio.current) {
      previewAudio.current.onended = null;
      previewAudio.current.onerror = null;
      previewAudio.current.pause();
      previewAudio.current.src = '';
      previewAudio.current = null;
    }
    if (previewObjectUrl.current) URL.revokeObjectURL(previewObjectUrl.current);
    previewObjectUrl.current = null;
    setPreviewingAgentId(null);
  }

  useEffect(() => () => {
    previewGeneration.current++;
    previewAudio.current?.pause();
    if (previewObjectUrl.current) URL.revokeObjectURL(previewObjectUrl.current);
  }, []);

  async function previewVoice(key: string, payload: Record<string, unknown>) {
    if (previewingAgentId === key) {
      stopVoicePreview();
      return;
    }
    stopVoicePreview();
    const generation = ++previewGeneration.current;
    const controller = new AbortController();
    previewRequest.current = controller;
    setPreviewingAgentId(key);
    try {
      const response = await api.post<Blob>(
        `${customerPath}/tts/preview`, payload,
        { responseType: 'blob', timeout: 60000, signal: controller.signal },
      );
      if (generation !== previewGeneration.current) return;
      setPreviewedTtsVoiceKey(`${String(payload.provider_id || '')}/${String(payload.model_id || '')}/${String(payload.voice_id || '')}`);
      const objectUrl = URL.createObjectURL(response.data);
      const audio = new Audio(objectUrl);
      previewObjectUrl.current = objectUrl;
      previewAudio.current = audio;
      const finish = () => {
        if (generation !== previewGeneration.current) return;
        previewRequest.current = null;
        previewAudio.current = null;
        if (previewObjectUrl.current) URL.revokeObjectURL(previewObjectUrl.current);
        previewObjectUrl.current = null;
        setPreviewingAgentId(null);
      };
      audio.onended = finish;
      audio.onerror = () => {
        finish();
        notify('The voice preview audio could not be played.', 'error');
      };
      await audio.play();
    } catch (error) {
      if (generation !== previewGeneration.current || controller.signal.aborted) return;
      let message = errorMessage(error);
      const responseData = (error as { response?: { data?: unknown } }).response?.data;
      if (responseData instanceof Blob) {
        try {
          const payload = JSON.parse(await responseData.text()) as { detail?: unknown };
          if (typeof payload.detail === 'string') message = payload.detail;
        } catch { /* Keep the standard request error when the response is not JSON. */ }
      }
      stopVoicePreview();
      notify(message, 'error');
    }
  }

  function openEditor(agent?: AgentProfile) {
    setEditorStep(0);
    setShowAllTtsVoices(false);
    setEditing(agent || null);
    const defaults = blankAgent();
    const defaultProvider = (stage: 'stt' | 'tts' | 'llm', fallback: string) =>
      query.data?.stage_providers[stage].find(item => item.default_provider)?.id || fallback;
    const initial: AgentDraft = { ...defaults,
      stt_provider: defaultProvider('stt', defaults.stt_provider),
      tts_provider: defaultProvider('tts', defaults.tts_provider),
      llm_provider: defaultProvider('llm', defaults.llm_provider),
      post_call_provider: defaultProvider('llm', defaults.post_call_provider),
    };
    const defaultFor = (stage: 'stt' | 'tts' | 'llm', provider: string) =>
      query.data?.stage_providers[stage].find(item => item.id === provider)?.default_model || '';
    const next: AgentDraft = agent ? { ...agent, languages: languagesOf(agent),
      stt_model: agent.stt_model || defaultModels.stt[agent.stt_provider as keyof typeof defaultModels.stt] || '',
      tts_model: agent.tts_model || defaultModels.tts[agent.tts_provider as keyof typeof defaultModels.tts] || '',
      tts_voice: agent.tts_voice || query.data?.tts_voices_by_model[agent.tts_provider]?.[
        agent.tts_model || defaultModels.tts[agent.tts_provider as keyof typeof defaultModels.tts] || ''
      ]?.[0]?.id || '',
      llm_model: agent.llm_model || defaultModels.llm[agent.llm_provider as keyof typeof defaultModels.llm] || '',
      post_call_provider: agent.post_call_provider || 'sarvam',
      post_call_model: agent.post_call_model || '',
      knowledge_base_ids: agent.knowledge_base_ids || [],
      post_call_knowledge_base_ids: agent.post_call_knowledge_base_ids || [],
      post_call_mcp_server_ids: agent.post_call_mcp_server_ids || [],
      post_call_webhook_url: agent.post_call_webhook_url || '',
      post_call_webhook_token_env: agent.post_call_webhook_token_env || '',
      post_call_mcp_servers: agent.post_call_mcp_servers || [],
      allow_inbound_routing_override: false,
    } : { ...initial,
      stt_model: query.data?.stage_providers.stt.find(item => item.id === initial.stt_provider)?.models?.includes(initial.stt_model)
        ? initial.stt_model : defaultFor('stt', initial.stt_provider) || initial.stt_model,
      tts_model: defaultFor('tts', initial.tts_provider) || initial.tts_model,
      tts_voice: query.data?.tts_voices_by_model[initial.tts_provider]?.[
        defaultFor('tts', initial.tts_provider) || initial.tts_model
      ]?.[0]?.id || initial.tts_voice,
      llm_model: defaultFor('llm', initial.llm_provider) || initial.llm_model,
      post_call_model: defaultFor('llm', initial.post_call_provider) || initial.post_call_model,
    };
    setForm(next);
    setTtsPreviewText(next.languages[0]?.toLowerCase() === 'tamil' ? TAMIL_TTS_SAMPLE : ENGLISH_TTS_SAMPLE);
    setTtsPreviewLanguage('');
    setTtsPreviewPurpose('');
    stopVoicePreview();
    setCriteriaText(next.criteria.join('\n'));
    setSchemaText(JSON.stringify(next.output_schema, null, 2));
    setSchemaError('');
  }
  const isEditorPage = pageMode === 'create' || pageMode === 'edit';
  function buildAgentBody() {
    let output_schema: Record<string, unknown>;
    try { output_schema = JSON.parse(schemaText) as Record<string, unknown>; }
    catch { setSchemaError('Enter a valid JSON schema.'); throw new Error('invalid_schema_json'); }
    setSchemaError('');
    const languages = [...new Set(form.languages.map(item => item.trim()).filter(Boolean))];
    const body = { ...form, languages, language: languages[0] || '',
      inbound_number_id: form.connection_type === 'telephony' ? form.inbound_number_id || null : null,
      outbound_number_id: form.connection_type === 'telephony' ? form.outbound_number_id || null : null,
      websocket_connection_id: form.connection_type === 'websocket' ? form.websocket_connection_id || null : null,
      criteria: criteriaText.split('\n').map(item => item.trim()).filter(Boolean), output_schema };
    return body;
  }
  const save = useMutation({ mutationFn: async () => {
    const body = buildAgentBody();
    if (!editing) return { agent: (await api.post<AgentProfile>(`${customerPath}/agents`, body)).data, created: true };
    const currentVersion = versionsQuery.data?.current_version || selectedVersionNumber || 1;
    if (selectedVersionNumber && selectedVersionNumber !== currentVersion) {
      const result = await updateAgentVersion(editing.id, selectedVersionNumber, body);
      return { agent: result.agent, created: false, savedVersion: result.saved_version, historical: true };
    }
    return { agent: (await api.put<AgentProfile>(`${customerPath}/agents/${editing.id}`, body)).data,
      created: false, savedVersion: currentVersion, historical: false };
  }, onSuccess: result => {
    setActiveStudio(current => current?.id === result.agent.id ? result.agent : current);
    void client.invalidateQueries({ queryKey: ['agents'] });
    if (result.created) {
      setEditing(false);
      notify('Agent created.', 'success');
      navigate(`/agents/${encodeURIComponent(result.agent.id)}`);
    } else {
      void client.invalidateQueries({ queryKey: ['agent-versions', result.agent.id] });
      notify(`Version v${result.savedVersion} saved${result.historical ? ' in place' : ''}.`, 'success');
    }
  }, onError: error => { if (!(error instanceof Error && error.message === 'invalid_schema_json')) notify(errorMessage(error), 'error'); } });
  const saveVersion = useMutation({ mutationFn: async () => {
    if (!editing) throw new Error('An existing agent is required to create a version.');
    return createAgentVersion(editing.id, buildAgentBody());
  }, onSuccess: result => {
    setSelectedVersionNumber(result.current_version);
    setActiveStudio(current => current?.id === result.agent.id ? result.agent : current);
    void client.invalidateQueries({ queryKey: ['agents'] });
    void client.invalidateQueries({ queryKey: ['agent-versions', result.agent.id] });
    notify(`Saved as version v${result.current_version}.`, 'success');
  }, onError: error => { if (!(error instanceof Error && error.message === 'invalid_schema_json')) notify(errorMessage(error), 'error'); } });
  const activateVersion = useMutation({ mutationFn: async (version: number) => {
    if (!agentId) throw new Error('An agent is required to activate a version.');
    return activateAgentVersion(agentId, version);
  }, onSuccess: result => {
    setSelectedVersionNumber(result.active_version);
    setActiveStudio(current => current?.id === result.agent.id ? result.agent : current);
    void client.invalidateQueries({ queryKey: ['agents'] });
    void client.invalidateQueries({ queryKey: ['agent-versions', result.agent.id] });
    notify(`Version v${result.active_version} is now the default.`, 'success');
  }, onError: error => notify(errorMessage(error), 'error') });
  const removeAgent = useMutation({ mutationFn: async (agent: AgentProfile) => api.delete(`${customerPath}/agents/${agent.id}`),
    onSuccess: (_, agent) => { setRemove(null); if (activeStudio?.id === agent.id) setActiveStudio(null);
      notify('Agent removed.', 'success'); void client.invalidateQueries({ queryKey: ['agents'] });
      if (agentId === agent.id) navigate('/agents'); },
    onError: error => notify(errorMessage(error), 'error') });
  const agents = query.data?.agents || [];
  const selectedAgent = agentId ? agents.find(agent => agent.id === agentId) || null : null;
  useEffect(() => {
    if (versionAgentId.current !== agentId) {
      versionAgentId.current = agentId || null;
      setSelectedVersionNumber(null);
      setVersionMenuAnchor(null);
    }
  }, [agentId]);
  useEffect(() => {
    if ((pageMode === 'edit' || pageMode === 'detail') && selectedVersionNumber == null && versionsQuery.data?.current_version) {
      setSelectedVersionNumber(versionsQuery.data.current_version);
    }
  }, [pageMode, selectedVersionNumber, versionsQuery.data]);
  const missingAgentNotice = useRef('');
  const activeTtsVoices: AgentTTSVoice[] = query.data?.tts_voices_by_model[form.tts_provider]?.[form.tts_model] || [];
  const activeTtsModelLanguages = query.data?.tts_languages_by_model[form.tts_provider]?.[form.tts_model] || [];
  const activeSttModelLanguages = query.data?.stt_languages_by_model[form.stt_provider]?.[form.stt_model] || [];
  const speechModelCapabilitiesMissing = query.data?.core_engine.id === 'chiefvoice-managed'
    && (!activeSttModelLanguages.length || !activeTtsModelLanguages.length);
  const ttsPreviewLanguages = activeTtsModelLanguages;
  const formTtsLanguage = form.languages.map(language => ttsPreviewLanguages.find(item =>
    item.label.toLowerCase().startsWith(language.toLowerCase()))?.code).find(Boolean);
  const selectedPreviewLanguage = ttsPreviewLanguages.find(item => item.code === ttsPreviewLanguage
    && form.languages.some(language => item.label.toLowerCase().startsWith(language.toLowerCase())))?.code;
  const activePreviewLanguage = selectedPreviewLanguage
    || formTtsLanguage
    || ttsPreviewLanguages[0]?.code || '';
  const activePreviewLanguageLabel = ttsPreviewLanguages.find(item => item.code === activePreviewLanguage)?.label || 'selected language';
  const languageBase = (value: string) => {
    const names: Record<string, string> = { english: 'en', hindi: 'hi', bengali: 'bn', tamil: 'ta',
      telugu: 'te', kannada: 'kn', malayalam: 'ml', marathi: 'mr', gujarati: 'gu', punjabi: 'pa',
      odia: 'od', assamese: 'as', urdu: 'ur', arabic: 'ar', spanish: 'es', french: 'fr', german: 'de',
      portuguese: 'pt', japanese: 'ja', korean: 'ko', chinese: 'zh' };
    const normalized = value.trim().toLowerCase().replaceAll('_', '-');
    return names[normalized] || normalized.split('-', 1)[0];
  };
  const sttLanguageCodes = new Set(activeSttModelLanguages.map(language => languageBase(language.code)));
  const ttsLanguageCodes = new Set(activeTtsModelLanguages.map(language => languageBase(language.code)));
  const jointlySupportedLanguageCodes = activeSttModelLanguages.length && activeTtsModelLanguages.length
    ? new Set([...sttLanguageCodes].filter(code => ttsLanguageCodes.has(code)))
    : new Set([...sttLanguageCodes, ...ttsLanguageCodes]);
  const agentLanguageOptions = jointlySupportedLanguageCodes.size
    ? COMMON_LANGUAGES.filter(language => jointlySupportedLanguageCodes.has(languageBase(language)))
    : COMMON_LANGUAGES;
  const unsupportedSelectedLanguages = jointlySupportedLanguageCodes.size
    ? form.languages.filter(language => !jointlySupportedLanguageCodes.has(languageBase(language))) : [];
  const ttsVoicesForLanguage = activeTtsVoices.filter(voice => voice.languages.includes(activePreviewLanguage))
    .sort((left, right) => Number(Boolean(right.recommended_languages?.includes(activePreviewLanguage)))
      - Number(Boolean(left.recommended_languages?.includes(activePreviewLanguage))));
  const currentRegisteredTtsVoice = activeTtsVoices.find(voice => voice.id === form.tts_voice);
  const purposeOfVoice = (voice: Pick<AgentTTSVoice, 'purpose' | 'style'>) => voice.purpose || voice.style || 'General';
  const ttsPurposeOptions = ttsVoicesForLanguage.length
    ? [ANY_TTS_PURPOSE, ...new Set(ttsVoicesForLanguage.map(purposeOfVoice))] : [];
  const selectedTtsVoiceForLanguage = ttsVoicesForLanguage.find(voice => voice.id === form.tts_voice);
  const activeTtsPurpose = ttsPurposeOptions.includes(ttsPreviewPurpose) ? ttsPreviewPurpose
    : purposeOfVoice(selectedTtsVoiceForLanguage || ttsVoicesForLanguage[0] || {});
  const ttsVoicesForPurpose = activeTtsPurpose === ANY_TTS_PURPOSE ? ttsVoicesForLanguage
    : ttsVoicesForLanguage.filter(voice => purposeOfVoice(voice) === activeTtsPurpose);
  const recommendedTtsVoicesForPurpose = ttsVoicesForPurpose.filter(voice => voice.recommended_languages?.includes(activePreviewLanguage));
  const activeTtsVoice: AgentTTSVoice | string | undefined = ttsVoicesForPurpose.find(voice => voice.id === form.tts_voice)
    || (!currentRegisteredTtsVoice && form.tts_voice ? form.tts_voice
      : recommendedTtsVoicesForPurpose[0] || ttsVoicesForPurpose[0]);
  const ttsVoiceKey = `${form.tts_provider}/${form.tts_model}/${form.tts_voice}`;
  const customTtsVoiceNeedsPreview = !!form.tts_voice && !activeTtsVoices.some(voice => voice.id === form.tts_voice)
    && previewedTtsVoiceKey !== ttsVoiceKey;
  const displayVoiceName = (agent: AgentProfile) => query.data?.tts_voices_by_model[agent.tts_provider]?.[agent.tts_model]
    ?.find(voice => voice.id === agent.tts_voice)?.label || agent.tts_voice || agent.tts_model;
  const displayVoiceGender = (agent: AgentProfile) => {
    const voice = query.data?.tts_voices_by_model[agent.tts_provider]?.[agent.tts_model]?.find(item => item.id === agent.tts_voice);
    const gender = voice?.gender || displayVoiceName(agent).match(/\b(male|female|neutral)\b/i)?.[1];
    return gender ? gender[0].toUpperCase() + gender.slice(1).toLowerCase() : 'Voice selected';
  };
  function updateSelectedTtsLanguage(languageCode: string) {
    setTtsPreviewLanguage(languageCode);
    const selectedLanguage = ttsPreviewLanguages.find(item => item.code === languageCode)?.label.split(' (')[0];
    const voicesForLanguage = activeTtsVoices.filter(voice => voice.languages.includes(languageCode));
    const recommendedVoice = voicesForLanguage.find(voice => voice.recommended_languages?.includes(languageCode));
    const currentVoice = voicesForLanguage.find(voice => voice.id === form.tts_voice);
    const selectedVoice = recommendedVoice || currentVoice || voicesForLanguage[0];
    setTtsPreviewPurpose(selectedVoice ? purposeOfVoice(selectedVoice) : '');
    if (selectedLanguage) setForm(current => ({
      ...current,
      languages: current.languages.some(item => item.toLowerCase() === selectedLanguage.toLowerCase())
        ? current.languages : [...current.languages, selectedLanguage],
      language: current.language || selectedLanguage,
      tts_voice: selectedVoice?.id || current.tts_voice,
    }));
    if (Object.values(TTS_PREVIEW_SAMPLES).includes(ttsPreviewText)) {
      setTtsPreviewText(TTS_PREVIEW_SAMPLES[languageCode] || ENGLISH_TTS_SAMPLE);
    }
  }
  function updateSelectedAgentLanguages(languages: string[]) {
    const selectedLanguages = [...new Set(languages.map(language => language.trim()).filter(Boolean))];
    const supportedLanguages = selectedLanguages.map(language => ttsPreviewLanguages.find(item =>
      item.label.toLowerCase().startsWith(language.toLowerCase()))).filter((language): language is typeof ttsPreviewLanguages[number] => Boolean(language));
    const newlySelectedLanguage = supportedLanguages.filter(language => !form.languages.some(current =>
      ttsPreviewLanguages.find(item => item.label.toLowerCase().startsWith(current.toLowerCase()))?.code === language.code)).at(-1);
    const previewLanguage = newlySelectedLanguage?.code
      || supportedLanguages.find(language => language.code === activePreviewLanguage)?.code
      || supportedLanguages[0]?.code || ttsPreviewLanguages[0]?.code || '';
    const voicesForLanguage = activeTtsVoices.filter(voice => voice.languages.includes(previewLanguage));
    const selectedVoice = voicesForLanguage.find(voice => voice.recommended_languages?.includes(previewLanguage))
      || voicesForLanguage.find(voice => voice.id === form.tts_voice) || voicesForLanguage[0];
    setTtsPreviewLanguage(previewLanguage);
    setTtsPreviewPurpose(selectedVoice ? purposeOfVoice(selectedVoice) : '');
    setForm(current => ({ ...current, languages: selectedLanguages, language: selectedLanguages[0] || '',
      tts_voice: selectedVoice?.id || current.tts_voice }));
    if (Object.values(TTS_PREVIEW_SAMPLES).includes(ttsPreviewText)) {
      setTtsPreviewText(TTS_PREVIEW_SAMPLES[previewLanguage] || ENGLISH_TTS_SAMPLE);
    }
  }
  function updateSelectedTtsPurpose(purpose: string) {
    setTtsPreviewPurpose(purpose);
    const voicesForPurpose = purpose === ANY_TTS_PURPOSE ? ttsVoicesForLanguage
      : ttsVoicesForLanguage.filter(voice => purposeOfVoice(voice) === purpose);
    const recommendedVoice = voicesForPurpose.find(voice => voice.recommended_languages?.includes(activePreviewLanguage));
    const currentVoice = voicesForPurpose.find(voice => voice.id === form.tts_voice);
    const selectedVoice = purpose === ANY_TTS_PURPOSE
      ? currentVoice || recommendedVoice || voicesForPurpose[0]
      : recommendedVoice || currentVoice || voicesForPurpose[0];
    if (selectedVoice) setForm(current => ({ ...current, tts_voice: selectedVoice.id }));
  }
  useEffect(() => {
    if (pageMode === 'create') openEditor();
    else if (pageMode === 'edit' && selectedAgent) openEditor(selectedAgent);
  }, [pageMode, selectedAgent?.id]);
  useEffect(() => {
    if (!agentId || pageMode === 'create' || query.isPending || query.isError || selectedAgent) return;
    const noticeKey = `${pageMode}:${agentId}`;
    if (missingAgentNotice.current === noticeKey) return;
    missingAgentNotice.current = noticeKey;
    notify('This agent is unavailable in the current workspace.', 'warning');
    navigate('/agents');
  }, [agentId, navigate, notify, pageMode, query.isError, query.isPending, selectedAgent]);
  useEffect(() => {
    if (pageMode !== 'create' || editing !== null || !query.data) return;
    const initial = blankAgent();
    const defaultFor = (stage: 'stt' | 'tts' | 'llm', provider: string) =>
      query.data.stage_providers[stage].find(item => item.id === provider)?.default_model || '';
    setForm(current => {
      const ttsModel = current.tts_model === initial.tts_model
        ? defaultFor('tts', current.tts_provider) || current.tts_model : current.tts_model;
      const ttsVoices = query.data.tts_voices_by_model[current.tts_provider]?.[ttsModel] || [];
      const ttsVoice = ttsModel === current.tts_model && ttsVoices.some(voice => voice.id === current.tts_voice)
        ? current.tts_voice : ttsVoices[0]?.id || '';
      return { ...current,
      stt_model: current.stt_model === initial.stt_model ? defaultFor('stt', current.stt_provider) || current.stt_model : current.stt_model,
      tts_model: ttsModel, tts_voice: ttsVoice,
      llm_model: current.llm_model === initial.llm_model ? defaultFor('llm', current.llm_provider) || current.llm_model : current.llm_model,
      post_call_model: current.post_call_model === initial.post_call_model
        ? defaultFor('llm', current.post_call_provider) || current.post_call_model : current.post_call_model,
      };
    });
  }, [pageMode, editing, query.data]);
  useEffect(() => {
    if (ttsPreviewLanguage !== activePreviewLanguage) setTtsPreviewLanguage(activePreviewLanguage);
  }, [ttsPreviewLanguage, activePreviewLanguage]);
  useEffect(() => {
    if (activeTtsVoice && typeof activeTtsVoice !== 'string' && activeTtsVoice.id !== form.tts_voice) {
      setForm(current => ({ ...current, tts_voice: activeTtsVoice.id }));
    }
  }, [activeTtsVoice, form.tts_voice]);
  useEffect(() => {
    if (!ttsPreviewAutoPlay) return;
    setTtsPreviewAutoPlay(false);
    if (!activePreviewLanguage || !form.tts_model || !activeTtsVoice || !ttsPreviewText.trim()) return;
    void previewVoice('draft', {
      provider_id: form.tts_provider,
      model_id: form.tts_model,
      voice_id: typeof activeTtsVoice === 'string' ? activeTtsVoice : activeTtsVoice.id || form.tts_voice,
      gender: typeof activeTtsVoice === 'string' ? undefined : activeTtsVoice.gender,
      languages: form.languages,
      language_code: activePreviewLanguage,
      text: ttsPreviewText,
    });
  }, [ttsPreviewAutoPlay, activePreviewLanguage, form.tts_provider, form.tts_model, form.tts_voice,
    form.languages, activeTtsVoice, ttsPreviewText, previewVoice]);
  useEffect(() => {
    if (previewingAgentId === 'draft') stopVoicePreview();
  }, [form.tts_provider, form.tts_model, form.tts_voice, form.languages, ttsPreviewText]);
  const numberLabel = (id: string | null | undefined) => {
    const number = telephony.data?.numbers.find(item => item.id === id);
    return number ? `${number.provider_label} · ${number.number || 'Unassigned number'}` : 'No number selected';
  };
  const numberOptions = telephony.data?.numbers || [];
  const inboundOptions = numberOptions.filter(number => ['inbound', 'both'].includes(number.direction || 'both'));
  const outboundOptions = numberOptions.filter(number => ['outbound', 'both'].includes(number.direction || 'both'));
  const connectionValid = form.connection_type === 'websocket'
    ? true
    : form.call_direction === 'inbound' ? !!form.inbound_number_id
      : form.call_direction === 'outbound' ? !!form.outbound_number_id
        : !!form.inbound_number_id && !!form.outbound_number_id;
  const directionLabel = (direction: string) => direction === 'inbound' ? 'Inbound only'
    : direction === 'outbound' ? 'Outbound only' : 'Inbound and outbound';
  function updateMcpServer(index: number, patch: Partial<MCPServerProfile>) {
    setForm(current => ({ ...current, post_call_mcp_servers: current.post_call_mcp_servers.map((server, i) =>
      i === index ? { ...server, ...patch } : server) }));
  }
  function updateStageProvider(stage: 'stt' | 'tts' | 'llm', providerId: string) {
    const provider = query.data?.stage_providers[stage].find(item => item.id === providerId);
    const model = provider?.default_model || provider?.models?.[0]
      || defaultModels[stage][providerId as keyof typeof defaultModels[typeof stage]] || '';
    if (stage === 'tts') setTtsPreviewPurpose('');
    setForm(current => stage === 'stt' ? { ...current, stt_provider: providerId, stt_model: model }
      : stage === 'tts' ? { ...current, tts_provider: providerId, tts_model: model,
        tts_voice: query.data?.tts_voices_by_model[providerId]?.[model]?.[0]?.id || '' }
        : { ...current, llm_provider: providerId, llm_model: model });
  }
  function updateStageModel(stage: 'stt' | 'tts' | 'llm', model: string) {
    if (stage === 'tts') setTtsPreviewPurpose('');
    setForm(current => stage === 'stt' ? { ...current, stt_model: model }
      : stage === 'tts' ? { ...current, tts_model: model,
        tts_voice: query.data?.tts_voices_by_model[current.tts_provider]?.[model]?.[0]?.id || '' }
        : { ...current, llm_model: model });
  }
  function updatePostCallProvider(provider: string) {
    const model = query.data?.stage_providers.llm.find(item => item.id === provider)?.default_model
      || query.data?.post_call_models_by_provider[provider]?.[0]
      || defaultModels.llm[provider as keyof typeof defaultModels.llm] || '';
    setForm(current => ({ ...current, post_call_provider: provider, post_call_model: model }));
  }
  function updateConnectionType(type: 'telephony' | 'websocket') {
    setForm(current => ({ ...current, connection_type: type,
      call_direction: 'both',
      inbound_number_id: type === 'telephony' ? inboundOptions[0]?.id || null : null,
      outbound_number_id: type === 'telephony' ? outboundOptions[0]?.id || null : null,
      websocket_connection_id: null,
    }));
  }
  function updateCallDirection(direction: 'inbound' | 'outbound' | 'both') {
    setForm(current => ({ ...current, call_direction: direction,
      inbound_number_id: direction === 'outbound' ? null
        : inboundOptions.some(number => number.id === current.inbound_number_id) ? current.inbound_number_id : inboundOptions[0]?.id || null,
      outbound_number_id: direction === 'inbound' ? null
        : outboundOptions.some(number => number.id === current.outbound_number_id) ? current.outbound_number_id : outboundOptions[0]?.id || null,
      allow_inbound_routing_override: false,
    }));
  }

  function openAgentVersion(version: AgentVersion) {
    if (!selectedAgent) return;
    setVersionMenuAnchor(null);
    setSelectedVersionNumber(version.version);
    openEditor({ ...selectedAgent, ...version.snapshot } as AgentProfile);
  }

  const currentVersion = versionsQuery.data?.current_version || selectedAgent?.active_version_number || 1;
  const previewVersion = versionsQuery.data?.versions.find(version => version.version === selectedVersionNumber);
  const profileAgent = selectedAgent && pageMode === 'detail' && previewVersion
    ? { ...selectedAgent, ...previewVersion.snapshot } as AgentProfile : selectedAgent;

  const detailHeaderActions = selectedAgent && canWrite && pageMode === 'detail'
    ? <div className="agent-detail-page-actions">
      <IconButton aria-label="Back to agents" title="Back to agents" onClick={() => navigate('/agents')}>
        <ArrowLeft size={18} />
      </IconButton>
      <Button className="agent-detail-version-select" size="small" variant="outlined"
        disabled={versionsQuery.isPending || !versionsQuery.data?.versions.length}
        aria-label={`Viewing version ${selectedVersionNumber || currentVersion}`}
        onClick={event => setVersionMenuAnchor(event.currentTarget)}>
        <span>v{selectedVersionNumber || currentVersion}</span><ChevronDown size={15} />
      </Button>
      <Menu className="agent-version-menu" anchorEl={versionMenuAnchor} open={Boolean(versionMenuAnchor)} onClose={() => setVersionMenuAnchor(null)}>
        {(versionsQuery.data?.versions || []).map(version => <MenuItem key={version.version}
          selected={selectedVersionNumber === version.version} onClick={() => {
            setVersionMenuAnchor(null);
            setSelectedVersionNumber(version.version);
          }}>
          <span>v{version.version}{version.is_current ? ' · Default' : ''}</span>
          <small>{new Date(version.updated_at).toLocaleString()}</small>
        </MenuItem>)}
      </Menu>
      <Button size="small" variant="outlined" startIcon={<Check size={15} />} aria-label="Set selected version as default"
        title="Set the selected version as the active agent configuration"
        disabled={!selectedVersionNumber || selectedVersionNumber === currentVersion
          || activateVersion.isPending} onClick={() => selectedVersionNumber && activateVersion.mutate(selectedVersionNumber)}>
        {activateVersion.isPending ? 'Setting…' : 'Set default'}
      </Button>
      <Button size="small" aria-label="Test agent" startIcon={<Mic size={15} />} onClick={() => profileAgent && setActiveStudio(profileAgent)}>Test agent</Button>
      <Button size="small" variant="contained" aria-label="Configure agent" startIcon={<Pencil size={15} />}
        onClick={() => navigate(`/agents/${encodeURIComponent(selectedAgent.id)}/edit`)}>Configure agent</Button>
      <IconButton color="error" aria-label={`Delete ${selectedAgent.name}`} title="Delete agent"
        onClick={() => setRemove(selectedAgent)}><Trash2 size={17} /></IconButton>
    </div> : null;
  const editorCanSave = Boolean(form.name.trim() && form.stt_provider && form.tts_provider && form.llm_provider
    && form.languages.length && form.live_prompt.trim() && connectionValid && !customTtsVoiceNeedsPreview
    && !(inboundRoutingPreview.data?.has_existing_application && !form.allow_inbound_routing_override));
  const editHeaderActions = selectedAgent && canWrite && pageMode === 'edit' ? <div className="agent-version-header-actions">
    <Button className="agent-version-select" size="small" variant="outlined"
      disabled={versionsQuery.isPending || !versionsQuery.data?.versions.length}
      aria-label={`Editing version ${selectedVersionNumber || currentVersion}`}
      onClick={event => setVersionMenuAnchor(event.currentTarget)}>
      <span>{versionsQuery.isPending ? 'Loading versions…' : `v${selectedVersionNumber || currentVersion}`}</span><ChevronDown size={15} />
    </Button>
    <Menu className="agent-version-menu" anchorEl={versionMenuAnchor} open={Boolean(versionMenuAnchor)} onClose={() => setVersionMenuAnchor(null)}>
      {(versionsQuery.data?.versions || []).map(version => <MenuItem key={version.version}
        selected={selectedVersionNumber === version.version} onClick={() => openAgentVersion(version)}>
        <span>v{version.version}{version.is_current ? ' · Current' : ''}</span>
        <small>{new Date(version.updated_at).toLocaleString()}</small>
      </MenuItem>)}
    </Menu>
    <Button size="small" variant="outlined" title="Save changes to the selected version in place"
      disabled={!editorCanSave || save.isPending || saveVersion.isPending || !selectedVersionNumber}
      onClick={() => save.mutate()}>{save.isPending ? 'Saving…' : 'Save'}</Button>
    <Button size="small" variant="contained" title="Create a new version from the current changes"
      disabled={!editorCanSave || save.isPending || saveVersion.isPending}
      onClick={() => saveVersion.mutate()}>{saveVersion.isPending ? 'Saving…' : 'Save As'}</Button>
  </div> : null;
  const agentHeaderActions = detailHeaderActions;
  useEffect(() => {
    setAgentHeaderSlot(typeof document === 'undefined' ? null : document.getElementById('agent-detail-header-actions'));
  }, [agentId, pageMode, selectedAgent?.id]);
  useEffect(() => {
    setAgentBreadcrumbSlot(typeof document === 'undefined' ? null : document.getElementById('agent-detail-header-breadcrumbs'));
  }, [agentId, pageMode, selectedAgent?.id]);

  const agentBreadcrumb = selectedAgent && pageMode === 'detail' ? <div className="agent-profile-header-breadcrumbs">
    <button type="button" onClick={() => navigate('/agents')}>Agents</button>
    <ChevronRight size={14} aria-hidden="true" />
    <strong>{selectedAgent.name}</strong>
  </div> : null;

  return <>
    {agentHeaderActions && agentHeaderSlot && createPortal(agentHeaderActions, agentHeaderSlot)}
    {agentBreadcrumb && agentBreadcrumbSlot && createPortal(agentBreadcrumb, agentBreadcrumbSlot)}
    {query.isPending ? isEditorPage
      ? <LoadingState label="Preparing agent editor…" variant="page" />
      : <ResourceGridSkeleton className="agent-grid" label="Loading agents" />
      : query.isError ? null
        : isEditorPage ? null
        : agentId ? profileAgent ? <main className="agent-profile-page">
          <section className="agent-profile-summary">
            <span className="agent-profile-avatar"><AudioLines size={23} /></span>
            <div className="agent-profile-summary-copy"><div className="agent-profile-title-row"><Typography component="h2" variant="h4">{profileAgent.name}</Typography>
              <Chip size="small" className="agent-profile-ready" icon={<Check size={13} />} label="Ready" /></div>
              <Typography className="agent-detail-description" variant="body2">{profileAgent.connection_type === 'telephony'
                ? `Handles ${directionLabel(profileAgent.call_direction).toLowerCase()} phone calls in ${languagesOf(profileAgent).join(' and ')}.`
                : `Web and mobile voice agent in ${languagesOf(profileAgent).join(' and ')}.`}</Typography></div>
          </section>
          <div className="agent-profile-top-grid">
            <section className="agent-profile-section agent-profile-conversation"><header><Typography variant="h6">Conversation setup</Typography>
              <Typography variant="body2">Speech and language models used by this agent.</Typography></header>
              {[{ key: 'STT', title: 'Speech to text', provider: profileAgent.stt_provider, model: profileAgent.stt_model, icon: <Mic size={18} /> },
                { key: 'LLM', title: 'Language model', provider: profileAgent.llm_provider, model: profileAgent.llm_model, icon: <AudioLines size={18} /> },
                { key: 'TTS', title: 'Text to speech', provider: profileAgent.tts_provider, model: profileAgent.tts_model, icon: <Volume2 size={18} /> }].map(stage =>
                  <div className="agent-profile-stage" key={stage.key}><span>{stage.icon}</span><div><small>{stage.key} · {stage.title}</small>
                    <strong>{providerName(stage.provider)} · {stageModelLabel(stage.provider, stage.model)}</strong></div></div>)}
            </section>
            <section className="agent-profile-section agent-profile-voice"><header><Typography variant="h6">Voice & language</Typography>
              <Typography variant="body2">The voice callers hear.</Typography></header>
              <div className="agent-profile-language-chips">{languagesOf(profileAgent).map(language => <Chip size="small" key={language} label={language} />)}</div>
              <div className="agent-profile-voice-name"><small>Selected voice</small><strong>{displayVoiceName(profileAgent)}</strong></div>
              <Button className="agent-profile-preview" size="small" variant="outlined" startIcon={<Play size={15} />}
                onClick={() => { setActiveStudio(profileAgent); }}>Preview voice</Button>
            </section>
          </div>
          <section className="agent-profile-section agent-profile-routing"><header><Typography variant="h6">Call routing</Typography>
            <Typography variant="body2">Numbers used to reach or call from this agent.</Typography></header>
            {profileAgent.connection_type === 'telephony' ? <div className="agent-profile-routing-grid">
              {profileAgent.call_direction !== 'outbound' && <div><small>Inbound number</small><strong>{numberLabel(profileAgent.inbound_number_id)}</strong></div>}
              {profileAgent.call_direction !== 'inbound' && <div><small>Outbound number</small><strong>{numberLabel(profileAgent.outbound_number_id)}</strong></div>}
              <div><small>Direction</small><strong>{directionLabel(profileAgent.call_direction)}</strong></div>
            </div> : <div className="agent-profile-routing-grid"><div><small>Connection</small><strong>Direct WebSocket</strong></div>
              <div><small>Reusable connection</small><strong>{providerProfiles.data?.profiles.find(profile => profile.id === profileAgent.websocket_connection_id)?.label || 'Default WebSocket'}</strong></div>
              <div><small>Clients</small><strong>Web and mobile apps</strong></div></div>}
          </section>
          <section className="agent-profile-section"><header><Typography variant="h6">Knowledge bases</Typography>
            <Typography variant="body2">Knowledge collections attached to this agent.</Typography></header>
            <div className="agent-profile-knowledge-grid">{['live','post'].map(kind => {
              const ids = kind === 'live' ? profileAgent.knowledge_base_ids || [] : profileAgent.post_call_knowledge_base_ids || [];
              return <div className="agent-profile-knowledge-card" key={kind}><small>{kind === 'live' ? 'Live knowledge' : 'Post-call knowledge'}</small>
                {ids.length ? <div className="agent-profile-knowledge-items">{ids.map(id => { const base = knowledgeBases.data?.find(item => item.id === id);
                  return <Chip size="small" key={id} icon={<BookOpen size={14} />} label={base?.name || 'Unavailable knowledge base'} />; })}</div>
                  : <Typography variant="body2">No knowledge bases attached.</Typography>}
                {kind === 'live' && <Typography variant="caption">Live retrieval is not connected yet.</Typography>}</div>;
            })}</div>
          </section>
          <section className="agent-profile-section"><header className="agent-profile-analysis-heading"><div><Typography variant="h6">Post-call analysis</Typography>
            <Typography variant="body2">Review and summarize completed calls.</Typography></div><Chip size="small" label={profileAgent.post_call_enabled ? 'Enabled' : 'Disabled'} /></header>
            <div className="agent-profile-analysis-grid"><div><small>Model</small><strong>{providerName(profileAgent.post_call_provider)} · {profileAgent.post_call_model || 'Provider default'}</strong></div>
              <div><small>Webhook</small><strong>{profileAgent.post_call_webhook_url || 'Not configured'}</strong></div>
              <div><small>Evaluation criteria</small><strong>{profileAgent.post_call_enabled ? profileAgent.criteria.join(' · ') || 'None configured' : 'Not active'}</strong></div></div>
            {profileAgent.post_call_enabled && <details className="agent-profile-prompt"><summary>Post-call instructions and output schema</summary>
              <Typography variant="body2">{profileAgent.post_call_prompt || 'No post-call prompt configured.'}</Typography>
              <pre className="json-view">{JSON.stringify(profileAgent.output_schema, null, 2)}</pre></details>}
          </section>
          <section className="agent-profile-section"><header><Typography variant="h6">Behavior & tools</Typography>
            <Typography variant="body2">Instructions and tools available to the agent.</Typography></header>
            <details className="agent-profile-prompt"><summary>Live instructions</summary><Typography variant="body2">{profileAgent.live_prompt}</Typography></details>
            <div className="agent-profile-analysis-grid"><div><small>Reusable MCP servers</small><strong>{profileAgent.post_call_mcp_server_ids?.length || 0} attached</strong></div>
              <div><small>Custom MCP servers</small><strong>{profileAgent.post_call_mcp_servers?.length || 0} configured</strong></div>
              <div><small>Core engine</small><strong>{profileAgent.core_engine}</strong></div></div>
          </section>
        </main> : null
        : agents.length ? <div className="resource-card-grid agent-grid">{agents.map(agent => <Paper key={agent.id} component="div"
          role="group" tabIndex={0} className="resource-card agent-card" elevation={0}
          onClick={() => navigate(`/agents/${encodeURIComponent(agent.id)}`)}
          onKeyDown={event => {
            if ((event.target as HTMLElement).closest('button')) return;
            if (event.key === 'Enter' || event.key === ' ') {
              event.preventDefault(); navigate(`/agents/${encodeURIComponent(agent.id)}`);
            }
          }}
          aria-label={`${agent.name} agent card. Press Enter to open configuration. Voice ${displayVoiceName(agent)}.`}>
          <div className="agent-card-head"><span className="setting-icon"><AudioLines size={19} /></span><div className="setting-main">
            <TruncatedCardTitle>{agent.name}</TruncatedCardTitle><small>Voice agent</small></div>
            {canWrite && <IconButton className="agent-card-test" size="small" aria-label={`Test ${agent.name}`}
              title="Test agent" onClick={event => { event.stopPropagation(); setActiveStudio(agent); }}><Play size={16} /></IconButton>}
            <Chip className={`agent-post-call-chip ${agent.post_call_enabled ? 'is-enabled' : ''}`} size="small"
              label={agent.post_call_enabled ? 'Post-call on' : 'Post-call off'} />
          </div>
          <div className="agent-connection-summary">
            {agent.connection_type === 'telephony' ? <Phone size={14} /> : <Wifi size={14} />}
            <span>{agent.connection_type === 'telephony'
              ? `${directionLabel(agent.call_direction)} · ${agent.call_direction === 'outbound'
                ? numberLabel(agent.outbound_number_id)
                : numberLabel(agent.inbound_number_id)}`
              : 'WebSocket · web and mobile'}</span>
          </div>
          <div className="agent-card-languages"><span>Languages · {languagesOf(agent).length}</span><div>{languagesOf(agent).map(language =>
            <Chip size="small" key={language} label={language} />)}</div></div>
          <div className="agent-knowledge-summary"><BookOpen size={14} />
            <span>Knowledge bases</span>
            <strong>Live {agent.knowledge_base_ids?.length || 0}</strong>
            <strong>Post-call {agent.post_call_knowledge_base_ids?.length || 0}</strong>
          </div>
        </Paper>)}</div> : <div className="resource-empty agent-empty"><AudioLines size={27} /><Typography fontWeight={700}>No agents yet</Typography>
          <Typography color="text.secondary">Use Create agent in the header to configure its live voice, languages, and post-call analysis.</Typography>
        </div>}
    <Dialog open={Boolean(activeStudio)} disableEscapeKeyDown={studioSessionMode === 'web'}
      onClose={(_, reason) => {
        if (studioSessionMode === 'web' && (reason === 'backdropClick' || reason === 'escapeKeyDown')) return;
        setActiveStudio(null);
      }} maxWidth="sm" fullWidth scroll="paper" className="agent-test-dialog">
      {activeStudio && <>
        <DialogTitle className="agent-test-dialog-title">
          <div>
            <Typography component="span" variant="overline">Live test</Typography>
            <Typography component="div" variant="h6">{activeStudio.name}</Typography>
          </div>
          {studioSessionMode !== 'web' && <IconButton aria-label="Close agent test" onClick={() => setActiveStudio(null)}><X size={18} /></IconButton>}
        </DialogTitle>
        <DialogContent dividers>
          <VoiceStudio key={activeStudio.id} agent={activeStudio} readOnly={!canWrite} onSessionActivityChange={setStudioSessionMode} />
        </DialogContent>
      </>}
    </Dialog>

    {isEditorPage && !query.isPending && !query.isError && !canWrite &&
      <Alert severity="warning" action={<Button onClick={() => navigate('/agents')}>Back to agents</Button>}>
        You don’t have permission to configure agents in this workspace.
      </Alert>}
    {canWrite && isEditorPage && pageMode === 'edit' && selectedAgent && editing === false &&
      <LoadingState label="Preparing agent editor…" variant="page" />}
    {canWrite && isEditorPage && !query.isPending && !query.isError &&
      (pageMode === 'create' || (selectedAgent && editing !== false)) && <Dialog open fullWidth maxWidth="xl"
        className="form-overlay-dialog agent-editor-dialog" onClose={() => navigate(pageMode === 'edit' && agentId ? `/agents/${encodeURIComponent(agentId)}` : '/agents')}>
      <DialogTitle className="form-overlay-title">
        <span>{pageMode === 'edit' ? 'Edit agent' : 'Create an agent'}</span>
        <div className="agent-editor-title-actions">
          {pageMode === 'edit' && editHeaderActions}
          <IconButton aria-label="Close agent form" onClick={() => navigate(pageMode === 'edit' && agentId ? `/agents/${encodeURIComponent(agentId)}` : '/agents')}>
            <X size={18} />
          </IconButton>
        </div>
      </DialogTitle>
      <DialogContent className="agent-editor-dialog-content">
      <Paper className="panel agent-editor-page" elevation={0}>
      <div className="agent-editor-page-heading">
        <div className="agent-wizard-stepper" aria-label="Agent setup steps">
          {['Basics', 'Voice', 'Behavior'].map((label, index) => <button key={label} type="button"
            className={`agent-wizard-step${editorStep === index ? ' is-active' : ''}${editorStep > index ? ' is-done' : ''}`}
            onClick={() => setEditorStep(index)} aria-current={editorStep === index ? 'step' : undefined}>
            <span>{editorStep > index ? '✓' : index + 1}</span><small>{label}</small>
          </button>)}
        </div>
        <Typography component="h2" variant="h4">{['The essentials', 'Choose a voice', 'Set the behavior'][editorStep]}</Typography>
      </div>
      <Stack className="agent-editor-page-content" spacing={2.2}>
        {editorStep === 0 && <>
          <div className="agent-editor-name-row">
            <div><Typography variant="subtitle1" fontWeight={700}>Agent name</Typography>
              <Typography variant="body2" color="text.secondary">Pick a name your team and callers will recognize.</Typography></div>
            <TextField fullWidth label="Name" value={form.name}
              onChange={e => setForm({ ...form, name: e.target.value })} autoFocus />
          </div>
          <Stack className="agent-editor-section agent-editor-connection-section" spacing={1.5}>
            <div className="agent-editor-panel-heading"><div><span>CONNECTION</span>
              <Typography variant="h6">Choose how people connect</Typography>
              <Typography variant="body2" color="text.secondary">Choose where this agent will be used. You can change it later.</Typography></div></div>
            <div className="agent-wizard-choice-grid">
              {[{ id: 'websocket', title: 'Web & mobile', description: 'Connect this agent to your website or mobile app.', icon: <Wifi size={21} /> },
                { id: 'telephony', title: 'Phone calls', description: 'Connect a phone number for inbound or outbound calls.', icon: <Phone size={21} /> }].map(option =>
                <button type="button" key={option.id} className={`agent-wizard-choice${form.connection_type === option.id ? ' is-selected' : ''}`}
                  onClick={() => updateConnectionType(option.id as 'telephony' | 'websocket')}>
                  <span className="agent-wizard-choice-icon">{option.icon}</span><strong>{option.title}</strong>
                  <small>{option.description}</small>{form.connection_type === option.id && <span className="agent-wizard-choice-check">✓</span>}
                </button>)}
            </div>
            <div className="agent-wizard-connection-config">
            {form.connection_type === 'websocket' ? <>
              <div className="agent-wizard-config-heading"><div><Typography variant="subtitle1" fontWeight={700}>Web & mobile connection</Typography>
                <Typography variant="body2" color="text.secondary">Website and app clients connect directly to this agent.</Typography></div>
                <Wifi size={18} /></div>
              <TextField select label="WebSocket connection" value={form.websocket_connection_id || ''}
                onChange={event => setForm({ ...form, websocket_connection_id: event.target.value || null })}>
                <MenuItem value="">Direct WebSocket (default)</MenuItem>
                {(providerProfiles.data?.profiles || []).filter(profile => profile.kind === 'web').map(profile =>
                  <MenuItem key={profile.id} value={profile.id}>{profile.label}</MenuItem>)}
              </TextField>
            </> : <>
              <div className="agent-wizard-config-heading"><div><Typography variant="subtitle1" fontWeight={700}>Phone settings</Typography>
                <Typography variant="body2" color="text.secondary">Choose which calls this agent should handle.</Typography></div>
                <Phone size={18} /></div>
              <div className="agent-wizard-phone-settings">
              <TextField select label="Call direction" value={form.call_direction}
                onChange={event => updateCallDirection(event.target.value as 'inbound' | 'outbound' | 'both')}>
                <MenuItem value="inbound">Inbound only</MenuItem>
                <MenuItem value="outbound">Outbound only</MenuItem>
                <MenuItem value="both">Inbound and outbound</MenuItem>
              </TextField>
              {form.call_direction !== 'outbound' && <TextField select label="Inbound number"
                value={form.inbound_number_id || ''} onChange={event => setForm({ ...form, inbound_number_id: event.target.value || null,
                  allow_inbound_routing_override: false })}
                helperText="Each phone number can route inbound calls to one agent only." disabled={telephony.isPending}>
                <MenuItem value="" disabled>Select an inbound phone number</MenuItem>
                {inboundOptions.map(number => <MenuItem key={number.id} value={number.id}>
                  {number.provider_label} · {number.number || 'Unassigned number'}
                </MenuItem>)}
              </TextField>}
              {form.call_direction !== 'outbound' && inboundRoutingPreview.data?.has_existing_application &&
                <Alert severity="warning" className="agent-inbound-routing-warning">
                  This number is already routed through another Vobiz application. Replacing it redirects inbound calls to ChiefVoice.
                  <FormControlLabel control={<Switch size="small" checked={form.allow_inbound_routing_override}
                    onChange={event => setForm(current => ({ ...current,
                      allow_inbound_routing_override: event.target.checked }))} />}
                    label="Replace the existing Vobiz routing" />
                </Alert>}
              {form.call_direction !== 'inbound' && <TextField select label="Outbound number"
                value={form.outbound_number_id || ''} onChange={event => setForm({ ...form, outbound_number_id: event.target.value || null })}
                helperText="Outbound phone numbers can be shared by multiple agents." disabled={telephony.isPending}>
                <MenuItem value="" disabled>Select an outbound phone number</MenuItem>
                {outboundOptions.map(number => <MenuItem key={number.id} value={number.id}>
                  {number.provider_label} · {number.number || 'Unassigned number'}
                </MenuItem>)}
              </TextField>}
              </div>
              {((!telephony.isPending && !inboundOptions.length && form.call_direction !== 'outbound') ||
                (!telephony.isPending && !outboundOptions.length && form.call_direction !== 'inbound') || form.call_direction === 'both') &&
                <div className="agent-editor-notices">
                  {!telephony.isPending && !inboundOptions.length && form.call_direction !== 'outbound' &&
                    <Alert severity="info">Add an inbound-capable phone number in Phone numbers first.</Alert>}
                  {!telephony.isPending && !outboundOptions.length && form.call_direction !== 'inbound' &&
                    <Alert severity="info">Add an outbound-capable phone number in Phone numbers first.</Alert>}
                  {form.call_direction === 'both' && <Typography variant="caption" color="text.secondary">
                    Choose the same number for both directions or assign separate inbound and outbound numbers.
                  </Typography>}
                </div>}
            </>}
            </div>
          </Stack>
        </>}
        {editorStep === 1 && <>
          <Stack className="agent-editor-section agent-editor-live-section" spacing={1.5}>
            <div className="agent-editor-field-panel agent-language-picker">
              <Autocomplete multiple freeSolo options={agentLanguageOptions} value={form.languages}
                onChange={(_, languages) => updateSelectedAgentLanguages(languages)}
                renderInput={params => <TextField {...params} label="Languages your agent speaks"
                  helperText="Only languages supported by the selected speech models are available." />} />
              {unsupportedSelectedLanguages.length > 0 && <Alert severity="warning">{unsupportedSelectedLanguages.join(', ')} is not supported by both selected speech models.</Alert>}
              {speechModelCapabilitiesMissing && <Alert severity="error">Language support is not registered for the selected speech model.</Alert>}
            </div>
            <div className="agent-editor-field-panel agent-editor-voice-panel">
              <div className="agent-wizard-voice-heading"><div><Typography variant="subtitle1" fontWeight={700}>Voice</Typography>
                <Typography variant="body2" color="text.secondary">Select a voice for {activePreviewLanguageLabel}.</Typography></div>
                {ttsPurposeOptions.length > 1 && <TextField select size="small" label="Style" value={activeTtsPurpose}
                  onChange={event => updateSelectedTtsPurpose(event.target.value)}>
                  {ttsPurposeOptions.map(purpose => <MenuItem key={purpose} value={purpose}>{purpose === ANY_TTS_PURPOSE ? 'All styles' : purpose}</MenuItem>)}
                </TextField>}
              </div>
              {ttsVoicesForPurpose.length ? <div className="agent-wizard-voice-grid">
                {(showAllTtsVoices ? ttsVoicesForPurpose : ttsVoicesForPurpose.slice(0, 6)).map(voice => <button type="button" key={voice.id}
                  className={`agent-wizard-voice-card${form.tts_voice === voice.id ? ' is-selected' : ''}`}
                  onClick={() => { setTtsPreviewPurpose(purposeOfVoice(voice)); setForm(current => ({ ...current, tts_voice: voice.id })); }}>
                  <span className="agent-wizard-voice-mark"><AudioLines size={18} /></span>
                  <span className="agent-wizard-voice-copy"><strong>{voice.name || voice.label}</strong>
                    <small>{voice.gender ? `${voice.gender} · ` : ''}{purposeOfVoice(voice)}</small></span>
                  {voice.recommended_languages?.includes(activePreviewLanguage) && <Chip size="small" label="Recommended" />}
                  <span className="agent-wizard-voice-preview" role="button" tabIndex={0} aria-label={`Preview ${voice.name || voice.label}`}
                    onClick={event => { event.stopPropagation(); setForm(current => ({ ...current, tts_voice: voice.id }));
                      setTtsPreviewPurpose(purposeOfVoice(voice)); setTtsPreviewOpen(true); setTtsPreviewAutoPlay(true); }}
                    onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') { event.stopPropagation(); setForm(current => ({ ...current, tts_voice: voice.id })); setTtsPreviewPurpose(purposeOfVoice(voice)); setTtsPreviewOpen(true); setTtsPreviewAutoPlay(true); } }}>
                    <Volume2 size={16} />
                  </span>
                </button>)}
              </div> : <Alert severity="info">No voices are registered for this model and language.</Alert>}
              {ttsVoicesForPurpose.length > 6 && <Button size="small" onClick={() => setShowAllTtsVoices(value => !value)}>
                {showAllTtsVoices ? 'Show fewer voices' : `Show all ${ttsVoicesForPurpose.length} voices`}</Button>}
              {customTtsVoiceNeedsPreview && <Typography variant="caption" color="warning.main">Preview this custom voice ID successfully before saving.</Typography>}
            </div>
            <details className="agent-editor-advanced"><summary>Advanced model settings</summary>
            <div className="agent-stage-grid">{(['stt', 'tts', 'llm'] as const).map(stage => {
              if (stage === 'tts') return null;
              const providerField = `${stage}_provider` as 'stt_provider' | 'tts_provider' | 'llm_provider';
              const modelField = `${stage}_model` as 'stt_model' | 'tts_model' | 'llm_model';
              const provider = query.data?.stage_providers[stage].find(item => item.id === form[providerField]);
              const label = stage === 'stt' ? 'Speech recognition' : 'Language model';
              const summary = stage === 'stt' ? 'Understands spoken input' : 'Creates the agent response';
              return <div key={stage} className="agent-stage-config-card">
                <div className="agent-stage-card-heading"><span>{stage.toUpperCase()}</span><div>
                  <Typography variant="subtitle1" fontWeight={700}>{label}</Typography>
                  <Typography variant="caption" color="text.secondary">{summary}</Typography>
                </div></div>
                <TextField fullWidth select label={stage === 'stt' ? 'STT provider' : 'LLM provider'}
                  value={form[providerField]} onChange={event => updateStageProvider(stage, event.target.value)}>
                  {(query.data?.stage_providers[stage] || []).map(item => <MenuItem key={item.id} value={item.id}
                    disabled={query.data?.core_engine.id === 'chiefvoice-managed' && item.runtime_adapter_available === false}>
                    {item.label}{query.data?.core_engine.id === 'chiefvoice-managed' && item.runtime_adapter_available === false
                      ? ' · runtime adapter needed' : ''}
                  </MenuItem>)}
                </TextField>
                <Autocomplete fullWidth options={provider?.models || []} value={form[modelField]}
                  getOptionLabel={model => stageModelLabel(provider?.id || '', model)}
                  onChange={(_, value) => updateStageModel(stage, value || '')}
                  renderInput={params => <TextField {...params} label="Model"
                    helperText={stage === 'stt' && provider?.id === 'sherpa'
                      ? 'Choose Tamil or English. Automatic switching is off.'
                      : 'Managed in the platform model catalog.'} />} />
              </div>;
            })}</div>
            <div className="agent-editor-field-panel agent-editor-voice-panel">
              <div className="agent-editor-panel-heading"><div><span>VOICE</span>
                <Typography variant="subtitle1" fontWeight={700}>Choose a voice</Typography>
                <Typography variant="body2" color="text.secondary">Select a provider and model to load its available voices.</Typography></div></div>
              <div className="agent-tts-provider-grid">
                <TextField fullWidth select label="TTS provider" value={form.tts_provider}
                  onChange={event => updateStageProvider('tts', event.target.value)}>
                  {(query.data?.stage_providers.tts || []).map(provider =>
                    <MenuItem key={provider.id} value={provider.id}
                      disabled={query.data?.core_engine.id === 'chiefvoice-managed' && provider.runtime_adapter_available === false}>
                      {provider.label}{query.data?.core_engine.id === 'chiefvoice-managed' && provider.runtime_adapter_available === false
                        ? ' · runtime adapter needed' : ''}
                    </MenuItem>)}
                </TextField>
                <Autocomplete fullWidth options={query.data?.stage_providers.tts.find(item => item.id === form.tts_provider)?.models || []}
                  value={form.tts_model} getOptionLabel={model => stageModelLabel(form.tts_provider, model)}
                  onChange={(_, value) => updateStageModel('tts', value || '')}
                  renderInput={params => <TextField {...params} label="TTS model"
                    helperText="Voice choices are loaded from the selected model." />} />
              </div>
              <div className="agent-tts-config-grid">
              <TextField select label="Purpose" value={activeTtsPurpose}
                onChange={event => updateSelectedTtsPurpose(event.target.value)} disabled={!ttsPurposeOptions.length}
                helperText="Filter voices by their speaking style.">
                {ttsPurposeOptions.map(purpose => <MenuItem key={purpose} value={purpose}>
                  {purpose === ANY_TTS_PURPOSE ? 'Any purpose' : purpose}
                </MenuItem>)}
              </TextField>
              <Autocomplete<AgentTTSVoice, false, false, boolean>
                freeSolo={form.tts_provider === 'sarvam' && form.tts_model === 'bulbul:v4-flash'}
                forcePopupIcon={ttsVoicesForPurpose.length > 0}
                options={ttsVoicesForPurpose} value={activeTtsVoice || null}
                groupBy={voice => voice.recommended_languages?.includes(activePreviewLanguage)
                  ? `Recommended for ${activePreviewLanguageLabel}` : `Other voices for ${activePreviewLanguageLabel}`}
                getOptionLabel={voice => typeof voice === 'string' ? voice : voice.name || voice.label}
                isOptionEqualToValue={(option, value) => typeof value !== 'string' && option.id === value.id}
                renderOption={(props, voice) => <li {...props}>
                  <span className="agent-tts-voice-option-details">
                    <span>{voice.name || voice.label}</span>
                    {activeTtsPurpose === ANY_TTS_PURPOSE && <small>{purposeOfVoice(voice)}</small>}
                  </span>
                  {voice.recommended_languages?.includes(activePreviewLanguage) &&
                    <Chip size="small" label="Recommended" className="agent-tts-recommended-chip" />}
                </li>}
                onChange={(_, voice) => {
                  if (typeof voice !== 'string' && voice) setTtsPreviewPurpose(purposeOfVoice(voice));
                  setForm(current => ({ ...current, tts_voice: typeof voice === 'string' ? voice : voice?.id || '' }));
                }}
                onInputChange={(_, value, reason) => {
                  if (reason === 'input' && form.tts_provider === 'sarvam' && form.tts_model === 'bulbul:v4-flash') {
                    setForm(current => ({ ...current, tts_voice: value }));
                  }
                }}
                disabled={!ttsVoicesForPurpose.length && !activeTtsVoice}
                renderInput={params => <TextField {...params} label="Voice" helperText={activeTtsPurpose === ANY_TTS_PURPOSE
                  ? `${recommendedTtsVoicesForPurpose.length} recommended for ${activePreviewLanguageLabel}; all purposes are shown.`
                  : recommendedTtsVoicesForPurpose.length
                  ? `${recommendedTtsVoicesForPurpose.length} recommended for ${activePreviewLanguageLabel} · ${activeTtsPurpose}.`
                  : ttsVoicesForPurpose.length
                    ? `${ttsVoicesForPurpose.length} voices for ${activeTtsPurpose}.`
                    : 'No voices are registered for this model.'} />} />
              <Button className="agent-tts-preview-button" variant="outlined" startIcon={<Volume2 size={16} />}
                disabled={previewingAgentId !== null && previewingAgentId !== 'draft'
                  || !form.tts_model || !activeTtsVoice || !activePreviewLanguage}
                onClick={() => {
                  if (Object.values(TTS_PREVIEW_SAMPLES).includes(ttsPreviewText) || !ttsPreviewText.trim()) {
                    setTtsPreviewText(TTS_PREVIEW_SAMPLES[activePreviewLanguage] || ENGLISH_TTS_SAMPLE);
                  }
                  setTtsPreviewOpen(true);
                  setTtsPreviewAutoPlay(true);
                }}>
                Preview voice
              </Button>
              </div>
            {customTtsVoiceNeedsPreview && <Typography variant="caption" color="warning.main">
              Preview this custom voice ID successfully before saving; the provider must confirm that it exists.
            </Typography>}
            </div>
            </details>
          </Stack>
        </>}
        {editorStep === 2 && <>
          <div className="agent-wizard-live-behavior">
            <div className="agent-editor-field-panel agent-live-prompt-panel">
              <div className="agent-editor-panel-heading"><div><span>LIVE AGENT</span>
                <Typography variant="subtitle1" fontWeight={700}>Instructions for your agent</Typography>
                <Typography variant="body2" color="text.secondary">Set its role, tone, and how it should respond during a call.</Typography></div></div>
              <TextField className="agent-live-prompt-field" label="Live agent instructions" multiline minRows={4} value={form.live_prompt}
                onChange={e => setForm({ ...form, live_prompt: e.target.value })} />
              <Typography variant="caption" color="text.secondary">Use placeholders such as {'{{first_name}}'} or {'{{account_note}}'}. Values are requested before test and outbound calls.</Typography>
            </div>
          </div>
          <Stack className="agent-editor-section agent-editor-post-call-section" spacing={1.5}>
            <div className="agent-editor-panel-heading"><div><span>AFTER THE CALL</span>
              <Typography variant="h6">After-call summary & tools</Typography>
              <Typography variant="body2" color="text.secondary">Summarize completed calls, score outcomes, and send structured results to your systems.</Typography></div></div>
            <div className="agent-editor-enable-panel agent-aftercall-enable">
              <div><Typography variant="subtitle1" fontWeight={700}>Run after each call</Typography>
                <Typography variant="body2" color="text.secondary">{form.post_call_enabled
                  ? 'After-call settings are active for new completed calls.'
                  : 'Enable this to configure summaries, tools, structured output, and webhook delivery.'}</Typography></div>
              <FormControlLabel control={<Switch checked={form.post_call_enabled}
                onChange={e => setForm({ ...form, post_call_enabled: e.target.checked })} />}
                label={form.post_call_enabled ? 'Enabled' : 'Disabled'} />
            </div>
            {form.post_call_enabled && <>
            <div className="agent-aftercall-model-row">
              <div><Typography variant="subtitle2" fontWeight={700}>Summary model</Typography>
                <Typography variant="caption" color="text.secondary">Choose which model prepares the after-call result.</Typography></div>
              <TextField size="small" select label="Provider" value={form.post_call_provider}
                onChange={event => updatePostCallProvider(event.target.value)}>
                {(query.data?.stage_providers.llm || []).map(provider => <MenuItem key={provider.id} value={provider.id}>{provider.label}</MenuItem>)}
              </TextField>
              <Autocomplete fullWidth options={query.data?.post_call_models_by_provider[form.post_call_provider] || []}
                value={form.post_call_model || ''} onChange={(_, value) => setForm(current => ({ ...current, post_call_model: value || '' }))}
                renderInput={params => <TextField {...params} size="small" label="Model" helperText="Managed in the platform model catalog." />} />
            </div>
            <div className="agent-aftercall-grid">
              <section className="agent-editor-field-panel agent-aftercall-prompt">
                <div className="agent-editor-panel-heading"><div><span>INSTRUCTIONS</span>
                  <Typography variant="subtitle1" fontWeight={700}>After-call system prompt</Typography>
                  <Typography variant="body2" color="text.secondary">Tell the after-call agent what to extract and how to summarize it.</Typography></div></div>
                <TextField label="Instructions for the after-call agent" multiline minRows={5} value={form.post_call_prompt}
                  onChange={e => setForm({ ...form, post_call_prompt: e.target.value })} />
                <Typography variant="caption" color="text.secondary">After-call-only placeholders stay private from the live agent. Use the same {'{{variable_name}}'} format.</Typography>
              </section>
              <section className="agent-editor-field-panel">
                <div className="agent-editor-panel-heading"><div><span>KNOWLEDGE</span>
                  <Typography variant="subtitle1" fontWeight={700}>After-call knowledge bases</Typography>
                  <Typography variant="body2" color="text.secondary">Add reference material for summaries and evaluation.</Typography></div></div>
                <Autocomplete multiple options={knowledgeBases.data || []} loading={knowledgeBases.isPending}
                  loadingText={<LoadingState label="Loading knowledge bases…" variant="compact" />}
                  getOptionLabel={(base: KnowledgeBase) => base.name} isOptionEqualToValue={(a, b) => a.id === b.id}
                  value={(knowledgeBases.data || []).filter(base => form.post_call_knowledge_base_ids.includes(base.id))}
                  onChange={(_, bases) => setForm(current => ({ ...current, post_call_knowledge_base_ids: bases.map(base => base.id) }))}
                  renderInput={params => <TextField {...params} label="Knowledge bases" helperText={knowledgeBases.data?.length
                    ? 'Selected text sources are included during evaluation.' : 'Create a knowledge base first from the sidebar.'} />} />
              </section>
              <section className="agent-editor-field-panel agent-aftercall-mcp">
                <div className="agent-editor-panel-heading"><div><span>TOOLS</span>
                  <Typography variant="subtitle1" fontWeight={700}>MCP tools</Typography>
                  <Typography variant="body2" color="text.secondary">Connect workspace tools the after-call agent can use.</Typography></div></div>
                <Autocomplete multiple options={mcpServers.data || []} loading={mcpServers.isPending}
                  loadingText={<LoadingState label="Loading MCP servers…" variant="compact" />}
                  getOptionLabel={(server: MCPServer) => server.name} isOptionEqualToValue={(a, b) => a.id === b.id}
                  value={(mcpServers.data || []).filter(server => form.post_call_mcp_server_ids.includes(server.id))}
                  onChange={(_, selected) => setForm(current => ({ ...current, post_call_mcp_server_ids: selected.map(server => server.id) }))}
                  renderInput={params => <TextField {...params} label="Workspace MCP servers" helperText={mcpServers.data?.length
                    ? 'Select reusable servers for post-call tools.' : 'Create reusable servers from the MCP servers page.'} />} />
                <div className="agent-mcp-editor">
                  <div className="agent-mcp-heading"><div><Typography variant="subtitle2" fontWeight={650}>Custom MCP servers</Typography>
                    <Typography variant="caption" color="text.secondary">Use a server URL and store any bearer token in a backend environment variable.</Typography></div>
                    <Button size="small" startIcon={<Plus size={15} />} onClick={() => setForm(current => ({
                      ...current, post_call_mcp_servers: [...current.post_call_mcp_servers,
                        { name: '', transport: 'http', url: '', token_env: '' }],
                    }))}>Add custom server</Button></div>
                  {form.post_call_mcp_servers.map((server, index) => <div className="agent-mcp-server" key={index}>
                    <div className="agent-mcp-server-heading"><Typography fontWeight={600}>Server {index + 1}</Typography>
                      <Button size="small" color="error" onClick={() => setForm(current => ({
                        ...current, post_call_mcp_servers: current.post_call_mcp_servers.filter((_, i) => i !== index),
                      }))}>Remove</Button></div>
                    <div className="agent-mcp-fields">
                      <TextField label="Server name" placeholder="crm" value={server.name}
                        onChange={e => updateMcpServer(index, { name: e.target.value })} />
                      <TextField select label="Transport" value={server.transport}
                        onChange={e => updateMcpServer(index, { transport: e.target.value as 'http' | 'sse' })}>
                        <MenuItem value="http">Streamable HTTP</MenuItem><MenuItem value="sse">SSE</MenuItem>
                      </TextField>
                      <TextField className="agent-mcp-url" label="MCP server URL" placeholder="https://mcp.example.com/mcp" value={server.url}
                        onChange={e => updateMcpServer(index, { url: e.target.value })} />
                      <TextField className="agent-mcp-token" label="Bearer token environment variable" placeholder="CRM_MCP_TOKEN"
                        value={server.token_env || ''} onChange={e => updateMcpServer(index, { token_env: e.target.value })} />
                    </div>
                  </div>)}
                </div>
              </section>
              <section className="agent-editor-field-panel agent-aftercall-structured">
                <div className="agent-editor-panel-heading"><div><span>STRUCTURED OUTPUT</span>
                  <Typography variant="subtitle1" fontWeight={700}>Evaluation and response format</Typography>
                  <Typography variant="body2" color="text.secondary">Choose what the after-call result should contain.</Typography></div></div>
                <TextField label="Evaluation criteria · one per line" multiline minRows={3}
                  value={criteriaText} onChange={e => setCriteriaText(e.target.value)} />
                <TextField className="agent-json-schema-field" label="Response JSON schema" multiline minRows={5}
                  value={schemaText} onChange={e => setSchemaText(e.target.value)} />
              </section>
              <section className="agent-editor-field-panel agent-aftercall-webhook">
                <div className="agent-editor-panel-heading"><div><span>DELIVERY</span>
                  <Typography variant="subtitle1" fontWeight={700}>Webhook delivery</Typography>
                  <Typography variant="body2" color="text.secondary">Send the finished after-call result to your system.</Typography></div></div>
                <TextField label="Webhook URL" placeholder="https://your-server.example/webhooks/chiefvoice"
                  value={form.post_call_webhook_url} onChange={e => setForm({ ...form, post_call_webhook_url: e.target.value })}
                  helperText="Called after a successful evaluation. HTTPS is required outside local development." />
                <TextField label="Webhook credential environment variable" placeholder="CHIEFVOICE_WEBHOOK_TOKEN"
                  value={form.post_call_webhook_token_env} onChange={e => setForm({ ...form, post_call_webhook_token_env: e.target.value })}
                  helperText="Enter the environment variable name. Keep the secret value in the backend environment." />
              </section>
            </div>
            {schemaError && <Alert severity="error">{schemaError}</Alert>}
            </>}
          </Stack>
        </>}
      </Stack>
      <div className="agent-editor-page-actions">
        <div className="agent-editor-actions-start">
          <Button onClick={() => navigate(pageMode === 'edit' && agentId ? `/agents/${encodeURIComponent(agentId)}` : '/agents')}>Cancel</Button>
        </div>
        <div className="agent-editor-actions-end">
          {editorStep > 0 && <Button onClick={() => setEditorStep(step => step - 1)}>Back</Button>}
          {editorStep < 2 ? <Button variant="contained" disabled={editorStep === 0 && (!form.name.trim() || !connectionValid)}
            onClick={() => setEditorStep(step => step + 1)}>Continue</Button>
            : pageMode === 'create' && <Button variant="contained" disabled={!editorCanSave || save.isPending}
              onClick={() => save.mutate()}>{save.isPending
                ? <LoadingState label="Creating…" variant="compact" className="app-loading-button" /> : 'Create agent'}</Button>}
        </div>
      </div>
    </Paper>
      </DialogContent>
    </Dialog>}
    <Dialog open={ttsPreviewOpen} onClose={() => {
      setTtsPreviewOpen(false);
      setTtsPreviewAutoPlay(false);
      if (previewingAgentId === 'draft') stopVoicePreview();
    }} fullWidth maxWidth="sm">
      <DialogTitle>Preview TTS voice</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 0.5 }}>
          <Typography variant="body2" color="text.secondary">
            {typeof activeTtsVoice === 'string' ? activeTtsVoice : activeTtsVoice?.name || activeTtsVoice?.label || form.tts_voice}
            {' · '}{activeTtsPurpose} · {stageModelLabel(form.tts_provider, form.tts_model)}
          </Typography>
          <TextField select label="Language" value={activePreviewLanguage}
            onChange={event => updateSelectedTtsLanguage(event.target.value)} disabled={!ttsPreviewLanguages.length}
            helperText="Also adds this language to the agent’s supported languages.">
            {ttsPreviewLanguages.map(language => <MenuItem key={language.code} value={language.code}>{language.label}</MenuItem>)}
          </TextField>
          <TextField label="Sample text" multiline minRows={3} maxRows={8} value={ttsPreviewText}
            onChange={event => setTtsPreviewText(event.target.value)} inputProps={{ maxLength: 2500 }}
            helperText={`${ttsPreviewText.length}/2,500 characters · Edit this text to try your own phrase.`} />
          <Typography variant="caption" color="text.secondary">
            Preview uses the current draft settings. Provider credentials stay on the server.
          </Typography>
        </Stack>
      </DialogContent>
      <DialogActions sx={{ px: 3, pb: 2.5 }}>
        <Button onClick={() => {
          setTtsPreviewOpen(false);
          setTtsPreviewAutoPlay(false);
          if (previewingAgentId === 'draft') stopVoicePreview();
        }}>Close</Button>
        <Button variant="contained" startIcon={previewingAgentId === 'draft'
          ? <Square size={15} /> : <Volume2 size={16} />}
          disabled={previewingAgentId !== null && previewingAgentId !== 'draft'
            || !form.tts_model || !activeTtsVoice || !activePreviewLanguage || !ttsPreviewText.trim()}
          onClick={() => void previewVoice('draft', {
            provider_id: form.tts_provider,
            model_id: form.tts_model,
            voice_id: typeof activeTtsVoice === 'string' ? activeTtsVoice : activeTtsVoice?.id || form.tts_voice,
            gender: typeof activeTtsVoice === 'string' ? undefined : activeTtsVoice?.gender,
            languages: form.languages,
            language_code: activePreviewLanguage,
            text: ttsPreviewText,
          })}>
          {previewingAgentId === 'draft' ? 'Stop preview' : 'Play preview'}
        </Button>
      </DialogActions>
    </Dialog>
    <Dialog open={!!remove} onClose={() => setRemove(null)}>
      <DialogTitle>Delete agent?</DialogTitle><DialogContent><Typography>Delete {remove?.name} and its saved live and post-call configuration?</Typography></DialogContent>
      <DialogActions><Button onClick={() => setRemove(null)}>Cancel</Button>
        <Button color="error" disabled={removeAgent.isPending} onClick={() => remove && removeAgent.mutate(remove)}>Delete agent</Button></DialogActions>
    </Dialog>
  </>;
}
