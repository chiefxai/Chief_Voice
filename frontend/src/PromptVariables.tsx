import { useState } from 'react';
import { Accordion, AccordionDetails, AccordionSummary, Stack, TextField, Typography } from '@mui/material';
import { ChevronDown } from 'lucide-react';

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
  const [valuesByAgent, setValuesByAgent] = useState<Record<string, Record<string, string>>>({});
  const values = valuesByAgent[agentId] ?? readValues(agentId);
  const setValue = (name: string, value: string) => {
    const next = { ...values, [name]: value };
    setValuesByAgent(current => ({ ...current, [agentId]: next }));
    try {
      localStorage.setItem(storageKey(agentId), JSON.stringify(next));
    } catch {
      // Keep the live form usable when browser storage is unavailable or full.
    }
  };
  return { values, setValue };
}

export function PromptVariableFields({ names, values, onChange, disabled = false, title = 'Variables', storageKey: key }: {
  names: string[]; values: Record<string, string>; onChange: (name: string, value: string) => void;
  disabled?: boolean; title?: string; storageKey: string;
}) {
  if (!names.length) return null;
  const hasSavedValue = names.some(name => Boolean(values[name]?.trim()));
  return <Accordion key={key} defaultExpanded={!hasSavedValue} className="prompt-variable-fields" disableGutters elevation={0}>
    <AccordionSummary expandIcon={<ChevronDown size={17} />} aria-controls="prompt-variable-values" id="prompt-variable-heading">
      <Typography variant="subtitle2" fontWeight={700}>{title}</Typography>
      <Typography className="prompt-variable-count" variant="caption">{names.length} {names.length === 1 ? 'value' : 'values'}</Typography>
    </AccordionSummary>
    <AccordionDetails>
      <Typography variant="caption" color="text.secondary">Values are kept with this call and inserted only into prompts that reference them.</Typography>
    <Stack spacing={1.25}>{names.map(name => <TextField key={name} size="small" label={name.replaceAll('_', ' ')}
      placeholder={`Enter ${name.replaceAll('_', ' ')}`} value={values[name] || ''} disabled={disabled}
      onChange={event => onChange(name, event.target.value)} />)}</Stack>
    </AccordionDetails>
  </Accordion>;
}
