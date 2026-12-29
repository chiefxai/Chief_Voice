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

export function PromptVariableFields({ names, values, onChange, disabled = false, title = 'Variables' }: {
  names: string[]; values: Record<string, string>; onChange: (name: string, value: string) => void;
  disabled?: boolean; title?: string;
}) {
  if (!names.length) return null;
  return <Accordion defaultExpanded className="prompt-variable-fields" disableGutters elevation={0}>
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
