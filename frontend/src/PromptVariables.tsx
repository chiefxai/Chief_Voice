import { useState } from 'react';
import { Accordion, AccordionDetails, AccordionSummary, IconButton, Stack, TextField, Tooltip, Typography } from '@mui/material';
import { Check, ChevronDown, Save } from 'lucide-react';

const VARIABLE_PATTERN = /\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}/g;

export function promptVariableNames(...prompts: (string | null | undefined)[]) {
  const names = new Set<string>();
  for (const prompt of prompts) {
    for (const match of prompt?.matchAll(VARIABLE_PATTERN) || []) names.add(match[1]);
  }
  return [...names];
}

const STORAGE_PREFIX = 'chiefvoice.prompt-variables.v1.';

function storageKey(agentId: string) {
  return `${STORAGE_PREFIX}${encodeURIComponent(agentId)}`;
}

function readValues(agentId: string): Record<string, string> {
  try {
    const raw = localStorage.getItem(storageKey(agentId));
    const parsed: unknown = raw ? JSON.parse(raw) : {};
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return {};
    return Object.fromEntries(Object.entries(parsed).filter((entry): entry is [string, string] => typeof entry[1] === 'string'));
  } catch {
    return {};
  }
}

export function usePromptVariableValues(agentId: string) {
  const [savedByAgent, setSavedByAgent] = useState<Record<string, Record<string, string>>>({});
  const [draftsByAgent, setDraftsByAgent] = useState<Record<string, Record<string, string>>>({});
  const savedValues = savedByAgent[agentId] ?? readValues(agentId);
  const values = draftsByAgent[agentId] ?? savedValues;
  const setValue = (name: string, value: string) => {
    const next = { ...values, [name]: value };
    setDraftsByAgent(current => ({ ...current, [agentId]: next }));
  };
  const hasUnsavedChanges = Object.keys({ ...savedValues, ...values })
    .some(name => (savedValues[name] || '') !== (values[name] || ''));
  const saveValues = () => {
    try {
      localStorage.setItem(storageKey(agentId), JSON.stringify(values));
      setSavedByAgent(current => ({ ...current, [agentId]: values }));
      return true;
    } catch {
      // Keep the live form usable when browser storage is unavailable or full.
      return false;
    }
  };
  return { values, setValue, saveValues, hasUnsavedChanges, hasSavedValues: Object.values(savedValues).some(value => Boolean(value.trim())) };
}

export function PromptVariableFields({ names, values, onChange, onSave, hasUnsavedChanges, hasSavedValues,
  disabled = false, title = 'Variables', storageKey: key }: {
  names: string[]; values: Record<string, string>; onChange: (name: string, value: string) => void;
  onSave: () => boolean; hasUnsavedChanges: boolean; hasSavedValues: boolean;
  disabled?: boolean; title?: string; storageKey: string;
}) {
  if (!names.length) return null;
  const hasSavedValue = names.some(name => Boolean(values[name]?.trim()));
  return <Accordion key={key} defaultExpanded={!hasSavedValue} className="prompt-variable-fields" disableGutters elevation={0}>
    <AccordionSummary expandIcon={<ChevronDown size={17} />} aria-controls="prompt-variable-values" id="prompt-variable-heading">
      <Typography variant="subtitle2" fontWeight={700}>{title}</Typography>
      <Typography className="prompt-variable-count" variant="caption">{names.length} {names.length === 1 ? 'value' : 'values'}</Typography>
      {hasUnsavedChanges ? <Tooltip title="Save these values for future tests" arrow>
        <IconButton className="prompt-variable-save" size="small" aria-label="Save prompt variable values" disabled={disabled}
          onClick={event => { event.stopPropagation(); onSave(); }}>
          <Save size={15} />
        </IconButton>
      </Tooltip> : hasSavedValues ? <Tooltip title="Saved for future tests" arrow>
        <span className="prompt-variable-saved" aria-label="Prompt variable values saved"><Check size={14} /></span>
      </Tooltip> : null}
    </AccordionSummary>
    <AccordionDetails>
      <Typography variant="caption" color="text.secondary">Values are kept with this call and inserted only into prompts that reference them.</Typography>
    <Stack spacing={1.25}>{names.map(name => <TextField key={name} size="small" label={name.replaceAll('_', ' ')}
      placeholder={`Enter ${name.replaceAll('_', ' ')}`} value={values[name] || ''} disabled={disabled}
      onChange={event => onChange(name, event.target.value)} />)}</Stack>
    </AccordionDetails>
  </Accordion>;
}
