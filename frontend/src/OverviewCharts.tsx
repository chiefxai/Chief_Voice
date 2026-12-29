import { Paper, Tooltip } from '@mui/material';
import { BarChart, LineChart, PieChart, ScatterChart } from '@mui/x-charts';
import type { Call } from './api';

export type OverviewSegment = {
  label: string;
  count: number;
  tone: 'inbound' | 'outbound' | 'direct' | 'completed' | 'active' | 'failed' | 'other';
};

function formatDuration(seconds: number | null) {
  if (seconds == null) return '—';
  return Math.floor(seconds / 60) + 'm ' + String(seconds % 60).padStart(2, '0') + 's';
}

function OverviewDonut({ total, segments }: { total: number; segments: OverviewSegment[] }) {
  const colors = segments.map(segment => segment.tone === 'inbound' ? '#a78bfa'
    : segment.tone === 'outbound' ? '#55c7a5' : '#7d91b6');
  return <Paper className="panel overview-chart-card overview-donut-card" elevation={0}>
    <div className="overview-widget-heading"><div><div className="eyebrow">Call mix</div><h3>By direction</h3></div></div>
    <div className="overview-donut-layout" aria-label={`Call direction mix: ${segments.map(segment => `${segment.label} ${segment.count}`).join(', ')}`}>
      <PieChart className="overview-mui-chart overview-donut" width={280} height={235} hideLegend colors={colors}
        series={[{ innerRadius: 64, outerRadius: 92, paddingAngle: 1.5, data: segments.map(segment => ({
          id: segment.label, label: segment.label, value: segment.count,
        })), valueFormatter: (value, { dataIndex }) => `${segments[dataIndex]?.label}: ${value.value} calls` }]}
        slotProps={{ tooltip: { trigger: 'item' } }} />
      <div className="overview-donut-center" aria-hidden="true"><strong>{total}</strong><span>calls</span></div>
    </div>
  </Paper>;
}

function OverviewLine({ calls }: { calls: Call[] }) {
  const timestamps = calls.map(call => call.answered_observed_at ? Date.parse(call.answered_observed_at) : NaN)
    .filter(Number.isFinite);
  const latest = timestamps.length ? new Date(Math.max(...timestamps)) : null;
  const days = latest ? Array.from({ length: 7 }, (_, index) => {
    const date = new Date(latest);
    date.setHours(0, 0, 0, 0);
    date.setDate(date.getDate() - (6 - index));
    const next = new Date(date);
    next.setDate(next.getDate() + 1);
    return { date, count: timestamps.filter(time => time >= date.getTime() && time < next.getTime()).length };
  }) : [];
  return <Paper className="panel overview-chart-card overview-line-card" elevation={0}>
    <div className="overview-widget-heading"><div><div className="eyebrow">Recent activity</div><h3>Call volume</h3></div>
      <span className="overview-chart-caption">7 days</span></div>
    <LineChart className="overview-mui-chart overview-line-chart" height={230} hideLegend grid={{ horizontal: true }}
      xAxis={[{ scaleType: 'point', data: days.map(day => day.date), valueFormatter: value => value.toLocaleDateString(undefined, { month: 'short', day: 'numeric' }), tickLabelStyle: { fontSize: 10 } }]}
      yAxis={[{ min: 0, tickMinStep: 1, tickLabelStyle: { fontSize: 10 } }]}
      series={[{ data: days.map(day => day.count), label: 'Calls', color: '#a78bfa', curve: 'monotoneX', area: true, showMark: true,
        valueFormatter: value => `${value ?? 0} calls` }]}
      margin={{ top: 10, right: 12, bottom: 28, left: 28 }} slotProps={{ tooltip: { trigger: 'axis' } }} />
  </Paper>;
}

function OverviewScatter({ calls }: { calls: Call[] }) {
  const samples = calls.filter(call => call.duration_seconds != null && call.answered_observed_at)
    .slice(0, 24).reverse();
  const bands = [
    { label: 'Quick', max: 30, markerSize: 6, color: '#8d78db' },
    { label: 'Standard', max: 90, markerSize: 9, color: '#a78bfa' },
    { label: 'Long', max: Infinity, markerSize: 13, color: '#c3a6ff' },
  ];
  const grouped = bands.map(band => ({ ...band, calls: samples.filter(call => {
    const seconds = call.duration_seconds || 0;
    return seconds <= band.max && (band.label === 'Quick' || seconds > (bands.find(item => item.max < band.max)?.max ?? 0));
  }) }));
  return <Paper className="panel overview-chart-card overview-scatter-card" elevation={0}>
    <div className="overview-widget-heading"><div><div className="eyebrow">Call performance</div><h3>Duration by start time</h3></div>
      <span className="overview-chart-caption">Recent calls</span></div>
    {samples.length ? <ScatterChart className="overview-mui-chart overview-scatter-chart" height={250} hideLegend grid={{ horizontal: true }}
      xAxis={[{ scaleType: 'time', data: samples.map(call => new Date(call.answered_observed_at!)), valueFormatter: value => value.toLocaleDateString(undefined, { month: 'short', day: 'numeric' }), tickLabelStyle: { fontSize: 10 } }]}
      yAxis={[{ min: 0, tickMinStep: 1, valueFormatter: (value: number) => formatDuration(value), tickLabelStyle: { fontSize: 10 } }]}
      series={grouped.filter(group => group.calls.length).map(group => ({ label: group.label, data: group.calls.map(call => ({
        x: Date.parse(call.answered_observed_at!), y: call.duration_seconds || 0,
      })), markerSize: group.markerSize, color: group.color, valueFormatter: (value, { dataIndex }) => {
        const call = group.calls[dataIndex];
        return `${group.label} · ${call.provider || call.channel} · ${formatDuration(value?.y ?? 0)} · ${new Date(call.answered_observed_at!).toLocaleString()}`;
      } }))}
      margin={{ top: 10, right: 12, bottom: 28, left: 38 }} slotProps={{ tooltip: { trigger: 'item' } }} />
      : <div className="overview-chart-empty">No completed calls to chart</div>}
  </Paper>;
}

