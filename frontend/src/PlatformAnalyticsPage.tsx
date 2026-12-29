import { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { useQuery } from '@tanstack/react-query';
import { Building2, Clock3, PhoneCall, Users } from 'lucide-react';
import { Alert, Button, Paper, TablePagination, Tooltip, Typography } from '@mui/material';
import { LineChart, PieChart, ScatterChart } from '@mui/x-charts';
import { useNavigate } from 'react-router-dom';
import { errorMessage, getPlatformAnalytics, getPlatformCredits } from './api';
import { ResizableTable } from './ResizableTable';
import { useTableSort } from './tableSorting';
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
  const mixTotal = (data?.channel_mix || []).reduce((sum, row) => sum + row.calls, 0);
  const mixColors = ['#a78bfa', '#55c7a5', '#7d91b6'];
  const userRows = data?.user_usage || [];
  const userSort = useTableSort(userRows, (user, column) => column === 'user' ? `${user.display_name} ${user.email}`
    : column === 'workspaces' ? user.workspace_count
      : column === 'calls' ? user.call_sessions
        : column === 'billable' ? user.billable_seconds
          : column === 'last-activity' ? user.last_activity_at ? Date.parse(user.last_activity_at) : null : null);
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
          : creditQuery.isError ? null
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
        <LineChart className="platform-mui-chart" height={260} hideLegend grid={{ horizontal: true }}
          xAxis={[{ scaleType: 'point', data: data.daily_calls.map(day => new Date(`${day.date}T00:00:00`)),
            valueFormatter: value => value.toLocaleDateString(undefined, { month: 'short', day: 'numeric' }), tickLabelStyle: { fontSize: 10 } }]}
          yAxis={[{ min: 0, tickMinStep: 1, tickLabelStyle: { fontSize: 10 } }]}
          series={[{ data: data.daily_calls.map(day => day.calls), label: 'Calls', color: '#a78bfa', showMark: true,
            valueFormatter: value => `${value ?? 0} calls` }]}
          margin={{ top: 12, right: 12, bottom: 30, left: 35 }} slotProps={{ tooltip: { trigger: 'axis' } }} />
      </Paper>
      <div className="platform-admin-analytics-widgets">
        <Paper className="platform-admin-panel platform-mix-panel" elevation={0}>
          <div className="platform-admin-panel-heading"><div><span className="eyebrow">Distribution</span>
            <Typography component="h2">Call channels</Typography></div><span>{mixTotal.toLocaleString()} total</span></div>
          <div className="platform-mix-content">
            <div className="platform-mix-chart-wrap" aria-label={`Call channel mix: ${(data.channel_mix || []).map(row => `${row.label} ${row.calls}`).join(', ')}`}>
              <PieChart className="platform-mui-chart platform-mix-chart" height={205} hideLegend colors={mixColors}
                series={[{ innerRadius: 48, outerRadius: 70, paddingAngle: 1.5,
                  data: (data.channel_mix || []).map(row => ({ id: row.label, label: row.label, value: row.calls })),
                  valueFormatter: (value, { dataIndex }) => `${data.channel_mix[dataIndex]?.label}: ${value.value.toLocaleString()} calls` }]}
                slotProps={{ tooltip: { trigger: 'item' } }} />
              <div className="platform-mix-chart-center" aria-hidden="true"><strong>{mixTotal.toLocaleString()}</strong><small>calls</small></div>
            </div>
          </div>
        </Paper>
        <Paper className="platform-admin-panel platform-scatter-panel" elevation={0}>
          <div className="platform-admin-panel-heading"><div><span className="eyebrow">Accounts</span>
            <Typography component="h2">Calls vs. billable time</Typography></div><span>Users</span></div>
          {userRows.length ? <ScatterChart className="platform-mui-chart" height={230} hideLegend grid={{ horizontal: true }}
            xAxis={[{ min: 0, tickMinStep: 1, label: 'Calls', tickLabelStyle: { fontSize: 10 } }]}
            yAxis={[{ min: 0, tickMinStep: 1, label: 'Billable time (s)', valueFormatter: (value: number) => formatHours(value), tickLabelStyle: { fontSize: 10 } }]}
            series={[{ label: 'Users', markerSize: 8, color: '#a78bfa', data: userRows.map(user => ({ x: user.call_sessions, y: user.billable_seconds })),
              valueFormatter: (value, { dataIndex }) => {
                const user = userRows[dataIndex];
                return `${user.display_name}: ${user.call_sessions} calls · ${formatHours(user.billable_seconds)} billable`;
              } }]}
            margin={{ top: 12, right: 15, bottom: 35, left: 55 }} slotProps={{ tooltip: { trigger: 'item' } }} />
            : <div className="platform-chart-empty">No user call activity in this date range.</div>}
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
        ]} sort={userSort.sort} onSort={userSort.onSort}><tbody>{userSort.rows.map(user => <tr key={user.user_id}>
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
