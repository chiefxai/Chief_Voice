import { useEffect, useState } from 'react';
import { Button, Popover, TextField, useMediaQuery } from '@mui/material';
import { CalendarDays, Check } from 'lucide-react';

export type DateRange = { from: string; to: string };
type Preset = { label: string; getRange: (today: Date) => DateRange };

function isoDate(date: Date) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
}
function parseDate(value: string) {
  return new Date(`${value}T00:00:00`);
}
function daysBack(today: Date, count: number) {
  const from = new Date(today);
  from.setDate(from.getDate() - count);
  return from;
}
export function defaultDateRange(): DateRange {
  const today = new Date();
  return { from: isoDate(daysBack(today, 29)), to: isoDate(today) };
}

const presets: Preset[] = [
  { label: 'Last 7 days', getRange: today => ({ from: isoDate(daysBack(today, 6)), to: isoDate(today) }) },
  { label: 'Last 30 days', getRange: today => ({ from: isoDate(daysBack(today, 29)), to: isoDate(today) }) },
  { label: 'Last 90 days', getRange: today => ({ from: isoDate(daysBack(today, 89)), to: isoDate(today) }) },
  { label: 'Current month', getRange: today => ({ from: isoDate(new Date(today.getFullYear(), today.getMonth(), 1)), to: isoDate(today) }) },
  { label: 'Last month', getRange: today => ({ from: isoDate(new Date(today.getFullYear(), today.getMonth() - 1, 1)), to: isoDate(new Date(today.getFullYear(), today.getMonth(), 0)) }) },
  { label: 'Year to date', getRange: today => ({ from: isoDate(new Date(today.getFullYear(), 0, 1)), to: isoDate(today) }) },
];

function shortDate(value: string) {
  if (!value) return '';
  return parseDate(value).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

export default function DateRangeFilter({ value, onApply }: { value: DateRange; onApply: (range: DateRange) => void }) {
  const [anchor, setAnchor] = useState<HTMLElement | null>(null);
  const [draft, setDraft] = useState(value);
  const [presetSelection, setPresetSelection] = useState('');
  const [error, setError] = useState('');
  const mobile = useMediaQuery('(max-width: 600px)');
  useEffect(() => { if (!anchor) { setDraft(value); setPresetSelection(''); } }, [anchor, value]);

  function choosePreset(preset: Preset) {
    const range = preset.getRange(new Date());
    setDraft(range);
    setPresetSelection(preset.label);
    setError('');
  }
  function apply() {
    if (!draft.from || !draft.to) { setError('Choose both dates.'); return; }
    if (draft.from > draft.to) { setError('From date must be on or before the to date.'); return; }
    const span = Math.round((parseDate(draft.to).getTime() - parseDate(draft.from).getTime()) / 86400000) + 1;
    if (span > 366) { setError('Choose a range of 366 days or less.'); return; }
    onApply(draft);
    setAnchor(null);
  }
  const today = new Date();
  const selectedPreset = presetSelection === 'Custom range' ? '' : presets.find(preset => {
    const range = preset.getRange(today);
    return range.from === draft.from && range.to === draft.to;
  })?.label;

  return <>
    <Button className="date-range-trigger" variant="outlined" size="small" aria-haspopup="dialog"
      aria-label={`Filter by date, ${shortDate(value.from)} through ${shortDate(value.to)}`}
      aria-expanded={Boolean(anchor)} startIcon={<CalendarDays size={16} />} onClick={event => setAnchor(event.currentTarget)}>
      <span className="date-range-label">Date range</span><strong>{shortDate(value.from)} – {shortDate(value.to)}</strong>
    </Button>
    <Popover open={Boolean(anchor)} anchorEl={anchor} onClose={() => setAnchor(null)} marginThreshold={12}
      anchorOrigin={{ vertical: 'bottom', horizontal: mobile ? 'center' : 'right' }}
      transformOrigin={{ vertical: 'top', horizontal: mobile ? 'center' : 'right' }}>
      <section className="date-range-popover" role="dialog" aria-label="Choose date range">
        <header><div><span className="eyebrow">Analytics</span><h2>Time range</h2></div></header>
        <div className="date-range-fields">
          <TextField label="From" type="date" size="small" value={draft.from} InputLabelProps={{ shrink: true }}
            onChange={event => { setDraft(current => ({ ...current, from: event.target.value })); setPresetSelection('Custom range'); setError(''); }} />
          <TextField label="To" type="date" size="small" value={draft.to} InputLabelProps={{ shrink: true }}
            onChange={event => { setDraft(current => ({ ...current, to: event.target.value })); setPresetSelection('Custom range'); setError(''); }} />
        </div>
        <div className="date-range-presets" aria-label="Date range presets">
          <Button className={!selectedPreset ? 'selected' : ''} variant="outlined" size="small"
            startIcon={!selectedPreset ? <Check size={15} /> : undefined}
            onClick={() => { setPresetSelection('Custom range'); setError(''); }}>Custom range</Button>
          {presets.map(preset => {
            const selected = selectedPreset === preset.label;
            return <Button key={preset.label} className={selected ? 'selected' : ''} variant="outlined" size="small"
              startIcon={selected ? <Check size={15} /> : undefined} onClick={() => choosePreset(preset)}>{preset.label}</Button>;
          })}
        </div>
        {error && <p className="date-range-error" role="alert">{error}</p>}
        <footer><Button onClick={() => setAnchor(null)}>Cancel</Button><Button variant="contained" onClick={apply}>Apply</Button></footer>
      </section>
    </Popover>
  </>;
}