function OverviewOutcomes({ total, segments }: { total: number; segments: OverviewSegment[] }) {
  const colors = segments.map(segment => segment.tone === 'completed' ? '#55c7a5'
    : segment.tone === 'active' ? '#a78bfa' : segment.tone === 'failed' ? '#e0778c' : '#7d91b6');
  return <Paper className="panel overview-chart-card overview-outcome-card" elevation={0}>
    <div className="overview-widget-heading"><div><div className="eyebrow">Latest {total} sessions</div><h3>Call outcomes</h3></div>
      <span className="overview-widget-total">{total}</span></div>
    <BarChart className="overview-mui-chart overview-outcome-chart" height={190} hideLegend
      xAxis={[{ scaleType: 'band', data: segments.map(segment => segment.label), tickLabelStyle: { fontSize: 10 } }]}
      yAxis={[{ min: 0, tickMinStep: 1, tickLabelStyle: { fontSize: 10 } }]}
      series={segments.map((segment, index) => ({ id: segment.label, label: segment.label,
        data: segments.map((_, dataIndex) => dataIndex === index ? segment.count : null), color: colors[index],
        valueFormatter: value => `${segment.label}: ${value ?? 0} calls${total ? ` (${Math.round((value ?? 0) / total * 100)}%)` : ''}` }))}
      margin={{ top: 8, right: 4, bottom: 26, left: 30 }} slotProps={{ tooltip: { trigger: 'item' } }} />
    <div className="overview-stacked-legend">
      {segments.map(segment => <Tooltip key={segment.label} title={`${segment.label}: ${segment.count} calls`} arrow>
        <div className="overview-legend-row" tabIndex={0}><span className={`overview-legend-dot ${segment.tone}`} />
          <span>{segment.label}</span><strong>{segment.count}</strong></div>
      </Tooltip>)}
    </div>
  </Paper>;
}

export function OverviewDurationChart({ calls, loading = false }: { calls: Call[]; loading?: boolean }) {
  const samples = calls.filter(call => call.duration_seconds != null).slice(0, 12).reverse();
  const max = Math.max(1, ...samples.map(call => call.duration_seconds || 0));
  return <div className="duration-chart">
    <div className="chart-heading"><span>Recent call duration</span>{loading ? <span>Loading…</span> : <span>{samples.length ? `Max ${max}s` : 'No samples'}</span>}</div>
    {loading ? <div className="overview-duration-skeleton" aria-hidden="true" /> : samples.length ? <>
      <BarChart className="overview-duration-chart" height={96} hideLegend
        xAxis={[{ scaleType: 'band', data: samples.map((_, index) => String(index)), position: 'none' }]}
        yAxis={[{ min: 0, max, position: 'none' }]}
        series={[{ label: 'Call duration', data: samples.map(call => call.duration_seconds || 0), color: '#a78bfa',
          valueFormatter: (value, { dataIndex }) => {
            const call = samples[dataIndex];
            return `${call.provider || call.channel} · ${formatDuration(value ?? 0)} · ${call.answered_observed_at ? new Date(call.answered_observed_at).toLocaleString() : 'Start time unavailable'}`;
          } }]}
        margin={{ top: 5, right: 4, bottom: 4, left: 4 }} slotProps={{ tooltip: { trigger: 'item' } }} />
      <div className="chart-axis"><span>Oldest</span><span>Latest</span></div>
    </> : <div className="chart-empty">No completed calls to display</div>}
  </div>;
}

export default function OverviewCharts({ calls, directions, outcomes }: {
  calls: Call[]; directions: OverviewSegment[]; outcomes: OverviewSegment[];
}) {
  return <>
    <OverviewDonut total={calls.length} segments={directions} />
    <OverviewLine calls={calls} />
    <OverviewOutcomes total={calls.length} segments={outcomes} />
    <OverviewScatter calls={calls} />
  </>;
}
