import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Building2, Clock3, PhoneCall, RefreshCw, Users } from 'lucide-react';
import { Alert, IconButton, Paper, TablePagination, Typography } from '@mui/material';
import { errorMessage, getPlatformAnalytics } from './api';
import { ResizableTable } from './ResizableTable';
import { TableLoadingSkeleton } from './TableLoadingSkeleton';
import { DEFAULT_TABLE_PAGE_SIZE } from './pagination';
import PlatformAdminPageHeader from './PlatformAdminPageHeader';

export default function PlatformAnalyticsPage() {
  const [userPage, setUserPage] = useState(0);
  const [userLimit, setUserLimit] = useState(DEFAULT_TABLE_PAGE_SIZE);
  const client = useQueryClient();
  const query = useQuery({ queryKey: ['platform-analytics', userPage, userLimit],
    queryFn: () => getPlatformAnalytics(userLimit, userPage * userLimit) });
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
  const cards = data ? [
    { label: 'Workspaces', value: data.workspaces.toLocaleString(), detail: `${data.workspaces_with_calls.toLocaleString()} with call activity`, icon: Building2 },
    { label: 'Users', value: data.users.toLocaleString(), detail: 'Across registered workspaces', icon: Users },
    { label: 'Call sessions', value: data.total_calls.toLocaleString(), detail: 'Platform lifetime total', icon: PhoneCall },
    { label: 'Call time', value: formatHours(data.call_seconds), detail: `${formatHours(data.billable_seconds)} billable`, icon: Clock3 },
  ] : [];

  return <div className="platform-admin-page platform-analytics-page">
    <PlatformAdminPageHeader eyebrow="Platform administration" title="Analytics"
      description="Usage across every ChiefVoice workspace."
      actions={<IconButton className="platform-admin-refresh" aria-label="Refresh analytics" title="Refresh analytics"
        onClick={() => { void client.invalidateQueries({ queryKey: ['platform-analytics'] }); }}><RefreshCw size={17} /></IconButton>} />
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
      <Paper className="platform-admin-panel platform-activity-panel" elevation={0}>
        <div className="platform-admin-panel-heading"><div><span className="eyebrow">Activity</span>
          <Typography component="h2">Call volume</Typography></div><span>Last 7 days</span></div>
        <div className="platform-call-chart" role="img" aria-label="Call sessions during the last seven days">
          {data.daily_calls.map(day => <div className="platform-call-chart-day" key={day.date} title={`${day.calls} calls on ${day.date}`}>
            <div className="platform-call-chart-track"><span style={{ height: `${Math.max(day.calls ? 8 : 2, day.calls / maxCalls * 100)}%` }} /></div>
            <small>{new Date(`${day.date}T00:00:00`).toLocaleDateString(undefined, { weekday: 'short' })}</small>
            <strong>{day.calls}</strong>
          </div>)}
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
            <div className="platform-mix-legend">{(data.channel_mix || []).map((row, index) => <div key={row.label} title={`${row.calls} ${row.label.toLowerCase()} calls`}>
              <span style={{ background: mixColors[index % mixColors.length] }} />{row.label}<strong>{row.calls.toLocaleString()}</strong>
            </div>)}</div>
          </div>
        </Paper>
        <Paper className="platform-admin-panel platform-scatter-panel" elevation={0}>
          <div className="platform-admin-panel-heading"><div><span className="eyebrow">Accounts</span>
            <Typography component="h2">Calls vs. billable time</Typography></div><span>Users</span></div>
          <div className="platform-user-scatter" role="img" aria-label="Each point compares a user's call count and billable seconds">
            {(data.user_usage || []).map((user, index) => <span key={user.user_id} className="platform-user-scatter-point"
              style={{ left: `${6 + user.call_sessions / scatterX * 86}%`, bottom: `${6 + user.billable_seconds / scatterY * 78}%`, animationDelay: `${index * 35}ms` }}
              title={`${user.display_name}: ${user.call_sessions} calls, ${formatHours(user.billable_seconds)} billable`} />)}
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
