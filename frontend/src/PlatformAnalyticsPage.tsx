import { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { useQuery } from '@tanstack/react-query';
import { Building2, Clock3, PhoneCall, Users } from 'lucide-react';
import { Alert, Button, Paper, TablePagination, Tooltip, Typography } from '@mui/material';
import { useNavigate } from 'react-router-dom';
import { errorMessage, getPlatformAnalytics, getPlatformCredits } from './api';
import { ResizableTable } from './ResizableTable';
import { TableLoadingSkeleton } from './TableLoadingSkeleton';
import { DEFAULT_TABLE_PAGE_SIZE } from './pagination';
import DateRangeFilter, { defaultDateRange, type DateRange } from './DateRangeFilter';

export default function PlatformAnalyticsPage() {
  const [userPage, setUserPage] = useState(0);
  const [userLimit, setUserLimit] = useState(DEFAULT_TABLE_PAGE_SIZE);
  const [dateRange, setDateRange] = useState<DateRange>(defaultDateRange);
  const [headerTarget, setHeaderTarget] = useState<HTMLElement | null>(null);
  useEffect(() => { setHeaderTarget(document.getElementById('platform-admin-analytics-filter')); }, []);
  const navigate = useNavigate();
  const query = useQuery({ queryKey: ['platform-analytics', userPage, userLimit, dateRange.from, dateRange.to],
    queryFn: () => getPlatformAnalytics(userLimit, userPage * userLimit, dateRange.from, dateRange.to) });
  const creditQuery = useQuery({ queryKey: ['platform-credits'], queryFn: getPlatformCredits });
  const data = query.data;
  const maxCalls = Math.max(1, ...(data?.daily_calls.map(day => day.calls) || []));
  const mixTotal = (data?.channel_mix || []).reduce((sum, row) => sum + row.calls, 0);
  const mixColors = ['var(--cv-violet)', '#38c7a3', '#8b9bc0'];
  const mixGradient = (data?.channel_mix || []).reduce<{ parts: string[]; current: number }>((result, row, index) => {
    const next = result.current + (mixTotal ? row.calls / mixTotal * 100 : 0);
    result.parts.push(`${mixColors[index % mixColors.length]} ${result.current}% ${next}%`);
    result.current = next;
    return result;
  }, { parts: [], current: 0 }).parts.join(', ');
  const scatterX = Math.max(1, ...(data?.user_usage.map(user => user.call_sessions) || []));
  const scatterY = Math.max(1, ...(data?.user_usage.map(user => user.billable_seconds) || []));
  const userRows = data?.user_usage || [];
  const creditTotals = creditQuery.data?.users.reduce((total, user) => ({
    allocated: total.allocated + user.allocated,
    used: total.used + user.used,
    balance: total.balance + user.balance,
  }), { allocated: 0, used: 0, balance: 0 });
  const creditUsagePercent = creditTotals?.allocated
    ? Math.min(100, creditTotals.used / creditTotals.allocated * 100) : 0;
  const formatMoney = (amount: number) => {
    const currency = creditQuery.data?.currency || 'USD';
    try { return new Intl.NumberFormat(undefined, { style: 'currency', currency }).format(amount); }
    catch { return `${currency} ${amount.toFixed(2)}`; }
  };
  const cards = data ? [
    { label: 'Workspaces', value: data.workspaces.toLocaleString(), detail: `${data.workspaces_with_calls.toLocaleString()} with call activity`, icon: Building2 },
    { label: 'Users', value: data.users.toLocaleString(), detail: 'Across registered workspaces', icon: Users },
    { label: 'Call sessions', value: data.total_calls.toLocaleString(), detail: 'In selected date range', icon: PhoneCall },
    { label: 'Call time', value: formatHours(data.call_seconds), detail: `${formatHours(data.billable_seconds)} billable in range`, icon: Clock3 },
  ] : [];

  return <div className="platform-admin-page platform-analytics-page">
    {headerTarget && createPortal(<DateRangeFilter value={dateRange} onApply={range => { setDateRange(range); setUserPage(0); }} />, headerTarget)}
    {query.isError && <Alert severity="error">Could not load platform analytics. {errorMessage(query.error)}</Alert>}
    {query.isPending ? <Paper className="platform-admin-panel platform-user-usage-panel" elevation={0}>
      <div className="platform-admin-panel-heading"><div><span className="eyebrow">Accounts</span>
        <Typography component="h2">User usage</Typography></div></div>
      <TableLoadingSkeleton columns={5} rows={7} label="Loading user usage" />
    </Paper> : data && <>
      <div className="platform-admin-kpis">
        {cards.map(({ label, value, detail, icon: Icon }) => <Paper className="platform-admin-kpi" elevation={0} key={label}>
          <div className="platform-admin-kpi-label"><span><Icon size={16} /></span>{label}</div>
          <strong>{value}</strong><small>{detail}</small>
        </Paper>)}
      </div>
      <Paper className="platform-admin-panel platform-billing-panel" elevation={0}>
        <div className="platform-admin-panel-heading"><div><span className="eyebrow">Billing</span>
          <Typography component="h2">Workspace credit health</Typography></div>
          <Button size="small" onClick={() => navigate('/platform/credits')}>Manage credits</Button></div>
        {creditQuery.isPending ? <div className="platform-billing-loading"><span /><span /><span /></div>
          : creditQuery.isError ? <div className="platform-billing-unavailable">Credit totals are temporarily unavailable.</div>
          : <>
            <div className="platform-billing-summary">
              <div className="platform-billing-balance"><small>Available now</small><strong>{formatMoney(creditTotals?.balance || 0)}</strong>
                <span>{creditQuery.data?.users.length || 0} credit holders</span></div>
              <div className="platform-billing-metrics">
                <Tooltip title="Total credits granted across customer accounts" arrow><div tabIndex={0}><small>Allocated</small><strong>{formatMoney(creditTotals?.allocated || 0)}</strong></div></Tooltip>
                <Tooltip title="Total metered credits used across customer accounts" arrow><div tabIndex={0}><small>Used</small><strong>{formatMoney(creditTotals?.used || 0)}</strong></div></Tooltip>
                <Tooltip title="Remaining credits across customer accounts" arrow><div tabIndex={0}><small>Remaining</small><strong>{formatMoney(creditTotals?.balance || 0)}</strong></div></Tooltip>
              </div>
            </div>
            <Tooltip title={`${formatMoney(creditTotals?.used || 0)} used of ${formatMoney(creditTotals?.allocated || 0)} allocated`} arrow>
              <div className="platform-billing-meter" role="img" tabIndex={0}
                aria-label={`${creditUsagePercent.toFixed(0)} percent of platform credits used`}>
                <span style={{ width: `${creditUsagePercent}%` }} />
              </div>
            </Tooltip>
          </>}
      </Paper>
      <Paper className="platform-admin-panel platform-activity-panel" elevation={0}>
        <div className="platform-admin-panel-heading"><div><span className="eyebrow">Activity</span>
          <Typography component="h2">Call volume</Typography></div><span>{dateRange.from} – {dateRange.to}</span></div>
        <div className="platform-call-chart-scroll" tabIndex={0} aria-label="Scrollable call volume chart">
          <div className="platform-call-chart" role="img" aria-label={`Call sessions from ${dateRange.from} through ${dateRange.to}`}
            style={{ gridTemplateColumns: `repeat(${Math.max(1, data.daily_calls.length)}, minmax(30px, 1fr))`, minWidth: `${Math.max(100, data.daily_calls.length * 38)}px` }}>
            {data.daily_calls.map(day => <Tooltip key={day.date} title={`${day.calls} calls · ${new Date(`${day.date}T00:00:00`).toLocaleDateString()}`} arrow>
              <div className="platform-call-chart-day" tabIndex={0}>
                <div className="platform-call-chart-track"><span style={{ height: `${Math.max(day.calls ? 8 : 2, day.calls / maxCalls * 100)}%` }} /></div>
                <small>{new Date(`${day.date}T00:00:00`).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}</small>
                <strong>{day.calls}</strong>
              </div>
            </Tooltip>)}
          </div>
        </div>
      </Paper>
      <div className="platform-admin-analytics-widgets">
        <Paper className="platform-admin-panel platform-mix-panel" elevation={0}>
          <div className="platform-admin-panel-heading"><div><span className="eyebrow">Distribution</span>
            <Typography component="h2">Call channels</Typography></div><span>{mixTotal.toLocaleString()} total</span></div>
          <div className="platform-mix-content">
            <div className="platform-mix-donut" role="img" aria-label={`Call channel mix: ${(data.channel_mix || []).map(row => `${row.label} ${row.calls}`).join(', ')}`}
              style={{ background: mixTotal ? `conic-gradient(${mixGradient})` : 'var(--cv-border)' }} title="Share of calls by channel">
              <span><strong>{mixTotal.toLocaleString()}</strong><small>calls</small></span>
            </div>
            <div className="platform-mix-legend">{(data.channel_mix || []).map((row, index) => <Tooltip key={row.label} title={`${row.calls} ${row.label.toLowerCase()} calls`} arrow><div tabIndex={0}>
              <span style={{ background: mixColors[index % mixColors.length] }} />{row.label}<strong>{row.calls.toLocaleString()}</strong>
            </div></Tooltip>)}</div>
          </div>
        </Paper>
        <Paper className="platform-admin-panel platform-scatter-panel" elevation={0}>
          <div className="platform-admin-panel-heading"><div><span className="eyebrow">Accounts</span>
            <Typography component="h2">Calls vs. billable time</Typography></div><span>Users</span></div>
          <div className="platform-user-scatter" role="img" aria-label="Each point compares a user's call count and billable seconds">
            {(data.user_usage || []).map((user, index) => <Tooltip key={user.user_id}
              title={`${user.display_name}: ${user.call_sessions} calls · ${formatHours(user.billable_seconds)} billable`} arrow>
              <span tabIndex={0} className="platform-user-scatter-point"
                style={{ left: `${6 + user.call_sessions / scatterX * 86}%`, bottom: `${6 + user.billable_seconds / scatterY * 78}%`, animationDelay: `${index * 35}ms` }} />
            </Tooltip>)}
            <small className="platform-scatter-x-label">More calls</small><small className="platform-scatter-y-label">More billable time</small>
          </div>
        </Paper>
      </div>
      <Paper className="platform-admin-panel platform-user-usage-panel" elevation={0}>
        <div className="platform-admin-panel-heading"><div><span className="eyebrow">Accounts</span>
          <Typography component="h2">User usage</Typography></div><span>{data.users.toLocaleString()} users</span></div>
        <div className="platform-admin-table-wrap"><ResizableTable id="platform-user-usage" className="platform-user-usage-table" minWidth={760} columns={[
          { id: 'user', label: 'User', width: 250, minWidth: 180 },
          { id: 'workspaces', label: 'Workspaces', width: 110, minWidth: 90 },
          { id: 'calls', label: 'User-initiated calls', width: 150, minWidth: 120 },
          { id: 'billable', label: 'Billable time', width: 125, minWidth: 105 },
          { id: 'last-activity', label: 'Last activity', width: 165, minWidth: 135 },
        ]}><tbody>{userRows.map(user => <tr key={user.user_id}>
          <td><span className="platform-user-cell"><strong>{user.display_name}</strong><small>{user.email}</small></span></td>
          <td>{user.workspace_count}</td><td>{user.call_sessions.toLocaleString()}</td>
          <td>{formatHours(user.billable_seconds)}</td>
          <td>{user.last_activity_at ? new Date(user.last_activity_at).toLocaleString() : '—'}</td>
        </tr>)}</tbody></ResizableTable></div>
        {userRows.length === 0 && <div className="platform-user-usage-empty">No users are registered yet.</div>}
        <TablePagination className="table-pagination" component="div" count={data.users} page={userPage}
          rowsPerPage={userLimit} rowsPerPageOptions={[10, 25, 50]} labelRowsPerPage="Limit:"
          onPageChange={(_, nextPage) => setUserPage(nextPage)}
          onRowsPerPageChange={event => { setUserLimit(Number(event.target.value)); setUserPage(0); }} />
        <div className="platform-user-usage-note">Direct and outbound sessions are attributed to the signed-in user. Provider-initiated inbound calls remain workspace-level.</div>
      </Paper>
    </>}
  </div>;
}

function formatHours(seconds: number) {
  return `${(seconds / 3600).toFixed(1)} h`;
}
