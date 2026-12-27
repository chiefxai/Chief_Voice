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
